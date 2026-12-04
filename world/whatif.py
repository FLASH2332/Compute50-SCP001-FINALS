"""What-if sandbox: rule checks and predicted impact of an action against doing nothing.

It only asks questions: it holds no way to publish a command. The evaluator publishes its
eval.result messages as usual, with a plan_id starting "whatif-".
"""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict

from world.messages import EvalResult
from world.network import CONFIG

SETTINGS = CONFIG["whatif"]


class WhatIfResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok", "blocked", "not_available"]
    verdicts: list[dict] = []  # per action: action_id, tier, checks[]
    failed_rules: list[dict] = []
    impact: EvalResult | None = None
    do_nothing: EvalResult | None = None
    detail: str = ""


class WhatIf:
    """`check(option)` is the Guard's rule check, bound to a current snapshot: it returns one
    verdict per action with `tier` and `checks` (rule_id, passed, margin, detail)."""

    def __init__(self, evaluator, check):
        self._evaluator = evaluator
        self._check = check

    async def try_actions(self, actions, horizon_s=None, timeout_s=None):
        option = {"option_id": "whatif", "actions": list(actions)}
        try:
            verdicts = [v if isinstance(v, dict) else v.model_dump() for v in self._check(option)]
            failed = [c for v in verdicts for c in v["checks"] if not c["passed"]]
            blocked = any(v["tier"] == "BLOCKED" for v in verdicts)
        except Exception as error:  # no rule check, no answer
            return WhatIfResult(status="not_available", detail=f"rule check failed: {error}")
        shown = {"verdicts": verdicts, "failed_rules": failed}
        if blocked:
            return WhatIfResult(status="blocked", **shown)
        do_nothing, impact = await self._evaluator.evaluate_plan(
            f"whatif-{uuid.uuid4().hex[:8]}", [option], horizon_s=horizon_s,
            timeout_s=timeout_s or SETTINGS["timeout_s"], background=True,
        )
        problems = [f"{r.option_id}: {r.status} {r.detail}" for r in (impact, do_nothing) if r.status != "ok"]
        return WhatIfResult(
            status="not_available" if problems else "ok", impact=impact, do_nothing=do_nothing,
            detail="; ".join(problems), **shown,
        )
