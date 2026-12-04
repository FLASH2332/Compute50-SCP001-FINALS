# Benchmark work: status and handoff (2026-12-05)

Design: `docs/superpowers/specs/2026-12-05-benchmark-design.md`. Branch: `experimental-t3rurn`.

## Done (committed)

| Commit | What | Checked |
|---|---|---|
| `9fc3a04` | Console: camera pins with view cones, video panel, live TomTom panel (`api/live.py`, `ui/src/components/VideoPanel.tsx`, `LivePanel.tsx`) | `tests/c` 131 passed, UI 28 tests passed, `npm run build` ok. Not looked at in a browser. |
| `475673a` | Full-system benchmark runner `bench/run_system.py` (section 3) | `tests/bench`, `tests/integration` 91 passed. Smoke run only (S02, 1 seed, 120 s). |
| `02ac1fe` | Forecasting benchmark on METR-LA / PEMS-BAY (section 5), results in `data/results/forecast_public.md` | `tests/bench` passed; full run done. |
| `37cc19c` | Local LLM comparison harness `bench/llm_compare.py` (section 6) | Run only with `--stub` (fake models); stub results deliberately not committed. |

Commands for the full runs (on your PC, not the cloud container) are in `bench/README.md`.

## Not finished: work in progress saved as patches

Four parts were still being built when this was written. Their unfinished, untested work is in
`docs/handoff/wip/*.patch`, made against commit `fdba229`. Apply one with:

```
git apply --3way docs/handoff/wip/<name>.patch
```

(`--3way` is needed for `cameras` and `networks`: they clash with later changes to `uv.lock` and
`.gitignore`. After applying, run `uv lock` and resolve any conflict markers.)

| Patch | Design section | Files touched | What is left |
|---|---|---|---|
| `world-events.patch` (agent finished; its new tests passed when re-run alone; whole group not re-run after the final fixes) | (new) | `world/injector.py`, `data/context.py`, `contracts/topics.py`, `contracts/messages.py`, `world/messages.py`, `world/scenarios/S03.yaml`, new `S39.yaml`, tests | Police `closure` / `lane_closure` advisories must close lanes in SUMO (today they only inform the brains); scenario event types `report` and `advisory`; S03 schedules its fake report; S39 police lane closure. Built; also changes `contracts/messages.py` (`ObsReport.channel` allows `scenario`) and `world/messages.py`. Apply, then run `tests/a/test_injector.py tests/a/test_weather_context.py tests/integration` and, separately, `tests/contracts` (both have a `test_messages.py`). S39's full 600 s was not run. |
| `cameras.patch` (agent finished; 108 targeted tests passed in its worktree; full `tests/integration` not run) | 2.1–2.7 backend | `data/cameras.py`, `data/cameras.json` (73 OSM + 2 placed), `data/clips/` (12 still images + model JSONs, `sources.yaml`), `vision/` (camera agent, video mode, `fetch_clips.py`, `process_clips.py`), `api/video.py`, `brains/incident.py` (option a), `integration/world.py`, `integration/run.py` (`controls.video`, `obs.camera` to B), `api/server.py`, `config/world.yaml`, `world/network.py`, `pyproject.toml` / `uv.lock` (`transformers`, `huggingface_hub` in vision group) | Smoke-tested on the real simulation (crash and pothole plays work). Known limits: no video, only still images (no clearly licensed video found); crash images NOT committed (source licence unverifiable, `media_url` is null for them; flip `redistribute` in `sources.yaml` if you accept the CC0 card); crash classifier label index chosen by inspection, misses `crash-02` and flags `normal-04` (playing it creates a crash); pothole detector finds 1 of 4; `stopped_vehicles` null for images; events never auto-clear. For others: console map still reads cameras from `data/recordings/net_info.json.gz` (empty), so pins need that file regenerated or the UI switched to `/api/cameras`; B's `NetInfo.cameras` expects dicts, `NetworkInfo.cameras` gives ids. Expect conflicts in `integration/run.py`, `api/server.py`, `uv.lock`. |
| `networks.patch` (agent finished; 8 new + 134 existing tests passed in its worktree) | 4 | `world/net_loader.py`, `world/nets/fetch.py` + `SOURCE.md`, `world/scenarios/cologne8/`, `ingolstadt21/`, `brains/pipeline.py` (`for_network`, `for_loaded_network`; `for_silk_board` now a wrapper), `brains/silkboard_graph.py`, `integration/params.py` (`Translator.for_network`), `integration/run.py` (`--network`), `world/network.py`, `world/sensors.py` | RESCO net files are NOT committed (cologne8 is CC BY-NC-SA 3.0, ingolstadt21 GPL-3.0); fetch with `uv run python -m world.nets.fetch`. Left: `integration/world.py` (`LiveWorld`) and `world/eval_worker.py` still build `Sensors` with Silk Board files (use `loaded.make_sensors(...)`), so a full `--network` run doesn't work yet; `--network` in `bench/run_system.py`; no forecaster recording for these nets; one demand hour only. Patch also touches `integration/run.py` like commit `475673a` did, so expect a small conflict there. |
| `real-data.patch` (agent finished; 51 A tests passed in its worktree; 300 s S01 run checked) | 2c | `data/real/` (weather 2023–2025, UVH-26 shares, BMTC GTFS extract, `SOURCES.md`, `README.md`), `world/bus_demand.py`, `world/net/busstops.add.xml`, all four `world/net/demand_*.rou.xml.gz`, `vtypes.add.xml`, `world/build_network.py`, `world/network.py`, `world/weather.py`, `config/world.yaml`, design 2c table, `tests/a/test_real_data.py`, `tests/a/test_weather_context.py` | All three are now defaults (user decision). Mix from UVH-26 annotations: two_wheeler 0.479, auto 0.168, car 0.223, bus 0.033, truck 0.097 (Tempo-traveller counted as car). Weather: Open-Meteo median day per hour is 0 mm/h everywhere, so the default is effectively 'clear, REAL'. BMTC: real weekday trips (ODbL, known app errors), 37 stops; 44 route variants unroutable and dropped; dwell 20 s, stop length, snap radius ASSUMED. **Watch:** timetabled buses are ~20 % of vehicles (vs 3 % city-wide), so random bus share is 0 and congestion differs visibly from before; decide whether to thin them. All `data/results/` baselines are stale after this. Not done (OpenCity blocked): signal timings, crash history and black spots, traffic counts. |

## Open decisions and known issues

- **Lag throttle in `bench/run_system.py`** (not in the design): in unpaced runs the world waits up to 5 s of wall time per step when it is more than 15 simulated seconds ahead of the decisions. Keep or drop.
- **Smoke run did not exercise detection**: S02's crash starts 30 s before the smoke window ends. Use the full window.
- **Failing test (A, before this work)**: `tests/a/test_bridge.py::test_sumo_crash_reports_down_and_restarts_from_last_snapshot` reports `ok` where it expects `down` after SUMO is killed. Cause not found.
- **`pytest.mark.slow`** is not registered in `pyproject.toml` (warning only).
- **OpenCity data** (blocked from the cloud container): "Bengaluru City Traffic Signal Data" (signal timings for the 7 corridor junctions), Traffic Police station-wise crashes 2024 and crash records 2007–2024, black-spot list, Hebbal–Silk Board tunnel DPR / classified counts. Download by hand into `data/real/raw/` to wire them in.
- **LLM comparison**: real models (Qwen3 8B q4, one other 8–9B, one 3B) still to be run on the 8 GB VRAM machine; delete any stub rows before sharing results.
- **Tell B**: option (a) changes `brains/incident.py` (a camera crash report with confidence ≥ 0.8 can start an incident); the `keyless` provider flag in `coordinator/llm_client.py`.

## Decided (user, 2026-12-05)

- A's benchmark numbers in `data/results/` stay as the **initial run** (made before the real-data defaults); new runs are compared against them, not overwritten silently.
- The heavy BMTC bus load (~20 % of vehicles) stays: it comes from the real timetable.
- Default weather stays the real (dry) typical day. Rain is already triggerable with the `rain` event (`{type: rain, rain_mm_h: 25}`, used by S09 and S23). Later: a console/API route to fire `rain` (and other events) during a live run, since none exists yet.
