"""End-to-end Person B DecisionsPipeline wiring all B1-B12 & X1/X3 components."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from uuid import uuid4

from decision_contracts.interfaces import Evaluator, Snapshot
from decision_contracts.messages import (
    ContextRestriction,
    Envelope,
    EventIncident,
    ExecCommand,
    IncidentStatus,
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
    PredictForecast,
    Provenance,
    RiskScore,
    RoadState,
    SafetyConflicts,
    SystemHealth,
    SystemMode,
    TwinKpi,
)
from guard.guard import AuthorizationResult, SafetyGuard, TimeoutResult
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
from brains.signal import NeighbourSummary, SignalAgent
from brains.train_forecast import fit_forecaster_from_recording, neighbour_speed


@dataclass
class TickOutputs:
    incidents: list[EventIncident] = field(default_factory=list)
    risks: list[RiskScore] = field(default_factory=list)
    risk_alerts: list[str] = field(default_factory=list)
    jam_alerts: list[JamAlert] = field(default_factory=list)
    forecasts: list[PredictForecast] = field(default_factory=list)
    proposals: list[InterventionProposal] = field(default_factory=list)
    health: list[SystemHealth] = field(default_factory=list)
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
        # decision_id -> (bandit context, arm) so outcome.measure can update the bandit.
        self._bandit_arms: dict[str, tuple[str, str]] = {}
        self.bandit_updates = 0
        self.chooser = Chooser(
            guard=self.guard,
            evaluator=evaluator,
            config=self.cfg,
            bandit=self.bandit,
        )
        self.replanner = Replanner(self.cfg)
        self.info_agent = InfoAgent()
        self.edges = edges or []
        self.edge_by_id: dict[str, RoadEdge] = {e.segment_id: e for e in self.edges}
        self.upstream_map = upstream_map or {}
        self.segment_to_junction = segment_to_junction or {}
        self.routing_agent = RoutingAgent(self.edges)
        self.emergency_agent = EmergencyAgent(
            self.edges, segment_to_junction=self.segment_to_junction
        )
        self.signal_agents: dict[str, SignalAgent] = {}

        # Latest sensor caches per segment (with timestamps so stale sources get weight 0)
        self._latest_cameras: dict[str, ObsCamera] = {}
        self._latest_reports: dict[str, list[ObsParsedReport]] = {}
        self._latest_conflicts: dict[str, SafetyConflicts] = {}
        self._speed_history: dict[str, list[float]] = {}
        self._active_route_segments: set[str] = set()
        self.latest_twin_kpi: TwinKpi | None = None
        # B3 output: one predict.forecast per segment and horizon every `forecast_every_s`
        self.forecast_every_s = 60.0
        self.forecast_horizons: tuple[int, ...] = (300, 600, 900)
        self._last_forecast_at: dict[str, float] = {}
        self._forecast_speeds: dict[str, float] = {}  # latest 600 s forecast, used by routing
        # B5: incidents that already got their proposals (once per CONFIRMED incident)
        self._proposed_incidents: set[str] = set()
        self.last_agent_health: list[SystemHealth] = []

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
                snap = self.context.snapshot(now_sim=msg.ts_sim)
                prop = self._safe_agent_call(
                    "emergency", out, msg.ts_sim, self._propose_corridor, msg, snap
                )
                if prop is not None:
                    out.proposals.append(prop)
            return out

        if isinstance(msg, ExecResult):
            rep = self.replanner.on_exec_result(msg)
            if rep.should_replan:
                out.replan = rep
            return out

        if isinstance(msg, OutcomeMeasure):
            arm = self._bandit_arms.get(msg.decision_id)
            if arm is not None and self.bandit.update(arm[0], arm[1], msg):
                self.bandit_updates += 1  # confounded outcomes are ignored by the bandit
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
            speeds_now = {sid: st.speed_mps for sid, st in msg.segments.items()}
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
                    neighbour_speed=neighbour_speed(sid, speeds_now, self.upstream_map),
                    hour=hour,
                    rain_mm_h=snap.weather.rain_mm_h if snap.weather else 0.0,
                    hist_avg_speed=prof.mean_mps if prof else free * 0.8,
                    free_speed_mps=free,
                )
                fc600, jam_alert = self.forecaster.predict(
                    feat, 600, msg.ts_sim, msg.correlation_id
                )
                self._forecast_speeds[sid] = fc600.speed
                if jam_alert is not None:
                    out.jam_alerts.append(jam_alert)
                last = self._last_forecast_at.get(sid)
                if last is None or msg.ts_sim - last >= self.forecast_every_s:
                    self._last_forecast_at[sid] = msg.ts_sim
                    for h in self.forecast_horizons:
                        out.forecasts.append(
                            fc600
                            if h == 600
                            else self.forecaster.predict_only(feat, h, msg.ts_sim, msg.correlation_id)
                        )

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
                    if (
                        inc_ev.status == IncidentStatus.CONFIRMED
                        and inc_ev.incident_id not in self._proposed_incidents
                    ):
                        self._proposed_incidents.add(inc_ev.incident_id)
                        out.proposals.extend(
                            self.propose_for_incident(inc_ev, self.context.snapshot())
                        )
                        out.health.extend(self.last_agent_health)

            return out

        return out

    @classmethod
    def for_network(
        cls, evaluator: Evaluator, net_info: NetInfo | None, graph, **kwargs
    ) -> "DecisionPipeline":
        """Pipeline on any road graph (`brains.silkboard_graph.load_network_graph`): edges, upstream
        map and segment -> signalised-junction map. `net_info` is sent in when given. Pass `profiles=`
        for that network's normal speeds (the default store holds Silk Board's)."""
        pipe = cls(
            evaluator=evaluator,
            edges=graph.edges,
            upstream_map=graph.upstream_map,
            segment_to_junction=graph.segment_to_junction,
            **kwargs,
        )
        if net_info is not None:
            pipe.process_message(net_info)
        return pipe

    @classmethod
    def for_loaded_network(cls, evaluator: Evaluator, loaded, **kwargs) -> "DecisionPipeline":
        """Pipeline on a `world.net_loader.LoadedNetwork`, with its own speed profiles (simulated if missing)."""
        from brains.person_a_adapter import load_person_a_net_info
        from brains.silkboard_graph import load_network_graph

        net_info = load_person_a_net_info(loaded.net_info_path)
        graph = load_network_graph(loaded.net_file, {j.junction_id for j in net_info.junctions})
        if "profiles" not in kwargs:
            kwargs["profiles"] = SpeedProfileStore()
            kwargs["profiles"].load_from_person_a_csv(loaded.ensure_profiles())
        return cls.for_network(evaluator, net_info, graph, **kwargs)

    @classmethod
    def for_silk_board(
        cls, evaluator: Evaluator, net_info: NetInfo | None = None, **kwargs
    ) -> "DecisionPipeline":
        """Pipeline on Person A's real Silk Board graph: edges, upstream map and the
        segment -> signalised-junction map (junctions taken from net_info when given)."""
        from brains.silkboard_graph import load_silkboard_graph

        controlled = {j.junction_id for j in net_info.junctions} if net_info else None
        return cls.for_network(evaluator, net_info, load_silkboard_graph(controlled_junction_ids=controlled), **kwargs)

    def train_forecaster(self, recording_path, net_info) -> dict:
        """B3: train on a Person A road.state recording; keeps persistence where nothing beats it.

        Returns per horizon (model, report, note); the notes are the honest benchmark lines.
        """
        self.forecast_reports = fit_forecaster_from_recording(
            self.forecaster, recording_path, net_info, self.profiles, self.upstream_map
        )
        return self.forecast_reports

    # --- B5: agents propose when an incident is CONFIRMED (SUSPECTED gets nothing: S03) ---

    def propose_for_incident(
        self, incident: EventIncident, snap: Snapshot
    ) -> list[InterventionProposal]:
        """Ask the info, signal and routing agents for proposals; one failing agent never stops the rest."""
        out = TickOutputs()
        seg = incident.segment_id
        corr = incident.correlation_id
        now = snap.taken_at_sim
        jid = self.segment_to_junction.get(seg)
        proposals: list[InterventionProposal] = []

        # Info agent: sign on the segment drivers come from (A: sign_id is the segment it stands on)
        upstream = [u for u in self.upstream_map.get(seg, []) if u in snap.segments]
        sign_id = upstream[0] if upstream else seg
        info = self._safe_agent_call(
            "info", out, now, self.info_agent.propose,
            incident.incident_id, seg, sign_id, now, corr,
        )
        if info is not None:
            proposals.append(info)

        # Signal agent of the junction at the end of the incident segment
        agent = self.signal_agents.get(jid) if jid else None
        j_state = snap.road_state.junctions.get(jid) if (jid and snap.road_state) else None
        if agent is not None and j_state is not None:
            sig = self._safe_agent_call(
                "signal", out, now, agent.propose,
                j_state, NeighbourSummary(), incident.incident_id, now, corr,
            )
            if sig is not None and sig.actions:
                proposals.append(sig)

        # Routing agent: up to 3 legal paths around the segment, or signal-only with a reason
        edge = self.edge_by_id.get(seg)
        if edge is not None:
            route = self._safe_agent_call(
                "routing", out, now, self.routing_agent.propose,
                incident.incident_id, seg, edge.from_node, edge.to_node, snap, corr,
                fallback_junction_id=jid, forecast_speeds=dict(self._forecast_speeds),
            )
            if route is not None:
                proposals.append(route)
        self.last_agent_health = out.health
        return proposals

    def _propose_corridor(
        self, emergency: ObsEmergency, snap: Snapshot
    ) -> InterventionProposal | None:
        """Emergency agent: corridor from the segment nearest the vehicle to its destination."""
        dest = self.edge_by_id.get(emergency.destination)
        start_seg = self._nearest_segment(emergency.position, snap)
        start = self.edge_by_id.get(start_seg) if start_seg else None
        if dest is None or start is None:
            return None
        return self.emergency_agent.propose(
            emergency,
            start.to_node,
            dest.from_node,
            f"ev-{emergency.vehicle_id}",
            snap,
            emergency.correlation_id,
        )

    @staticmethod
    def _nearest_segment(position: str, snap: Snapshot) -> str | None:
        """`position` is "lon,lat" (Person A); nearest segment by its shape points."""
        try:
            lon, lat = (float(v) for v in position.split(","))
        except ValueError:
            return None
        best, best_d = None, math.inf
        for sid, seg in snap.segments.items():
            for pt in seg.geometry:
                if len(pt) < 2:
                    continue
                d = (pt[0] - lon) ** 2 + (pt[1] - lat) ** 2
                if d < best_d:
                    best, best_d = sid, d
        return best

    def _safe_agent_call(self, name: str, out: TickOutputs, now_sim: float, fn, *args, **kwargs):
        """Run one agent; an exception marks it degraded instead of stopping the pipeline."""
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - reported on system.health
            out.health.append(
                SystemHealth(
                    msg_id=str(uuid4()),
                    source=name,
                    ts_sim=now_sim,
                    ts_wall=time.time(),
                    correlation_id="health",
                    provenance=Provenance.SIM,
                    module=name,
                    status="degraded",
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )
            return None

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
        if res.bandit_context and res.bandit_arm:
            self._bandit_arms[res.guarded.decision_id] = (res.bandit_context, res.bandit_arm)
        return res, cmds

    def authorize_operator(self, response: OperatorResponse) -> AuthorizationResult:
        snap = self.context.snapshot(now_sim=response.ts_sim)
        res = self.guard.authorize_detailed(response, snap)
        self._track_commands(res.commands)
        return res

    def handle_timeout(self, decision_id: str, now_sim: float) -> TimeoutResult:
        """Approval timed out: run only the Guard's eligible safe_subset fallbacks.

        The result says whether a human must be alerted (escalate) and why.
        """
        snap = self.context.snapshot(now_sim=now_sim)
        res = self.guard.timeout_detailed(decision_id, snap)
        self._track_commands(res.commands)
        return res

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
