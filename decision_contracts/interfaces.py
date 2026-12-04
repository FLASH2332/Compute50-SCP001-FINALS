"""Shared method interfaces and Snapshot model (Section 2 of Team Plan)."""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Protocol

from pydantic import Field

from decision_contracts.messages import (
    Action,
    ActionVerdict,
    ContextRestriction,
    ContextRoad,
    DecisionChoice,
    DecisionGuarded,
    Envelope,
    EvalResult,
    EventIncident,
    ExecCommand,
    InterventionPlan,
    JunctionInfo,
    ObsWeather,
    OperatorResponse,
    ProposalOption,
    RoadState,
    SegmentInfo,
    StrictModel,
)


class Snapshot(StrictModel):
    """Consistent world snapshot used by Guard and Chooser."""

    taken_at_sim: float
    taken_at_wall: float = 0.0
    sim_time_of_day_hhmm: str = "12:00"
    road_state: RoadState | None = None
    segments: dict[str, SegmentInfo] = Field(default_factory=dict)
    junctions: dict[str, JunctionInfo] = Field(default_factory=dict)
    vms_signs: set[str] = Field(default_factory=set)
    context_road: dict[str, ContextRoad] = Field(default_factory=dict)
    restrictions: list[ContextRestriction] = Field(default_factory=list)
    incidents: dict[str, EventIncident] = Field(default_factory=dict)
    weather: ObsWeather | None = None
    active_actions: list[Action] = Field(default_factory=list)
    manual_mode: bool = False


MessageHandler = Callable[[Envelope], Awaitable[None] | None]


class Bus(Protocol):
    async def publish(self, message: Envelope) -> None: ...

    def subscribe(self, pattern: str, handler: MessageHandler) -> None: ...

    def history(self, correlation_id: str) -> list[Envelope]: ...


class Evaluator(Protocol):
    async def evaluate(
        self,
        plan_id: str,
        option: ProposalOption,
        horizon_s: int,
        timeout_s: float,
    ) -> EvalResult: ...


class Guard(Protocol):
    def check(
        self, option: ProposalOption, snapshot: Snapshot
    ) -> list[ActionVerdict]: ...

    def review(
        self,
        choice: DecisionChoice,
        plan: InterventionPlan,
        snapshot: Snapshot,
    ) -> DecisionGuarded: ...

    def authorize(
        self, response: OperatorResponse, snapshot: Snapshot
    ) -> list[ExecCommand]: ...


class PlaybookStore(Protocol):
    def similar(
        self, incident: EventIncident, k: int = 3
    ) -> list[dict[str, Any]]: ...


class LLMClient(Protocol):
    async def structured(
        self,
        task: str,
        input_data: dict[str, Any],
        schema: type[Any],
        timeout_s: float,
    ) -> Any: ...
