"""B1: Noisy-OR evidence fusion across independent source types."""

from __future__ import annotations

from dataclasses import dataclass, field

from decision_contracts.messages import IncidentStatus
from brains.config import PolicyConfig, load_policy_config


@dataclass(frozen=True)
class EvidenceItem:
    source_type: str  # "loop", "camera", "external_api", "probe", "report"
    strength: float   # 0.0 - 1.0
    ts_sim: float
    contradicts: bool = False
    report_id: str | None = None
    duplicate_of: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class FusionResult:
    confidence: float
    status: IncidentStatus | None  # None = ignored (< suspect_threshold)
    active_source_types: list[str] = field(default_factory=list)
    contradicted: bool = False


class EvidenceFusion:
    """Combines multi-source incident evidence using noisy-OR."""

    def __init__(self, config: PolicyConfig | None = None) -> None:
        self.cfg = config or load_policy_config()

    def fuse(self, items: list[EvidenceItem], now_sim: float) -> FusionResult:
        # Filter out stale evidence
        fresh = [
            it for it in items if (now_sim - it.ts_sim) <= self.cfg.stale_after_sim_s
        ]

        # De-duplicate citizen reports and collapse all reports into one source type
        seen_reports: set[str] = set()
        by_type: dict[str, float] = {}
        healthy_contradiction = False

        for it in fresh:
            if it.contradicts and it.source_type != "report" and it.strength > 0:
                healthy_contradiction = True
                continue

            if it.source_type == "report":
                key = it.duplicate_of or it.report_id or ""
                if key and key in seen_reports:
                    continue
                if key:
                    seen_reports.add(key)

            weight = self.cfg.fusion_weights.get(it.source_type, 0.0)
            if weight <= 0.0 or it.strength <= 0.0:
                continue

            # Within one source type, take max strength so multiple reports count as 1 source
            clamped = max(0.0, min(1.0, it.strength))
            by_type[it.source_type] = max(by_type.get(it.source_type, 0.0), clamped)

        if not by_type:
            return FusionResult(confidence=0.0, status=None)

        prod_miss = 1.0
        for stype, strength in by_type.items():
            w = self.cfg.fusion_weights[stype]
            prod_miss *= 1.0 - (w * strength)

        confidence = 1.0 - prod_miss
        if healthy_contradiction:
            confidence *= self.cfg.contradiction_multiplier

        confidence = round(max(0.0, min(1.0, confidence)), 6)
        n_sources = len(by_type)

        if (
            confidence >= self.cfg.confirm_threshold
            and n_sources >= self.cfg.confirm_min_sources
        ):
            status: IncidentStatus | None = IncidentStatus.CONFIRMED
        elif confidence >= self.cfg.suspect_threshold:
            status = IncidentStatus.SUSPECTED
        else:
            status = None

        return FusionResult(
            confidence=confidence,
            status=status,
            active_source_types=sorted(by_type.keys()),
            contradicted=healthy_contradiction,
        )
