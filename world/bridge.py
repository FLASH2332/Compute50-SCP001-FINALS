"""Runs SUMO over TraCI and keeps it running."""

import tempfile
import uuid
from pathlib import Path

import sumo
import traci
from traci.exceptions import FatalTraCIError

from world.clock import Clock
from world.messages import SystemHealth
from world.network import sumo_args

SUMO = str(Path(sumo.SUMO_HOME) / "bin" / "sumo")
STEP_S = 1.0
HEALTH_EVERY_S = 10
SNAPSHOT_EVERY_S = 30


class World:
    """The live simulation. `scenario` is a demand profile name until A8 adds scenarios."""

    def __init__(self, publish, clock=None):
        self._publish = publish
        self._clock = clock or Clock()
        self._listeners = []
        self._start_listeners = []
        self._folder = tempfile.TemporaryDirectory()
        self._snapshot = str(Path(self._folder.name) / "snapshot.xml")
        self._label = f"world-{uuid.uuid4().hex}"
        self._run = None
        self.conn = None  # TraCI connection; sensors read it, the executor writes to it
        self.ts_sim = 0.0
        self.paused = False
        self.status = "ok"

    @property
    def pid(self):
        return self.conn._process.pid

    @property
    def scenario(self):
        return self._run[0] if self._run else None

    @property
    def seed(self):
        return self._run[1] if self._run else None

    def on_step(self, listener):
        """Call `listener(world)` after every simulation step."""
        self._listeners.append(listener)

    def on_start(self, listener):
        """Call `listener(world)` on every start and reset (not on crash recovery)."""
        self._start_listeners.append(listener)

    def start(self, seed, scenario):
        self._disconnect()
        self._run = (scenario, seed)
        self.paused = False
        self.status = "ok"
        self._connect()
        self._save_snapshot()
        for listener in self._start_listeners:
            listener(self)
        self._report()

    def reset(self):
        scenario, seed = self._run
        self.start(seed, scenario)

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def set_speed(self, factor):
        self._clock.set_speed(factor)

    def step(self):
        """Advance one simulation step. After a SUMO crash, restore instead of advancing."""
        try:
            self.conn.simulationStep()
            self.ts_sim = self.conn.simulation.getTime()
            for listener in self._listeners:
                listener(self)
            if self.ts_sim - self._snapshot_at >= SNAPSHOT_EVERY_S:
                self._save_snapshot()
        except (FatalTraCIError, OSError) as error:
            self._recover(error)
            return
        if self.ts_sim - self._health_at >= HEALTH_EVERY_S:
            self._report()

    def tick(self):
        """One paced step for the run loop. Returns False while paused."""
        if self.paused:
            return False
        on_time = self._clock.pace(self.step, STEP_S)
        status = "ok" if on_time else "degraded"
        if status != self.status:
            self.status = status
            self._report("" if on_time else f"slower than {self._clock.speed:g}x")
        return True

    def close(self):
        self._disconnect()
        self._folder.cleanup()

    def _connect(self, *extra):
        scenario, seed = self._run
        traci.start(
            [SUMO, *sumo_args(scenario, seed), "--no-step-log", "--no-warnings", *extra],
            label=self._label,
        )
        self.conn = traci.getConnection(self._label)
        self.ts_sim = self.conn.simulation.getTime()

    def _disconnect(self):
        if self.conn is None:
            return
        process = self.conn._process
        try:
            self.conn.close()
        except (FatalTraCIError, OSError):
            process.kill()
            process.wait()
        self.conn = None

    def _save_snapshot(self):
        self.conn.simulation.saveState(self._snapshot)
        self._snapshot_at = self.ts_sim

    def _recover(self, error):
        self._report(f"SUMO stopped: {error}", status="down")
        self._disconnect()
        self._connect("--load-state", self._snapshot)
        self.status = "ok"
        self._report(f"restarted from {self._snapshot_at:g}")

    def _report(self, detail="", status=None):
        self._health_at = self.ts_sim
        self._publish(SystemHealth(
            source="world", module="world", ts_sim=self.ts_sim,
            status=status or self.status, detail=detail,
        ))
