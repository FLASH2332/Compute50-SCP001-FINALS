"""What every action family shares."""

import hashlib

from world.network import CONFIG

SETTINGS = CONFIG["executor"]


class Refused(Exception):
    """The command cannot be applied; the message says why."""


class Running:
    """An accepted action.

    The constructor validates and raises Refused without touching the simulation.
    """

    revertible = True

    def __init__(self, ctx, command):
        self.ctx = ctx
        self.command = command
        self.params = command.action.params
        self.id = command.action.action_id
        self.ends_at = ctx.now + command.action.ttl_s
        self.claims = set()
        self.done = False

    def start(self):
        """Take effect, or begin waiting to."""
        self.ctx.report(self, "applied")

    def step(self):
        pass

    def carried(self):
        """Re-apply what a saved simulation state forgets; called in a look-ahead copy."""

    def stop(self, status, detail=""):
        """Undo the effect and report `status`."""
        self.finish(status, detail)

    def finish(self, status=None, detail=""):
        self.done = True
        if status:
            self.ctx.report(self, status, detail)


def chosen(share, *key):
    """A repeatable yes for about `share` of keys."""
    digest = hashlib.sha256(":".join(map(str, key)).encode()).digest()
    return int.from_bytes(digest[:4], "big") < share * 2**32


def segment(conn, segment_id):
    if segment_id.startswith(":") or segment_id not in conn.edge.getIDList():
        raise Refused(f"unknown segment {segment_id!r}")
    return segment_id


def junction(conn, junction_id):
    if junction_id not in conn.trafficlight.getIDList():
        raise Refused(f"unknown junction {junction_id!r}")
    return junction_id


def lane_open(conn, lane_id, vehicle_class="passenger"):
    allowed = conn.lane.getAllowed(lane_id)
    if allowed:
        return vehicle_class in allowed
    return vehicle_class not in conn.lane.getDisallowed(lane_id)


def lanes(conn, segment_id):
    return [f"{segment_id}_{i}" for i in range(conn.edge.getLaneNumber(segment_id))]
