"""World messages. Temporary home: move to `contracts/` at Task 0."""

import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    msg_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    type: str
    schema_version: int = 1
    source: str
    ts_sim: float
    ts_wall: float = Field(default_factory=time.time)
    correlation_id: str | None = None
    provenance: Literal["REAL", "SIM", "SYNTHETIC"] = "SIM"


class SystemHealth(Envelope):
    type: Literal["system.health"] = "system.health"
    module: str
    status: Literal["ok", "degraded", "down"]
    detail: str = ""


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SegmentState(_Part):
    """Values are None when no healthy source covers them: no data is not an empty road."""

    speed_mps: float | None = None
    density: float | None = None  # vehicles per km, all lanes
    queue_veh: int | None = None
    occupancy: float | None = None  # 0 to 1
    flow_veh_h: float | None = None
    los: Literal["A", "B", "C", "D", "E", "F"] | None = None
    quality: float
    last_update: float


class JunctionState(_Part):
    phase: int
    elapsed_s: float
    approach_queues: dict[str, int]


class RoadState(Envelope):
    type: Literal["road.state"] = "road.state"
    segments: dict[str, SegmentState]
    junctions: dict[str, JunctionState]


class SegmentConflicts(_Part):
    segment_id: str
    ttc_min_s: float | None
    pet_min_s: float | None
    conflict_count: int


class SafetyConflicts(Envelope):
    type: Literal["safety.conflicts"] = "safety.conflicts"
    segments: list[SegmentConflicts]


class ObsEmergency(Envelope):
    type: Literal["obs.emergency"] = "obs.emergency"
    vehicle_id: str
    kind: str
    position: tuple[float, float]  # lon, lat
    destination: str  # segment id
    priority: int


class Action(_Part):
    kind: str
    action_id: str
    ttl_s: float
    incident_id: str | None = None
    params: dict


class ExecCommand(Envelope):
    """`op` and `expires_at_sim` are additions to the contract; agree them at Task 0."""

    type: Literal["exec.command"] = "exec.command"
    decision_id: str
    action: Action
    authorised_by: str  # "auto", "operator:<id>", "standing:<id>", "timeout_fallback"
    op: Literal["apply", "revert"] = "apply"
    expires_at_sim: float | None = None


class ExecResult(Envelope):
    type: Literal["exec.result"] = "exec.result"
    action_id: str
    decision_id: str
    status: Literal["applied", "refused", "failed", "reverted", "expired"]
    detail: str = ""


class EvalResult(Envelope):
    """One option played forward on a copy of the live simulation.

    Metrics are None unless status is "ok". `detail` (an addition to the contract) says why not.
    """

    type: Literal["eval.result"] = "eval.result"
    plan_id: str
    option_id: str
    status: Literal["ok", "timeout", "error"]
    horizon_s: float
    delay_s: float | None = None  # vehicle-seconds lost below the allowed speed
    queue_veh: int | None = None  # most halting vehicles on one detected approach
    conflicts: int | None = None  # TTC conflicts, counted as safety.conflicts counts them
    ev_eta_s: float | None = None  # None: no emergency vehicle; horizon_s: not arrived
    disruption: int | None = None  # vehicles the option rerouted
    equity: float | None = None  # delay on the approaches it touches, minus do-nothing's
    detail: str = ""


class OutcomeMeasure(Envelope):
    """`window_s` and `confounded` are additions to the contract."""

    type: Literal["outcome.measure"] = "outcome.measure"
    decision_id: str
    before: dict[str, float]
    after: dict[str, float]
    predicted: dict[str, float]  # empty when the decision was not evaluated
    verdict: Literal["better", "same", "worse"]
    window_s: float  # length of each of the two windows
    confounded: bool  # something else changed inside the windows


class TwinKpi(Envelope):
    """The live corridor beside the no-system twin. An addition to the contract."""

    type: Literal["twin.kpi"] = "twin.kpi"
    label: Literal["live, same seed", "precomputed, same seed"]
    live: dict[str, float]
    twin: dict[str, float]


RestrictionKind = Literal["roadworks", "closure", "lane_closure", "waterlogging", "pothole", "event"]


class ObsWeather(Envelope):
    type: Literal["obs.weather"] = "obs.weather"
    rain_mm_h: float
    visibility_m: float
    condition: Literal["clear", "rain", "heavy_rain"]


class RoadContext(_Part):
    width_m: float
    lanes: int
    surface: str
    lit: bool
    one_way: bool
    school_windows: list[tuple[str, str]]
    hgv_allowed: bool
    blackspot_count: int
    assumed_fields: list[str]


class ContextRoad(Envelope):
    type: Literal["context.road"] = "context.road"
    segments: dict[str, RoadContext]


class ContextRestriction(Envelope):
    """`active` is false when the restriction has ended. Times are simulated seconds."""

    type: Literal["context.restriction"] = "context.restriction"
    segment_id: str
    kind: RestrictionKind
    from_s: float
    to_s: float
    source_text: str
    active: bool


class ObsReport(Envelope):
    """A citizen report; field-for-field `contracts.messages.ObsReport`."""

    type: Literal["obs.report"] = "obs.report"
    report_id: str
    raw_text: str
    reporter_hash: str
    channel: Literal["ui", "telegram", "fixture", "police", "scenario"]


class ObsAdvisory(Envelope):
    type: Literal["obs.advisory"] = "obs.advisory"
    segment_id: str
    kind: RestrictionKind
    from_s: float
    to_s: float
    source_text: str
