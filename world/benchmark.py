"""Benchmark of signal-control baselines, and the no-system twin for the KPI strip.

    uv run python -m world.benchmark        # rewrites data/results/

Every controller runs the same scenario with the same seed. All numbers are SIM.
"""

import csv
import math
import multiprocessing
import statistics
from concurrent.futures import ProcessPoolExecutor

from world.bridge import World
from world.injector import Injector, load_scenario
from world.messages import SystemHealth, TwinKpi
from world.network import CONFIG, ROOT
from world.signal_control import CONTROLLERS
from world.ssm import ConflictTracker
from world.weather import Weather

SETTINGS = CONFIG["benchmark"]
RESULTS = ROOT / "data" / "results"
FLOW_CONTROLLERS = ("fixed_time", "actuated", "max_pressure")
EMERGENCY_CONTROLLERS = ("fixed_time", "green_corridor")
METRICS = ("travel_time_s", "delay_s", "stops", "queue_veh", "throughput_veh", "conflicts", "pet_events")
EMERGENCY_METRICS = ("ambulance_s", "cross_delay_s")
HALT_MPS = 0.1
TTC_S = CONFIG["sensors"]["ttc_threshold_s"]
KPI_EVERY_S = CONFIG["sensors"]["state_every_s"]


class _Meter:
    """Truth measurements of one run, read from the simulation after each step."""

    def __init__(self, world, cross_roads):
        self.world = world
        self.cross_roads = cross_roads
        self.loaded = 0
        self.departed = {}  # vehicle -> time it entered
        self.trips = []
        self.arrivals = 0
        self.steps = self.halting = self.stops = 0
        self.lost = self.cross_lost = 0.0
        self.seen, self.stopped, self.pet = set(), set(), set()
        self.conflicts = 0
        self.edge = {}  # vehicle -> last non-internal road, as the sensors place it
        self.tracker = ConflictTracker(TTC_S)
        self.emergency = {}  # vehicle -> [entered, arrived or None]

    def step(self, counting):
        sim, vehicles, now = self.world.conn.simulation, self.world.conn.vehicle, self.world.ts_sim
        self.loaded += len(sim.getLoadedIDList())
        for vehicle in sim.getDepartedIDList():
            self.departed[vehicle] = now
            if vehicles.getVehicleClass(vehicle) == "emergency":
                self.emergency[vehicle] = [now, None]
        for vehicle in sim.getArrivedIDList():
            if vehicle in self.emergency:
                self.emergency[vehicle][1] = now
            if counting:
                self.arrivals += 1
                if vehicle in self.departed:
                    self.trips.append(now - self.departed[vehicle])
        roads = {}
        crossing = any(arrived is None for _, arrived in self.emergency.values())
        for vehicle in vehicles.getIDList():
            road = vehicles.getRoadID(vehicle)
            if not road.startswith(":"):
                self.edge[vehicle] = road
            if vehicle in self.edge:
                roads[vehicle] = self.edge[vehicle]
            speed, allowed = vehicles.getSpeed(vehicle), vehicles.getAllowedSpeed(vehicle)
            lost = max(0.0, 1 - speed / allowed) if allowed > 0 else 0.0
            if counting and crossing and road in self.cross_roads:
                self.cross_lost += lost
            halted = speed < HALT_MPS
            if counting:
                self.seen.add(vehicle)
                self.lost += lost
                self.halting += halted
                self.stops += halted and vehicle not in self.stopped
                pet = vehicles.getParameter(vehicle, "device.ssm.minPET")
                if pet and float(pet) < TTC_S:
                    self.pet.add(vehicle)
            if halted:
                self.stopped.add(vehicle)
            else:
                self.stopped.discard(vehicle)
        self.tracker.sample(self.world.conn, roads)
        found = self.tracker.drain()
        if counting:
            self.steps += 1
            self.conflicts += sum(s.conflict_count for s in found)

    def result(self):
        vehicles = max(1, len(self.seen))
        row = {
            "loaded": self.loaded,
            "travel_time_s": statistics.fmean(self.trips) if self.trips else math.nan,
            "delay_s": self.lost / vehicles,
            "stops": self.stops / vehicles,
            "queue_veh": self.halting / max(1, self.steps),
            "throughput_veh": self.arrivals,
            "conflicts": self.conflicts,
            "pet_events": len(self.pet),  # vehicles with a post-encroachment time below the threshold
        }
        # an ambulance still on its way counts the time it has had so far
        times = [(end if end is not None else self.world.ts_sim) - start for start, end in self.emergency.values()]
        row["ambulance_s"] = statistics.fmean(times) if times else 0.0
        row["ambulance_arrived"] = all(end is not None for _, end in self.emergency.values()) and bool(times)
        row["cross_delay_s"] = self.cross_lost
        return row


def _ambulances(scenario):
    return [e for e in scenario["events"] if e["type"] == "ambulance"]


def _cross_roads(world, scenario):
    """Approaches crossing the ambulance's way at the signals it passes."""
    found = set()
    conn = world.conn
    for event in _ambulances(scenario):
        route = set(conn.simulation.findRoute(event["from"], event["to"], vType="car").edges)
        for junction in conn.trafficlight.getIDList():
            approaches = {lane.rsplit("_", 1)[0] for lane in conn.trafficlight.getControlledLanes(junction)}
            if approaches & route:
                found |= approaches - route
    return found


def _without_sensor_faults(script):
    """These runs attach no sensors, so there is nothing to make faulty or to clear."""
    faults = {e["id"] for e in script["events"] if e["type"] == "sensor_fault"}
    events = [e for e in script["events"]
              if e["type"] != "sensor_fault" and not (e["type"] == "clear" and e["target"] in faults)]
    return {**script, "events": events}


def run_one(scenario, controller, seed, seconds, warmup_s):
    """One seeded run of a scenario (a name) under one controller. Metrics skip the warm-up."""
    script = _without_sensor_faults({**load_scenario(scenario), "seed": seed})
    world = World(publish=lambda message: None)
    injector = Injector(world)
    Weather(publish=lambda message: None, injector=injector).attach(world)
    try:
        injector.load(script)
        control = CONTROLLERS[controller]()
        control.start(world)
        meter = _Meter(world, _cross_roads(world, script))
        for step in range(warmup_s + seconds):
            world.step()
            control.step(world)
            meter.step(counting=step >= warmup_s)
        return {"scenario": scenario, "controller": controller, "seed": seed, **meter.result()}
    finally:
        world.close()


def _run_job(job):
    return run_one(**job)


def run(scenarios=None, seeds=None, seconds=None, warmup_s=None, workers=None):
    """Every scenario x controller x seed, in parallel processes. Returns one row per run."""
    scenarios = scenarios or SETTINGS["scenarios"]
    seeds = seeds or SETTINGS["seeds"]
    seconds = seconds or SETTINGS["seconds"]
    warmup_s = SETTINGS["warmup_s"] if warmup_s is None else warmup_s
    jobs = []
    for scenario in scenarios:
        names = list(FLOW_CONTROLLERS)
        if _ambulances(load_scenario(scenario)):
            names += [c for c in EMERGENCY_CONTROLLERS if c not in names]
        jobs += [
            {"scenario": scenario, "controller": c, "seed": s, "seconds": seconds, "warmup_s": warmup_s}
            for c in names for s in seeds
        ]
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=workers or SETTINGS["workers"], mp_context=context) as pool:
        return list(pool.map(_run_job, jobs))


def summarise(rows):
    """(scenario, controller, metric) -> (mean, standard deviation, runs)."""
    emergencies = {r["scenario"] for r in rows if r["controller"] == "green_corridor"}
    values = {}
    for row in rows:
        names = METRICS if row["controller"] in FLOW_CONTROLLERS else ()
        if row["scenario"] in emergencies and row["controller"] in EMERGENCY_CONTROLLERS:
            names += EMERGENCY_METRICS
        for name in names:
            values.setdefault((row["scenario"], row["controller"], name), []).append(row[name])
    return {
        key: (statistics.fmean(v), statistics.stdev(v) if len(v) > 1 else 0.0, len(v))
        for key, v in values.items()
    }


def _table(summary, metrics):
    pairs = sorted({(s, c) for s, c, m in summary if m in metrics})
    lines = [f"| scenario | controller | {' | '.join(metrics)} |", "| --- " * (len(metrics) + 2) + "|"]
    for scenario, controller in pairs:
        cells = []
        for metric in metrics:
            mean, std, _ = summary[scenario, controller, metric]
            cells.append(f"{mean:.1f} ± {std:.1f}")
        lines.append(f"| {scenario} | {controller} | {' | '.join(cells)} |")
    return "\n".join(lines)


def report(rows):
    """The results as Markdown. Losses are reported like wins."""
    summary = summarise(rows)
    runs = max(n for _, _, n in summary.values())
    parts = [
        "# Benchmark (SIM)",
        f"Mean ± standard deviation over {runs} seeds. Every controller got the same seeds and demand.",
        "Not run: full system, and full system without LLM (needs the decision and coordination "
        "modules). We cannot compare against SCATS or Surtrac.",
        "## Flow and safety",
        _table(summary, METRICS),
    ]
    if any(m in EMERGENCY_METRICS for _, _, m in summary):
        late = sum(1 for r in rows if r["controller"] in EMERGENCY_CONTROLLERS
                   and r["ambulance_s"] and not r["ambulance_arrived"])
        parts += [
            "## Emergency vehicle",
            _table(summary, EMERGENCY_METRICS),
            f"Runs where the ambulance had not arrived when the run ended: {late} "
            "(its time so far is counted).",
        ]
    return "\n\n".join(parts) + "\n"


def write_results(rows, folder=RESULTS):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "benchmark.md").write_text(report(rows), encoding="utf-8")
    with open(folder / "benchmark_runs.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


# The no-system twin


def _kpis(world, arrived):
    vehicles = world.conn.vehicle
    speeds = [vehicles.getSpeed(v) for v in vehicles.getIDList()]
    return {
        "vehicles": len(speeds),
        "mean_speed_mps": sum(speeds) / len(speeds) if speeds else 0.0,
        "halting_veh": sum(s < HALT_MPS for s in speeds),
        "arrived": arrived,
    }


class Twin:
    """The same scenario, seed and events as the live world, but no command ever reaches it.

    Publishes twin.kpi. If running two simulations is too slow, pass `series` from
    `record_twin` and the recorded side is played back instead.

    The twin is only a display: if it fails, it stops and reports `degraded` on system.health,
    and the live world carries on.
    """

    def __init__(self, publish, series=None):
        self._publish = publish
        if series:  # JSON turns the time keys into strings
            series = {**series, "points": {float(t): v for t, v in series["points"].items()}}
        self._series = series
        self.world = None
        self.world_stopped_at = None  # twin sim time at which it failed
        self._injector = None
        self._failed = False

    def attach(self, world, injector=None):
        """Call before the world starts."""
        world.on_start(self._on_start)
        world.on_step(lambda live: self._safely(live.ts_sim, self._on_step, live))
        if injector:
            injector.on_event(self._on_event)

    def close(self):
        if self.world:
            self.world.close()
            self.world = None

    def _safely(self, ts_sim, work, *args):
        if self._failed:
            return
        try:
            work(*args)
        except Exception as error:
            self._failed = True
            self.world_stopped_at = self.world.ts_sim if self.world else ts_sim
            self._publish(SystemHealth(
                source="world", module="twin", ts_sim=ts_sim, status="degraded",
                detail=f"twin stopped: {type(error).__name__}: {error}",
            ))
            try:
                self.close()
            except Exception:
                self.world = None  # nothing more to do with it

    def _on_start(self, live):
        self._failed = False
        self._arrived = {"live": 0, "twin": 0}
        self._waiting = []  # (time, event) the twin has not reached yet
        self._begin = live.ts_sim
        if self._series:
            wanted = (self._series["scenario"], self._series["seed"])
            if wanted != (live.scenario, live.seed):
                raise ValueError(f"precomputed twin is for {wanted}, not {(live.scenario, live.seed)}")
            return
        self._safely(live.ts_sim, self._start_world, live.seed, live.scenario)

    def _start_world(self, seed, scenario):
        if self.world is None:
            self.world = World(publish=lambda message: None)
            self._injector = Injector(self.world)
            Weather(publish=lambda message: None, injector=self._injector).attach(self.world)
        self.world.start(seed=seed, scenario=scenario)

    def _on_event(self, ts_sim, event):
        if self.world is None or event["type"] == "sensor_fault":  # the twin has no sensors
            return
        self._waiting.append((ts_sim, event))
        self._safely(ts_sim, self._apply_due)

    def _apply_due(self):
        while self._waiting and self._waiting[0][0] <= self.world.ts_sim:
            _, event = self._waiting.pop(0)
            try:
                self._injector.trigger(event)
            except ValueError:
                pass  # e.g. clearing a sensor fault the twin never had

    def _on_step(self, live):
        self._arrived["live"] += len(live.conn.simulation.getArrivedIDList())
        if self.world:
            self.world.step()
            self._arrived["twin"] += len(self.world.conn.simulation.getArrivedIDList())
            self._apply_due()
        offset = live.ts_sim - self._begin
        if offset % KPI_EVERY_S:
            return
        if self.world:
            twin, label = _kpis(self.world, self._arrived["twin"]), "live, same seed"
        else:
            twin, label = self._series["points"].get(offset), "precomputed, same seed"
            if twin is None:
                return  # past the end of the recording
        self._publish(TwinKpi(
            source="world", ts_sim=live.ts_sim, label=label,
            live=_kpis(live, self._arrived["live"]), twin=twin,
        ))


def record_twin(scenario, seconds):
    """Run a scenario (name or dict) alone and keep its KPIs, for `Twin(series=...)`."""
    script = load_scenario(scenario) if isinstance(scenario, str) else scenario
    script = _without_sensor_faults(script)
    world = World(publish=lambda message: None)
    injector = Injector(world)
    Weather(publish=lambda message: None, injector=injector).attach(world)
    points, arrived = {}, 0
    try:
        injector.load(script)
        begin = world.ts_sim
        for _ in range(seconds):
            world.step()
            arrived += len(world.conn.simulation.getArrivedIDList())
            if (world.ts_sim - begin) % KPI_EVERY_S == 0:
                points[world.ts_sim - begin] = _kpis(world, arrived)
    finally:
        world.close()
    return {"scenario": script["profile"], "seed": script["seed"], "points": points}


if __name__ == "__main__":
    results = run()
    write_results(results)
    print(report(results))
