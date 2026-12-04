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
