"""B9: Adaptation, post-check, reverse-order revert, and cooldown suppression."""

from __future__ import annotations

from dataclasses import dataclass, field

from decision_contracts.messages import (
    Action,
    ActionKind,
    ContextRestriction,
    EventIncident,
    ExecResult,
    IncidentStatus,
    ObsEmergency,
    ObsWeather,
    OutcomeMeasure,
)
from brains.config import PolicyConfig, load_policy_config


def _weather_class(rain_mm_h: float) -> str:
    if rain_mm_h <= 0.0:
        return "clear"
    if rain_mm_h < 7.6:
        return "rain"
    return "heavy_rain"


def _action_target_key(action: Action) -> str:
    p = action.params
    for k in ("junction_id", "from_segment", "segment_id", "sign_id"):
        if k in p:
            return str(p[k])
    return "global"


@dataclass
class ReplanDecision:
    should_replan: bool
    reasons: list[str] = field(default_factory=list)
    revert_actions: list[Action] = field(default_factory=list)
    escalate: bool = False


class Replanner:
    """Tracks state changes, triggers re-plans, reverts on clear/worse, and enforces cooldowns."""

    def __init__(self, config: PolicyConfig | None = None) -> None:
        self.cfg = config or load_policy_config()
        self._last_weather_class: str | None = None
        self._last_incident_status: dict[str, IncidentStatus] = {}
        self._seen_emergencies: set[str] = set()
        # (ActionKind, target) -> suppressed_until_sim
        self._suppressed: dict[tuple[ActionKind, str], float] = {}
        self._active_by_incident: dict[str, list[Action]] = {}
        self._actions_by_decision: dict[str, list[Action]] = {}

    def register_applied(self, decision_id: str, action: Action) -> None:
        active = self._active_by_incident.setdefault(action.incident_id, [])
        if all(a.action_id != action.action_id for a in active):
            active.append(action)
        by_dec = self._actions_by_decision.setdefault(decision_id, [])
        if all(a.action_id != action.action_id for a in by_dec):
            by_dec.append(action)

    def is_suppressed(self, action: Action, now_sim: float) -> bool:
        key = (action.kind, _action_target_key(action))
        until = self._suppressed.get(key)
        return until is not None and now_sim < until

    def on_weather(self, weather: ObsWeather) -> ReplanDecision:
        wclass = _weather_class(weather.rain_mm_h)
        if self._last_weather_class is None:
            self._last_weather_class = wclass
            return ReplanDecision(should_replan=False)
        if wclass != self._last_weather_class:
            prev = self._last_weather_class
            self._last_weather_class = wclass
            return ReplanDecision(
                should_replan=True,
                reasons=[f"weather_class_changed:{prev}->{wclass}"],
            )
        return ReplanDecision(should_replan=False)

    def on_incident(self, incident: EventIncident) -> ReplanDecision:
        prev = self._last_incident_status.get(incident.incident_id)
        self._last_incident_status[incident.incident_id] = incident.status

        if incident.status == IncidentStatus.CLEARED:
            active = self._active_by_incident.pop(incident.incident_id, [])
            return ReplanDecision(
                should_replan=False,
                reasons=["incident_cleared"],
                revert_actions=list(reversed(active)),
            )

        if prev is not None and prev != incident.status:
            return ReplanDecision(
                should_replan=True,
                reasons=[f"incident_status:{prev}->{incident.status}"],
            )
        return ReplanDecision(should_replan=False)

    def on_restriction(
        self, restriction: ContextRestriction, active_route_segments: set[str]
    ) -> ReplanDecision:
        if restriction.segment_id in active_route_segments:
            return ReplanDecision(
                should_replan=True,
                reasons=[f"restriction_on_active_route:{restriction.segment_id}"],
            )
        return ReplanDecision(should_replan=False)

    def on_emergency(self, emergency: ObsEmergency) -> ReplanDecision:
        if emergency.vehicle_id not in self._seen_emergencies:
            self._seen_emergencies.add(emergency.vehicle_id)
            return ReplanDecision(
                should_replan=True,
                reasons=[f"new_emergency:{emergency.vehicle_id}"],
            )
        return ReplanDecision(should_replan=False)

    def on_exec_result(self, result: ExecResult) -> ReplanDecision:
        if result.status in ("failed", "expired", "refused"):
            return ReplanDecision(
                should_replan=True,
                reasons=[f"action_{result.status}:{result.action_id}"],
            )
        return ReplanDecision(should_replan=False)

    def on_outcome(self, outcome: OutcomeMeasure, now_sim: float) -> ReplanDecision:
        if outcome.verdict != "worse":
            return ReplanDecision(should_replan=False)

        if outcome.confounded:
            # Something else changed inside the measurement windows, so "worse" may not be
            # caused by our action: leave it running and ask the operator instead.
            return ReplanDecision(
                should_replan=False,
                reasons=["outcome_worse_confounded_escalate"],
                escalate=True,
            )

        # Revert every action of the decision, most recent first.
        reverts = list(reversed(self._actions_by_decision.pop(outcome.decision_id, [])))
        for action in reverts:
            key = (action.kind, _action_target_key(action))
            self._suppressed[key] = now_sim + self.cfg.auto_revert_suppress_s
            active = self._active_by_incident.get(action.incident_id, [])
            self._active_by_incident[action.incident_id] = [
                a for a in active if a.action_id != action.action_id
            ]

        return ReplanDecision(
            should_replan=True,
            reasons=["outcome_worse_auto_revert"],
            revert_actions=reverts,
            escalate=True,
        )

    def on_operator_revert(self, action: Action, now_sim: float) -> ReplanDecision:
        """S41: Operator reverts an action -> remove active and suppress kind for 10 min."""
        key = (action.kind, _action_target_key(action))
        self._suppressed[key] = now_sim + self.cfg.auto_revert_suppress_s
        active = self._active_by_incident.get(action.incident_id, [])
        self._active_by_incident[action.incident_id] = [
            a for a in active if a.action_id != action.action_id
        ]
        return ReplanDecision(
            should_replan=False,
            reasons=[f"operator_revert_suppressed:{action.kind.value}"],
            revert_actions=[action],
        )
