"""A6: the executor applies and reverts the Guard's commands in the simulation."""

import heapq

import pytest
import sumolib

from world.bridge import World
from world.executor import Executor
from world.messages import Action, ExecCommand
from world.network import NET_FILE, load_network_info

SARJAPURA = "cluster_13058420509_2571434008_308915752_6137597661"  # greens: phases 0 and 4


@pytest.fixture(scope="module")
def info():
    return load_network_info()


@pytest.fixture(scope="module")
def net():
    return sumolib.net.readNet(str(NET_FILE))


class Rig:
    def __init__(self, seed=1, **options):
        self.messages = []
        self.world = World(publish=self.messages.append)
        self.executor = Executor(publish=self.messages.append, **options)
        self.executor.attach(self.world)
        self.world.start(seed=seed, scenario="offpeak")

    @property
    def conn(self):
        return self.world.conn

    def run(self, seconds):
        for _ in range(seconds):
            self.world.step()
        return self

    def send(self, kind, params, action_id="a1", ttl_s=600, source="guard",
             authorised_by="auto", op="apply", expires_at_sim=None):
        self.executor.handle(ExecCommand(
            source=source, ts_sim=self.world.ts_sim, decision_id="d1",
            authorised_by=authorised_by, op=op, expires_at_sim=expires_at_sim,
            action=Action(kind=kind, action_id=action_id, ttl_s=ttl_s, incident_id="i1", params=params),
        ))

    def results(self, action_id="a1"):
        return [m for m in self.messages if m.type == "exec.result" and m.action_id == action_id]

    def statuses(self, action_id="a1"):
        return [m.status for m in self.results(action_id)]

    def program(self, junction=SARJAPURA):
        current = self.conn.trafficlight.getProgram(junction)
        logic = next(p for p in self.conn.trafficlight.getAllProgramLogics(junction) if p.programID == current)
        return current, [(p.state, p.duration) for p in logic.phases]


@pytest.fixture
def rig():
    made = []

    def make(**options):
        made.append(Rig(**options))
        return made[-1]

    yield make
    for r in made:
        r.world.close()


def retime(junction=SARJAPURA):
    return {"junction_id": junction, "green_deltas": {"0": 10, "4": -10}, "duration_s": 600}


def passenger_lanes(net, segment_id):
    return [lane.getID() for lane in net.getEdge(segment_id).getLanes() if lane.allows("passenger")]


def alternative(net, start, goal, banned):
    """Shortest edge list from start to goal that avoids the banned edges."""
    queue, seen = [(0.0, start, [start])], set()
    while queue:
        cost, edge_id, path = heapq.heappop(queue)
        if edge_id == goal:
            return path
        if edge_id in seen:
            continue
        seen.add(edge_id)
        for nxt in net.getEdge(edge_id).getOutgoing():
            if nxt.getID() not in banned and nxt.allows("passenger"):
                heapq.heappush(queue, (cost + nxt.getLength(), nxt.getID(), path + [nxt.getID()]))
    return None


def demo_route(r, info):
    return list(r.conn.simulation.findRoute(*info.demo_od, vType="car").edges)


def add_vehicle(r, vehicle, route, type_id="car"):
    r.conn.route.add(f"route-{vehicle}", route)
    r.conn.vehicle.add(vehicle, f"route-{vehicle}", typeID=type_id, departLane="best")


def add_ambulance(r, info):
    r.conn.vehicletype.copy("car", "ambulance")
    r.conn.vehicletype.setVehicleClass("ambulance", "emergency")
    add_vehicle(r, "amb", demo_route(r, info), "ambulance")
    r.run(1)
    junctions = list(dict.fromkeys(t[0] for t in r.conn.vehicle.getNextTLS("amb")))
    assert len(junctions) >= 2
    return junctions


def corridor(junctions, max_hold_s=60):
    return {"vehicle_id": "amb", "junction_ids": junctions, "max_hold_s": max_hold_s}


# Command checks

def test_command_from_non_guard_refused(rig):
    r = rig().run(2)
    before = r.program()
    r.send("SIGNAL_RETIME", retime(), source="coordinator")
    r.run(120)
    assert r.statuses() == ["refused"]
    assert r.program() == before


def test_expired_command_refused(rig):
    r = rig().run(10)
    r.send("SIGNAL_RETIME", retime(), expires_at_sim=r.world.ts_sim - 1)
    r.run(120)
    assert r.statuses() == ["refused"]
    assert "expired" in r.results()[0].detail


def test_duplicate_action_id_applied_once(rig):
    r = rig().run(2)
    r.send("SIGNAL_RETIME", retime())
    r.send("SIGNAL_RETIME", retime())
    r.run(120)
    assert sorted(r.statuses()) == ["applied", "refused"]
    assert any("already handled" in m.detail for m in r.results())
    assert r.program()[1][0][1] == 45  # +10 once, not twice


@pytest.mark.parametrize("kind, params", [
    ("SIGNAL_RETIME", {"junction_id": "nope", "green_deltas": {"0": 5}, "duration_s": 60}),
    ("SIGNAL_RETIME", {"junction_id": SARJAPURA, "green_deltas": {"2": 5}, "duration_s": 60}),  # yellow
    ("SIGNAL_RETIME", {"junction_id": SARJAPURA, "green_deltas": {"0": -35}, "duration_s": 60}),
    ("LANE_CLOSURE", {"segment": "nope", "lane": 0, "until": 99999}),
    ("LANE_REVERSAL", {"segment": "nope", "lane": 0, "until": 99999}),
    ("OPEN_ALL_SIGNALS", {}),
    ("DIVERSION", {}),
])
def test_invalid_command_refused_without_stopping_the_sim(rig, kind, params):
    r = rig().run(2)
    r.send(kind, params)
    r.run(3)
    assert r.statuses() == ["refused"]
    assert r.results()[0].detail
    assert r.executor.active() == []


# Signal retime

def test_retime_changes_greens_at_the_next_cycle_boundary(rig):
    r = rig().run(10)
    before = r.program()
    r.send("SIGNAL_RETIME", retime())
    assert r.program() == before and r.statuses() == []
    for _ in range(100):
        previous = r.conn.trafficlight.getPhase(SARJAPURA)
        r.run(1)
        if r.statuses():
            break
    assert r.statuses() == ["applied"]
    assert (previous, r.conn.trafficlight.getPhase(SARJAPURA)) == (7, 0)
    durations = [d for _, d in r.program()[1]]
    assert (durations[0], durations[4]) == (45, 25)
    assert [s for s, _ in r.program()[1]] == [s for s, _ in before[1]]
    assert [a["action_id"] for a in r.executor.active()] == ["a1"]


def test_revert_restores_exact_previous_program(rig):
    r = rig().run(2)
    before = r.program()
    r.send("SIGNAL_RETIME", retime())
    r.run(100)
    assert r.program() != before
    r.send("SIGNAL_RETIME", retime(), op="revert")
    r.run(120)
    assert r.statuses() == ["applied", "reverted"]
    assert r.program() == before
    assert r.executor.active() == []


def test_conflicting_active_action_on_same_junction_refused(rig):
    r = rig().run(2)
    r.send("SIGNAL_RETIME", retime(), action_id="a1")
    r.send("SIGNAL_RETIME", retime(), action_id="a2")
    r.run(2)
    assert r.statuses("a2") == ["refused"]
    assert "a1" in r.results("a2")[0].detail


# Expiry

def test_ttl_expiry_reverts(rig, net, info):
    r = rig().run(2)
    segment = info.demo_od[0]
    lane = passenger_lanes(net, segment)[0]
    before = (r.conn.lane.getAllowed(lane), r.conn.lane.getDisallowed(lane))
    index = int(lane.rsplit("_", 1)[1])
    r.send("LANE_CLOSURE", {"segment": segment, "lane": index, "until": r.world.ts_sim + 999}, ttl_s=20)
    assert r.statuses() == ["applied"]
    assert (r.conn.lane.getAllowed(lane), r.conn.lane.getDisallowed(lane)) != before
    r.run(19)
    assert r.statuses() == ["applied"]
    r.run(2)
    assert r.statuses() == ["applied", "expired"]
    assert (r.conn.lane.getAllowed(lane), r.conn.lane.getDisallowed(lane)) == before


# Green corridor

def phase_log(r, junctions, seconds):
    log = {j: [] for j in junctions}
    for _ in range(seconds):
        r.run(1)
        for j in junctions:
            log[j].append(r.conn.trafficlight.getPhase(j))
    return log


def runs(sequence):
    """(phase index, seconds) for each unbroken stretch."""
    out = []
    for phase in sequence:
        if out and out[-1][0] == phase:
            out[-1][1] += 1
        else:
            out.append([phase, 1])
    return out


def test_corridor_never_skips_yellow_or_all_red(rig, info):
    r = rig().run(30)
    junctions = add_ambulance(r, info)
    programs = {j: r.program(j)[1] for j in junctions}
    baseline = rig().run(30)
    add_ambulance(baseline, info)

    r.send("GREEN_CORRIDOR", corridor(junctions))
    assert r.statuses()[:1] == ["applied"]
    log = phase_log(r, junctions, 300)

    assert log != phase_log(baseline, junctions, 300)  # it did pre-empt something
    for junction, sequence in log.items():
        phases = programs[junction]
        stretches = runs(sequence)
        for (phase, _), (following, _) in zip(stretches, stretches[1:]):
            assert following == (phase + 1) % len(phases), junction
        for phase, seconds in stretches[1:-1]:
            state, duration = phases[phase]
            if "g" not in state.lower() or "y" in state:
                assert seconds >= duration, (junction, state)
            else:
                assert seconds >= min(10, duration), (junction, state)


def test_corridor_releases_when_the_vehicle_is_gone(rig, info):
    r = rig().run(30)
    junctions = add_ambulance(r, info)
    r.send("GREEN_CORRIDOR", corridor(junctions))
    r.run(10)
    r.conn.vehicle.remove("amb")
    r.run(2)
    assert r.statuses() == ["applied", "reverted"]
    assert "released" in r.results()[-1].detail
    assert r.executor.active() == []


def test_corridor_releases_a_junction_the_vehicle_no_longer_heads_for(rig, info):
    r = rig().run(30)
    junctions = add_ambulance(r, info)
    r.send("GREEN_CORRIDOR", corridor(junctions))
    r.run(2)
    r.conn.vehicle.setRoute("amb", [r.conn.vehicle.getRoadID("amb")])
    r.run(2)
    assert r.statuses()[-1] == "reverted"
    assert r.executor.active() == []


def test_corridor_hold_is_bounded(rig, info):
    r = rig().run(30)
    junctions = add_ambulance(r, info)
    r.conn.vehicle.setSpeed("amb", 0)  # stuck short of the junction
    r.send("GREEN_CORRIDOR", corridor(junctions[:1], max_hold_s=20))
    log = phase_log(r, junctions[:1], 200)[junctions[0]]
    assert len(set(log[-100:])) > 2  # the signal is cycling again
    assert "reverted" in r.statuses()


def test_corridor_for_junctions_already_passed_is_refused(rig, info):
    r = rig().run(30)
    junctions = add_ambulance(r, info)
    others = [j for j in info.junctions if j not in junctions]
    r.send("GREEN_CORRIDOR", corridor(others[:2]))
    assert r.statuses() == ["refused"]
    assert "passed" in r.results()[0].detail


# Diversion

def diversion_setup(r, net, info):
    route = demo_route(r, info)
    blocked = route[len(route) // 2]
    other = alternative(net, route[0], route[-1], banned={blocked})
    via = next(e for e in other if e not in route)
    return route, blocked, via


def test_diversion_reroutes_matching_vehicles_and_stops_on_revert(rig, net, info):
    r = rig().run(2)
    route, blocked, via = diversion_setup(r, net, info)
    params = {"from_segment": blocked, "via": [via], "share": 1.0, "classes": ["passenger"], "until": 99999}
    r.send("DIVERSION", params)
    add_vehicle(r, "car1", route)
    add_vehicle(r, "bus1", route, "bus")
    r.run(5)
    assert via in r.conn.vehicle.getRoute("car1") and blocked not in r.conn.vehicle.getRoute("car1")
    assert r.conn.vehicle.getRoute("car1")[-1] == route[-1]
    assert blocked in r.conn.vehicle.getRoute("bus1")  # class not in the action
    r.send("DIVERSION", params, op="revert")
    add_vehicle(r, "car2", route)
    r.run(5)
    assert blocked in r.conn.vehicle.getRoute("car2")
    assert r.statuses() == ["applied", "reverted"]


def test_diversion_share_zero_moves_nobody(rig, net, info):
    r = rig().run(2)
    route, blocked, via = diversion_setup(r, net, info)
    r.send("DIVERSION", {"from_segment": blocked, "via": [via], "share": 0.0, "classes": ["passenger"], "until": 99999})
    add_vehicle(r, "car1", route)
    r.run(5)
    assert blocked in r.conn.vehicle.getRoute("car1")


def test_diversion_onto_a_closed_road_refused(rig, net, info):
    r = rig().run(2)
    _, blocked, via = diversion_setup(r, net, info)
    for n, lane in enumerate(passenger_lanes(net, via)):
        r.send("LANE_CLOSURE", {"segment": via, "lane": int(lane.rsplit("_", 1)[1]), "until": 99999}, action_id=f"close{n}")
    r.send("DIVERSION", {"from_segment": blocked, "via": [via], "share": 0.5, "classes": ["passenger"], "until": 99999})
    assert r.statuses() == ["refused"]
    assert "closed" in r.results()[0].detail


# Speed advisory

def test_speed_advisory_slows_compliant_vehicles_until_reverted(rig, info):
    r = rig(compliance=1.0).run(2)
    route = demo_route(r, info)
    add_vehicle(r, "car1", route)
    r.run(1)
    usual = r.conn.vehicle.getMaxSpeed("car1")
    params = {"segments": route[:8], "speed_kmh": 18}
    r.send("SPEED_ADVISORY", params)
    r.run(2)
    assert r.conn.vehicle.getMaxSpeed("car1") == pytest.approx(5.0)
    r.send("SPEED_ADVISORY", params, op="revert")
    assert r.conn.vehicle.getMaxSpeed("car1") == pytest.approx(usual)


# Dispatch and reset

def test_dispatch_needs_an_operator(rig, info):
    r = rig().run(2)
    params = {"service": "ambulance", "location": info.demo_od[1], "note": "crash"}
    r.send("DISPATCH_RECOMMEND", params, action_id="a1", authorised_by="auto")
    r.send("DISPATCH_RECOMMEND", params, action_id="a2", authorised_by="operator:asha")
    r.run(3)
    assert r.statuses("a1") == ["refused"]
    assert r.statuses("a2") == ["applied"]
    units = [v for v in r.conn.vehicle.getIDList() if r.conn.vehicle.getVehicleClass(v) == "emergency"]
    assert units == ["unit-a2"]
    assert r.conn.vehicle.getRoute("unit-a2")[-1] == info.demo_od[1]


def test_world_reset_forgets_actions(rig):
    r = rig().run(2)
    r.send("SIGNAL_RETIME", retime())
    r.run(5)
    r.world.reset()
    assert r.executor.active() == []
    r.messages.clear()
    r.run(2)
    r.send("SIGNAL_RETIME", retime())
    r.run(100)
    assert r.statuses() == ["applied"]
