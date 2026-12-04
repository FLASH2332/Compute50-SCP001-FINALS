"""X3: Recovery time range estimate from queue, arrival, and discharge rates."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RecoveryEstimate:
    clearing: bool
    min_s: float | None
    max_s: float | None
    text: str


def estimate_recovery(
    queue_veh: float, arrival_vph: float, discharge_vph: float
) -> RecoveryEstimate:
    """Estimate clearing time range in seconds (never negative)."""
    if queue_veh <= 0.0:
        return RecoveryEstimate(
            clearing=True, min_s=0.0, max_s=0.0, text="cleared"
        )
    net_drain_vph = discharge_vph - arrival_vph
    if net_drain_vph <= 0.0:
        return RecoveryEstimate(
            clearing=False,
            min_s=None,
            max_s=None,
            text="not clearing yet (queue growing)",
        )

    base_s = (queue_veh / net_drain_vph) * 3600.0
    min_s = max(0.0, round(base_s * 0.8, 1))
    max_s = max(min_s, round(base_s * 1.2, 1))
    min_m = max(1, int(round(min_s / 60.0)))
    max_m = max(min_m, int(round(max_s / 60.0)))
    return RecoveryEstimate(
        clearing=True,
        min_s=min_s,
        max_s=max_s,
        text=f"clears in {min_m}–{max_m} min",
    )
