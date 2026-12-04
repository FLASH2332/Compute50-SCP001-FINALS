"""Tier computation (Section 2 & B6 of Team Plan)."""

from __future__ import annotations

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    BASE_TIER,
    Action,
    ActionKind,
    ActionVerdict,
    IncidentKind,
    RuleCheck,
    Tier,
)
from guard.config import GuardConfig
from guard.standing import StandingApprovalStore

_EVAL_EXEMPT = {ActionKind.VMS_TEMPLATE, ActionKind.SPEED_ADVISORY}


def compute_verdict(
    action: Action,
    checks: list[RuleCheck],
    used_assumed_or_stale: bool,
    confidence: float,
    option_evaluated: bool,
    snapshot: Snapshot,
    cfg: GuardConfig,
    standing_store: StandingApprovalStore | None = None,
    incident_kind: IncidentKind | None = None,
) -> ActionVerdict:
    """Compute final Tier for `action` following the 4-step Guard order."""
    base_tier = BASE_TIER.get(action.kind, Tier.BLOCKED)

    # 1. Strictest of base tier and every rule result.
    tier = base_tier
    any_failed = False
    for chk in checks:
        if not chk.passed:
            # Any failed rule (even one whose fail-tier equals the base tier) means a human
            # must look; it must never be waved through by a standing approval.
            any_failed = True
            if chk.tier_on_fail > tier:
                tier = chk.tier_on_fail

    # 2. Raise one step (never past APPROVE) if low confidence or assumed/stale input.
    uncertain = confidence < cfg.low_confidence_threshold or used_assumed_or_stale
    if uncertain and tier < Tier.APPROVE:
        tier = Tier(min(int(Tier.APPROVE), int(tier) + 1))

    # 3. If eval.required is on and option was not evaluated, raise to at least APPROVE.
    needs_eval = (
        cfg.eval_required
        and not option_evaluated
        and action.kind not in _EVAL_EXEMPT
    )
    if needs_eval and tier < Tier.APPROVE:
        tier = Tier.APPROVE

    # 4. Standing approval: lowers APPROVE -> AUTO_NOTIFY only when APPROVE came from the
    #    base tier alone: every rule passed, inputs are confident and fresh, and evaluated.
    standing_id: str | None = None
    if (
        not snapshot.manual_mode
        and standing_store is not None
        and tier == Tier.APPROVE
        and base_tier == Tier.APPROVE
        and action.kind != ActionKind.LANE_REVERSAL
        and not any_failed
        and not uncertain
        and not needs_eval
    ):
        sa = standing_store.find_match(action, incident_kind, snapshot.taken_at_wall)
        if sa is not None:
            tier = Tier.AUTO_NOTIFY
            standing_id = sa.standing_id

    # Manual mode (X1): raise AUTO / AUTO_NOTIFY to APPROVE; BLOCKED stays BLOCKED.
    if snapshot.manual_mode and tier < Tier.APPROVE:
        tier = Tier.APPROVE

    return ActionVerdict(
        action_id=action.action_id,
        tier=tier,
        checks=checks,
        used_assumed_or_stale=used_assumed_or_stale,
        standing_approval_id=standing_id,
    )
