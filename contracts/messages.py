"""Person C message models. Envelope and Action are field-for-field identical to world.messages."""

import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Provenance = Literal["REAL", "SIM", "SYNTHETIC"]


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Envelope(_Part):
    msg_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    type: str
    schema_version: int = 1
    source: str
    ts_sim: float
    ts_wall: float = Field(default_factory=time.time)
    correlation_id: str | None = None
    provenance: Provenance = "SIM"


class Action(_Part):
    kind: str
    action_id: str
    ttl_s: float
    incident_id: str | None = None
    params: dict


class SystemHealth(Envelope):
    type: Literal["system.health"] = "system.health"
    module: str
    status: Literal["ok", "degraded", "down"]
    detail: str = ""


class SystemMode(Envelope):
    type: Literal["system.mode"] = "system.mode"
    mode: Literal["auto", "manual"]
    operator_id: str
    reason: str


class ObsReport(Envelope):
    type: Literal["obs.report"] = "obs.report"
    report_id: str
    raw_text: str
    reporter_hash: str
    channel: Literal["ui", "telegram", "fixture", "police", "scenario"]


class ObsParsedReport(Envelope):
    type: Literal["obs.parsed_report"] = "obs.parsed_report"
    report_id: str
    claim: Literal["crash", "breakdown", "congestion", "hazard", "flood", "closure", "clear"]
    segment_id: str | None
    severity: Literal["low", "medium", "high"] | None
    parse_confidence: float = Field(ge=0, le=1)
    duplicate_of: str | None = None
    suspicious: bool = False
    question: str | None = None
    parser: Literal["llm", "keyword"]


class ObsAdvisory(Envelope):
    type: Literal["obs.advisory"] = "obs.advisory"
    segment_id: str
    kind: Literal["roadworks", "closure", "lane_closure", "waterlogging", "pothole", "event"]
    start_sim: float  # the plan's from/to, renamed: `from` is reserved
    end_sim: float | None
    source_text: str
    operator_id: str


class InterventionProposal(Envelope):
    type: Literal["intervention.proposal"] = "intervention.proposal"
    proposal_id: str
    incident_id: str | None
    agent: str
    priority_class: Literal["emergency", "safety", "incident", "flow"]
    area: str
    actions: list[Action]
    reason_codes: list[str]
    urgency: float = Field(ge=0, le=1)
    safe_subset: list[str]  # action_ids


class Conflict(_Part):
    target: str
    winner: str  # proposal ids
    losers: list[str]
    reason: str


class PlanOption(_Part):
    option_id: str
    label: str
    actions: list[Action]
    origin: Literal["rules", "playbook", "llm"]
    source_proposals: list[str]
    safe_subset: list[str]


class InterventionPlan(Envelope):
    type: Literal["intervention.plan"] = "intervention.plan"
    plan_id: str
    incident_id: str | None
    area: str
    options: list[PlanOption]
    conflicts_resolved: list[Conflict]
    supersedes: str | None = None


class OperatorResponse(Envelope):
    type: Literal["operator.response"] = "operator.response"
    decision_id: str
    action_ids: list[str]
    response: Literal["approve", "reject", "revert", "modify_scope", "approve_safe",
                      "standing_grant", "standing_revoke"]
    operator_id: str = Field(min_length=1)
    reason: str | None = None
    scope: dict | None = None  # standing approvals only
    duration_s: float | None = Field(default=None, le=7200)

    @model_validator(mode="after")
    def _check(self):
        if self.response == "reject" and not self.reason:
            raise ValueError("reject requires a reason")
        if self.response == "standing_grant" and (
            not self.scope or self.duration_s is None or self.duration_s <= 0
        ):
            raise ValueError("standing_grant requires scope and 0 < duration_s <= 7200")
        return self
