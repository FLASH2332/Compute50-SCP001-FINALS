"""All of Person A's modules in one thread, so that TraCI has one user.

The thread runs its own asyncio loop: it steps the simulation, takes what other threads hand it
(commands, advisories, scenario events, look-ahead requests) between steps, and the look-ahead
saves the live state from the same thread, as world/evaluator.py requires.
"""

import asyncio
import logging
import threading

from data.context import Context
from world.benchmark import Twin
from world.bridge import STEP_S, World
from world.clock import Clock
from world.evaluator import Evaluator
from world.executor import Executor
from world.injector import SCENARIO_DIR, Injector, load_scenario, resolve_scenario
from world.outcomes import Outcomes
from world.sensors import Sensors
from vision.cameras import CameraAgent
from world.weather import Weather

log = logging.getLogger("integration.world")
START_TIMEOUT_S = 120
OUTCOME_INPUTS = {"road.state", "safety.conflicts", "exec.command", "exec.result", "system.health"}


class LiveWorld:
    def __init__(self, publish, scenario="S02", seed=None, speed=1.0, paced=True, twin=True):
        """`scenario` is a scenario in world/scenarios or a demand profile; `publish` must be thread-safe."""
        self._out = publish
        self._scenario, self._seed = resolve_scenario(scenario), seed  # "crash-hosur-road" -> "S02"
        self._speed, self._paced, self._with_twin = speed, paced, twin
        self.now = 0.0
        self._loop = self._thread = self._failure = None
        self._ready = threading.Event()
        self._stopping = threading.Event()

    def start(self):
        """Returns once the simulation is running; raises what stopped it from starting."""
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="world", daemon=True)
        self._thread.start()
        if not self._ready.wait(START_TIMEOUT_S):
            raise TimeoutError("the world did not start")
        if self._failure:
            self._thread.join(timeout=10)
            raise self._failure

    def stop(self):
        self._stopping.set()
        if self._thread:
            self._thread.join(timeout=30)

    def deliver(self, message):
        """Hand an exec.command or obs.advisory (world messages) to the world. Any thread."""
        self._soon(self._take, message)

    def trigger(self, event):
        """Apply a scenario event, as the demo buttons do. Any thread."""
        self._soon(self._injector_trigger, event)

    def expect(self, decision_id, result):
        """The eval.result of the option a decision carries out, for outcome.measure."""
        self._soon(lambda: self._outcomes.expect(decision_id, result))

    async def evaluate_plan(self, plan_id, options, horizon_s=None, timeout_s=None):
        """`Evaluator.evaluate_plan`, callable from any event loop."""
        asked = self._evaluator.evaluate_plan(plan_id, options, horizon_s=horizon_s, timeout_s=timeout_s)
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(asked, self._loop))

    # world thread from here

    def _soon(self, work, *args):
        self._loop.call_soon_threadsafe(self._safely, work, *args)

    @staticmethod
    def _safely(work, *args):
        try:
            work(*args)
        except Exception:
            log.exception("the world could not take %s", args)

    def _take(self, message):
        if message.type == "exec.command":
            self._outcomes.handle(message)
            self._executor.handle(message)
        elif message.type == "obs.advisory":
            self._context.advisory(message)

    def _injector_trigger(self, event):
        self._injector.trigger(event)

    def _publish(self, message):
        self._out(message)
        if message.type in OUTCOME_INPUTS:
            self._outcomes.handle(message)

    def _build(self, spare):
        publish = self._publish
        self._outcomes = Outcomes(publish)
        world = World(publish=publish, clock=Clock(sleep=spare.append))
        world.set_speed(self._speed)
        sensors = self._sensors(publish)
        sensors.attach(world)
        self._injector = Injector(world, sensors=sensors)
        weather = Weather(publish=publish, injector=self._injector)
        weather.attach(world)
        self._context = Context(publish=publish, injector=self._injector)
        self._context.attach(world)
        self._cameras = CameraAgent(publish)
        self._cameras.attach(world, self._injector)
        self._executor = Executor(publish)
        self._executor.attach(world)
        self._evaluator = Evaluator(publish, self._executor, weather)
        self._evaluator.attach(world)
        self._twin = Twin(publish) if self._with_twin else None
        if self._twin:
            self._twin.attach(world, self._injector)
        world.on_step(lambda live: setattr(self, "now", live.ts_sim))
        return world

    def _sensors(self, publish):
        """Silk Board's sensors, or a loaded network's when the scenario runs on one (world/net_loader.py)."""
        profile = self._scenario
        if (SCENARIO_DIR / f"{self._scenario}.yaml").exists():
            profile = load_scenario(self._scenario)["profile"]
        if profile.startswith("net:"):
            from world.net_loader import load
            return load(profile[4:]).make_sensors(publish, seed=self._seed or 1)
        return Sensors(publish=publish, seed=self._seed or 1)

    def _load(self, world):
        if (SCENARIO_DIR / f"{self._scenario}.yaml").exists():
            self._injector.load(self._scenario)
        else:  # a demand profile with no events
            self._injector.load({"seed": self._seed or 1, "profile": self._scenario, "events": []})
        self.now = world.ts_sim

    async def _main(self):
        self._loop = asyncio.get_running_loop()
        self._evaluator = self._twin = world = None
        spare = []  # the clock says how long to wait; we wait without blocking this loop
        try:
            world = self._build(spare)
            self._load(world)
        except Exception as error:
            self._failure = error
        self._ready.set()
        try:
            while not self._failure and not self._stopping.is_set():
                if not self._paced:
                    world.step()
                    await asyncio.sleep(0)
                elif world.tick():
                    await asyncio.sleep(spare.pop() if spare else 0)
                else:
                    await asyncio.sleep(STEP_S / 20)
        finally:
            for part in (self._evaluator, self._twin, world):
                if part:
                    self._safely(part.close)
