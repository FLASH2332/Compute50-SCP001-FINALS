# Benchmark work: status and handoff (2026-12-05)

Design: `docs/superpowers/specs/2026-12-05-benchmark-design.md`. Branch: `experimental-t3rurn`.

## Done (committed)

| Commit | What | Checked |
|---|---|---|
| `9fc3a04` | Console: camera pins with view cones, video panel, live TomTom panel (`api/live.py`, `ui/src/components/VideoPanel.tsx`, `LivePanel.tsx`) | `tests/c` 131 passed, UI 28 tests passed, `npm run build` ok. Not looked at in a browser. |
| `475673a` | Full-system benchmark runner `bench/run_system.py` (section 3) | `tests/bench`, `tests/integration` 91 passed. Smoke run only (S02, 1 seed, 120 s). |
| `02ac1fe` | Forecasting benchmark on METR-LA / PEMS-BAY (section 5), results in `data/results/forecast_public.md` | `tests/bench` passed; full run done. |
| `37cc19c` | Local LLM comparison harness `bench/llm_compare.py` (section 6) | Run only with `--stub` (fake models); stub results deliberately not committed. |
| `baef9d2` | World events: police `closure` / `lane_closure` / `roadworks` advisories close lanes in SUMO (waterlogging caps speed) until they expire or are cleared; scenario events `report` and `advisory`; S03 schedules its fake report; S39 police lane closure | 157 + 159 tests passed |
| `951c340` | Real Bengaluru data as defaults (2c): UVH-26 vehicle mix, BMTC GTFS buses with stops and dwell, Open-Meteo typical day; demand regenerated; sources in `data/real/SOURCES.md` | 239 A + 215 integration/B passed. `test_conflicts_and_queues_match_live_run` now allows a small gap: SUMO's saved state leaves out part of the sublane lane-change model's memory, and with the new demand one car changes lanes differently right after a reload (checked: not caused by the buses) |
| `19b01e2` | Other networks (4): `world/net_loader.py`, RESCO `cologne8` / `ingolstadt21` (fetched by `world/nets/fetch.py`, not committed: CC BY-NC-SA 3.0 / GPL-3.0), `integration.run --network`, `bench.run_system --network`; live world and look-ahead use the loaded network's sensors | 423 passed; integrated run and benchmark smoke on `cologne8/crash` work |
| `eddf7bf` | Cameras (2.1–2.7): 73 OSM + 2 placed cameras with visibility, camera agent (SYNTHETIC `obs.camera`), option (a) in `brains/incident.py`, video mode API (`/api/cameras`, `/api/clips`, `/api/video/play`), 12 still images with model outputs | 410 passed; vision tests 27 passed with `--group vision` (3 skip without it) |

Commands for the full runs (on your PC, not the cloud container) are in `bench/README.md`.

## Known limits of the merged work

- **Cameras**: no video, only still images (no clearly licensed video found). Crash images are not committed (upstream licence unverifiable; `media_url` is null for them; flip `redistribute` in `data/clips/sources.yaml` if you accept the CC0 card). The crash classifier's label index was chosen by inspection; it misses `crash-02` and flags `normal-04` at 0.98, so playing `normal-04` creates a crash. The pothole detector finds 1 of 4. `stopped_vehicles` is null for still images. Video-mode events never auto-clear. B's `NetInfo.cameras` expects dicts while `NetworkInfo.cameras` holds ids: matters only if `net_info` is regenerated.
- **Other networks**: no incident was detected for the `cologne8` crash in a short run (same weakness as Silk Board's detector). No forecaster recording for these networks, so they keep persistence; one demand hour only.
- **Real data**: 44 BMTC route variants could not be routed and were dropped; dwell 20 s, stop length and snap radius are assumed. Signal timings, crash history and traffic counts not done (OpenCity blocked).

## Open decisions and known issues

- **Lag throttle in `bench/run_system.py`** (not in the design): in unpaced runs the world waits up to 5 s of wall time per step when it is more than 15 simulated seconds ahead of the decisions. Keep or drop.
- **Smoke run did not exercise detection**: S02's crash starts 30 s before the smoke window ends. Use the full window.
- **Failing test (A, before this work)**: `tests/a/test_bridge.py::test_sumo_crash_reports_down_and_restarts_from_last_snapshot` reports `ok` where it expects `down` after SUMO is killed. Cause not found.
- **OpenCity data** (blocked from the cloud container): "Bengaluru City Traffic Signal Data" (signal timings for the 7 corridor junctions), Traffic Police station-wise crashes 2024 and crash records 2007–2024, black-spot list, Hebbal–Silk Board tunnel DPR / classified counts. Download by hand into `data/real/raw/` to wire them in.
- **LLM comparison**: real models (Qwen3 8B q4, one other 8–9B, one 3B) still to be run on the 8 GB VRAM machine; delete any stub rows before sharing results.
- **Tell B**: option (a) changes `brains/incident.py` (a camera crash report with confidence ≥ 0.8 can start an incident); the `keyless` provider flag in `coordinator/llm_client.py`.

## Decided (user, 2026-12-05)

- A's benchmark numbers in `data/results/` stay as the **initial run** (made before the real-data defaults); new runs are compared against them, not overwritten silently.
- The heavy BMTC bus load (~20 % of vehicles) stays: it comes from the real timetable.
- Default weather stays the real (dry) typical day. Rain is already triggerable with the `rain` event (`{type: rain, rain_mm_h: 25}`, used by S09 and S23). Later: a console/API route to fire `rain` (and other events) during a live run, since none exists yet.
