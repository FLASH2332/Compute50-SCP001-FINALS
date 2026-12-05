"""Camera agent (2.4), video mode (2.6, 2.7) and the clip processor. Clips, cameras and the world
here are test fixtures; no model output is real."""

import types

import pytest

from data import cameras as cd
from vision import clips as clip_library
from vision.cameras import CameraAgent, pick_clip
from vision.video import UnknownId, VideoMode, decide, pick_segment

M = 1 / 110540.0
CFG = cd.settings()
LON = 77.62


def clip(clip_id, kind, crash=None, stopped=None, boxes=None, pothole_conf=None):
    return {"clip_id": clip_id, "kind": kind, "credit": "fixture", "source": "fixture", "licence": "none",
            "display": False, "media_path": None, "per_frame": [],
            "summary": {"crash_confidence": crash, "stopped_vehicles": stopped, "counts_by_class": {"Hatchback": 2},
                        "pothole_boxes": boxes, "pothole_confidence": pothole_conf}}


CRASH = clip("crash-t", "crash", crash=0.95)
MINOR = clip("crash-minor", "crash", crash=0.85)
STOP1 = clip("crash-stop", "crash", crash=0.2, stopped=1)
CALM = clip("normal-t", "normal", crash=0.02)
POT = clip("pothole-t", "pothole", crash=0.01, boxes=1, pothole_conf=0.6)
CLIPS = [CRASH, MINOR, STOP1, CALM, POT]


def seg(seg_id, shape, lanes=3):
    return types.SimpleNamespace(id=seg_id, shape=shape, lanes=lanes)


# west-bound lane north of the camera's view axis, east-bound lane: both ahead of a camera looking north
NEAR = seg("near", [(LON, 12.92 + 100 * M), (LON, 12.92 + 20 * M)])  # travels south: towards a north-looking camera
AWAY = seg("away", [(LON, 12.92 + 20 * M), (LON, 12.92 + 100 * M)])  # travels north: away
SEGMENTS = {"near": NEAR, "away": AWAY}
CAMERA = {"id": "cam-t", "osm_id": None, "lon": LON, "lat": 12.92, "direction_deg": 0.0, "zone": "traffic",
          "source": "placed", "sees": ["away", "near"]}
BLIND = {**CAMERA, "id": "cam-blind", "sees": []}


# --- video mode mapping

def test_decide_rules():
    assert decide(CRASH["summary"], "crash", CFG)[:2] == ("crash", 2)  # confident, stopped count unknown: major
    assert decide(MINOR["summary"], "crash", CFG)[:2] == ("crash", 1)  # confidence under 0.9: minor
    assert decide(STOP1["summary"], "crash", CFG)[:2] == ("breakdown", 1)
    assert decide(CALM["summary"], "normal", CFG)[0] is None
    assert decide(POT["summary"], "pothole", CFG)[0] == "pothole"
    two_stopped = clip("x", "crash", crash=0.95, stopped=1 + 1)
    assert decide(two_stopped["summary"], "crash", CFG)[:2] == ("crash", 2)
    one_hit = clip("y", "crash", crash=0.95, stopped=1)
    assert decide(one_hit["summary"], "crash", CFG)[:2] == ("crash", 1)  # one stopped vehicle: minor


def test_the_near_carriageway_is_the_one_facing_the_camera():
    segment, position = pick_segment(CAMERA, SEGMENTS, CFG)
    assert segment == "near" and 0.05 <= position <= 0.95
    assert position > 0.7  # the near end is the end of the shape closest to the camera


def test_no_direction_picks_the_nearest():
    around = {**CAMERA, "direction_deg": None, "sees": ["away", "near"]}
    assert pick_segment(around, SEGMENTS, CFG)[0] in ("near", "away")
    assert pick_segment(BLIND, SEGMENTS, CFG) is None


class Recorder:
    def __init__(self):
        self.events, self.sent = [], []

    def trigger(self, event):
        self.events.append(event)


def mode(cameras=(CAMERA, BLIND), clips=CLIPS, rec=None):
    rec = rec or Recorder()
    return VideoMode(list(cameras), list(clips), rec.trigger, rec.sent.append, types.SimpleNamespace(segments=SEGMENTS)), rec


def test_play_crash_triggers_event_on_the_near_segment():
    video, rec = mode()
    out = video.play("cam-t", "crash-t")
    event = rec.events[0]
    assert out["status"] == "played" and out["segment_id"] == "near" and out["event"] == event
    assert event["type"] == "crash" and event["lanes"] == 2 and event["camera"] == "cam-t" and event["clip"] == "crash-t"
    assert 0 < event["position"] < 1 and "not filmed at this camera" in out["note"]
    assert rec.sent  # a health note went out


def test_lanes_leave_one_open_and_minor_blocks_one():
    video, rec = mode(clips=[CRASH, MINOR])
    video.play("cam-t", "crash-minor")
    assert rec.events[-1]["lanes"] == 1
    narrow = {"near": seg("near", NEAR.shape, lanes=2), "away": AWAY}
    video._net = types.SimpleNamespace(segments=narrow)
    video.play("cam-t", "crash-t")
    assert rec.events[-1]["lanes"] == 1


def test_breakdown_pothole_and_normal():
    video, rec = mode()
    assert video.play("cam-t", "crash-stop")["event"]["type"] == "breakdown"
    assert video.play("cam-t", "pothole-t")["event"]["type"] == "pothole"
    n = len(rec.events)
    calm = video.play("cam-t", "normal-t")
    assert calm["event"] is None and calm["segment_id"] is None and len(rec.events) == n


def test_blind_camera_and_unknown_ids():
    video, rec = mode()
    out = video.play("cam-blind", "crash-t")
    assert out["event"] is None and "sees no road segment" in out["note"] and not rec.events
    with pytest.raises(UnknownId):
        video.play("nope", "crash-t")
    with pytest.raises(UnknownId):
        video.play("cam-t", "nope")


def test_listing_shapes():
    video, _ = mode()
    assert set(video.cameras()[0]) == {"id", "osm_id", "lon", "lat", "direction_deg", "zone", "source", "sees"}
    first = video.clips()[0]
    assert {"clip_id", "kind", "credit", "source", "licence", "media_url", "summary"} <= set(first)
    assert {"crash_confidence", "stopped_vehicles", "counts_by_class"} <= set(first["summary"])
    assert first["media_url"] is None  # not displayable in this fixture


# --- camera agent

class FakeWorld:
    def __init__(self):
        self.ts_sim, self.steps, self.starts, self.conn = 0.0, [], [], None

    def on_step(self, listener):
        self.steps.append(listener)

    def on_start(self, listener):
        self.starts.append(listener)

    def advance(self, to):
        while self.ts_sim < to:
            self.ts_sim += 1.0
            for listener in self.steps:
                listener(self)


class FakeInjector:
    def __init__(self):
        self.listeners = []

    def on_event(self, listener):
        self.listeners.append(listener)

    def fire(self, ts, event):
        for listener in self.listeners:
            listener(ts, event)


def agent(cameras=(CAMERA,), clips=CLIPS):
    out, world, injector = [], FakeWorld(), FakeInjector()
    a = CameraAgent(out.append, cameras=list(cameras), clips=list(clips), cfg=CFG)
    a.attach(world, injector)
    a._near_event = staticmethod(lambda w, e: (1.5, 2))  # the sim is not running here
    return a, out, world, injector


def test_camera_reports_after_latency_tagged_synthetic():
    a, out, world, injector = agent()
    injector.fire(100.0, {"type": "crash", "id": "e1", "segment": "near", "lanes": 2})
    world.ts_sim = 100.0
    world.advance(100.0 + CFG["latency_s"] - 1)
    assert out == []
    world.advance(100.0 + CFG["latency_s"])
    msg = out[0]
    assert msg.type == "obs.camera" and msg.provenance == "SYNTHETIC" and msg.source == "vision.camera"
    assert msg.camera_id == "cam-t" and msg.segment_id == "near" and msg.frame_ref == "crash-t"
    assert msg.detector_confidence == 0.95 and msg.stopped_vehicles == 2 and msg.mean_speed == 1.5
    assert msg.counts_by_class == {"Hatchback": 2} and msg.correlation_id == "e1"
    world.advance(100.0 + CFG["latency_s"] + CFG["repeat_s"])
    assert len(out) == 2  # repeats while the event lasts
    injector.fire(150.0, {"type": "clear", "target": "e1"})
    world.advance(300.0)
    assert len(out) == 2


def test_blind_spot_publishes_nothing():
    a, out, world, injector = agent(cameras=(CAMERA,))
    injector.fire(10.0, {"type": "crash", "id": "e2", "segment": "elsewhere", "lanes": 1})
    world.advance(100.0)
    assert out == []


def test_pothole_becomes_a_restriction_and_a_report():
    a, out, world, injector = agent()
    injector.fire(10.0, {"type": "pothole", "id": "p1", "segment": "near"})
    assert out[0].type == "context.restriction" and out[0].kind == "pothole" and out[0].active
    assert out[0].provenance == "SYNTHETIC" and out[0].segment_id == "near"
    world.ts_sim = 10.0
    world.advance(30.0)
    assert any(m.type == "obs.camera" and m.detector_confidence == 0.6 for m in out)
    injector.fire(40.0, {"type": "clear", "target": "p1"})
    assert out[-1].type == "context.restriction" and not out[-1].active


def test_only_the_played_camera_reports():
    other = {**CAMERA, "id": "cam-2"}
    a, out, world, injector = agent(cameras=(CAMERA, other))
    injector.fire(0.0, {"type": "crash", "id": "e3", "segment": "near", "camera": "cam-2", "clip": "crash-t"})
    world.advance(CFG["latency_s"])
    assert {m.camera_id for m in out} == {"cam-2"}


def test_no_qualifying_clip_means_no_report():
    a, out, world, injector = agent(clips=[CALM])
    injector.fire(0.0, {"type": "crash", "id": "e4", "segment": "near"})
    world.advance(50.0)
    assert out == [] and pick_clip("crash", [CALM], 0.8) is None


def test_world_form_message_converts_to_b():
    from decision_contracts import messages as b
    a, out, world, injector = agent()
    injector.fire(0.0, {"type": "crash", "id": "e5", "segment": "near"})
    world.advance(CFG["latency_s"])
    data = out[0].model_dump(mode="json")
    converted = b.ObsCamera.model_validate(data)
    assert converted.provenance == b.Provenance.SYNTHETIC and converted.stopped_vehicles == 2


# --- clip processing (stub models; the images are generated test fixtures)

class StubModels:
    def __init__(self, crash=None, vehicles=None, pothole=None):
        self._crash, self._vehicles, self._pothole = crash, vehicles, pothole

    def crash(self):
        return self._crash

    def vehicles(self):
        return self._vehicles

    def pothole(self):
        return self._pothole


def _offline():
    """Pillow and process_clips come with the vision group (`uv sync --group vision`)."""
    image = pytest.importorskip("PIL.Image")
    from vision import process_clips
    return image, process_clips


def test_missing_models_leave_nulls(tmp_path):
    Image, process_clips = _offline()
    path = tmp_path / "fixture.jpg"
    Image.new("RGB", (64, 48)).save(path)
    out = process_clips.process_clip(path, "crash", StubModels())
    assert out["summary"]["crash_confidence"] is None and out["summary"]["counts_by_class"] is None
    assert out["per_frame"][0]["size"] == [64, 48]


def test_crash_probability_is_recorded_not_invented(tmp_path):
    Image, process_clips = _offline()
    path = tmp_path / "fixture.jpg"
    Image.new("RGB", (64, 48)).save(path)
    out = process_clips.process_clip(path, "crash", StubModels(crash=lambda image: 0.123456))
    assert out["summary"]["crash_confidence"] == 0.1235
    assert out["summary"]["stopped_vehicles"] is None  # a still image cannot show stopped vehicles


def test_stopped_count():
    _, process_clips = _offline()
    assert process_clips.stopped_count([(10, 10), (50, 50)], [(10.5, 10), (80, 80)]) == 1


def test_library_files_are_consistent():
    clips = clip_library.load()
    assert {c["kind"] for c in clips} == {"crash", "normal", "pothole"}
    for c in clips:
        assert c["credit"] and c["source"] and c["licence"]
        assert c["model"] is None or "vehicles" in c["model"]
        assert c["display"] == (c["redistribute"] and c["media_path"] is not None)
    crashes = [c for c in clips if c["kind"] == "crash"]
    # Wikimedia Commons photos, licence read per file: shown, each with its own author and licence
    assert all(c["display"] for c in crashes) and len({c["credit"] for c in crashes}) == len(crashes)
    assert all(c["licence"].startswith("CC BY") for c in crashes)
