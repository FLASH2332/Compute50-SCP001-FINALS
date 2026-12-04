"""Lane closure. Lane reversal is not supported."""

from world.actions.base import Refused, Running, lane_open, segment


class LaneClosure(Running):
    def __init__(self, ctx, command):
        super().__init__(ctx, command)
        conn = ctx.conn
        segment_id = segment(conn, self.params["segment"])
        index = int(self.params["lane"])
        if not 0 <= index < conn.edge.getLaneNumber(segment_id):
            raise Refused(f"segment {segment_id!r} has no lane {index}")
        self.lane = f"{segment_id}_{index}"
        if not lane_open(conn, self.lane):
            raise Refused(f"lane {self.lane} is already closed")
        self.ends_at = min(self.ends_at, float(self.params["until"]))
        self.claims = {f"lane:{self.lane}"}

    def start(self):
        lane = self.ctx.conn.lane
        self.before = (lane.getAllowed(self.lane), lane.getDisallowed(self.lane))
        lane.setAllowed(self.lane, ["authority"])
        super().start()

    def stop(self, status, detail=""):
        allowed, disallowed = self.before
        if allowed:
            self.ctx.conn.lane.setAllowed(self.lane, allowed)
        else:
            self.ctx.conn.lane.setDisallowed(self.lane, disallowed)
        self.finish(status, detail)


class LaneReversal(Running):
    def __init__(self, ctx, command):
        raise Refused("lane reversal is not supported by this simulation")
