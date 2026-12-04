"""B4: Safety-risk scorer with Empirical Bayes black-spot prior and hysteresis."""

from __future__ import annotations

import time
from dataclasses import dataclass
from uuid import uuid4

from decision_contracts.messages import Provenance, RiskScore
from brains.config import PolicyConfig, load_policy_config


@dataclass(frozen=True)
class RiskInputs:
    segment_id: str
    ttc_conflicts_per_min: float = 0.0
    speeding_share: float = 0.0        # 0..1
    rain_mm_h: float = 0.0
    in_school_window: bool = False
    is_school_zone: bool = False
    past_crashes: int = 0
    exposure_years: float = 1.0        # low exposure -> shrunk by EB prior
    lit: bool = True
    is_night: bool = False
    has_pothole_or_waterlogging: bool = False


@dataclass(frozen=True)
class RiskEvaluation:
    message: RiskScore
    alert_active: bool


class SafetyRiskScorer:
    """Computes additive risk factor contributions and hysteresis alert state."""

    def __init__(self, config: PolicyConfig | None = None) -> None:
        self.cfg = config or load_policy_config()
        self._alert_state: dict[str, bool] = {}

    def score(
        self,
        inp: RiskInputs,
        now_sim: float,
        correlation_id: str,
    ) -> RiskEvaluation:
        # Factor contributions (designed to sum to score in [0, 1])
        ttc_factor = min(0.25, (inp.ttc_conflicts_per_min / 6.0) * 0.25)
        speeding_factor = min(0.15, max(0.0, inp.speeding_share) * 0.15)
        rain_factor = min(0.20, (max(0.0, inp.rain_mm_h) / 25.0) * 0.20)
        school_factor = 0.15 if (inp.in_school_window and inp.is_school_zone) else 0.0

        # Empirical Bayes shrinkage: prevents 1 past crash from creating a black spot
        alpha_prior = 5.0
        prior_rate = 0.1
        eb_rate = (inp.past_crashes + alpha_prior * prior_rate) / (
            max(0.1, inp.exposure_years) + alpha_prior
        )
        # Subtract baseline prior so 0 crashes -> 0, 1 crash -> tiny, many crashes -> up to 0.15
        eb_excess = max(0.0, eb_rate - prior_rate)
        blackspot_factor = min(0.15, eb_excess * 0.15)

        unlit_factor = 0.10 if (not inp.lit and inp.is_night) else 0.0
        hazard_factor = 0.15 if inp.has_pothole_or_waterlogging else 0.0

        factors = {
            "ttc_conflicts": round(ttc_factor, 4),
            "speeding": round(speeding_factor, 4),
            "rain": round(rain_factor, 4),
            "school_window": round(school_factor, 4),
            "blackspot_eb": round(blackspot_factor, 4),
            "unlit_night": round(unlit_factor, 4),
            "road_hazard": round(hazard_factor, 4),
        }

        raw_sum = sum(factors.values())
        if raw_sum > 1.0:
            scale = 1.0 / raw_sum
            factors = {k: round(v * scale, 4) for k, v in factors.items()}
            total = round(sum(factors.values()), 4)
        else:
            total = round(raw_sum, 4)

        # Hysteresis: on >= 0.7, off < 0.6
        prev = self._alert_state.get(inp.segment_id, False)
        if total >= self.cfg.risk_alert_on:
            active = True
        elif total < self.cfg.risk_alert_off:
            active = False
        else:
            active = prev
        self._alert_state[inp.segment_id] = active

        msg = RiskScore(
            msg_id=str(uuid4()),
            source="risk",
            ts_sim=now_sim,
            ts_wall=time.time(),
            correlation_id=correlation_id,
            provenance=Provenance.SIM,
            segment_id=inp.segment_id,
            score=total,
            factors=factors,
        )
        return RiskEvaluation(message=msg, alert_active=active)
