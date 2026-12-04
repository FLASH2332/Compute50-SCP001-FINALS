from bus.bus import Bus
from bus.replay import replay
from contracts.fixtures import Foreign
from contracts.config import load_app_config
from coordinator.agent import Coordinator
from coordinator.llm_client import LLMClient
from coordinator.trace import TraceStore

KEYS = {"correlation_id", "incident", "trigger", "evidence", "reports", "forecast", "plan", "options",
        "conflicts_resolved", "choice", "guarded", "responses", "commands", "results", "outcome",
        "overrides", "timeline"}


async def loaded(tmp_path, name, db="t.sqlite"):
    bus, store = Bus(), TraceStore(tmp_path / db)
    store.attach(bus)
    cfg = load_app_config()
    coordinator = Coordinator(bus, cfg, LLMClient(cfg, "off"))  # publishes the plan, as in run.py
    coordinator.start()
    await replay(bus, f"fixtures/{name}.jsonl", speed=0)
    await bus.drain()
    await coordinator.flush_all()
    await bus.drain()
    return bus, store


async def test_trace_complete_for_s02_fixture(tmp_path):
    _, store = await loaded(tmp_path, "S02")
    t = store.get("inc-S02-1")
    assert set(t) == KEYS
    assert t["incident"]["status"] == "CONFIRMED" and t["trigger"]["status"] == "SUSPECTED"
    assert t["evidence"] and t["plan"]["plan_id"] == "plan-inc-S02-1-1"
    assert len(t["options"]) == 2 and all(o["eval"] and o["score"] for o in t["options"])
    assert t["choice"]["chosen_option_id"] == "plan-inc-S02-1-1-full"
    g = t["guarded"]
    assert g["decision_id"] == "dec-S02-1" and g["actions"][0]["checks"][0]["rule_id"] == "R01"
    assert len(t["commands"]) == 2 and len(t["results"]) == 2
    assert t["outcome"]["verdict"] == "improved"
    assert t["timeline"][0]["text"]
    assert [i["correlation_id"] for i in store.list()] == ["inc-S02-1"]


async def test_blocked_options_appear_with_rule(tmp_path):
    _, store = await loaded(tmp_path, "S07")
    t = store.get("inc-S07-1")
    blocked = [o for o in t["options"] if o["blocked_by"]]
    assert [o["blocked_by"] for o in blocked] == [["R08"]]


async def test_outcome_attaches_later(tmp_path):
    bus, store = await loaded(tmp_path, "S17")
    assert store.get("inc-S17-1")["outcome"] is None
    bus.publish(Foreign(type="outcome.measure", source="world", ts_sim=99999.0, correlation_id="inc-S17-1",
                        decision_id="dec-S17-1", before={}, after={}, predicted={}, verdict="improved"))
    await bus.drain()
    assert store.get("inc-S17-1")["outcome"]["verdict"] == "improved"


async def test_trace_survives_restart(tmp_path):
    _, store = await loaded(tmp_path, "S02")
    before = store.get("inc-S02-1")
    assert TraceStore(tmp_path / "t.sqlite").get("inc-S02-1") == before


async def test_missing_parts_are_null(tmp_path):
    bus, store = Bus(), TraceStore(tmp_path / "t.sqlite")
    store.attach(bus)
    bus.publish(Foreign(type="event.incident", source="brains.incident", ts_sim=1.0, correlation_id="c",
                        incident_id="c", kind="crash", segment_id="s", status="SUSPECTED"))
    await bus.drain()
    t = store.get("c")
    assert all(t[k] is None for k in ("plan", "choice", "guarded", "outcome", "forecast"))
    assert t["options"] == [] and t["responses"] == []
    assert store.get("nope") is None
