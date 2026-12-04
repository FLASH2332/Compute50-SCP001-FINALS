"""A2: the bridge that runs SUMO, and its clock."""

import os
import signal

import pytest

from world.bridge import World
from world.clock import Clock
from world.network import PROFILES

BEGIN = PROFILES["offpeak"]


class FakeTime:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        assert seconds >= 0
        self.t += seconds


@pytest.fixture
def messages():
    return []


@pytest.fixture
def fake():
    return FakeTime()


@pytest.fixture
def world(messages, fake):
    world = World(publish=messages.append, clock=Clock(now=fake.now, sleep=fake.sleep))
    yield world
    world.close()


def step(world, count):
    for _ in range(count):
        world.step()


def positions(world):
    return {v: world.conn.vehicle.getPosition(v) for v in world.conn.vehicle.getIDList()}


def health(messages):
    return [m for m in messages if m.type == "system.health"]


def test_step_advances_ts_sim(world):
    world.start(seed=1, scenario="offpeak")
    assert world.ts_sim == BEGIN
    step(world, 5)
    assert world.ts_sim == BEGIN + 5


def test_health_is_published_every_10_sim_seconds(world, messages):
    world.start(seed=1, scenario="offpeak")
    step(world, 30)
    sent = health(messages)
    assert [m.ts_sim for m in sent] == [BEGIN, BEGIN + 10, BEGIN + 20, BEGIN + 30]
    assert {(m.status, m.module, m.source, m.provenance) for m in sent} == {("ok", "world", "world", "SIM")}
    assert len({m.msg_id for m in sent}) == len(sent)


def test_pause_stops_publishing_not_process(world, messages):
    seen = []
    world.on_step(lambda w: seen.append(w.ts_sim))
    world.start(seed=1, scenario="offpeak")
    assert world.tick()
    world.pause()
    published, stepped = len(messages), len(seen)
    for _ in range(30):
        assert not world.tick()
    assert (len(messages), len(seen), world.ts_sim) == (published, stepped, BEGIN + 1)
    assert world.conn.simulation.getTime() == BEGIN + 1  # SUMO still answers
    world.resume()
    assert world.tick()
    assert world.ts_sim == BEGIN + 2


def test_speed_paces_ticks(world, fake):
    world.start(seed=1, scenario="offpeak")
    for factor, wall in ((1, 10.0), (5, 2.0)):
        world.set_speed(factor)
        before = fake.t
        for _ in range(10):
            world.tick()
        assert fake.t - before == pytest.approx(wall)


@pytest.mark.parametrize("factor", [0, 0.5, 6])
def test_speed_outside_1x_to_5x_refused(world, factor):
    with pytest.raises(ValueError):
        world.set_speed(factor)


def test_slow_sim_reports_degraded_and_never_skips_steps(world, messages, fake):
    cost = [2.0]
    seen = []

    def slow(w):
        seen.append(w.ts_sim)
        fake.t += cost[0]

    world.on_step(slow)
    world.start(seed=1, scenario="offpeak")
    for _ in range(5):
        world.tick()
    assert seen == [BEGIN + n for n in range(1, 6)]
    assert [m.status for m in health(messages)].count("degraded") == 1
    cost[0] = 0.0
    world.tick()
    assert health(messages)[-1].status == "ok"


def test_reset_gives_identical_first_60s(world):
    def first_minute():
        frames = []
        for _ in range(60):
            world.step()
            frames.append(positions(world))
        return frames

    world.start(seed=3, scenario="offpeak")
    first = first_minute()
    assert first[-1]
    step(world, 15)
    world.reset()
    assert world.ts_sim == BEGIN
    assert first_minute() == first


def test_sumo_crash_reports_down_and_restarts_from_last_snapshot(world, messages):
    world.start(seed=1, scenario="offpeak")
    step(world, 60)
    at_snapshot = positions(world)
    step(world, 15)
    old_pid = world.pid
    os.kill(old_pid, signal.SIGTERM)

    world.step()

    assert [m.status for m in health(messages)][-2:] == ["down", "ok"]
    assert world.pid != old_pid
    assert world.ts_sim == BEGIN + 60
    restored = positions(world)
    assert restored.keys() == at_snapshot.keys()
    for vehicle, position in restored.items():
        assert position == pytest.approx(at_snapshot[vehicle], abs=0.01), vehicle
    step(world, 5)
    assert world.ts_sim == BEGIN + 65
