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
| `cameras.patch` | 2.1–2.7 backend | `data/cameras.py`, `data/cameras.json`, `data/clips/`, `vision/`, `config/world.yaml` (cameras), `world/network.py` | Still to do: camera agent in the world thread, option (a) in `brains/incident.py`, `api/video.py` with the pinned shapes the console already calls (`GET /api/cameras`, `GET /api/clips`, `GET /api/clips/{id}/media`, `POST /api/video/play`), `controls.video` in `integration/run.py`. Import as `from api import video as video_api` (a local `live` variable in `create_app` shadows module names). Clip media is to be committed (≤ ~60 MB, licence must allow redistribution). |
| `networks.patch` | 4 | `world/net_loader.py`, `world/nets/`, `world/scenarios/cologne8/`, `ingolstadt21/`, `world/network.py`, `world/sensors.py` | Still to do: `DecisionPipeline.for_network` (keep `for_silk_board` as a wrapper), generic `silkboard_graph`, Translator from a loaded net, `--network` in `bench/run_system.py`. Check the RESCO licence before committing net files. |
| `real-data.patch` | 2c | `data/real/`, `world/bus_demand.py`, `world/build_network.py`, `world/weather.py`, `world/net/*` demand files, `config/world.yaml` | User decision: fetch real data AND switch defaults. Open-Meteo weather, UVH-26 vehicle mix, BMTC GTFS buses. Verify each output and its `data/real/SOURCES.md` row before trusting it. After switching, A's numbers in `data/results/` are stale. |

## Open decisions and known issues

- **Lag throttle in `bench/run_system.py`** (not in the design): in unpaced runs the world waits up to 5 s of wall time per step when it is more than 15 simulated seconds ahead of the decisions. Keep or drop.
- **Smoke run did not exercise detection**: S02's crash starts 30 s before the smoke window ends. Use the full window.
- **Failing test (A, before this work)**: `tests/a/test_bridge.py::test_sumo_crash_reports_down_and_restarts_from_last_snapshot` reports `ok` where it expects `down` after SUMO is killed. Cause not found.
- **`pytest.mark.slow`** is not registered in `pyproject.toml` (warning only).
- **OpenCity data** (blocked from the cloud container): "Bengaluru City Traffic Signal Data" (signal timings for the 7 corridor junctions), Traffic Police station-wise crashes 2024 and crash records 2007–2024, black-spot list, Hebbal–Silk Board tunnel DPR / classified counts. Download by hand into `data/real/raw/` to wire them in.
- **LLM comparison**: real models (Qwen3 8B q4, one other 8–9B, one 3B) still to be run on the 8 GB VRAM machine; delete any stub rows before sharing results.
- **Tell B**: option (a) changes `brains/incident.py` (a camera crash report with confidence ≥ 0.8 can start an incident); the `keyless` provider flag in `coordinator/llm_client.py`.
