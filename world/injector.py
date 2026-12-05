"""Scenario events: scripted from world/scenarios/*.yaml or triggered by hand."""

import hashlib
import logging
from pathlib import Path

import yaml
from traci.exceptions import TraCIException

from world.actions.base import lane_open, lanes
from world.messages import ObsReport

log = logging.getLogger("world.injector")
SCENARIO_DIR = Path(__file__).resolve().parent / "scenarios"
NO_END_S = 1e9
# what an advisory kind does in SUMO: lanes closed (None = every passenger lane), speed cap, or nothing
ADVISORY_KINDS = ("closure", "lane_closure", "roadworks", "waterlogging", "pothole", "event")
LANES_CLOSED = {"closure": None, "lane_closure": 1, "roadworks": 1}


def scenario_names():
    return sorted(p.stem for p in SCENARIO_DIR.glob("*.yaml"))


def resolve_scenario(name):
    """A scenario's file id (e.g. "S02") from its id or its readable `name:` (e.g. "crash-hosur-road").

    Anything else is returned unchanged (a demand profile, or a `<net>/<event>` scenario)."""
    if (SCENARIO_DIR / f"{name}.yaml").exists():
        return name
    for path in SCENARIO_DIR.glob("*.yaml"):
        if yaml.safe_load(path.read_text(encoding="utf-8")).get("name") == name:
            return path.stem
    return name


def scenario_titles():
    """{file id: readable name} for the Silk Board scenarios."""
    return {name: load_scenario(name).get("name", name) for name in scenario_names()}


def load_scenario(name):
    return yaml.safe_load((SCENARIO_DIR / f"{resolve_scenario(name)}.yaml").read_text(encoding="utf-8"))


class Injector:
    """Events are dicts with a `type`; those that can be cleared also carry an `id`.

    Anything wrong with an event raises ValueError before the simulation is touched.
    """

    def __init__(self, world, sensors=None, publish=None):
        self._world = world
        self._sensors = sensors
        self._publish = publish or getattr(world, "_publish", None)  # the world's own, for `report` events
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
        self._advisories = []  # [key, kind, segment, lanes, from_s, to_s, undo or None]

    def advise(self, key, kind, segment, from_s, to_s=NO_END_S, lanes=None, speed_kmh=10):
        """An advisory's effect on SUMO: from `from_s` until `to_s` (sim time) or until `clear` of `key`.

        closure closes every passenger lane, lane_closure `lanes` (default 1), roadworks one;
        waterlogging caps speed; pothole and event change nothing.
        """
        count = LANES_CLOSED.get(kind, 0)
        if kind in ("lane_closure", "roadworks") and lanes is not None:
            count = int(lanes)
        if kind not in ADVISORY_KINDS:
            raise ValueError(f"unknown advisory kind {kind!r}")
        self._passenger_lanes(segment)  # an unknown segment is refused now, not at from_s
        entry = [key, kind, segment, count, float(from_s), float(to_s), None, float(speed_kmh)]
        self._advisories.append(entry)
        self._undo[key] = lambda: self._end_advisory(entry)
        self._tick_advisories()

    def _end_advisory(self, entry):
        if entry in self._advisories:
            self._advisories.remove(entry)
        if entry[6]:
            entry[6]()
            entry[6] = None

    def _tick_advisories(self):
        now = self._world.ts_sim
        for entry in list(self._advisories):
            key, kind, segment, count, from_s, to_s, undo, speed_kmh = entry
            if now >= to_s:
                self._end_advisory(entry)
            elif undo is None and now >= from_s:
                try:
                    if kind in LANES_CLOSED:
                        entry[6] = self._close_lanes(segment, count)
                    elif kind == "waterlogging":
                        entry[6] = self._slow_lanes(segment, speed_kmh)
                    else:
                        entry[6] = lambda: None
                except (ValueError, TraCIException) as error:
                    log.warning("advisory %s on %s has no effect on the simulation: %s", key, segment, error)
                    entry[6] = lambda: None

    def _on_step(self, world):
        while self.pending and world.ts_sim - self._begin >= self.pending[0]["at"]:
            self.trigger(self.pending.pop(0))
        self._tick_advisories()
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

    def _close_lanes(self, segment, count=None):
        """Allow only `authority` on the first `count` open passenger lanes (all if None); returns the undo."""
        conn = self._world.conn
        closed = self._passenger_lanes(segment)
        closed = closed if count is None else closed[:count]
        before = [(x, conn.lane.getAllowed(x), conn.lane.getDisallowed(x)) for x in closed]
        for lane in closed:
            conn.lane.setAllowed(lane, ["authority"])

        def reopen():
            for lane, allowed, disallowed in before:
                if allowed:
                    conn.lane.setAllowed(lane, allowed)
                else:
                    conn.lane.setDisallowed(lane, disallowed)

        return reopen

    def _slow_lanes(self, segment, speed_kmh):
        """Cap every passenger lane's speed; returns the undo."""
        conn = self._world.conn
        before = [(x, conn.lane.getMaxSpeed(x)) for x in self._passenger_lanes(segment)]
        for lane, speed in before:
            conn.lane.setMaxSpeed(lane, min(speed, float(speed_kmh) / 3.6))

        def drain():
            for lane, speed in before:
                conn.lane.setMaxSpeed(lane, speed)

        return drain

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
        self._undo[event["id"]] = self._close_lanes(event["segment"], int(event.get("lanes", 1)))

    def _do_waterlogging(self, event):
        self._undo[event["id"]] = self._slow_lanes(event["segment"], event.get("speed_kmh", 10))

    def _do_advisory(self, event):
        """A police or authority advisory from a scenario; the restriction itself is published by data.context."""
        event["text"]  # required: the restriction quotes it
        now = self._world.ts_sim
        end = NO_END_S if "duration_s" not in event else now + float(event["duration_s"])
        self.advise(event["id"], event["kind"], event["segment"], now, end,
                    lanes=event.get("lanes"), speed_kmh=event.get("speed_kmh", 10))

    def _do_report(self, event):
        """A citizen report from a scenario, as the console or the bot would publish it."""
        if self._publish is None:
            raise ValueError("this injector has no way to publish")
        sender = event.get("sender", "scenario")
        self._publish(ObsReport(
            source="world", ts_sim=self._world.ts_sim, report_id=event["id"], raw_text=event["text"],
            reporter_hash=hashlib.sha256(f"scenario:{sender}".encode()).hexdigest(), channel="scenario",
            provenance="SYNTHETIC"))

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
