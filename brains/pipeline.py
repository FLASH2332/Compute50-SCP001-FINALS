"""End-to-end Person B DecisionsPipeline wiring all B1-B12 & X1/X3 components."""

from __future__ import annotations

from dataclasses import dataclass, field

from contracts.interfaces import Evaluator, Snapshot
from contracts.messages import (
    ContextRestriction,
    Envelope,
    EventIncident,
    ExecCommand,
    ExecResult,
    InterventionPlan,
    InterventionProposal,
    NetInfo,
    ObsCamera,
    ObsEmergency,
    ObsParsedReport,
    ObsWeather,
    OperatorResponse,
    OutcomeMeasure,
    RiskScore,
    RoadState,
    SafetyConflicts,
    SystemMode,
    TwinKpi,
)
from guard.guard import AuthorizationResult, SafetyGuard
from guard.mode import ManualModeManager
from brains.bandit import ContextualBandit
from brains.chooser import ChooseResult, Chooser
from brains.config import PolicyConfig, load_policy_config
from brains.context import WorldContext
from brains.emergency import EmergencyAgent
from brains.forecast import ForecastFeatures, JamAlert, SpeedForecaster
from brains.fusion import EvidenceItem
from brains.incident import IncidentDetector
from brains.info import InfoAgent
from brains.profiles import SpeedProfileStore
from brains.replanner import ReplanDecision, Replanner
from brains.risk import RiskInputs, SafetyRiskScorer
from brains.routing import RoadEdge, RoutingAgent
from brains.signal import SignalAgent


@dataclass
class TickOutputs:
    incidents: list[EventIncident] = field(default_factory=list)
    risks: list[RiskScore] = field(default_factory=list)
    risk_alerts: list[str] = field(default_factory=list)
    jam_alerts: list[JamAlert] = field(default_factory=list)
    proposals: list[InterventionProposal] = field(default_factory=list)
    replan: ReplanDecision | None = None
    decisions: list[ChooseResult] = field(default_factory=list)
    auto_commands: list[ExecCommand] = field(default_factory=list)


class DecisionPipeline:
    """Unified Person B brain orchestrator consuming world/report messages and emitting guarded commands."""

    def __init__(
        self,
        evaluator: Evaluator,
        edges: list[RoadEdge] | None = None,
        upstream_map: dict[str, list[str]] | None = None,
        segment_to_junction: dict[str, str] | None = None,
        config: PolicyConfig | None = None,
        guard: SafetyGuard | None = None,
        mode_mgr: ManualModeManager | None = None,
        bandit: ContextualBandit | None = None,
        profiles: SpeedProfileStore | None = None,
        load_person_a_profiles: bool = True,
    ) -> None:
        self.cfg = config or load_policy_config()
        self.context = WorldContext()
        # Normal speeds per (segment, hour) from Person A's data/profiles.csv.gz. Without them
        # the detector falls back to a free-speed ratio and raises false incidents at peak.
        if profiles is not None:
            self.profiles = profiles
        elif load_person_a_profiles:
            self.profiles = SpeedProfileStore.from_person_a_default()
        else:
            self.profiles = SpeedProfileStore()
        self.detector = IncidentDetector(
            profiles=self.profiles,
            config=self.cfg,
            upstream_map=upstream_map or {},
        )
        self.forecaster = SpeedForecaster()
        self.risk_scorer = SafetyRiskScorer(self.cfg)
        self.guard = guard or SafetyGuard()
        self.mode_mgr = mode_mgr or ManualModeManager()
        self.bandit = bandit or ContextualBandit(seed=42)
        self.chooser = Chooser(
            guard=self.guard,
            evaluator=evaluator,
            config=self.cfg,
            bandit=self.bandit,
        )
        self.replanner = Replanner(self.cfg)
        self.info_agent = InfoAgent()
        self.edges = edges or []
        self.routing_agent = RoutingAgent(self.edges)
        self.emergency_agent = EmergencyAgent(
            self.edges, segment_to_junction=segment_to_junction or {}
        )
        self.signal_agents: dict[str, SignalAgent] = {}

        # Latest sensor caches per segment (with timestamps so stale sources get weight 0)
        self._latest_cameras: dict[str, ObsCamera] = {}
        self._latest_reports: dict[str, list[ObsParsedReport]] = {}
        self._latest_conflicts: dict[str, SafetyConflicts] = {}
        self._speed_history: dict[str, list[float]] = {}
        self._active_route_segments: set[str] = set()
        self.latest_twin_kpi: TwinKpi | None = None

    def process_message(self, msg: Envelope) -> TickOutputs:
        """Ingest one typed message and return all reactive Person B outputs."""
        out = TickOutputs()
        if getattr(msg, "type", "") == "eval.result" and str(getattr(msg, "plan_id", "")).startswith("whatif-"):
            return out
        if not self.context.ingest(msg):
            return out

        if isinstance(msg, NetInfo):
            for j in msg.junctions:
                self.signal_agents[j.junction_id] = SignalAgent(j)
            return out

        if isinstance(msg, ObsCamera):
            self._latest_cameras[msg.segment_id] = msg
            return out

        if isinstance(msg, ObsParsedReport):
            if msg.segment_id:
                self._latest_reports.setdefault(msg.segment_id, []).append(msg)
            return out

        if isinstance(msg, SafetyConflicts):
            self._latest_conflicts[msg.segment_id] = msg
            snap = self.context.snapshot(now_sim=msg.ts_sim)
            risk_eval = self._evaluate_risk(msg.segment_id, snap, msg.correlation_id)
            out.risks.append(risk_eval.message)
            if risk_eval.alert_active:
                out.risk_alerts.append(msg.segment_id)
            return out

        if isinstance(msg, ObsWeather):
            rep = self.replanner.on_weather(msg)
            if rep.should_replan:
                out.replan = rep
            return out

        if isinstance(msg, ContextRestriction):
            rep = self.replanner.on_restriction(msg, self._active_route_segments)
            if rep.should_replan:
                out.replan = rep
            return out

        if isinstance(msg, ObsEmergency):
            rep = self.replanner.on_emergency(msg)
            if rep.should_replan:
                out.replan = rep
            return out

        if isinstance(msg, ExecResult):
            rep = self.replanner.on_exec_result(msg)
            if rep.should_replan:
                out.replan = rep
            return out

        if isinstance(msg, OutcomeMeasure):
            rep = self.replanner.on_outcome(msg, msg.ts_sim)
            if rep.should_replan or rep.revert_actions or rep.escalate:
                out.replan = rep
            return out

        if isinstance(msg, TwinKpi):
            self.latest_twin_kpi = msg
            return out

        if isinstance(msg, SystemMode):
            self.mode_mgr.set_mode(msg.mode, msg.operator_id, msg.reason, msg.ts_sim)
            return out

        if isinstance(msg, RoadState):
            snap = self.context.snapshot(now_sim=msg.ts_sim)
            hour = int(snap.sim_time_of_day_hhmm.split(":")[0])
            for sid, seg_st in msg.segments.items():
                # Skip stale RoadState entries (> 15 sim s old)
                if (msg.ts_sim - seg_st.last_update) > self.cfg.stale_after_sim_s:
                    continue
                seg_info = snap.segments.get(sid)
                free = seg_info.free_speed_mps if seg_info else 13.9
                hist = self._speed_history.setdefault(sid, [])
                hist.append(seg_st.speed_mps)
                if len(hist) > 10:
                    hist.pop(0)

                # Forecast & 2-step early jam check (B3)
                prof = self.profiles.get(sid, hour)
                feat = ForecastFeatures(
                    segment_id=sid,
                    current_speed=seg_st.speed_mps,
                    lag1_speed=hist[-2] if len(hist) >= 2 else None,
                    lag2_speed=hist[-3] if len(hist) >= 3 else None,
                    neighbour_speed=seg_st.speed_mps,
                    hour=hour,
                    rain_mm_h=snap.weather.rain_mm_h if snap.weather else 0.0,
                    hist_avg_speed=prof.mean_mps if prof else free * 0.8,
                    free_speed_mps=free,
                )
                _, jam_alert = self.forecaster.predict(
                    feat, 600, msg.ts_sim, msg.correlation_id
                )
                if jam_alert is not None:
                    out.jam_alerts.append(jam_alert)

                # Collect fresh multi-source evidence for fusion (B1)
                extra_ev: list[EvidenceItem] = []
                stopped_cnt = 0
                cam = self._latest_cameras.get(sid)
                if cam and (msg.ts_sim - cam.ts_sim) <= self.cfg.stale_after_sim_s:
                    stopped_cnt = cam.stopped_vehicles
                    cam_strength = cam.detector_confidence if cam.mean_speed < free * 0.4 else 0.0
                    if cam_strength > 0:
                        extra_ev.append(
                            EvidenceItem(
                                source_type="camera",
                                strength=cam_strength,
                                ts_sim=cam.ts_sim,
                            )
                        )
                for rep_msg in self._latest_reports.get(sid, []):
                    extra_ev.append(
                        EvidenceItem(
                            source_type="report",
                            strength=rep_msg.severity * rep_msg.parse_confidence,
                            ts_sim=rep_msg.ts_sim,
                            report_id=rep_msg.report_id,
                            duplicate_of=rep_msg.duplicate_of,
                        )
                    )
                active_rkinds = {
                    r.kind
                    for r in snap.restrictions
                    if r.segment_id == sid and r.from_ts <= msg.ts_sim <= r.to_ts
                }
                sc = self._latest_conflicts.get(sid)
                ttc_cnt = sc.conflict_count if sc else 0

                inc_ev = self.detector.update_segment(
                    seg_st,
                    free,
                    hour=hour,
                    now_sim=msg.ts_sim,
                    extra_evidence=extra_ev,
                    correlation_id=msg.correlation_id,
                    restriction_kinds=active_rkinds,
                    stopped_vehicles=stopped_cnt,
                    ttc_conflicts=ttc_cnt,
                )
                if inc_ev is not None:
                    self.context.ingest(inc_ev)
                    out.incidents.append(inc_ev)
                    rep_inc = self.replanner.on_incident(inc_ev)
                    if rep_inc.should_replan or rep_inc.revert_actions:
                        out.replan = rep_inc

            return out

        return out

    def _evaluate_risk(
        self, segment_id: str, snap: Snapshot, correlation_id: str
    ):
        seg_info = snap.segments.get(segment_id)
        sc = self._latest_conflicts.get(segment_id)
        active_haz = any(
            r.segment_id == segment_id
            and r.kind in ("pothole", "waterlogging")
            and r.from_ts <= snap.taken_at_sim <= r.to_ts
            for r in snap.restrictions
        )
        hour = int(snap.sim_time_of_day_hhmm.split(":")[0])
        in_school = any(
            s <= snap.sim_time_of_day_hhmm <= e for s, e in self.guard.cfg.school_windows
        )
        return self.risk_scorer.score(
            RiskInputs(
                segment_id=segment_id,
                ttc_conflicts_per_min=(sc.conflict_count * 2.0) if sc else 0.0,
                rain_mm_h=snap.weather.rain_mm_h if snap.weather else 0.0,
                in_school_window=in_school,
                is_school_zone=seg_info.is_school_zone if seg_info else False,
                past_crashes=seg_info.blackspot_count if seg_info else 0,
                exposure_years=2.0,
                lit=seg_info.lit if seg_info else True,
                is_night=(hour >= 19 or hour < 6),
                has_pothole_or_waterlogging=active_haz,
            ),
            snap.taken_at_sim,
            correlation_id,
        )

    async def choose_and_guard(
        self,
        plan: InterventionPlan,
        confidence: float = 1.0,
    ) -> tuple[ChooseResult, list[ExecCommand]]:
        """Run Chooser + SafetyGuard + auto_commands on the current snapshot."""
        snap = self.context.snapshot()
        res = await self.chooser.choose(plan, snap, confidence=confidence)
        cmds = self.guard.auto_commands(res.guarded, snap)
        self._track_commands(cmds)
        return res, cmds

    def authorize_operator(self, response: OperatorResponse) -> AuthorizationResult:
        snap = self.context.snapshot(now_sim=response.ts_sim)
        res = self.guard.authorize_detailed(response, snap)
        self._track_commands(res.commands)
        return res

    def handle_timeout(self, decision_id: str, now_sim: float) -> list[ExecCommand]:
        """Approval timed out: run only the Guard's eligible safe_subset fallbacks."""
        snap = self.context.snapshot(now_sim=now_sim)
        cmds = self.guard.handle_timeout(decision_id, snap)
        self._track_commands(cmds)
        return cmds

    def _track_commands(self, cmds: list[ExecCommand]) -> None:
        """Record issued commands so revert, replan and active-action tracking see them all."""
        for cmd in cmds:
            self.context.ingest(cmd)  # pending until exec.result "applied" arrives
            self.replanner.register_applied(cmd.decision_id, cmd.action)
            via = cmd.action.params.get("via_route")
            if isinstance(via, list):
                self._active_route_segments.update(str(s) for s in via)

    def process_outcome(self, outcome: OutcomeMeasure) -> ReplanDecision:
        """Feed outcome.measure to the Replanner (auto-revert every action of a worse decision)."""
        return self.process_message(outcome).replan or ReplanDecision(should_replan=False)
