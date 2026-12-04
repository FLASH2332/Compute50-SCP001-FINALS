"""Signal retime and green corridor. Neither ever skips or shortens yellow or all-red."""

from world.actions.base import SETTINGS, Refused, Running, junction


def is_green(state):
    return "g" in state.lower() and "y" not in state


def _logic(conn, junction_id, program_id):
    return next(p for p in conn.trafficlight.getAllProgramLogics(junction_id) if p.programID == program_id)


class SignalRetime(Running):
    """Changes green durations. Programs are swapped only as a new cycle starts."""

    def __init__(self, ctx, command):
        super().__init__(ctx, command)
        conn = ctx.conn
        self.junction = junction(conn, self.params["junction_id"])
        self.ends_at = min(self.ends_at, ctx.now + float(self.params["duration_s"]))
        self.claims = {f"junction:{self.junction}"}
        self.original = conn.trafficlight.getProgram(self.junction)
        logic = _logic(conn, self.junction, self.original)
        deltas = {int(k): float(v) for k, v in self.params["green_deltas"].items()}
        for index, delta in deltas.items():
            if not 0 <= index < len(logic.phases) or not is_green(logic.phases[index].state):
                raise Refused(f"phase {index} is not a green phase")
            if logic.phases[index].duration + delta < 1:
                raise Refused(f"phase {index} would have no green left")
        # plain values, not a TraCI Logic: a look-ahead copy installs it through libsumo
        self.program = f"retime-{self.id}"
        self.program_type = logic.type
        self.new_phases = [(p.duration + deltas.get(i, 0), p.state) for i, p in enumerate(logic.phases)]
        self.installed = False
        self.ending = None
        self.phase = conn.trafficlight.getPhase(self.junction)

    def start(self):
        pass  # reported once the new program is running

    def step(self):
        tl = self.ctx.conn.trafficlight
        previous, self.phase = self.phase, tl.getPhase(self.junction)
        if not (self.phase == 0 and previous != 0):
            return
        if self.ending:
            self._switch(self.original)
            self.finish(*self.ending)
        elif not self.installed:
            phases = [tl.Phase(d, state, d, d) for d, state in self.new_phases]
            tl.setProgramLogic(self.junction, tl.Logic(self.program, self.program_type, 0, phases))
            self._switch(self.program)
            self.installed = True
            self.ctx.report(self, "applied")

    def stop(self, status, detail=""):
        if self.installed:
            self.ending = self.ending or (status, detail)
        else:
            self.finish(status, detail)

    def _switch(self, program_id):
        tl = self.ctx.conn.trafficlight
        tl.setProgram(self.junction, program_id)
        tl.setPhase(self.junction, 0)
        self.phase = 0


class GreenCorridor(Running):
    """Brings greens early or holds them ahead of one vehicle, then lets go.

    It only lengthens or ends green phases, so the program order is untouched.
    """

    def __init__(self, ctx, command):
        super().__init__(ctx, command)
        conn = ctx.conn
        self.vehicle = self.params["vehicle_id"]
        self.max_hold = float(self.params["max_hold_s"])
        if self.vehicle not in conn.vehicle.getIDList():
            raise Refused(f"vehicle {self.vehicle!r} is not in the network")
        wanted = [junction(conn, j) for j in self.params["junction_ids"]]
        ahead = self._ahead()
        self.waiting = [j for j in wanted if j in ahead]
        if not self.waiting:
            raise Refused("the vehicle has already passed these junctions")
        self.claims = {f"junction:{j}" for j in self.waiting}
        self.since = {}

    def _ahead(self):
        """junction id -> (link index, distance) for the next pass through it."""
        found = {}
        for junction_id, link, distance, _ in self.ctx.conn.vehicle.getNextTLS(self.vehicle):
            found.setdefault(junction_id, (link, distance))
        return found

    def step(self):
        if self.vehicle not in self.ctx.conn.vehicle.getIDList():
            return self.finish("reverted", "corridor released: vehicle left the network")
        ahead = self._ahead()
        for junction_id in list(self.waiting):
            if junction_id not in ahead:
                self._release(junction_id)  # passed, or now going another way
                continue
            link, distance = ahead[junction_id]
            if distance > SETTINGS["preempt_distance_m"]:
                continue
            if self.ctx.now - self.since.setdefault(junction_id, self.ctx.now) >= self.max_hold:
                self._release(junction_id)
                continue
            self._preempt(junction_id, link)
        if not self.waiting:
            self.finish("reverted", "corridor released")

    def _release(self, junction_id):
        self.waiting.remove(junction_id)
        self.claims.discard(f"junction:{junction_id}")

    def _preempt(self, junction_id, link):
        tl = self.ctx.conn.trafficlight
        state = tl.getRedYellowGreenState(junction_id)
        if not is_green(state):
            return  # yellow and all-red run their full time
        if state[link] in "gG":
            if tl.getNextSwitch(junction_id) - self.ctx.now < 3:
                tl.setPhaseDuration(junction_id, 3)
        elif tl.getSpentDuration(junction_id) >= SETTINGS["min_green_s"]:
            tl.setPhaseDuration(junction_id, 0)
