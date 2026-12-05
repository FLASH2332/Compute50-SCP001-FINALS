"""In-process asyncio bus: topic permissions, de-dup, JSONL log, per-subscriber queues.

Duck-typed on purpose: A's world.messages objects arrive here too, so only
msg.source / type / msg_id / ts_sim / model_dump_json() are used.
"""

import asyncio
import inspect
import itertools
import logging
import threading
from collections import OrderedDict, defaultdict
from fnmatch import fnmatchcase
from pathlib import Path

from bus.log import JsonlLog
from contracts.messages import SystemHealth
from contracts.topics import TOPICS, may_publish

log = logging.getLogger("bus")
SEEN_MAX = 50_000


class _Sub:
    def __init__(self, name, pattern, handler):
        self.name, self.pattern, self.handler = name, pattern, handler
        self.items: dict = {}  # insertion-ordered; state topics share one slot per type
        self.wake = asyncio.Event()
        self.task = None
        self.busy = False


class Bus:
    def __init__(self, log_path: Path | str | None = None, topics=TOPICS, loop=None):
        self._topics = topics
        self._loop = loop
        self._log = JsonlLog(log_path) if log_path else None
        self._subs: list[_Sub] = []
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._history: dict[str, list] = defaultdict(list)  # shortcut: unbounded, fine for a demo run
        self._latest: dict[str, object] = {}
        self._keys = itertools.count()
        self._inflight = 0  # off-loop publishes not yet accepted
        self._lock = threading.Lock()
        self.ts_sim = 0.0

    def bind_loop(self, loop) -> None:
        self._loop = self._loop or loop

    def publish(self, msg) -> bool:
        if not may_publish(msg.source, msg.type):
            self._reject(msg)
            return False
        running = self._capture_loop()
        if self._loop is None:
            raise RuntimeError("Bus has no event loop yet")
        if running is self._loop:
            return self._accept(msg)
        with self._lock:
            self._inflight += 1
        self._loop.call_soon_threadsafe(self._accept_threadsafe, msg)
        return True

    def _capture_loop(self):
        """Remember the loop on first use from inside it; returns the running loop or None."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            return None
        self._loop = self._loop or running
        return running

    def subscribe(self, pattern: str, handler, name: str) -> None:
        self._capture_loop()
        self._subs.append(_Sub(name, pattern, handler))

    def unsubscribe(self, name: str) -> None:
        for s in [s for s in self._subs if s.name == name]:
            self._subs.remove(s)
            if s.task:
                s.task.cancel()

    def history(self, correlation_id: str) -> list:
        return list(self._history.get(correlation_id, ()))

    def latest(self, type: str):
        return self._latest.get(type)

    def forget_run(self) -> None:
        """A new run starts: drop the clock and the last readings. net.info describes the map, so it stays."""
        self.ts_sim = 0.0
        self._latest = {t: m for t, m in self._latest.items() if t == "net.info"}

    async def drain(self) -> None:
        """Wait until every queue is empty and no handler runs (so cascades finish too)."""
        while self._inflight or any(s.items or s.busy for s in self._subs):
            await asyncio.sleep(0.001)

    def close(self) -> None:
        for s in self._subs:
            if s.task:
                s.task.cancel()
        if self._log:
            self._log.close()

    def _reject(self, msg) -> None:
        detail = f"unauthorised publish of {msg.type} by {msg.source}"
        log.warning(detail)
        if msg.type != "system.health":
            self._health("bus", detail)

    def _health(self, module: str, detail: str) -> None:
        self.publish(SystemHealth(source="bus", ts_sim=self.ts_sim, module=module,
                                  status="degraded", detail=detail[:300]))

    def _accept_threadsafe(self, msg) -> None:
        with self._lock:
            self._inflight -= 1
        self._accept(msg)

    def _accept(self, msg) -> bool:
        if msg.msg_id in self._seen:
            return False
        self._seen[msg.msg_id] = None
        if len(self._seen) > SEEN_MAX:
            self._seen.popitem(last=False)
        self.ts_sim = max(self.ts_sim, getattr(msg, "ts_sim", 0.0))
        if self._log:
            self._log.append(msg)
        cid = getattr(msg, "correlation_id", None)
        if cid:
            self._history[cid].append(msg)
        self._latest[msg.type] = msg
        state = self._topics[msg.type].kind == "state"
        for s in self._subs:
            if fnmatchcase(msg.type, s.pattern):
                key = ("state", msg.type) if state else next(self._keys)
                s.items.pop(key, None)  # re-insert so the latest state message is also the last
                s.items[key] = msg
                if s.task is None:
                    s.task = asyncio.get_running_loop().create_task(self._work(s))
                s.wake.set()
        return True

    async def _work(self, sub: _Sub) -> None:
        while True:
            if not sub.items:
                sub.wake.clear()
                await sub.wake.wait()
                continue
            msg = sub.items.pop(next(iter(sub.items)))
            sub.busy = True
            try:
                result = sub.handler(msg)
                if inspect.isawaitable(result):
                    await result
            except Exception as e:  # a bad subscriber must never stop the bus
                log.exception("subscriber %s failed on %s", sub.name, msg.type)
                if msg.type != "system.health":
                    self._health(sub.name, f"{type(e).__name__}: {e}")
            finally:
                sub.busy = False
