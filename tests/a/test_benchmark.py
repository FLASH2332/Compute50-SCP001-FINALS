"""A11: signal-control baselines, the benchmark table and the no-system twin."""

import json
import math

import pytest

from world.sensors import Sensors
from world.benchmark import (
    _Meter,
    CONTROLLERS, EMERGENCY_METRICS, METRICS, Twin, record_twin, report, run, run_one, summarise,
)
from world.bridge import World
from world.executor import Executor
from world.injector import Injector
from world.messages import Action, ExecCommand
from world.signal_control import is_green
from world.network import load_network_info

SARJAPURA = "cluster_13058420509_2571434008_308915752_6137597661"  # greens: phases 0 and 4
CRASH = {"type": "crash", "id": "c1", "segment": "464465165#0", "position": 0.7, "lanes": 2}


class Pair:
    """A live world with executor and injector, and its twin."""

    def __init__(self, series=None):
        self.published = []
        self.world = World(publish=lambda message: None)
        self.executor = Executor(publish=lambda message: None)
        self.executor.attach(self.world)
        self.injector = Injector(self.world)
        self.twin = Twin(publish=self.published.append, series=series)
        self.twin.attach(self.world, self.injector)

    def start(self, seed=3, scenario="offpeak"):
        self.world.start(seed=seed, scenario=scenario)
        return self

    def run(self, seconds):
        for _ in range(seconds):
            self.world.step()
        return self

    def close(self):
        self.twin.close()
        self.world.close()


@pytest.fixture
def pair():
    made = []

    def make(**options):
        made.append(Pair(**options))
        return made[-1]

    yield make
    for p in made:
        p.close()


def positions(world):
    return {v: world.conn.vehicle.getPosition(v) for v in world.conn.vehicle.getIDList()}


def test_twin_receives_same_seed_and_demand(pair):
    p = pair().start(seed=3).run(60)
    assert (p.twin.world.seed, p.twin.world.scenario) == (3, "offpeak")
    assert p.twin.world.ts_sim == p.world.ts_sim
    assert positions(p.world) and positions(p.twin.world) == positions(p.world)


def test_twin_receives_no_commands(pair):
    p = pair().start().run(5)
    original = p.world.conn.trafficlight.getProgram(SARJAPURA)
    p.executor.handle(ExecCommand(
        source="guard", ts_sim=p.world.ts_sim, decision_id="d", authorised_by="auto",
        action=Action(kind="SIGNAL_RETIME", action_id="a", ttl_s=600, params={
            "junction_id": SARJAPURA, "green_deltas": {"0": 10, "4": -10}, "duration_s": 600}),
    ))
    p.run(120)
    assert p.world.conn.trafficlight.getProgram(SARJAPURA) != original
    assert p.twin.world.conn.trafficlight.getProgram(SARJAPURA) == original


def test_twin_gets_the_same_scripted_events(pair):
    p = pair()
    p.injector.load({"seed": 3, "profile": "offpeak", "events": [{"at": 10, **CRASH}]})
    p.run(30)
    assert any(v.startswith("crash-c1") for v in positions(p.twin.world))
    assert positions(p.twin.world) == positions(p.world)


def test_twin_publishes_both_sides(pair):
    p = pair().start().run(20)
    last = p.published[-1]
    assert last.type == "twin.kpi" and last.provenance == "SIM" and last.ts_sim == p.world.ts_sim
    assert last.label == "live, same seed"
    assert last.live == last.twin  # nothing was done to the live world yet
    assert set(last.live) == {"vehicles", "mean_speed_mps", "halting_veh", "arrived"}


def test_precomputed_twin_replays_and_is_labelled(pair):
    series = record_twin({"seed": 3, "profile": "offpeak", "events": []}, seconds=20)
    p = pair(series=series).start().run(20)
    last = p.published[-1]
    assert p.twin.world is None
    assert last.label == "precomputed, same seed"
    assert last.twin == last.live


def test_precomputed_twin_refuses_another_seed(pair):
    series = record_twin({"seed": 3, "profile": "offpeak", "events": []}, seconds=10)
    with pytest.raises(ValueError):
        pair(series=series).start(seed=4)


# Controllers


def signal_history(controller, seconds=400):
    """For one junction: [(state, how long it lasted)] under a controller."""
    world = World(publish=lambda message: None)
    control = CONTROLLERS[controller]()
    try:
        world.start(seed=1, scenario="am_peak")
        control.start(world)
        history = []
        for _ in range(seconds):
            world.step()
            control.step(world)
            state = world.conn.trafficlight.getRedYellowGreenState(SARJAPURA)
            if history and history[-1][0] == state:
                history[-1][1] += 1
            else:
                history.append([state, 1])
        return history[1:-1]  # whole phases only
    finally:
        world.close()


@pytest.fixture(scope="module")
def fixed_history():
    return signal_history("fixed_time")


@pytest.mark.parametrize("controller", ["actuated", "max_pressure"])
def test_adaptive_controller_changes_greens_only(controller, fixed_history):
    history = signal_history(controller)
    states = [s for s, _ in history]
    program = [s for s, _ in fixed_history]
    cycle = program[: program[1:].index(program[0]) + 1]
    start = cycle.index(states[0])
    assert states == [cycle[(start + i) % len(cycle)] for i in range(len(states))]  # same order

    def lengths(found, green):
        return {(s, n) for s, n in found if is_green(s) == green}

    assert lengths(history, False) == lengths(fixed_history, False)  # yellow and all-red untouched
    assert lengths(history, True) != lengths(fixed_history, True)


# Benchmark


@pytest.fixture(scope="module")
def rows():
    return run(scenarios=["S01", "S02", "S05"], seeds=[1, 2], seconds=90, warmup_s=30, workers=4)


def test_report_has_mean_and_std_for_every_cell(rows):
    summary = summarise(rows)
    flow = ["fixed_time", "actuated", "max_pressure"]
    wanted = {(s, c, m) for s in ("S01", "S02", "S05") for c in flow for m in METRICS}
    wanted |= {("S05", c, m) for c in ("fixed_time", "green_corridor") for m in EMERGENCY_METRICS}
    assert wanted == set(summary)
    for key, (mean, std, n) in summary.items():
        assert math.isfinite(mean) and math.isfinite(std) and n == 2, key

    text = report(rows)
    table_rows = [line for line in text.splitlines() if line.startswith("| S0")]
    assert table_rows
    for line in table_rows:
        cells = [c.strip() for c in line.strip("|").split("|")][2:]
        assert cells and all("±" in c for c in cells), line


def test_every_controller_gets_the_same_demand(rows):
    demand = {}
    for row in rows:
        demand.setdefault((row["scenario"], row["seed"]), set()).add(row["loaded"])
    assert all(len(found) == 1 for found in demand.values()), demand


def test_a_run_repeats_exactly():
    args = {"scenario": "S02", "controller": "max_pressure", "seed": 1, "seconds": 60, "warmup_s": 100}
    assert run_one(**args) == run_one(**args)


def test_full_system_is_reported_as_not_run(rows):
    assert "full system" in report(rows).lower()
    assert "not run" in report(rows).lower()


def test_network_has_the_junction_used_here():
    assert SARJAPURA in load_network_info().junctions


def test_precomputed_twin_survives_being_saved_as_json(pair):
    series = json.loads(json.dumps(record_twin({"seed": 3, "profile": "offpeak", "events": []}, seconds=10)))
    p = pair(series=series).start().run(10)
    assert p.published and p.published[-1].twin == p.published[-1].live


# From the branch review


def test_cross_street_delay_stops_once_the_ambulance_has_arrived():
    args = {"scenario": "S05", "controller": "fixed_time", "seed": 1, "warmup_s": 100}
    shorter, longer = run_one(seconds=320, **args), run_one(seconds=420, **args)
    assert shorter["ambulance_arrived"]
    assert shorter["cross_delay_s"] > 0
    assert longer["cross_delay_s"] == shorter["cross_delay_s"]


def test_conflicts_are_counted_as_the_live_sensors_count_them():
    found = []
    world = World(publish=lambda message: None)
    sensors = Sensors(publish=found.append)
    sensors.attach(world)
    try:
        world.start(seed=1, scenario="am_peak")
        meter = _Meter(world, set())
        for _ in range(150):
            world.step()
            meter.step(counting=True)
        live = sum(s.conflict_count for m in found if m.type == "safety.conflicts" for s in m.segments)
        live += sum(s.conflict_count for s in sensors.drain_conflicts())
    finally:
        world.close()
    assert live > 0 and meter.conflicts == live


def test_a_scenario_with_a_sensor_fault_can_be_recorded():
    series = record_twin("S11", seconds=130)
    assert len(series["points"]) == 26


def test_a_failing_twin_does_not_disturb_the_live_world(pair):
    p = pair().start().run(5)

    def boom():
        raise RuntimeError("twin broke")

    p.twin.world.step = boom
    p.run(10)

    assert p.world.ts_sim - p.twin.world_stopped_at == 10
    health = [m for m in p.published if m.type == "system.health"]
    assert [(m.module, m.status) for m in health] == [("twin", "degraded")]
    assert "twin broke" in health[0].detail
