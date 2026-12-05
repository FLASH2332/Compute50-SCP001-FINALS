"""One entry point for all three parts on the real simulation.

    uv run python -m integration.run --scenario S02 --speed 1 [--llm off] [--no-ui] [--no-twin]

C's bus, approval desk, coordinator and console; A's world; B's decision pipeline and Guard.
C's own run.py is unchanged and still runs the fake world.

Not connected, and said so on system.health when asked for: reverting an applied action (nothing
in B issues a revert command) and standing approvals. Approvals expire in simulated time, so at
--speed 5 an operator has a fifth of the card's countdown.
"""

import argparse
import asyncio
import gzip
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import run as console_run  # C's entry point: its factories, controls and net.info
from api.approvals import NEEDS_HUMAN, ApprovalDesk
from api.routes import llm_mode
from api.server import create_app
from brains.person_a_adapter import PersonAEvaluatorAdapter, adapt_person_a_message, load_person_a_net_info
from brains.pipeline import DecisionPipeline
from bus.bus import Bus
from contracts.config import load_app_config
from contracts.messages import SystemHealth
from decision_contracts import messages as b
from integration import messages
from integration.params import Refused, Translator
from integration.world import LiveWorld
from world.evaluator import SETTINGS as EVAL_SETTINGS
from data import cameras as camera_data
from vision import clips as clip_library
from vision.video import VideoMode
from world.network import ROOT, load_network_info

log = logging.getLogger("integration")
NET_FILE = ROOT / "data/recordings/net_info.json.gz"
RECORDING = ROOT / "data/recordings/am_peak_seed1.jsonl.gz"
WORLD_INPUTS = {"road.state", "system.health", "safety.conflicts", "obs.emergency", "obs.weather",
                "context.road", "context.restriction", "exec.result", "outcome.measure", "twin.kpi"}
UNKNOWN_CONFIDENCE = 0.5  # a plan about an incident nobody confirmed (demo value)
TIMEOUT_CHECK_S = 0.5


def raw_net_info(loaded=None):
    """The net.info dict of Silk Board, or of a `world.net_loader.LoadedNetwork`."""
    if loaded is not None:
        return loaded.raw_net_info()
    with gzip.open(NET_FILE, "rt", encoding="utf-8") as handle:
        return json.load(handle)


class LookAhead:
    """A's evaluator as B's adapter calls it: options arrive in the Guard's form."""

    def __init__(self, live, translator):
        self._live, self._translator = live, translator

    async def evaluate_plan(self, plan_id, options, horizon_s=None, timeout_s=None):
        translated = [
            {**option, "actions": [
                {**action, "params": self._translator.to_world(
                    action["kind"], action["params"], self._live.now, action["ttl_s"])}
                for action in option["actions"]]}
            for option in options]
        # B's chooser always asks for 8 s; in the joined run a 600 s copy needs ~22 s, so the world's limit applies.
        return await self._live.evaluate_plan(plan_id, translated, horizon_s=horizon_s,
                                              timeout_s=EVAL_SETTINGS["timeout_s"])

    async def evaluate(self, plan_id, option, horizon_s=None, timeout_s=None):
        results = await self.evaluate_plan(plan_id, [option], horizon_s, timeout_s)
        return next(r for r in results if r.option_id == option["option_id"])


class BrainBridge:
    """Puts B's pipeline and Guard behind the bus."""

    def __init__(self, bus, pipeline, translator, clock=time.time, on_decision=None):
        """`on_decision(decision_id, eval_result)` is told what the look-ahead predicted."""
        self.bus, self.pipeline, self.translator = bus, pipeline, translator
        self.clock, self._on_decision = clock, on_decision
        self.now = 0.0
        self._originals = {}  # decision_id -> {action_id: bus action}
        self._pending = {}  # decision_id -> (wall deadline, incident_id)
        self._urgency = {}  # proposal_id -> urgency
        self._evals = {}  # (plan_id, option_id) -> eval.result

    def attach(self):
        self.bus.subscribe("*", self._observe, "brains")
        self.bus.subscribe("intervention.plan", self._plan, "brains.plans")
        self.bus.subscribe("operator.response", self._response, "brains.operator")

    def check_timeouts(self):
        """Run what the Guard allows for approval cards nobody answered in time."""
        for decision_id, (deadline, _) in list(self._pending.items()):
            if self.clock() < deadline:
                continue
            del self._pending[decision_id]
            result = self.pipeline.handle_timeout(decision_id, self.now)
            self._send(result.commands, decision_id)
            if result.escalate:
                self._health("guard.escalation", f"{decision_id} timed out: {result.reason}")

    # bus in

    def _observe(self, message):
        self.now = max(self.now, message.ts_sim)
        kind, source = message.type, message.source
        if kind == "intervention.proposal":
            self._urgency[message.proposal_id] = message.urgency
        elif kind == "eval.result":
            self._evals[(message.plan_id, message.option_id)] = message
        elif kind == "obs.parsed_report":
            report = messages.report_to_b(message)
            if report:
                self._process(report)
        elif kind == "system.mode":
            data = message.model_dump(mode="json")
            data["correlation_id"] = data.get("correlation_id") or "system-mode"
            self._process(b.SystemMode.model_validate(data))
        elif kind == "obs.camera":
            data = message.model_dump(mode="json")
            data["correlation_id"] = data.get("correlation_id") or "camera"
            self._process(b.ObsCamera.model_validate(data))
        elif kind == "event.incident":
            data = message.model_dump(mode="json")
            data["correlation_id"] = data.get("correlation_id") or data["incident_id"]
            self._process(b.EventIncident.model_validate(data))  # B's own are dropped as duplicates
        elif kind in WORLD_INPUTS and (source == "world" or source.startswith(("world.", "vision"))):
            for converted in adapt_person_a_message(message):
                self._process(converted)

    def _process(self, message):
        out = self.pipeline.process_message(message)
        for item in (*out.incidents, *out.risks, *out.forecasts, *out.health):
            self.bus.publish(messages.to_bus(item))
        for proposal in out.proposals:
            self.bus.publish(messages.proposal_to_bus(proposal, self.translator))
        if out.replan and out.replan.revert_actions:
            ids = ", ".join(a.action_id for a in out.replan.revert_actions)
            self._health("integration", f"revert wanted for {ids}, but nothing issues a revert command")

    async def _plan(self, message):
        if not message.source.startswith("coordinator"):
            return
        plan, refusals = messages.plan_to_b(message, self.translator)
        for action_id, why in refusals.items():
            self._health("integration", f"{plan.plan_id}: option with {action_id} dropped: {why}")
        originals = {a.action_id: a for option in message.options for a in option.actions}
        self.now = max(self.now, message.ts_sim)
        # the decision expires and its commands are timed from now, not from the last road.state
        self.pipeline.context.snapshot(now_sim=self.now)
        result, commands = await self.pipeline.choose_and_guard(plan, confidence=self._confidence(plan))
        guarded = result.guarded
        self._originals[guarded.decision_id] = originals
        # a newer decision about the same incident replaces the card, so the old one must not time out
        self._pending = {d: p for d, p in self._pending.items() if p[1] != guarded.incident_id}
        if any(v.tier.name in NEEDS_HUMAN for v in guarded.verdicts):
            self._pending[guarded.decision_id] = (self.clock() + guarded.timeout_s, guarded.incident_id)
        sources = [p for o in message.options if o.option_id == guarded.option_id for p in o.source_proposals]
        urgency = max((self._urgency[p] for p in sources if p in self._urgency), default=None)
        self.bus.publish(messages.choice_to_bus(result))
        self.bus.publish(messages.guarded_to_bus(guarded, originals, urgency))
        if result.operator_alert:
            self._health("guard.escalation", result.operator_alert)
        predicted = self._evals.get((guarded.plan_id, guarded.option_id))
        if self._on_decision and predicted:
            self._on_decision(guarded.decision_id, predicted)
        self._send(commands, guarded.decision_id)

    def _response(self, message):
        response = messages.response_to_b(message)
        if response is None:
            self._health("integration", f"{message.response}: standing approvals are not connected")
            return
        if response.decision == "revert":
            self._health("integration", f"revert of {response.action_ids} is not connected: nothing runs")
            return
        self._pending.pop(response.decision_id, None)
        result = self.pipeline.authorize_operator(response)
        self._send(result.commands, response.decision_id)
        if response.decision == "approve":
            for action_id, why in result.refusals.items():
                self._health("guard", f"{action_id} not run: {why}")

    # bus out

    def _confidence(self, plan):
        incident = self.pipeline.context.snapshot().incidents.get(plan.incident_id)
        if incident:
            return incident.confidence
        return 1.0 if plan.incident_id.startswith("ev-") else UNKNOWN_CONFIDENCE  # a seen ambulance

    def _send(self, commands, decision_id):
        for command in commands:
            try:
                self.bus.publish(messages.command_to_world(
                    command, self._originals.get(decision_id, {}), self.translator))
            except Refused as why:
                self._health("integration", f"{command.action.action_id} not sent: {why}")

    def _health(self, module, detail):
        source = "guard" if module.startswith("guard") else "brains.integration"
        self.bus.publish(SystemHealth(source=source, ts_sim=self.now, module=module, status="degraded",
                                      detail=detail[:300]))


class System:
    """Everything wired and running. `close()` it."""

    live = bus = _timeouts = trace = playbook = None

    async def start(self, args, cfg, factories=None, evaluator=None, clock=None, paced=True, world_factory=None):
        """`evaluator` replaces the real look-ahead (B's Evaluator interface), for tests.

        For the headless benchmark (bench/run_system.py): `clock` replaces wall time for approval
        deadlines (the benchmark passes simulated time), `paced=False` runs the world flat out, and
        `world_factory(publish, **LiveWorld arguments)` builds the world (default `LiveWorld`).
        """
        clock = clock or time.time
        factories = factories or console_run.default_factories()
        mode = cfg["llm"]["mode"] = args.llm or llm_mode(cfg)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        self.bus = Bus(Path(cfg["paths"]["log_dir"]) / f"{stamp}.jsonl")
        self.bus.bind_loop(asyncio.get_running_loop())  # the world publishes from its own thread
        # imported here, not at the top: look-ahead workers import this module before libsumo,
        # and sqlite3 (which these two bring in) stops libsumo from loading
        from coordinator.playbook import Playbook
        from coordinator.trace import TraceStore
        self.trace = TraceStore(cfg["paths"]["trace_db"])
        self.trace.attach(self.bus)
        self.playbook = Playbook(cfg["paths"]["playbook_db"])
        self.playbook.attach(self.bus)
        self.desk = ApprovalDesk(self.bus, clock=clock)
        self.desk.attach()
        llm = factories["LLMClient"](cfg, mode)
        self.coordinator = factories["Coordinator"](self.bus, cfg, llm)
        self.coordinator.start()
        self.parser = factories["ReportParser"](self.bus, cfg, llm)
        self.parser.start()
        self.explainer = factories["Explainer"](llm)

        loaded = None
        if getattr(args, "network", None):
            from world.net_loader import load
            loaded = load(args.network)
        translator = Translator(raw_net_info(loaded))
        self.live = (world_factory or LiveWorld)(self.bus.publish, scenario=args.scenario, seed=args.seed,
                                                 speed=args.speed, paced=paced, twin=not args.no_twin)
        net = load_person_a_net_info(loaded.net_info_path if loaded else NET_FILE)
        evaluator = evaluator or PersonAEvaluatorAdapter(LookAhead(self.live, translator))
        if loaded:
            pipeline = DecisionPipeline.for_loaded_network(evaluator, loaded)
        else:
            pipeline = DecisionPipeline.for_silk_board(evaluator, net_info=net)
        if RECORDING.exists() and not loaded:  # the recording is Silk Board's
            for _, _, note in pipeline.train_forecaster(RECORDING, net).values():
                log.info("forecaster: %s", note)
        self.bridge = BrainBridge(self.bus, pipeline, translator, clock=clock, on_decision=self.live.expect)
        self.bridge.attach()
        self.bus.subscribe("exec.command", self.live.deliver, "executor")
        self.bus.subscribe("obs.advisory", lambda m: self.live.deliver(messages.advisory_to_world(m)), "context")
        if loaded:
            from contracts.fixtures import Foreign
            self.bus.publish(Foreign(type="net.info", source="world", ts_sim=0, provenance="SIM", **loaded.raw_net_info()))
        else:
            self.bus.publish(console_run.load_net_info())
        await asyncio.to_thread(self.live.start)
        self._timeouts = asyncio.create_task(self._watch_timeouts())
        return self

    async def _watch_timeouts(self):
        while True:
            try:
                self.bridge.check_timeouts()
            except Exception:
                log.exception("timeout handling failed")
            await asyncio.sleep(TIMEOUT_CHECK_S)

    async def close(self):
        if self._timeouts:
            self._timeouts.cancel()
            await asyncio.gather(self._timeouts, return_exceptions=True)
        if self.live:
            await asyncio.to_thread(self.live.stop)
        if self.bus:
            self.bus.close()
        for store in (self.trace, self.playbook):  # an open SQLite file can't be deleted on Windows
            if store:
                store.db.close()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="integration.run", description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", default="S02", help="a scenario in world/scenarios or a demand profile")
    parser.add_argument("--seed", type=int, default=None, help="for a demand profile")
    parser.add_argument("--network", default=None, help="a network in world/nets (see world/net_loader.py); "
                        "--scenario is then one of its scenarios, e.g. cologne8/crash")
    parser.add_argument("--speed", type=float, default=1.0, help="1 to 5")
    parser.add_argument("--llm", choices=["off", "cache", "live"], default=None)
    parser.add_argument("--no-ui", action="store_true")
    parser.add_argument("--no-twin", action="store_true", help="do not run the second, no-system simulation")
    parser.add_argument("--config", default="config/app.yaml")
    return parser.parse_args(argv)


async def amain(args):
    cfg = load_app_config(args.config)
    system = await System().start(args, cfg)
    server = None
    tasks = []
    try:
        if not args.no_ui:
            import uvicorn
            controls = console_run.Controls(
                system.bus, cfg, argparse.Namespace(speed=args.speed, world="real", brains="real"), args.scenario)
            controls.trace, controls.desk, controls.coordinator = system.trace, system.desk, system.coordinator
            controls.video = VideoMode(camera_data.load(), clip_library.load(), system.live.trigger, system.bus.publish,
                                       load_network_info(), now=lambda: system.live.now)
            app = create_app(system.bus, system.trace, system.desk, system.explainer, system.parser, cfg, controls,
                             system.playbook)
            server = uvicorn.Server(uvicorn.Config(app, host=cfg["api"]["host"], port=cfg["api"]["port"],
                                                   log_level="warning"))
            tasks.append(asyncio.create_task(server.serve()))
            log.info("console at http://%s:%s", cfg["api"]["host"], cfg["api"]["port"])
        if os.environ.get(cfg["bot"]["token_env"]):
            from bot.telegram import TelegramBot
            tasks.append(asyncio.create_task(TelegramBot(system.bus, cfg).run()))
        await asyncio.Event().wait()  # until Ctrl-C
    finally:
        if server:
            server.should_exit = True
        for task in tasks[1 if server else 0:]:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await system.close()


def main(argv=None):
    args = parse_args(argv)
    console_run.load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        asyncio.run(amain(args))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
