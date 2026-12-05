"""Simulated sensors: detectors on junction approaches, GPS probes, fault switches."""

import hashlib
import random
import xml.etree.ElementTree as ET
from collections import deque

import sumolib

from world.messages import (
    JunctionState, ObsEmergency, RoadState, SafetyConflicts, SegmentState,
)
from world.network import CONFIG, DETECTORS_FILE, NET_FILE
from world.ssm import ConflictTracker
from world.state import Window, level_of_service

SETTINGS = CONFIG["sensors"]
STATE_EVERY_S = SETTINGS["state_every_s"]
CONFLICTS_EVERY_S = SETTINGS["conflicts_every_s"]
PROBE_QUALITY = 0.5


def _detectors(detectors_file=DETECTORS_FILE):
    """segment id -> (area detector ids, loop ids, detector length in km)."""
    found = {}
    for element in ET.parse(detectors_file).getroot():
        segment = element.get("lane").rsplit("_", 1)[0]
        entry = found.setdefault(segment, ([], [], []))
        if element.tag == "laneAreaDetector":
            entry[0].append(element.get("id"))
            entry[2].append((float(element.get("endPos")) - float(element.get("pos"))) / 1000)
        else:
            entry[1].append(element.get("id"))
    return {s: (areas, loops, max(km)) for s, (areas, loops, km) in sorted(found.items())}


class Sensors:
    """Faults are keyed by segment id: one detector group per segment."""

    def __init__(self, publish, seed=0, probe_share=None, ttc_threshold_s=None, net_file=NET_FILE,
                 detectors_file=DETECTORS_FILE):
        """`net_file` and `detectors_file` name another network (see world/net_loader.py)."""
        self._publish = publish
        self._seed = seed
        self._probe_share = SETTINGS["probe_share"] if probe_share is None else probe_share
        self._threshold = SETTINGS["ttc_threshold_s"] if ttc_threshold_s is None else ttc_threshold_s
        self._detectors = _detectors(detectors_file)
        net = sumolib.net.readNet(str(net_file))
        self._free_speed = {e.getID(): e.getSpeed() for e in net.getEdges()}
        self.detected = list(self._detectors)
        self._upstream = {s: self._chain(net, s) for s in self._detectors}
        self._dropped, self._frozen, self._noise, self._delay = set(), {}, {}, {}
        self._clear(0)

    def attach(self, world):
        world.on_step(self.on_step)

    def _chain(self, net, segment):
        """A segment and the detected pieces of road feeding straight into it."""
        chain = [segment]
        while True:
            before = [e.getID() for e in net.getEdge(chain[-1]).getIncoming() if e.allows("passenger")]
            if len(before) != 1 or before[0] not in self._detectors or before[0] in chain:
                return chain
            chain.append(before[0])

    # Fault switches

    def drop(self, segment_id):
        self._check(segment_id)
        self._dropped.add(segment_id)

    def freeze(self, segment_id):
        self._check(segment_id)
        self._frozen[segment_id] = self._last[segment_id]

    def noise(self, segment_id, sigma_mps):
        self._check(segment_id)
        self._noise[segment_id] = sigma_mps

    def delay(self, segment_id, seconds):
        self._check(segment_id)
        self._delay[segment_id] = seconds

    def restore(self, segment_id):
        self._check(segment_id)
        self._dropped.discard(segment_id)
        for fault in (self._frozen, self._noise, self._delay):
            fault.pop(segment_id, None)

    def drain_conflicts(self):
        """Conflicts counted since the last safety.conflicts message, now cleared."""
        return self._conflicts.drain()

    def _check(self, segment_id):
        if segment_id not in self._detectors:
            raise KeyError(f"no detector on segment {segment_id!r}")

    # Sampling

    def on_step(self, world):
        now, conn = world.ts_sim, world.conn
        if now <= self._now:  # the world was reset or restored from a snapshot
            self._clear(now - 1)
        self._now = now
        for segment, (areas, loops, _) in self._detectors.items():
            area, loop = conn.lanearea, conn.inductionloop
            self._windows[segment].add(
                [
                    (area.getLastStepVehicleNumber(d), area.getLastStepMeanSpeed(d),
                     area.getLastStepOccupancy(d), area.getLastStepHaltingNumber(d))
                    for d in areas
                ],
                [v for d in loops for v in loop.getLastStepVehicleIDs(d)],
            )
        self._conflicts.sample(conn, self._locate(conn))
        if now % STATE_EVERY_S == 0:
            self._send_road_state(conn)
            self._send_emergencies(conn)
        if now % CONFLICTS_EVERY_S == 0:
            self._publish(SafetyConflicts(source="world", ts_sim=now, segments=self._conflicts.drain()))

    def _clear(self, now):
        self._now = now
        self._rng = random.Random(self._seed)
        self._windows = {s: Window() for s in self._detectors}
        self._history = {s: deque() for s in self._detectors}
        self._last = {s: SegmentState(quality=0.0, last_update=now) for s in self._detectors}
        self._probes = {}  # segment id -> speeds seen this window
        self._edge = {}  # vehicle id -> last non-internal edge
        self._conflicts = ConflictTracker(self._threshold)

    def _locate(self, conn):
        """Track each vehicle's segment and collect probe speeds."""
        edges = {}
        for vehicle in conn.vehicle.getIDList():
            road = conn.vehicle.getRoadID(vehicle)
            internal = road.startswith(":")
            if not internal:
                self._edge[vehicle] = road
            segment = self._edge.get(vehicle)
            if not segment:
                continue
            edges[vehicle] = segment
            if not internal and segment not in self._detectors and self._is_probe(vehicle):
                self._probes.setdefault(segment, []).append(conn.vehicle.getSpeed(vehicle))
        return edges

    def _is_probe(self, vehicle):
        digest = hashlib.sha256(f"{self._seed}:{vehicle}".encode()).digest()
        return int.from_bytes(digest[:4], "big") < self._probe_share * 2**32

    # Publishing

    def _detector_state(self, segment):
        now = self._now
        window, self._windows[segment] = self._windows[segment], Window()
        sigma = self._noise.get(segment)
        fresh = window.state(
            now, self._free_speed[segment], self._detectors[segment][2],
            speed_noise=self._rng.gauss(0, sigma) if sigma else 0.0,
        )
        if segment in self._dropped:
            return SegmentState(quality=0.0, last_update=self._last[segment].last_update)
        if segment in self._frozen:
            return self._frozen[segment]
        history = self._history[segment]
        history.append(fresh)
        age = self._delay.get(segment, 0)
        while len(history) > 1 and history[1].last_update <= now - age:
            history.popleft()
        if history[0].last_update > now - age:
            return SegmentState(quality=0.0, last_update=self._last[segment].last_update)
        self._last[segment] = history[0]
        return history[0]

    def _send_road_state(self, conn):
        segments = {s: self._detector_state(s) for s in self._detectors}
        for segment, speeds in sorted(self._probes.items()):
            speed = sum(speeds) / len(speeds)
            segments[segment] = SegmentState(
                speed_mps=speed,
                los=level_of_service(speed / self._free_speed[segment]),
                quality=PROBE_QUALITY,
                last_update=self._now,
            )
        self._probes = {}
        junctions = {}
        for tls in conn.trafficlight.getIDList():
            approaches = {lane.rsplit("_", 1)[0] for lane in conn.trafficlight.getControlledLanes(tls)}
            junctions[tls] = JunctionState(
                phase=conn.trafficlight.getPhase(tls),
                elapsed_s=conn.trafficlight.getSpentDuration(tls),
                approach_queues={
                    s: sum(segments[u].queue_veh or 0 for u in self._upstream[s])
                    for s in sorted(approaches)
                    if s in self._detectors and segments[s].queue_veh is not None
                },
            )
        self._publish(RoadState(source="world", ts_sim=self._now, segments=segments, junctions=junctions))

    def _send_emergencies(self, conn):
        for vehicle in conn.vehicle.getIDList():
            if conn.vehicle.getVehicleClass(vehicle) != "emergency":
                continue
            x, y = conn.vehicle.getPosition(vehicle)
            self._publish(ObsEmergency(
                source="world", ts_sim=self._now, vehicle_id=vehicle,
                kind=conn.vehicle.getTypeID(vehicle),
                position=conn.simulation.convertGeo(x, y),
                destination=conn.vehicle.getRoute(vehicle)[-1],
                priority=int(conn.vehicle.getParameter(vehicle, "priority") or 1),
            ))
