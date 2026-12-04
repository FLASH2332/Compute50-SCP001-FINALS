"""A3: sensors, road state, safety conflicts and emergency vehicles."""

import pytest
import sumolib

from world.bridge import World
from world.messages import RoadState, SafetyConflicts
from world.network import NET_FILE, PROFILES, load_network_info
from world.sensors import Sensors
from world.state import level_of_service

BEGIN = PROFILES["offpeak"]


@pytest.fixture(scope="module")
def info():
    return load_network_info()


@pytest.fixture(scope="module")
def net():
    return sumolib.net.readNet(str(NET_FILE))


class Rig:
    """A seeded world with sensors attached and every message recorded."""

    def __init__(self, seed=1, scenario="offpeak", **options):
        self.messages = []
        self.world = World(publish=self.messages.append)
        self.sensors = Sensors(publish=self.messages.append, seed=seed, **options)
        self.sensors.attach(self.world)
        self.world.start(seed=seed, scenario=scenario)

    def run(self, seconds):
        for _ in range(seconds):
            self.world.step()
        return self

    def of(self, kind):
        return [m for m in self.messages if m.type == kind]

    def series(self, segment_id, since=0):
        """road.state entries for one segment, as (message time, state)."""
        return [
            (m.ts_sim, m.segments[segment_id])
            for m in self.of("road.state")
            if m.ts_sim >= since and segment_id in m.segments
        ]


@pytest.fixture
def rig():
    made = []

    def make(**options):
        made.append(Rig(**options))
        return made[-1]

    yield make
    for r in made:
        r.world.close()


@pytest.fixture(scope="module")
def busy_segment():
    """The detected approach that carries the most traffic off-peak."""
    r = Rig()
    r.run(240)
    flow = {s: sum(state.flow_veh_h for _, state in r.series(s)) for s in r.sensors.detected}
    r.world.close()
    return max(sorted(flow), key=flow.get)


def lanes_of(net, segment_id):
    return [lane for lane in net.getEdge(segment_id).getLanes() if lane.allows("passenger")]


def mean(values):
    return sum(values) / len(values)


def test_every_signalised_junction_has_detected_approaches(rig, info):
    r = rig().run(5)
    state = r.of("road.state")[0]
    assert set(state.junctions) == set(info.junctions)
    for junction in state.junctions.values():
        assert junction.approach_queues
        assert set(junction.approach_queues) <= set(r.sensors.detected)
        assert junction.phase >= 0 and junction.elapsed_s >= 0


def test_message_validates(rig, info):
    r = rig().run(30)
    states = r.of("road.state")
    assert [m.ts_sim for m in states] == [BEGIN + n for n in (5, 10, 15, 20, 25, 30)]
    for message in states:
        assert RoadState.model_validate_json(message.model_dump_json()) == message
        assert set(message.segments) <= set(info.segments)
        for segment_id in r.sensors.detected:
            s = message.segments[segment_id]
            assert s.quality == 1 and s.last_update == message.ts_sim
            assert 0 <= s.occupancy <= 1 and s.speed_mps >= 0 and s.density >= 0
            assert s.queue_veh >= 0 and s.los in "ABCDEF"
    conflicts = r.of("safety.conflicts")
    assert [m.ts_sim for m in conflicts] == [BEGIN + 30]
    assert SafetyConflicts.model_validate_json(conflicts[0].model_dump_json()) == conflicts[0]


@pytest.mark.parametrize("ratio, grade", [(1.0, "A"), (0.7, "B"), (0.55, "C"), (0.45, "D"), (0.35, "E"), (0.1, "F")])
def test_level_of_service_from_speed_ratio(ratio, grade):
    assert level_of_service(ratio) == grade


def test_blocked_lane_raises_occupancy_and_lowers_speed(rig, net, busy_segment):
    def observe(blocked):
        r = rig().run(60)
        if blocked:
            for lane in lanes_of(net, busy_segment):
                r.world.conn.lane.setMaxSpeed(lane.getID(), 0.1)
        r.run(240)
        states = [s for _, s in r.series(busy_segment, since=BEGIN + 120)]
        return mean([s.occupancy for s in states]), mean([s.speed_mps for s in states])

    free_occupancy, free_speed = observe(blocked=False)
    occupancy, speed = observe(blocked=True)
    assert occupancy > free_occupancy
    assert speed < 0.5 * free_speed


def test_dropped_detector_lowers_quality_to_zero(rig):
    r = rig().run(30)
    target, other = r.sensors.detected[:2]
    r.sensors.drop(target)
    r.run(30)
    for ts, state in r.series(target, since=BEGIN + 35):
        assert state.quality == 0
        assert state.last_update == BEGIN + 30
        # no data is not the same as an empty road
        assert (state.speed_mps, state.occupancy, state.queue_veh, state.los) == (None, None, None, None)
    assert r.series(other)[-1][1].quality == 1
    r.sensors.restore(target)
    r.run(5)
    assert r.series(target)[-1][1].quality == 1


def test_frozen_detector_keeps_old_last_update(rig, busy_segment):
    r = rig().run(60)
    held = r.series(busy_segment)[-1][1]
    r.sensors.freeze(busy_segment)
    r.run(60)
    for _, state in r.series(busy_segment, since=BEGIN + 65):
        assert state == held
    assert held.last_update == BEGIN + 60


def test_delayed_detector_reports_old_data(rig, busy_segment):
    r = rig()
    r.sensors.delay(busy_segment, 20)
    r.run(90)
    by_time = dict(rig().run(90).series(busy_segment))
    for ts, state in r.series(busy_segment, since=BEGIN + 30):
        assert state.last_update == ts - 20
        assert state == by_time[ts - 20]


def test_noise_changes_speed_and_repeats_with_the_seed(rig, busy_segment):
    def speeds(sigma):
        r = rig()
        r.sensors.noise(busy_segment, sigma)
        return [s.speed_mps for _, s in r.run(120).series(busy_segment)]

    clean, first, again = speeds(0), speeds(2.0), speeds(2.0)
    assert first == again
    assert first != clean
    assert min(first) >= 0


def test_fault_on_unknown_sensor_is_refused(rig):
    with pytest.raises(KeyError):
        rig().sensors.drop("no-such-segment")


def test_probes_cover_segments_without_detectors(rig):
    none = rig(probe_share=0.0).run(120)
    assert set(none.of("road.state")[-1].segments) == set(none.sensors.detected)

    everyone = rig(probe_share=1.0).run(120)
    last = everyone.of("road.state")[-1]
    extra = set(last.segments) - set(everyone.sensors.detected)
    assert extra
    for segment_id in extra:
        s = last.segments[segment_id]
        assert s.quality == 0.5 and s.speed_mps >= 0
        assert (s.occupancy, s.density, s.queue_veh, s.flow_veh_h) == (None, None, None, None)


def test_reset_clears_sensor_history(rig):
    r = rig().run(60)
    first = r.of("road.state")
    r.messages.clear()
    r.world.reset()
    r.run(60)
    again = r.of("road.state")
    assert [(m.ts_sim, m.segments, m.junctions) for m in again] == [
        (m.ts_sim, m.segments, m.junctions) for m in first
    ]


def near_miss(r, net, info):
    """One car driven at 12 m/s into a stopped car, with its safety checks off."""
    segment = max(info.segments.values(), key=lambda s: s.length_m)
    lane = str(lanes_of(net, segment.id)[0].getIndex())
    conn = r.world.conn
    conn.route.add("near-miss", [segment.id])
    conn.vehicle.add("lead", "near-miss", typeID="car", departLane=lane, departPos="150", departSpeed="0")
    conn.vehicle.add("chase", "near-miss", typeID="car", departLane=lane, departPos="20", departSpeed="12")
    for vehicle in ("lead", "chase"):
        conn.vehicle.setLaneChangeMode(vehicle, 0)
    conn.vehicle.setSpeed("lead", 0)
    conn.vehicle.setSpeedMode("chase", 0)
    conn.vehicle.setSpeed("chase", 12)
    return segment.id


def test_conflict_counted_below_ttc_threshold(rig, net, info):
    r = rig()
    segment_id = near_miss(r, net, info)
    r.run(30)
    found = {c.segment_id: c for c in r.of("safety.conflicts")[0].segments}
    assert found[segment_id].conflict_count == 1  # one pair, not one per vehicle
    assert found[segment_id].ttc_min_s < 1.5


def test_conflict_above_ttc_threshold_not_counted(rig, net, info):
    r = rig(ttc_threshold_s=0.1)
    segment_id = near_miss(r, net, info)
    r.run(30)
    assert segment_id not in {c.segment_id for c in r.of("safety.conflicts")[0].segments}


def test_emergency_vehicle_reported_every_5s_while_active(rig, info):
    r = rig()
    segment = max(info.segments.values(), key=lambda s: s.length_m)
    conn = r.world.conn
    conn.vehicletype.copy("car", "ambulance")
    conn.vehicletype.setVehicleClass("ambulance", "emergency")
    conn.route.add("ambulance-route", [segment.id])
    conn.vehicle.add("amb1", "ambulance-route", typeID="ambulance", departLane="best")
    conn.vehicle.setParameter("amb1", "priority", "2")
    r.run(20)
    seen = r.of("obs.emergency")
    assert [m.ts_sim for m in seen] == [BEGIN + n for n in (5, 10, 15, 20)]
    for m in seen:
        assert (m.vehicle_id, m.kind, m.destination, m.priority) == ("amb1", "ambulance", segment.id, 2)
        lon, lat = m.position
        assert 77.5 < lon < 77.7 and 12.8 < lat < 13.0
    conn.vehicle.remove("amb1")
    r.run(10)
    assert len(r.of("obs.emergency")) == 4
