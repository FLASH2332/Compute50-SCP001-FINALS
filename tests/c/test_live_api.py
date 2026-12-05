import types

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import live

SEGS = ["a", "b"]


def net():
    seg = lambda n: types.SimpleNamespace(name=n, shape=[(77.6, 12.9), (77.601, 12.9)], free_speed_mps=13.9)
    return types.SimpleNamespace(segments={"a": seg("Hosur Road"), "b": seg("")})


def reply(kmh):
    return {"flowSegmentData": {"currentSpeed": kmh, "freeFlowSpeed": 40, "currentTravelTime": 10,
                                "freeFlowTravelTime": 8, "confidence": 0.9, "roadClosure": False, "frc": "FRC3"}}


def client(key, fetch, clock, monkeypatch, bus=None):
    monkeypatch.setitem(live.live_data.SETTINGS, "segments", SEGS)
    app = FastAPI()
    app.include_router(live.router(types.SimpleNamespace(bus=bus), {}, fetch=fetch, clock=clock, key=key, net=net()))
    return TestClient(app)


def test_no_key_is_unavailable(monkeypatch):
    monkeypatch.setattr(live.live_data, "read_key", lambda: None)
    body = client(None, lambda *a: reply(20), lambda: 0, monkeypatch).get("/api/live/speeds").json()
    assert body["available"] is False and body["reason"] == "live data unavailable"
    assert body["roads"] == [] and body["polled_at"] is None


def test_offline_has_no_fallback(monkeypatch):
    def down(url, timeout):
        raise OSError("offline")
    body = client("k", down, lambda: 0, monkeypatch).get("/api/live/speeds").json()
    assert body["available"] is False and body["roads"] == []


def test_speeds_and_poll_limit(monkeypatch):
    calls, now = [], [100_000.0]

    def fetch(url, timeout):
        calls.append(url)
        return reply(36)
    c = client("k", fetch, lambda: now[0], monkeypatch)
    body = c.get("/api/live/speeds").json()
    assert body["available"] and body["credit"] == "© TomTom" and body["caveats"]
    first = body["roads"][0]
    assert first["real_kmh"] == 36.0 and first["real_tag"] == "REAL" and first["sim_tag"] == "SIM"
    assert first["sim_kmh"] is None and first["name"] == "Hosur Road"
    assert body["polled_at"].endswith("+00:00")
    n = len(calls)
    now[0] += 60
    assert c.get("/api/live/speeds").json()["roads"] == body["roads"]
    assert len(calls) == n  # served from memory
    now[0] += 900
    c.get("/api/live/speeds")
    assert len(calls) == 2 * n


def test_sim_speed_from_bus(monkeypatch):
    seg = types.SimpleNamespace(speed_mps=5.0, quality=1.0, last_update=10.0, density=1.0)
    state = types.SimpleNamespace(segments={"a": seg}, ts_sim=10.0)
    bus = types.SimpleNamespace(latest=lambda t: state)
    body = client("k", lambda u, t: reply(30), lambda: 0, monkeypatch, bus=bus).get("/api/live/speeds").json()
    assert body["roads"][0]["sim_kmh"] == 18.0 and body["roads"][1]["sim_kmh"] is None


def test_sim_speed_from_replayed_fixture(monkeypatch):
    # fixture replay (run.py --world=fake) puts plain dicts on the bus, not A's RoadState models
    seg = {"speed_mps": 5.0, "quality": 1.0, "last_update": 10.0, "density": 1.0, "los": "C"}
    state = types.SimpleNamespace(segments={"a": seg, "b": {"quality": 1.0}}, ts_sim=10.0)
    bus = types.SimpleNamespace(latest=lambda t: state)
    body = client("k", lambda u, t: reply(30), lambda: 0, monkeypatch, bus=bus).get("/api/live/speeds").json()
    assert body["roads"][0]["sim_kmh"] == 18.0 and body["roads"][1]["sim_kmh"] is None
