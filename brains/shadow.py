"""B11: Authority ladder (shadow -> advise -> act) with human-gated promotion and drift demotion."""

from __future__ import annotations

import time
from enum import StrEnum
from uuid import uuid4

from decision_contracts.messages import PolicyProposal, Provenance


class AuthorityStage(StrEnum):
    SHADOW = "shadow"
    ADVISE = "advise"
    ACT = "act"


class ShadowChallengerManager:
    """Evaluates a challenger model in shadow and manages promotion/drift demotion."""

    def __init__(
        self,
        component: str = "forecaster",
        min_episodes: int = 30,
        drift_threshold: float = 0.15,
    ) -> None:
        self.component = component
        self.min_episodes = min_episodes
        self.drift_threshold = drift_threshold
        self.stage = AuthorityStage.SHADOW
        self.shadow_log: list[dict[str, float]] = []
        self._proposals: dict[str, PolicyProposal] = {}

    def record_shadow_episode(
        self, challenger_err: float, incumbent_err: float
    ) -> None:
        """Shadow predictions are logged only — never forwarded to Guard."""
        self.shadow_log.append(
            {"challenger_err": challenger_err, "incumbent_err": incumbent_err}
        )

    def check_promotion(self, now_sim: float) -> PolicyProposal | None:
        """Raise a pending PolicyProposal if challenger beats incumbent on 30+ episodes."""
        if len(self.shadow_log) < self.min_episodes:
            return None
        ch_mean = sum(e["challenger_err"] for e in self.shadow_log) / len(self.shadow_log)
        inc_mean = sum(e["incumbent_err"] for e in self.shadow_log) / len(self.shadow_log)
        if ch_mean >= inc_mean:
            return None

        prop = PolicyProposal(
            msg_id=str(uuid4()),
            source="shadow",
            ts_sim=now_sim,
            ts_wall=time.time(),
            correlation_id=f"promo-{self.component}",
            provenance=Provenance.SIM,
            component=self.component,
            change={"from_stage": self.stage.value, "to_stage": AuthorityStage.ACT.value},
            evidence={
                "episodes": len(self.shadow_log),
                "challenger_err": round(ch_mean, 4),
                "incumbent_err": round(inc_mean, 4),
            },
            status="pending",
        )
        self._proposals[prop.msg_id] = prop
        return prop

    def approve_promotion(self, proposal_id: str, operator_id: str) -> bool:
        """Promotion strictly requires explicit operator approval."""
        if not operator_id or proposal_id not in self._proposals:
            return False
        prop = self._proposals[proposal_id]
        self._proposals[proposal_id] = prop.model_copy(update={"status": "approved"})
        self.stage = AuthorityStage.ACT
        return True

    def check_drift(self, recent_err: float, baseline_err: float) -> bool:
        """Automatically demote back to SHADOW if drift exceeds threshold."""
        if self.stage != AuthorityStage.SHADOW and recent_err > baseline_err * (
            1.0 + self.drift_threshold
        ):
            self.stage = AuthorityStage.SHADOW
            return True
        return False
