"""Full-system benchmark: the integrated system against A's baselines, headless and unpaced.

    uv run python -m bench.run_system [--scenarios S02 S05] [--seeds 1 2 3] [--seconds 900]
    uv run python -m bench.run_system --network cologne8   (after: uv run python -m world.nets.fetch)
        [--warmup 120] [--workers 2] [--policies approve_after_s timeouts_only]
        [--controllers fixed_time actuated max_pressure system system_no_llm] [--llm off|cache|live]

Writes data/results/system_benchmark.md and .csv. All numbers are SIM.

Baselines come from world/benchmark.py (run_one). The system rows run C's bus, desk and coordinator, A's
world and B's pipeline and Guard (integration.run.System) with the world unpaced. Approval deadlines
use simulated time. See bench/README.md for what this does and does not measure.
"""

import argparse
import asyncio
import csv
import math
import multiprocessing
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from world.benchmark import (
    EMERGENCY_METRICS, FLOW_CONTROLLERS, METRICS, RESULTS, SETTINGS, _cross_roads, _Meter, run_one,
)
from world.injector import Injector, load_scenario

BASELINES = FLOW_CONTROLLERS
SYSTEMS = ("system", "system_no_llm")
POLICIES = ("approve_after_s", "timeouts_only")
APPROVE_AFTER_S = 20.0  # simulated seconds a card waits before the simulated operator approves it
NOISE_FLOOR = 0.04  # ASSUMED: run-to-run noise on delay in the design (about 4 %)
LAG_S = 15.0  # the world waits when it is this far ahead of the decision side (simulated seconds)
LAG_WAIT_CAP_S = 5.0  # but never longer than this per step (wall seconds)
TICK_S = 0.02  # wall seconds between approval and timeout checks
BASE = "fixed_time"
INCIDENT_EVENTS = ("crash", "breakdown", "road_works", "waterlogging")  # events that should raise an incident
SYSTEM_METRICS = ("time_to_detect_s", "detected", "false_incidents", "decisions", "share_auto",
                  "share_approved", "share_timeout", "guard_blocks", "first_command_s", "approvals_sent")
HIGHER_IS_BETTER = {"throughput_veh"}
NEUTRAL = {"cross_delay_s"}  # an ambulance's green costs the cross street: not a win or a loss by itself
OPERATOR = "bench-operator"


# Metric maths (no simulation)


def time_to_detect(events, incidents):
    """Seconds from each injected event to the first `event.incident` on its segment.

    `events` are (ts_sim, event dict); `incidents` are (ts_sim, incident_id, segment_id). Only events that
    should raise an incident count. Returns one value per such event, None where nothing was raised
    at or after the event.
    """
    found = []
    for at, event in events:
        if event.get("type") not in INCIDENT_EVENTS:
            continue
        later = [ts for ts, _, segment in incidents if segment == event.get("segment") and ts >= at]
        found.append(min(later) - at if later else None)
    return found


def false_incidents(events, incidents):
    """Distinct incident ids raised on segments where nothing was injected."""
    injected = {e.get("segment") for _, e in events if e.get("type") in INCIDENT_EVENTS}
    return len({i for _, i, segment in incidents if segment not in injected})


def command_shares(authorised_by):
    """Share of run commands by who let them run: (auto, approved, timeout). Zeros if none ran."""
    if not authorised_by:
        return 0.0, 0.0, 0.0
    total = len(authorised_by)
    auto = sum(a.startswith("auto") for a in authorised_by)
    approved = sum(a.startswith(("operator", "standing")) for a in authorised_by)
    timeout = sum(a.startswith("timeout") for a in authorised_by)
    return auto / total, approved / total, timeout / total


def noise_verdict(metric, mean, std, base_mean, base_std, floor=NOISE_FLOOR):
    """'no difference' unless the gap to fixed-time beats the noise, else better/worse (or higher/lower).

    Noise = the largest of both standard deviations over seeds and `floor` of the fixed-time mean.
    """
    noise = max(std, base_std, floor * abs(base_mean))
    gap = mean - base_mean
    if abs(gap) <= noise:
        return "no difference"
    if metric in NEUTRAL:
        return "higher" if gap > 0 else "lower"
    good = gap > 0 if metric in HIGHER_IS_BETTER else gap < 0
    return "better" if good else "worse"


def _finite(values):
    return [v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]


def label(row):
    return row["controller"] if row["policy"] == "-" else f"{row['controller']} [{row['policy']}]"


def summarise(rows):
    """(scenario, label, metric) -> (mean, std, n). Missing and NaN values are left out."""
    values = {}
    for row in rows:
        for metric in (*METRICS, *EMERGENCY_METRICS, *SYSTEM_METRICS):
            if metric in row:
                values.setdefault((row["scenario"], label(row), metric), []).append(row[metric])
    out = {}
    for key, found in values.items():
        found = _finite(found)
        if found:
            out[key] = (statistics.fmean(found), statistics.stdev(found) if len(found) > 1 else 0.0, len(found))
    return out


# One system run


class Collector:
    """Listens on the bus and keeps what the system metrics need."""

    def __init__(self):
        self.incidents = []  # (ts_sim, incident_id, segment_id)
        self.decisions = set()
        self.blocks = 0
        self.commands = {}  # action_id -> authorised_by, for commands that ran
        self.first_command = None
        self.approvals = 0

    def __call__(self, message):
        kind = message.type
        if kind == "event.incident":
            self.incidents.append((message.ts_sim, message.incident_id, message.segment_id))
        elif kind == "decision.guarded":
            if message.decision_id not in self.decisions:
                self.decisions.add(message.decision_id)
                from coordinator.views import view
                self.blocks += sum(a.tier == "BLOCKED" for a in view(message).actions)
        elif kind == "exec.command" and message.op == "apply":
            self.commands.setdefault(message.action.action_id, message.authorised_by)
            if self.first_command is None:
                self.first_command = message.ts_sim


def runnable(script):
    """Drop events the injector has no handler for (new types another agent is adding)."""
    ok = [e for e in script["events"] if hasattr(Injector, f"_do_{e.get('type')}")]
    return {**script, "events": ok}, len(script["events"]) - len(ok)


def _bench_world(script, seconds, warmup_s, lag_of, done, box):
    """A LiveWorld that loads `script`, measures after every step and stops after the window."""
    from integration.world import LiveWorld

    class BenchWorld(LiveWorld):
        def _build(self, spare):
            world = super()._build(spare)
            steps = [0]

            def after_step(live):
                if "meter" not in box:
                    box["meter"] = _Meter(live, _cross_roads(live, script))
                box["meter"].step(counting=steps[0] >= warmup_s)
                steps[0] += 1
                if steps[0] >= warmup_s + seconds:
                    self._stopping.set()
                    done.set()
                    return
                began = time.monotonic()
                while live.ts_sim - lag_of() > LAG_S and time.monotonic() - began < LAG_WAIT_CAP_S:
                    time.sleep(0.002)  # let the decision side catch up: it works in wall time

            world.on_step(after_step)
            box["injector"] = self._injector
            return world

        def _load(self, world):
            self._injector.load(script)
            self.now = world.ts_sim

    return BenchWorld


async def _drive(system, policy, done, collector, deadline_wall):
    """Approve or let time out, until the window ends. Runs on the system's event loop."""
    clock = system.bridge.clock
    while not done.is_set():
        if time.monotonic() > deadline_wall:
            raise TimeoutError("run took longer than the wall-clock cap")
        system.bridge.check_timeouts()
        if policy == "approve_after_s":
            for card in system.desk.cards():
                if clock() - card["created_ts_wall"] >= APPROVE_AFTER_S:
                    code, _ = system.desk.respond(
                        {"operator_id": OPERATOR, "decision_id": card["decision_id"], "response": "approve"})
                    collector.approvals += code == 200
        await asyncio.sleep(TICK_S)


async def _system_run(scenario, controller, policy, seed, seconds, warmup_s, llm, wall_cap_s):
    from contracts.config import load_app_config
    from integration.run import System, parse_args

    script, skipped = runnable({**load_scenario(scenario), "seed": seed})
    cfg = load_app_config("config/app.yaml")
    with tempfile.TemporaryDirectory(prefix="bench-") as folder:
        cfg["paths"].update(log_dir=str(Path(folder) / "logs"), trace_db=str(Path(folder) / "trace.sqlite"),
                            playbook_db=str(Path(folder) / "playbook.sqlite"))
        mode = "off" if controller == "system_no_llm" else llm
        profile = script.get("profile", "")
        network = ["--network", profile[4:]] if profile.startswith("net:") else []  # world/net_loader.py
        args = parse_args(["--scenario", scenario, "--no-twin", "--no-ui", *network]
                          + (["--llm", mode] if mode else []))
        args.seed = seed
        system, collector, done, box = System(), Collector(), threading.Event(), {}
        factory = _bench_world(script, seconds, warmup_s, lambda: system.bridge.now, done, box)
        try:
            await system.start(args, cfg, clock=lambda: system.bus.ts_sim, paced=False, world_factory=factory)
            system._timeouts.cancel()  # this module checks timeouts itself, on a tight wall interval
            system.bus.subscribe("*", collector, "bench")
            await _drive(system, policy, done, collector, time.monotonic() + wall_cap_s)
            await asyncio.sleep(0.3)
            events = list(box["injector"].timeline)
            row = box["meter"].result()
        finally:
            await system.close()
        llm_used = cfg["llm"]["mode"]
    detects = _finite(time_to_detect(events, collector.incidents))
    injected = [t for t, e in events if e["type"] in INCIDENT_EVENTS]
    auto, approved, timeout = command_shares(list(collector.commands.values()))
    return {
        "scenario": scenario, "controller": controller, "seed": seed, "policy": policy, "llm": llm_used,
        **row,
        "time_to_detect_s": statistics.fmean(detects) if detects else math.nan,
        "detected": len(detects) / len(injected) if injected else math.nan,
        "false_incidents": false_incidents(events, collector.incidents),
        "decisions": len(collector.decisions),
        "share_auto": auto, "share_approved": approved, "share_timeout": timeout,
        "guard_blocks": collector.blocks,
        "first_command_s": collector.first_command - min(injected)
        if collector.first_command is not None and injected else math.nan,
        "approvals_sent": collector.approvals,
        "skipped_events": skipped,
    }


def run_system_one(scenario, controller, policy, seed, seconds, warmup_s, llm=None, wall_cap_s=3600):
    """One seeded run of the integrated system. Metrics skip the warm-up."""
    from run import load_env
    load_env()
    return asyncio.run(_system_run(scenario, controller, policy, seed, seconds, warmup_s, llm, wall_cap_s))


def _job(job):
    try:
        if job["controller"] in SYSTEMS:
            return run_system_one(**job)
        row = run_one(job["scenario"], job["controller"], job["seed"], job["seconds"], job["warmup_s"])
        return {**row, "policy": "-", "llm": "-"}
    except Exception as error:  # one bad run must not lose the others
        print(f"FAILED {job}: {type(error).__name__}: {error}", file=sys.stderr)
        return None


def plan(scenarios, seeds, seconds, warmup_s, policies, controllers, llm):
    """The list of runs: baselines once per seed, system rows once per policy and seed."""
    jobs = []
    for scenario in scenarios:
        for controller in controllers:
            for policy in (policies if controller in SYSTEMS else ("-",)):
                for seed in seeds:
                    job = {"scenario": scenario, "controller": controller, "seed": seed, "seconds": seconds,
                           "warmup_s": warmup_s}
                    if controller in SYSTEMS:
                        job.update(policy=policy, llm=llm)
                    jobs.append(job)
    return jobs


def run(scenarios=None, seeds=None, seconds=None, warmup_s=None, workers=2, policies=POLICIES,
        controllers=(*BASELINES, *SYSTEMS), llm=None):
    """Every scenario x controller (x policy for system rows) x seed. Returns one row per finished run."""
    scenarios = scenarios or SETTINGS["scenarios"]
    seeds = seeds or [1, 2, 3]
    seconds = seconds or SETTINGS["seconds"]
    warmup_s = SETTINGS["warmup_s"] if warmup_s is None else warmup_s
    jobs = plan(scenarios, seeds, seconds, warmup_s, policies, controllers, llm)
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
        return [r for r in pool.map(_job, jobs) if r]


# Output


def _cell(summary, scenario, name, metric, seeds, verdict):
    found = summary.get((scenario, name, metric))
    if not found:
        return "-"
    mean, std, n = found
    cell = f"{mean:.2f} ± {std:.2f}" + ("" if n == seeds else f" (n={n})")
    base = summary.get((scenario, BASE, metric))
    if verdict and base and name != BASE:
        cell += f" ({noise_verdict(metric, mean, std, base[0], base[1])})"
    return cell


def _table(summary, scenarios, names, metrics, seeds, verdict=True):
    lines = [f"| scenario | row | {' | '.join(metrics)} |", "| --- " * (len(metrics) + 2) + "|"]
    for scenario in scenarios:
        for name in names[scenario]:
            cells = [_cell(summary, scenario, name, m, seeds, verdict) for m in metrics]
            if any(c != "-" for c in cells):
                lines.append(f"| {scenario} | {name} | {' | '.join(cells)} |")
    return "\n".join(lines)


def git_commit():
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10)
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, timeout=10)
        return head.stdout.strip() + (" (+ uncommitted changes)" if dirty.stdout.strip() else "")
    except Exception:
        return "unknown"


def machine():
    return f"{platform.platform()}, {multiprocessing.cpu_count()} CPUs, Python {platform.python_version()}"


def report(rows, seconds, warmup_s, policies=POLICIES):
    """The results as Markdown. Losses are reported like wins."""
    seeds = sorted({r["seed"] for r in rows})
    summary = summarise(rows)
    scenarios = sorted({r["scenario"] for r in rows})
    names = {s: sorted({label(r) for r in rows if r["scenario"] == s}, key=lambda n: (n != BASE, n))
             for s in scenarios}
    modes = sorted({r["llm"] for r in rows if r["controller"] in SYSTEMS})
    head = [
        "# Full-system benchmark (SIM)",
        "All numbers are SIM (simulated). Mean ± standard deviation over seeds.",
        f"- Seeds: {', '.join(map(str, seeds))}",
        f"- Window: {seconds} s measured after a {warmup_s} s warm-up (as in world/benchmark.py)",
        f"- Approval policies: approve_after_s = {APPROVE_AFTER_S:g} simulated seconds (a simulated operator "
        f"approves every pending card) and timeouts_only (nobody clicks). Run: {', '.join(policies)}",
        f"- LLM mode of the system rows: {', '.join(modes) or 'none run'} (system_no_llm is always off)",
        f"- Git commit: {git_commit()}",
        f"- Machine: {machine()}",
        f"- Verdicts compare with {BASE}. A gap smaller than the largest of both standard deviations over "
        f"seeds and {NOISE_FLOOR:.0%} of the {BASE} mean (assumed noise floor, from the design) is printed "
        "\"no difference\".",
        "- The world runs unpaced; the look-ahead keeps its 30 s wall-clock limit, so decision times depend on "
        "the machine. Baseline runs have no sensors (as in world/benchmark.py); system runs do.",
    ]
    parts = ["\n".join(head), "## Flow and safety", _table(summary, scenarios, names, METRICS, len(seeds))]
    ambulance = [s for s in scenarios if any(r["scenario"] == s and r.get("ambulance_s") for r in rows)]
    if ambulance:
        parts += ["## Ambulance and cross street", _table(summary, ambulance, names, EMERGENCY_METRICS, len(seeds))]
    system_names = {s: [n for n in names[s] if n.startswith("system")] for s in scenarios}
    parts += [
        "## System: detection and decisions",
        "Time to detect: first event.incident on the event's segment minus the event time (runs that detected). "
        "Detected: share of injected incident events detected. False incidents: incident ids on segments with "
        "no injected event. Shares are of the commands that ran. First command: seconds from the first injected "
        "incident event to the first command that ran.",
        _table(summary, scenarios, system_names, SYSTEM_METRICS, len(seeds), verdict=False),
    ]
    return "\n\n".join(parts) + "\n"


def write_results(rows, seconds, warmup_s, policies=POLICIES, folder=RESULTS):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "system_benchmark.md").write_text(report(rows, seconds, warmup_s, policies), encoding="utf-8")
    names = list(dict.fromkeys(k for r in rows for k in r))
    with open(folder / "system_benchmark.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=names, restval="")
        writer.writeheader()
        writer.writerows(rows)


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="bench.run_system", description=__doc__.splitlines()[0])
    p.add_argument("--scenarios", nargs="+", default=None, help=f"default {SETTINGS['scenarios']}")
    p.add_argument("--network", default=None,
                   help="run every scenario of a loaded network (world/net_loader.py), e.g. cologne8")
    p.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3])
    p.add_argument("--seconds", type=int, default=SETTINGS["seconds"], help="measured window")
    p.add_argument("--warmup", type=int, default=SETTINGS["warmup_s"])
    p.add_argument("--workers", type=int, default=2, help="parallel runs; keep low, the look-ahead is wall-clock limited")
    p.add_argument("--policies", nargs="+", choices=POLICIES, default=list(POLICIES))
    p.add_argument("--controllers", nargs="+", choices=(*BASELINES, *SYSTEMS), default=[*BASELINES, *SYSTEMS])
    p.add_argument("--llm", choices=["off", "cache", "live"], default=None, help="LLM mode of `system` rows")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    if a.network and not a.scenarios:
        from world.net_loader import load
        a.scenarios = load(a.network).scenarios()
    rows = run(a.scenarios, a.seeds, a.seconds, a.warmup, a.workers, tuple(a.policies), tuple(a.controllers), a.llm)
    if not rows:
        print("no run finished", file=sys.stderr)
        return 1
    write_results(rows, a.seconds, a.warmup, tuple(a.policies))
    print(report(rows, a.seconds, a.warmup, tuple(a.policies)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
