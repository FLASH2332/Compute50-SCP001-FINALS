"""A10: measured outcomes of decisions, and normal speed profiles."""

import pytest

from data.history import build_profiles, load_profiles, write_profiles
from world.messages import (
    Action, EvalResult, ExecCommand, ExecResult, JunctionState, RoadState,
    SafetyConflicts, SegmentConflicts, SegmentState,
)
from world.network import ROOT, load_network_info
from world.outcomes import Outcomes

SLOW = {"speed": 3.0, "queue": 12}
FAST = {"speed": 9.0, "queue": 2}


class Feed:
    """Sends road.state every 5 s (and conflicts every 30 s) to an Outcomes meter."""

    def __init__(self):
        self.published = []
        self.meter = Outcomes(publish=self.published.append)
        self.now = 0

    def run(self, until, speed=5.0, queue=5, conflicts=0, far=None):
        """`speed`, `queue`, `conflicts` describe segment s1; `far` another road."""
        while self.now < until:
            self.now += 5
            segments = {
                "s1": self._segment(speed, queue),
                "far": self._segment(*(far or (5.0, 5))),
            }
            junctions = {"j1": JunctionState(phase=0, elapsed_s=0, approach_queues={"s1": queue})}
            self.meter.handle(RoadState(source="world", ts_sim=self.now, segments=segments, junctions=junctions))
            if self.now % 30 == 0:
                found = [SegmentConflicts(segment_id="s1", conflict_count=conflicts, ttc_min_s=1.0, pet_min_s=None)]
                self.meter.handle(SafetyConflicts(source="world", ts_sim=self.now, segments=found if conflicts else []))
        return self

    def _segment(self, speed, queue):
        return SegmentState(speed_mps=speed, queue_veh=queue, quality=1.0, last_update=self.now)

    def apply(self, decision="d1", action_id="a1", params=None, kind="SPEED_ADVISORY", status="applied"):
        params = {"segments": ["s1"], "speed_kmh": 20} if params is None else params
        self.meter.handle(ExecCommand(
            source="guard", ts_sim=self.now, decision_id=decision, authorised_by="auto",
            action=Action(kind=kind, action_id=action_id, ttl_s=600, params=params),
        ))
        self.result(status, decision, action_id)
        return self

    def result(self, status, decision="d1", action_id="a1"):
        self.meter.handle(ExecResult(
            source="world", ts_sim=self.now, action_id=action_id, decision_id=decision, status=status,
        ))
        return self

    @property
    def measures(self):
        return {m.decision_id: m for m in self.published}


def test_before_after_windows_are_equal_length():
    feed = Feed().run(300).apply().run(480)
    assert feed.published == []  # the after window is not over yet
    feed.run(600)

    (measure,) = feed.published
    assert measure.type == "outcome.measure" and measure.decision_id == "d1"
    assert measure.window_s == 180
    assert measure.before["samples"] == measure.after["samples"] == 36


def test_short_history_shrinks_both_windows():
    feed = Feed().run(60).apply().run(400)
    (measure,) = feed.published
    assert measure.window_s == 60
    assert measure.before["samples"] == measure.after["samples"] == 12


def test_nothing_measured_without_a_before_window():
    feed = Feed().apply().run(400)
    assert feed.published == []


@pytest.mark.parametrize("before, after, verdict", [
    (SLOW, FAST, "better"),
    (FAST, SLOW, "worse"),
    (SLOW, SLOW, "same"),
])
def test_verdict_compares_before_with_after(before, after, verdict):
    feed = Feed().run(300, **before).apply().run(600, **after)
    measure = feed.measures["d1"]
    assert measure.verdict == verdict
    assert measure.before["speed_mps"] == pytest.approx(before["speed"])
    assert measure.after["queue_veh"] == after["queue"]
    assert measure.after["mean_queue_veh"] == pytest.approx(after["queue"])


def test_more_conflicts_alone_is_worse():
    feed = Feed().run(300, conflicts=1).apply().run(600, conflicts=5)
    measure = feed.measures["d1"]
    assert (measure.before["conflicts"], measure.after["conflicts"]) == (6, 30)
    assert measure.verdict == "worse"


@pytest.mark.parametrize("kind, params", [
    ("SPEED_ADVISORY", {"segments": ["s1"], "speed_kmh": 20}),
    ("SIGNAL_RETIME", {"junction_id": "j1", "green_deltas": {"0": 5}, "duration_s": 300}),
])
def test_only_the_roads_the_action_touches_are_measured(kind, params):
    feed = Feed().run(300, far=(9.0, 0)).apply(kind=kind, params=params).run(600, far=(1.0, 40))
    measure = feed.measures["d1"]
    assert measure.after["queue_veh"] == 5
    assert measure.verdict == "same"


def test_overlapping_actions_marked_confounded():
    feed = Feed().run(300).apply("d1", "a1").run(360).apply("d2", "a2").run(900)
    assert feed.measures["d1"].confounded and feed.measures["d2"].confounded


def test_separate_actions_are_not_confounded():
    feed = Feed().run(300).apply("d1", "a1").run(900).apply("d2", "a2").run(1500)
    assert not feed.measures["d1"].confounded and not feed.measures["d2"].confounded


def test_actions_of_one_decision_are_measured_once():
    feed = Feed().run(300).apply("d1", "a1").apply("d1", "a2").run(700)
    (measure,) = feed.published
    assert not measure.confounded


def test_another_decision_ending_inside_the_window_confounds():
    feed = Feed().run(300).apply("d1", "a1").run(700).apply("d2", "a2").run(750)
    feed.result("expired", "d1", "a1").run(1200)
    assert not feed.measures["d1"].confounded
    assert feed.measures["d2"].confounded


@pytest.mark.parametrize("status", ["refused", "failed"])
def test_action_that_never_ran_is_not_measured(status):
    feed = Feed().run(300).apply(status=status).run(700)
    assert feed.published == []


def test_predicted_comes_from_the_look_ahead():
    feed = Feed().run(300)
    feed.meter.expect("d1", EvalResult(
        source="world", ts_sim=300, plan_id="p", option_id="o", status="ok", horizon_s=600,
        delay_s=10.0, queue_veh=3, conflicts=2, disruption=0, equity=0.0,
    ))
    feed.apply().run(600)
    assert feed.measures["d1"].predicted == {"delay_s": 10.0, "queue_veh": 3, "conflicts": 2, "horizon_s": 600}


def test_restarted_simulation_drops_open_measures():
    feed = Feed().run(300).apply()
    feed.now = 0
    feed.run(900)
    assert feed.published == []


# History


@pytest.fixture(scope="module")
def short_profiles():
    return build_profiles(seeds=[1], seconds=120, warmup_s=30)


def assert_complete(profiles):
    segments = set(load_network_info().segments)
    assert set(profiles) == {(s, h, d) for s in segments for h in range(24) for d in range(7)}


def test_profile_has_every_segment_and_hour(short_profiles):
    assert_complete(short_profiles)
    assert all(p.mean_speed_mps >= 0 and p.std_speed_mps >= 0 for p in short_profiles.values())
    assert any(p.samples > 1 and p.std_speed_mps > 0 for p in short_profiles.values())


def test_hours_not_simulated_are_marked_assumed(short_profiles):
    segment = next(iter(load_network_info().segments))
    simulated = {h for h in range(24) if not short_profiles[segment, h, 0].assumed}
    assert simulated == {8, 11, 15, 18}  # where the four demand profiles start
    assert short_profiles[segment, 9, 0].source_profile == "am_peak"
    assert short_profiles[segment, 3, 0].source_profile == "offpeak"


def test_profiles_round_trip_through_the_file(short_profiles, tmp_path):
    path = tmp_path / "profiles.csv.gz"
    write_profiles(short_profiles, path)
    loaded = load_profiles(path)
    assert set(loaded) == set(short_profiles)
    key = next(k for k, p in short_profiles.items() if p.samples > 1)
    assert loaded[key].mean_speed_mps == pytest.approx(short_profiles[key].mean_speed_mps, abs=0.01)
    assert loaded[key].samples == short_profiles[key].samples


def test_same_seed_same_profiles(short_profiles):
    assert build_profiles(seeds=[1], seconds=120, warmup_s=30) == short_profiles


def test_committed_profiles_are_complete():
    assert_complete(load_profiles(ROOT / "data" / "profiles.csv.gz"))


def test_messages_delivered_twice_are_counted_once():
    feed = Feed()
    deliver = feed.meter.handle

    def twice(message):
        deliver(message)
        deliver(message)

    feed.meter.handle = twice
    feed.run(300, conflicts=1).apply().run(600, conflicts=1)
    (measure,) = feed.published
    assert (measure.before["samples"], measure.before["conflicts"]) == (36, 6)


# From the branch review


def test_a_diversion_that_only_moves_the_jam_is_not_better():
    params = {"from_segment": "s1", "via": ["far"], "share": 0.3}
    feed = Feed().run(300, speed=3.0, queue=12, far=(9.0, 0)).apply(kind="DIVERSION", params=params)
    feed.run(600, speed=9.0, queue=3, far=(1.0, 40))
    assert feed.measures["d1"].verdict == "worse"


def test_a_late_road_state_does_not_drop_open_measures():
    feed = Feed().run(300).apply().run(400)
    late = RoadState(source="world", ts_sim=395, segments={}, junctions={})
    feed.meter.handle(late)
    feed.run(600)
    assert list(feed.measures) == ["d1"]
    assert feed.measures["d1"].after["samples"] == 36


def test_stale_segments_are_not_measured():
    feed = Feed().run(300).apply(params={"segments": ["s1", "far"], "speed_kmh": 20})
    fresh = feed._segment

    def frozen_s1(speed, queue):
        if queue == 30:  # s1: frozen since the apply
            return SegmentState(speed_mps=speed, queue_veh=30, quality=1.0, last_update=300)
        return fresh(speed, queue)

    feed._segment = frozen_s1
    feed.run(600, queue=30)
    # s1 counts for the 3 samples up to 15 s old, `far` (queue 5) for all 36
    assert feed.measures["d1"].after["mean_queue_veh"] == pytest.approx((3 * 35 + 33 * 5) / 36)
