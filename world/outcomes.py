"""Outcome meter: what the roads did before and after a decision (outcome.measure).

Works from messages only: pass `handle` every road.state, safety.conflicts, exec.command and
exec.result. `expect` records what the look-ahead predicted for a decision.
"""

from world.messages import OutcomeMeasure
from world.network import CONFIG

SETTINGS = CONFIG["outcomes"]
STATE_EVERY_S = CONFIG["sensors"]["state_every_s"]
STALE_S = CONFIG["sensors"]["stale_after_s"]
WINDOW_S = SETTINGS["window_s"]
# "via" too: a diversion must answer for the roads it sends traffic onto
SEGMENT_PARAMS = ("segment", "segments", "from_segment", "via", "sign_id", "location")
JUNCTION_PARAMS = ("junction_id", "junction_ids")
BETTER_WHEN = {"speed_mps": 1, "mean_queue_veh": -1, "conflicts": -1}


class Outcomes:
    def __init__(self, publish):
        self._publish = publish
        self._clear()

    def expect(self, decision_id, result):
        """The eval.result of the option this decision carries out."""
        if result.status == "ok":
            self._predicted[decision_id] = {
                name: getattr(result, name) for name in ("delay_s", "queue_veh", "conflicts", "horizon_s")
            }

    def handle(self, message):
        if message.type == "system.health" and message.module == "world" and message.status == "down":
            return self._clear()  # the world is about to restart from a snapshot
        handler = {
            "road.state": self._road, "safety.conflicts": self._safety,
            "exec.command": self._command, "exec.result": self._result,
        }.get(message.type)
        if handler and message.msg_id not in self._delivered:
            handler(message)
            self._delivered.add(message.msg_id)  # after: a reset inside the handler clears the set

    def _clear(self):
        self._delivered = set()  # msg_ids: messages may arrive twice
        self._predicted = {}
        self._commands = {}  # action id -> (decision id, params)
        self._open = {}  # decision id -> window being measured
        self._started = set()  # decision ids
        self._changes = []  # (ts_sim, decision id): something was applied or undone
        self._road_states = []
        self._conflicts = []
        self._since = None  # sim time the road.state history covers from
        self._now = None
        self._behind = None  # time of the last road.state that arrived behind `_now`

    def _road(self, message):
        if self._now is not None and message.ts_sim <= self._now:
            if self._behind is None or message.ts_sim <= self._behind:
                self._behind = message.ts_sim
                return  # a late message
            self._clear()  # a second one, moving forward: the world was reset
        self._behind = None
        self._now = message.ts_sim
        if self._since is None:
            self._since = message.ts_sim - STATE_EVERY_S
        self._finish_due()
        self._road_states.append(message)
        self._forget()

    def _safety(self, message):
        self._conflicts.append(message)

    def _command(self, command):
        if command.op == "apply":
            self._commands[command.action.action_id] = (command.decision_id, command.action.params)

    def _result(self, result):
        if result.status == "refused" or result.action_id not in self._commands:
            return
        decision, params = self._commands[result.action_id]
        if result.status == "applied":
            self._changes.append((result.ts_sim, decision))
            if decision not in self._started:
                self._started.add(decision)
                self._start(decision, result.ts_sim)
            if decision in self._open:
                self._open[decision]["params"].append(params)
        elif decision in self._started:
            self._changes.append((result.ts_sim, decision))

    def _start(self, decision, at):
        if self._since is None:
            return
        window = min(WINDOW_S, at - self._since)
        if window >= STATE_EVERY_S:
            self._open[decision] = {"at": at, "window": window, "params": []}

    def _finish_due(self):
        for decision, entry in list(self._open.items()):
            at, window = entry["at"], entry["window"]
            if self._now <= at + window:
                continue
            del self._open[decision]
            scope = self._scope(entry["params"])
            before = self._measure(scope, at - window, at)
            after = self._measure(scope, at, at + window)
            confounded = any(
                other != decision and at - window < ts <= at + window for ts, other in self._changes
            )
            self._publish(OutcomeMeasure(
                source="world", ts_sim=at + window, decision_id=decision, window_s=window,
                before=before, after=after, predicted=self._predicted.pop(decision, {}),
                verdict=_verdict(before, after), confounded=confounded,
            ))

    def _scope(self, all_params):
        """Segments the actions touch; None means every segment."""
        segments, junctions = set(), set()
        for params in all_params:
            for names, found in ((SEGMENT_PARAMS, segments), (JUNCTION_PARAMS, junctions)):
                for name in names:
                    value = params.get(name, [])
                    found.update([value] if isinstance(value, str) else value)
        for junction in junctions:
            for state in self._road_states[-1:]:
                if junction in state.junctions:
                    segments.update(state.junctions[junction].approach_queues)
        return segments or None

    def _measure(self, scope, start, end):
        """Metrics over the road states in (start, end]."""
        states = [m for m in self._road_states if start < m.ts_sim <= end]
        speeds, queues, worst = [], [], 0
        for message in states:
            seen = [
                s for name, s in message.segments.items()
                if (scope is None or name in scope) and message.ts_sim - s.last_update <= STALE_S
            ]
            known = [s.speed_mps for s in seen if s.speed_mps is not None]
            if known:
                speeds.append(sum(known) / len(known))
            counted = [s.queue_veh for s in seen if s.queue_veh is not None]
            if counted:
                queues.append(sum(counted))
                worst = max(worst, max(counted))
        conflicts = sum(
            s.conflict_count
            for m in self._conflicts if start < m.ts_sim <= end
            for s in m.segments if scope is None or s.segment_id in scope
        )
        found = {"samples": len(states), "conflicts": conflicts}
        if speeds:
            found["speed_mps"] = sum(speeds) / len(speeds)
        if queues:
            found["mean_queue_veh"] = sum(queues) / len(queues)
            found["queue_veh"] = worst
        return found

    def _forget(self):
        """Drop history no window can reach any more."""
        keep = min([e["at"] - e["window"] for e in self._open.values()] + [self._now - WINDOW_S])
        self._road_states = [m for m in self._road_states if m.ts_sim > keep]
        self._conflicts = [m for m in self._conflicts if m.ts_sim > keep]
        self._changes = [c for c in self._changes if c[0] > keep]


def _verdict(before, after):
    """better or worse by how many metrics moved by more than the tolerance each way."""
    score = 0
    for name, direction in BETTER_WHEN.items():
        if name not in before or name not in after:
            continue
        change = after[name] - before[name]
        if abs(change) > SETTINGS["tolerance"] * max(abs(before[name]), SETTINGS["floor"][name]):
            score += direction if change > 0 else -direction
    return "better" if score > 0 else "worse" if score < 0 else "same"
