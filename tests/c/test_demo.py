import types

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

import run
from api import demo
from api.approvals import ApprovalDesk
from api.snapshot import LiveState
from bus.bus import Bus
from contracts.config import load_app_config
from coordinator.agent import Coordinator
from coordinator.llm_client import LLMClient
from coordinator.trace import TraceStore

DECISION_TYPES = ("intervention.plan", "eval.result", "decision.choice", "decision.guarded")


def wire(tmp_path, llm_mode="off", transport=None):
    """The real wiring of run.amain without the server."""
    cfg = load_app_config()
    cfg["paths"]["log_dir"] = str(tmp_path / "logs")
    bus = Bus()
    trace = TraceStore(tmp_path / "t.sqlite")
    trace.attach(bus)
    desk = ApprovalDesk(bus)
    desk.attach()
    live = LiveState(bus)
    live.attach()
    coordinator = Coordinator(bus, cfg, LLMClient(cfg, llm_mode, transport=transport))
    coordinator.start()
    controls = run.Controls(bus, cfg, types.SimpleNamespace(speed=0.0, world="fake", brains="fake"), "S02")
    controls.trace, controls.desk, controls.coordinator = trace, desk, coordinator
    seen = []
    bus.subscribe("*", lambda m: seen.append(m) if m.type in DECISION_TYPES else None, "test")
    return controls, seen


async def finish(controls):
    await controls.replay_task
    await controls.bus.drain()
    await controls.coordinator.flush_all()
    await controls.bus.drain()


def key(m):
    return tuple(getattr(m, f, None) for f in ("type", "plan_id", "option_id", "chosen_option_id", "decision_id"))


async def test_two_runs_give_same_decisions(tmp_path):
    controls, seen = wire(tmp_path)
    runs = []
    for _ in range(2):
        await controls.reset("S02")
        seen.clear()
        await finish(controls)
        runs.append([key(m) for m in seen])
    assert runs[0] and runs[0] == runs[1]
    assert any(k[1] == "plan-inc-S02-1-1" for k in runs[1])


async def test_reset_clears_trace_and_cards(tmp_path):
    controls, _ = wire(tmp_path)
    await controls.reset("S02")
    await finish(controls)
    assert controls.trace.list() and controls.desk.cards()
    await controls.reset()
    assert controls.trace.list() == [] and controls.desk.cards() == []
    assert controls.coordinator.n == {} and not controls.bus.live_state.timeline


def client(tmp_path):
    cfg = load_app_config()
    cfg["paths"]["log_dir"] = str(tmp_path)
    calls = []

    class Stub:
        scenario, world, brains = "S02", "fake", "fake"

        async def reset(self, scenario=None):
            calls.append(("reset", scenario))

        async def replay_log(self, name):
            calls.append(("log", name))

    app = FastAPI()
    app.include_router(demo.router(Stub(), cfg))
    return TestClient(app), calls


def test_replay_log_rejects_unknown_name(tmp_path):
    (tmp_path / "a.jsonl").write_text("")
    c, calls = client(tmp_path)
    assert c.get("/api/demo/logs").json() == ["a.jsonl"]
    for bad in ("../x", "..\\x", "b.jsonl", "", None, 3, "sub/a.jsonl"):
        assert c.post("/api/demo/replay-log", json={"name": bad}).status_code == 400
    assert c.post("/api/demo/replay-log", json={"name": "a.jsonl"}).status_code == 200
    assert calls == [("log", "a.jsonl")]


def test_steps_without_fixture_are_disabled(tmp_path):
    c, calls = client(tmp_path)
    steps = {s["id"]: s for s in c.get("/api/demo/steps").json()}
    assert steps["crash"]["enabled"] and "reason" not in steps["crash"]
    assert not steps["calm"]["enabled"] and steps["calm"]["reason"]
    assert not steps["pitch"]["enabled"] and steps["pitch"]["reason"]
    assert c.post("/api/demo/step/calm").status_code == 409
    assert c.post("/api/demo/step/nope").status_code == 404
    assert c.post("/api/demo/step/crash").status_code == 200 and calls == [("reset", "S02")]
    assert c.post("/api/demo/reset", json={"scenario": "../x"}).status_code == 400
    assert c.post("/api/demo/reset", json={"scenario": "S99"}).status_code == 404
    st = c.get("/api/demo/status").json()
    assert st["llm_mode"] == "off" and st["world"] == "fake" and "offline_ready" in st


async def test_cached_run_makes_no_network_calls(tmp_path):
    def boom(request):
        raise AssertionError(f"network call to {request.url}")

    controls, seen = wire(tmp_path, "cache", httpx.MockTransport(boom))
    controls.bus.publish(run.load_net_info())
    await controls.reset("S23")
    await finish(controls)
    assert any(o.option_id.endswith("-llm1") for m in seen if m.type == "intervention.plan" for o in m.options)
