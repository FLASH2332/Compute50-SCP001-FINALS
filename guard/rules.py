"""Code-level safety rules R01-R16 (pure functions, no LLM/ML)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    JunctionInfo,
    RuleCheck,
    SegmentInfo,
    Tier,
)
from guard.config import GuardConfig

_HEAVY_CLASSES = {"hgv", "truck", "bus"}
_RESTRICTED_KINDS = {"closure", "roadworks", "waterlogging"}
_PAVED_SURFACES = {"paved", "asphalt", "concrete", "bitumen"}


@dataclass
class RuleEvalOutput:
    checks: list[RuleCheck]
    used_assumed_or_stale: bool


def _is_finite(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _in_school_window(hhmm: str, windows: tuple[tuple[str, str], ...]) -> bool:
    return any(start <= hhmm <= end for start, end in windows)


def _route_segments(action: Action) -> list[str]:
    p = action.params
    segs: list[str] = []
    for k in ("from_segment", "segment_id"):
        if isinstance(p.get(k), str):
            segs.append(p[k])
    for k in ("via_route", "segments"):
        val = p.get(k)
        if isinstance(val, list):
            segs.extend(str(x) for x in val)
    return segs


def _is_segment_stale(seg_id: str, snapshot: Snapshot, cfg: GuardConfig) -> bool:
    if snapshot.road_state is None:
        return True
    st = snapshot.road_state.segments.get(seg_id)
    if st is None:
        return True
    return (snapshot.taken_at_sim - st.last_update) > cfg.stale_after_sim_s or st.quality <= 0.0


def _find_non_finite(obj: object, prefix: str = "") -> list[str]:
    bad: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            bad.extend(_find_non_finite(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            bad.extend(_find_non_finite(v, f"{prefix}[{idx}]"))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if not math.isfinite(obj):
            bad.append(prefix or "value")
    return bad


_LIST_PARAMS = ("via_route", "segments", "junction_ids", "classes", "active_movements")
_STR_PARAMS = ("junction_id", "segment_id", "from_segment", "sign_id")
_NUMBER_PARAMS = (
    "share",
    "duration_s",
    "speed_kmh",
    "limit_kmh",
    "max_hold_s",
    "cross_street_red_s",
    "yellow_s",
    "all_red_s",
)


def _is_number(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _bad_param_types(p: dict[str, object]) -> list[str]:
    """Names of params whose type is wrong (a str where a list belongs lets rules be bypassed)."""
    bad: list[str] = []
    for k in _LIST_PARAMS:
        if k in p and not isinstance(p[k], list):
            bad.append(k)
    for k in _STR_PARAMS:
        if k in p and not isinstance(p[k], str):
            bad.append(k)
    for k in _NUMBER_PARAMS:
        if k in p and not _is_number(p[k]):
            bad.append(k)
    if "green_deltas" in p:
        gd = p["green_deltas"]
        if not isinstance(gd, dict) or not all(_is_number(v) for v in gd.values()):
            bad.append("green_deltas")
    if "slots" in p and not isinstance(p["slots"], dict):
        bad.append("slots")
    return bad


def _check_r14_known_targets(action: Action, snapshot: Snapshot) -> RuleCheck:
    p = action.params
    missing: list[str] = []
    bad_types = _bad_param_types(p)
    if bad_types:
        return RuleCheck(
            rule_id="R14",
            passed=False,
            detail=f"Malformed parameter types: {', '.join(bad_types)}",
            tier_on_fail=Tier.BLOCKED,
        )
    non_finite = _find_non_finite(p)

    # Range validations
    out_of_range: list[str] = []
    if "share" in p and _is_finite(p["share"]) and not (0.0 <= float(p["share"]) <= 1.0):
        out_of_range.append("share")
    if "duration_s" in p and _is_finite(p["duration_s"]) and float(p["duration_s"]) <= 0.0:
        out_of_range.append("duration_s")
    for sk in ("speed_kmh", "limit_kmh"):
        if sk in p and _is_finite(p[sk]) and not (0.0 < float(p[sk]) <= 140.0):
            out_of_range.append(sk)

    if isinstance(p.get("junction_id"), str) and p["junction_id"] not in snapshot.junctions:
        missing.append(f"junction:{p['junction_id']}")
    if isinstance(p.get("junction_ids"), list):
        for jid in p["junction_ids"]:
            if str(jid) not in snapshot.junctions:
                missing.append(f"junction:{jid}")

    for seg_id in _route_segments(action):
        if seg_id not in snapshot.segments:
            missing.append(f"segment:{seg_id}")

    if action.kind in (ActionKind.VMS_TEMPLATE, ActionKind.VMS_FREETEXT):
        sign_id = p.get("sign_id")
        if not isinstance(sign_id, str) or (
            sign_id not in snapshot.vms_signs and sign_id not in snapshot.segments
        ):
            missing.append(f"vms:{sign_id}")

    if non_finite or out_of_range:
        bad_fields = ", ".join([*non_finite, *out_of_range])
        return RuleCheck(
            rule_id="R14",
            passed=False,
            detail=f"Non-finite or out-of-range parameter values: {bad_fields}",
            tier_on_fail=Tier.BLOCKED,
        )
    if missing:
        return RuleCheck(
            rule_id="R14",
            passed=False,
            detail=f"Unknown target IDs: {', '.join(missing)}",
            tier_on_fail=Tier.BLOCKED,
        )
    return RuleCheck(rule_id="R14", passed=True, detail="All targets known and finite")


def _check_signal_rules(
    action: Action, snapshot: Snapshot, cfg: GuardConfig
) -> tuple[list[RuleCheck], bool]:
    checks: list[RuleCheck] = []
    missing_data = False
    p = action.params
    jid = p.get("junction_id")
    j_info: JunctionInfo | None = snapshot.junctions.get(jid) if isinstance(jid, str) else None
    if j_info is None:
        return [
            RuleCheck(
                rule_id="R16",
                passed=False,
                detail="Missing junction metadata for signal check",
                tier_on_fail=Tier.APPROVE,
            )
        ], True

    deltas: dict[str, float] = p.get("green_deltas", {})
    phase_greens: list[float] = []
    min_green_margin = float("inf")
    max_green_margin = float("inf")
    max_delta_seen = 0.0
    yellow_min = float("inf")
    all_red_min = float("inf")
    ped_margin = float("inf")
    conflict_found = False

    for idx, ph in enumerate(j_info.phases):
        delta = float(deltas.get(ph.phase_id, deltas.get(str(idx), 0.0)))
        max_delta_seen = max(max_delta_seen, abs(delta))
        new_green = ph.green_s + delta
        phase_greens.append(new_green)
        min_green_margin = min(min_green_margin, new_green - cfg.min_green_s)
        max_green_margin = min(max_green_margin, cfg.max_green_s - new_green)

        yellow_s = float(p.get("yellow_s", ph.yellow_s))
        all_red_s = float(p.get("all_red_s", ph.all_red_s))
        yellow_min = min(yellow_min, yellow_s - ph.yellow_s if yellow_s < ph.yellow_s else yellow_s - cfg.min_yellow_s)
        all_red_min = min(all_red_min, all_red_s - ph.all_red_s if all_red_s < ph.all_red_s else all_red_s - cfg.min_all_red_s)
        if yellow_s < ph.yellow_s or all_red_s < ph.all_red_s:
            yellow_min = min(yellow_min, -1.0)

        intergreen = yellow_s + all_red_s
        for width in j_info.crossing_widths_m:
            req = width / cfg.pedestrian_walk_speed_mps
            ped_margin = min(ped_margin, (new_green + intergreen) - req)

        if ph.conflicting_groups:
            mov_set = set(ph.movements)
            for grp in ph.conflicting_groups:
                if len(set(grp) & mov_set) > 1:
                    conflict_found = True

    if not j_info.phases:
        missing_data = True
        checks.append(
            RuleCheck(
                rule_id="R16",
                passed=False,
                detail="No phase definitions on junction",
                tier_on_fail=Tier.APPROVE,
            )
        )
        return checks, missing_data

    # R01: min green
    checks.append(
        RuleCheck(
            rule_id="R01",
            passed=min_green_margin >= 0.0,
            margin=round(min_green_margin, 3),
            detail=f"min green >= {cfg.min_green_s}s",
            tier_on_fail=Tier.BLOCKED,
        )
    )

    # R02: max green and cycle
    total_cycle = sum(phase_greens) + sum(ph.yellow_s + ph.all_red_s for ph in j_info.phases)
    cycle_margin = cfg.max_cycle_s - total_cycle
    r02_margin = min(max_green_margin, cycle_margin)
    checks.append(
        RuleCheck(
            rule_id="R02",
            passed=r02_margin >= 0.0,
            margin=round(r02_margin, 3),
            detail=f"max green <= {cfg.max_green_s}s, cycle <= {cfg.max_cycle_s}s",
            tier_on_fail=Tier.BLOCKED,
        )
    )

    # R03: intergreen
    r03_margin = min(yellow_min, all_red_min)
    checks.append(
        RuleCheck(
            rule_id="R03",
            passed=r03_margin >= 0.0,
            margin=round(r03_margin, 3),
            detail=f"yellow >= {cfg.min_yellow_s}s, all-red >= {cfg.min_all_red_s}s, never shortened",
            tier_on_fail=Tier.BLOCKED,
        )
    )

    # R04: pedestrian clearance
    if j_info.crossing_widths_m:
        checks.append(
            RuleCheck(
                rule_id="R04",
                passed=ped_margin >= 0.0,
                margin=round(ped_margin, 3),
                detail=f"green + intergreen >= crossing / {cfg.pedestrian_walk_speed_mps} m/s",
                tier_on_fail=Tier.BLOCKED,
            )
        )

    # R05: conflicting greens
    active_conflicts = p.get("active_movements")
    if isinstance(active_conflicts, list) and len(active_conflicts) > 1:
        # Explicit check if caller specifies simultaneous movements
        for ph in j_info.phases:
            for grp in ph.conflicting_groups:
                if len(set(grp) & set(active_conflicts)) > 1:
                    conflict_found = True
    checks.append(
        RuleCheck(
            rule_id="R05",
            passed=not conflict_found,
            margin=0.0 if not conflict_found else -1.0,
            detail="no conflicting movements green",
            tier_on_fail=Tier.BLOCKED,
        )
    )

    # R06: green change bound
    r06_margin = cfg.max_green_delta_s - max_delta_seen
    checks.append(
        RuleCheck(
            rule_id="R06",
            passed=r06_margin >= 0.0,
            margin=round(r06_margin, 3),
            detail=f"|delta| <= {cfg.max_green_delta_s}s per step",
            tier_on_fail=Tier.APPROVE,
        )
    )

    # R15: rate limit
    j_state = snapshot.road_state.junctions.get(j_info.junction_id) if snapshot.road_state else None
    if j_state is None:
        missing_data = True
        checks.append(
            RuleCheck(
                rule_id="R16",
                passed=False,
                detail="Missing junction state for rate limit check",
                tier_on_fail=Tier.APPROVE,
            )
        )
    else:
        if j_state.last_retime_cycle is None:
            r15_passed = True
            r15_margin = float(cfg.retime_cooldown_cycles)
        else:
            cycles_since = j_state.current_cycle - j_state.last_retime_cycle
            r15_margin = float(cycles_since - cfg.retime_cooldown_cycles)
            r15_passed = cycles_since >= cfg.retime_cooldown_cycles
        checks.append(
            RuleCheck(
                rule_id="R15",
                passed=r15_passed,
                margin=r15_margin,
                detail=f"<= 1 retime per {cfg.retime_cooldown_cycles} cycles",
                tier_on_fail=Tier.BLOCKED,
            )
        )

    return checks, missing_data


def _check_route_rules(
    action: Action, snapshot: Snapshot, cfg: GuardConfig
) -> tuple[list[RuleCheck], bool]:
    checks: list[RuleCheck] = []
    assumed_or_stale = False
    p = action.params
    classes = {str(c).lower() for c in p.get("classes", ["car"])}
    has_heavy = bool(classes & (_HEAVY_CLASSES | {"all"}))
    via_route: list[str] = [str(s) for s in p.get("via_route", [])]
    all_segs = _route_segments(action)

    # Check assumed/stale on involved segments
    for seg_id in all_segs:
        seg: SegmentInfo | None = snapshot.segments.get(seg_id)
        if seg and any(f in seg.assumed_fields for f in ("width_m", "surface", "hgv_allowed", "is_school_zone")):
            assumed_or_stale = True
        if _is_segment_stale(seg_id, snapshot, cfg):
            assumed_or_stale = True

    # R07: narrow road
    if action.kind == ActionKind.DIVERSION and has_heavy:
        narrow_or_unpaved = [
            s
            for s in via_route
            if (seg := snapshot.segments.get(s)) is not None
            and (seg.width_m < cfg.min_heavy_road_width_m or seg.surface.lower() not in _PAVED_SURFACES)
        ]
        min_w = min(
            (snapshot.segments[s].width_m for s in via_route if s in snapshot.segments),
            default=cfg.min_heavy_road_width_m,
        )
        checks.append(
            RuleCheck(
                rule_id="R07",
                passed=len(narrow_or_unpaved) == 0,
                margin=round(min_w - cfg.min_heavy_road_width_m, 3),
                detail=f"heavy vehicles require paved width >= {cfg.min_heavy_road_width_m}m",
                tier_on_fail=Tier.BLOCKED,
            )
        )

    # R08: school window
    if action.kind == ActionKind.DIVERSION and _in_school_window(
        snapshot.sim_time_of_day_hhmm, cfg.school_windows
    ):
        school_segs = [
            s
            for s in via_route
            if (seg := snapshot.segments.get(s)) is not None and seg.is_school_zone
        ]
        if school_segs:
            checks.append(
                RuleCheck(
                    rule_id="R08",
                    passed=False,
                    margin=-1.0,
                    detail=f"school window diversion through {school_segs}",
                    tier_on_fail=Tier.BLOCKED if has_heavy else Tier.APPROVE,
                )
            )
        else:
            checks.append(
                RuleCheck(rule_id="R08", passed=True, detail="no school zone on diversion")
            )

    # R09: restrictions
    active_restricted = {
        r.segment_id
        for r in snapshot.restrictions
        if r.kind in _RESTRICTED_KINDS and r.from_ts <= snapshot.taken_at_sim <= r.to_ts
    }
    hit_restricted = [s for s in via_route if s in active_restricted]
    checks.append(
        RuleCheck(
            rule_id="R09",
            passed=len(hit_restricted) == 0,
            margin=0.0 if not hit_restricted else -float(len(hit_restricted)),
            detail="no route through closure/roadworks/waterlogging"
            + (f" ({hit_restricted})" if hit_restricted else ""),
            tier_on_fail=Tier.BLOCKED,
        )
    )

    # R10: diversion cap
    if action.kind == ActionKind.DIVERSION:
        if snapshot.road_state is None:
            assumed_or_stale = True
            checks.append(
                RuleCheck(
                    rule_id="R16",
                    passed=False,
                    detail="Missing road_state for diversion capacity check",
                    tier_on_fail=Tier.APPROVE,
                )
            )
        share = float(p.get("share", 0.0))
        share_margin = cfg.max_diversion_share - share
        vc_margin = float("inf")
        for s in via_route:
            seg = snapshot.segments.get(s)
            st = snapshot.road_state.segments.get(s) if snapshot.road_state else None
            if seg and st and seg.capacity_vph > 0:
                vc = st.flow_vph / seg.capacity_vph
                vc_margin = min(vc_margin, cfg.max_receiving_vc_ratio - vc)
        if vc_margin == float("inf"):
            vc_margin = 0.0
        r10_margin = min(share_margin, vc_margin)
        checks.append(
            RuleCheck(
                rule_id="R10",
                passed=r10_margin >= 0.0,
                margin=round(r10_margin, 3),
                detail=f"share <= {cfg.max_diversion_share}, receiving v/c <= {cfg.max_receiving_vc_ratio}",
                tier_on_fail=Tier.BLOCKED,
            )
        )

    # R11: one-way and bans
    illegal: list[str] = []
    for s in via_route:
        seg = snapshot.segments.get(s)
        if seg is None:
            continue
        if ("hgv" in classes or "truck" in classes) and not seg.hgv_allowed:
            illegal.append(f"{s}:hgv_banned")
        if "bus" in classes and not seg.bus_allowed:
            illegal.append(f"{s}:bus_banned")
    if p.get("reverse_one_way", False):
        for s in via_route:
            seg = snapshot.segments.get(s)
            if seg and seg.one_way:
                illegal.append(f"{s}:one_way")
    checks.append(
        RuleCheck(
            rule_id="R11",
            passed=len(illegal) == 0,
            margin=0.0 if not illegal else -1.0,
            detail="route legal for vehicle classes"
            + (f" ({illegal})" if illegal else ""),
            tier_on_fail=Tier.BLOCKED,
        )
    )

    return checks, assumed_or_stale


def _check_corridor_rules(
    action: Action, snapshot: Snapshot, cfg: GuardConfig
) -> list[RuleCheck]:
    p = action.params
    max_hold = float(p.get("max_hold_s", 0.0))
    cross_red = float(p.get("cross_street_red_s", max_hold))
    margin = cfg.max_corridor_cross_red_s - max(max_hold, cross_red)
    return [
        RuleCheck(
            rule_id="R12",
            passed=margin >= 0.0 and max_hold > 0.0,
            margin=round(margin, 3),
            detail=f"cross street red <= {cfg.max_corridor_cross_red_s}s",
            tier_on_fail=Tier.BLOCKED,
        )
    ]


def _check_vms_template(action: Action, cfg: GuardConfig) -> list[RuleCheck]:
    p = action.params
    tid = p.get("template_id")
    slots = p.get("slots", {})
    allowed_slots = cfg.allowed_vms_templates.get(str(tid))
    if allowed_slots is None or not isinstance(slots, dict):
        return [
            RuleCheck(
                rule_id="R13",
                passed=False,
                detail=f"Unknown VMS template '{tid}'; treated as VMS_FREETEXT",
                tier_on_fail=Tier.APPROVE,
            )
        ]
    extra_keys = set(slots.keys()) - set(allowed_slots)
    missing_keys = set(allowed_slots) - set(slots.keys())
    if extra_keys or missing_keys:
        return [
            RuleCheck(
                rule_id="R13",
                passed=False,
                detail=f"VMS template '{tid}' slot mismatch; treated as VMS_FREETEXT",
                tier_on_fail=Tier.APPROVE,
            )
        ]
    return [RuleCheck(rule_id="R13", passed=True, detail=f"VMS template '{tid}' valid")]


def evaluate_action_rules(
    action: Action, snapshot: Snapshot, cfg: GuardConfig
) -> RuleEvalOutput:
    """Run all applicable rules R01-R16 for `action` against `snapshot`.

    Fails closed: malformed params or any error inside a rule yields a BLOCKED check.
    """
    if action.kind not in ActionKind.__members__.values():
        return RuleEvalOutput(
            checks=[
                RuleCheck(
                    rule_id="R16",
                    passed=False,
                    detail=f"Unknown action kind: {action.kind}",
                    tier_on_fail=Tier.BLOCKED,
                )
            ],
            used_assumed_or_stale=True,
        )

    # R14 always runs
    r14 = _check_r14_known_targets(action, snapshot)
    checks: list[RuleCheck] = [r14]
    if not r14.passed and r14.detail.startswith("Malformed"):
        # Other rules cannot be trusted on malformed input; R14 already blocks.
        return RuleEvalOutput(checks=checks, used_assumed_or_stale=True)

    try:
        kind_checks, used_assumed_or_stale = _run_kind_rules(action, snapshot, cfg)
    except Exception as exc:  # a rule must never crash the guard
        checks.append(
            RuleCheck(
                rule_id="R16",
                passed=False,
                detail=f"Rule evaluation error: {type(exc).__name__}: {exc}",
                tier_on_fail=Tier.BLOCKED,
            )
        )
        return RuleEvalOutput(checks=checks, used_assumed_or_stale=True)
    checks.extend(kind_checks)
    return RuleEvalOutput(checks=checks, used_assumed_or_stale=used_assumed_or_stale)


def _run_kind_rules(
    action: Action, snapshot: Snapshot, cfg: GuardConfig
) -> tuple[list[RuleCheck], bool]:
    if action.kind == ActionKind.SIGNAL_RETIME:
        return _check_signal_rules(action, snapshot, cfg)
    if action.kind == ActionKind.GREEN_CORRIDOR:
        return _check_corridor_rules(action, snapshot, cfg), False
    if action.kind in (
        ActionKind.DIVERSION,
        ActionKind.LANE_CLOSURE,
        ActionKind.LANE_REVERSAL,
    ):
        return _check_route_rules(action, snapshot, cfg)
    if action.kind == ActionKind.VMS_TEMPLATE:
        return _check_vms_template(action, cfg), False
    return [], False
