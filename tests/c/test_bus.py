import asyncio
import json

from bus.bus import Bus
from contracts.fixtures import Foreign
from contracts.messages import SystemHealth


def road(i, **kw):
    return Foreign(type="road.state", source="world", ts_sim=float(i), msg_id=f"r{i}", **kw)


def guarded(i):
    return Foreign(type="decision.guarded", source="guard", ts_sim=float(i), msg_id=f"g{i}",
                   correlation_id="c1")


async def test_handler_exception_does_not_stop_others():
    bus = Bus()
    got, health = [], []

    def bad(m):
        raise RuntimeError("boom")

    bus.subscribe("decision.*", bad, "bad")
    bus.subscribe("decision.*", got.append, "good")
    bus.subscribe("system.health", health.append, "h")
    for i in range(3):
        bus.publish(guarded(i))
    await bus.drain()
    assert len(got) == 3  # same subscriber keeps going after its own failures
    assert any(h.module == "bad" and h.status == "degraded" for h in health)


async def test_duplicate_msg_id_delivered_once():
    bus, got = Bus(), []
    bus.subscribe("*", got.append, "s")
    bus.publish(guarded(1))
    bus.publish(guarded(1))
    await bus.drain()
    assert len(got) == 1


async def test_unauthorised_publisher_rejected():
    bus, got = Bus(), []
    bus.subscribe("system.health", got.append, "s")
    bad = Foreign(type="exec.command", source="coordinator", ts_sim=1.0)
    assert bus.publish(bad) is False
    await bus.drain()
    assert [(h.module, h.status) for h in got] == [("bus", "degraded")]
    assert bus.latest("exec.command") is None


async def test_slow_subscriber_does_not_block_publisher():
    bus, slow_state, slow_events = Bus(), [], []

    async def slow(m):
        await asyncio.sleep(0.01)
        (slow_state if m.type == "road.state" else slow_events).append(m)

    bus.subscribe("*", slow, "slow")
    for i in range(100):
        bus.publish(road(i))
    for i in range(100):
        bus.publish(guarded(i))
    await bus.drain()
    assert len(slow_state) <= 3 and slow_state[-1].msg_id == "r99"
    assert len(slow_events) == 100


async def test_history_by_correlation_id():
    bus = Bus()
    bus.publish(guarded(1))
    bus.publish(road(2))
    assert [m.msg_id for m in bus.history("c1")] == ["g1"]
    assert bus.latest("road.state").msg_id == "r2"


async def test_jsonl_log_one_line_per_message(tmp_path):
    bus = Bus(log_path=tmp_path / "x" / "log.jsonl")
    bus.publish(road(1))
    bus.publish(guarded(2))
    bus.publish(guarded(2))  # duplicate is not logged
    lines = (tmp_path / "x" / "log.jsonl").read_text().splitlines()
    assert [json.loads(line)["msg_id"] for line in lines] == ["r1", "g2"]


async def test_accepts_foreign_model_objects():
    class Theirs:  # not an Envelope: only the duck-typed surface
        source, type, msg_id, ts_sim, correlation_id = "world", "road.state", "t1", 1.0, None

        def model_dump_json(self):
            return "{}"

    bus, got = Bus(), []
    bus.subscribe("road.*", got.append, "s")
    assert bus.publish(Theirs())
    await bus.drain()
    assert len(got) == 1


async def test_drain_covers_cascades():
    bus, seen = Bus(), []
    bus.subscribe("decision.guarded", lambda m: bus.publish(SystemHealth(
        source="x", ts_sim=0, module="m", status="ok", msg_id="h")), "a")
    bus.subscribe("system.health", seen.append, "b")
    bus.publish(guarded(1))
    await bus.drain()
    assert len(seen) == 1


async def test_publish_from_other_thread():
    bus, got = Bus(), []
    bus.subscribe("*", got.append, "s")
    await asyncio.get_running_loop().run_in_executor(None, bus.publish, guarded(1))
    await bus.drain()
    assert len(got) == 1
