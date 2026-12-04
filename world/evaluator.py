"""Look-ahead: plays intervention options forward on copies of the live simulation (eval.result).

The live state is saved and loaded into a new SUMO in a worker process per option. What the
saved state forgets is carried over: lane permissions and speeds changed over TraCI, signal
programs made at runtime, lane-change modes, active executor actions and the weather.

Call `evaluate` and `evaluate_plan` from the thread that steps the live world: the live state
is captured before the first `await`. Waiting for workers never blocks that thread, and a
failure is returned as a status, never raised.

`background=True` (the what-if sandbox) plays one copy at a time and gives way to live requests.
"""

import asyncio
import multiprocessing
import pickle
import tempfile
import time
from pathlib import Path
from xml.sax.saxutils import quoteattr

from world import eval_worker
from world.messages import Action, EvalResult
from world.network import CONFIG

SETTINGS = CONFIG["evaluator"]
DO_NOTHING = "do_nothing"
DEFAULT_LANE_CHANGE_MODE = 1621  # SUMO's default; a saved state resets every vehicle to it
LANE_SETTERS = ("setAllowed", "setDisallowed", "setMaxSpeed")
PROGRAM_TYPES = {0: "static", 3: "actuated", 4: "NEMA", 5: "delay_based"}
POLL_S = 0.02


class _LaneLog:
    """Stands in for the live TraCI lane domain and notes every lane changed through it."""

    def __init__(self, domain, changed):
        self._domain = domain
        self._changed = changed

    def __getattr__(self, name):
        found = getattr(self._domain, name)
        if name not in LANE_SETTERS:
            return found

        def setter(lane_id, *args, **kwargs):
            self._changed.add(lane_id)
            return found(lane_id, *args, **kwargs)

        return setter


class _Pool:
    """Worker processes started ahead of need, so an option does not wait for imports."""

    def __init__(self, size):
        self._size = size
        self._context = multiprocessing.get_context("spawn")
        self._idle = []  # (process, connection)
        self._ready = []  # taken, then handed back unused

    def fill(self):
        self._idle = [(p, c) for p, c in self._idle if p.is_alive()]
        while len(self._idle) < self._size:
            parent, child = self._context.Pipe()
            process = self._context.Process(target=eval_worker.serve, args=(child,), daemon=True)
            process.start()
            child.close()
            self._idle.append((process, parent))

    async def take(self):
        """A worker that has said it is ready."""
        while True:
            if self._ready:
                return self._ready.pop()
            self.fill()
            for worker in list(self._idle):
                process, conn = worker
                if not conn.poll():
                    continue
                self._idle.remove(worker)
                try:
                    if conn.recv() == "ready":
                        self.fill()
                        return worker
                except (EOFError, OSError):
                    pass
                process.terminate()
            await asyncio.sleep(POLL_S)

    def give_back(self, worker):
        self._ready.append(worker)

    def close(self):
        for process, conn in self._idle + self._ready:
            process.terminate()
            conn.close()
        self._idle, self._ready = [], []


class Evaluator:
    def __init__(self, publish, executor=None, weather=None, max_workers=None):
        self._publish = publish
        self._executor = executor
        self._weather = weather
        self._max = max_workers or SETTINGS["max_workers"]
        self._pool = None
        self._world = None
        self._loop = self._slots = None
        self._live = 0  # live requests being played
        self._folder = tempfile.TemporaryDirectory()
        self._saved = 0
        self._changed = set()
        self._base_programs = set()

    def attach(self, world):
        self._world = world
        world.on_start(self._on_start)
        world.on_step(self._watch)
        if world.conn is not None:
            self._on_start(world)  # changes made before now are not seen
        self._pool = _Pool(self._max)
        self._pool.fill()

    def close(self):
        if self._pool:
            self._pool.close()
        self._folder.cleanup()

    async def evaluate(self, plan_id, option, horizon_s=None, timeout_s=None):
        """Play one option forward. Equity needs do-nothing, so it is None here unless this is do-nothing."""
        horizon_s, timeout_s = self._defaults(horizon_s, timeout_s)
        option = _option(option)
        ts_sim, raws = await self._run([option], horizon_s, timeout_s)
        equity = 0.0 if option["option_id"] == DO_NOTHING else None
        result = self._result(plan_id, option, horizon_s, ts_sim, raws[0], equity)
        self._publish(result)
        return result

    async def evaluate_plan(self, plan_id, options, horizon_s=None, timeout_s=None, background=False):
        """Play every option and do-nothing (first in the list) forward from the same live state."""
        horizon_s, timeout_s = self._defaults(horizon_s, timeout_s)
        options = [_option({"option_id": DO_NOTHING, "actions": []})] + [
            o for o in map(_option, options) if o["option_id"] != DO_NOTHING
        ]
        ts_sim, raws = await self._run(options, horizon_s, timeout_s, background=background)
        baseline = raws[0]
        results = [
            self._result(plan_id, o, horizon_s, ts_sim, raw, _equity(o, raw, baseline))
            for o, raw in zip(options, raws)
        ]
        for result in results:
            self._publish(result)
        return results

    async def inspect(self, option, horizon_s, timeout_s, what):
        """Play one option forward and return all the copy measured, plus what `what` asks to see.

        `what` may hold: lanes (ids) and vehicles (ids) as the copy starts, adapted ([vehicle,
        edge] pairs) travel times as it starts, signals (per step), positions and active
        (action ids) at the end. For tests and debugging.
        """
        _, raws = await self._run([_option(option)], horizon_s, timeout_s, what)
        return raws[0]

    # Live side

    def _on_start(self, world):
        self._changed.clear()
        tl = world.conn.trafficlight
        self._base_programs = {(t, logic.programID) for t in tl.getIDList() for logic in tl.getAllProgramLogics(t)}
        self._watch(world)

    def _watch(self, world):
        if not isinstance(world.conn.lane, _LaneLog):  # new connection after a restart
            world.conn.lane = _LaneLog(world.conn.lane, self._changed)

    def _capture(self):
        """Save the live state now. Returns the pickled job and the files it uses."""
        world = self._world
        if world is None or world.conn is None:
            raise RuntimeError("no live simulation to copy")
        self._watch(world)
        conn = world.conn
        self._saved += 1
        state = Path(self._folder.name) / f"state-{self._saved}.xml"
        conn.simulation.saveState(str(state))
        files = [state]
        programs = self._programs(conn)
        if programs:
            files.append(Path(self._folder.name) / f"programs-{self._saved}.add.xml")
            files[-1].write_text(programs, encoding="utf-8")
        vehicles = list(conn.vehicle.getIDList())
        modes = {}
        for vehicle in vehicles:
            mode = conn.vehicle.getLaneChangeMode(vehicle)
            if mode != DEFAULT_LANE_CHANGE_MODE:
                modes[vehicle] = mode
        lane = conn.lane
        job = {
            "profile": world.scenario,
            "seed": world.seed,
            "state": str(state),
            "programs": str(files[1]) if programs else None,
            "lanes": {x: (lane.getAllowed(x), lane.getDisallowed(x), lane.getMaxSpeed(x)) for x in sorted(self._changed)},
            "lane_change_modes": modes,
            "actions": self._executor.copy_actions() if self._executor else None,
            "weather": self._weather.copy_state() if self._weather else None,
        }
        return pickle.dumps(job), files  # pickled now, so later live steps cannot change it

    def _programs(self, conn):
        """Signal programs added at runtime, as an additional file (or "" if none)."""
        logics = []
        tl = conn.trafficlight
        for tls in tl.getIDList():
            for logic in tl.getAllProgramLogics(tls):
                if (tls, logic.programID) in self._base_programs:
                    continue
                phases = "".join(
                    f"<phase duration={quoteattr(str(p.duration))} state={quoteattr(p.state)}"
                    f" minDur={quoteattr(str(p.minDur))} maxDur={quoteattr(str(p.maxDur))}/>"
                    for p in logic.phases
                )
                logics.append(
                    f"<tlLogic id={quoteattr(tls)} programID={quoteattr(logic.programID)}"
                    f" type={quoteattr(PROGRAM_TYPES[logic.type])} offset={quoteattr(str(logic.offset))}>"
                    f"{phases}</tlLogic>"
                )
        return f"<additional>{''.join(logics)}</additional>" if logics else ""

    # Workers

    async def _run(self, options, horizon_s, timeout_s, inspect=None, background=False):
        """Raw worker results for each option, all from one capture of the live state."""
        try:
            ts_sim = self._world.ts_sim if self._world else 0.0
            job, files = self._capture()
        except Exception as error:
            return ts_sim, [_error(f"could not copy the live simulation: {error}") for _ in options]
        try:
            if background:
                raws = [await self._look_when_idle(job, o, horizon_s, timeout_s) for o in options]
            else:
                self._live += 1
                try:
                    raws = await asyncio.gather(*(
                        self._look(job, o, horizon_s, timeout_s, inspect or {}) for o in options
                    ))
                finally:
                    self._live -= 1
        finally:
            for file in files:
                file.unlink(missing_ok=True)
        return ts_sim, raws

    async def _look(self, job, option, horizon_s, timeout_s, inspect):
        if "error" in option:
            return _error(option["error"])
        async with self._slot():
            return await self._play(job, option, horizon_s, timeout_s, inspect)

    async def _look_when_idle(self, job, option, horizon_s, timeout_s):
        """Play only while no live request is running; start again if one interrupts."""
        if "error" in option:
            return _error(option["error"])
        raw = None
        while raw is None:
            while self._live:
                await asyncio.sleep(POLL_S)
            raw = await self._play(job, option, horizon_s, timeout_s, {}, give_way=True)
        return raw

    async def _play(self, job, option, horizon_s, timeout_s, inspect, give_way=False):
        """Run one option in one worker. None: gave way to a live request."""
        deadline = time.monotonic() + timeout_s
        process = conn = None
        try:
            process, conn = await asyncio.wait_for(self._pool.take(), timeout_s)
            if give_way and self._live:
                self._pool.give_back((process, conn))
                process = None
                return None
            conn.send((job, option["actions"], horizon_s, inspect))
            while not conn.poll():
                if give_way and self._live:
                    return None
                if time.monotonic() >= deadline:
                    return {"status": "timeout", "detail": f"over {timeout_s:g} s"}
                await asyncio.sleep(POLL_S)
            return conn.recv()
        except (asyncio.TimeoutError, TimeoutError):
            return {"status": "timeout", "detail": f"no worker within {timeout_s:g} s"}
        except Exception as error:
            return _error(f"worker stopped: {type(error).__name__}: {error}")
        finally:
            if process is not None:
                process.terminate()  # done, over budget, or giving way
                conn.close()

    def _slot(self):
        """At most max_workers copies at once (one semaphore per event loop)."""
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop, self._slots = loop, asyncio.Semaphore(self._max)
        return self._slots

    def _defaults(self, horizon_s, timeout_s):
        return (horizon_s or SETTINGS["horizon_s"], timeout_s or SETTINGS["timeout_s"])

    def _result(self, plan_id, option, horizon_s, ts_sim, raw, equity):
        fields = {}
        if raw["status"] == "ok":
            fields = {name: raw[name] for name in ("delay_s", "queue_veh", "conflicts", "ev_eta_s", "disruption")}
            fields["equity"] = equity
        return EvalResult(
            source="world", ts_sim=ts_sim, plan_id=plan_id, option_id=option["option_id"],
            status=raw["status"], horizon_s=horizon_s, detail=raw.get("detail", ""), **fields,
        )


def _option(option):
    """{option_id, actions as dicts}; a malformed option keeps an `error` instead."""
    get = option.get if isinstance(option, dict) else lambda name, default=None: getattr(option, name, default)
    option_id = str(get("option_id", ""))
    try:
        actions = [a if isinstance(a, Action) else Action.model_validate(a) for a in get("actions", [])]
    except (TypeError, ValueError) as error:
        return {"option_id": option_id, "actions": [], "error": f"bad option: {error}"}
    return {"option_id": option_id, "actions": [a.model_dump() for a in actions]}


def _error(detail):
    return {"status": "error", "detail": detail}


def _equity(option, raw, baseline):
    """Delay on the approaches of the junctions the option touches (all approaches if none),
    minus the same figure for do-nothing."""
    if option["option_id"] == DO_NOTHING:
        return 0.0
    if raw["status"] != "ok" or baseline["status"] != "ok":
        return None
    approaches = raw["approaches"]
    touched = set()
    for action in option["actions"]:
        params = action["params"]
        touched.update([params["junction_id"]] if "junction_id" in params else params.get("junction_ids", []))
    chosen = [j for j in touched if j in approaches] or list(approaches)
    segments = {s for j in chosen for s in approaches[j]}
    return sum(raw["approach_delay"][s] - baseline["approach_delay"][s] for s in segments)
