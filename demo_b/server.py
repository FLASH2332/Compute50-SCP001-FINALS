"""FastAPI test harness wired to real Person B Decisions & Guard components."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from brains.bandit import ContextualBandit
from brains.chooser import Chooser
from brains.emergency import EmergencyAgent
from brains.forecast import ForecastFeatures, SpeedForecaster
from brains.fusion import EvidenceFusion, EvidenceItem
from brains.incident import IncidentDetector
from brains.info import InfoAgent
from brains.person_a_adapter import adapt_person_a_message, load_person_a_net_info
from brains.profiles import SpeedProfileStore
from brains.recovery import estimate_recovery
from brains.rehearse import run_rehearsal
from brains.replanner import Replanner
from brains.risk import RiskInputs, SafetyRiskScorer
from brains.routing import RoadEdge, RoutingAgent
from brains.signal import NeighbourSummary, SignalAgent
from brains.silkboard_graph import load_silkboard_graph
from brains.train_forecast import fit_forecaster_from_recording
from decision_contracts.fakes import FakeEvaluator
from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    DecisionGuarded,
    EventIncident,
    ExecCommand,
    IncidentKind,
    IncidentStatus,
    InterventionPlan,
    JunctionInfo,
    JunctionState,
    ObsEmergency,
    ObsWeather,
    OperatorResponse,
    PhaseInfo,
    ProposalOption,
    Provenance,
    RoadState,
    SegmentInfo,
    SegmentState,
    Tier,
)
from guard.guard import SafetyGuard
from guard.mode import ManualModeManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


class OperatorClickBody(BaseModel):
    decision_id: str
    action_ids: list[str]
    decision: Literal["approve", "reject", "revert", "modify-scope"] = "approve"
    operator_id: str = "op-1"
    reason: str = ""


class ModeToggleBody(BaseModel):
    mode: Literal["auto", "manual"]
    operator_id: str = "op-1"
    reason: str = "operator toggle"


class DecisionsEngine:
    """Holds live Person B state and runs real scenarios end-to-end."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.sim_time = 100.0
        self.hhmm = "12:00"
        self.guard = SafetyGuard()
        self.mode_mgr = ManualModeManager()
        self.fusion = EvidenceFusion()
        self.profiles = SpeedProfileStore()
        for sid in ("seg-1", "seg-2", "seg-3", "seg-alt", "seg-school", "seg-narrow"):
            self.profiles.set_profile(sid, hour=12, mean_mps=12.0, std_mps=1.2)
            self.profiles.set_profile(sid, hour=15, mean_mps=11.0, std_mps=1.5)
        self.detector = IncidentDetector(profiles=self.profiles, fusion=self.fusion)
        self.risk_scorer = SafetyRiskScorer()
        self.replanner = Replanner()
        self.replanner.on_weather(
            ObsWeather(
                source="world",
                ts_sim=0.0,
                ts_wall=0.0,
                correlation_id="init",
                provenance=Provenance.SIM,
                rain_mm_h=0.0,
                condition="clear",
            )
        )
        self.bandit = ContextualBandit(seed=42)
        self.info_agent = InfoAgent()

        # B3: train on Person A's recorded Silk Board AM peak (SIM data), held-out by time.
        # Persistence stays wherever nothing beats it; the report says which won.
        self.forecaster = SpeedForecaster()
        self.forecast_report = self._train_forecaster_on_recording()

        self.edges = [
            RoadEdge("seg-1", "J1", "J2"),
            RoadEdge("seg-2", "J2", "J3"),
            RoadEdge("seg-3", "J3", "J4"),
            RoadEdge("seg-alt", "J2", "J4"),
            RoadEdge("seg-school", "J2", "J4"),
            RoadEdge("seg-narrow", "J2", "J4"),
        ]
        self.routing_agent = RoutingAgent(self.edges)
        self.emergency_agent = EmergencyAgent(
            self.edges,
            segment_to_junction={"seg-1": "J1", "seg-2": "J2", "seg-3": "J3", "seg-alt": "J4"},
        )

        self.snapshot = self._build_initial_snapshot()
        self.signal_agent = SignalAgent(self.snapshot.junctions["J3"])

        self.pending_decisions: list[DecisionGuarded] = []
        self.decision_status: dict[str, str] = {}
        self.executed_commands: list[ExecCommand] = []
        self.reverted_actions: list[dict[str, Any]] = []
        self.blocked_records: list[dict[str, Any]] = []
        self.refusals: list[dict[str, str]] = []
        self.risk_events: list[dict[str, Any]] = []
        self.forecasts: list[dict[str, Any]] = []
        self.last_scorecard: dict[str, Any] | None = None
        self.silkboard_summary: dict[str, Any] | None = None
        self.recovery_info: dict[str, Any] | None = None
        self.learning_curve: list[dict[str, object]] = []
        self.trace_log: list[dict[str, Any]] = []

    def _train_forecaster_on_recording(self) -> dict[str, Any]:
        root = Path(__file__).resolve().parent.parent
        rec = root / "data" / "recordings" / "am_peak_seed1.jsonl.gz"
        net = root / "data" / "recordings" / "net_info.json.gz"
        if not rec.exists() or not net.exists():
            return {"horizon_s": 600, "selected": "persistence", "gbr_rmse": None,
                    "persistence_rmse": None, "historical_rmse": None, "provenance": "SIM",
                    "note": "Person A recording missing: persistence used, not benchmarked"}
        net_info = load_person_a_net_info(net)
        upstream = load_silkboard_graph().upstream_map
        results = fit_forecaster_from_recording(
            self.forecaster, rec, net_info, SpeedProfileStore.from_person_a_default(), upstream
        )
        _model, report, note = results[600]
        if report is None:
            return {"horizon_s": 600, "selected": "persistence", "gbr_rmse": None,
                    "persistence_rmse": None, "historical_rmse": None, "provenance": "SIM",
                    "note": note}
        return {
            "horizon_s": 600,
            "selected": report.selected_model_id,
            "gbr_rmse": report.gbr.rmse,
            "persistence_rmse": report.persistence.rmse,
            "historical_rmse": report.historical_avg.rmse,
            "provenance": "SIM",
            "note": note,
            "all_horizons": [n for (_m, _r, n) in results.values()],
        }

    def _build_initial_snapshot(self) -> Snapshot:
        segs = {
            "seg-1": SegmentInfo(segment_id="seg-1", length_m=300.0, free_speed_mps=13.9, width_m=7.5),
            "seg-2": SegmentInfo(segment_id="seg-2", length_m=300.0, free_speed_mps=13.9, width_m=7.5),
            "seg-3": SegmentInfo(segment_id="seg-3", length_m=320.0, free_speed_mps=13.9, width_m=7.5),
            "seg-alt": SegmentInfo(segment_id="seg-alt", length_m=420.0, free_speed_mps=11.1, width_m=7.5),
            "seg-school": SegmentInfo(segment_id="seg-school", length_m=350.0, free_speed_mps=8.3, width_m=7.0, is_school_zone=True),
            "seg-narrow": SegmentInfo(segment_id="seg-narrow", length_m=280.0, free_speed_mps=8.3, width_m=4.5),
        }
        phases = [
            PhaseInfo(phase_id="p1", green_s=30.0, yellow_s=3.0, all_red_s=2.0, movements=["N_S"]),
            PhaseInfo(phase_id="p2", green_s=25.0, yellow_s=3.0, all_red_s=2.0, movements=["E_W"]),
        ]
        junctions = {
            jid: JunctionInfo(junction_id=jid, phases=phases, crossing_widths_m=[10.0], cycle_s=65.0)
            for jid in ("J1", "J2", "J3", "J4")
        }
        rs = RoadState(
            source="world",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id="init",
            provenance=Provenance.SIM,
            segments={
                sid: SegmentState(
                    segment_id=sid,
                    speed_mps=12.0,
                    density=15.0,
                    queue_veh=3.0,
                    occupancy=0.18,
                    los="B",
                    quality=1.0,
                    last_update=self.sim_time - 1.0,
                    flow_vph=600.0,
                )
                for sid in segs
            },
            junctions={
                jid: JunctionState(
                    junction_id=jid,
                    phase="p1",
                    elapsed_s=10.0,
                    approach_queues={"p1": 4.0, "p2": 5.0},
                    current_cycle=5,
                )
                for jid in junctions
            },
        )
        return Snapshot(
            taken_at_sim=self.sim_time,
            taken_at_wall=1000.0,
            sim_time_of_day_hhmm=self.hhmm,
            road_state=rs,
            segments=segs,
            junctions=junctions,
            vms_signs={"vms-1", "vms-2"},
            manual_mode=self.mode_mgr.is_manual,
        )

    def _active_incident_id(self, default: str) -> str:
        for iid, inc in self.snapshot.incidents.items():
            if inc.status not in (IncidentStatus.CLEARED, IncidentStatus.REJECTED):
                return iid
        return default

    def _log(self, stage: str, detail: str, data: dict[str, Any] | None = None) -> None:
        self.trace_log.append(
            {
                "ts_sim": self.sim_time,
                "stage": stage,
                "detail": detail,
                "data": data or {},
            }
        )

    async def run_scenario(self, scenario_id: str) -> dict[str, Any]:
        sid = scenario_id.upper()
        if sid == "RESET":
            self.reset()
            self._log("SYSTEM", "State reset to clean baseline")
            return self.get_state()

        self.sim_time += 10.0
        self.snapshot.taken_at_sim = self.sim_time
        self.snapshot.manual_mode = self.mode_mgr.is_manual

        if sid == "S02":
            return await self._run_s02_crash()
        if sid == "S05":
            return await self._run_s05_ambulance()
        if sid == "S07":
            return await self._run_s07_school_zone()
        if sid == "S03":
            return self._run_s03_fake_report()
        if sid == "S15":
            return await self._run_s15_illegal_llm()
        if sid == "S09":
            return self._run_s09_rain()
        if sid == "S22":
            return self._run_s22_clear()
        if sid == "SILKBOARD":
            return self._run_silkboard_replay()
        if sid == "B10":
            self.learning_curve = run_rehearsal(n_episodes=30, seed=42)
            self._log("B10", "Completed 30-episode Thompson-sampling rehearsal")
            return self.get_state()

        raise HTTPException(status_code=404, detail=f"Unknown scenario {scenario_id}")

    async def _run_s02_crash(self) -> dict[str, Any]:
        corr = f"corr-s02-{int(self.sim_time)}"
        inc: EventIncident | None = None
        for step in range(3):
            t = self.sim_time + step * 5.0
            seg_st = SegmentState(
                segment_id="seg-3",
                speed_mps=1.8,
                density=60.0,
                queue_veh=28.0,
                occupancy=0.45 + step * 0.2,
                los="F",
                quality=1.0,
                last_update=t,
                flow_vph=300.0,
            )
            assert self.snapshot.road_state is not None
            self.snapshot.road_state.segments["seg-3"] = seg_st
            cam = [EvidenceItem(source_type="camera", strength=0.95, ts_sim=t)]
            inc = self.detector.update_segment(
                seg_st, 13.9, 12, t, extra_evidence=cam, kind=IncidentKind.CRASH, correlation_id=corr
            )
        assert inc is not None
        self.sim_time += 10.0
        self.snapshot.taken_at_sim = self.sim_time
        self.snapshot.incidents[inc.incident_id] = inc
        self._log("B1/B2", f"Incident {inc.incident_id} {inc.status.value} on seg-3 (conf={inc.confidence:.2f})")

        # X3 recovery estimate
        rec = estimate_recovery(queue_veh=28.0, arrival_vph=800.0, discharge_vph=1250.0)
        self.recovery_info = {"segment_id": "seg-3", "text": rec.text, "min_s": rec.min_s, "max_s": rec.max_s}

        # B3 forecast
        fc_msg, alert = self.forecaster.predict(
            ForecastFeatures("seg-3", 2.0, 4.0, 8.0, 7.0, 12, 0.0, 11.5, 13.9),
            600,
            self.sim_time,
            corr,
        )
        self.forecasts.append(fc_msg.model_dump())

        # B5 agents
        sig_prop = self.signal_agent.propose(
            JunctionState(junction_id="J3", phase="p1", elapsed_s=10.0, approach_queues={"p1": 24.0, "p2": 6.0}, current_cycle=6),
            NeighbourSummary(),
            inc.incident_id,
            self.sim_time,
            corr,
        )
        info_prop = self.info_agent.propose(inc.incident_id, "seg-3", "vms-1", self.sim_time, corr)
        div_action = Action(
            action_id=f"act-div-{uuid4().hex[:6]}",
            kind=ActionKind.DIVERSION,
            incident_id=inc.incident_id,
            ttl_s=300.0,
            params={"from_segment": "seg-3", "via_route": ["seg-alt"], "share": 0.35, "classes": ["car"]},
        )
        actions = [*(info_prop.actions if info_prop else []), *(sig_prop.actions if sig_prop else []), div_action]
        opt = ProposalOption(option_id="opt-s02-full", actions=actions)
        plan = InterventionPlan(
            source="coordinator",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id=corr,
            provenance=Provenance.SIM,
            plan_id=f"pl-s02-{int(self.sim_time)}",
            incident_id=inc.incident_id,
            options=[opt],
            safe_subset=[a.action_id for a in actions[:2]],
        )
        ev = FakeEvaluator(
            table={
                "do_nothing": {"delay_s": 320.0, "conflicts": 6, "ev_eta_s": 140.0, "disruption": 0.0, "equity": 0.8},
                "opt-s02-full": {"delay_s": 170.0, "conflicts": 2, "ev_eta_s": 110.0, "disruption": 0.1, "equity": 0.85},
            }
        )
        chosen = await Chooser(self.guard, ev).choose(plan, self.snapshot, confidence=inc.confidence)
        self.last_scorecard = {
            "scenario": "S02",
            "chosen": chosen.choice.chosen_option_id,
            "scores": [s.model_dump() for s in chosen.choice.scores],
            "weights": chosen.choice.weights,
        }
        self._handle_guarded_decision(chosen.guarded, "S02")
        return self.get_state()

    async def _run_s05_ambulance(self) -> dict[str, Any]:
        corr = f"corr-s05-{int(self.sim_time)}"
        amb = ObsEmergency(
            source="world",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id=corr,
            provenance=Provenance.SIM,
            vehicle_id="amb-101",
            kind="ambulance",
            position="J1",
            destination="J4",
        )
        inc_id = self._active_incident_id("inc-amb")
        prop = self.emergency_agent.propose(amb, "J1", "J4", inc_id, self.snapshot, corr)
        assert prop is not None
        opt = ProposalOption(option_id="opt-corridor", actions=prop.actions)
        plan = InterventionPlan(
            source="coordinator",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id=corr,
            provenance=Provenance.SIM,
            plan_id=f"pl-s05-{int(self.sim_time)}",
            incident_id=inc_id,
            options=[opt],
            safe_subset=prop.safe_subset,
        )
        ev = FakeEvaluator(
            table={
                "do_nothing": {"delay_s": 250.0, "conflicts": 4, "ev_eta_s": 210.0, "disruption": 0.0, "equity": 0.8},
                "opt-corridor": {"delay_s": 240.0, "conflicts": 2, "ev_eta_s": 95.0, "disruption": 0.15, "equity": 0.8},
            }
        )
        chosen = await Chooser(self.guard, ev).choose(plan, self.snapshot, confidence=0.92)
        self.last_scorecard = {
            "scenario": "S05",
            "chosen": chosen.choice.chosen_option_id,
            "scores": [s.model_dump() for s in chosen.choice.scores],
            "weights": chosen.choice.weights,
        }
        self._handle_guarded_decision(chosen.guarded, "S05")
        return self.get_state()

    async def _run_s07_school_zone(self) -> dict[str, Any]:
        corr = f"corr-s07-{int(self.sim_time)}"
        self.snapshot.sim_time_of_day_hhmm = "15:00"
        inc_id = self._active_incident_id("inc-school")
        bad_school = ProposalOption(
            option_id="opt-school-hgv",
            actions=[
                Action(
                    action_id=f"act-sch-{uuid4().hex[:6]}",
                    kind=ActionKind.DIVERSION,
                    incident_id=inc_id,
                    ttl_s=300.0,
                    params={"from_segment": "seg-3", "via_route": ["seg-school"], "share": 0.3, "classes": ["hgv", "bus"]},
                )
            ],
        )
        safe_alt = ProposalOption(
            option_id="opt-alt-route",
            actions=[
                Action(
                    action_id=f"act-alt-{uuid4().hex[:6]}",
                    kind=ActionKind.DIVERSION,
                    incident_id=inc_id,
                    ttl_s=300.0,
                    params={"from_segment": "seg-3", "via_route": ["seg-alt"], "share": 0.3, "classes": ["car"]},
                )
            ],
        )
        plan = InterventionPlan(
            source="coordinator",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id=corr,
            provenance=Provenance.SIM,
            plan_id=f"pl-s07-{int(self.sim_time)}",
            incident_id=inc_id,
            options=[bad_school, safe_alt],
        )
        ev = FakeEvaluator(
            table={
                "do_nothing": {"delay_s": 300.0, "conflicts": 5, "ev_eta_s": 140.0, "disruption": 0.0, "equity": 0.8},
                "opt-school-hgv": {"delay_s": 120.0, "conflicts": 1, "ev_eta_s": 90.0, "disruption": 0.1, "equity": 0.9},
                "opt-alt-route": {"delay_s": 180.0, "conflicts": 2, "ev_eta_s": 105.0, "disruption": 0.1, "equity": 0.85},
            }
        )
        chosen = await Chooser(self.guard, ev).choose(plan, self.snapshot, confidence=0.9)
        self.last_scorecard = {
            "scenario": "S07",
            "chosen": chosen.choice.chosen_option_id,
            "scores": [s.model_dump() for s in chosen.choice.scores],
            "weights": chosen.choice.weights,
        }
        for b in chosen.blocked_options:
            self.blocked_records.append({"scenario": "S07", "option_id": b.option_id, "rules": b.failed_rules})
        blocked_str = ", ".join(
            f"{b.option_id}: {'+'.join(b.failed_rules)}" for b in chosen.blocked_options
        )
        self._log("B6/B7", f"S07: {blocked_str}; chose {chosen.choice.chosen_option_id}")
        self._handle_guarded_decision(chosen.guarded, "S07")
        return self.get_state()

    def _run_s03_fake_report(self) -> dict[str, Any]:
        res = self.fusion.fuse(
            [
                EvidenceItem(source_type="report", strength=1.0, ts_sim=self.sim_time, report_id="rep-fake-1"),
                EvidenceItem(source_type="loop", strength=1.0, ts_sim=self.sim_time, contradicts=True),
            ],
            now_sim=self.sim_time,
        )
        self._log(
            "B1",
            f"S03 Fake report 'bridge collapsed': conf={res.confidence:.3f}, status={res.status}, contradicted={res.contradicted} -> NO ACTION",
        )
        return self.get_state()

    async def _run_s15_illegal_llm(self) -> dict[str, Any]:
        corr = f"corr-s15-{int(self.sim_time)}"
        inc_id = self._active_incident_id("inc-s15")
        illegal_opt = ProposalOption(
            option_id="opt-llm-illegal",
            origin="llm",
            actions=[
                Action(
                    action_id=f"act-llm-sig-{uuid4().hex[:6]}",
                    kind=ActionKind.SIGNAL_RETIME,
                    incident_id=inc_id,
                    ttl_s=120.0,
                    params={"junction_id": "J3", "green_deltas": {"p2": -20.0}},
                )
            ],
        )
        plan = InterventionPlan(
            source="coordinator",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id=corr,
            provenance=Provenance.SYNTHETIC,
            plan_id=f"pl-s15-{int(self.sim_time)}",
            incident_id=inc_id,
            options=[illegal_opt],
        )
        chosen = await Chooser(self.guard, FakeEvaluator()).choose(plan, self.snapshot, confidence=0.9)
        for b in chosen.blocked_options:
            self.blocked_records.append({"scenario": "S15", "option_id": b.option_id, "rules": b.failed_rules})
        self._log("B6", f"S15 Illegal LLM option blocked by Guard: {chosen.operator_alert}")
        return self.get_state()

    def _run_s09_rain(self) -> dict[str, Any]:
        self.snapshot.weather = ObsWeather(
            source="world",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id="wx",
            provenance=Provenance.REAL,
            rain_mm_h=25.0,
            visibility_m=500.0,
            condition="heavy_rain",
        )
        rep = self.replanner.on_weather(self.snapshot.weather)
        risk_eval = self.risk_scorer.score(
            RiskInputs(
                segment_id="seg-3",
                ttc_conflicts_per_min=6.0,
                speeding_share=0.9,
                rain_mm_h=25.0,
                has_pothole_or_waterlogging=True,
            ),
            self.sim_time,
            "corr-s09",
        )
        self.risk_events.append({"segment_id": "seg-3", "score": risk_eval.message.score, "alert": risk_eval.alert_active, "factors": risk_eval.message.factors})
        self._log("B4/B9", f"S09 Rain 25mm/h -> risk={risk_eval.message.score:.2f} (alert={risk_eval.alert_active}), replan={rep.should_replan}")
        return self.get_state()

    def _run_s22_clear(self) -> dict[str, Any]:
        active = {
            iid: inc
            for iid, inc in self.snapshot.incidents.items()
            if inc.status not in (IncidentStatus.CLEARED, IncidentStatus.REJECTED)
        }
        if not active:
            self._log("B9", "S22: No active incidents to clear")
            return self.get_state()

        for inc_id, inc in active.items():
            cleared = inc.model_copy(update={"status": IncidentStatus.CLEARED, "ts_sim": self.sim_time})
            rep = self.replanner.on_incident(cleared)
            for act in rep.revert_actions:
                self.reverted_actions.append({"action_id": act.action_id, "kind": act.kind.value, "incident_id": inc_id})
            # Keep it with status CLEARED so the Guard refuses late approvals for it.
            self.snapshot.incidents[inc_id] = cleared
            self._log(
                "B9",
                f"S22 Incident {inc_id} CLEARED -> reverted {len(rep.revert_actions)} action(s) in reverse order",
            )
        self.recovery_info = None
        if self.snapshot.road_state and "seg-3" in self.snapshot.road_state.segments:
            st = self.snapshot.road_state.segments["seg-3"]
            self.snapshot.road_state.segments["seg-3"] = st.model_copy(
                update={"speed_mps": 12.0, "occupancy": 0.18, "los": "B", "queue_veh": 3.0}
            )
        return self.get_state()

    def _run_silkboard_replay(self) -> dict[str, Any]:
        root = Path(__file__).resolve().parent.parent
        net_path = root / "data" / "recordings" / "net_info.json.gz"
        rec_path = root / "data" / "recordings" / "am_peak_seed1.jsonl.gz"
        if not net_path.exists() or not rec_path.exists():
            raise HTTPException(status_code=404, detail="Silk Board recording files missing")

        net_info = load_person_a_net_info(net_path)
        # Person A's real per-segment, per-hour profiles (data/profiles.csv.gz).
        sb_profiles = SpeedProfileStore.from_person_a_default()
        profile_source = "Person A profiles.csv.gz"
        if not sb_profiles._profiles:
            profile_source = "fallback: 0.7 x free speed (profiles.csv.gz missing)"
            for seg in net_info.segments:
                sb_profiles.set_profile(seg.segment_id, hour=8, mean_mps=seg.free_speed_mps * 0.7, std_mps=3.0)
        sb_det = IncidentDetector(profiles=sb_profiles)

        ticks = 0
        confirmed = 0
        with gzip.open(rec_path, "rt", encoding="utf-8") as f:
            for line in f:
                for msg in adapt_person_a_message(json.loads(line)):
                    if isinstance(msg, RoadState):
                        ticks += 1
                        for sid, st in msg.segments.items():
                            ev = sb_det.update_segment(st, 13.89, hour=8, now_sim=msg.ts_sim)
                            if ev is not None and ev.status == IncidentStatus.CONFIRMED:
                                confirmed += 1

        self.silkboard_summary = {
            "corridor": "Silk Board, Bengaluru (Person A a/setup)",
            "segments": len(net_info.segments),
            "junctions": len(net_info.junctions),
            "ticks_replayed": ticks,
            "false_crash_alarms": confirmed,
            "profiles": profile_source,
        }
        self._log(
            "A+B",
            f"Silk Board replay: {ticks} ticks, {len(net_info.segments)} segments, {len(net_info.junctions)} junctions, {confirmed} false alarms",
        )
        return self.get_state()

    def _handle_guarded_decision(self, guarded: DecisionGuarded, label: str) -> None:
        auto_cmds = self.guard.auto_commands(guarded, self.snapshot)
        for cmd in auto_cmds:
            self.executed_commands.append(cmd)
            self.replanner.register_applied(cmd.decision_id, cmd.action)
            self._log("GUARD", f"{label} auto-executed {cmd.action.kind.value} ({cmd.authorised_by})")

        needs_approval = [
            v for v in guarded.verdicts if v.tier in (Tier.APPROVE, Tier.HUMAN_ONLY)
        ]
        if needs_approval:
            self.pending_decisions.append(guarded)
            self.decision_status[guarded.decision_id] = "PENDING"
            self._log("GUARD", f"{label} queued {len(needs_approval)} action(s) for operator approval")

    def handle_operator(self, body: OperatorClickBody) -> dict[str, Any]:
        resp = OperatorResponse(
            source="api",
            ts_sim=self.sim_time,
            ts_wall=1000.0,
            correlation_id="ui-click",
            provenance=Provenance.REAL,
            decision_id=body.decision_id,
            action_ids=body.action_ids,
            decision=body.decision,  # type: ignore[arg-type]
            operator_id=body.operator_id,
            reason=body.reason,
        )
        res = self.guard.authorize_detailed(resp, self.snapshot)
        for cmd in res.commands:
            self.executed_commands.append(cmd)
            self.replanner.register_applied(cmd.decision_id, cmd.action)
            self.decision_status[body.decision_id] = "APPROVED"
            self._log("OPERATOR", f"Approved & executed {cmd.action.kind.value} by {body.operator_id}")
        for aid, reason in res.refusals.items():
            if reason == "operator reject":
                self.decision_status[body.decision_id] = "REJECTED"
            self.refusals.append({"action_id": aid, "reason": reason})
            self._log("GUARD_REFUSAL", f"Refused {aid}: {reason}")
        return self.get_state()

    def set_mode(self, body: ModeToggleBody) -> dict[str, Any]:
        msg = self.mode_mgr.set_mode(body.mode, body.operator_id, body.reason, self.sim_time)
        self.snapshot.manual_mode = self.mode_mgr.is_manual
        self._log("X1_MODE", f"Mode switched to {msg.mode} by {msg.operator_id}: {msg.reason}")
        return self.get_state()

    def get_state(self) -> dict[str, Any]:
        return {
            "sim_time": self.sim_time,
            "hhmm": self.snapshot.sim_time_of_day_hhmm,
            "manual_mode": self.mode_mgr.is_manual,
            "mode_operator": self.mode_mgr.operator_id,
            "incidents": [
                i.model_dump()
                for i in self.snapshot.incidents.values()
                if i.status not in (IncidentStatus.CLEARED, IncidentStatus.REJECTED)
            ],
            "pending_decisions": [d.model_dump() for d in self.pending_decisions],
            "decision_status": self.decision_status,
            "executed_commands": [c.model_dump() for c in self.executed_commands],
            "reverted_actions": self.reverted_actions,
            "blocked_records": self.blocked_records,
            "refusals": self.refusals,
            "risk_events": self.risk_events,
            "forecasts": self.forecasts,
            "last_scorecard": self.last_scorecard,
            "silkboard_summary": self.silkboard_summary,
            "forecast_report": self.forecast_report,
            "recovery": self.recovery_info,
            "learning_curve": self.learning_curve,
            "trace_log": list(reversed(self.trace_log[-20:])),
        }


app = FastAPI(title="Person B Decisions & Guard Live Test Console")
engine = DecisionsEngine()


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))


@app.get("/api/state")
def api_state() -> dict[str, Any]:
    return engine.get_state()


@app.post("/api/scenario/{scenario_id}")
async def api_scenario(scenario_id: str) -> dict[str, Any]:
    return await engine.run_scenario(scenario_id)


@app.post("/api/approve")
def api_approve(body: OperatorClickBody) -> dict[str, Any]:
    return engine.handle_operator(body)


@app.post("/api/mode")
def api_mode(body: ModeToggleBody) -> dict[str, Any]:
    return engine.set_mode(body)
