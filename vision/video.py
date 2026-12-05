"""Demo video mode (design 2.6, 2.7): play a library clip at a camera and the simulation follows.

The clip's recorded model output decides what the simulation gets. We never reconstruct the video:
we copy severity (lanes blocked), the side of the road (which segment) and crash versus breakdown.
The camera agent then reports from that camera, and the normal pipeline takes over.
"""

import itertools
import logging

from contracts.messages import SystemHealth
from data import cameras as camera_data

log = logging.getLogger("vision.video")


class UnknownId(ValueError):
    """The camera or clip id is not in the library."""


def decide(summary, kind, cfg):
    """What a clip's model output asks of the simulation: ("crash"|"breakdown"|"pothole"|None, lanes, why)."""
    rules = cfg["video"]
    crash = summary.get("crash_confidence")
    stopped = summary.get("stopped_vehicles")  # None for a still image: unknown, not zero
    if (summary.get("pothole_boxes") or 0) > 0 and (summary.get("pothole_confidence") or 0) >= rules["pothole_confidence_min"]:
        return "pothole", 0, f"pothole box at confidence {summary['pothole_confidence']:.2f}"
    if stopped == 1 and (crash is None or crash < rules["event_confidence_min"]):
        return "breakdown", 1, "one stopped vehicle and no strong crash signal"
    if crash is not None and crash >= rules["event_confidence_min"]:
        minor = crash < rules["minor_confidence_max"] or (stopped is not None and stopped <= rules["minor_stopped_max"])
        return "crash", 1 if minor else 2, f"crash confidence {crash:.2f}" + (", minor" if minor else ", major")
    return None, 0, "the model sees nothing to simulate"


def facing_camera(camera, heading):
    """True when traffic on a segment travelling `heading` comes towards the camera's view."""
    direction = camera.get("direction_deg")
    return direction is None or heading is None or camera_data.angle_diff(heading, (direction + 180) % 360) <= 90


def pick_segment(camera, segments, cfg):
    """(segment id, position 0-1) the camera watches: the near carriageway (traffic facing the camera),
    else the nearest visible segment. None when the camera sees none."""
    near = []
    for seg_id in camera["sees"]:
        segment = segments.get(seg_id)
        found = camera_data.closest_visible(camera, segment.shape, cfg) if segment else None
        if found:
            distance, lon, lat, heading = found
            near.append((not facing_camera(camera, heading), distance, seg_id, lon, lat))
    if not near:
        return None
    _, _, seg_id, lon, lat = min(near)  # facing first, then nearest
    return seg_id, min(0.95, max(0.05, camera_data.fraction_along(segments[seg_id].shape, lon, lat)))


class VideoMode:
    def __init__(self, cameras, clips, trigger, publish, net, cfg=None, now=lambda: 0.0):
        """`trigger(event)` applies a scenario event (LiveWorld.trigger); `net` has `.segments`."""
        self._cameras = {c["id"]: c for c in cameras}
        self._clips = {c["clip_id"]: c for c in clips}
        self._trigger, self._publish, self._net, self._now = trigger, publish, net, now
        self._cfg = cfg or camera_data.settings()
        self._ids = itertools.count(1)

    def cameras(self):
        keys = ("id", "osm_id", "lon", "lat", "direction_deg", "zone", "source", "sees")
        return [{k: c.get(k) for k in keys} for c in self._cameras.values()]

    def clips(self):
        out = []
        for clip in self._clips.values():
            summary = clip["summary"]
            first = clip["per_frame"][0] if clip["per_frame"] else {}
            out.append({
                "clip_id": clip["clip_id"], "kind": clip["kind"], "credit": clip["credit"],
                "source": clip["source"], "licence": clip["licence"],
                "media_url": f"/api/clips/{clip['clip_id']}/media" if clip.get("display") else None,
                "summary": {
                    "crash_confidence": summary.get("crash_confidence"),
                    "stopped_vehicles": summary.get("stopped_vehicles"),
                    "counts_by_class": summary.get("counts_by_class"),
                    "pothole_boxes": first.get("pothole_boxes"), "frame_size": first.get("size"),
                },
            })
        return out

    def media_path(self, clip_id):
        """The file of a clip the console may show, else None."""
        clip = self._clips.get(clip_id)
        return clip["media_path"] if clip and clip.get("display") else None

    def play(self, camera_id, clip_id):
        camera, clip = self._cameras.get(camera_id), self._clips.get(clip_id)
        if camera is None or clip is None:
            raise UnknownId(f"unknown {'camera' if camera is None else 'clip'} {camera_id if camera is None else clip_id!r}")
        base = {"status": "played", "camera_id": camera_id, "clip_id": clip_id, "event": None, "segment_id": None}
        kind, lanes, why = decide(clip["summary"], clip["kind"], self._cfg)
        if kind is None:
            return {**base, "note": f"{why}: no event is created"}
        picked = pick_segment(camera, self._net.segments, self._cfg)
        if picked is None:
            return {**base, "note": "this camera sees no road segment: nothing to simulate"}
        segment_id, position = picked
        segment = self._net.segments[segment_id]
        event = {"type": kind, "id": f"video-{next(self._ids)}", "segment": segment_id,
                 "position": round(position, 3), "camera": camera_id, "clip": clip_id}
        if kind == "crash":
            event["lanes"] = max(1, min(lanes, segment.lanes - 1))
        self._trigger(event)
        note = (f"{why}. The simulation now has a {kind} on the road this camera watches "
                f"(clip from {clip['source']}, not filmed at this camera).")
        self._publish(SystemHealth(source="vision.video", ts_sim=self._now(), module="vision.video",
                                   status="ok", detail=f"{camera_id} played {clip_id}: {kind} on {segment_id}"))
        return {**base, "event": event, "segment_id": segment_id, "note": note}
