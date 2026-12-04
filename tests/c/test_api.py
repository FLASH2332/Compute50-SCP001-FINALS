import time

import pytest
from fastapi.testclient import TestClient

from api.approvals import ApprovalDesk
from api.server import create_app
from bus.bus import Bus
from contracts.config import load_app_config
from contracts.fixtures import Foreign
from coordinator.trace import TraceStore
from tests.c.test_approvals import guarded


class StubExplainer:
    def template(self, trace):
        return "template text"

    async def explain(self, trace):
        return {"text": "llm text", "source": "llm"}


class StubParser:
    def parse_advisory(self, text):
        return {"segment_id": None, "kind": "roadworks", "source_text": text}


class Controls:
    world = brains = "fake"

    def __init__(self):
        self.restarted = []

    def restart_scenario(self, name):
        self.restarted.append(name)


def net():
    return Foreign(type="net.info", source="world", ts_sim=0.0, segments={"s1": {"name": "Silk Board"}}, junctions={})


def road(i):
    return Foreign(type="road.state", source="world", ts_sim=float(i), msg_id=f"r{i}", segments={})


@pytest.fixture
def env(tmp_path):
    bus = Bus()
    store, desk, controls = TraceStore(tmp_path / "t.sqlite"), ApprovalDesk(bus), Controls()
    store.attach(bus)
    desk.attach()
    app = create_app(bus, store, desk, StubExplainer(), StubParser(), load_app_config(), controls)
    with TestClient(app) as client:
        client.bus, client.controls = bus, controls
        client.pub = lambda *msgs: ([bus.publish(m) for m in msgs], client.portal.call(bus.drain))
        yield client


def test_reconnect_receives_current_snapshot(env):
    env.pub(net(), road(1))
    with env.websocket_connect("/ws") as ws:
        first = ws.receive_json()
    assert first["kind"] == "snapshot" and first["data"]["net_loaded"]
    assert first["data"]["latest"]["road.state"]["msg_id"] == "r1"
    env.pub(road(2))
    with env.websocket_connect("/ws") as ws:  # a reconnect gets a fresh one
        assert ws.receive_json()["data"]["latest"]["road.state"]["msg_id"] == "r2"


def test_ws_streams_msg_frames_with_server_time(env):
    with env.websocket_connect("/ws") as ws:
        ws.receive_json()
        env.bus.publish(Foreign(type="event.incident", source="brains.incident", ts_sim=3.0, correlation_id="i",
                                incident_id="i", kind="crash", segment_id="s1", status="CONFIRMED"))
        frame = ws.receive_json()
    assert frame["kind"] == "msg" and frame["topic"] == "event.incident" and frame["data"]["incident_id"] == "i"
    assert abs(frame["server_ts_wall"] - time.time()) < 5


def test_ws_pushes_approvals_when_queue_changes(env):
    with env.websocket_connect("/ws") as ws:
        ws.receive_json()
        env.bus.publish(guarded())
        kinds = {}
        for _ in range(2):
            f = ws.receive_json()
            kinds[f["kind"]] = f
    assert kinds["approvals"]["data"][0]["decision_id"] == "dec-1"


def test_operator_response_flow(env):
    env.pub(guarded())
    assert [c["decision_id"] for c in env.get("/api/approvals").json()] == ["dec-1"]
    body = {"decision_id": "dec-1", "response": "approve", "operator_id": "op"}
    assert env.post("/api/operator/response", json=body).json() == {"status": "accepted"}
    second = env.post("/api/operator/response", json=body)
    assert second.status_code == 409 and second.json()["by"] == "op"


def test_response_without_operator_id_rejected(env):
    env.pub(guarded())
    assert env.post("/api/operator/response", json={"decision_id": "dec-1", "response": "approve"}).status_code == 400
    assert env.post("/api/operator/response", content="not json").status_code == 400


def test_response_for_unknown_decision_rejected(env):
    r = env.post("/api/operator/response", json={"decision_id": "x", "response": "approve", "operator_id": "op"})
    assert r.status_code == 404


def test_reports_endpoint_hashes_sender(env):
    r = env.post("/api/reports", json={"text": "accident near silk board", "sender": "+911234567890"})
    env.portal.call(env.bus.drain)
    msg = env.bus.latest("obs.report")
    assert r.json() == {"report_id": msg.report_id}
    assert msg.reporter_hash != "+911234567890" and len(msg.reporter_hash) == 64 and msg.channel == "ui"
    assert env.post("/api/reports", json={"text": "", "sender": "x"}).status_code == 400
    assert env.post("/api/reports", json={"text": "hi", "sender": "x", "source": "guard"}).status_code == 400


def test_advisory_unknown_segment_400(env):
    adv = {"segment_id": "nope", "kind": "roadworks", "start_sim": 0, "end_sim": None, "source_text": "t",
           "operator_id": "op"}
    assert env.post("/api/advisory", json=adv).status_code == 503  # net not loaded yet
    env.pub(net())
    assert env.post("/api/advisory", json=adv).status_code == 400
    ok = env.post("/api/advisory", json={**adv, "segment_id": "s1"})
    assert ok.status_code == 200 and "msg_id" in ok.json()
    assert env.post("/api/advisory", json={**adv, "segment_id": "s1", "kind": "bogus"}).status_code == 400


def test_advisory_parse_returns_draft(env):
    assert env.post("/api/advisory/parse", json={"text": "roadworks"}).json()["kind"] == "roadworks"


def test_adversarial_button_publishes_labelled_proposal(env):
    assert env.post("/api/demo/adversarial").status_code == 200
    env.portal.call(env.bus.drain)
    p = env.bus.latest("intervention.proposal")
    assert p.source == "coordinator.adversarial" and "ADVERSARIAL_TEST" in p.reason_codes


def test_mode_publishes_system_mode(env):
    assert env.post("/api/mode", json={"mode": "manual", "operator_id": "op", "reason": "demo"}).status_code == 200
    env.portal.call(env.bus.drain)
    assert env.bus.latest("system.mode").mode == "manual"
    assert env.post("/api/mode", json={"mode": "wild", "operator_id": "op", "reason": "x"}).status_code == 400
    assert env.get("/api/snapshot").json()["mode"] == "manual"


def test_trace_endpoints(env):
    assert env.get("/api/traces/nope").status_code == 404
    assert env.get("/api/traces/nope/explanation").status_code == 404
    env.pub(guarded())
    assert env.get("/api/traces/inc-1").json()["guarded"]["decision_id"] == "dec-1"
    assert env.get("/api/traces").json()[0]["correlation_id"] == "inc-1"
    assert env.get("/api/traces/inc-1/explanation").json() == {"text": "llm text", "source": "llm"}


def test_scenario_and_health(env):
    assert env.post("/api/demo/scenario", json={"name": "S02"}).status_code == 200
    assert env.controls.restarted == ["S02"]
    assert env.post("/api/demo/scenario", json={"name": "../x"}).status_code == 400
    assert env.post("/api/demo/scenario", json={"name": "S99"}).status_code == 404
    h = env.get("/api/health").json()
    assert h["llm_mode"] == "off" and h["world"] == "fake"
    assert env.get("/api/net").status_code == 404
    env.pub(net())
    assert "s1" in env.get("/api/net").json()["segments"]
