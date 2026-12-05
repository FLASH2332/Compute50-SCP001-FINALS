"""A7: the look-ahead evaluator tries options on copies of the live simulation."""

import asyncio
import heapq
import subprocess
import sys
import time

import pytest
import sumolib

from world.bridge import World
from world.evaluator import Evaluator
from world.executor import Executor
from world.injector import Injector
from world.messages import Action, ExecCommand
from world.network import NET_FILE, ROOT, load_network_info
from world.sensors import Sensors
from world.weather import Weather

SARJAPURA = "cluster_13058420509_2571434008_308915752_6137597661"  # greens: phases 0 and 4
CRASH_SEGMENT = "464465165#0"  # Hosur Road approach on the demo route, 3 lanes
AMBULANCE = {"type": "ambulance", "id": "amb1", "from": "1303068639#0", "to": "150510724#0", "priority": 1}
METRICS = ("delay_s", "queue_veh", "conflicts", "ev_eta_s", "disruption", "equity")


@pytest.fixture(scope="module")
def info():
    return load_network_info()


@pytest.fixture(scope="module")
def net():
    return sumolib.net.readNet(str(NET_FILE))


class Live:
    """A live simulation with everything that changes it, and an evaluator."""

    def __init__(self, seed=1, profile="offpeak"):
        self.messages = []
        self.world = World(publish=self.messages.append)
        self.executor = Executor(publish=self.messages.append)
        self.executor.attach(self.world)
        self.weather = Weather(publish=self.messages.append)
        self.weather.attach(self.world)
        self.injector = Injector(self.world)
        self.evaluator = Evaluator(publish=self.messages.append, executor=self.executor, weather=self.weather)
        self.evaluator.attach(self.world)
        self.world.start(seed=seed, scenario=profile)

    @property
    def conn(self):
        return self.world.conn

    def run(self, seconds):
        for _ in range(seconds):
            self.world.step()
        return self

    def send(self, kind, params, action_id="a1", ttl_s=600):
        self.executor.handle(ExecCommand(
            source="guard", ts_sim=self.world.ts_sim, decision_id="d1", authorised_by="auto",
            action=Action(kind=kind, action_id=action_id, ttl_s=ttl_s, incident_id="i1", params=params),
        ))

    def statuses(self, action_id="a1"):
        return [m.status for m in self.messages if m.type == "exec.result" and m.action_id == action_id]

    def signals(self):
        tl = self.conn.trafficlight
        return {t: (tl.getProgram(t), tl.getPhase(t)) for t in tl.getIDList()}

    def positions(self):
        return {v: self.conn.vehicle.getPosition(v) for v in self.conn.vehicle.getIDList()}

    def evaluate(self, *args, **kwargs):
        return asyncio.run(self.evaluator.evaluate(*args, **kwargs))

    def evaluate_plan(self, *args, **kwargs):
        return asyncio.run(self.evaluator.evaluate_plan(*args, **kwargs))

    def inspect(self, *args, **kwargs):
        return asyncio.run(self.evaluator.inspect(*args, **kwargs))

    def close(self):
        self.evaluator.close()
        self.world.close()


@pytest.fixture
def live():
    made = []

    def make(**options):
        made.append(Live(**options))
        return made[-1]

    yield make
    for x in made:
        x.close()


def action(kind, params, action_id):
    return Action(kind=kind, action_id=action_id, ttl_s=600, incident_id="i1", params=params)


def option(option_id, *actions):
    return {"option_id": option_id, "actions": list(actions), "origin": "rules"}


DO_NOTHING = option("do_nothing")


def retime_option(junction=SARJAPURA):
    params = {"junction_id": junction, "green_deltas": {"0": 10, "4": -10}, "duration_s": 600}
    return option("retime", action("SIGNAL_RETIME", params, "opt-retime"))


def metrics(result):
    return {name: getattr(result, name) for name in METRICS}


def assert_same_positions(seen, expected):
    assert seen.keys() == expected.keys()
    for vehicle, position in seen.items():
        assert position == pytest.approx(expected[vehicle], abs=0.01), vehicle


def demo_route(x, info):
    return list(x.conn.simulation.findRoute(*info.demo_od, vType="car").edges)


def alternative(net, start, goal, banned):
    """Shortest edge list from start to goal that avoids the banned edges."""
    queue, seen = [(0.0, start, [start])], set()
    while queue:
        cost, edge_id, path = heapq.heappop(queue)
        if edge_id == goal:
            return path
        if edge_id in seen:
            continue
        seen.add(edge_id)
        for nxt in net.getEdge(edge_id).getOutgoing():
            if nxt.getID() not in banned and nxt.allows("passenger"):
                heapq.heappush(queue, (cost + nxt.getLength(), nxt.getID(), path + [nxt.getID()]))
    return None


# Required by the plan

def test_live_sim_unchanged_by_evaluation(live, info):
    a, b = live(), live()
    a.run(30)
    b.run(30)
    segment = info.demo_od[0]
    lane = f"{segment}_1"  # lane 0 is a footpath
    rules = (a.conn.lane.getAllowed(lane), a.conn.lane.getDisallowed(lane))
    closure = option("close", action("LANE_CLOSURE", {"segment": segment, "lane": 1, "until": 99999}, "opt-close"))

    results = a.evaluate_plan("p1", [closure, retime_option()], horizon_s=60, timeout_s=60)

    assert [r.status for r in results] == ["ok", "ok", "ok"]
    assert a.world.ts_sim == b.world.ts_sim
    assert (a.conn.lane.getAllowed(lane), a.conn.lane.getDisallowed(lane)) == rules
    assert a.executor.active() == []
    a.run(60)
    b.run(60)
    assert a.signals() == b.signals()
    assert_same_positions(a.positions(), b.positions())


def test_same_option_twice_same_result(live):
    a = live().run(30)
    first = a.evaluate("p1", retime_option(), horizon_s=120, timeout_s=60)
    second = a.evaluate("p1", retime_option(), horizon_s=120, timeout_s=60)
    assert first.status == second.status == "ok"
    assert first.delay_s > 0
    assert metrics(first) == metrics(second)


def test_timeout_returns_status_not_exception(live):
    a = live().run(5)
    started = time.monotonic()
    result = a.evaluate("p1", retime_option(), horizon_s=900, timeout_s=1.0)
    waited = time.monotonic() - started

    assert result.status == "timeout"
    assert all(value is None for value in metrics(result).values())
    assert waited < 4
    assert [m for m in a.messages if m.type == "eval.result"] == [result]
    a.run(5)  # the live simulation carries on
    assert a.world.status == "ok"


def test_do_nothing_always_included(live):
    a = live().run(30)
    results = a.evaluate_plan("p1", [retime_option()], horizon_s=60, timeout_s=60)

    assert [r.option_id for r in results] == ["do_nothing", "retime"]
    assert all(r.status == "ok" and r.plan_id == "p1" and r.horizon_s == 60 for r in results)
    nothing, retime = results
    assert nothing.equity == 0 and nothing.disruption == 0
    assert isinstance(retime.equity, float)
    assert [m for m in a.messages if m.type == "eval.result"] == results

    alone = a.evaluate_plan("p2", [], horizon_s=60, timeout_s=60)
    assert [r.option_id for r in alone] == ["do_nothing"]


def test_signal_state_survives_save_load(live):
    a = live().run(10)
    a.send("SIGNAL_RETIME", {"junction_id": SARJAPURA, "green_deltas": {"0": 10, "4": -10}, "duration_s": 120})
    for _ in range(100):
        a.run(1)
        if a.statuses():
            break
    assert a.statuses() == ["applied"]
    a.run(7)  # part-way through a phase of the new program
    other = next(t for t in a.conn.trafficlight.getIDList() if t != SARJAPURA)
    a.conn.trafficlight.setPhaseDuration(other, 13)  # a phase cut short, as a corridor does
    a.run(1)

    seen = a.inspect(DO_NOTHING, horizon_s=150, timeout_s=60, what={"signals": True})
    expected = []
    for _ in range(150):
        a.run(1)
        expected.append(a.signals())

    assert seen["status"] == "ok"
    assert seen["inspect"]["signals"] == expected
    assert a.statuses() == ["applied", "expired"]  # the retime ran out inside the window, in both


# Live changes that a saved state does not keep

def test_live_changes_carried_into_look_ahead(live, info, net):
    a = live().run(20)
    route = demo_route(a, info)
    works, flooded, blocked = route[2], route[4], route[len(route) // 2]
    a.injector.trigger({"type": "road_works", "id": "w1", "segment": works, "lanes": 1})
    a.injector.trigger({"type": "waterlogging", "id": "f1", "segment": flooded, "speed_kmh": 10})
    a.injector.trigger({"type": "crash", "id": "c1", "segment": CRASH_SEGMENT, "position": 0.7, "lanes": 2})
    a.injector.trigger(AMBULANCE)
    a.weather.set_rain(10)
    via = next(e for e in alternative(net, route[0], route[-1], banned={blocked}) if e not in route)
    a.send("DIVERSION", {"from_segment": blocked, "via": [via], "share": 1.0,
                         "classes": ["passenger", "motorcycle"], "until": 99999}, action_id="div")
    a.send("SPEED_ADVISORY", {"segments": route[:8], "speed_kmh": 18}, action_id="adv")
    for n in range(6):
        a.conn.route.add(f"route-extra{n}", route)
        a.conn.vehicle.add(f"extra{n}", f"route-extra{n}", typeID="car", departLane="best")
        a.run(5)

    lanes = [f"{s}_{i}" for s in (works, flooded) for i in range(a.conn.edge.getLaneNumber(s))]
    vehicles = sorted(a.conn.vehicle.getIDList())
    diverted = [v for v in vehicles if a.conn.vehicle.getAdaptedTraveltime(v, a.world.ts_sim, blocked) > 1e5]
    assert diverted
    lane_rules = {x: (a.conn.lane.getAllowed(x), a.conn.lane.getDisallowed(x), a.conn.lane.getMaxSpeed(x)) for x in lanes}
    driving = {v: _driving(a.conn, v) for v in vehicles}
    assert any(mode == 0 for mode, *_ in driving.values())  # the crashed cars

    what = {"lanes": lanes, "vehicles": vehicles, "adapted": [[v, blocked] for v in diverted],
            "positions": True, "active": True}
    seen = a.inspect(DO_NOTHING, horizon_s=60, timeout_s=60, what=what)
    a.run(60)

    assert seen["status"] == "ok", seen.get("detail")
    found = seen["inspect"]
    assert found["lanes"] == {x: (tuple(allowed), tuple(disallowed), speed) for x, (allowed, disallowed, speed) in lane_rules.items()}
    for vehicle, values in driving.items():
        assert found["vehicles"][vehicle] == pytest.approx(values), vehicle
    assert all(found["adapted"][v] > 1e5 for v in diverted)
    assert found["active"] == sorted(x["action_id"] for x in a.executor.active())
    # not exact positions: SUMO does not save the sublane model's lane-change state
    assert found["positions"].keys() == a.positions().keys()
    assert seen["ev_eta_s"] is not None


def _driving(conn, vehicle):
    v = conn.vehicle
    return (v.getLaneChangeMode(vehicle), v.getSpeedFactor(vehicle), v.getDecel(vehicle),
            v.getTau(vehicle), v.getMinGap(vehicle), v.getMaxSpeed(vehicle))


def test_conflicts_and_queues_match_live_run(live):
    a = live(profile="am_peak").run(60)
    seen = a.inspect(DO_NOTHING, horizon_s=120, timeout_s=60, what={})

    found = []
    sensors = Sensors(publish=found.append)
    sensors.attach(a.world)  # measures the live run from now on, as the copy does
    a.run(120)
    conflicts = sum(c.conflict_count for m in found if m.type == "safety.conflicts" for c in m.segments)
    conflicts += sum(c.conflict_count for c in sensors.drain_conflicts())
    queue = max(max(j.approach_queues.values(), default=0) for m in found if m.type == "road.state"
                for j in m.junctions.values())

    assert seen["status"] == "ok"
    assert conflicts > 0
    # Not exact: SUMO's saved state leaves out part of the sublane lane-change model's memory, so
    # right after loading a car can change lanes one step differently (seen with the real-data
    # demand, with and without the BMTC buses). The copy must still track the live run closely.
    assert abs(seen["conflicts"] - conflicts) <= max(1, round(0.05 * conflicts))
    assert abs(seen["queue_veh"] - queue) <= 1


# Failures are statuses

def test_failures_are_error_statuses(live):
    a = live().run(5)
    bad = option("bad", action("OPEN_ALL_SIGNALS", {}, "opt-bad"))
    result = a.evaluate("p1", bad, horizon_s=60, timeout_s=60)
    assert result.status == "error"
    assert "unknown action kind" in result.detail
    assert all(value is None for value in metrics(result).values())

    idle = Evaluator(publish=lambda message: None)
    try:
        result = asyncio.run(idle.evaluate("p2", retime_option(), horizon_s=60, timeout_s=5))
    finally:
        idle.close()
    assert result.status == "error"


def test_libsumo_error_fails_the_action_not_the_worker():
    """Workers drive SUMO through libsumo, whose error class is not traci's."""
    script = """
from world.executor import Executor
from world.actions.base import Running
from world.actions.diversion import Diversion
from world.messages import Action, ExecCommand
import libsumo

def boom(*args, **kwargs):
    raise libsumo.TraCIException("boom")

out = []
executor = Executor(publish=out.append)
command = ExecCommand(source="guard", ts_sim=0, decision_id="d", authorised_by="auto",
                      action=Action(kind="X", action_id="a", ttl_s=10, params={}))
executor._guarded(Running(executor, command), boom)

class Vehicles:
    getRoute = lambda self, v: ["e1", "e2"]
    getRouteIndex = lambda self, v: 0
    setAdaptedTraveltime = boom
    setVia = setRoute = lambda self, *args: None

class Conn:
    vehicle = Vehicles()

diversion = Diversion.__new__(Diversion)
diversion.ctx, diversion.avoid, diversion.via, diversion.rerouted = executor, "e2", ["e3"], set()
executor.conn = Conn()
print(out[-1].status, diversion._reroute("car1"))
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["failed", "0"]

    # libsumo must stay out of the live process: importing it swaps traci's error class.
    check = "import sys, world.evaluator; print('libsumo' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", check], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.stdout.split() == ["False"], done.stderr


def test_rain_keeps_the_braking_others_expect(live, tmp_path):
    """A saved state forgets that rain lowered `decel` only, not `apparentDecel`."""
    a = live()
    a.weather.set_rain(10)
    a.run(30)
    state = tmp_path / "state.xml"
    a.conn.simulation.saveState(str(state))
    copy = World(publish=lambda message: None)
    try:
        copy.start(seed=1, scenario="offpeak")
        copy.conn.simulation.loadState(str(state))
        weather = Weather(publish=lambda message: None)
        weather.adopt_state(a.weather.copy_state(), copy)
        vehicles = a.conn.vehicle.getIDList()
        assert vehicles
        for vehicle in vehicles:
            assert copy.conn.vehicle.getApparentDecel(vehicle) == pytest.approx(
                a.conn.vehicle.getApparentDecel(vehicle)), vehicle
    finally:
        copy.close()
