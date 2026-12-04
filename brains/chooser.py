"""B7: Chooser that drops BLOCKED options, checks 5% gain over do-nothing, and calls Guard.review."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from uuid import uuid4

from decision_contracts.interfaces import Evaluator, Snapshot
from decision_contracts.messages import (
    DecisionChoice,
    DecisionGuarded,
    EvalResult,
    InterventionPlan,
    ProposalOption,
    Tier,
    weakest_provenance,
)
from guard.guard import SafetyGuard
from brains.bandit import ContextualBandit
from brains.config import PolicyConfig, load_policy_config
from brains.scorecard import BlockedOptionRecord, Scorecard


@dataclass
class ChooseResult:
    choice: DecisionChoice
    guarded: DecisionGuarded
    blocked_options: list[BlockedOptionRecord] = field(default_factory=list)
    all_options_blocked: bool = False
    operator_alert: str | None = None
    # Set when a real option was chosen, so outcome.measure can teach the bandit.
    bandit_context: str | None = None
    bandit_arm: str | None = None


def arm_signature(option: ProposalOption) -> str:
    """Stable bandit arm for an option: the sorted kinds of what it does."""
    kinds = sorted(a.kind.value for a in option.actions)
    return "+".join(kinds) if kinds else option.option_id


class Chooser:
    """Evaluates plan options, filters BLOCKED ones, picks best vs do-nothing, and calls Guard."""

    def __init__(
        self,
        guard: SafetyGuard,
        evaluator: Evaluator,
        config: PolicyConfig | None = None,
        bandit: ContextualBandit | None = None,
    ) -> None:
        self.guard = guard
        self.evaluator = evaluator
        self.cfg = config or load_policy_config()
        self.scorecard = Scorecard(self.cfg)
        self.bandit = bandit

    async def choose(
        self,
        plan: InterventionPlan,
        snapshot: Snapshot,
        confidence: float = 1.0,
        horizon_s: int = 600,
        eval_timeout_s: float = 8.0,
    ) -> ChooseResult:
        # Pre-check every option with Guard.check (no LLM/ML)
        blocked_rules: dict[str, list[str]] = {}
        for opt in plan.options:
            verdicts = self.guard.check(
                opt, snapshot, confidence=confidence, incident_id=plan.incident_id
            )
            failed = [
                c.rule_id
                for v in verdicts
                for c in v.checks
                if not c.passed and c.tier_on_fail == Tier.BLOCKED
            ]
            if failed:
                blocked_rules[opt.option_id] = failed

        # Evaluate only non-blocked options + do_nothing (never waste look-ahead on illegal actions)
        eval_map: dict[str, EvalResult] = {}
        has_do_nothing = any(o.option_id == "do_nothing" for o in plan.options)
        options_to_eval = [o for o in plan.options if o.option_id not in blocked_rules]
        if not has_do_nothing:
            options_to_eval.append(ProposalOption(option_id="do_nothing", actions=[]))

        evaluate_plan_fn = getattr(self.evaluator, "evaluate_plan", None)
        if callable(evaluate_plan_fn):
            results = await evaluate_plan_fn(
                plan.plan_id,
                [o for o in options_to_eval if o.option_id != "do_nothing"],
                horizon_s,
                eval_timeout_s,
            )
            for res in results:
                eval_map[res.option_id] = res
        else:
            for opt in options_to_eval:
                eval_map[opt.option_id] = await self.evaluator.evaluate(
                    plan.plan_id, opt, horizon_s, eval_timeout_s
                )

        arm_by_option = {o.option_id: arm_signature(o) for o in plan.options}
        sc = self.scorecard.evaluate_scores(eval_map, blocked_rules, do_nothing_id="do_nothing")

        non_dn_candidates = [s for s in sc.scores if s.option_id != "do_nothing"]
        all_blocked = len(plan.options) > 0 and len(non_dn_candidates) == 0 and len(sc.blocked_options) > 0

        chosen_id = "do_nothing"
        if non_dn_candidates:
            best = non_dn_candidates[0]
            ev_best = eval_map.get(best.option_id)
            if (
                ev_best is not None
                and ev_best.status == "ok"
                and best.total >= self.cfg.min_gain_over_do_nothing
            ):
                chosen_id = best.option_id
                if self.bandit is not None:
                    ctx_key = self._bandit_context(plan, snapshot)
                    non_dn_scores = [s for s in sc.scores if s.option_id != "do_nothing"]
                    picked = self.bandit.select_among_near_best(
                        ctx_key,
                        non_dn_scores,
                        blocked_ids=set(blocked_rules.keys()),
                        arm_of=arm_by_option,
                    )
                    if picked and eval_map.get(picked) and eval_map[picked].status == "ok":
                        chosen_id = picked

        chosen_eval = eval_map.get(chosen_id)
        option_evaluated = chosen_eval is not None and chosen_eval.status == "ok"

        choice = DecisionChoice(
            msg_id=str(uuid4()),
            source="chooser",
            ts_sim=snapshot.taken_at_sim,
            ts_wall=time.time(),
            correlation_id=plan.correlation_id,
            # Scores come from the evaluator: FakeEvaluator output is SYNTHETIC, twin is SIM.
            provenance=weakest_provenance(
                plan.provenance, *(e.provenance for e in eval_map.values())
            ),
            plan_id=plan.plan_id,
            chosen_option_id=chosen_id,
            scores=sc.scores,
            weights=sc.weights,
            confidence=confidence,
        )
        guarded = self.guard.review(
            choice=choice,
            plan=plan,
            snapshot=snapshot,
            option_evaluated=option_evaluated,
        )

        alert: str | None = None
        if all_blocked:
            failed_summary = ", ".join(
                f"{b.option_id}: {b.failed_rules}" for b in sc.blocked_options
            )
            alert = f"All proposed options blocked by Guard ({failed_summary})"

        bandit_ctx: str | None = None
        bandit_arm: str | None = None
        if chosen_id != "do_nothing":
            bandit_ctx = self._bandit_context(plan, snapshot)
            bandit_arm = arm_by_option.get(chosen_id, chosen_id)

        return ChooseResult(
            choice=choice,
            guarded=guarded,
            blocked_options=sc.blocked_options,
            all_options_blocked=all_blocked,
            operator_alert=alert,
            bandit_context=bandit_ctx,
            bandit_arm=bandit_arm,
        )

    @staticmethod
    def _bandit_context(plan: InterventionPlan, snapshot: Snapshot) -> str:
        inc = snapshot.incidents.get(plan.incident_id)
        inc_kind = inc.kind.value if inc else "crash"
        hour = int(snapshot.sim_time_of_day_hhmm.split(":")[0])
        is_rain = snapshot.weather is not None and snapshot.weather.rain_mm_h > 0.0
        return ContextualBandit.context_key(inc_kind, hour, is_rain)
