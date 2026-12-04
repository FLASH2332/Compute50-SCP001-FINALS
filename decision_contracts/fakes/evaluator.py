"""FakeEvaluator for Person B's independent testing."""

from __future__ import annotations

import time
from uuid import uuid4

from decision_contracts.messages import EvalResult, ProposalOption, Provenance


class FakeEvaluator:
    """Deterministic table-backed Evaluator with an optional timeout mode."""

    def __init__(
        self,
        table: dict[str, dict[str, float]] | None = None,
        timeout_options: set[str] | None = None,
    ) -> None:
        self.table = table or {}
        self.timeout_options = timeout_options or set()

    async def evaluate(
        self,
        plan_id: str,
        option: ProposalOption,
        horizon_s: int,
        timeout_s: float,
    ) -> EvalResult:
        if option.option_id in self.timeout_options:
            return EvalResult(
                msg_id=str(uuid4()),
                source="evaluator",
                ts_sim=0.0,
                ts_wall=time.time(),
                correlation_id=plan_id,
                provenance=Provenance.SYNTHETIC,
                plan_id=plan_id,
                option_id=option.option_id,
                status="timeout",
                horizon_s=horizon_s,
            )

        metrics = self.table.get(option.option_id, {})
        return EvalResult(
            msg_id=str(uuid4()),
            source="evaluator",
            ts_sim=0.0,
            ts_wall=time.time(),
            correlation_id=plan_id,
            provenance=Provenance.SYNTHETIC,
            plan_id=plan_id,
            option_id=option.option_id,
            status="ok",
            horizon_s=horizon_s,
            delay_s=metrics.get("delay_s", 120.0),
            queue_veh=metrics.get("queue_veh", 15.0),
            conflicts=int(metrics.get("conflicts", 2)),
            ev_eta_s=metrics.get("ev_eta_s", 90.0),
            disruption=metrics.get("disruption", 0.1),
            equity=metrics.get("equity", 0.9),
        )
