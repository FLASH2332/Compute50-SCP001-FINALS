"""Send a response unit, only when an operator says so."""

import json

from traci.exceptions import TraCIException

from world.actions.base import Refused, Running, segment
from world.network import FEATURES_FILE


class Dispatch(Running):
    revertible = False

    def __init__(self, ctx, command):
        super().__init__(ctx, command)
        if not command.authorised_by.startswith("operator:"):
            raise Refused("dispatch needs an operator's authorisation")
        conn = ctx.conn
        self.service = str(self.params["service"])
        self.location = segment(conn, self.params["location"])
        self.type = f"unit-type-{self.service}"
        if self.type not in conn.vehicletype.getIDList():
            conn.vehicletype.copy("car", self.type)
            conn.vehicletype.setVehicleClass(self.type, "emergency")
        self.route = self._route(conn)

    def _route(self, conn):
        """From the first hospital that can reach the location."""
        for origin in json.loads(FEATURES_FILE.read_text(encoding="utf-8"))["hospitals"]:
            if origin == self.location:
                continue
            try:
                edges = conn.simulation.findRoute(origin, self.location, vType=self.type).edges
            except TraCIException:
                continue
            if edges:
                return list(edges)
        raise Refused(f"no route to {self.location!r}")

    def start(self):
        conn = self.ctx.conn
        unit = f"unit-{self.id}"
        conn.route.add(f"route-{unit}", self.route)
        conn.vehicle.add(unit, f"route-{unit}", typeID=self.type, departLane="best")
        conn.vehicle.setParameter(unit, "priority", "1")
        self.finish("applied", f"{self.service} sent")
