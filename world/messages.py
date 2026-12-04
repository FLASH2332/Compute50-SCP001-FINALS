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
