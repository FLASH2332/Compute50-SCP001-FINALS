"""Load Person B thresholds from config/policy.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class PolicyConfig:
    fusion_weights: dict[str, float] = field(
        default_factory=lambda: {
            "loop": 0.6,
            "camera": 0.8,
            "external_api": 0.5,
            "probe": 0.5,
            "report": 0.35,
        }
    )
    confirm_threshold: float = 0.8
    confirm_min_sources: int = 2
    suspect_threshold: float = 0.3
    contradiction_multiplier: float = 0.5
    stale_after_sim_s: float = 15.0

    z_score_threshold: float = -2.5
    min_consecutive_samples: int = 3
    no_profile_speed_ratio: float = 0.3
    clear_after_sim_s: float = 60.0

    risk_alert_on: float = 0.7
    risk_alert_off: float = 0.6

    chooser_weights: dict[str, float] = field(
        default_factory=lambda: {
            "safety": 0.35,
            "delay": 0.30,
            "emergency": 0.20,
            "disruption": 0.10,
            "equity": 0.05,
        }
    )
    min_gain_over_do_nothing: float = 0.05
    auto_revert_suppress_s: float = 600.0


def load_policy_config(policy_path: str | Path | None = None) -> PolicyConfig:
    if policy_path is None:
        default_path = Path(__file__).resolve().parent.parent / "config" / "policy.yaml"
        if not default_path.exists():
            return PolicyConfig()
        policy_path = default_path

    data: dict[str, Any] = yaml.safe_load(Path(policy_path).read_text(encoding="utf-8")) or {}
    f = data.get("fusion", {})
    inc = data.get("incident", {})
    r = data.get("risk", {})
    c = data.get("chooser", {})
    rep = data.get("replanner", {})

    return PolicyConfig(
        fusion_weights=f.get("weights", PolicyConfig().fusion_weights),
        confirm_threshold=float(f.get("confirm_threshold", 0.8)),
        confirm_min_sources=int(f.get("confirm_min_sources", 2)),
        suspect_threshold=float(f.get("suspect_threshold", 0.3)),
        contradiction_multiplier=float(f.get("contradiction_multiplier", 0.5)),
        stale_after_sim_s=float(f.get("stale_after_sim_s", 15.0)),
        z_score_threshold=float(inc.get("z_score_threshold", -2.5)),
        min_consecutive_samples=int(inc.get("min_consecutive_samples", 3)),
        no_profile_speed_ratio=float(inc.get("no_profile_speed_ratio", 0.3)),
        clear_after_sim_s=float(inc.get("clear_after_sim_s", 60.0)),
        risk_alert_on=float(r.get("alert_on", 0.7)),
        risk_alert_off=float(r.get("alert_off", 0.6)),
        chooser_weights=c.get("weights", PolicyConfig().chooser_weights),
        min_gain_over_do_nothing=float(c.get("min_gain_over_do_nothing", 0.05)),
        auto_revert_suppress_s=float(rep.get("auto_revert_suppress_s", 600.0)),
    )
