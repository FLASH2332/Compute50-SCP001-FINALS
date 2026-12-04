# Compute50-SCP001-FINALS

## Setup

Install [uv](https://docs.astral.sh/uv/), then from the repo root:

```powershell
uv sync
```

This installs Python 3.11 and SUMO (from PyPI, `eclipse-sumo`) into `.venv`. No separate SUMO installer or `SUMO_HOME` variable is needed.

```powershell
uv run pytest tests/a
```

```powershell
uv run sumo-gui
```

Add packages with `uv add <name>` (`uv add --dev <name>` for tools) and commit `pyproject.toml` and `uv.lock` together.

In Python, `import sumo` and use `sumo.SUMO_HOME` for SUMO's tools, for example `tools/osmWebWizard.py`.

## Save and load state (needed for look-ahead, A7)

Measured with SUMO 1.29.0 on a 3x3 test grid:

- Loading into a **new SUMO process** (`--load-state`) with `--save-state.rng --save-state.precision=8` on both runs matched the live run: signals, and vehicle positions within 0.01 m. Use `STATE_ARGS` from `world/sumo_env.py`.
- Without those two options, 10 of 19 vehicles differed.
- `traci.simulation.loadState` inside the **same** process did not match the live run.
- Replaying from the same seed matched.

Not yet checked: SSM data after a load.

## Corridor (A1)

Silk Board, Bengaluru, with 7 signalised junctions (listed in `config/world.yaml`). Map data © OpenStreetMap contributors, [ODbL](https://www.openstreetmap.org/copyright).

```powershell
uv run python -m world.build_network
```

This rebuilds `world/net/` from the map extract in `world/net/raw/`. In Python, `world.network` provides `sumo_args(profile, seed)` and `load_network_info()`.

Know before using it:

- Other signals in the imported map are turned into priority junctions.
- Most road widths are not in OpenStreetMap. They come from SUMO lane defaults and are listed in `assumed_fields`.
- Signal programs, sidewalks, crossings, demand and the vehicle mix are generated or assumed, not measured.

## Running the world (A2)

`world.bridge.World(publish=...)` runs SUMO: `start(seed, scenario)`, `tick()` (paced, 1x to 5x), `step()` (unpaced), `pause()`, `resume()`, `reset()`, `close()`. `scenario` is a demand profile name for now. Register sensors with `on_step`.

## Sensors (A3)

`world.sensors.Sensors(publish, seed)`, then `sensors.attach(world)` before `world.start(...)`. It publishes `road.state` and `obs.emergency` every 5 simulated seconds and `safety.conflicts` every 30. Message shapes are in `world/messages.py`.

- Detectors cover only the lanes approaching the 7 signalised junctions. Other segments appear only when GPS probes drive on them (`quality` 0.5).
- Values are `null` when no healthy source covers a segment. `flow_veh_h` is an addition to the agreed fields.
- Fault switches take a segment id: `drop`, `freeze`, `noise`, `delay`, `restore`.

### Recording for building without the simulator

`data/recordings/am_peak_seed1.jsonl.gz` holds 15 simulated minutes of messages (one JSON object per line, SIM data). `data/recordings/net_info.json.gz` describes the network.

## Executor (A6)

`world.executor.Executor(publish)`, then `executor.attach(world)` before `world.start(...)`. Pass each `exec.command` to `executor.handle(...)`; it publishes `exec.result` and `executor.active()` lists what is running.

Conventions to agree at Task 0 (shapes in `world/messages.py`):

- `op` (`apply` or `revert`) and `expires_at_sim` are additions to the contract.
- Only `source="guard"` is accepted. Dispatch needs `authorised_by="operator:<id>"`.
- `DIVERSION`: `from_segment` is the road traffic is steered away from.
- `SIGNAL_RETIME`: `green_deltas` maps a green phase index to seconds. It starts and reverts at a cycle boundary.
- Signs: `sign_id` is a segment id, and a sign slows traffic only if its slots include `speed_kmh`.
- Lane reversal is refused (not supported).
- The executor does not enforce the Guard's safety rules.

## Scenarios (A8)

```python
injector = Injector(world, sensors)            # world.injector
injector.load("S02")                           # starts the world on that scenario
injector.trigger({"type": "crash", "id": "c2", "segment": "150510724#4"})
injector.trigger({"type": "clear", "target": "c2"})
```

Scenario files are in `world/scenarios/`. Event types: `crash`, `breakdown`, `road_works`, `waterlogging`, `rain`, `ambulance`, `surge`, `sensor_fault`, `clear`. A bad event raises `ValueError`.

- `rain` changes driving when `Weather` is attached (see below).
- Road works and waterlogging publish `context.restriction` when `Context` is attached.
- Not provided yet: S12 (camera, needs A4), S25 and S32.

## Weather and road context (A5)

```python
weather = Weather(publish, injector=injector)   # world.weather
context = Context(publish, injector=injector)   # data.context
weather.attach(world); context.attach(world)    # before the world starts
```

- `obs.weather` is sent on change and every 60 s. `context.road` is sent once per start, `context.restriction` when a restriction starts and ends (`active`). Pass `obs.advisory` to `context.advisory(...)`.
- Times in restrictions are `from_s` and `to_s` (simulated seconds); `from` is a reserved word in Python.
- `data/blackspots.csv` is **made up for the demo** (tagged `SYNTHETIC`), so `context.road` is tagged `SYNTHETIC` too. Add planned events to `data/events.csv`.
- Most surface, lighting and heavy-vehicle values are defaults, listed in `assumed_fields`.
- Rain effects are assumed multipliers (`config/world.yaml`).
- Real weather: `load_history(cache_path, fetch)` then `weather.use_history(...)`. No fetcher or cached data is included yet.

## Look-ahead (A7)

```python
evaluator = Evaluator(publish, executor=executor, weather=weather)   # world.evaluator
evaluator.attach(world)                                              # before the world starts
results = await evaluator.evaluate_plan(plan_id, options)            # do_nothing comes first
evaluator.close()
```

Each option is played forward on a copy of the live simulation in its own process and returned as `eval.result` (`ok`, `timeout` or `error`; never an exception). Call it from the thread that steps the world. Horizon, budget and worker count are in `config/world.yaml`. Scripts that use it need an `if __name__ == "__main__":` guard (worker processes are spawned).

Limits, measured with SUMO 1.29.0 on a 16-thread laptop:

- **A copy is close to the live run, not identical.** SUMO does not save the sublane model's lane-change state. Over 600 s, copy against live: delay +0.1% to +3.8%, largest queue 2 to 4 vehicles higher, conflicts 6% to 8% lower. With the sublane model off, copies matched exactly. Differences between options of a few percent are within this error.
- **Wall time.** 4 copies in parallel, 5 minutes into the run:

  | Profile | 600 s horizon | 900 s horizon |
  | --- | --- | --- |
  | off-peak | 6.2 s | 8.2 s |
  | AM peak | 13.6 s | 19.6 s |

  With the 8 s budget, only off-peak at 600 s finishes; the others return `timeout`.
- Not carried into a copy: events still to come from a scenario script, including the rest of a demand surge.
- `eval.result.detail` is an addition to the contract (agree at Task 0).

## Outcomes and history (A10)

```python
outcomes = Outcomes(publish)          # world.outcomes
outcomes.handle(message)              # pass road.state, safety.conflicts, exec.command, exec.result
outcomes.expect(decision_id, result)  # the eval.result of the chosen option, if any
```

- One `outcome.measure` per `decision_id`, after 180 simulated seconds, comparing equal windows before and after on the roads the actions touch. A restored or reset simulation drops open measurements.
- **`predicted` is not directly comparable with `before`/`after`:** it holds the look-ahead's whole-network figures over its horizon, while the measurement covers only the action's roads over 180 s. Do not show them as expected against measured until the team agrees one definition.
- Segment data older than 15 s is ignored. A single late `road.state` is dropped; a reset or restore drops open measurements.
- `confounded` is true if another decision was applied, reverted or expired inside either window. `window_s` and `confounded` are additions to the contract.
- `data/profiles.csv.gz` (read with `data.history.load_profiles`) holds mean and standard deviation of speed per segment, hour and weekday, tagged SIM. Rebuild with `uv run python -m data.history`.
- The demand has no weekday pattern, so all weekdays are equal. Only hours 8, 9, 11, 15 and 18 are simulated; the rest borrow a profile and are marked `assumed`. `samples` is 0 where no vehicle was seen (the mean is then the free speed), and the standard deviation is 0 with fewer than two samples, so guard any z-score.
- It is a gzipped CSV, not the Parquet file the plan names.

## Benchmark and twin (A11)

```powershell
uv run python -m world.benchmark
```

Writes `data/results/benchmark.md` and `benchmark_runs.csv`: fixed-time, actuated and max-pressure signals on S01, S02 and S05 with 5 seeds, plus the executor's green corridor against fixed time for the ambulance. The full system is not in it until the decision and coordination modules exist.

```python
twin = Twin(publish)                # world.benchmark
twin.attach(world, injector)        # before the world starts; publishes twin.kpi every 5 s
```

The twin gets the same scenario, seed and events, and no commands. If two simulations are too slow, record one with `record_twin(scenario, seconds)` and pass it as `Twin(publish, series=...)`; it is then labelled "precomputed, same seed" and does not include events triggered by hand. A twin that fails stops and reports `degraded`; the live world carries on. `twin.kpi` is an addition to the contract.

## Hotspot report (X5)

```powershell
uv run python -m data.hotspots data/recordings/am_peak_seed1.jsonl.gz hotspots.csv
```

Ranks segments from a JSONL message log by confirmed incidents, TTC conflicts and minutes at level of service E or F (weights in `config/world.yaml`). Each row carries the weakest provenance behind it; simulated history is not real crash history. Rejected incidents do not count.

## What-if sandbox (X2)

```python
sandbox = WhatIf(evaluator, check)               # world.whatif
result = await sandbox.try_actions([action])     # status ok / blocked / not_available
```

- `check(option)` is the Guard's rule check bound to a current snapshot. It must return, per action, `action_id`, `tier` and `checks[]` (`rule_id`, `passed`, `margin`, `detail`). **B needs to confirm this shape.**
- A `BLOCKED` verdict means nothing is evaluated. A timeout, error or failed rule check gives `not_available`.
- It cannot publish a command. The evaluator still publishes `eval.result`, with a `plan_id` starting `whatif-`; consumers should ignore those.
- Live evaluations come first: the sandbox plays one copy at a time and restarts it if a live request interrupts.
- "Send as proposal" and the panel are C's.

## Live traffic (A9)

`data/live.py` reads TomTom Flow Segment Data for 12 corridor segments and puts it beside the simulation.

1. Create a TomTom developer account and API key yourself.
2. Put `TOMTOM_API_KEY=your-key` in `.env` (git-ignored).
3. Run `uv run python -m data.live`, or add `--compare am_peak` for sim values beside the live ones.

From code: `LiveTraffic(publish, read_key(), load_network_info()).poll()` returns a status and readings tagged `REAL`; `compare(readings, sim_road_states('am_peak'), net)` pairs them with the average of a sim run.

Limits:
- **Live only.** TomTom's terms forbid caching or storing results, so there is no cache, fallback or offline mode. Readings are never written to disk or put on the bus; only `system.health` is published. This replaces the plan's cached travel times and its `test_api_failure_serves_cache`.
- **Not calibrated.** Demand is not tuned from live data, and there is no GEH fit, which needs vehicle counts.
- TomTom answers for the road nearest to a segment's midpoint. Near flyovers or two-way roads that may be another level or direction; this is not checked.
- Live values are for now; a sim run is for its own profile's time of day.
- The sim value is the vehicle-weighted mean speed over a run, because a single `road.state` mostly shows the signal phase. It covers only the last 100 m before a junction, while TomTom covers a longer road piece, so expect the sim to read more congested.
- Some sim roads allow 100 km/h (a map-import default) where TomTom reports about 20-31 km/h as free flow. This inflates the sim index and is not corrected.
- 15 minutes between polls and 600 requests a day (`config/world.yaml`), counted per process.
- Credit TomTom wherever the values are shown.

## Vision setup (A4)

```powershell
uv sync --group vision
```

A plain `uv sync` removes these packages again. Download the weights (57 MB, not committed):

```powershell
curl.exe -L --create-dirs -o vision/weights/UVH-26-MV-YOLOv11-S.pt https://huggingface.co/iisc-aim/UVH-26/resolve/4a22412775adb6f97f22735647afee976b4638a0/weights/YOLOv11-S/UVH-26-MV-YOLOv11-S.pt
```

SHA-256: `12dbeb8f6fa207d19446fa652fc4313359fbec267027c8c01641004dcf1d0150`. Set `YOLO_OFFLINE=true` and `YOLO_AUTOINSTALL=false` when running it.

Credits: UVH-26 models by IISc (weights Apache-2.0, dataset CC BY 4.0; cite arXiv:2511.02563). Ultralytics is AGPL-3.0.
