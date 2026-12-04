"""The fixtures' fake decisions must refer to the plan the real Coordinator publishes."""

import pytest

from bus.bus import Bus
from bus.replay import replay
from contracts.config import load_app_config
from contracts.fixtures import load
from coordinator.agent import Coordinator
from coordinator.llm_client import LLMClient

SCENARIOS = ["S02", "S05", "S07", "S14", "S15", "S17", "S19", "S23"]


@pytest.mark.parametrize("name", SCENARIOS)
async def test_fixture_decisions_refer_to_coordinator_plan(name):
    bus, cfg, plans = Bus(), load_app_config(), {}
    bus.subscribe("intervention.plan", lambda m: plans.setdefault(m.plan_id, {o.option_id for o in m.options}), "t")
    coordinator = Coordinator(bus, cfg, LLMClient(cfg, "cache"))  # cache: S23 gets its LLM option offline
    coordinator.start()
    await replay(bus, f"fixtures/{name}.jsonl", speed=0)
    await bus.drain()
    await coordinator.flush_all()
    await bus.drain()

    for m in load(f"fixtures/{name}.jsonl"):
        if m.type in ("eval.result", "decision.guarded"):
            assert m.option_id in plans.get(m.plan_id, set()), (m.type, m.plan_id, m.option_id, plans)
        if m.type == "decision.choice":
            assert set(m.scores) <= plans.get(m.plan_id, set()), (m.plan_id, set(m.scores), plans)
    if name == "S23":
        assert any(o.endswith("-llm1") for opts in plans.values() for o in opts)
