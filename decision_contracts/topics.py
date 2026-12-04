"""Topic definitions and publish permissions."""

from enum import StrEnum


class Topic(StrEnum):
    NET_INFO = "net.info"
    ROAD_STATE = "road.state"
    OBS_CAMERA = "obs.camera"
    OBS_WEATHER = "obs.weather"
    OBS_EMERGENCY = "obs.emergency"
    CONTEXT_ROAD = "context.road"
    CONTEXT_RESTRICTION = "context.restriction"
    SAFETY_CONFLICTS = "safety.conflicts"
    OBS_REPORT = "obs.report"
    OBS_PARSED_REPORT = "obs.parsed_report"
    OBS_ADVISORY = "obs.advisory"
    EVENT_INCIDENT = "event.incident"
    PREDICT_FORECAST = "predict.forecast"
    RISK_SCORE = "risk.score"
    INTERVENTION_PROPOSAL = "intervention.proposal"
    INTERVENTION_PLAN = "intervention.plan"
    EVAL_RESULT = "eval.result"
    DECISION_CHOICE = "decision.choice"
    DECISION_GUARDED = "decision.guarded"
    OPERATOR_RESPONSE = "operator.response"
    EXEC_COMMAND = "exec.command"
    EXEC_RESULT = "exec.result"
    OUTCOME_MEASURE = "outcome.measure"
    TWIN_KPI = "twin.kpi"
    POLICY_PROPOSAL = "policy.proposal"
    SYSTEM_HEALTH = "system.health"
    SYSTEM_MODE = "system.mode"


# Allowed source agent names per topic. Only 'guard' may publish exec.command.
# Person A's world publishes everything it sends with source "world".
TOPIC_PUBLISHERS: dict[str, set[str]] = {
    Topic.NET_INFO: {"world", "sim_bridge", "a"},
    Topic.ROAD_STATE: {"world", "sensors", "a"},
    Topic.OBS_CAMERA: {"vision", "world", "a"},
    Topic.OBS_WEATHER: {"world", "weather", "a"},
    Topic.OBS_EMERGENCY: {"world", "sensors", "a"},
    Topic.CONTEXT_ROAD: {"world", "context", "a"},
    Topic.CONTEXT_RESTRICTION: {"world", "context", "a"},
    Topic.SAFETY_CONFLICTS: {"world", "ssm", "a"},
    Topic.OBS_REPORT: {"bot", "api", "c"},
    Topic.OBS_PARSED_REPORT: {"report_parser", "c"},
    Topic.OBS_ADVISORY: {"report_parser", "api", "c"},
    Topic.EVENT_INCIDENT: {"incident", "fusion", "b"},
    Topic.PREDICT_FORECAST: {"forecast", "b"},
    Topic.RISK_SCORE: {"risk", "b"},
    Topic.INTERVENTION_PROPOSAL: {
        "signal",
        "routing",
        "emergency",
        "info",
        "coordinator",
        "b",
        "c",
    },
    Topic.INTERVENTION_PLAN: {"coordinator", "c"},
    Topic.EVAL_RESULT: {"evaluator", "world", "a"},
    Topic.DECISION_CHOICE: {"chooser", "b"},
    Topic.DECISION_GUARDED: {"guard", "b"},
    Topic.OPERATOR_RESPONSE: {"api", "approvals", "c"},
    Topic.EXEC_COMMAND: {"guard"},
    Topic.EXEC_RESULT: {"executor", "world", "a"},
    Topic.OUTCOME_MEASURE: {"outcomes", "world", "a"},
    Topic.TWIN_KPI: {"world", "a"},
    Topic.POLICY_PROPOSAL: {"bandit", "shadow", "tuner", "b"},
    Topic.SYSTEM_HEALTH: {"*"},
    Topic.SYSTEM_MODE: {"api", "approvals", "c"},
}


def is_publisher_allowed(topic: str, source: str) -> bool:
    """Return True if `source` is permitted to publish to `topic`."""
    allowed = TOPIC_PUBLISHERS.get(topic)
    if allowed is None:
        return False
    if "*" in allowed:
        return True
    return source in allowed
