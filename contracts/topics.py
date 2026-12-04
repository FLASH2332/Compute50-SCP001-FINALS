"""Topic table: who may publish what, and whether latest-value-wins under backpressure."""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Literal

A = ("world", "world.*", "vision*")
B = ("brains.*", "guard")
C = ("coordinator*", "api", "bot")


@dataclass(frozen=True)
class Topic:
    publishers: tuple[str, ...]
    kind: Literal["state", "event"] = "event"


TOPICS: dict[str, Topic] = {
    "net.info": Topic(A),
    "road.state": Topic(A, "state"),
    "safety.conflicts": Topic(A, "state"),
    "obs.camera": Topic(A, "state"),
    "obs.weather": Topic(A, "state"),
    "obs.emergency": Topic(A),
    "context.road": Topic(A),
    "context.restriction": Topic(A),
    "twin.kpi": Topic(A, "state"),
    "obs.report": Topic(C + ("world",)),  # scenario reports
    "obs.parsed_report": Topic(C),
    "obs.advisory": Topic(C),
    "event.incident": Topic(A + ("brains.*",)),
    "predict.forecast": Topic(("brains.*",), "state"),
    "risk.score": Topic(("brains.*",), "state"),
    "intervention.proposal": Topic(("brains.*", "coordinator*")),
    "intervention.plan": Topic(("coordinator*",)),
    "eval.result": Topic(A + ("brains.*",)),  # A7 evaluator; brains.* for B's FakeEvaluator
    "decision.choice": Topic(("brains.*",)),
    "decision.guarded": Topic(("guard",)),
    "operator.response": Topic(("api", "bot")),
    "exec.command": Topic(("guard",)),
    "exec.result": Topic(A),
    "outcome.measure": Topic(A),
    "policy.proposal": Topic(("brains.*",)),
    "system.mode": Topic(("api",)),
    "system.health": Topic(("*",), "state"),
}


def may_publish(source: str, type: str) -> bool:
    topic = TOPICS.get(type)
    return topic is not None and any(fnmatchcase(source, p) for p in topic.publishers)
