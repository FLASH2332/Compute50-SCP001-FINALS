"""B's chooser asks for an 8 s look-ahead; in the joined run a 600 s copy needs ~22 s, so the world's limit applies."""

from integration.run import LookAhead
from world.evaluator import SETTINGS


class Live:
    now = 0.0

    def __init__(self):
        self.asked = None

    async def evaluate_plan(self, plan_id, options, horizon_s=None, timeout_s=None):
        self.asked = (horizon_s, timeout_s)
        return []


class Translator:
    def to_world(self, kind, params, now, ttl_s):
        return params


async def test_look_ahead_uses_the_worlds_limit_not_bs_8_seconds():
    live = Live()
    await LookAhead(live, Translator()).evaluate_plan("p", [], horizon_s=600, timeout_s=8.0)
    assert live.asked == (600, SETTINGS["timeout_s"])


def test_the_worlds_limit_fits_one_600_s_copy():
    assert SETTINGS["timeout_s"] == 30 and SETTINGS["horizon_s"] == 600  # joined run: two copies took 22.1 s
