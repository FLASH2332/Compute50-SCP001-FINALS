"""Plain-words descriptions of bus messages, and the snapshot a (re)connecting console starts from."""

from collections import deque

from contracts.topics import TOPICS
from coordinator.views import view


def _one_decimal(v):
    if not isinstance(v, float):
        return v
    v = round(v, 1)
    return int(v) if v.is_integer() else v


_PLAIN = {
    "event.incident": lambda d: f"Incident {d.get('kind')} on {d.get('segment_id')} is {str(d.get('status')).lower()}"
                                f" (confidence {d.get('confidence')})",
    "intervention.proposal": lambda d: f"{d.get('agent')} proposes {len(d.get('actions', []))} action(s)"
                                       f" [{d.get('priority_class')}]",
    "intervention.plan": lambda d: f"Coordinator merged proposals into {len(d.get('options', []))} option(s)"
                                   f", {len(d.get('conflicts_resolved', []))} conflict(s) resolved",
    "eval.result": lambda d: f"Option {d.get('option_id')} evaluated: {d.get('status')}"
                             f", delay {_one_decimal(d.get('delay_s'))} s",
    "decision.choice": lambda d: f"Chose option {d.get('chosen_option_id')}",
    "decision.guarded": lambda d: "Guard checked " + ", ".join(
        f"{a['action']['kind']}={a.get('tier')}" for a in d.get("actions", [])),
    "operator.response": lambda d: f"{d.get('operator_id')} responded {d.get('response')}"
                                   + (f": {d['reason']}" if d.get("reason") else ""),
    "exec.command": lambda d: f"Command {d.get('op', 'apply')} {d['action']['kind']} ({d['action']['action_id']})"
                              f" authorised by {d.get('authorised_by')}",
    "exec.result": lambda d: f"Action {d.get('action_id')} {d.get('status')}"
                             + (f": {d['detail']}" if d.get("detail") else ""),
    "outcome.measure": lambda d: f"Outcome measured: {d.get('verdict')}",
    "obs.report": lambda d: f"Report received via {d.get('channel')}",
    "obs.parsed_report": lambda d: f"Report read as {d.get('claim')}"
                                   + (" (flagged suspicious)" if d.get("suspicious") else ""),
    "obs.advisory": lambda d: f"Advisory {d.get('kind')} on {d.get('segment_id')}",
    "obs.emergency": lambda d: f"Emergency vehicle {d.get('vehicle_id')} active",
    "system.mode": lambda d: f"Mode set to {d.get('mode')} by {d.get('operator_id')}",
    "system.health": lambda d: f"{d.get('module')} is {d.get('status')}"
                               + (f": {d['detail']}" if d.get("detail") else ""),
}


def as_dict(msg) -> dict:
    return msg if isinstance(msg, dict) else msg.model_dump(mode="json")


def describe(msg) -> str:
    d = as_dict(msg)
    try:
        return _PLAIN[d["type"]](d)
    except (KeyError, TypeError):
        return f"{d.get('type')} from {d.get('source')}"


def timeline_item(msg) -> dict:
    d = as_dict(msg)
    return {"ts_sim": d.get("ts_sim"), "ts_wall": d.get("ts_wall"), "source": d.get("source"),
            "type": d.get("type"), "correlation_id": d.get("correlation_id"), "text": describe(d)}


_STATE_TYPES = [t for t, topic in TOPICS.items() if topic.kind == "state"]
_SKIP_TIMELINE = {"net.info", *_STATE_TYPES}
_GONE = {"refused", "failed", "reverted", "expired", "stopped"}  # exec.result statuses that end an action


class LiveState:
    """What a console needs on connect, kept current from the bus."""

    def __init__(self, bus):
        self.bus = bus
        self.health: dict[str, dict] = {}
        self.per_segment: dict[str, dict] = {"predict.forecast": {}, "risk.score": {}}
        self.incidents: dict[str, dict] = {}
        self.active: dict[str, dict] = {}
        self.timeline: deque = deque(maxlen=200)
        self._commands: dict[str, dict] = {}
        self.mode = "auto"
        self.on_reset: list = []  # open consoles, told when the run starts over

    def attach(self) -> None:
        self.bus.subscribe("*", self.on_message, "live-state")
        self.bus.live_state = self  # so run.Controls.reset can find it (create_app builds it)

    def reset(self) -> None:
        self.incidents.clear(), self.active.clear(), self.timeline.clear()
        self._commands.clear()
        for d in self.per_segment.values():
            d.clear()
        self.mode = "auto"
        for tell in list(self.on_reset):
            tell()

    def on_message(self, msg) -> None:
        d = as_dict(msg)
        t = d["type"]
        if t == "system.health":
            self.health[d["module"]] = d
        elif t in self.per_segment:
            self.per_segment[t][d["segment_id"]] = d
        elif t == "event.incident":
            self.incidents[d["incident_id"]] = d
        elif t == "system.mode":
            self.mode = d["mode"]
        elif t == "exec.command" and d.get("op", "apply") == "apply":
            self._commands[d["action"]["action_id"]] = d
        elif t == "exec.result":
            aid = d["action_id"]
            if d.get("status") in _GONE:
                self.active.pop(aid, None)
            elif d.get("status") == "applied" and aid in self._commands:
                c = self._commands[aid]
                self.active[aid] = {"action_id": aid, "kind": c["action"]["kind"], "decision_id": c["decision_id"],
                                    "incident_id": c["action"].get("incident_id"), "since_ts_sim": d["ts_sim"]}
        if t not in _SKIP_TIMELINE:
            self.timeline.append(timeline_item(d))


def build_snapshot(live: LiveState, desk, now_wall: float) -> dict:
    bus = live.bus
    return {
        "server_ts_wall": now_wall,
        "ts_sim": bus.ts_sim,
        "mode": live.mode,
        "health": live.health,
        "net_loaded": bus.latest("net.info") is not None,
        "latest": {t: as_dict(m) for t in _STATE_TYPES if (m := bus.latest(t)) is not None},
        "per_segment": live.per_segment,
        "incidents": live.incidents,
        "approvals": desk.cards(),
        "active_actions": list(live.active.values()),
        "timeline": list(live.timeline),
    }


def net_segments(bus) -> set[str] | None:
    """Segment ids of the loaded net.info, or None when it has not arrived."""
    net = bus.latest("net.info")
    return None if net is None else set(view(net).segments)
