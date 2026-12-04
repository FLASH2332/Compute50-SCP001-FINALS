"""Speed advisory, variable speed limit and signs. Only compliant drivers react."""

from world.actions.base import SETTINGS, Running, chosen, segment


class SpeedLimit(Running):
    def __init__(self, ctx, command):
        super().__init__(ctx, command)
        self._setup(self.params["segments"], self.params.get("speed_kmh", self.params.get("limit_kmh")))
        self.claims = {f"speed:{s}" for s in self.segments}

    def _setup(self, segments, kmh):
        self.segments = {segment(self.ctx.conn, s) for s in segments}
        self.speed = float(kmh) / 3.6
        if self.speed <= 0:
            raise ValueError("speed must be positive")
        self.slowed = {}  # vehicle id -> its own maximum speed

    def step(self):
        vehicles = self.ctx.conn.vehicle
        present = set(vehicles.getIDList())
        for vehicle in list(self.slowed):
            if vehicle not in present:
                del self.slowed[vehicle]
                continue
            road = vehicles.getRoadID(vehicle)
            if not road.startswith(":") and road not in self.segments:
                vehicles.setMaxSpeed(vehicle, self.slowed.pop(vehicle))
        for s in sorted(self.segments):
            for vehicle in self.ctx.conn.edge.getLastStepVehicleIDs(s):
                if vehicle not in self.slowed and chosen(self.ctx.compliance, self.id, vehicle):
                    self.slowed[vehicle] = vehicles.getMaxSpeed(vehicle)
                    vehicles.setMaxSpeed(vehicle, min(self.slowed[vehicle], self.speed))

    def stop(self, status, detail=""):
        present = set(self.ctx.conn.vehicle.getIDList())
        for vehicle, speed in self.slowed.items():
            if vehicle in present:
                self.ctx.conn.vehicle.setMaxSpeed(vehicle, speed)
        self.slowed = {}
        self.finish(status, detail)


class Sign(SpeedLimit):
    """A roadside message; `sign_id` is the segment it stands on.

    The sign changes behaviour only if its slots carry a `speed_kmh`.
    """

    def __init__(self, ctx, command):
        Running.__init__(self, ctx, command)
        sign = segment(ctx.conn, self.params["sign_id"])
        kmh = self.params.get("slots", {}).get("speed_kmh")
        self._setup([sign] if kmh else [], kmh or 1)
        self.claims = {f"sign:{sign}"}
