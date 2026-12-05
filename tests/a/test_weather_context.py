"""A5: weather, road context and restrictions."""

import json

import pytest

from data.context import Context
from world.bridge import World
from world.injector import Injector
from world.messages import ContextRestriction, ContextRoad, ObsAdvisory, ObsWeather
from world.network import PROFILES, load_network_info
from world.weather import Weather, WeatherUnavailable, load_history

BEGIN = PROFILES["offpeak"]
SEGMENT = "464465165#0"


@pytest.fixture(scope="module")
def info():
    return load_network_info()


class Rig:
    def __init__(self, folder, events=(), blackspots=()):
        events_file = folder / "events.csv"
        events_file.write_text("segment_id,kind,from_s,to_s,source\n" + "".join(f"{e}\n" for e in events))
        blackspots_file = folder / "blackspots.csv"
        blackspots_file.write_text("segment_id,count,source\n" + "".join(f"{b}\n" for b in blackspots))
        self.messages = []
        self.world = World(publish=self.messages.append)
        self.injector = Injector(self.world)
        self.weather = Weather(self.messages.append, injector=self.injector)
        self.weather.attach(self.world)
        self.context = Context(self.messages.append, injector=self.injector,
                               events_file=events_file, blackspots_file=blackspots_file)
        self.context.attach(self.world)
        self.world.start(seed=1, scenario="offpeak")

    def run(self, seconds):
        for _ in range(seconds):
            self.world.step()
        return self

    def of(self, kind):
        return [m for m in self.messages if m.type == kind]

    def restrictions(self):
        return [(m.segment_id, m.kind, m.active) for m in self.of("context.restriction")]


@pytest.fixture
def rig(tmp_path):
    made = []

    def make(**options):
        folder = tmp_path / str(len(made))
        folder.mkdir()
        made.append(Rig(folder, **options))
        return made[-1]

    yield make
    for r in made:
        r.world.close()


def advisory(r, segment_id=SEGMENT, kind="roadworks", start=0, end=99999):
    return ObsAdvisory(source="report_parser", ts_sim=r.world.ts_sim, segment_id=segment_id,
                       kind=kind, from_s=BEGIN + start, to_s=BEGIN + end, source_text="police advisory")


# Weather

def mean_speed(r, seconds):
    speeds = []
    for _ in range(seconds):
        r.run(1)
        speeds += [r.world.conn.vehicle.getSpeed(v) for v in r.world.conn.vehicle.getIDList()]
    return sum(speeds) / len(speeds)


def test_heavy_rain_lowers_mean_speed_same_seed(rig):
    dry = mean_speed(rig(), 300)
    wet = rig()
    wet.weather.set_rain(30)
    assert mean_speed(wet, 300) < 0.9 * dry


def driving(r, vehicle):
    v = r.world.conn.vehicle
    return v.getSpeedFactor(vehicle), v.getDecel(vehicle), v.getTau(vehicle), v.getMinGap(vehicle)


def test_rain_slows_brakes_later_and_widens_gaps_then_restores(rig):
    r = rig().run(60)
    vehicle = r.world.conn.vehicle.getIDList()[-1]
    dry = driving(r, vehicle)
    r.weather.set_rain(30)
    r.run(2)
    factor, decel, tau, gap = driving(r, vehicle)
    assert factor < dry[0] and decel < dry[1] and tau > dry[2] and gap > dry[3]
    r.run(2)
    assert driving(r, vehicle) == (factor, decel, tau, gap)  # applied once, not compounded
    r.weather.set_rain(0)
    r.run(2)
    assert driving(r, vehicle) == pytest.approx(dry)


def test_weather_published_on_change_and_every_60s(rig):
    r = rig().run(70)
    r.injector.trigger({"type": "rain", "rain_mm_h": 30})
    r.run(2)
    sent = r.of("obs.weather")
    assert [(m.ts_sim, m.rain_mm_h, m.condition) for m in sent] == [
        (BEGIN + 1, 0, "clear"), (BEGIN + 61, 0, "clear"), (BEGIN + 71, 30, "heavy_rain")]
    # default rain is the real typical day (REAL); an injected rain event is SYNTHETIC
    assert [m.provenance for m in sent] == ["REAL", "REAL", "SYNTHETIC"]
    assert sent[-1].visibility_m < sent[0].visibility_m
    assert ObsWeather.model_validate_json(sent[-1].model_dump_json()) == sent[-1]


def test_weather_api_down_uses_cache_and_tags_it(rig, tmp_path):
    cache = tmp_path / "weather.json"
    reply = {"hourly": {"time": ["2026-07-01T11:00"], "precipitation": [12.5]}}

    def down():
        raise OSError("no network")

    with pytest.raises(WeatherUnavailable):
        load_history(cache, fetch=down)
    assert load_history(cache, fetch=lambda: reply) == {11: 12.5}
    assert json.loads(cache.read_text()) == reply
    history = load_history(cache, fetch=down)
    assert history == {11: 12.5}

    r = rig()
    r.weather.use_history(history)  # off-peak starts at 11:00
    r.run(2)
    latest = r.of("obs.weather")[-1]
    assert (latest.rain_mm_h, latest.provenance) == (12.5, "REAL")


# Road context

def test_missing_width_is_marked_assumed(rig, info):
    r = rig(blackspots=[f"{SEGMENT},3,SYNTHETIC"]).run(1)
    sent = r.of("context.road")
    assert len(sent) == 1
    segments = sent[0].segments
    assert set(segments) == set(info.segments)
    assumed = [s for s in segments.values() if "width_m" in s.assumed_fields]
    assert assumed and all(s.width_m > 0 for s in assumed)
    for s in segments.values():
        for field in ("surface", "lit", "hgv_allowed"):
            assert getattr(s, field) is not None
    assert any("surface" in s.assumed_fields for s in segments.values())
    assert segments[SEGMENT].blackspot_count == 3
    school = info.schools[0]
    assert segments[school].school_windows == [("07:30", "09:00"), ("14:30", "16:00")]
    assert segments[SEGMENT].school_windows == [] or SEGMENT in info.schools
    assert sent[0].provenance == "SYNTHETIC"  # weakest input: the made-up black spots
    assert ContextRoad.model_validate_json(sent[0].model_dump_json()) == sent[0]


# Restrictions

def test_restriction_expires_at_end_time(rig):
    r = rig(events=[f"{SEGMENT},event,{BEGIN + 10},{BEGIN + 20},events.csv"])
    r.run(9)
    assert r.restrictions() == []
    r.run(1)
    assert r.restrictions() == [(SEGMENT, "event", True)]
    assert [x.segment_id for x in r.context.active_restrictions()] == [SEGMENT]
    r.run(9)
    assert len(r.restrictions()) == 1
    r.run(1)
    assert r.restrictions()[-1] == (SEGMENT, "event", False)
    assert r.context.active_restrictions() == []


def test_advisory_is_republished_as_a_restriction(rig):
    r = rig().run(2)
    r.context.advisory(advisory(r))
    r.run(1)
    assert r.restrictions() == [(SEGMENT, "roadworks", True)]
    message = r.of("context.restriction")[0]
    assert (message.from_s, message.to_s, message.source_text) == (BEGIN, BEGIN + 99999, "police advisory")
    assert ContextRestriction.model_validate_json(message.model_dump_json()) == message


def test_advisory_with_unknown_segment_dropped(rig):
    r = rig().run(2)
    r.context.advisory(advisory(r, segment_id="nope"))
    r.run(1)
    assert r.restrictions() == []
    health = r.of("system.health")[-1]
    assert (health.module, health.status) == ("context", "degraded") and "nope" in health.detail


@pytest.mark.parametrize("event_type, kind", [("road_works", "roadworks"), ("waterlogging", "waterlogging")])
def test_scenario_road_events_become_restrictions_until_cleared(rig, event_type, kind):
    r = rig().run(2)
    r.injector.trigger({"type": event_type, "id": "x1", "segment": SEGMENT})
    r.run(1)
    assert r.restrictions() == [(SEGMENT, kind, True)]
    r.injector.trigger({"type": "clear", "target": "x1"})
    r.run(1)
    assert r.restrictions()[-1] == (SEGMENT, kind, False)
    assert r.context.active_restrictions() == []


def test_reset_republishes_context_and_forgets_live_restrictions(rig):
    r = rig().run(2)
    r.context.advisory(advisory(r))
    r.run(1)
    r.messages.clear()
    r.world.reset()
    r.run(2)
    assert len(r.of("context.road")) == 1
    assert r.context.active_restrictions() == []


def test_shipped_data_files_load_and_name_real_segments(info):
    context = Context(lambda message: None)
    assert set(context.blackspots) <= set(info.segments)
    assert {e.segment_id for e in context.planned} <= set(info.segments)


def test_advisory_message_closes_lanes_in_the_simulation_until_it_ends(rig):
    r = rig().run(2)
    edge = r.world.conn.lane
    lane = f"{SEGMENT}_1"
    before = edge.getAllowed(lane)
    r.context.advisory(advisory(r, kind="lane_closure", start=3, end=8))
    assert edge.getAllowed(lane) == before  # starts later
    r.run(3)
    assert edge.getAllowed(lane) == ("authority",)
    r.run(6)
    assert edge.getAllowed(lane) == before
    assert r.restrictions() == [(SEGMENT, "lane_closure", True), (SEGMENT, "lane_closure", False)]


def test_scenario_advisory_publishes_its_restriction_and_clear_ends_both(rig):
    r = rig().run(2)
    lane = f"{SEGMENT}_1"
    before = r.world.conn.lane.getAllowed(lane)
    r.injector.trigger({"type": "advisory", "id": "p1", "segment": SEGMENT, "kind": "closure",
                        "text": "police", "duration_s": 100})
    r.run(1)
    assert r.restrictions() == [(SEGMENT, "closure", True)]
    assert r.world.conn.lane.getAllowed(lane) == ("authority",)
    r.injector.trigger({"type": "clear", "target": "p1"})
    r.run(1)
    assert r.restrictions()[-1] == (SEGMENT, "closure", False)
    assert r.world.conn.lane.getAllowed(lane) == before
