"""A demo reset must clear every open console, not only the server."""

import types

import pytest
from fastapi.testclient import TestClient

import run
from api.approvals import ApprovalDesk
from api.server import create_app
from bus.bus import Bus
from contracts.config import load_app_config
from contracts.fixtures import Foreign
from coordinator.trace import TraceStore
from tests.c.test_api import StubExplainer, StubParser, net, road


def incident(name, ts_sim):
    return Foreign(type="event.incident", source="brains.incident", ts_sim=ts_sim, correlation_id=name,
                   incident_id=name, kind="crash", segment_id="s1", status="CONFIRMED")


@pytest.fixture
def env(tmp_path):
    cfg = load_app_config()
    bus = Bus()
    store, desk = TraceStore(tmp_path / "t.sqlite"), ApprovalDesk(bus)
    store.attach(bus)
    desk.attach()
    controls = run.Controls(bus, cfg, types.SimpleNamespace(speed=0.0, world="fake", brains="fake"), "S02")
    controls.trace, controls.desk = store, desk
    app = create_app(bus, store, desk, StubExplainer(), StubParser(), cfg, controls)
    with TestClient(app) as client:
        client.bus, client.controls = bus, controls
        client.pub = lambda *msgs: ([bus.publish(m) for m in msgs], client.portal.call(bus.drain))
        yield client


def test_open_console_gets_a_fresh_snapshot_on_reset(env):
    env.pub(net(), road(900), incident("old", 900.0))
    with env.websocket_connect("/ws") as ws:
        assert "old" in ws.receive_json()["data"]["incidents"]
        env.portal.call(env.controls.reset)
        env.pub(incident("new", 1.0))  # marks the end of what the reset sent
        frames = []
        while not (frames and frames[-1].get("topic") == "event.incident"):
            frames.append(ws.receive_json())
    fresh = [f for f in frames if f["kind"] == "snapshot"]
    assert len(fresh) == 1 and fresh[0]["reset"] is True
    assert fresh[0]["data"]["incidents"] == {} and fresh[0]["data"]["timeline"] == []


def test_reset_forgets_the_clock_and_old_readings_but_keeps_the_network(env):
    env.pub(net(), road(900))
    env.portal.call(env.controls.reset)
    data = env.get("/api/snapshot").json()
    assert data["ts_sim"] == 0
    assert "road.state" not in data["latest"]
    assert data["net_loaded"]
