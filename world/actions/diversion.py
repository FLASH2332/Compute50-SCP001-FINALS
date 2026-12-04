"""Diversion: send a share of traffic around `from_segment` by way of `via`."""

from world.actions.base import SETTINGS, Refused, Running, chosen, lane_open, lanes, segment
from world.sumo_env import sim_errors


class Diversion(Running):
    def __init__(self, ctx, command):
        super().__init__(ctx, command)
        conn = ctx.conn
        self.avoid = segment(conn, self.params["from_segment"])
        self.via = [segment(conn, s) for s in self.params["via"]]
        self.share = float(self.params["share"])
        self.classes = set(self.params["classes"])
        self.ends_at = min(self.ends_at, float(self.params["until"]))
        if not self.via or not 0 <= self.share <= 1:
            raise Refused("a diversion needs a via route and a share from 0 to 1")
        for s in self.via:
            if not any(lane_open(conn, lane) for lane in lanes(conn, s)):
                raise Refused(f"target road {s!r} is closed")
        self.claims = {f"diversion:{self.avoid}"}
        self.seen = set()
        self.rerouted = set()

    def carried(self):
        """A saved state keeps the new routes but not the steering that made them."""
        vehicles = self.ctx.conn.vehicle
        for vehicle in sorted(self.rerouted & set(vehicles.getIDList())):
            vehicles.setAdaptedTraveltime(vehicle, self.avoid, 1e6)
            vehicles.setVia(vehicle, self.via)

    def step(self):
        vehicles = self.ctx.conn.vehicle
        moved = 0
        for vehicle in vehicles.getIDList():
            if moved >= SETTINGS["reroutes_per_step"]:
                break
            if vehicle in self.seen or vehicles.getRoadID(vehicle).startswith(":"):
                continue
            self.seen.add(vehicle)
            if vehicles.getVehicleClass(vehicle) not in self.classes:
                continue
            ahead = vehicles.getRoute(vehicle)[max(vehicles.getRouteIndex(vehicle), 0) + 1:]
            if self.avoid in ahead and chosen(self.share, self.id, vehicle):
                moved += self._reroute(vehicle)

    def _reroute(self, vehicle):
        vehicles = self.ctx.conn.vehicle
        original = vehicles.getRoute(vehicle)[max(vehicles.getRouteIndex(vehicle), 0):]
        try:
            vehicles.setAdaptedTraveltime(vehicle, self.avoid, 1e6)
            vehicles.setVia(vehicle, self.via)
            vehicles.rerouteTraveltime(vehicle, False)
        except sim_errors():
            vehicles.setVia(vehicle, [])
            vehicles.setRoute(vehicle, original)  # no way round for this vehicle
            return 0
        self.rerouted.add(vehicle)
        return 1
