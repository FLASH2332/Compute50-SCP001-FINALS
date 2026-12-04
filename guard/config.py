"""Load Guard thresholds from config/policy.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class GuardConfig:
    min_green_s: float = 10.0
    max_green_s: float = 60.0
    max_cycle_s: float = 150.0
    min_yellow_s: float = 3.0
    min_all_red_s: float = 2.0
    pedestrian_walk_speed_mps: float = 1.2
    max_green_delta_s: float = 10.0
    min_heavy_road_width_m: float = 6.0
    school_windows: tuple[tuple[str, str], ...] = (
        ("07:30", "09:00"),
        ("14:30", "16:00"),
    )
    max_diversion_share: float = 0.4
    max_receiving_vc_ratio: float = 0.9
    max_corridor_cross_red_s: float = 90.0
    retime_cooldown_cycles: int = 2
    low_confidence_threshold: float = 0.6
    eval_required: bool = False
    approval_timeout_corridor_s: float = 30.0
    approval_timeout_default_s: float = 120.0
    corridor_timeout_max_junctions: int = 2
    corridor_timeout_max_hold_s: float = 30.0
    standing_approval_max_duration_s: float = 7200.0
    stale_after_sim_s: float = 15.0
    allowed_vms_templates: dict[str, list[str]] = field(
        default_factory=lambda: {
            "INCIDENT_AHEAD": ["segment_name", "distance_m"],
            "DIVERSION_ADVICE": ["from_name", "via_name"],
            "RAIN_SLOW": ["speed_kmh"],
            "EMERGENCY_CORRIDOR": ["road_name"],
            "LANE_CLOSED": ["segment_name", "lane_no"],
        }
    )


def load_guard_config(policy_path: str | Path | None = None) -> GuardConfig:
    """Load GuardConfig from YAML, falling back to defaults if not provided."""
    if policy_path is None:
        default_path = Path(__file__).resolve().parent.parent / "config" / "policy.yaml"
        if not default_path.exists():
            return GuardConfig()
        policy_path = default_path

    data: dict[str, Any] = yaml.safe_load(Path(policy_path).read_text(encoding="utf-8")) or {}
    g = data.get("guard", {})
    fusion = data.get("fusion", {})
    timeouts = g.get("approval_timeout_s", {})
    windows = tuple(tuple(w) for w in g.get("school_windows", [("07:30", "09:00"), ("14:30", "16:00")]))

    return GuardConfig(
        min_green_s=float(g.get("min_green_s", 10.0)),
        max_green_s=float(g.get("max_green_s", 60.0)),
        max_cycle_s=float(g.get("max_cycle_s", 150.0)),
        min_yellow_s=float(g.get("min_yellow_s", 3.0)),
        min_all_red_s=float(g.get("min_all_red_s", 2.0)),
        pedestrian_walk_speed_mps=float(g.get("pedestrian_walk_speed_mps", 1.2)),
        max_green_delta_s=float(g.get("max_green_delta_s", 10.0)),
        min_heavy_road_width_m=float(g.get("min_heavy_road_width_m", 6.0)),
        school_windows=windows,
        max_diversion_share=float(g.get("max_diversion_share", 0.4)),
        max_receiving_vc_ratio=float(g.get("max_receiving_vc_ratio", 0.9)),
        max_corridor_cross_red_s=float(g.get("max_corridor_cross_red_s", 90.0)),
        retime_cooldown_cycles=int(g.get("retime_cooldown_cycles", 2)),
        low_confidence_threshold=float(g.get("low_confidence_threshold", 0.6)),
        eval_required=bool(g.get("eval_required", False)),
        approval_timeout_corridor_s=float(timeouts.get("GREEN_CORRIDOR", 30.0)),
        approval_timeout_default_s=float(timeouts.get("default", 120.0)),
        corridor_timeout_max_junctions=int(g.get("corridor_timeout_max_junctions", 2)),
        corridor_timeout_max_hold_s=float(g.get("corridor_timeout_max_hold_s", 30.0)),
        standing_approval_max_duration_s=float(g.get("standing_approval_max_duration_s", 7200.0)),
        stale_after_sim_s=float(fusion.get("stale_after_sim_s", 15.0)),
        allowed_vms_templates=g.get(
            "allowed_vms_templates",
            GuardConfig().allowed_vms_templates,
        ),
    )
