import asyncio
import uuid
from pathlib import Path

from contracts.fixtures import load


async def replay(bus, path: Path | str, speed: float = 1.0, fresh_ids: bool = False, skip=None) -> int:
    """Publish a fixture in file order, pacing by ts_sim gaps / speed (0 = no sleeping).

    fresh_ids re-issues msg_ids so a repeated replay is not dropped by the bus de-dup.
    skip(msg) -> True leaves a message out (e.g. what the live agents will publish again).
    """
    run = uuid.uuid4().hex[:6]
    prev = None
    msgs = load(path)
    for m in msgs:
        if speed > 0 and prev is not None:
            await asyncio.sleep(max(0.0, (m.ts_sim - prev) / speed))
        prev = m.ts_sim
        if skip and skip(m):
            continue
        if fresh_ids:
            m = m.model_copy(update={"msg_id": f"{m.msg_id}~{run}"})
        bus.publish(m)
        await asyncio.sleep(0)  # let subscribers run between messages
    return len(msgs)
