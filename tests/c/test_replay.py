import time

from bus.bus import Bus
from bus.replay import replay


async def test_replay_preserves_order_and_gaps():
    bus, got = Bus(), []
    bus.subscribe("*", lambda m: got.append((m.msg_id, m.ts_sim, time.monotonic())), "s")
    n = await replay(bus, "fixtures/S02.jsonl", speed=0)
    await bus.drain()
    ids = [g[0] for g in got]
    assert n == 17 and ids == sorted(ids)  # fixture ids are numbered in file order

    got.clear()
    bus2 = Bus()
    bus2.subscribe("*", lambda m: got.append((m.msg_id, m.ts_sim, time.monotonic())), "s")
    await replay(bus2, "fixtures/S03.jsonl", speed=10)
    await bus2.drain()
    sim = [g[1] for g in got]
    for i in range(1, len(got)):
        sim_gap = (sim[i] - sim[i - 1]) / 10
        wall_gap = got[i][2] - got[i - 1][2]
        assert abs(wall_gap - sim_gap) < 0.05


async def test_replay_keeps_ids_and_fresh_ids_republish():
    bus, got = Bus(), []
    bus.subscribe("*", lambda m: got.append(m.msg_id), "s")
    await replay(bus, "fixtures/S03.jsonl", speed=0)
    await replay(bus, "fixtures/S03.jsonl", speed=0)  # same ids: dropped
    await bus.drain()
    n = len(got)
    await replay(bus, "fixtures/S03.jsonl", speed=0, fresh_ids=True)
    await bus.drain()
    assert len(got) == 2 * n


async def test_replay_skip_leaves_messages_out():
    from bus.bus import Bus
    from bus.replay import replay
    from run import regenerated
    bus, seen = Bus(), []
    bus.subscribe("*", lambda m: seen.append(m.type), "t")
    await replay(bus, "fixtures/S02.jsonl", speed=0, skip=lambda m: m.type == "eval.result")
    await bus.drain()
    assert "eval.result" not in seen and "decision.guarded" in seen
    plan = type("M", (), {"type": "intervention.plan", "source": "coordinator"})()
    adv = type("M", (), {"type": "intervention.proposal", "source": "coordinator.adversarial"})()
    assert regenerated(plan) and not regenerated(adv)
