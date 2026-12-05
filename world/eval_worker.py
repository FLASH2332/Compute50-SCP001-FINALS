"""One look-ahead copy: loads the saved live state into a new SUMO and plays one option forward.

Runs in its own process (see world/evaluator.py). libsumo is imported only inside `serve`:
importing it replaces traci's error class, which must not happen in the live process.
"""

import pickle
import re
import time
from pathlib import Path
from xml.sax.saxutils import unescape

# Option actions run as if the Guard sent them and an operator approved them.
AUTHORISED_BY = "operator:look-ahead"


class _Copy:
    """Stands in for world.bridge.World, for the executor, weather and sensors."""

    def __init__(self, sim):
        self.conn = sim
        self.ts_sim = sim.simulation.getTime()
        self._listeners = []

    def on_start(self, listener):
        pass  # a copy is never reset

    def on_step(self, listener):
        self._listeners.append(listener)

    def step(self):
        self.conn.simulationStep()
        self.ts_sim = self.conn.simulation.getTime()
        for listener in self._listeners:
            listener(self)


class _Meter:
    """Measures one copy. Queues and conflicts come from the sensors, as live."""

    def __init__(self):
        self.queue = 0
        self.conflicts = 0

    def publish(self, message):
        if message.type == "road.state":
            for junction in message.junctions.values():
                self.queue = max(self.queue, max(junction.approach_queues.values(), default=0))
        elif message.type == "safety.conflicts":
            self.conflicts += sum(s.conflict_count for s in message.segments)

    def begin(self, copy, detected):
        sim = copy.conn
        self.start = copy.ts_sim
        self.delay = 0.0
        self.approach_delay = dict.fromkeys(detected, 0.0)
        self.arrived = {v: None for v in sim.vehicle.getIDList() if sim.vehicle.getVehicleClass(v) == "emergency"}
        self.approaches = {
            tls: sorted({lane.rsplit("_", 1)[0] for lane in sim.trafficlight.getControlledLanes(tls)} & set(detected))
            for tls in sim.trafficlight.getIDList()
        }

    def on_step(self, copy):
        vehicles = copy.conn.vehicle
        for vehicle in vehicles.getIDList():
            allowed = vehicles.getAllowedSpeed(vehicle)
            if allowed <= 0:
                continue
            lost = max(0.0, 1 - vehicles.getSpeed(vehicle) / allowed)
            self.delay += lost
            road = vehicles.getRoadID(vehicle)
            if road in self.approach_delay:
                self.approach_delay[road] += lost
        for vehicle in copy.conn.simulation.getArrivedIDList():
            if vehicle in self.arrived:
                self.arrived[vehicle] = copy.ts_sim - self.start

    def eta(self, horizon_s):
        if not self.arrived:
            return None
        if None in self.arrived.values():
            return float(horizon_s)
        return max(self.arrived.values())


def serve(conn):
    """Worker process: get ready, run one job sent over `conn`, send back the result, exit."""
    import libsumo

    from world.sensors import Sensors

    meter = _Meter()
    sensors = Sensors(publish=meter.publish)  # reads the network: done before the job arrives
    conn.send("ready")
    try:
        job = conn.recv()
    except (EOFError, OSError):
        return
    try:
        result = run(libsumo, sensors, meter, *job)
    except Exception as error:  # reported as a status, never raised to the evaluator
        result = {"status": "error", "detail": f"{type(error).__name__}: {error}"}
    conn.send(result)


def run(sim, sensors, meter, capture, actions, horizon_s, inspect):
    from world.executor import Executor
    from world.messages import Action, ExecCommand
    from world.network import sumo_args
    from world.weather import Weather

    started = time.monotonic()
    inspect = inspect or {}
    live = pickle.loads(capture)
    if live["profile"].startswith("net:"):  # serve() measured Silk Board; this copy runs a loaded network
        from world.net_loader import load
        sensors = load(live["profile"][4:]).make_sensors(meter.publish)
    args = list(sumo_args(live["profile"], live["seed"]))
    if live["programs"]:  # signal programs made at runtime, which the saved state refers to
        at = args.index("--additional-files") + 1
        args[at] = f"{args[at]},{live['programs']}"
    saved = _saved_vehicles(live["state"])
    if saved:  # vehicles from a saved state get no SSM device unless named
        args += ["--device.ssm.explicit", ",".join(saved)]
    sim.start(["sumo", *args, "--no-step-log", "--no-warnings", "--load-state", live["state"]])
    try:
        copy = _Copy(sim)
        _carry(sim, live)
        results = []
        executor = Executor(publish=results.append)
        executor.attach(copy)
        if live["actions"]:
            executor.adopt_actions(live["actions"], copy.ts_sim)
        weather = Weather(publish=lambda message: None)
        weather.attach(copy)
        if live["weather"]:
            weather.adopt_state(live["weather"], copy)
        sensors.attach(copy)
        meter.begin(copy, sensors.detected)
        copy.on_step(meter.on_step)
        seen = _inspect_start(sim, copy, inspect)

        mine = []
        for params in actions:
            action = Action(**params)
            executor.handle(ExecCommand(
                source="guard", ts_sim=copy.ts_sim, decision_id="look-ahead",
                authorised_by=AUTHORISED_BY, action=action,
            ))
            mine.append((action.action_id, executor.action(action.action_id)))
        problem = _problem(results, mine)
        if problem:
            return {"status": "error", "detail": problem}

        signals = []
        for _ in range(int(horizon_s)):
            copy.step()
            if inspect.get("signals"):
                tl = sim.trafficlight
                signals.append({t: (tl.getProgram(t), tl.getPhase(t)) for t in tl.getIDList()})
        problem = _problem(results, mine)
        if problem:
            return {"status": "error", "detail": problem}

        meter.conflicts += sum(c.conflict_count for c in sensors.drain_conflicts())
        _inspect_end(sim, executor, seen, inspect, signals)
        return {
            "status": "ok",
            "detail": "",
            "delay_s": meter.delay,
            "queue_veh": meter.queue,
            "conflicts": meter.conflicts,
            "ev_eta_s": meter.eta(horizon_s),
            "disruption": sum(len(getattr(a, "rerouted", ())) for _, a in mine),
            "approach_delay": meter.approach_delay,
            "approaches": meter.approaches,
            "inspect": seen,
            "wall_s": time.monotonic() - started,
        }
    finally:
        sim.close()


def _saved_vehicles(state):
    """Every vehicle in a saved state: on the road, waiting to enter, or loaded for later."""
    text = Path(state).read_text(encoding="utf-8")
    return [unescape(v) for v in re.findall(r'<vehicle id="([^"]*)"', text)]


def _carry(sim, live):
    """Re-apply live TraCI changes that the saved state does not hold."""
    for lane, (allowed, disallowed, speed) in live["lanes"].items():
        if allowed:
            sim.lane.setAllowed(lane, allowed)
        else:
            sim.lane.setDisallowed(lane, disallowed)
        sim.lane.setMaxSpeed(lane, speed)
    present = set(sim.vehicle.getIDList())
    for vehicle, mode in live["lane_change_modes"].items():
        if vehicle in present:
            sim.vehicle.setLaneChangeMode(vehicle, mode)


def _problem(results, mine):
    """Why one of the option's actions did not run, if it did not."""
    ids = {action_id for action_id, _ in mine}
    for result in results:
        if result.action_id in ids and result.status in ("refused", "failed"):
            return f"{result.action_id} {result.status}: {result.detail}"
    return ""


def _inspect_start(sim, copy, inspect):
    """What a test or a person asked to see of the copy as it starts."""
    seen = {}
    v = sim.vehicle
    if "lanes" in inspect:
        seen["lanes"] = {x: (sim.lane.getAllowed(x), sim.lane.getDisallowed(x), sim.lane.getMaxSpeed(x))
                         for x in inspect["lanes"]}
    if "vehicles" in inspect:
        present = set(v.getIDList())
        seen["vehicles"] = {
            x: (v.getLaneChangeMode(x), v.getSpeedFactor(x), v.getDecel(x), v.getTau(x), v.getMinGap(x), v.getMaxSpeed(x))
            for x in inspect["vehicles"] if x in present
        }
    if "adapted" in inspect:
        seen["adapted"] = {x: v.getAdaptedTraveltime(x, copy.ts_sim, edge) for x, edge in inspect["adapted"]}
    return seen


def _inspect_end(sim, executor, seen, inspect, signals):
    if inspect.get("signals"):
        seen["signals"] = signals
    if inspect.get("positions"):
        seen["positions"] = {x: tuple(sim.vehicle.getPosition(x)) for x in sim.vehicle.getIDList()}
    if inspect.get("active"):
        seen["active"] = sorted(a["action_id"] for a in executor.active())
