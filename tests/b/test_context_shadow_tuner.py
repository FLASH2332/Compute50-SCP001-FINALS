"""Tests for B5 context, B11 shadow, B12 tuner/counterfactuals, S35, S41, and X1 timeout."""

from __future__ import annotations

from pathlib import Path

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    ContextRestriction,
    DecisionChoice,
    EventIncident,
    ExecCommand,
    ExecResult,
    IncidentKind,
    IncidentStatus,
    InterventionPlan,
    JunctionInfo,
    JunctionState,
    NetInfo,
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
from brains.context import WorldContext
from brains.incident import IncidentDetector
from brains.replanner import Replanner
from brains.shadow import AuthorityStage, ShadowChallengerManager
from brains.tuner import PolicyTuner, compute_counterfactuals


# --- B5: WorldContext ---


def test_context_dedup_unknown_segment_and_ttl_expiry() -> None:
    ctx = WorldContext()
    net = NetInfo(
        msg_id="m-net",
        source="world",
        ts_sim=10.0,
        ts_wall=100.0,
        correlation_id="c0",
        provenance=Provenance.SIM,
        segments=[SegmentInfo(segment_id="seg-1", length_m=300.0, free_speed_mps=13.9)],
        junctions=[JunctionInfo(junction_id="J1", phases=[PhaseInfo(phase_id="p1", green_s=30.0, yellow_s=3.0, all_red_s=2.0)])],
        vms_signs=["vms-1"],
    )
    assert ctx.ingest(net) is True
    assert ctx.ingest(net) is False  # dedup on msg_id

    # Unknown segment in restriction -> dropped + degraded health
    bad_res = ContextRestriction(
        msg_id="m-bad",
        source="world",
        ts_sim=15.0,
        ts_wall=105.0,
        correlation_id="c0",
        provenance=Provenance.SIM,
        restriction_id="r-bad",
        segment_id="seg-unknown",
        kind="closure",
        from_ts=0.0,
        to_ts=100.0,
        source_name="city",
    )
    assert ctx.ingest(bad_res) is False
    assert any(h.status == "degraded" for h in ctx.health_events)

    # Applied action expires at TTL
    act = Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=60.0)
    cmd = ExecCommand(msg_id="m-cmd", source="guard", ts_sim=20.0, ts_wall=110.0, correlation_id="c1", provenance=Provenance.SIM, decision_id="d1", action=act, authorised_by="auto")
    res = ExecResult(msg_id="m-res", source="executor", ts_sim=21.0, ts_wall=111.0, correlation_id="c1", provenance=Provenance.SIM, action_id="a1", status="applied")
    ctx.ingest(cmd)
    ctx.ingest(res)
    assert len(ctx.snapshot(now_sim=50.0).active_actions) == 1
    assert len(ctx.snapshot(now_sim=85.0).active_actions) == 0


# --- B11: Shadow & Authority Ladder ---


def test_shadow_output_never_reaches_guard() -> None:
    mgr = ShadowChallengerManager()
    for _ in range(30):
        mgr.record_shadow_episode(challenger_err=0.5, incumbent_err=1.0)
    # Shadow output stays in shadow_log and stage stays SHADOW
    assert mgr.stage == AuthorityStage.SHADOW
    assert len(mgr.shadow_log) == 30


def test_promotion_requires_operator() -> None:
    mgr = ShadowChallengerManager(min_episodes=30)
    for _ in range(30):
        mgr.record_shadow_episode(challenger_err=0.5, incumbent_err=1.0)
    prop = mgr.check_promotion(now_sim=500.0)
    assert prop is not None and prop.status == "pending"
    assert mgr.stage == AuthorityStage.SHADOW

    assert mgr.approve_promotion(prop.msg_id, operator_id="") is False
    assert mgr.approve_promotion(prop.msg_id, operator_id="op-1") is True
    assert mgr.stage == AuthorityStage.ACT


def test_drift_demotes() -> None:
    mgr = ShadowChallengerManager(min_episodes=5, drift_threshold=0.15)
    for _ in range(5):
        mgr.record_shadow_episode(challenger_err=0.5, incumbent_err=1.0)
    prop = mgr.check_promotion(now_sim=100.0)
    assert prop is not None
    mgr.approve_promotion(prop.msg_id, operator_id="op-1")
    assert mgr.stage == AuthorityStage.ACT

    assert mgr.check_drift(recent_err=1.5, baseline_err=1.0) is True
    assert mgr.stage == AuthorityStage.SHADOW


# --- B12: Policy Tuner & Counterfactuals ---


def test_tuner_never_edits_policy_file() -> None:
    policy_path = Path(__file__).resolve().parent.parent.parent / "config" / "policy.yaml"
    before = policy_path.read_text(encoding="utf-8")
    tuner = PolicyTuner(min_requests=20, min_approval_rate=0.95)
    for _ in range(20):
        tuner.record(ActionKind.DIVERSION, approved=True)
    prop = tuner.propose_looser_tier(ActionKind.DIVERSION, now_sim=300.0)
    assert prop is not None and prop.change["advice_only"] is True
    assert policy_path.read_text(encoding="utf-8") == before


def test_counterfactual_value_actually_passes_rule() -> None:
    cfg = GuardConfig()
    g = SafetyGuard(config=cfg)
    j1 = JunctionInfo(
        junction_id="J1",
        phases=[PhaseInfo(phase_id="p1", green_s=25.0, yellow_s=3.0, all_red_s=2.0)],
    )
    snap = Snapshot(
        taken_at_sim=100.0,
        junctions={"J1": j1},
        road_state=RoadState(
            source="world",
            ts_sim=100.0,
            ts_wall=1000.0,
            correlation_id="c",
            provenance=Provenance.SIM,
            junctions={"J1": JunctionState(junction_id="J1", phase="p1", elapsed_s=5.0, current_cycle=5)},
        ),
    )
    bad = Action(
        action_id="a1",
        kind=ActionKind.SIGNAL_RETIME,
        incident_id="inc-1",
        ttl_s=120.0,
        params={"junction_id": "J1", "green_deltas": {"p1": -20.0}},  # green=5 < 10 -> R01 & R06 fail
    )
    cfs = compute_counterfactuals(bad, snap, cfg)
    r01_cf = next(c for c in cfs if c.rule_id == "R01")
    fixed = bad.model_copy(update={"params": {**bad.params, r01_cf.param: r01_cf.suggested_value}})
    verdict = g.check(ProposalOption(option_id="o", actions=[fixed]), snap)[0]
    r01_check = next(c for c in verdict.checks if c.rule_id == "R01")
    assert r01_check.passed is True


# --- S35, S41, B2 dismiss, X1 timeout fallback suspended ---


def test_two_operators_first_wins_second_told_both_logged() -> None:
    g = SafetyGuard()
    snap = Snapshot(taken_at_sim=100.0, vms_signs={"vms-1"})
    act = Action(action_id="a1", kind=ActionKind.VMS_FREETEXT, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "text": "slow"})
    plan = InterventionPlan(source="c", ts_sim=100.0, ts_wall=1.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[ProposalOption(option_id="o1", actions=[act])])
    choice = DecisionChoice(source="b", ts_sim=100.0, ts_wall=1.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="o1")
    dec = g.review(choice, plan, snap)

    r1 = g.authorize_detailed(OperatorResponse(source="api", ts_sim=105.0, ts_wall=2.0, correlation_id="c1", provenance=Provenance.REAL, decision_id=dec.decision_id, action_ids=["a1"], decision="approve", operator_id="op-1"), snap)
    r2 = g.authorize_detailed(OperatorResponse(source="api", ts_sim=106.0, ts_wall=3.0, correlation_id="c1", provenance=Provenance.REAL, decision_id=dec.decision_id, action_ids=["a1"], decision="reject", operator_id="op-2", reason="disagree"), snap)
    assert len(r1.commands) == 1
    assert r2.commands == []
    assert r2.refusals["a1"] == "already handled"
    assert len(g.audit_log) == 2


def test_operator_revert_suppresses_for_10_min() -> None:
    rp = Replanner()
    a1 = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=180.0, params={"junction_id": "J1"})
    rp.register_applied("d1", a1)
    rp.on_operator_revert(a1, now_sim=100.0)
    assert rp.is_suppressed(a1, now_sim=400.0) is True
    assert rp.is_suppressed(a1, now_sim=750.0) is False


def test_timeout_fallback_suspended_in_manual_mode() -> None:
    g = SafetyGuard()
    snap_auto = Snapshot(taken_at_sim=100.0, junctions={"J1": JunctionInfo(junction_id="J1")})
    c_safe = Action(action_id="a1", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0, params={"vehicle_id": "amb-1", "junction_ids": ["J1"], "max_hold_s": 25.0})
    plan = InterventionPlan(source="c", ts_sim=100.0, ts_wall=1.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", safe_subset=["a1"], options=[ProposalOption(option_id="o1", actions=[c_safe])])
    choice = DecisionChoice(source="b", ts_sim=100.0, ts_wall=1.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="o1", confidence=0.9)
    dec = g.review(choice, plan, snap_auto)

    snap_manual = Snapshot(taken_at_sim=135.0, junctions={"J1": JunctionInfo(junction_id="J1")}, manual_mode=True)
    assert g.handle_timeout(dec.decision_id, snap_manual) == []


def test_operator_dismiss_logged_as_label() -> None:
    det = IncidentDetector()
    for i in range(3):
        t = float(i * 5)
        det.update_segment(SegmentState(segment_id="seg-1", speed_mps=1.5, density=40.0, queue_veh=15.0, occupancy=0.5 + i * 0.15, los="F", quality=1.0, last_update=t), 13.9, 12, t)
    inc = det._active_by_segment["seg-1"]
    rej = det.dismiss(inc.incident_id, "op-1", "false alarm", now_sim=20.0)
    assert rej is not None and rej.status == IncidentStatus.REJECTED
    assert len(det._dismissed_labels) == 1
