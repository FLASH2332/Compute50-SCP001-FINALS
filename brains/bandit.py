"""B10: Contextual Thompson-sampling Bandit with persistence."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

from decision_contracts.messages import OptionScore, OutcomeMeasure


@dataclass
class BetaArm:
    alpha: float = 1.0
    beta: float = 1.0


class ContextualBandit:
    """Thompson sampling over (incident_kind, time_bucket, rain_flag) -> arm_id."""

    def __init__(
        self,
        seed: int = 42,
        tie_band: float = 0.10,
        state_path: str | Path | None = None,
    ) -> None:
        self._rng = random.Random(seed)
        self.tie_band = tie_band
        self.state_path = Path(state_path) if state_path else None
        self._arms: dict[str, dict[str, BetaArm]] = {}
        if self.state_path and self.state_path.exists():
            self.load(self.state_path)

    @staticmethod
    def context_key(incident_kind: str, hour: int, is_rain: bool) -> str:
        if 7 <= hour < 11:
            tb = "am_peak"
        elif 16 <= hour < 21:
            tb = "pm_peak"
        else:
            tb = "off_peak"
        return f"{incident_kind}|{tb}|{'rain' if is_rain else 'dry'}"

    def select_among_near_best(
        self,
        context: str,
        scored_options: list[OptionScore],
        blocked_ids: set[str] | None = None,
        auto_ids: set[str] | None = None,
        acting_alone: bool = False,
        arm_of: dict[str, str] | None = None,
    ) -> str | None:
        """Select only among non-blocked, scored options within 10% of best (and AUTO if acting alone)."""
        blocked = blocked_ids or set()
        eligible = [s for s in scored_options if s.option_id not in blocked]
        if acting_alone and auto_ids is not None:
            eligible = [s for s in eligible if s.option_id in auto_ids]
        if not eligible:
            return None

        best_score = max(s.total for s in eligible)
        threshold = best_score - max(0.0, abs(best_score) * self.tie_band)
        if best_score > 0:
            threshold = best_score * (1.0 - self.tie_band)
        near_best = [s for s in eligible if s.total >= threshold]

        ctx_arms = self._arms.setdefault(context, {})
        best_arm: str | None = None
        best_sample = -1.0
        for opt in near_best:
            # Option ids change every plan; learn per stable arm (what the option does).
            arm_key = (arm_of or {}).get(opt.option_id, opt.option_id)
            arm = ctx_arms.setdefault(arm_key, BetaArm())
            sample = self._rng.betavariate(arm.alpha, arm.beta)
            if sample > best_sample:
                best_sample = sample
                best_arm = opt.option_id
        return best_arm

    def update(self, context: str, arm_id: str, outcome: OutcomeMeasure) -> bool:
        """Update arm posterior from OutcomeMeasure; ignore confounded outcomes."""
        if outcome.confounded:
            return False
        reward_map = {"better": 1.0, "same": 0.4, "worse": 0.0}
        r = reward_map[outcome.verdict]
        arm = self._arms.setdefault(context, {}).setdefault(arm_id, BetaArm())
        arm.alpha += r
        arm.beta += 1.0 - r
        if self.state_path:
            self.save(self.state_path)
        return True

    def save(self, path: str | Path) -> None:
        data = {
            ctx: {
                aid: {"alpha": arm.alpha, "beta": arm.beta}
                for aid, arm in arms.items()
            }
            for ctx, arms in self._arms.items()
        }
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def load(self, path: str | Path) -> None:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self._arms = {
            ctx: {
                aid: BetaArm(alpha=float(v["alpha"]), beta=float(v["beta"]))
                for aid, v in arms.items()
            }
            for ctx, arms in raw.items()
        }
