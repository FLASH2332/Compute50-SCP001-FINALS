"""X2: the operator tries an idea on a copy of the city; the live city does not change."""

import asyncio

import pytest

from world.bridge import World
from world.evaluator import Evaluator
from world.executor import Executor
from world.messages import Action
from world.network import load_network_info
from world.whatif import WhatIf


def allow(option):
    """Stands in for Guard.check: one verdict per action."""
    return [
        {"action_id": a.action_id, "tier": "APPROVE",
         "checks": [{"rule_id": "R14", "passed": True, "margin": None, "detail": ""}]}
        for a in option["actions"]
    ]


def forbid(option):
    return [
        {"action_id": a.action_id, "tier": "BLOCKED",
         "checks": [{"rule_id": "R14", "passed": True, "margin": None, "detail": ""},
                    {"rule_id": "R09", "passed": False, "margin": None, "detail": "route is closed"}]}
        for a in option["actions"]
    ]


def broken(option):
    raise RuntimeError("guard fell over")


class City:
    def __init__(self):
        self.messages = []
        self.world = World(publish=self.messages.append)
        self.executor = Executor(publish=self.messages.append)
        self.executor.attach(self.world)
        self.evaluator = Evaluator(publish=self.messages.append, executor=self.executor)
        self.evaluator.attach(self.world)
        self.world.start(seed=1, scenario="offpeak")
        for _ in range(30):
            self.world.step()
        segment = load_network_info().demo_od[0]
        self.lane = f"{segment}_1"
        self.closure = Action(kind="LANE_CLOSURE", action_id="try", ttl_s=600,
                              params={"segment": segment, "lane": 1, "until": 99999})

    def of(self, kind):
        return [m for m in self.messages if m.type == kind]

    def close(self):
        self.evaluator.close()
        self.world.close()


@pytest.fixture(scope="module")
def city():
    made = City()
    yield made
    made.close()


@pytest.fixture
def fresh(city):
    city.messages.clear()
    return city


def test_whatif_never_publishes_exec_command(fresh):
    """S44: closing a road in the sandbox shows impact and rules; the city is unchanged."""
    lane = fresh.world.conn.lane
    before = (lane.getAllowed(fresh.lane), lane.getDisallowed(fresh.lane), fresh.world.ts_sim)
    sandbox = WhatIf(fresh.evaluator, allow)

    result = asyncio.run(sandbox.try_actions([fresh.closure], horizon_s=60, timeout_s=60))

    assert result.status == "ok"
    assert result.verdicts == allow({"actions": [fresh.closure]})
    assert result.failed_rules == []
    assert result.impact.status == result.do_nothing.status == "ok"
    assert result.impact.delay_s > 0 and result.do_nothing.delay_s > 0
    assert result.impact.plan_id.startswith("whatif-")
    assert {m.type for m in fresh.messages} == {"eval.result"}
    assert (lane.getAllowed(fresh.lane), lane.getDisallowed(fresh.lane), fresh.world.ts_sim) == before
    assert fresh.executor.active() == []


def test_illegal_action_shows_failed_rule_without_evaluating(fresh):
    result = asyncio.run(WhatIf(fresh.evaluator, forbid).try_actions([fresh.closure], horizon_s=60))

    assert result.status == "blocked"
    assert [(r["rule_id"], r["detail"]) for r in result.failed_rules] == [("R09", "route is closed")]
    assert result.impact is None and result.do_nothing is None
    assert fresh.messages == []


def test_rule_check_that_fails_shows_not_available_without_evaluating(fresh):
    result = asyncio.run(WhatIf(fresh.evaluator, broken).try_actions([fresh.closure], horizon_s=60))

    assert result.status == "not_available"
    assert "guard fell over" in result.detail
    assert fresh.messages == []


def test_evaluator_timeout_shows_not_available(fresh):
    sandbox = WhatIf(fresh.evaluator, allow)
    result = asyncio.run(sandbox.try_actions([fresh.closure], horizon_s=900, timeout_s=0.5))

    assert result.status == "not_available"
    assert "timeout" in result.detail
    assert result.verdicts  # the rule checks are still shown


def test_action_the_city_would_refuse_shows_not_available(fresh):
    bad = Action(kind="LANE_CLOSURE", action_id="bad", ttl_s=600,
                 params={"segment": "no-such-road", "lane": 0, "until": 99999})
    result = asyncio.run(WhatIf(fresh.evaluator, allow).try_actions([bad], horizon_s=60, timeout_s=60))

    assert result.status == "not_available"
    assert "unknown segment" in result.detail


def test_live_requests_take_priority_over_whatif(fresh):
    finished = []

    async def both():
        sandbox = WhatIf(fresh.evaluator, allow)

        async def trial():
            result = await sandbox.try_actions([fresh.closure], horizon_s=300, timeout_s=60)
            finished.append("whatif")
            return result

        async def live():
            await asyncio.sleep(0.5)  # the sandbox is already running
            results = await fresh.evaluator.evaluate_plan("p1", [], horizon_s=300, timeout_s=60)
            finished.append("live")
            return results

        return await asyncio.gather(trial(), live())

    tried, live = asyncio.run(both())

    assert finished == ["live", "whatif"]
    assert [r.status for r in live] == ["ok"]
    assert tried.status == "ok"  # it was put off, not dropped
