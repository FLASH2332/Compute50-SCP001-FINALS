"""Shared typed messages (Pydantic v2, strict extra='forbid')."""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Provenance(StrEnum):
    SYNTHETIC = "SYNTHETIC"
    SIM = "SIM"
    REAL = "REAL"


_PROVENANCE_RANK = {
    Provenance.SYNTHETIC: 0,
    Provenance.SIM: 1,
    Provenance.REAL: 2,
}


def weakest_provenance(*items: Provenance) -> Provenance:
    """Derived values take the weakest provenance tag (SYNTHETIC < SIM < REAL)."""
    if not items:
        return Provenance.SYNTHETIC
    return min(items, key=lambda p: _PROVENANCE_RANK[p])


class Tier(IntEnum):
    """Authority tier: least to most human control."""

    AUTO = 0
    AUTO_NOTIFY = 1
    APPROVE = 2
    HUMAN_ONLY = 3
    BLOCKED = 4


class ActionKind(StrEnum):
    SIGNAL_RETIME = "SIGNAL_RETIME"
    GREEN_CORRIDOR = "GREEN_CORRIDOR"
    DIVERSION = "DIVERSION"
    VMS_TEMPLATE = "VMS_TEMPLATE"
    VMS_FREETEXT = "VMS_FREETEXT"
    SPEED_ADVISORY = "SPEED_ADVISORY"
    VSL = "VSL"
    LANE_CLOSURE = "LANE_CLOSURE"
    LANE_REVERSAL = "LANE_REVERSAL"
    DISPATCH_RECOMMEND = "DISPATCH_RECOMMEND"


BASE_TIER: dict[ActionKind, Tier] = {
    ActionKind.SIGNAL_RETIME: Tier.AUTO_NOTIFY,
    ActionKind.GREEN_CORRIDOR: Tier.APPROVE,
    ActionKind.DIVERSION: Tier.APPROVE,
    ActionKind.VMS_TEMPLATE: Tier.AUTO,
    ActionKind.VMS_FREETEXT: Tier.APPROVE,
    ActionKind.SPEED_ADVISORY: Tier.AUTO_NOTIFY,
    ActionKind.VSL: Tier.APPROVE,
    ActionKind.LANE_CLOSURE: Tier.APPROVE,
    ActionKind.LANE_REVERSAL: Tier.APPROVE,
    ActionKind.DISPATCH_RECOMMEND: Tier.HUMAN_ONLY,
}


class Envelope(StrictModel):
    msg_id: str = Field(default_factory=lambda: str(uuid4()))
    type: str
    schema_version: int = 1
    source: str
    ts_sim: float
    ts_wall: float
    correlation_id: str
    provenance: Provenance


# --- Actions & Proposals ---


class Action(StrictModel):
    action_id: str
    kind: ActionKind
    incident_id: str
    ttl_s: float = Field(gt=0)
    params: dict[str, Any] = Field(default_factory=dict)


class ProposalOption(StrictModel):
    option_id: str
    actions: list[Action] = Field(default_factory=list)
    origin: Literal["rules", "playbook", "llm"] = "rules"


class InterventionProposal(Envelope):
    type: Literal["intervention.proposal"] = "intervention.proposal"
    proposal_id: str
    incident_id: str
    agent: str
    actions: list[Action] = Field(default_factory=list)
    reason_codes: list[str] = Field(default_factory=list)
    urgency: float = Field(ge=0.0, le=1.0)
    safe_subset: list[str] = Field(default_factory=list)


class InterventionPlan(Envelope):
    type: Literal["intervention.plan"] = "intervention.plan"
    plan_id: str
    incident_id: str
    options: list[ProposalOption] = Field(default_factory=list)
    conflicts_resolved: list[dict[str, Any]] = Field(default_factory=list)
    supersedes: str | None = None
    safe_subset: list[str] = Field(default_factory=list)


# --- World & Observations (A -> B, C) ---


class SegmentInfo(StrictModel):
    segment_id: str
    length_m: float
    free_speed_mps: float
    geometry: list[list[float]] = Field(default_factory=list)
    lanes: int = 2
    width_m: float = 7.0
    surface: str = "paved"
    one_way: bool = False
    hgv_allowed: bool = True
    bus_allowed: bool = True
    is_school_zone: bool = False
    lit: bool = True
    blackspot_count: int = 0
    capacity_vph: float = 1800.0
    assumed_fields: list[str] = Field(default_factory=list)


class PhaseInfo(StrictModel):
    phase_id: str
    green_s: float
    yellow_s: float
    all_red_s: float
    movements: list[str] = Field(default_factory=list)
    conflicting_groups: list[list[str]] = Field(default_factory=list)


class JunctionInfo(StrictModel):
    junction_id: str
    phases: list[PhaseInfo] = Field(default_factory=list)
    crossing_widths_m: list[float] = Field(default_factory=list)
    cycle_s: float = 90.0
    approach_segments: list[str] = Field(default_factory=list)
    exit_segments: list[str] = Field(default_factory=list)


class NetInfo(Envelope):
    type: Literal["net.info"] = "net.info"
    segments: list[SegmentInfo] = Field(default_factory=list)
    junctions: list[JunctionInfo] = Field(default_factory=list)
    cameras: list[dict[str, Any]] = Field(default_factory=list)
    vms_signs: list[str] = Field(default_factory=list)


class SegmentState(StrictModel):
    segment_id: str
    speed_mps: float
    density: float
    queue_veh: float
    occupancy: float
    los: Literal["A", "B", "C", "D", "E", "F"]
    quality: float = Field(ge=0.0, le=1.0)
    last_update: float
    flow_vph: float = 0.0


class JunctionState(StrictModel):
    junction_id: str
    phase: str
    elapsed_s: float
    approach_queues: dict[str, float] = Field(default_factory=dict)
    last_retime_cycle: int | None = None
    current_cycle: int = 0


class RoadState(Envelope):
    type: Literal["road.state"] = "road.state"
    segments: dict[str, SegmentState] = Field(default_factory=dict)
    junctions: dict[str, JunctionState] = Field(default_factory=dict)


class ObsCamera(Envelope):
    type: Literal["obs.camera"] = "obs.camera"
    camera_id: str
    segment_id: str
    counts_by_class: dict[str, int] = Field(default_factory=dict)
    mean_speed: float
    stopped_vehicles: int = 0
    detector_confidence: float = Field(ge=0.0, le=1.0)
    frame_ref: str = ""


class ObsWeather(Envelope):
    type: Literal["obs.weather"] = "obs.weather"
    rain_mm_h: float = 0.0
    visibility_m: float = 10000.0
    condition: str = "clear"


class ObsEmergency(Envelope):
    type: Literal["obs.emergency"] = "obs.emergency"
    vehicle_id: str
    kind: str
    position: str
    destination: str
    priority: int = 1


class ContextRoad(Envelope):
    type: Literal["context.road"] = "context.road"
    segment_id: str
    width_m: float
    lanes: int
    surface: str
    lit: bool
    one_way: bool
    school_windows: list[tuple[str, str]] = Field(default_factory=list)
    hgv_allowed: bool
    blackspot_count: int = 0
    assumed_fields: list[str] = Field(default_factory=list)


class ContextRestriction(Envelope):
    type: Literal["context.restriction"] = "context.restriction"
    restriction_id: str
    segment_id: str
    kind: Literal[
        "roadworks", "closure", "lane_closure", "waterlogging", "pothole", "event"
    ]
    from_ts: float
    to_ts: float
    source_name: str
    lane: int | None = None


class SafetyConflicts(Envelope):
    type: Literal["safety.conflicts"] = "safety.conflicts"
    segment_id: str
    ttc_min_s: float
    pet_min_s: float
    conflict_count: int


# --- Reports & Advisories (C -> B, A) ---


class ObsReport(Envelope):
    type: Literal["obs.report"] = "obs.report"
    report_id: str
    raw_text: str
    reporter_hash: str
    channel: str


class ObsParsedReport(Envelope):
    type: Literal["obs.parsed_report"] = "obs.parsed_report"
    report_id: str
    claim_kind: str
    segment_id: str | None = None
    severity: float = Field(ge=0.0, le=1.0)
    parse_confidence: float = Field(ge=0.0, le=1.0)
    duplicate_of: str | None = None


class ObsAdvisory(Envelope):
    type: Literal["obs.advisory"] = "obs.advisory"
    segment_id: str
    restriction_kind: str
    from_ts: float
    to_ts: float
    source_text: str


# --- Decisions, Guard, Execution, Outcomes ---


class IncidentKind(StrEnum):
    CRASH = "crash"
    BREAKDOWN = "breakdown"
    CONGESTION = "congestion"
    HAZARD = "hazard"
    FLOOD = "flood"
    CLOSURE = "closure"


class IncidentStatus(StrEnum):
    SUSPECTED = "SUSPECTED"
    CONFIRMED = "CONFIRMED"
    CLEARED = "CLEARED"
    REJECTED = "REJECTED"


class EventIncident(Envelope):
    type: Literal["event.incident"] = "event.incident"
    incident_id: str
    kind: IncidentKind
    segment_id: str
    status: IncidentStatus
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    recovery_min_s: float | None = None
    recovery_max_s: float | None = None


class PredictForecast(Envelope):
    type: Literal["predict.forecast"] = "predict.forecast"
    segment_id: str
    horizon_s: Literal[300, 600, 900]
    speed: float
    low: float
    high: float
    model_id: str


class RiskScore(Envelope):
    type: Literal["risk.score"] = "risk.score"
    segment_id: str
    score: float = Field(ge=0.0, le=1.0)
    factors: dict[str, float] = Field(default_factory=dict)


class EvalResult(Envelope):
    type: Literal["eval.result"] = "eval.result"
    plan_id: str
    option_id: str
    status: Literal["ok", "timeout", "error"]
    horizon_s: float
    delay_s: float | None = 0.0
    queue_veh: float | None = 0.0
    conflicts: int | None = 0
    ev_eta_s: float | None = 0.0
    disruption: float | None = 0.0
    equity: float | None = 0.0
    detail: str = ""


class OptionScore(StrictModel):
    option_id: str
    total: float
    breakdown: dict[str, float] = Field(default_factory=dict)


class DecisionChoice(Envelope):
    type: Literal["decision.choice"] = "decision.choice"
    plan_id: str
    chosen_option_id: str
    scores: list[OptionScore] = Field(default_factory=list)
    weights: dict[str, float] = Field(default_factory=dict)
    confidence: float = Field(ge=0.0, le=1.0, default=1.0)


class RuleCheck(StrictModel):
    rule_id: str
    passed: bool
    margin: float | None = None
    detail: str = ""
    tier_on_fail: Tier = Tier.BLOCKED


class ActionVerdict(StrictModel):
    action_id: str
    tier: Tier
    checks: list[RuleCheck] = Field(default_factory=list)
    used_assumed_or_stale: bool = False
    standing_approval_id: str | None = None


class DecisionGuarded(Envelope):
    type: Literal["decision.guarded"] = "decision.guarded"
    decision_id: str
    plan_id: str
    incident_id: str
    option_id: str
    verdicts: list[ActionVerdict] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    timeout_s: float
    fallback_action_ids: list[str] = Field(default_factory=list)
    expires_at_sim: float


class OperatorResponse(Envelope):
    type: Literal["operator.response"] = "operator.response"
    decision_id: str
    action_ids: list[str] = Field(default_factory=list)
    decision: Literal["approve", "reject", "revert", "modify-scope"]
    operator_id: str
    reason: str = ""


class ExecCommand(Envelope):
    type: Literal["exec.command"] = "exec.command"
    decision_id: str
    action: Action
    authorised_by: Literal[
        "auto", "operator", "standing approval", "timeout fallback"
    ]
    operator_id: str | None = None
    op: Literal["apply", "revert"] = "apply"
    expires_at_sim: float | None = None


class ExecResult(Envelope):
    type: Literal["exec.result"] = "exec.result"
    action_id: str
    status: Literal["applied", "refused", "failed", "reverted", "expired"]
    detail: str = ""


class OutcomeMeasure(Envelope):
    type: Literal["outcome.measure"] = "outcome.measure"
    decision_id: str
    before: dict[str, float] = Field(default_factory=dict)
    after: dict[str, float] = Field(default_factory=dict)
    predicted: dict[str, float] = Field(default_factory=dict)
    verdict: Literal["better", "same", "worse"]
    window_s: float = 180.0
    confounded: bool = False


class TwinKpi(Envelope):
    type: Literal["twin.kpi"] = "twin.kpi"
    label: Literal["live, same seed", "precomputed, same seed"]
    live: dict[str, float] = Field(default_factory=dict)
    twin: dict[str, float] = Field(default_factory=dict)


class PolicyProposal(Envelope):
    type: Literal["policy.proposal"] = "policy.proposal"
    component: str
    change: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    status: Literal["pending", "approved", "rejected"] = "pending"


class SystemHealth(Envelope):
    type: Literal["system.health"] = "system.health"
    module: str
    status: Literal["ok", "degraded", "down"]
    detail: str = ""


class SystemMode(Envelope):
    type: Literal["system.mode"] = "system.mode"
    mode: Literal["auto", "manual"]
    operator_id: str
    reason: str = ""
