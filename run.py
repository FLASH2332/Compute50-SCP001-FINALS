"""Entry point: wires bus, trace store, approval desk, coordinator, API and a fake or real world.

uv run python run.py --world=fake --brains=fake --llm=off --scenario S02 --speed 1 [--no-ui]
"""

import argparse
import asyncio
import gzip
import json
import logging
import os
import queue
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent
log = logging.getLogger("run")
BRAIN_CLASSES = {  # name -> module; imported lazily so tests and --no-brains runs need none of them
    "Coordinator": "coordinator.agent", "ReportParser": "coordinator.report_parser",
    "Explainer": "coordinator.explainer", "LLMClient": "coordinator.llm_client", "TelegramBot": "bot.telegram",
}


def load_env(path: Path | str = ROOT / ".env") -> None:
    """KEY=VALUE lines into os.environ; variables already set win."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def parse_args(argv):
    a = argparse.ArgumentParser(prog="run.py")
    a.add_argument("--world", choices=["fake", "real"], default="fake")
    a.add_argument("--brains", choices=["fake", "real"], default="fake")
    a.add_argument("--llm", choices=["off", "cache", "live"], default=None)
    a.add_argument("--scenario", default=None, help="fixture name (fake world) or demand profile (real world)")
    a.add_argument("--speed", type=float, default=1.0)
    a.add_argument("--no-ui", action="store_true", help="do not start the API / console server")
    a.add_argument("--exit-after-replay", action="store_true")
    a.add_argument("--config", default="config/app.yaml")
    return a.parse_args(argv)


def default_factories() -> dict:
    import importlib
    return {n: getattr(importlib.import_module(m), n) for n, m in BRAIN_CLASSES.items()}


def load_net_info():
    from contracts.fixtures import Foreign
    with gzip.open(ROOT / "data/recordings/net_info.json.gz", "rt", encoding="utf-8") as f:
        net = json.load(f)
    return Foreign(type="net.info", source="world", ts_sim=0, provenance="SIM", **net)


def regenerated(m) -> bool:
    """Logged messages the live C agents publish again during a log replay (plans, parsed reports)."""
    return m.type in ("intervention.plan", "obs.parsed_report") and m.source.startswith("coordinator")


class Controls:
    """What the API may ask of the run (scenario restart) and what it reports (world/brains)."""

    def __init__(self, bus, cfg, args, scenario):
        self.bus, self.cfg, self.speed = bus, cfg, args.speed
        self.world, self.brains, self.scenario = args.world, args.brains, scenario
        self.replay_task = None
        self.trace = self.desk = self.coordinator = None  # set by amain; reset() clears whichever are present

    async def _stop_replay(self) -> None:
        if self.replay_task and not self.replay_task.done():
            self.replay_task.cancel()
            await asyncio.gather(self.replay_task, return_exceptions=True)
        await self.bus.drain()  # messages already queued must not land after the clear

    async def reset(self, scenario: str | None = None) -> None:
        """Forget the run (trace, cards, live state, plan counters); then replay `scenario` if given."""
        if self.world != "fake":
            raise NotImplementedError
        await self._stop_replay()
        self.bus.forget_run()  # before live_state, which sends consoles the new snapshot
        for part in (self.trace, self.desk, self.coordinator, getattr(self.bus, "live_state", None)):
            if part is not None:
                (part.clear if part is self.trace else part.reset)()
        if scenario:
            self.restart_scenario(scenario)

    async def replay_log(self, name: str) -> None:
        """Reset, then replay a recorded bus log from paths.log_dir (the caller has validated `name`)."""
        from bus.replay import replay
        await self.reset()
        self.replay_task = asyncio.get_running_loop().create_task(
            replay(self.bus, Path(self.cfg["paths"]["log_dir"]) / name, self.speed, fresh_ids=True, skip=regenerated))

    def restart_scenario(self, name: str) -> None:
        if self.world != "fake":
            raise NotImplementedError
        from bus.replay import replay
        if self.replay_task and not self.replay_task.done():
            self.replay_task.cancel()
        path = Path(self.cfg["paths"]["fixtures"]) / f"{name}.jsonl"
        self.scenario = name
        self.replay_task = asyncio.get_running_loop().create_task(
            replay(self.bus, path, self.speed, fresh_ids=True))


def start_real_world(bus, scenario, stop):
    """SUMO runs in its own thread; exec.command is handed to that thread so TraCI has one user."""
    from world.bridge import World
    from world.executor import Executor
    from world.sensors import Sensors

    world = World(publish=bus.publish)
    Sensors(bus.publish).attach(world)
    executor = Executor(bus.publish)
    executor.attach(world)
    commands: queue.SimpleQueue = queue.SimpleQueue()
    bus.subscribe("exec.command", commands.put, "executor")

    def loop():
        world.start(1, scenario)
        while not stop.is_set():
            while not commands.empty():
                try:
                    executor.handle(commands.get_nowait())
                except Exception:
                    log.exception("executor failed on a command")
            if not world.tick():
                stop.wait(0.05)
        world.close()

    t = threading.Thread(target=loop, name="world", daemon=True)
    t.start()
    return t


def start_real_brains():
    """Returns an error text, or None when brains and guard started."""
    import importlib
    for name in ("brains", "guard"):
        try:
            mod = importlib.import_module(name)
        except ImportError as e:
            return f"--brains=real needs package {e.name or name!r} (Person B), which is not installed"
        if not hasattr(mod, "start"):
            return f"--brains=real: package {name!r} has no start(bus, cfg)"
    return None


async def amain(args, factories=None) -> int:
    from api.approvals import ApprovalDesk
    from api.routes import llm_mode
    from api.server import create_app
    from bus.bus import Bus
    from bus.replay import replay
    from contracts.config import load_app_config
    from coordinator.trace import TraceStore

    if args.brains == "real" and (err := start_real_brains()):
        print(err, file=sys.stderr)
        return 2
    try:
        F = factories or default_factories()
    except ImportError as e:
        print(f"cannot start: missing module {e.name!r} (Brain slice not merged?)", file=sys.stderr)
        return 2

    cfg = load_app_config(args.config)
    mode = cfg["llm"]["mode"] = args.llm or llm_mode(cfg)
    scenario = args.scenario or ("S02" if args.world == "fake" else "am_peak")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    bus = Bus(Path(cfg["paths"]["log_dir"]) / f"{stamp}.jsonl")
    trace = TraceStore(cfg["paths"]["trace_db"])
    trace.attach(bus)
    from coordinator.playbook import Playbook
    playbook = Playbook(cfg["paths"]["playbook_db"])
    playbook.attach(bus)
    desk = ApprovalDesk(bus)
    desk.attach()
    llm = F["LLMClient"](cfg, mode)
    coordinator = F["Coordinator"](bus, cfg, llm)
    coordinator.start()
    parser = F["ReportParser"](bus, cfg, llm)
    parser.start()
    explainer = F["Explainer"](llm)
    controls = Controls(bus, cfg, args, scenario)
    controls.trace, controls.desk, controls.coordinator = trace, desk, coordinator

    if args.brains == "real":
        import brains
        import guard
        brains.start(bus, cfg)
        guard.start(bus, cfg)

    tasks, stop, world_thread, server, server_task = [], threading.Event(), None, None, None
    try:
        if not args.no_ui:
            import uvicorn
            app = create_app(bus, trace, desk, explainer, parser, cfg, controls, playbook)
            server = uvicorn.Server(uvicorn.Config(app, host=cfg["api"]["host"], port=cfg["api"]["port"],
                                                   log_level="warning"))
            server_task = asyncio.create_task(server.serve())
            tasks.append(server_task)
        if os.environ.get(cfg["bot"]["token_env"]):
            tasks.append(asyncio.create_task(F["TelegramBot"](bus, cfg).run()))

        bus.publish(load_net_info())
        if args.world == "fake":
            controls.replay_task = asyncio.create_task(replay(bus, Path(cfg["paths"]["fixtures"]) / f"{scenario}.jsonl",
                                                              args.speed))
        else:
            world_thread = start_real_world(bus, scenario, stop)

        if args.exit_after_replay and controls.replay_task:
            await controls.replay_task
            await bus.drain()
        else:
            await asyncio.Event().wait()  # until Ctrl-C
        return 0
    finally:
        stop.set()
        if server:
            server.should_exit = True  # uvicorn shuts down on its own; the rest is cancelled
        background = [t for t in (*tasks, controls.replay_task) if t]
        for t in background:
            if t is not server_task:
                t.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        if world_thread:
            world_thread.join(timeout=5)
        bus.close()


def main(argv=None, factories=None) -> int:
    args = parse_args(argv)
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        return asyncio.run(amain(args, factories))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
