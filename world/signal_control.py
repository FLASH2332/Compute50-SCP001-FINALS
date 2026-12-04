"""Baseline signal controllers for the benchmark. None skips or shortens yellow or all-red.

Each has `start(world)` once and `step(world)` after every simulation step.
"""

from world.actions.base import SETTINGS
from world.actions.signals import is_green
from world.executor import Executor
from world.messages import Action, ExecCommand
from world.network import CONFIG

MIN_GREEN_S = SETTINGS["min_green_s"]
MAX_GREEN_S = CONFIG["benchmark"]["max_green_s"]


class FixedTime:
    """The programs built into the network."""

    def start(self, world):
        pass

    def step(self, world):
        pass


class Actuated(FixedTime):
    """SUMO's actuated control: greens stretch while vehicles keep arriving."""

    def start(self, world):
        tl = world.conn.trafficlight
        for junction in tl.getIDList():
            current = tl.getProgram(junction)
            logic = next(x for x in tl.getAllProgramLogics(junction) if x.programID == current)
            phases = [
                tl.Phase(p.duration, p.state, MIN_GREEN_S, MAX_GREEN_S) if is_green(p.state)
                else tl.Phase(p.duration, p.state, p.duration, p.duration)
                for p in logic.phases
            ]
            tl.setProgramLogic(junction, tl.Logic("benchmark-actuated", 3, 0, phases))
            tl.setProgram(junction, "benchmark-actuated")


class MaxPressure(FixedTime):
    """Max-pressure within the program's phase order: hold the green while it has the most
    pressure (halting vehicles coming in minus halting on the way out), otherwise end it."""

    def start(self, world):
        tl = world.conn.trafficlight
        self.greens = {}  # junction -> [(state, incoming lanes, outgoing lanes)]
        for junction in tl.getIDList():
            links = tl.getControlledLinks(junction)
            current = tl.getProgram(junction)
            logic = next(x for x in tl.getAllProgramLogics(junction) if x.programID == current)
            found = []
            for phase in logic.phases:
                if is_green(phase.state):
                    served = [c for i, c in enumerate(links) if phase.state[i] in "gG"]
                    found.append((
                        phase.state,
                        sorted({lane for group in served for lane, _, _ in group}),
                        sorted({lane for group in served for _, lane, _ in group}),
                    ))
            self.greens[junction] = found

    def step(self, world):
        tl, lane = world.conn.trafficlight, world.conn.lane
        for junction, greens in self.greens.items():
            state = tl.getRedYellowGreenState(junction)
            if not is_green(state) or len(greens) < 2:
                continue
            spent = tl.getSpentDuration(junction)
            if spent < MIN_GREEN_S:
                continue
            pressure = [
                (green, sum(map(lane.getLastStepHaltingNumber, into)) - sum(map(lane.getLastStepHaltingNumber, out)))
                for green, into, out in greens
            ]
            current = max((p for green, p in pressure if green == state), default=None)
            if current is None:
                continue
            others = max((p for green, p in pressure if green != state), default=current)
            tl.setPhaseDuration(junction, 2 if current >= others and spent < MAX_GREEN_S else 0)


class GreenCorridor(FixedTime):
    """Fixed time, plus the executor's GREEN_CORRIDOR for each emergency vehicle that appears."""

    def start(self, world):
        self.executor = Executor(publish=lambda message: None)
        self.executor.attach(world)
        self.served = set()

    def step(self, world):
        vehicles = world.conn.vehicle
        for vehicle in vehicles.getIDList():
            if vehicle in self.served or vehicles.getVehicleClass(vehicle) != "emergency":
                continue
            self.served.add(vehicle)
            junctions = list(dict.fromkeys(t[0] for t in vehicles.getNextTLS(vehicle)))
            if junctions:
                self.executor.handle(ExecCommand(
                    source="guard", ts_sim=world.ts_sim, decision_id="benchmark", authorised_by="auto",
                    action=Action(kind="GREEN_CORRIDOR", action_id=f"corridor-{vehicle}", ttl_s=900,
                                  params={"vehicle_id": vehicle, "junction_ids": junctions, "max_hold_s": 90}),
                ))


CONTROLLERS = {
    "fixed_time": FixedTime,
    "actuated": Actuated,
    "max_pressure": MaxPressure,
    "green_corridor": GreenCorridor,
}
