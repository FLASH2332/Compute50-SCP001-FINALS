"""The one adapter through which C reads A's and B's messages (spec 3.3). Everything optional except ids."""

from pydantic import BaseModel, ConfigDict


class _V(BaseModel):
    model_config = ConfigDict(extra="ignore")


class SegmentInfo(_V):
    id: str | None = None
    name: str = ""
    length_m: float | None = None
    free_speed_mps: float | None = None
    lanes: int | None = None
    width_m: float | None = None
    one_way: bool | None = None
    shape: list[list[float]] = []
    assumed_fields: list[str] = []


class JunctionInfo(_V):
    id: str | None = None
    name: str = ""
    lon: float | None = None
    lat: float | None = None
    phases: list[dict] = []
    crossings: list[dict] = []


class NetInfoView(_V):
    segments: dict[str, SegmentInfo] = {}
    junctions: dict[str, JunctionInfo] = {}
    schools: list[str] = []
    hospitals: list[str] = []
    cameras: list = []


class SegmentStateView(_V):
    speed_mps: float | None = None
    density: float | None = None
    queue_veh: int | None = None
    occupancy: float | None = None
    flow_veh_h: float | None = None
    los: str | None = None
    quality: float | None = None
    last_update: float | None = None


class JunctionStateView(_V):
    phase: int | None = None
    elapsed_s: float | None = None
    approach_queues: dict[str, int] = {}


class RoadStateView(_V):
    segments: dict[str, SegmentStateView] = {}
    junctions: dict[str, JunctionStateView] = {}


class WeatherView(_V):
    rain_mm_h: float | None = None
    visibility_m: float | None = None
    condition: str | None = None


class EmergencyView(_V):
    vehicle_id: str
    kind: str | None = None
    position: list[float] | None = None
    destination: str | None = None
    priority: int | None = None


class EvidenceView(_V):
    source_type: str | None = None
    ref: str | None = None
    strength: float | None = None
    stale: bool | None = None


class IncidentView(_V):
    incident_id: str
    kind: str | None = None
    segment_id: str | None = None
    status: str | None = None  # SUSPECTED / CONFIRMED / CLEARED / REJECTED
    confidence: float | None = None
    evidence: list[EvidenceView] = []


class ForecastView(_V):
    segment_id: str
    horizon_s: float | None = None
    speed: float | None = None
    low: float | None = None
    high: float | None = None
    model_id: str | None = None


class RiskView(_V):
    segment_id: str
    score: float | None = None
    factors: dict[str, float] = {}


class EvalResultView(_V):
    plan_id: str
    option_id: str
    status: str | None = None
    horizon_s: float | None = None
    delay_s: float | None = None
    queue_veh: float | None = None
    conflicts: float | None = None
    ev_eta_s: float | None = None
    disruption: float | None = None
    equity: float | None = None


class OptionScoreView(_V):
    total: float | None = None
    breakdown: dict[str, float] = {}
    blocked_by: list[str] = []


class ChoiceView(_V):
    plan_id: str
    chosen_option_id: str | None = None
    scores: dict[str, OptionScoreView] = {}
    weights: dict[str, float] = {}


class CheckView(_V):
    rule_id: str
    passed: bool | None = None
    margin: float | None = None
    detail: str = ""


class ActionView(_V):
    action_id: str
    kind: str | None = None
    ttl_s: float | None = None
    incident_id: str | None = None
    params: dict = {}


class GuardedActionView(_V):
    action: ActionView
    tier: str | None = None  # AUTO, AUTO_NOTIFY, APPROVE, HUMAN_ONLY, BLOCKED
    checks: list[CheckView] = []


class GuardedView(_V):
    decision_id: str
    plan_id: str | None = None
    option_id: str | None = None
    incident_id: str | None = None
    actions: list[GuardedActionView] = []
    confidence: float | None = None
    timeout_s: float | None = None
    fallback_action_ids: list[str] = []
    expires_at_sim: float | None = None
    urgency: float | None = None


class ExecCommandView(_V):
    decision_id: str
    action: ActionView
    authorised_by: str | None = None
    op: str = "apply"
    expires_at_sim: float | None = None


class ExecResultView(_V):
    action_id: str
    decision_id: str | None = None
    status: str | None = None
    detail: str = ""


class OutcomeView(_V):
    decision_id: str
    before: dict = {}
    after: dict = {}
    predicted: dict = {}
    verdict: str | None = None


_BY_TYPE = {
    "net.info": NetInfoView, "road.state": RoadStateView, "obs.weather": WeatherView,
    "obs.emergency": EmergencyView, "event.incident": IncidentView, "predict.forecast": ForecastView,
    "risk.score": RiskView, "eval.result": EvalResultView, "decision.choice": ChoiceView,
    "decision.guarded": GuardedView, "exec.command": ExecCommandView, "exec.result": ExecResultView,
    "outcome.measure": OutcomeView,
}


def view(msg) -> _V | None:
    d = msg if isinstance(msg, dict) else msg.model_dump()
    cls = _BY_TYPE.get(d.get("type"))
    return cls.model_validate(d) if cls else None
