"""Contract tests for Task 0."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from decision_contracts.fakes import FakeEvaluator, FakeGuard
from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    ContextRestriction,
    ContextRoad,
    DecisionChoice,
    DecisionGuarded,
    EvalResult,
    EventIncident,
    ExecCommand,
    ExecResult,
    IncidentKind,
    IncidentStatus,
    InterventionPlan,
    InterventionProposal,
    NetInfo,
    ObsAdvisory,
    ObsCamera,
    ObsEmergency,
    ObsParsedReport,
    ObsReport,
    ObsWeather,
    OperatorResponse,
    OutcomeMeasure,
    PolicyProposal,
    PredictForecast,
    ProposalOption,
    Provenance,
    RiskScore,
    RoadState,
    SafetyConflicts,
    SystemHealth,
    SystemMode,
    Tier,
    weakest_provenance,
)
from decision_contracts.topics import Topic, is_publisher_allowed


def test_every_message_round_trips_json() -> None:
    base = dict(
        source="b",
        ts_sim=10.0,
        ts_wall=1700000000.0,
        correlation_id="corr-1",
        provenance=Provenance.SIM,
    )
    action = Action(
        action_id="act-1",
        kind=ActionKind.VMS_TEMPLATE,
        incident_id="inc-1",
        ttl_s=300.0,
        params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}},
    )
    samples = [
        NetInfo(**base),
        RoadState(**base),
        ObsCamera(**base, camera_id="cam-1", segment_id="seg-1", mean_speed=8.0, detector_confidence=0.9),
        ObsWeather(**base),
        ObsEmergency(**base, vehicle_id="amb-1", kind="ambulance", position="seg-1", destination="hosp"),
        ContextRoad(**base, segment_id="seg-1", width_m=7.0, lanes=2, surface="paved", lit=True, one_way=False, hgv_allowed=True),
        ContextRestriction(**base, restriction_id="r-1", segment_id="seg-1", kind="roadworks", from_ts=0.0, to_ts=100.0, source_name="city"),
        SafetyConflicts(**base, segment_id="seg-1", ttc_min_s=1.2, pet_min_s=1.8, conflict_count=3),
        ObsReport(**base, report_id="rep-1", raw_text="crash near j3", reporter_hash="h1", channel="web"),
        ObsParsedReport(**base, report_id="rep-1", claim_kind="crash", segment_id="seg-1", severity=0.8, parse_confidence=0.9),
        ObsAdvisory(**base, segment_id="seg-1", restriction_kind="closure", from_ts=0.0, to_ts=100.0, source_text="closed"),
        EventIncident(**base, incident_id="inc-1", kind=IncidentKind.CRASH, segment_id="seg-1", status=IncidentStatus.CONFIRMED, confidence=0.9),
        PredictForecast(**base, segment_id="seg-1", horizon_s=300, speed=7.5, low=6.0, high=9.0, model_id="gbr"),
        RiskScore(**base, segment_id="seg-1", score=0.75, factors={"rain": 0.3}),
        InterventionProposal(**base, proposal_id="p-1", incident_id="inc-1", agent="info", actions=[action], urgency=0.7),
        InterventionPlan(**base, plan_id="pl-1", incident_id="inc-1", options=[ProposalOption(option_id="opt-1", actions=[action])]),
        EvalResult(**base, plan_id="pl-1", option_id="opt-1", status="ok", horizon_s=600),
        DecisionChoice(**base, plan_id="pl-1", chosen_option_id="opt-1"),
        DecisionGuarded(**base, decision_id="d-1", plan_id="pl-1", incident_id="inc-1", option_id="opt-1", confidence=0.9, timeout_s=120.0, expires_at_sim=130.0),
        OperatorResponse(**base, decision_id="d-1", action_ids=["act-1"], decision="approve", operator_id="op-1"),
        ExecCommand(**base, decision_id="d-1", action=action, authorised_by="auto"),
        ExecResult(**base, action_id="act-1", status="applied"),
        OutcomeMeasure(**base, decision_id="d-1", verdict="better"),
        PolicyProposal(**base, component="bandit"),
        SystemHealth(**base, module="guard", status="ok"),
        SystemMode(**base, mode="auto", operator_id="op-1"),
    ]
    for msg in samples:
        raw = msg.model_dump_json()
        restored = type(msg).model_validate_json(raw)
        assert restored == msg


def test_unknown_field_rejected() -> None:
    with pytest.raises(ValidationError):
        Action(
            action_id="a1",
            kind=ActionKind.VMS_TEMPLATE,
            incident_id="inc-1",
            ttl_s=60.0,
            unknown_extra_field=123,  # type: ignore[call-arg]
        )


def test_only_guard_may_publish_exec_command() -> None:
    assert is_publisher_allowed(Topic.EXEC_COMMAND, "guard") is True
    for other in ("chooser", "coordinator", "api", "world", "llm", "b", "c", "a"):
        assert is_publisher_allowed(Topic.EXEC_COMMAND, other) is False


def test_weakest_provenance() -> None:
    assert weakest_provenance(Provenance.REAL, Provenance.SIM) == Provenance.SIM
    assert weakest_provenance(Provenance.REAL, Provenance.SYNTHETIC) == Provenance.SYNTHETIC


def test_fixtures_validate_against_schema() -> None:
    import json
    from pathlib import Path

    topic_map = {
        "net.info": NetInfo,
        "road.state": RoadState,
        "obs.camera": ObsCamera,
        "obs.weather": ObsWeather,
        "obs.emergency": ObsEmergency,
        "obs.report": ObsReport,
        "context.restriction": ContextRestriction,
        "event.incident": EventIncident,
        "exec.command": ExecCommand,
    }
    fixtures_dir = Path(__file__).resolve().parent.parent.parent / "fixtures" / "b"
    files = sorted(fixtures_dir.glob("*.jsonl"))
    assert len(files) >= 8
    for fp in files:
        lines = [ln for ln in fp.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) >= 1
        for ln in lines:
            raw = json.loads(ln)
            model_cls = topic_map[raw["type"]]
            model_cls.model_validate(raw)


def test_fakes_work() -> None:
    opt = ProposalOption(
        option_id="opt-1",
        actions=[
            Action(
                action_id="a1",
                kind=ActionKind.VMS_TEMPLATE,
                incident_id="inc-1",
                ttl_s=60.0,
            )
        ],
    )
    ev = FakeEvaluator(timeout_options={"opt-timeout"})
    res_ok = asyncio.run(ev.evaluate("pl-1", opt, 600, 5.0))
    assert res_ok.status == "ok"
    res_to = asyncio.run(
        ev.evaluate("pl-1", ProposalOption(option_id="opt-timeout"), 600, 5.0)
    )
    assert res_to.status == "timeout"

    fg = FakeGuard()
    verdicts = fg.check(opt, Snapshot(taken_at_sim=0.0))
    assert verdicts[0].tier == Tier.AUTO
