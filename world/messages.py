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
