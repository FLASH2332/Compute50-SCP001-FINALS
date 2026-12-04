"""Tests for the six audit gaps: agents on incidents, forecast output, real training,
bandit learning, honest provenance, and timeout escalation."""

from __future__ import annotations

import asyncio
import gzip
import json
from pathlib import Path

from decision_contracts.fakes import FakeEvaluator
from decision_contracts.messages import (
    Action,
    ActionKind,
    DecisionChoice,
    EventIncident,
    IncidentKind,
    IncidentStatus,
    InterventionPlan,
    OutcomeMeasure,
    ProposalOption,
    Provenance,
)
from brains.bandit import ContextualBandit
from brains.person_a_adapter import adapt_person_a_message, load_person_a_net_info
from brains.pipeline import DecisionPipeline
from guard.guard import SafetyGuard, TimeoutResult

from test_agents_and_chooser import _snap_with_network  # sibling module
from test_guard import _base_snapshot  # sibling module

ROOT = Path(__file__).resolve().parent.parent.parent
REC = ROOT / "data" / "recordings" / "am_peak_seed1.jsonl.gz"
NET = ROOT / "data" / "recordings" / "net_info.json.gz"


def _silk_board_pipe(ticks: int) -> tuple[DecisionPipeline, list]:
    pipe = DecisionPipeline.for_silk_board(
        FakeEvaluator(), load_person_a_net_info(NET), load_person_a_profiles=False
    )
    forecasts, seen = [], 0  # `ticks` counts road.state lines only (the file mixes topics)
    with gzip.open(REC, "rt", encoding="utf-8") as f:
        for line in f:
            raw = json.loads(line)
            if (raw.get("topic") or raw.get("type")) == "road.state":
                if seen >= ticks:
                    break
                seen += 1
            for msg in adapt_person_a_message(raw):
                forecasts += pipe.process_message(msg).forecasts
    return pipe, forecasts


def _confirmed(seg: str, ts: float) -> EventIncident:
    return EventIncident(
        source="incident", ts_sim=ts, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM,
        incident_id="inc-gap", kind=IncidentKind.CRASH, segment_id=seg,
        status=IncidentStatus.CONFIRMED, confidence=0.9,
    )


# --- Gap 1: B5 agents are called when an incident is CONFIRMED ---


def test_confirmed_incident_on_silk_board_gets_info_and_routing_proposals() -> None:
    pipe, _ = _silk_board_pipe(ticks=5)
    snap = pipe.context.snapshot()
    inc = _confirmed("150510724#4", snap.taken_at_sim)
    pipe.context.ingest(inc)
    props = pipe.propose_for_incident(inc, pipe.context.snapshot())
    sources = {p.source for p in props}
    assert {"info", "routing"} <= sources
    assert all(a.incident_id == "inc-gap" for p in props for a in p.actions)
    assert pipe.last_agent_health == []


def test_failing_agent_is_reported_degraded_and_others_still_propose() -> None:
    pipe, _ = _silk_board_pipe(ticks=5)

    def boom(*_a, **_k):
        raise RuntimeError("info down")

    pipe.info_agent.propose = boom  # type: ignore[method-assign]
    snap = pipe.context.snapshot()
    inc = _confirmed("150510724#4", snap.taken_at_sim)
    props = pipe.propose_for_incident(inc, snap)
    assert "routing" in {p.source for p in props}
    assert [(h.module, h.status) for h in pipe.last_agent_health] == [("info", "degraded")]


# --- Gap 2: predict.forecast is output every 60 s for 300/600/900 s ---


def test_forecasts_emitted_every_60s_for_three_horizons() -> None:
    _, forecasts = _silk_board_pipe(ticks=25)  # 25 road.state ticks x 5 s: 30605..30725
    assert {f.horizon_s for f in forecasts} == {300, 600, 900}
    seg = forecasts[0].segment_id
    times = sorted({f.ts_sim for f in forecasts if f.segment_id == seg and f.horizon_s == 600})
    assert len(times) == 3
    assert all(b - a >= 60.0 for a, b in zip(times, times[1:]))


# --- Gap 3: forecaster trained on the real recording, honest benchmark ---


def test_forecaster_trains_on_person_a_recording_and_reports_benchmark() -> None:
    pipe = DecisionPipeline(evaluator=FakeEvaluator(), load_person_a_profiles=True)
    from brains.silkboard_graph import load_silkboard_graph

    pipe.upstream_map = load_silkboard_graph().upstream_map
    results = pipe.train_forecaster(REC, load_person_a_net_info(NET))
    _model, report, note = results[300]
    assert report is not None
    assert report.gbr.rmse < report.persistence.rmse  # GBR beats persistence at 5 min
    assert "rmse" in note.lower()
    assert pipe.forecaster._model_ids[300].endswith("-sim-h300")


# --- Gap 4: the bandit learns from outcome.measure ---


def _vms_plan(plan_id: str) -> InterventionPlan:
    opt = ProposalOption(
        option_id="opt-1",
        actions=[Action(action_id=f"{plan_id}-a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0,
                        params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})],
    )
    return InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="c1",
                            provenance=Provenance.SIM, plan_id=plan_id, incident_id="inc-1", options=[opt])


_TABLE = {
    "do_nothing": {"delay_s": 300.0, "conflicts": 6, "ev_eta_s": 140.0, "disruption": 0.0, "equity": 0.8},
    "opt-1": {"delay_s": 150.0, "conflicts": 2, "ev_eta_s": 100.0, "disruption": 0.1, "equity": 0.85},
}


def _outcome(decision_id: str, verdict: str, confounded: bool = False) -> OutcomeMeasure:
    return OutcomeMeasure(source="world", ts_sim=500.0, ts_wall=1.0, correlation_id="c",
                          provenance=Provenance.SIM, decision_id=decision_id, verdict=verdict,  # type: ignore[arg-type]
                          confounded=confounded)


def test_bandit_updates_from_outcome_of_chosen_option() -> None:
    bandit = ContextualBandit(seed=1)
    pipe = DecisionPipeline(evaluator=FakeEvaluator(table=_TABLE), bandit=bandit, load_person_a_profiles=False)
    snap = _snap_with_network()
    pipe.context.snapshot = lambda now_sim=None: snap  # type: ignore[method-assign]

    res, _ = asyncio.run(pipe.choose_and_guard(_vms_plan("pl-1")))
    assert res.choice.chosen_option_id == "opt-1"
    assert res.bandit_arm == "VMS_TEMPLATE"  # stable across plans, not the per-plan option id

    pipe.process_message(_outcome(res.guarded.decision_id, "better"))
    arm = bandit._arms[res.bandit_context][res.bandit_arm]
    assert pipe.bandit_updates == 1 and arm.alpha == 2.0 and arm.beta == 1.0

    res2, _ = asyncio.run(pipe.choose_and_guard(_vms_plan("pl-2")))
    pipe.process_message(_outcome(res2.guarded.decision_id, "worse", confounded=True))
    assert pipe.bandit_updates == 1  # confounded outcomes never teach the bandit


# --- Gap 5: FakeEvaluator-based decisions are SYNTHETIC, not SIM ---


def test_fake_evaluator_decision_is_labelled_synthetic() -> None:
    pipe = DecisionPipeline(evaluator=FakeEvaluator(table=_TABLE), load_person_a_profiles=False)
    snap = _snap_with_network()
    pipe.context.snapshot = lambda now_sim=None: snap  # type: ignore[method-assign]
    res, cmds = asyncio.run(pipe.choose_and_guard(_vms_plan("pl-1")))
    assert res.choice.provenance == Provenance.SYNTHETIC
    assert res.guarded.provenance == Provenance.SYNTHETIC
    assert cmds and all(c.provenance == Provenance.SYNTHETIC for c in cmds)


# --- Gap 6: an approval timeout says whether a human must be told ---


def _corridor_decision(g: SafetyGuard, snap, confidence: float = 0.9):
    c_safe = Action(action_id="a1", kind=ActionKind.GREEN_CORRIDOR, incident_id="inc-1", ttl_s=120.0,
                    params={"vehicle_id": "amb-1", "junction_ids": ["J1", "J2"], "max_hold_s": 25.0})
    div = Action(action_id="a2", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0,
                 params={"from_segment": "seg-main", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]})
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1",
                            provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", safe_subset=["a1"],
                            options=[ProposalOption(option_id="opt-1", actions=[c_safe, div])])
    choice = DecisionChoice(source="chooser", ts_sim=100.0, ts_wall=1000.0, correlation_id="corr-1",
                            provenance=Provenance.SIM, plan_id="pl-1", chosen_option_id="opt-1", confidence=confidence)
    return g.review(choice, plan, snap)


def test_timeout_runs_safe_subset_and_still_escalates() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    res = g.timeout_detailed(_corridor_decision(g, snap).decision_id, snap)
    assert [c.action.action_id for c in res.commands] == ["a1"]
    assert res.escalate is True and "rest needs operator" in res.reason


def test_timeout_low_confidence_escalates_with_reason() -> None:
    g = SafetyGuard()
    snap = _base_snapshot()
    res = g.timeout_detailed(_corridor_decision(g, snap, confidence=0.4).decision_id, snap)
    assert res.commands == [] and res.escalate is True and "low confidence" in res.reason


def test_timeout_in_manual_mode_escalates() -> None:
    g = SafetyGuard()
    dec = _corridor_decision(g, _base_snapshot())
    res = g.timeout_detailed(dec.decision_id, _base_snapshot(manual_mode=True))
    assert res.commands == [] and res.escalate is True and "manual" in res.reason


def test_pipeline_timeout_returns_escalation_result() -> None:
    pipe = DecisionPipeline(evaluator=FakeEvaluator(), load_person_a_profiles=False)
    res = pipe.handle_timeout("dec-unknown", now_sim=100.0)
    assert isinstance(res, TimeoutResult) and res.escalate is True and res.commands == []
