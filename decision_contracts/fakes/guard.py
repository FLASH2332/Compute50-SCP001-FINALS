"""FakeGuard for Person C's independent testing (until H10 pair swap)."""

from __future__ import annotations

import time
from uuid import uuid4

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    ActionKind,
    ActionVerdict,
    DecisionChoice,
    DecisionGuarded,
    ExecCommand,
    InterventionPlan,
    OperatorResponse,
    ProposalOption,
    Provenance,
    Tier,
)


class FakeGuard:
    """Everything APPROVE except VMS_TEMPLATE AUTO (Section 2)."""

    def __init__(self) -> None:
        self._plans: dict[str, InterventionPlan] = {}
        self._decisions: dict[str, DecisionGuarded] = {}
        self._handled_actions: set[str] = set()

    def check(
        self, option: ProposalOption, snapshot: Snapshot
    ) -> list[ActionVerdict]:
        return [
            ActionVerdict(
                action_id=a.action_id,
                tier=Tier.AUTO
                if a.kind == ActionKind.VMS_TEMPLATE
                else Tier.APPROVE,
                checks=[],
            )
            for a in option.actions
        ]

    def review(
        self,
        choice: DecisionChoice,
        plan: InterventionPlan,
        snapshot: Snapshot,
    ) -> DecisionGuarded:
        option = next(
            (o for o in plan.options if o.option_id == choice.chosen_option_id),
            ProposalOption(option_id=choice.chosen_option_id, actions=[]),
        )
        verdicts = self.check(option, snapshot)
        decision = DecisionGuarded(
            msg_id=str(uuid4()),
            source="guard",
            ts_sim=snapshot.taken_at_sim,
            ts_wall=time.time(),
            correlation_id=plan.correlation_id,
            provenance=Provenance.SYNTHETIC,
            decision_id=f"dec-{uuid4().hex[:8]}",
            plan_id=plan.plan_id,
            incident_id=plan.incident_id,
            option_id=option.option_id,
            verdicts=verdicts,
            confidence=choice.confidence,
            timeout_s=120.0,
            fallback_action_ids=[],
            expires_at_sim=snapshot.taken_at_sim + 120.0,
        )
        self._plans[plan.plan_id] = plan
        self._decisions[decision.decision_id] = decision
        return decision

    def authorize(
        self, response: OperatorResponse, snapshot: Snapshot
    ) -> list[ExecCommand]:
        if response.decision != "approve":
            return []
        decision = self._decisions.get(response.decision_id)
        if decision is None:
            return []
        plan = self._plans.get(decision.plan_id)
        if plan is None:
            return []
        option = next(
            (o for o in plan.options if o.option_id == decision.option_id), None
        )
        if option is None:
            return []

        commands: list[ExecCommand] = []
        for action in option.actions:
            if (
                action.action_id in response.action_ids
                and action.action_id not in self._handled_actions
            ):
                self._handled_actions.add(action.action_id)
                commands.append(
                    ExecCommand(
                        msg_id=str(uuid4()),
                        source="guard",
                        ts_sim=snapshot.taken_at_sim,
                        ts_wall=time.time(),
                        correlation_id=decision.correlation_id,
                        provenance=Provenance.SYNTHETIC,
                        decision_id=decision.decision_id,
                        action=action,
                        authorised_by="operator",
                        operator_id=response.operator_id,
                    )
                )
        return commands
