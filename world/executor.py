"""Applies the Guard's commands to the simulation and undoes them."""

from world.actions import KINDS, Refused
from world.actions.base import SETTINGS
from world.messages import ExecResult
from world.sumo_env import sim_errors


class Executor:
    def __init__(self, publish, compliance=None):
        self._publish = publish
        self.compliance = SETTINGS["compliance_share"] if compliance is None else compliance
        self.conn = None
        self.now = 0.0
        self.reset()

    def attach(self, world):
        self.conn = None
        self._world = world
        world.on_start(lambda _: self.reset())
        world.on_step(self.on_step)

    def reset(self):
        self._running = {}  # action id -> Running
        self._seen = set()

    def active(self):
        return [
            {"action_id": a.id, "kind": a.command.action.kind,
             "incident_id": a.command.action.incident_id, "expires_at_sim": a.ends_at}
            for a in self._running.values()
        ]

    def action(self, action_id):
        """The running action with this id, or None."""
        return self._running.get(action_id)

    def copy_actions(self):
        """The active actions without their link to this executor, for a look-ahead copy."""
        return {
            "seen": set(self._seen),
            "running": [(type(a), {k: v for k, v in vars(a).items() if k != "ctx"}) for a in self._running.values()],
        }

    def adopt_actions(self, copied, now):
        """Carry on with actions from `copy_actions` (in a look-ahead copy of the simulation)."""
        self._use(self._world)
        self.now = now
        self._seen = set(copied["seen"])
        for kind, state in copied["running"]:
            action = kind.__new__(kind)
            vars(action).update(state, ctx=self)
            self._running[action.id] = action
            self._guarded(action, action.carried)

    def handle(self, command):
        """Consume one exec.command."""
        self._use(self._world)
        action_id = command.action.action_id
        if command.source != "guard":
            return self._result(command, "refused", f"only the guard may command, not {command.source!r}")
        if command.op == "revert":
            return self._revert(command)
        if action_id in self._seen:
            return self._result(command, "refused", "already handled")
        if command.expires_at_sim is not None and self.now > command.expires_at_sim:
            return self._result(command, "refused", "command expired")
        kind = KINDS.get(command.action.kind)
        if kind is None:
            return self._result(command, "refused", f"unknown action kind {command.action.kind!r}")
        try:
            action = kind(self, command)
            for other in self._running.values():
                if action.claims & other.claims:
                    raise Refused(f"conflicts with active action {other.id}")
        except Refused as reason:
            return self._result(command, "refused", str(reason))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            return self._result(command, "refused", f"bad parameters: {error!r}")
        self._seen.add(action_id)
        self._running[action_id] = action
        self._guarded(action, action.start)

    def on_step(self, world):
        if world.ts_sim <= self.now and self._running:  # restored from a snapshot
            for action in list(self._running.values()):
                self.report(action, "failed", "simulation restarted from a snapshot")
            self._running = {}
        self._use(world)
        for action in list(self._running.values()):
            if self.now >= action.ends_at:
                self._guarded(action, lambda: action.stop("expired"))
            if not action.done:
                self._guarded(action, action.step)

    def report(self, action, status, detail=""):
        self._result(action.command, status, detail)

    def _use(self, world):
        self.conn, self.now = world.conn, world.ts_sim

    def _revert(self, command):
        action = self._running.get(command.action.action_id)
        if action is None or not action.revertible:
            return self._result(command, "refused", "not an active, revertible action")
        self._guarded(action, lambda: action.stop("reverted"))

    def _guarded(self, action, work):
        """Run part of an action; a TraCI error fails that action, not the simulation."""
        try:
            work()
        except sim_errors() as error:
            action.finish("failed", str(error))
        if action.done:
            self._running.pop(action.id, None)

    def _result(self, command, status, detail=""):
        self._publish(ExecResult(
            source="world", ts_sim=self.now, correlation_id=command.correlation_id,
            action_id=command.action.action_id, decision_id=command.decision_id,
            status=status, detail=detail,
        ))
