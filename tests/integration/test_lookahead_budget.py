"""The look-ahead's wall-clock budget: 15 s per option, taken from config/world.yaml.

B's Chooser always asks for 8 s. A 600 s look-ahead of the evening peak takes about 9 to 11 s on
the demo laptop, so the limit that counts is A's configured one.
"""

import asyncio

from integration.run import LookAhead
from integration.world import LiveWorld
from world.evaluator import SETTINGS

EVENING_PEAK_PLUS_125_S = 64_925


class Asked:
    """Stands in for the live world: notes what the look-ahead was asked for."""

    now = 0.0

    async def evaluate_plan(self, plan_id, options, horizon_s=None, timeout_s=None):
        self.horizon_s, self.timeout_s = horizon_s, timeout_s
        return []


def test_the_budget_is_fifteen_seconds():
    assert SETTINGS["timeout_s"] == 15


async def test_the_configured_budget_replaces_the_one_b_asks_for():
    live = Asked()
    await LookAhead(live, translator=None).evaluate_plan("p", [], horizon_s=600, timeout_s=8.0)
    assert (live.horizon_s, live.timeout_s) == (600, SETTINGS["timeout_s"])


async def test_a_full_look_ahead_of_the_evening_peak_finishes():
    live = LiveWorld(lambda message: None, scenario="S05", paced=False, twin=False)
    live.start()
    try:
        while live.now < EVENING_PEAK_PLUS_125_S:
            await asyncio.sleep(0.2)
        results = await LookAhead(live, translator=None).evaluate_plan(
            "p", [{"option_id": "o", "actions": []}], horizon_s=600, timeout_s=8.0)  # as B asks
    finally:
        live.stop()
    assert [(r.option_id, r.status, r.detail) for r in results] == [("do_nothing", "ok", ""), ("o", "ok", "")]
