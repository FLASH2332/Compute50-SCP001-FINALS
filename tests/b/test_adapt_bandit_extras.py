"""Tests for B9 (Replanner), B10 (Bandit), X1 (Manual Mode), and X3 (Recovery)."""

from __future__ import annotations

from pathlib import Path

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    EventIncident,
    IncidentKind,
    IncidentStatus,
    ObsWeather,
    OptionScore,
    OutcomeMeasure,
    ProposalOption,
    Provenance,
    Tier,
)
from guard.guard import SafetyGuard
from guard.mode import ManualModeManager
from brains.bandit import ContextualBandit
from brains.recovery import estimate_recovery
from brains.rehearse import run_rehearsal
from brains.replanner import Replanner


# --- B9: Replanner ---


def test_rain_triggers_replan() -> None:
    rp = Replanner()
    r1 = rp.on_weather(ObsWeather(source="world", ts_sim=10.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM, rain_mm_h=0.0, condition="clear"))
    r2 = rp.on_weather(ObsWeather(source="world", ts_sim=70.0, ts_wall=2.0, correlation_id="c", provenance=Provenance.SIM, rain_mm_h=8.0, condition="rain"))
    assert r1.should_replan is False
    assert r2.should_replan is True


def test_minor_noise_does_not_replan() -> None:
    rp = Replanner()
    rp.on_weather(ObsWeather(source="world", ts_sim=10.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM, rain_mm_h=2.0, condition="light"))
    r2 = rp.on_weather(ObsWeather(source="world", ts_sim=70.0, ts_wall=2.0, correlation_id="c", provenance=Provenance.SIM, rain_mm_h=2.8, condition="light"))
    assert r2.should_replan is False


def test_clear_reverts_in_reverse_order() -> None:
    rp = Replanner()
    a1 = Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=300.0, params={"sign_id": "vms-1"})
    a2 = Action(action_id="a2", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=300.0, params={"junction_id": "J1"})
    rp.register_applied("d1", a1)
    rp.register_applied("d2", a2)
    rp.on_incident(EventIncident(source="incident", ts_sim=10.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM, incident_id="inc-1", kind=IncidentKind.CRASH, segment_id="s1", status=IncidentStatus.CONFIRMED, confidence=0.9))
    res = rp.on_incident(EventIncident(source="incident", ts_sim=200.0, ts_wall=2.0, correlation_id="c", provenance=Provenance.SIM, incident_id="inc-1", kind=IncidentKind.CRASH, segment_id="s1", status=IncidentStatus.CLEARED, confidence=0.9))
    assert [a.action_id for a in res.revert_actions] == ["a2", "a1"]


def test_worse_outcome_reverts_and_escalates() -> None:
    rp = Replanner()
    a1 = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=300.0, params={"junction_id": "J1"})
    rp.register_applied("d1", a1)
    res = rp.on_outcome(
        OutcomeMeasure(source="outcomes", ts_sim=200.0, ts_wall=2.0, correlation_id="c", provenance=Provenance.SIM, decision_id="d1", verdict="worse"),
        now_sim=200.0,
    )
    assert res.escalate is True
    assert [a.action_id for a in res.revert_actions] == ["a1"]


def test_no_flapping_within_cooldown() -> None:
    rp = Replanner()
    a1 = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=300.0, params={"junction_id": "J1"})
    rp.register_applied("d1", a1)
    rp.on_outcome(
        OutcomeMeasure(source="outcomes", ts_sim=200.0, ts_wall=2.0, correlation_id="c", provenance=Provenance.SIM, decision_id="d1", verdict="worse"),
        now_sim=200.0,
    )
    assert rp.is_suppressed(a1, now_sim=500.0) is True   # within 600s cooldown
    assert rp.is_suppressed(a1, now_sim=900.0) is False  # after cooldown


# --- B10: Bandit ---


def test_bandit_never_selects_blocked_or_unscored() -> None:
    b = ContextualBandit(seed=1)
    scored = [OptionScore(option_id="opt-a", total=0.20), OptionScore(option_id="opt-b", total=0.19)]
    for _ in range(10):
        choice = b.select_among_near_best("ctx", scored, blocked_ids={"opt-a"})
        assert choice == "opt-b"


def test_prefers_better_arm_after_20_rewards() -> None:
    b = ContextualBandit(seed=42)
    ctx = "crash|am_peak|dry"
    for i in range(25):
        b.update(ctx, "good", OutcomeMeasure(source="o", ts_sim=float(i), ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM, decision_id="d", verdict="better"))
        b.update(ctx, "bad", OutcomeMeasure(source="o", ts_sim=float(i), ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM, decision_id="d", verdict="worse"))

    scored = [OptionScore(option_id="good", total=0.30), OptionScore(option_id="bad", total=0.29)]
    picks = [b.select_among_near_best(ctx, scored) for _ in range(20)]
    assert picks.count("good") > picks.count("bad")


def test_confounded_outcome_not_learned() -> None:
    b = ContextualBandit(seed=1)
    updated = b.update(
        "ctx",
        "arm1",
        OutcomeMeasure(source="o", ts_sim=1.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM, decision_id="d", verdict="better", confounded=True),
    )
    assert updated is False
    assert "ctx" not in b._arms


def test_state_persists_across_restart(tmp_path: Path) -> None:
    p = tmp_path / "bandit.json"
    b1 = ContextualBandit(seed=1, state_path=p)
    b1.update("ctx", "arm1", OutcomeMeasure(source="o", ts_sim=1.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM, decision_id="d", verdict="better"))

    b2 = ContextualBandit(seed=1, state_path=p)
    assert b2._arms["ctx"]["arm1"].alpha > 1.0


def test_rehearsal_30_episodes_runs(tmp_path: Path) -> None:
    out = tmp_path / "curve.json"
    curve = run_rehearsal(n_episodes=30, seed=42, out_path=out)
    assert len(curve) == 30
    assert out.exists()


# --- X1: Manual Mode ---


def test_manual_mode_emits_no_unapproved_command(tmp_path: Path) -> None:
    mgr = ManualModeManager(state_path=tmp_path / "mode.json")
    mgr.set_mode("manual", "op-1", "heavy rain", now_sim=100.0)
    assert mgr.is_manual is True

    # Survives restart
    mgr2 = ManualModeManager(state_path=tmp_path / "mode.json")
    assert mgr2.is_manual is True

    # Guard raises AUTO -> APPROVE in manual mode
    g = SafetyGuard()
    snap = Snapshot(taken_at_sim=100.0, vms_signs={"vms-1"}, manual_mode=mgr2.is_manual)
    vms = Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})
    verdicts = g.check(ProposalOption(option_id="o1", actions=[vms]), snap)
    assert verdicts[0].tier == Tier.APPROVE


def test_revert_all_keeps_active_corridor() -> None:
    cor = Action(action_id="a-cor", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0)
    vms = Action(action_id="a-vms", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0)
    to_revert = ManualModeManager.actions_to_revert_on_revert_all([cor, vms])
    assert [a.action_id for a in to_revert] == ["a-vms"]


# --- X3: Recovery Time Estimate ---


def test_queue_growing_says_not_clearing_yet() -> None:
    est = estimate_recovery(queue_veh=30.0, arrival_vph=1200.0, discharge_vph=900.0)
    assert est.clearing is False
    assert "not clearing" in est.text


def test_estimate_falls_as_queue_drains() -> None:
    e1 = estimate_recovery(queue_veh=40.0, arrival_vph=600.0, discharge_vph=1200.0)
    e2 = estimate_recovery(queue_veh=15.0, arrival_vph=600.0, discharge_vph=1200.0)
    assert e1.min_s is not None and e2.min_s is not None
    assert e2.min_s < e1.min_s
    assert e2.min_s >= 0.0 and e2.max_s >= e2.min_s
