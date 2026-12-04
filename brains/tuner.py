"""B12: Policy tuner (advice only) and counterfactual generator for blocked/gated actions."""

from __future__ import annotations

import time
from dataclasses import dataclass
from uuid import uuid4

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    PolicyProposal,
    Provenance,
)
from guard.config import GuardConfig
from guard.rules import evaluate_action_rules


@dataclass(frozen=True)
class Counterfactual:
    rule_id: str
    param: str
    suggested_value: object
    description: str


class PolicyTuner:
    """Proposes looser tier (advice only; never edits policy.yaml) when >=95% of 20+ approved."""

    def __init__(self, min_requests: int = 20, min_approval_rate: float = 0.95) -> None:
        self.min_requests = min_requests
        self.min_approval_rate = min_approval_rate
        self._history: dict[ActionKind, list[bool]] = {}

    def record(self, kind: ActionKind, approved: bool) -> None:
        self._history.setdefault(kind, []).append(approved)

    def propose_looser_tier(
        self, kind: ActionKind, now_sim: float
    ) -> PolicyProposal | None:
        if kind == ActionKind.LANE_REVERSAL:
            return None
        hist = self._history.get(kind, [])
        if len(hist) < self.min_requests:
            return None
        rate = sum(1 for x in hist if x) / len(hist)
        if rate < self.min_approval_rate:
            return None
        return PolicyProposal(
            msg_id=str(uuid4()),
            source="tuner",
            ts_sim=now_sim,
            ts_wall=time.time(),
            correlation_id=f"tune-{kind.value}",
            provenance=Provenance.SIM,
            component=f"tier:{kind.value}",
            change={"suggested_tier": "AUTO_NOTIFY", "advice_only": True},
            evidence={"requests": len(hist), "approval_rate": round(rate, 4)},
            status="pending",
        )


def compute_counterfactuals(
    action: Action, snapshot: Snapshot, cfg: GuardConfig
) -> list[Counterfactual]:
    """Return smallest parameter changes that would make failed rules pass."""
    out = evaluate_action_rules(action, snapshot, cfg)
    suggestions: list[Counterfactual] = []
    p = action.params

    for chk in out.checks:
        if chk.passed:
            continue
        if chk.rule_id == "R01" and action.kind == ActionKind.SIGNAL_RETIME:
            jid = str(p.get("junction_id", ""))
            j_info = snapshot.junctions.get(jid)
            deltas = dict(p.get("green_deltas", {}))
            if j_info:
                fixed_deltas = {}
                for ph in j_info.phases:
                    d = float(deltas.get(ph.phase_id, 0.0))
                    if ph.green_s + d < cfg.min_green_s:
                        fixed_deltas[ph.phase_id] = round(cfg.min_green_s - ph.green_s, 2)
                    else:
                        fixed_deltas[ph.phase_id] = d
                suggestions.append(
                    Counterfactual(
                        rule_id="R01",
                        param="green_deltas",
                        suggested_value=fixed_deltas,
                        description=f"Clamp deltas so every green >= {cfg.min_green_s}s",
                    )
                )
        elif chk.rule_id == "R06" and action.kind == ActionKind.SIGNAL_RETIME:
            deltas = dict(p.get("green_deltas", {}))
            clamped = {
                k: max(-cfg.max_green_delta_s, min(cfg.max_green_delta_s, float(v)))
                for k, v in deltas.items()
            }
            suggestions.append(
                Counterfactual(
                    rule_id="R06",
                    param="green_deltas",
                    suggested_value=clamped,
                    description=f"Cap green delta to ±{cfg.max_green_delta_s}s",
                )
            )
        elif chk.rule_id == "R10" and action.kind == ActionKind.DIVERSION:
            suggestions.append(
                Counterfactual(
                    rule_id="R10",
                    param="share",
                    suggested_value=cfg.max_diversion_share,
                    description=f"Reduce diversion share to <= {cfg.max_diversion_share}",
                )
            )
        elif chk.rule_id == "R12" and action.kind == ActionKind.GREEN_CORRIDOR:
            suggestions.append(
                Counterfactual(
                    rule_id="R12",
                    param="max_hold_s",
                    suggested_value=cfg.max_corridor_cross_red_s,
                    description=f"Cap corridor hold to <= {cfg.max_corridor_cross_red_s}s",
                )
            )
        elif chk.rule_id in ("R07", "R08") and action.kind == ActionKind.DIVERSION:
            suggestions.append(
                Counterfactual(
                    rule_id=chk.rule_id,
                    param="classes",
                    suggested_value=["car"],
                    description="Restrict diversion to light vehicles only",
                )
            )

    return suggestions
