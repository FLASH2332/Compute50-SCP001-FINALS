"""/api/cameras, /api/clips, /api/video/play (benchmark design 2.6). Cameras, clips and net are fixtures."""

import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import video as video_api
from vision.video import VideoMode

SEG = types.SimpleNamespace(shape=[(77.62, 12.9202), (77.62, 12.9201)], lanes=3)
CAMERA = {"id": "cam-t", "osm_id": 7, "lon": 77.62, "lat": 12.92, "direction_deg": 0.0, "zone": "traffic",
          "source": "osm", "sees": ["s1"]}


def clip(clip_id, kind, media, display, **summary):
    return {"clip_id": clip_id, "kind": kind, "credit": "fixture credit", "source": "fixture", "licence": "fixture",
            "display": display, "media_path": media, "per_frame": [],
            "summary": {"crash_confidence": None, "stopped_vehicles": None, "counts_by_class": {}, **summary}}


@pytest.fixture
def env(tmp_path):
    shown = tmp_path / "shown.jpg"
    shown.write_bytes(b"jpeg bytes")
    clips = [clip("crash-t", "crash", None, False, crash_confidence=0.95),
             clip("normal-t", "normal", shown, True, crash_confidence=0.01)]
    events = []
    controls = types.SimpleNamespace(video=VideoMode([CAMERA], clips, events.append, lambda m: None,
                                                    types.SimpleNamespace(segments={"s1": SEG})))
    app = FastAPI()
    app.include_router(video_api.router(controls, {}))
    client = TestClient(app)
    client.events, client.controls = events, controls
    return client


def test_cameras(env):
    assert env.get("/api/cameras").json() == [CAMERA]


def test_clips(env):
    rows = {r["clip_id"]: r for r in env.get("/api/clips").json()}
    assert rows["normal-t"]["media_url"] == "/api/clips/normal-t/media"
    assert rows["crash-t"]["media_url"] is None
    assert rows["crash-t"]["summary"]["crash_confidence"] == 0.95
    assert {"credit", "source", "licence", "kind"} <= set(rows["crash-t"])


def test_media(env):
    assert env.get("/api/clips/normal-t/media").content == b"jpeg bytes"
    assert env.get("/api/clips/crash-t/media").status_code == 404  # not shown
    assert env.get("/api/clips/nope/media").status_code == 404


def test_play(env):
    r = env.post("/api/video/play", json={"camera_id": "cam-t", "clip_id": "crash-t"})
    body = r.json()
    assert r.status_code == 200 and body["status"] == "played" and body["segment_id"] == "s1"
    assert body["event"]["type"] == "crash" and env.events == [body["event"]]
    assert set(body) == {"status", "camera_id", "clip_id", "event", "segment_id", "note"}


def test_play_normal_clip_makes_no_event(env):
    body = env.post("/api/video/play", json={"camera_id": "cam-t", "clip_id": "normal-t"}).json()
    assert body["event"] is None and body["segment_id"] is None and not env.events


def test_play_bad_requests(env):
    assert env.post("/api/video/play", json={"camera_id": "x", "clip_id": "crash-t"}).status_code == 400
    assert env.post("/api/video/play", json={"camera_id": "cam-t", "clip_id": "x"}).status_code == 400
    assert env.post("/api/video/play", json={"camera_id": "cam-t"}).status_code == 400
    assert env.post("/api/video/play", json={"camera_id": "cam-t", "clip_id": "crash-t", "x": 1}).status_code == 400


def test_without_a_world_lists_work_and_play_is_503(env):
    env.controls.video = None
    assert env.post("/api/video/play", json={"camera_id": "cam-t", "clip_id": "crash-t"}).status_code == 503
    assert env.get("/api/cameras").status_code == 200  # from data/cameras.json
    assert any(r["clip_id"].startswith("pothole") for r in env.get("/api/clips").json())


def test_server_includes_the_router():
    import inspect
    from api import server
    assert "video_api.router(controls, cfg)" in inspect.getsource(server.create_app)
