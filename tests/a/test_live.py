"""A9: live traffic from TomTom, kept in memory only, compared with the simulation.

No test talks to TomTom. Replies have the shape of the Flow Segment Data documentation.
There is no cache and no fallback: a failed request gives no value.
"""

import builtins
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from data.live import SETTINGS, LiveTraffic, compare, read_key, sim_road_state
from world.messages import RoadState, SegmentState
from world.network import load_network_info
from world.sensors import Sensors

KEY = "secret-key-123"
SEGMENTS = SETTINGS["segments"]


@pytest.fixture(scope="module")
def info():
    return load_network_info()


def reply(current=18, free=54, closed=False):
    return {"flowSegmentData": {
        "frc": "FRC2", "currentSpeed": current, "freeFlowSpeed": free,
        "currentTravelTime": 120, "freeFlowTravelTime": 40,
        "confidence": 0.9, "roadClosure": closed,
        "coordinates": {"coordinate": [{"latitude": 12.9, "longitude": 77.6}]},
    }}


class Api:
    """Stands in for the network. `answer(number, url)` returns a reply or an exception."""

    def __init__(self, answer=lambda number, url: reply()):
        self.answer = answer
        self.urls = []

    def __call__(self, url, timeout_s):
        self.urls.append(url)
        result = self.answer(len(self.urls), url)
        if isinstance(result, Exception):
            raise result
        return result


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def build(info, answer=None, key=KEY, **settings):
    published, clock = [], Clock()
    api = Api(answer) if answer else Api()
    live = LiveTraffic(published.append, key, info, fetch=api, clock=clock,
                       settings={**SETTINGS, **settings})
    return live, api, published, clock


def refused(code, url="https://api.tomtom.com/x"):
    return HTTPError(url, code, "refused", {}, None)


def test_configured_segments_are_known_and_have_detectors(info):
    detected = set(Sensors(publish=lambda m: None).detected)
    assert SEGMENTS
    assert set(SEGMENTS) <= set(info.segments)
    assert set(SEGMENTS) <= detected  # otherwise there is no sim value to compare with


def test_values_tagged_real(info):
    live, _, _, _ = build(info)
    poll = live.poll()
    assert poll.status == "ok"
    assert [r.segment_id for r in poll.readings] == SEGMENTS
    assert {r.provenance for r in poll.readings} == {"REAL"}


def test_request_follows_the_documented_url(info):
    live, api, _, _ = build(info)
    live.poll()
    url = urlsplit(api.urls[0])
    assert (url.scheme, url.netloc) == ("https", "api.tomtom.com")
    assert url.path == f"/traffic/services/4/flowSegmentData/absolute/{SETTINGS['zoom']}/json"
    query = parse_qs(url.query)
    assert query["key"] == [KEY] and query["unit"] == ["kmph"]
    lat, lon = (float(v) for v in query["point"][0].split(","))
    shape = info.segments[SEGMENTS[0]].shape  # (lon, lat)
    assert min(p[1] for p in shape) <= lat <= max(p[1] for p in shape)
    assert min(p[0] for p in shape) <= lon <= max(p[0] for p in shape)


def test_reading_converts_units_and_grades_congestion(info):
    live, _, _, _ = build(info)
    first = live.poll().readings[0]
    assert first.speed_mps == pytest.approx(5.0)  # 18 km/h
    assert first.free_speed_mps == pytest.approx(15.0)
    assert first.congestion_index == pytest.approx(2 / 3)
    assert first.los == "E"
    assert (first.travel_time_s, first.free_travel_time_s, first.confidence) == (120, 40, 0.9)
    assert first.road_class == "FRC2" and not first.road_closed


def test_closed_road_is_fully_congested(info):
    live, _, _, _ = build(info, lambda n, url: reply(current=54, closed=True))
    first = live.poll().readings[0]
    assert first.road_closed and first.congestion_index == 1.0 and first.los == "F"


def test_faster_than_free_flow_is_not_negative_congestion(info):
    live, _, _, _ = build(info, lambda n, url: reply(current=60, free=54))
    assert live.poll().readings[0].congestion_index == 0.0


def test_api_failure_gives_no_values_and_reports_down(info):
    state = {"up": True}
    live, _, published, clock = build(info, lambda n, url: reply() if state["up"] else URLError("no route"))
    assert live.poll().readings
    state["up"] = False
    clock.now += SETTINGS["min_interval_s"]
    poll = live.poll(ts_sim=42)
    assert poll.status == "down" and poll.readings == []  # nothing old is served
    health = published[-1]
    assert (health.module, health.status, health.ts_sim) == ("live_traffic", "down", 42)


def test_one_failed_point_leaves_the_others(info):
    live, _, published, _ = build(info, lambda n, url: refused(400) if n == 2 else reply())
    poll = live.poll()
    assert poll.status == "partial"
    assert [r.segment_id for r in poll.readings] == [s for i, s in enumerate(SEGMENTS) if i != 1]
    assert published[-1].status == "degraded" and SEGMENTS[1] in published[-1].detail


@pytest.mark.parametrize("bad", [{}, {"flowSegmentData": {}}, {"flowSegmentData": None}, [],
                                 reply(free=0), reply(current=None), ValueError("not JSON")])
def test_malformed_reply_is_a_failure_not_a_crash(info, bad):
    live, _, _, _ = build(info, lambda n, url: bad)
    poll = live.poll()
    assert poll.status == "down" and poll.readings == []


@pytest.mark.parametrize("code", [403, 429])
def test_refused_key_or_rate_limit_stops_the_poll(info, code):
    live, api, _, _ = build(info, lambda n, url: refused(code, url))
    poll = live.poll()
    assert len(api.urls) == 1
    assert poll.status == "down" and str(code) in poll.detail


def test_key_never_appears_in_messages_or_results(info):
    live, _, published, _ = build(info, lambda n, url: URLError(f"cannot open {url}"))
    poll = live.poll()
    assert KEY not in repr(poll)
    assert all(KEY not in m.model_dump_json() for m in published)


def test_no_traffic_values_are_published_on_the_bus(info):
    """The bus is logged to disk, and TomTom results may not be stored."""
    live, _, published, _ = build(info)
    live.poll()
    assert [m.type for m in published] == ["system.health"]
    assert published[0].status == "ok" and "18" not in published[0].detail


def test_polling_writes_no_file(info, monkeypatch):
    live, _, _, _ = build(info)
    real_open = builtins.open

    def guarded(file, mode="r", *args, **kwargs):
        assert not set(mode) & set("wax+"), f"wrote {file}"
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded)
    monkeypatch.setattr("io.open", guarded)
    assert live.poll().readings


def test_missing_key_makes_no_request(info):
    live, api, published, _ = build(info, key=None)
    poll = live.poll()
    assert api.urls == [] and poll.status == "down" and "TOMTOM_API_KEY" in poll.detail
    assert published[-1].status == "down"


def test_polls_closer_than_the_interval_are_refused(info):
    live, api, _, clock = build(info)
    live.poll()
    clock.now += SETTINGS["min_interval_s"] - 1
    poll = live.poll()
    assert poll.status == "throttled" and poll.readings == [] and len(api.urls) == len(SEGMENTS)
    clock.now += 1
    assert live.poll().status == "ok"


def test_daily_limit_stops_requests_until_the_next_day(info):
    live, api, _, clock = build(info, daily_request_limit=2 * len(SEGMENTS) + 1, min_interval_s=1)
    for _ in range(2):
        assert live.poll().status == "ok"
        clock.now += 1
    assert live.poll().status == "quota"
    assert len(api.urls) == 2 * len(SEGMENTS)  # never over the limit
    clock.now += 86_400
    assert live.poll().status == "ok"


def test_default_limits_stay_inside_the_free_allowance():
    assert SETTINGS["daily_request_limit"] * 31 <= 20_000


def test_key_is_read_from_environment_then_env_file(tmp_path):
    env_file = tmp_path / ".env"
    assert read_key(env_file, environ={}) is None
    env_file.write_text('# keys\nOTHER=1\nTOMTOM_API_KEY = "from-file"\n', encoding="utf-8")
    assert read_key(env_file, environ={}) == "from-file"
    assert read_key(env_file, environ={"TOMTOM_API_KEY": "from-env"}) == "from-env"
    env_file.write_text("TOMTOM_API_KEY=\n", encoding="utf-8")
    assert read_key(env_file, environ={}) is None


def road_state(info, segment, speed, quality=1.0, last_update=100):
    return RoadState(source="world", ts_sim=100, junctions={}, segments={
        segment: SegmentState(speed_mps=speed, quality=quality, last_update=last_update)})


def test_comparison_puts_live_beside_sim(info):
    live, _, _, _ = build(info)
    readings = live.poll().readings
    segment = SEGMENTS[0]
    free = info.segments[segment].free_speed_mps
    rows = compare(readings, road_state(info, segment, free / 2), info)
    first = rows[0]
    assert first.segment_id == segment
    assert first.live_index == pytest.approx(2 / 3) and first.sim_index == pytest.approx(0.5)
    assert first.difference == pytest.approx(0.5 - 2 / 3)  # sim minus live
    assert (first.live_provenance, first.sim_provenance) == ("REAL", "SIM")
    assert rows[1].sim_index is None and rows[1].difference is None  # not in road.state


@pytest.mark.parametrize("fault", [{"quality": 0.0}, {"last_update": 80}, {"speed": None}])
def test_comparison_ignores_sim_values_that_cannot_be_trusted(info, fault):
    live, _, _, _ = build(info)
    state = road_state(info, SEGMENTS[0], **{"speed": 3.0, **fault})
    row = compare(live.poll().readings, state, info)[0]
    assert row.sim_index is None and row.difference is None


def test_sim_road_state_covers_the_compared_segments():
    state = sim_road_state("offpeak", seconds=30, seed=1)
    assert state.ts_sim > 0 and set(SEGMENTS) <= set(state.segments)


# One 5 s sample only says what the signal was doing: compare over a stretch of time


def sample(info, ts, speed_share, density, quality=1.0):
    free = info.segments[SEGMENTS[0]].free_speed_mps
    return RoadState(source="world", ts_sim=ts, junctions={}, segments={SEGMENTS[0]: SegmentState(
        speed_mps=free * speed_share, density=density, quality=quality, last_update=ts)})


def test_comparison_averages_over_time_weighted_by_vehicles(info):
    live, _, _, _ = build(info)
    states = [
        sample(info, 100, 0.0, density=30),  # standing at red
        sample(info, 105, 0.8, density=10),  # moving
        sample(info, 110, 1.0, density=0),   # nobody there: says nothing about speed
        sample(info, 115, 1.0, density=99, quality=0.0),  # not to be trusted
    ]
    row = compare(live.poll().readings, states, info)[0]
    assert row.sim_index == pytest.approx(1 - 0.8 * 10 / 40)


def test_comparison_of_a_road_nobody_used_has_no_sim_value(info):
    live, _, _, _ = build(info)
    states = [sample(info, 100, 1.0, density=0), sample(info, 105, 1.0, density=0)]
    row = compare(live.poll().readings, states, info)[0]
    assert row.sim_index is None and row.difference is None


def test_sim_road_states_leave_out_the_warmup():
    from data.live import sim_road_states

    states = sim_road_states("offpeak", seconds=40, warmup_s=20, seed=1)
    assert [s.ts_sim - states[0].ts_sim for s in states] == [0, 5, 10, 15]
