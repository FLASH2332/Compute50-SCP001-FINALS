"""Regression tests for bugs found in the Person B code review (Dec 2026)."""

from __future__ import annotations

from decision_contracts.fakes import FakeEvaluator
from decision_contracts.messages import (
    Action,
    ActionKind,
    DecisionChoice,
    EventIncident,
    ExecCommand,
    IncidentKind,
    IncidentStatus,
    InterventionPlan,
    ObsWeather,
    OperatorResponse,
    OutcomeMeasure,
    ProposalOption,
    Provenance,
    Tier,
)
from brains.context import WorldContext
from brains.person_a_adapter import adapt_person_a_message
from brains.pipeline import DecisionPipeline
from brains.replanner import Replanner
from guard.guard import SafetyGuard
from guard.standing import StandingApprovalStore

from test_guard import _base_snapshot  # sibling module (pytest rootdir import)


def _div(**params: object) -> Action:
    p: dict[str, object] = {"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]}
    p.update(params)
    return Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params=p)


def _guard_with_standing_diversion() -> SafetyGuard:
    store = StandingApprovalStore()
    store.grant(operator_id="op", action_kind=ActionKind.DIVERSION, now_wall=1000.0, duration_s=3600.0)
    return SafetyGuard(standing_store=store)


def _tier(g: SafetyGuard, action: Action, snap, confidence: float = 1.0) -> Tier:
    opt = ProposalOption(option_id="o", actions=[action])
    return g.check(opt, snap, confidence=confidence, incident_id="inc-1")[0].tier


# --- Standing approvals must not skip failed rules or uncertain input ---


def test_standing_approval_still_applies_to_clean_diversion() -> None:
    assert _tier(_guard_with_standing_diversion(), _div(), _base_snapshot()) == Tier.AUTO_NOTIFY


def test_standing_approval_ignored_when_school_rule_fails() -> None:
    snap = _base_snapshot(hhmm="08:00")
    assert _tier(_guard_with_standing_diversion(), _div(via_route=["seg-school"]), snap) == Tier.APPROVE


def test_standing_approval_ignored_on_low_confidence() -> None:
    assert _tier(_guard_with_standing_diversion(), _div(), _base_snapshot(), confidence=0.2) == Tier.APPROVE


def test_standing_approval_ignored_on_missing_road_state() -> None:
    snap = _base_snapshot()
    snap.road_state = None
    assert _tier(_guard_with_standing_diversion(), _div(), snap) == Tier.APPROVE


# --- Malformed params fail closed ---


def test_classes_as_string_is_blocked() -> None:
    v = SafetyGuard().check(
        ProposalOption(option_id="o", actions=[_div(via_route=["seg-narrow"], classes="hgv")]),
        _base_snapshot(),
    )[0]
    assert v.tier == Tier.BLOCKED
    assert any(c.rule_id == "R14" and not c.passed for c in v.checks)


def test_non_numeric_green_delta_blocks_instead_of_crashing_review() -> None:
    bad = Action(
        action_id="x", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=60.0,
        params={"junction_id": "J1", "green_deltas": {"p1": "abc"}},
    )
    plan = InterventionPlan(
        source="coordinator", ts_sim=100.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM,
        plan_id="p", incident_id="inc-1", options=[ProposalOption(option_id="o", actions=[bad])],
    )
    choice = DecisionChoice(
        source="chooser", ts_sim=100.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM,
        plan_id="p", chosen_option_id="o",
    )
    dec = SafetyGuard().review(choice, plan, _base_snapshot())
    assert dec.verdicts[0].tier == Tier.BLOCKED


# --- WorldContext ---


def _weather(ts: float) -> ObsWeather:
    return ObsWeather(source="world", ts_sim=ts, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM)


def test_time_of_day_follows_sim_time() -> None:
    ctx = WorldContext()
    ctx.ingest(_weather(30600.0))
    assert ctx.snapshot().sim_time_of_day_hhmm == "08:30"
    ctx.ingest(_weather(32460.0))
    assert ctx.snapshot().sim_time_of_day_hhmm == "09:01"
    assert ctx.snapshot(now_sim=36000.0).sim_time_of_day_hhmm == "10:00"


def _incident(status: IncidentStatus, ts: float = 100.0) -> EventIncident:
    return EventIncident(
        source="incident", ts_sim=ts, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM,
        incident_id="inc-1", kind=IncidentKind.CRASH, segment_id="seg-main", status=status, confidence=0.9,
    )


def test_cleared_incident_stays_visible_to_guard() -> None:
    ctx = WorldContext()
    ctx.ingest(_incident(IncidentStatus.CONFIRMED))
    ctx.ingest(_incident(IncidentStatus.CLEARED, ts=150.0))
    assert ctx.active_incidents() == {}
    assert SafetyGuard()._is_incident_cleared("inc-1", ctx.snapshot())


# --- Person A exec.result reaches Person B ---


def test_person_a_exec_result_is_adapted() -> None:
    raw = {
        "type": "exec.result", "msg_id": "m1", "source": "world", "ts_sim": 5.0, "ts_wall": 1.0,
        "correlation_id": "c", "provenance": "SIM", "action_id": "a1", "decision_id": "d1",
        "status": "failed", "detail": "traci error",
    }
    [msg] = adapt_person_a_message(raw)
    assert msg.type == "exec.result" and msg.action_id == "a1" and msg.status == "failed"
    assert msg.source == "executor"


# --- Replanner / pipeline bookkeeping ---


def test_worse_outcome_reverts_every_action_of_the_decision() -> None:
    rp = Replanner()
    a1 = _div()
    a2 = Action(action_id="a2", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=60.0, params={"junction_id": "J1"})
    rp.register_applied("dec-1", a1)
    rp.register_applied("dec-1", a2)
    out = OutcomeMeasure(
        source="outcomes", ts_sim=200.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM,
        decision_id="dec-1", verdict="worse",
    )
    rep = rp.on_outcome(out, now_sim=200.0)
    assert [a.action_id for a in rep.revert_actions] == ["a2", "a1"]
    assert rp.is_suppressed(a1, 300.0) and rp.is_suppressed(a2, 300.0)


def test_operator_approved_diversion_is_tracked() -> None:
    pipe = DecisionPipeline(evaluator=FakeEvaluator())
    snap = _base_snapshot()
    action = _div()
    plan = InterventionPlan(
        source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="c", provenance=Provenance.SIM,
        plan_id="p1", incident_id="inc-1", options=[ProposalOption(option_id="o1", actions=[action])],
    )
    choice = DecisionChoice(
        source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="c", provenance=Provenance.SIM,
        plan_id="p1", chosen_option_id="o1", confidence=0.9,
    )
    dec = pipe.guard.review(choice, plan, snap)
    # Feed the context the same world the guard saw.
    pipe.context._snapshot = snap
    res = pipe.authorize_operator(
        OperatorResponse(
            source="api", ts_sim=105.0, ts_wall=1005.0, correlation_id="c", provenance=Provenance.REAL,
            decision_id=dec.decision_id, action_ids=["a1"], decision="approve", operator_id="op-1",
        )
    )
    assert len(res.commands) == 1
    assert isinstance(res.commands[0], ExecCommand)
    assert "seg-alt" in pipe._active_route_segments
    assert "a1" in pipe.context._pending_actions


# --- Second review: profiles, outcomes, topics, what-if ---


def test_pipeline_loads_person_a_profiles_and_raises_no_false_incidents() -> None:
    import gzip
    import json
    from pathlib import Path

    from brains.person_a_adapter import load_person_a_net_info

    root = Path(__file__).resolve().parent.parent.parent
    pipe = DecisionPipeline(evaluator=FakeEvaluator())
    assert len(pipe.profiles._profiles) == 3440 * 24
    pipe.process_message(load_person_a_net_info(root / "data" / "recordings" / "net_info.json.gz"))
    incidents = []
    with gzip.open(root / "data" / "recordings" / "am_peak_seed1.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            for msg in adapt_person_a_message(json.loads(line)):
                incidents += pipe.process_message(msg).incidents
    assert incidents == []  # normal AM peak: no incidents (36 false ones without profiles)


def test_pipeline_can_skip_profile_loading() -> None:
    pipe = DecisionPipeline(evaluator=FakeEvaluator(), load_person_a_profiles=False)
    assert pipe.profiles._profiles == {}


def test_assumed_profile_needs_slow_speed_rule_to_agree() -> None:
    from brains.incident import IncidentDetector
    from brains.profiles import SpeedProfileStore
    from decision_contracts.messages import SegmentState

    real, borrowed = SpeedProfileStore(), SpeedProfileStore()
    real.set_profile("s", 7, mean_mps=12.0, std_mps=1.0)
    borrowed.set_profile("s", 7, mean_mps=12.0, std_mps=1.0, assumed=True)
    # 8 m/s: z = -4 (below -2.5) but above 0.3 x free speed (4.2 m/s)
    seg = SegmentState(segment_id="s", speed_mps=8.0, density=30, queue_veh=5, occupancy=0.5, los="D", quality=1.0, last_update=0.0)
    det_real, det_borrowed = IncidentDetector(profiles=real), IncidentDetector(profiles=borrowed)
    tracker = type("T", (), {"recent_occupancies": [0.5]})()
    assert det_real._is_anomalous_sample(seg, 13.9, 7, tracker) is True
    assert det_borrowed._is_anomalous_sample(seg, 13.9, 7, tracker) is False


def _outcome(confounded: bool) -> OutcomeMeasure:
    return OutcomeMeasure(
        source="world", ts_sim=500.0, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM,
        decision_id="dec-1", verdict="worse", confounded=confounded,
    )


def test_outcome_through_process_message_reverts() -> None:
    pipe = DecisionPipeline(evaluator=FakeEvaluator(), load_person_a_profiles=False)
    pipe.replanner.register_applied("dec-1", _div())
    rep = pipe.process_message(_outcome(confounded=False)).replan
    assert rep is not None and [a.action_id for a in rep.revert_actions] == ["a1"]


def test_confounded_worse_outcome_escalates_without_revert() -> None:
    rp = Replanner()
    rp.register_applied("dec-1", _div())
    rep = rp.on_outcome(_outcome(confounded=True), now_sim=500.0)
    assert rep.revert_actions == [] and rep.escalate is True
    assert not rp.is_suppressed(_div(), 600.0)


def test_person_a_world_source_allowed_on_its_topics() -> None:
    from decision_contracts.topics import Topic, is_publisher_allowed

    for topic in (Topic.EVAL_RESULT, Topic.EXEC_RESULT, Topic.OUTCOME_MEASURE, Topic.TWIN_KPI):
        assert is_publisher_allowed(topic, "world")
    assert not is_publisher_allowed(Topic.EXEC_COMMAND, "world")


def test_whatif_check_uses_current_snapshot_when_given_callable() -> None:
    from brains.person_a_adapter import whatif_guard_check

    snaps = {"now": _base_snapshot(hhmm="12:00")}
    check = whatif_guard_check(SafetyGuard(), lambda: snaps["now"])
    option = {"option_id": "w", "actions": [{"action_id": "a1", "kind": "DIVERSION", "ttl_s": 300.0,
              "params": {"from_segment": "seg-main", "via_route": ["seg-school"], "share": 0.3, "classes": ["hgv"]}}]}
    assert check(option)[0]["tier"] != "BLOCKED"
    snaps["now"] = _base_snapshot(hhmm="08:00")  # school window now
    assert check(option)[0]["tier"] == "BLOCKED"
