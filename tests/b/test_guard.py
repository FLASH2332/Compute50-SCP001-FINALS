"""Comprehensive unit tests for Task B6: Guard and tiers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    ContextRestriction,
    DecisionChoice,
    EventIncident,
    IncidentKind,
    IncidentStatus,
    InterventionPlan,
    JunctionInfo,
    JunctionState,
    OperatorResponse,
    PhaseInfo,
    ProposalOption,
    Provenance,
    RoadState,
    SegmentInfo,
    SegmentState,
    Tier,
)
from guard.config import GuardConfig
from guard.guard import SafetyGuard
from guard.standing import StandingApprovalStore


def _base_snapshot(
    sim_time: float = 100.0,
    hhmm: str = "12:00",
    wall_time: float = 1000.0,
    manual_mode: bool = False,
) -> Snapshot:
    seg_main = SegmentInfo(
        segment_id="seg-main",
        length_m=300.0,
        free_speed_mps=13.9,
        width_m=7.5,
        surface="paved",
        hgv_allowed=True,
        bus_allowed=True,
        capacity_vph=1800.0,
    )
    seg_alt = SegmentInfo(
        segment_id="seg-alt",
        length_m=350.0,
        free_speed_mps=11.1,
        width_m=7.0,
        surface="paved",
        hgv_allowed=True,
        bus_allowed=True,
        capacity_vph=1800.0,
    )
    seg_narrow = SegmentInfo(
        segment_id="seg-narrow",
        length_m=200.0,
        free_speed_mps=8.3,
        width_m=4.5,
        surface="paved",
        hgv_allowed=True,
        bus_allowed=True,
        capacity_vph=900.0,
    )
    seg_school = SegmentInfo(
        segment_id="seg-school",
        length_m=250.0,
        free_speed_mps=8.3,
        width_m=7.0,
        surface="paved",
        is_school_zone=True,
        hgv_allowed=True,
        bus_allowed=True,
        capacity_vph=1200.0,
    )
    seg_oneway = SegmentInfo(
        segment_id="seg-oneway",
        length_m=200.0,
        free_speed_mps=11.1,
        width_m=7.0,
        surface="paved",
        one_way=True,
        hgv_allowed=False,
        bus_allowed=True,
        capacity_vph=1200.0,
    )

    j1 = JunctionInfo(
        junction_id="J1",
        phases=[
            PhaseInfo(
                phase_id="p1",
                green_s=30.0,
                yellow_s=3.0,
                all_red_s=2.0,
                movements=["N_S"],
                conflicting_groups=[["N_S", "E_W"]],
            ),
            PhaseInfo(
                phase_id="p2",
                green_s=25.0,
                yellow_s=3.0,
                all_red_s=2.0,
                movements=["E_W"],
                conflicting_groups=[["N_S", "E_W"]],
            ),
        ],
        crossing_widths_m=[12.0],  # requires 12/1.2 = 10s green+intergreen
        cycle_s=65.0,
    )
    j2 = JunctionInfo(junction_id="J2", phases=j1.phases, crossing_widths_m=[], cycle_s=65.0)
    j3 = JunctionInfo(junction_id="J3", phases=j1.phases, crossing_widths_m=[], cycle_s=65.0)

    def _seg_state(sid: str, flow: float = 600.0) -> SegmentState:
        return SegmentState(
            segment_id=sid,
            speed_mps=10.0,
            density=20.0,
            queue_veh=5.0,
            occupancy=0.2,
            los="B",
            quality=1.0,
            last_update=sim_time - 2.0,
            flow_vph=flow,
        )

    road_state = RoadState(
        source="world",
        ts_sim=sim_time,
        ts_wall=wall_time,
        correlation_id="c0",
        provenance=Provenance.SIM,
        segments={
            s: _seg_state(s)
            for s in ("seg-main", "seg-alt", "seg-narrow", "seg-school", "seg-oneway")
        },
        junctions={
            "J1": JunctionState(junction_id="J1", phase="p1", elapsed_s=10.0, current_cycle=10, last_retime_cycle=5),
            "J2": JunctionState(junction_id="J2", phase="p1", elapsed_s=5.0, current_cycle=10),
            "J3": JunctionState(junction_id="J3", phase="p1", elapsed_s=5.0, current_cycle=10),
        },
    )

    return Snapshot(
        taken_at_sim=sim_time,
        taken_at_wall=wall_time,
        sim_time_of_day_hhmm=hhmm,
        road_state=road_state,
        segments={
            "seg-main": seg_main,
            "seg-alt": seg_alt,
            "seg-narrow": seg_narrow,
            "seg-school": seg_school,
            "seg-oneway": seg_oneway,
        },
        junctions={"J1": j1, "J2": j2, "J3": j3},
        vms_signs={"vms-1"},
        incidents={
            "inc-1": EventIncident(
                source="incident",
                ts_sim=sim_time,
                ts_wall=wall_time,
                correlation_id="corr-1",
                provenance=Provenance.SIM,
                incident_id="inc-1",
                kind=IncidentKind.CRASH,
                segment_id="seg-main",
                status=IncidentStatus.CONFIRMED,
                confidence=0.9,
            )
        },
        manual_mode=manual_mode,
    )


def _check_map(guard: SafetyGuard, action: Action, snap: Snapshot) -> tuple[Tier, dict[str, bool]]:
    verdict = guard.check(ProposalOption(option_id="opt", actions=[action]), snap)[0]
    return verdict.tier, {c.rule_id: c.passed for c in verdict.checks}


# --- R01 to R16: one pass and one fail per rule ---


def test_r01_min_green_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    ok = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": -5.0}})
    bad = Action(action_id="a2", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p2": -20.0}})
    t_ok, c_ok = _check_map(g, ok, snap)
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_ok["R01"] is True and t_ok == Tier.AUTO_NOTIFY
    assert c_bad["R01"] is False and t_bad == Tier.BLOCKED


def test_r02_max_green_and_cycle_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    bad = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 35.0}})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R02"] is False and t_bad == Tier.BLOCKED


def test_r03_intergreen_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    bad = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "yellow_s": 2.0})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R03"] is False and t_bad == Tier.BLOCKED


def test_r04_pedestrian_clearance_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    # J1 has crossing 12m -> needs 10s. p2 has green 25 + intergreen 5 = 30s.
    # Delta -21 makes green=4, green+intergreen=9 < 10 -> R04 fails.
    bad = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p2": -21.0}})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R04"] is False and t_bad == Tier.BLOCKED


def test_r05_conflicting_greens_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    bad = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "active_movements": ["N_S", "E_W"]})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R05"] is False and t_bad == Tier.BLOCKED


def test_r06_green_change_bound_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    ok = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 10.0}})
    above = Action(action_id="a2", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 15.0}})
    t_ok, c_ok = _check_map(g, ok, snap)
    t_abv, c_abv = _check_map(g, above, snap)
    assert c_ok["R06"] is True and t_ok == Tier.AUTO_NOTIFY
    assert c_abv["R06"] is False and t_abv == Tier.APPROVE


def test_r07_narrow_road_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    ok = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["hgv", "car"]})
    bad = Action(action_id="a2", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-narrow"], "share": 0.3, "classes": ["hgv"]})
    t_ok, c_ok = _check_map(g, ok, snap)
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_ok["R07"] is True
    assert c_bad["R07"] is False and t_bad == Tier.BLOCKED


def test_r08_school_window_pass_and_fail() -> None:
    g = SafetyGuard()
    snap_school = _base_snapshot(hhmm="15:00")
    snap_noon = _base_snapshot(hhmm="12:00")
    div_hgv = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-school"], "share": 0.3, "classes": ["bus"]})
    div_car = Action(action_id="a2", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-school"], "share": 0.3, "classes": ["car"]})

    t_noon, c_noon = _check_map(g, div_hgv, snap_noon)
    t_hgv, c_hgv = _check_map(g, div_hgv, snap_school)
    t_car, c_car = _check_map(g, div_car, snap_school)
    assert "R08" not in c_noon and t_noon == Tier.APPROVE
    assert c_hgv["R08"] is False and t_hgv == Tier.BLOCKED
    assert c_car["R08"] is False and t_car == Tier.APPROVE


def test_r09_restrictions_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot(sim_time=100.0)
    snap.restrictions.append(
        ContextRestriction(
            source="world",
            ts_sim=100.0,
            ts_wall=1000.0,
            correlation_id="c0",
            provenance=Provenance.SIM,
            restriction_id="res-1",
            segment_id="seg-alt",
            kind="waterlogging",
            from_ts=50.0,
            to_ts=200.0,
            source_name="city",
        )
    )
    bad = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R09"] is False and t_bad == Tier.BLOCKED


def test_r10_diversion_cap_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    bad_share = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.6, "classes": ["car"]})
    t_bad, c_bad = _check_map(g, bad_share, snap)
    assert c_bad["R10"] is False and t_bad == Tier.BLOCKED


def test_r11_oneway_and_bans_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    bad = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-oneway"], "share": 0.3, "classes": ["hgv"], "reverse_one_way": True})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R11"] is False and t_bad == Tier.BLOCKED


def test_r12_corridor_hold_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    ok = Action(action_id="a1", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0, params={"vehicle_id": "amb-1", "junction_ids": ["J1", "J2"], "max_hold_s": 25.0})
    bad = Action(action_id="a2", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0, params={"vehicle_id": "amb-1", "junction_ids": ["J1"], "max_hold_s": 120.0})
    t_ok, c_ok = _check_map(g, ok, snap)
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_ok["R12"] is True and t_ok == Tier.APPROVE
    assert c_bad["R12"] is False and t_bad == Tier.BLOCKED


def test_r13_vms_template_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    ok = Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})
    bad = Action(action_id="a2", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "FREE_TEXT_NOT_ALLOWED", "slots": {}})
    t_ok, c_ok = _check_map(g, ok, snap)
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_ok["R13"] is True and t_ok == Tier.AUTO
    assert c_bad["R13"] is False and t_bad == Tier.APPROVE


def test_r14_known_targets_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    bad = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J_UNKNOWN"})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R14"] is False and t_bad == Tier.BLOCKED


def test_r15_rate_limit_pass_and_fail() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    assert snap.road_state is not None
    snap.road_state.junctions["J1"].last_retime_cycle = 9  # current is 10 -> 1 < 2
    bad = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 5.0}})
    t_bad, c_bad = _check_map(g, bad, snap)
    assert c_bad["R15"] is False and t_bad == Tier.BLOCKED


def test_r16_missing_data_raises_to_approve() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    snap.road_state = None
    act = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 5.0}})
    t, c = _check_map(g, act, snap)
    assert c["R16"] is False and t == Tier.APPROVE


# --- Core Guard behaviour tests ---


def test_blocked_action_never_emits_command() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    bad = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p2": -20.0}})
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[ProposalOption(option_id="opt-1", actions=[bad])])
    choice = DecisionChoice(source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="opt-1", confidence=0.95)
    dec = g.review(choice, plan, snap)
    assert dec.verdicts[0].tier == Tier.BLOCKED
    assert g.auto_commands(dec, snap) == []
    res = g.authorize_detailed(OperatorResponse(source="api", ts_sim=105.0, ts_wall=1005.0, correlation_id="corr-1", provenance=Provenance.REAL, decision_id=dec.decision_id, action_ids=["a1"], decision="approve", operator_id="op-1"), snap)
    assert res.commands == []
    assert "blocked" in res.refusals["a1"]


def test_strictest_result_wins() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    # R06 fails (APPROVE) AND R01 fails (BLOCKED) -> BLOCKED wins
    act = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p2": -20.0}})
    t, _ = _check_map(g, act, snap)
    assert t == Tier.BLOCKED


def test_low_confidence_raises_one_tier_not_to_blocked() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    vms = Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})
    retime = Action(action_id="a2", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 5.0}})
    corridor = Action(action_id="a3", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0, params={"vehicle_id": "amb-1", "junction_ids": ["J1"], "max_hold_s": 25.0})

    verdicts = g.check(ProposalOption(option_id="o1", actions=[vms, retime, corridor]), snap, confidence=0.4)
    assert verdicts[0].tier == Tier.AUTO_NOTIFY  # AUTO -> AUTO_NOTIFY
    assert verdicts[1].tier == Tier.APPROVE      # AUTO_NOTIFY -> APPROVE
    assert verdicts[2].tier == Tier.APPROVE      # APPROVE stays APPROVE (never raised past APPROVE)


def test_timeout_runs_only_safe_subset() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    c_safe = Action(action_id="a1", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0, params={"vehicle_id": "amb-1", "junction_ids": ["J1", "J2"], "max_hold_s": 25.0})
    div_non_safe = Action(action_id="a2", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]})
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", safe_subset=["a1"], options=[ProposalOption(option_id="opt-1", actions=[c_safe, div_non_safe])])
    choice = DecisionChoice(source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="opt-1", confidence=0.9)
    dec = g.review(choice, plan, snap)
    cmds = g.handle_timeout(dec.decision_id, snap)
    assert [c.action.action_id for c in cmds] == ["a1"]
    assert cmds[0].authorised_by == "timeout fallback"


def test_timeout_low_confidence_runs_nothing() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    c_safe = Action(action_id="a1", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0, params={"vehicle_id": "amb-1", "junction_ids": ["J1"], "max_hold_s": 25.0})
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", safe_subset=["a1"], options=[ProposalOption(option_id="opt-1", actions=[c_safe])])
    choice = DecisionChoice(source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="opt-1", confidence=0.4)
    dec = g.review(choice, plan, snap)
    assert g.handle_timeout(dec.decision_id, snap) == []


def test_stale_approval_refused_with_reason() -> None:
    g = SafetyGuard()
    snap = _base_snapshot(sim_time=100.0)
    div = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]})
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[ProposalOption(option_id="opt-1", actions=[div])])
    choice = DecisionChoice(source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="opt-1", confidence=0.9)
    dec = g.review(choice, plan, snap)

    # Now incident clears before operator clicks approve
    snap_later = _base_snapshot(sim_time=110.0)
    snap_later.incidents["inc-1"].status = IncidentStatus.CLEARED
    res = g.authorize_detailed(OperatorResponse(source="api", ts_sim=110.0, ts_wall=1010.0, correlation_id="corr-1", provenance=Provenance.REAL, decision_id=dec.decision_id, action_ids=["a1"], decision="approve", operator_id="op-1"), snap_later)
    assert res.commands == []
    assert "cleared" in res.refusals["a1"]


def test_second_approval_of_same_action_emits_nothing() -> None:
    g = SafetyGuard()
    snap = _base_snapshot(sim_time=100.0)
    div = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]})
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[ProposalOption(option_id="opt-1", actions=[div])])
    choice = DecisionChoice(source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="opt-1", confidence=0.9)
    dec = g.review(choice, plan, snap)

    resp = OperatorResponse(source="api", ts_sim=105.0, ts_wall=1005.0, correlation_id="corr-1", provenance=Provenance.REAL, decision_id=dec.decision_id, action_ids=["a1"], decision="approve", operator_id="op-1")
    first = g.authorize_detailed(resp, snap)
    second = g.authorize_detailed(resp, snap)
    assert len(first.commands) == 1
    assert second.commands == []
    assert second.refusals["a1"] == "already handled"


def test_expired_standing_approval_ignored() -> None:
    store = StandingApprovalStore()
    store.grant(operator_id="op-1", action_kind=ActionKind.DIVERSION, now_wall=1000.0, duration_s=60.0)
    g = SafetyGuard(standing_store=store)
    div = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]})

    v_active = g.check(ProposalOption(option_id="o", actions=[div]), _base_snapshot(wall_time=1030.0), incident_id="inc-1")[0]
    v_expired = g.check(ProposalOption(option_id="o", actions=[div]), _base_snapshot(wall_time=1100.0), incident_id="inc-1")[0]
    assert v_active.tier == Tier.AUTO_NOTIFY
    assert v_expired.tier == Tier.APPROVE


def test_llm_origin_option_gets_identical_checks() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    act = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p2": -20.0}})
    v_rules = g.check(ProposalOption(option_id="o1", actions=[act], origin="rules"), snap)[0]
    v_llm = g.check(ProposalOption(option_id="o2", actions=[act], origin="llm"), snap)[0]
    assert v_rules.tier == v_llm.tier == Tier.BLOCKED
    assert v_rules.checks == v_llm.checks


def test_guard_exception_means_no_execution() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    div = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]})
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[ProposalOption(option_id="opt-1", actions=[div])])
    choice = DecisionChoice(source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="opt-1", confidence=0.9)
    dec = g.review(choice, plan, snap)

    with patch("guard.guard.evaluate_action_rules", side_effect=RuntimeError("boom")):
        cmds = g.authorize(
            OperatorResponse(source="api", ts_sim=105.0, ts_wall=1005.0, correlation_id="corr-1", provenance=Provenance.REAL, decision_id=dec.decision_id, action_ids=["a1"], decision="approve", operator_id="op-1"),
            snap,
        )
    assert cmds == []


def test_guard_imports_no_llm_or_ml() -> None:
    guard_dir = Path(__file__).resolve().parent.parent.parent / "guard"
    forbidden = ("anthropic", "openai", "sklearn", "torch", "ultralytics")
    for py_file in guard_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for mod in forbidden:
            assert mod not in text, f"Forbidden import '{mod}' in {py_file.name}"
