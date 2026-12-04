"""SafetyGuard: the sole publisher of exec.command (Task B6)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from uuid import uuid4

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    weakest_provenance,
    Action,
    ActionKind,
    ActionVerdict,
    DecisionChoice,
    DecisionGuarded,
    ExecCommand,
    IncidentStatus,
    InterventionPlan,
    OperatorResponse,
    ProposalOption,
    Tier,
)
from guard.config import GuardConfig, load_guard_config
from guard.rules import evaluate_action_rules
from guard.standing import StandingApprovalStore
from guard.tiers import compute_verdict


@dataclass
class TimeoutResult:
    """What happened when an approval timed out. escalate=True means a human must be told."""

    commands: list[ExecCommand] = field(default_factory=list)
    escalate: bool = True
    reason: str = ""


@dataclass
class AuthorizationResult:
    commands: list[ExecCommand] = field(default_factory=list)
    refusals: dict[str, str] = field(default_factory=dict)


class SafetyGuard:
    """Deterministic code-level safety gate for all traffic interventions."""

    def __init__(
        self,
        config: GuardConfig | None = None,
        standing_store: StandingApprovalStore | None = None,
    ) -> None:
        self.cfg = config or load_guard_config()
        self.standing_store = standing_store or StandingApprovalStore(
            max_duration_s=self.cfg.standing_approval_max_duration_s
        )
        self._plans: dict[str, InterventionPlan] = {}
        self._decisions: dict[str, DecisionGuarded] = {}
        self._handled_actions: set[str] = set()
        self.audit_log: list[dict[str, object]] = []

    def check(
        self,
        option: ProposalOption,
        snapshot: Snapshot,
        confidence: float = 1.0,
        option_evaluated: bool = True,
        incident_id: str | None = None,
    ) -> list[ActionVerdict]:
        """Pure rule + tier check for every action in `option`."""
        inc = snapshot.incidents.get(incident_id) if incident_id else None
        inc_kind = inc.kind if inc else None
        verdicts: list[ActionVerdict] = []
        for action in option.actions:
            rule_out = evaluate_action_rules(action, snapshot, self.cfg)
            verdict = compute_verdict(
                action=action,
                checks=rule_out.checks,
                used_assumed_or_stale=rule_out.used_assumed_or_stale,
                confidence=confidence,
                option_evaluated=option_evaluated,
                snapshot=snapshot,
                cfg=self.cfg,
                standing_store=self.standing_store,
                incident_kind=inc_kind,
            )
            verdicts.append(verdict)
        return verdicts

    def review(
        self,
        choice: DecisionChoice,
        plan: InterventionPlan,
        snapshot: Snapshot,
        option_evaluated: bool = True,
    ) -> DecisionGuarded:
        """Review the chosen option and produce a DecisionGuarded with timeout & fallbacks."""
        option = next(
            (o for o in plan.options if o.option_id == choice.chosen_option_id),
            ProposalOption(option_id=choice.chosen_option_id, actions=[]),
        )
        verdicts = self.check(
            option=option,
            snapshot=snapshot,
            confidence=choice.confidence,
            option_evaluated=option_evaluated,
            incident_id=plan.incident_id,
        )

        has_corridor = any(a.kind == ActionKind.GREEN_CORRIDOR for a in option.actions)
        timeout_s = (
            self.cfg.approval_timeout_corridor_s
            if has_corridor
            else self.cfg.approval_timeout_default_s
        )

        fallback_ids: list[str] = []
        if choice.confidence >= self.cfg.low_confidence_threshold and not snapshot.manual_mode:
            verdict_by_id = {v.action_id: v for v in verdicts}
            safe_set = set(plan.safe_subset)
            for action in option.actions:
                if action.action_id not in safe_set:
                    continue
                v = verdict_by_id[action.action_id]
                if v.tier in (Tier.AUTO, Tier.AUTO_NOTIFY):
                    fallback_ids.append(action.action_id)
                elif self._is_corridor_timeout_eligible(action, v):
                    fallback_ids.append(action.action_id)

        decision = DecisionGuarded(
            msg_id=str(uuid4()),
            source="guard",
            ts_sim=snapshot.taken_at_sim,
            ts_wall=time.time(),
            correlation_id=plan.correlation_id,
            provenance=weakest_provenance(choice.provenance, plan.provenance),
            decision_id=f"dec-{uuid4().hex[:8]}",
            plan_id=plan.plan_id,
            incident_id=plan.incident_id,
            option_id=option.option_id,
            verdicts=verdicts,
            confidence=choice.confidence,
            timeout_s=timeout_s,
            fallback_action_ids=fallback_ids,
            expires_at_sim=snapshot.taken_at_sim + timeout_s,
        )
        self._plans[plan.plan_id] = plan
        self._decisions[decision.decision_id] = decision
        return decision

    def auto_commands(
        self, decision: DecisionGuarded, snapshot: Snapshot
    ) -> list[ExecCommand]:
        """Emit ExecCommands for AUTO / AUTO_NOTIFY actions (unless manual mode)."""
        if snapshot.manual_mode:
            return []
        try:
            option = self._get_option(decision)
            if option is None:
                return []
            verdict_by_id = {v.action_id: v for v in decision.verdicts}
            commands: list[ExecCommand] = []
            for action in option.actions:
                v = verdict_by_id.get(action.action_id)
                if v is None or v.tier not in (Tier.AUTO, Tier.AUTO_NOTIFY):
                    continue
                if action.action_id in self._handled_actions:
                    continue
                if not self._fresh_rules_pass(action, snapshot):
                    continue
                self._handled_actions.add(action.action_id)
                auth_by = (
                    "standing approval" if v.standing_approval_id else "auto"
                )
                if v.standing_approval_id:
                    self.standing_store.record_use(
                        v.standing_approval_id,
                        action.action_id,
                        decision.decision_id,
                        snapshot.taken_at_wall,
                    )
                commands.append(
                    self._make_command(decision, action, snapshot, auth_by, None)
                )
            return commands
        except Exception:
            return []

    def handle_timeout(
        self, decision_id: str, snapshot: Snapshot
    ) -> list[ExecCommand]:
        """Execute only eligible safe_subset fallback actions on approval timeout."""
        return self.timeout_detailed(decision_id, snapshot).commands

    def timeout_detailed(self, decision_id: str, snapshot: Snapshot) -> TimeoutResult:
        """Approval timed out: run eligible safe_subset fallbacks and say whether to escalate."""
        if snapshot.manual_mode:
            return TimeoutResult(reason="manual mode: nothing runs without an operator")
        try:
            decision = self._decisions.get(decision_id)
            if decision is None:
                return TimeoutResult(reason="unknown decision_id")
            if decision.confidence < self.cfg.low_confidence_threshold:
                return TimeoutResult(
                    reason=f"low confidence {decision.confidence:.2f}: nothing run on timeout"
                )
            if self._is_incident_cleared(decision.incident_id, snapshot):
                return TimeoutResult(escalate=False, reason="incident already cleared")
            option = self._get_option(decision)
            if option is None:
                return TimeoutResult(reason="plan/option not found")
            fallback_set = set(decision.fallback_action_ids)
            commands: list[ExecCommand] = []
            for action in option.actions:
                if action.action_id not in fallback_set:
                    continue
                if action.action_id in self._handled_actions:
                    continue
                if not self._fresh_rules_pass(action, snapshot):
                    continue
                self._handled_actions.add(action.action_id)
                commands.append(
                    self._make_command(
                        decision, action, snapshot, "timeout fallback", None
                    )
                )
            # The rest of the option still needs a human, so always escalate.
            return TimeoutResult(
                commands=commands,
                escalate=True,
                reason=f"ran {len(commands)} safe-subset action(s); rest needs operator",
            )
        except Exception as exc:  # fail closed: run nothing, tell a human
            return TimeoutResult(reason=f"timeout handling failed: {exc}")

    def authorize_detailed(
        self, response: OperatorResponse, snapshot: Snapshot
    ) -> AuthorizationResult:
        """Re-validate rules on fresh snapshot and authorize or refuse with reasons."""
        result = AuthorizationResult()
        try:
            decision = self._decisions.get(response.decision_id)
            if decision is None:
                for aid in response.action_ids:
                    result.refusals[aid] = "unknown decision_id"
                return result

            if response.decision != "approve":
                for aid in response.action_ids:
                    if aid in self._handled_actions:
                        result.refusals[aid] = "already handled"
                        self._record_audit(response, aid, "refused:already_handled")
                    else:
                        self._handled_actions.add(aid)
                        result.refusals[aid] = f"operator {response.decision}"
                        self._record_audit(response, aid, f"operator_{response.decision}")
                return result

            if snapshot.taken_at_sim > decision.expires_at_sim:
                for aid in response.action_ids:
                    result.refusals[aid] = "decision expired"
                return result

            if self._is_incident_cleared(decision.incident_id, snapshot):
                for aid in response.action_ids:
                    result.refusals[aid] = "incident already cleared"
                return result

            option = self._get_option(decision)
            if option is None:
                for aid in response.action_ids:
                    result.refusals[aid] = "plan/option not found"
                return result

            action_by_id = {a.action_id: a for a in option.actions}
            verdict_by_id = {v.action_id: v for v in decision.verdicts}

            for aid in response.action_ids:
                if aid in self._handled_actions:
                    result.refusals[aid] = "already handled"
                    self._record_audit(response, aid, "refused:already_handled")
                    continue
                action = action_by_id.get(aid)
                if action is None:
                    result.refusals[aid] = "action not in decision"
                    self._record_audit(response, aid, "refused:not_in_decision")
                    continue
                v = verdict_by_id.get(aid)
                if v is not None and v.tier == Tier.BLOCKED:
                    result.refusals[aid] = "blocked by safety rules"
                    self._record_audit(response, aid, "refused:blocked")
                    continue
                if v is not None and v.tier == Tier.HUMAN_ONLY and action.kind == ActionKind.DISPATCH_RECOMMEND:
                    pass  # operator may authorize dispatch recommendation

                fresh_out = evaluate_action_rules(action, snapshot, self.cfg)
                blocking = [
                    c for c in fresh_out.checks if not c.passed and c.tier_on_fail == Tier.BLOCKED
                ]
                if blocking:
                    result.refusals[aid] = (
                        f"failed {blocking[0].rule_id} on fresh snapshot: {blocking[0].detail}"
                    )
                    self._record_audit(response, aid, f"refused:{blocking[0].rule_id}")
                    continue

                self._handled_actions.add(aid)
                self._record_audit(response, aid, "authorized")
                result.commands.append(
                    self._make_command(
                        decision, action, snapshot, "operator", response.operator_id
                    )
                )
            return result
        except Exception:
            return AuthorizationResult(
                refusals={aid: "guard internal error" for aid in response.action_ids}
            )

    def authorize(
        self, response: OperatorResponse, snapshot: Snapshot
    ) -> list[ExecCommand]:
        """Guard protocol method returning authorized ExecCommands."""
        return self.authorize_detailed(response, snapshot).commands

    def _get_option(self, decision: DecisionGuarded) -> ProposalOption | None:
        plan = self._plans.get(decision.plan_id)
        if plan is None:
            return None
        return next(
            (o for o in plan.options if o.option_id == decision.option_id), None
        )

    def _is_incident_cleared(self, incident_id: str, snapshot: Snapshot) -> bool:
        inc = snapshot.incidents.get(incident_id)
        return inc is not None and inc.status in (
            IncidentStatus.CLEARED,
            IncidentStatus.REJECTED,
        )

    def _fresh_rules_pass(self, action: Action, snapshot: Snapshot) -> bool:
        out = evaluate_action_rules(action, snapshot, self.cfg)
        return not any(
            not c.passed and c.tier_on_fail == Tier.BLOCKED for c in out.checks
        )

    def _is_corridor_timeout_eligible(
        self, action: Action, verdict: ActionVerdict
    ) -> bool:
        if action.kind != ActionKind.GREEN_CORRIDOR or verdict.tier == Tier.BLOCKED:
            return False
        jids = action.params.get("junction_ids", [])
        hold = float(action.params.get("max_hold_s", 999.0))
        return (
            isinstance(jids, list)
            and 0 < len(jids) <= self.cfg.corridor_timeout_max_junctions
            and hold <= self.cfg.corridor_timeout_max_hold_s
            and all(c.passed for c in verdict.checks)
        )

    def _record_audit(
        self, response: OperatorResponse, action_id: str, outcome: str
    ) -> None:
        self.audit_log.append(
            {
                "decision_id": response.decision_id,
                "action_id": action_id,
                "operator_id": response.operator_id,
                "decision": response.decision,
                "reason": response.reason,
                "outcome": outcome,
                "ts_sim": response.ts_sim,
            }
        )

    @staticmethod
    def _make_command(
        decision: DecisionGuarded,
        action: Action,
        snapshot: Snapshot,
        authorised_by: str,
        operator_id: str | None,
    ) -> ExecCommand:
        return ExecCommand(
            msg_id=str(uuid4()),
            source="guard",
            ts_sim=snapshot.taken_at_sim,
            ts_wall=time.time(),
            correlation_id=decision.correlation_id,
            provenance=decision.provenance,
            decision_id=decision.decision_id,
            action=action,
            authorised_by=authorised_by,  # type: ignore[arg-type]
            operator_id=operator_id,
        )
