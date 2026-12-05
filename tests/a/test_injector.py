"""A8: scripted and manual events from scenario files."""

import pytest

from world.bridge import World
from world.injector import Injector, load_scenario, resolve_scenario, scenario_names, scenario_titles
from world.sensors import Sensors

CRASH_SEGMENT = "464465165#0"  # Hosur Road approach on the demo route, 3 lanes
CRASH = {"type": "crash", "id": "c1", "segment": CRASH_SEGMENT, "position": 0.7, "lanes": 2}
AMBULANCE = {"type": "ambulance", "id": "amb1", "from": "1303068639#0", "to": "150510724#0", "priority": 1}


class Rig:
    def __init__(self):
        self.messages = []
        self.world = World(publish=self.messages.append)
        self.sensors = Sensors(publish=self.messages.append, seed=2)
        self.sensors.attach(self.world)
        self.injector = Injector(self.world, sensors=self.sensors)

    @property
    def conn(self):
        return self.world.conn

    def load(self, events, profile="am_peak", seed=2):
        self.injector.load({"seed": seed, "profile": profile, "events": events})
        self.start_ts = self.world.ts_sim
        return self

    def run(self, seconds):
        for _ in range(seconds):
            self.world.step()
        return self

    def positions(self):
        return {v: self.conn.vehicle.getPosition(v) for v in self.conn.vehicle.getIDList()}

    def vehicles_like(self, prefix):
        return sorted(v for v in self.conn.vehicle.getIDList() if v.startswith(prefix))

    def lane_rules(self, segment):
        lanes = [f"{segment}_{i}" for i in range(self.conn.edge.getLaneNumber(segment))]
        return [(self.conn.lane.getAllowed(x), self.conn.lane.getDisallowed(x), self.conn.lane.getMaxSpeed(x)) for x in lanes]


@pytest.fixture
def rig():
    made = []

    def make():
        made.append(Rig())
        return made[-1]

    yield make
    for r in made:
        r.world.close()


REQUIRED = ["S01", "S02", "S03", "S05", "S06", "S07", "S08", "S09", "S10", "S11",
            "S17", "S22", "S23", "S24", "S29", "S30", "S37", "S38"]


def test_a_scenario_file_exists_for_each_sim_scenario():
    assert set(REQUIRED) <= set(scenario_names())
    for name in scenario_names():
        scenario = load_scenario(name)
        assert isinstance(scenario["seed"], int)
        assert [e["at"] for e in scenario["events"]] == sorted(e["at"] for e in scenario["events"])


def test_every_scenario_has_a_unique_readable_name_that_loads_it():
    titles = scenario_titles()
    assert all(titles[i] != i for i in titles) and len(set(titles.values())) == len(titles)
    for file_id, name in titles.items():
        assert resolve_scenario(name) == file_id and load_scenario(name) == load_scenario(file_id)
    assert resolve_scenario("am_peak") == "am_peak" and resolve_scenario("cologne8/crash") == "cologne8/crash"


@pytest.mark.parametrize("name", REQUIRED)
def test_every_scenario_event_applies(rig, name):
    r = rig()
    r.injector.load(name)
    events = load_scenario(name)["events"]
    r.run(max((e["at"] for e in events), default=0) + 5)
    assert [event["type"] for _, event in r.injector.timeline] == [e["type"] for e in events]


def test_same_yaml_and_seed_same_timeline(rig):
    def play():
        r = rig()
        r.injector.load("S23")
        r.run(200)
        return r.injector.timeline, r.positions()

    first, second = play(), play()
    assert first[0] and first == second


def test_manual_trigger_equals_scripted_trigger(rig):
    scripted = rig().load([{"at": 60, **CRASH}]).run(150)
    manual = rig().load([]).run(60)
    manual.injector.trigger(dict(CRASH))
    manual.run(90)
    assert [(ts, e["type"], e["segment"]) for ts, e in manual.injector.timeline] == [
        (ts, e["type"], e["segment"]) for ts, e in scripted.injector.timeline
    ]
    assert manual.positions() == scripted.positions()


def test_crash_creates_queue_within_120s(rig):
    def halted(with_crash):
        r = rig().load([{"at": 120, **CRASH}] if with_crash else []).run(120)
        counts = []
        for _ in range(120):
            r.run(1)
            counts.append(r.conn.edge.getLastStepHaltingNumber(CRASH_SEGMENT))
        return sum(counts), r

    clear, _ = halted(False)
    crashed, r = halted(True)
    assert crashed > 1.3 * clear
    stopped = r.vehicles_like("crash-c1")
    assert len(stopped) == 2
    assert {r.conn.vehicle.getRoadID(v) for v in stopped} == {CRASH_SEGMENT}
    assert len({r.conn.vehicle.getLaneIndex(v) for v in stopped}) == 2
    assert all(r.conn.vehicle.getSpeed(v) == 0 for v in stopped)


def test_crashed_vehicles_stay_until_the_incident_clears(rig):
    r = rig().load([{"at": 10, **CRASH}]).run(420)  # past SUMO's 300 s teleport time
    assert len(r.vehicles_like("crash-c1")) == 2
    r.injector.trigger({"type": "clear", "target": "c1"})
    r.run(2)
    assert r.vehicles_like("crash-c1") == []


def test_breakdown_blocks_one_lane_with_one_vehicle(rig):
    r = rig().load([{"at": 10, "type": "breakdown", "id": "b1", "segment": CRASH_SEGMENT, "position": 0.5}]).run(30)
    assert len(r.vehicles_like("breakdown-b1")) == 1


@pytest.mark.parametrize("event", [
    {"type": "road_works", "id": "w1", "segment": CRASH_SEGMENT, "lanes": 1},
    {"type": "waterlogging", "id": "w1", "segment": CRASH_SEGMENT, "speed_kmh": 8},
])
def test_road_condition_applies_and_clears_exactly(rig, event):
    r = rig().load([]).run(5)
    before = r.lane_rules(CRASH_SEGMENT)
    r.injector.trigger(dict(event))
    assert r.lane_rules(CRASH_SEGMENT) != before
    r.injector.trigger({"type": "clear", "target": "w1"})
    assert r.lane_rules(CRASH_SEGMENT) == before


def test_ambulance_is_an_emergency_vehicle_heading_to_its_destination(rig):
    r = rig().load([{"at": 10, **AMBULANCE}], profile="offpeak").run(20)
    assert r.conn.vehicle.getVehicleClass("amb1") == "emergency"
    seen = [m for m in r.messages if m.type == "obs.emergency"]
    assert seen and seen[-1].destination == "150510724#0" and seen[-1].priority == 1


def test_sensor_fault_and_its_clearing(rig):
    r = rig().load([
        {"at": 20, "type": "sensor_fault", "id": "f1", "segment": CRASH_SEGMENT, "mode": "drop"},
        {"at": 40, "type": "clear", "target": "f1"},
    ])
    r.run(35)
    state = [m for m in r.messages if m.type == "road.state"][-1]
    assert state.segments[CRASH_SEGMENT].quality == 0
    r.run(15)
    state = [m for m in r.messages if m.type == "road.state"][-1]
    assert state.segments[CRASH_SEGMENT].quality == 1


def test_rain_start_and_stop_are_recorded_and_announced(rig):
    r = rig().load([])
    heard = []
    r.injector.on_event(lambda ts, event: heard.append((event["type"], event.get("rain_mm_h"))))
    r.run(5)
    r.injector.trigger({"type": "rain", "rain_mm_h": 20})
    assert r.injector.rain_mm_h == 20
    r.injector.trigger({"type": "rain", "rain_mm_h": 0})
    assert r.injector.rain_mm_h == 0
    assert heard == [("rain", 20), ("rain", 0)]


def test_demand_surge_adds_vehicles_over_the_given_time(rig):
    r = rig().load([{"at": 10, "type": "surge", "id": "s1", "from": "1303068639#0",
                     "to": "150510724#0", "count": 20, "over_s": 60}], profile="offpeak")
    r.run(30)
    early = len(r.vehicles_like("surge-s1"))
    r.run(70)
    total = early + len([v for v in r.vehicles_like("surge-s1")])
    assert 0 < early < 20
    assert r.injector.spawned("s1") == 20 and total >= early


@pytest.mark.parametrize("event", [
    {"type": "meteor"},
    {"type": "crash", "id": "x", "segment": "nope"},
    {"type": "clear", "target": "never-happened"},
    {"type": "ambulance", "id": "x", "from": "nope", "to": "150510724#0"},
    {"type": "sensor_fault", "id": "x", "segment": "nope", "mode": "drop"},
])
def test_bad_event_is_refused_and_leaves_no_trace(rig, event):
    r = rig().load([]).run(5)
    with pytest.raises(ValueError):
        r.injector.trigger(event)
    r.run(5)
    assert r.injector.timeline == []


def test_duplicate_event_id_refused(rig):
    r = rig().load([]).run(5)
    r.injector.trigger(dict(CRASH))
    with pytest.raises(ValueError):
        r.injector.trigger(dict(CRASH))


def test_reset_replays_the_scenario(rig):
    r = rig().load([{"at": 10, **CRASH}]).run(40)
    first = list(r.injector.timeline)
    r.world.reset()
    assert r.injector.timeline == []
    r.run(40)
    assert r.injector.timeline == first


# Advisories and reports

def advisory_event(kind, **more):
    return {"type": "advisory", "id": "adv1", "segment": CRASH_SEGMENT, "kind": kind, "text": "police", **more}


def closed_lanes(r):
    """Per passenger lane (lane 0 is the pavement)."""
    return [tuple(rule[0]) == ("authority",) for rule in r.lane_rules(CRASH_SEGMENT)[1:]]


@pytest.mark.parametrize("kind, extra, closed", [
    ("closure", {}, [True, True, True]),
    ("lane_closure", {}, [True, False, False]),
    ("lane_closure", {"lanes": 2}, [True, True, False]),
    ("roadworks", {}, [True, False, False]),
    ("pothole", {}, [False, False, False]),
    ("event", {}, [False, False, False]),
])
def test_advisory_closes_lanes_and_clear_reopens(rig, kind, extra, closed):
    r = rig().load([]).run(5)
    before = r.lane_rules(CRASH_SEGMENT)
    r.injector.trigger(advisory_event(kind, **extra))
    assert closed_lanes(r) == closed
    r.injector.trigger({"type": "clear", "target": "adv1"})
    assert r.lane_rules(CRASH_SEGMENT) == before


def test_waterlogging_advisory_caps_speed_and_clear_restores(rig):
    r = rig().load([]).run(5)
    before = r.lane_rules(CRASH_SEGMENT)
    r.injector.trigger(advisory_event("waterlogging", speed_kmh=9))
    assert all(rule[2] == pytest.approx(2.5) for rule in r.lane_rules(CRASH_SEGMENT)[1:])
    r.injector.trigger({"type": "clear", "target": "adv1"})
    assert r.lane_rules(CRASH_SEGMENT) == before


def test_advisory_reopens_when_its_duration_passes(rig):
    r = rig().load([]).run(5)
    before = r.lane_rules(CRASH_SEGMENT)
    r.injector.trigger(advisory_event("closure", duration_s=10))
    r.run(5)
    assert all(closed_lanes(r))
    r.run(7)
    assert r.lane_rules(CRASH_SEGMENT) == before
    r.injector.trigger({"type": "clear", "target": "adv1"})  # already over: harmless


def test_advisory_with_a_start_in_the_future_activates_later(rig):
    r = rig().load([]).run(5)
    before = r.lane_rules(CRASH_SEGMENT)
    r.injector.advise("later", "closure", CRASH_SEGMENT, r.world.ts_sim + 10)
    assert r.lane_rules(CRASH_SEGMENT) == before
    r.run(11)
    assert all(closed_lanes(r))
    r.injector.trigger({"type": "clear", "target": "later"})
    assert r.lane_rules(CRASH_SEGMENT) == before


@pytest.mark.parametrize("event", [
    advisory_event("closure", segment="no-such-edge"),
    advisory_event("bridge"),
    {k: v for k, v in advisory_event("closure").items() if k != "text"},
])
def test_bad_advisory_is_refused_and_leaves_no_trace(rig, event):
    r = rig().load([]).run(2)
    before = r.lane_rules(CRASH_SEGMENT)
    with pytest.raises(ValueError):
        r.injector.trigger(event)
    assert r.lane_rules(CRASH_SEGMENT) == before and r.injector.timeline == []


def test_report_event_publishes_an_obs_report(rig):
    r = rig().load([{"at": 3, "type": "report", "id": "rep1", "sender": "x", "text": "tree down"}]).run(5)
    sent = [m for m in r.messages if m.type == "obs.report"]
    assert [(m.report_id, m.raw_text, m.source, m.channel, m.provenance) for m in sent] == [
        ("rep1", "tree down", "world", "scenario", "SYNTHETIC")]
    assert len(sent[0].reporter_hash) == 64


def test_scenarios_schedule_their_report_and_advisory():
    assert [(e["at"], e["type"]) for e in load_scenario("S03")["events"]] == [(5, "report")]
    s39 = load_scenario("S39")
    assert (s39["seed"], s39["profile"]) == (1, "offpeak")
    assert [(e["at"], e["type"]) for e in s39["events"]] == [(60, "advisory"), (600, "clear")]
    assert s39["events"][0]["kind"] == "lane_closure"
