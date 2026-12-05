"""Camera agent (design 2.4): runs inside the world thread and publishes `obs.camera`.

When the injector makes a crash, breakdown or pothole on a segment, every camera that sees the
segment reports after a short latency. The numbers from the sim (stopped vehicles, mean speed) are
SIM; the detector output comes from a real clip filmed elsewhere, so the message is tagged
SYNTHETIC. A segment no camera sees produces nothing: a blind spot. A pothole that a camera sees
also becomes a `context.restriction` of kind pothole.
"""

import logging
from typing import Literal

from data import cameras as camera_data
from vision import clips as clip_library
from world.messages import ContextRestriction, Envelope

log = logging.getLogger("vision.cameras")
EVENTS = ("crash", "breakdown", "pothole")
WINDOW_BEHIND_M = 80.0  # vehicles this far upstream of the event count as "near" it
WINDOW_AHEAD_M = 10.0
STOPPED_MPS = 0.5


class ObsCamera(Envelope):
    """One camera's report. World form; the bridge turns it into B's ObsCamera."""

    type: Literal["obs.camera"] = "obs.camera"
    camera_id: str
    segment_id: str
    counts_by_class: dict[str, int]
    mean_speed: float
    stopped_vehicles: int
    detector_confidence: float
    frame_ref: str


def pick_clip(kind, clips, event_min):
    """The first library clip that shows `kind`, judged by its recorded model output."""
    for clip in clips:
        summary = clip["summary"]
        if kind == "pothole":
            if clip["kind"] == "pothole" and (summary.get("pothole_boxes") or 0) > 0:
                return clip
        elif clip["kind"] == "crash" and (summary.get("crash_confidence") or 0) >= event_min:
            return clip
    return None


class CameraAgent:
    def __init__(self, publish, cameras=None, clips=None, cfg=None):
        self._publish = publish
        self._cfg = cfg or camera_data.settings()
        self.cameras = camera_data.load() if cameras is None else cameras
        self.clips = clip_library.load() if clips is None else clips
        self._world = None
        self._active = {}  # event id -> state

    def attach(self, world, injector):
        self._world = world
        world.on_start(lambda _: self._active.clear())
        world.on_step(self._on_step)
        injector.on_event(self._on_event)
        # the injector knows crashes and breakdowns; a pothole changes nothing in SUMO, only the report
        injector._do_pothole = lambda event: None

    def see(self, segment_id):
        """The cameras that see a segment."""
        return [c for c in self.cameras if segment_id in c["sees"]]

    # events

    def _on_event(self, ts_sim, event):
        kind = event.get("type")
        if kind == "clear":
            self._clear(ts_sim, event.get("target"))
        elif kind in EVENTS:
            self._start(ts_sim, event)

    def _start(self, ts_sim, event):
        segment = event["segment"]
        watchers = [c for c in self.see(segment) if event.get("camera") in (None, c["id"])]
        if not watchers:
            return  # a blind spot: nobody reports
        event_min = self._cfg["video"]["event_confidence_min"]
        clip = next((c for c in self.clips if c["clip_id"] == event.get("clip")), None) \
            or pick_clip(event["type"], self.clips, event_min)
        if clip is None:
            log.warning("event %s: no clip in the library shows a %s; no camera report", event.get("id"), event["type"])
            return
        state = {"event": event, "clip": clip, "cameras": watchers, "due": ts_sim + self._cfg["latency_s"]}
        self._active[event["id"]] = state
        if event["type"] == "pothole":
            self._restriction(state, active=True, ts_sim=ts_sim)

    def _clear(self, ts_sim, target):
        state = self._active.pop(target, None)
        if state and state["event"]["type"] == "pothole":
            self._restriction(state, active=False, ts_sim=ts_sim)

    def _restriction(self, state, active, ts_sim):
        event, camera = state["event"], state["cameras"][0]
        duration = self._cfg["video"]["pothole_duration_s"]
        self._publish(ContextRestriction(
            source="vision.camera", ts_sim=ts_sim, provenance="SYNTHETIC", segment_id=event["segment"],
            kind="pothole", from_s=ts_sim + self._cfg["latency_s"], to_s=ts_sim + self._cfg["latency_s"] + duration,
            source_text=f"camera {camera['id']}, clip {state['clip']['clip_id']}", active=active))

    # reports

    def _on_step(self, world):
        for event_id, state in list(self._active.items()):
            if world.ts_sim < state["due"]:
                continue
            state["due"] = world.ts_sim + self._cfg["repeat_s"]
            for camera in state["cameras"]:
                self._report(world, state, camera)

    def _report(self, world, state, camera):
        event, clip = state["event"], state["clip"]
        summary = clip["summary"]
        confidence = summary["pothole_confidence"] if event["type"] == "pothole" else summary["crash_confidence"]
        near = self._near_event(world, event)
        if near is None:
            return  # the sim could not be read: no report rather than a made-up one
        speed, stopped = near
        self._publish(ObsCamera(
            source="vision.camera", ts_sim=world.ts_sim, provenance="SYNTHETIC", correlation_id=event["id"],
            camera_id=camera["id"], segment_id=event["segment"],
            counts_by_class=dict(summary.get("counts_by_class") or {}),
            mean_speed=speed, stopped_vehicles=stopped,
            detector_confidence=float(confidence or 0.0), frame_ref=clip["clip_id"]))

    @staticmethod
    def _near_event(world, event):
        """(mean speed, stopped vehicles) near the event on its segment, from the sim; None if unreadable."""
        conn, segment = world.conn, event["segment"]
        try:
            at = float(event.get("position", 0.6)) * conn.lane.getLength(f"{segment}_0")
            near = [v for v in conn.edge.getLastStepVehicleIDs(segment)
                    if at - WINDOW_BEHIND_M <= conn.vehicle.getLanePosition(v) <= at + WINDOW_AHEAD_M]
            if not near:
                return float(conn.edge.getLastStepMeanSpeed(segment)), 0
            speeds = [conn.vehicle.getSpeed(v) for v in near]
            return sum(speeds) / len(speeds), sum(s < STOPPED_MPS for s in speeds)
        except Exception:
            log.exception("could not read the sim near %s", segment)
            return None
