"""Scenario events: scripted from world/scenarios/*.yaml or triggered by hand."""

from pathlib import Path

import yaml
from traci.exceptions import TraCIException

from world.actions.base import lane_open, lanes

SCENARIO_DIR = Path(__file__).resolve().parent / "scenarios"


def scenario_names():
    return sorted(p.stem for p in SCENARIO_DIR.glob("*.yaml"))


def load_scenario(name):
    return yaml.safe_load((SCENARIO_DIR / f"{name}.yaml").read_text(encoding="utf-8"))


class Injector:
    """Events are dicts with a `type`; those that can be cleared also carry an `id`.

    Anything wrong with an event raises ValueError before the simulation is touched.
    """

    def __init__(self, world, sensors=None):
        self._world = world
        self._sensors = sensors
        self._script = []
        self._listeners = []
        self._reset(world)
        world.on_start(self._reset)
        world.on_step(self._on_step)

    def load(self, scenario):
        """Start the world on a scenario (a name, or a dict shaped like the YAML)."""
        if isinstance(scenario, str):
            scenario = load_scenario(scenario)
        self._script = sorted(scenario["events"], key=lambda e: e["at"])
        self._world.start(seed=scenario["seed"], scenario=scenario["profile"])

    def on_event(self, listener):
        """Call `listener(ts_sim, event)` after each event is applied."""
        self._listeners.append(listener)

    def trigger(self, event):
        """Apply one event now. Used by the demo buttons and by scripted scenarios."""
        event = {k: v for k, v in event.items() if k != "at"}
        handler = getattr(self, f"_do_{event.get('type')}", None)
        if handler is None:
            raise ValueError(f"unknown event type {event.get('type')!r}")
        if event["type"] != "clear" and event.get("id") in self._ids:
            raise ValueError(f"event id {event['id']!r} already used")
        try:
            handler(event)
        except KeyError as missing:
            raise ValueError(f"{event['type']} event: missing or unknown {missing}") from None
        except TraCIException as error:
            raise ValueError(f"{event['type']} event: {error}") from None
        if "id" in event:
            self._ids.add(event["id"])
        self.timeline.append((self._world.ts_sim, event))
        for listener in self._listeners:
            listener(self._world.ts_sim, event)

    def spawned(self, event_id):
        """How many vehicles a surge has sent so far."""
        return self._spawned.get(event_id, 0)

    def _reset(self, world):
        self._begin = world.ts_sim
        self.pending = list(self._script)
        self.timeline = []
        self.rain_mm_h = 0
        self._ids = set()
        self._undo = {}  # event id -> function that reverses it
        self._surges = []  # [id, route, vehicles left, interval, next time]
        self._spawned = {}

    def _on_step(self, world):
        while self.pending and world.ts_sim - self._begin >= self.pending[0]["at"]:
            self.trigger(self.pending.pop(0))
        for surge in self._surges:
            event_id, route, left, interval, due = surge
            while left and world.ts_sim >= due:
                self._spawned[event_id] = self.spawned(event_id) + 1
                self._add(f"surge-{event_id}-{self.spawned(event_id)}", route, "car")
                left, due = left - 1, due + interval
            surge[2], surge[4] = left, due

    # Helpers

    def _passenger_lanes(self, segment):
        conn = self._world.conn
        if segment.startswith(":") or segment not in conn.edge.getIDList():
            raise ValueError(f"unknown segment {segment!r}")
        return [lane for lane in lanes(conn, segment) if lane_open(conn, lane)]

    def _route(self, start, goal):
        for segment in (start, goal):
            self._passenger_lanes(segment)
        edges = self._world.conn.simulation.findRoute(start, goal, vType="car").edges
        if not edges:
            raise ValueError(f"no route from {start!r} to {goal!r}")
        return list(edges)

    def _add(self, vehicle, route, type_id):
        conn = self._world.conn
        conn.route.add(f"route-{vehicle}", route)
        conn.vehicle.add(vehicle, f"route-{vehicle}", typeID=type_id, departLane="best")

    def _stop_vehicles(self, event, count):
        """Park `count` vehicles side by side on a segment until the event is cleared."""
        conn = self._world.conn
        segment, event_id = event["segment"], event["id"]
        usable = self._passenger_lanes(segment)
        if not usable:
            raise ValueError(f"segment {segment!r} has no open lane")
        position = float(event.get("position", 0.6))
        if not 0 < position < 1:
            raise ValueError("position is a fraction of the segment, between 0 and 1")
        names = []
        for n, lane in enumerate(usable[:count]):
            vehicle = f"{event['type']}-{event_id}-{n}"
            metres = position * conn.lane.getLength(lane)
            self._add(vehicle, [segment], "car")
            conn.vehicle.moveTo(vehicle, lane, metres)
            conn.vehicle.setLaneChangeMode(vehicle, 0)
            # a "stop" (rather than speed 0) is never teleported away as stuck
            conn.vehicle.setStop(vehicle, segment, pos=metres + 0.5, laneIndex=int(lane.rsplit("_", 1)[1]), duration=1e6)
            names.append(vehicle)

        def remove():
            present = set(conn.vehicle.getIDList())
            for vehicle in names:
                if vehicle in present:
                    conn.vehicle.remove(vehicle)

        self._undo[event_id] = remove

    # One method per event type

    def _do_crash(self, event):
        self._stop_vehicles(event, int(event.get("lanes", 2)))

    def _do_breakdown(self, event):
        self._stop_vehicles(event, 1)

    def _do_road_works(self, event):
        conn = self._world.conn
        event_id = event["id"]
        closed = self._passenger_lanes(event["segment"])[: int(event.get("lanes", 1))]
        before = [(x, conn.lane.getAllowed(x), conn.lane.getDisallowed(x)) for x in closed]
        for lane in closed:
            conn.lane.setAllowed(lane, ["authority"])

        def reopen():
            for lane, allowed, disallowed in before:
                if allowed:
                    conn.lane.setAllowed(lane, allowed)
                else:
                    conn.lane.setDisallowed(lane, disallowed)

        self._undo[event_id] = reopen

    def _do_waterlogging(self, event):
        conn = self._world.conn
        event_id = event["id"]
        flooded = self._passenger_lanes(event["segment"])
        before = [(x, conn.lane.getMaxSpeed(x)) for x in flooded]
        for lane, speed in before:
            conn.lane.setMaxSpeed(lane, min(speed, float(event.get("speed_kmh", 10)) / 3.6))

        def drain():
            for lane, speed in before:
                conn.lane.setMaxSpeed(lane, speed)

        self._undo[event_id] = drain

    def _do_rain(self, event):
        """Recorded and announced only; A5 turns it into driving behaviour."""
        self.rain_mm_h = float(event["rain_mm_h"])

    def _do_ambulance(self, event):
        conn = self._world.conn
        route = self._route(event["from"], event["to"])
        if event["id"] in conn.vehicle.getIDList():
            raise ValueError(f"vehicle {event['id']!r} already exists")
        if "ambulance" not in conn.vehicletype.getIDList():
            conn.vehicletype.copy("car", "ambulance")
            conn.vehicletype.setVehicleClass("ambulance", "emergency")
        self._add(event["id"], route, "ambulance")
        conn.vehicle.setParameter(event["id"], "priority", str(event.get("priority", 1)))

    def _do_surge(self, event):
        route = self._route(event["from"], event["to"])
        count = int(event["count"])
        interval = float(event["over_s"]) / count
        self._surges.append([event["id"], route, count, interval, self._world.ts_sim])

    def _do_sensor_fault(self, event):
        if self._sensors is None:
            raise ValueError("no sensors are attached to this injector")
        segment, mode, event_id = event["segment"], event["mode"], event["id"]
        faults = {
            "drop": lambda: self._sensors.drop(segment),
            "freeze": lambda: self._sensors.freeze(segment),
            "noise": lambda: self._sensors.noise(segment, float(event["value"])),
            "delay": lambda: self._sensors.delay(segment, float(event["value"])),
        }
        faults[mode]()
        self._undo[event_id] = lambda: self._sensors.restore(segment)

    def _do_clear(self, event):
        undo = self._undo.pop(event["target"], None)
        if undo is None:
            raise ValueError(f"nothing active with id {event['target']!r}")
        undo()
