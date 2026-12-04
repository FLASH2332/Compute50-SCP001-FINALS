"""B7: Scorecard evaluating options against do-nothing."""

from __future__ import annotations

from dataclasses import dataclass, field

from decision_contracts.messages import EvalResult, OptionScore
from brains.config import PolicyConfig, load_policy_config


@dataclass(frozen=True)
class BlockedOptionRecord:
    option_id: str
    failed_rules: list[str]


@dataclass
class ScorecardOutput:
    scores: list[OptionScore] = field(default_factory=list)
    blocked_options: list[BlockedOptionRecord] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=dict)


def score_against_do_nothing(
    option_id: str,
    ev: EvalResult,
    baseline: EvalResult,
    weights: dict[str, float],
) -> OptionScore:
    """Compute weighted relative improvement over `baseline` (do-nothing)."""
    if ev.status != "ok" or baseline.status != "ok":
        return OptionScore(option_id=option_id, total=-1.0, breakdown={})

    # Relative improvements (positive = better than do-nothing)
    base_conflicts = max(1.0, float(baseline.conflicts or 0))
    ev_conflicts = float(ev.conflicts or 0)
    safety_gain = (float(baseline.conflicts or 0) - ev_conflicts) / base_conflicts

    base_delay = max(1.0, float(baseline.delay_s or 0.0))
    ev_delay = float(ev.delay_s or 0.0)
    delay_gain = (float(baseline.delay_s or 0.0) - ev_delay) / base_delay

    if ev.ev_eta_s is None or baseline.ev_eta_s is None:
        ev_gain = 0.0
    else:
        base_ev = max(1.0, float(baseline.ev_eta_s))
        ev_gain = (float(baseline.ev_eta_s) - float(ev.ev_eta_s)) / base_ev

    base_dis = float(baseline.disruption or 0.0)
    ev_dis = float(ev.disruption or 0.0)
    if base_dis <= 1.0 and ev_dis <= 1.0:
        disruption_gain = base_dis - ev_dis
    else:
        disruption_gain = (base_dis - ev_dis) / max(100.0, base_dis + ev_dis)

    base_eq = float(baseline.equity or 0.0)
    ev_eq = float(ev.equity or 0.0)
    if base_eq == 0.0:
        # Real A7 semantics: equity = cross-street delay delta vs do-nothing (lower is better)
        equity_gain = -ev_eq / base_delay
    else:
        # Synthetic [0..1] fairness score (higher is better)
        equity_gain = ev_eq - base_eq

    raw = {
        "safety": safety_gain,
        "delay": delay_gain,
        "emergency": ev_gain,
        "disruption": disruption_gain,
        "equity": equity_gain,
    }
    breakdown = {
        k: round(weights.get(k, 0.0) * raw[k], 6) for k in raw
    }
    total = round(sum(breakdown.values()), 6)
    return OptionScore(option_id=option_id, total=total, breakdown=breakdown)


class Scorecard:
    """Scores candidate options using configured weights."""

    def __init__(self, config: PolicyConfig | None = None) -> None:
        self.cfg = config or load_policy_config()

    def evaluate_scores(
        self,
        eval_results: dict[str, EvalResult],
        blocked_rules_by_option: dict[str, list[str]],
        do_nothing_id: str = "do_nothing",
    ) -> ScorecardOutput:
        baseline = eval_results.get(do_nothing_id)
        if baseline is None:
            baseline = next(iter(eval_results.values()))

        scores: list[OptionScore] = []
        blocked_records: list[BlockedOptionRecord] = [
            BlockedOptionRecord(option_id=opt_id, failed_rules=rules)
            for opt_id, rules in blocked_rules_by_option.items()
            if rules
        ]

        for opt_id, ev in eval_results.items():
            if blocked_rules_by_option.get(opt_id):
                continue
            if opt_id == do_nothing_id:
                breakdown = {k: 0.0 for k in self.cfg.chooser_weights}
                scores.append(
                    OptionScore(option_id=opt_id, total=0.0, breakdown=breakdown)
                )
            else:
                scores.append(
                    score_against_do_nothing(
                        opt_id, ev, baseline, self.cfg.chooser_weights
                    )
                )

        scores.sort(key=lambda s: s.total, reverse=True)
        return ScorecardOutput(
            scores=scores,
            blocked_options=blocked_records,
            weights=dict(self.cfg.chooser_weights),
        )
