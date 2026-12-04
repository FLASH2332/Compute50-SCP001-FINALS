# Benchmark and camera design (2026-12-05)

Branch: `experimental` (from `integration/all`, local only). Builds on the integrated system (A + B + C).

## 1. Intent

Benchmark the whole integrated system honestly, against baselines others use where possible, and make crash and pothole detection visible through cameras in the demo.

Decided by the user:
- No benchmark for the vision models: they are used as-is (crash classifier, pothole detector, UVH-26 vehicle detector). **Forecasting** is the only component benchmark.
- **3 seeds** per case, not 5.
- Cameras: **approach B** (real clips run through models, paired with simulated events), using **real camera positions from OpenStreetMap**, with a visibility check (distance and viewing direction).
- A demo **video mode** where an operator plays a clip at a camera and the simulation follows it.
- Work in this order: cameras → full-system runner → other networks → forecasting benchmark → local LLM comparison.

Non-goals: AI-generated video, rendered 3D video (CARLA), live loop data in the control loop (section 7), training new vision models, comparison with SCATS or Surtrac.

Anti-goals: presenting a paired clip as footage of the simulated crash; numbers without provenance tags; differences smaller than the run-to-run noise (about 4 % on delay) reported as wins.

## 2. Step 1: cameras

### 2.1 Camera positions (offline, reproducible)

- Source: Person A's OSM extracts `world/net/raw/tile*.osm.gz` (no network call). They hold **73** `man_made=surveillance` nodes in the corridor: 28 tagged `surveillance:zone=traffic`, 40 with a viewing direction. ODbL: credit "© OpenStreetMap contributors".
- Script `data/cameras.py` writes `data/cameras.json`: `{id, osm_id, lon, lat, direction_deg | null, zone, source: "osm"}`, plus any cameras placed by hand in `config/world.yaml` (`cameras.placed`, `source: "placed"`, for the demo).
- Loaded into `net.info.cameras` (`world/network.py:70`, Person A's file: flag to A). The console already draws camera pins (`ui/src/components/MapView.tsx`).
- A pin means someone mapped a camera, not that it works; the UI says so.

### 2.2 Which camera sees what

A camera sees a point on a segment if:
- it is within **120 m**; and
- if it has a direction: the bearing to the point is within **±45°** of it (a 90° view);
- if it has no direction: within **60 m** only.

These are assumed values in `config/world.yaml` (`cameras.range_m`, `cameras.fov_deg`, `cameras.range_no_direction_m`), shown as assumed. Each camera gets the list of segment ids it sees, computed once at start from segment shapes.

### 2.3 Clip library (models used as-is, run offline)

- `data/clips/{crash,normal,pothole}/<clip>.mp4` (or images for potholes), each with a pre-computed `<clip>.json`: per-frame crash probability, vehicle counts by class, stopped vehicles, pothole boxes, and a `credit` line.
- Models, as-is, run once by `vision/process_clips.py` (never live during the demo):
  - vehicle counts: UVH-26 YOLO weights (IISc), already in the team plan;
  - crash yes/no: one public image classifier from Hugging Face (candidates: `tiya1012/vit-accident-image`, `namelessai/Crashly`; documentation is thin, so the chosen one and its source go in the credits, and we don't claim its accuracy);
  - potholes: a public YOLOv8 pothole detector (candidates: `vinothvikas1987/pothole-detection-yolov8` Apache-2.0, `Samdutse/pothole-yolov8`).
- Clips: team footage (A4 plan) for "normal"; crash clips from a public CCTV-view dataset (CADP or TAD) **only if its licence allows showing it**; pothole images from RDD2022 India (CC BY 4.0 on Roboflow). Licences checked before use, credited on screen.

### 2.4 Camera agent (`vision/cameras.py`, publishes `obs.camera`)

- Runs inside the world thread. When the injector creates a crash, breakdown or pothole on a segment, every camera that sees that segment publishes `obs.camera` after a short latency (assumed 10 s): `counts_by_class` and `detector_confidence` from the clip's model output, `stopped_vehicles` and `mean_speed` from the simulation near the event, `frame_ref` = clip id. Source `vision.camera`. Tagged SYNTHETIC on screen (the event is simulated; the model ran on a real clip from elsewhere).
- No camera sees it → nothing is published (a realistic blind spot).
- Pothole seen → `context.restriction` kind `pothole` (B's emergency agent already avoids those).
- The console's camera pin opens the clip with its boxes and the label "clip paired with a simulated event, not filmed here".

### 2.5 Detection needs a change in B's code (decision for the user)

B's pipeline reads camera evidence only after its own detector has flagged the segment as abnormal (`brains/pipeline.py:267-307`), and that flag (speed z-score ≤ −2.5) does not fire on Silk Board today. So cameras alone won't make crashes detected. Options:
- **(a) camera can start an incident:** a fresh `obs.camera` with crash confidence ≥ 0.8 counts as an abnormal sample for its segment (small change in `brains/incident.py`); fusion still needs a second source type to confirm (loop or report).
- (b) loosen the z-score threshold for Silk Board (B's config): fixes loop detection too, more false alarms.
- (c) both.
B's code, so B should agree.

### 2.6 Demo video mode

- In the console: pick a camera on the map (OSM or placed), pick a clip from the library, press play.
- The clip's pre-computed model output drives it: if the model says crash, the system **creates a crash in the simulation on a segment that camera sees** (injector `trigger`), and publishes the camera's `obs.camera`. From there the normal pipeline runs: incident, proposals, plan, look-ahead, Guard, card.
- No need for cohesive multi-camera video: one clip per camera, and the simulation follows the clip. Labelled on screen: "clip from <source>, not filmed at this camera".
- New: `POST /api/video/play {camera_id, clip_id}`, a UI panel, and a hook into `LiveWorld.trigger`.

## 3. Step 2: full-system benchmark runner

- `bench/run_system.py`: runs the integrated system headless and **unpaced** (as fast as SUMO goes), for each scenario × seed (3 seeds), with:
  - **approval policy**, fixed and stated: `approve_after_s=20` (an operator approving every card after 20 s) and `timeouts_only` (nobody clicks). Both are reported.
  - controllers: A's fixed-time, actuated, max-pressure (existing `world/benchmark.py`), **full system**, **full system without LLM**.
- Same scenario files, seeds, warm-up (120 s) and measured window (900 s) as A's benchmark, so rows line up.
- Metrics: A's flow and safety metrics, plus time-to-detect, false incidents, decisions made, share auto vs approved, Guard blocks, ambulance time and cross-street delay.
- Output `data/results/system_benchmark.md` and `.csv`, mean ± std, all tagged SIM; differences under the measured noise marked "no difference".
- Look-ahead limit stays 30 s; unpaced runs are not affected by wall time except the look-ahead itself.

## 4. Step 3: other networks

- `world/net_loader.py`: given any SUMO network (+ demand), produce what our system needs: `net.info`, detectors, speed profiles (from 3 seeded simulated days), and default context (schools, hospitals, widths) marked assumed.
- B's `for_silk_board`, `silkboard_graph`, and the integration Translator must take the loaded network instead of Silk Board's (B and integration changes).
- Targets: RESCO `cologne8` (8 junctions) and `ingolstadt21` (21 junctions), their original licences; then the event overlays (crash, ambulance, rain) re-targeted to their segment ids.

## 5. Step 4: forecasting benchmark

- `bench/forecast_public.py`: B's forecaster (gradient boosting with persistence and historical-average baselines) trained and tested on **METR-LA** and **PEMS-BAY** (speed), standard 7:1:2 split, horizons 15/30/60 min (3/6/12 steps), MAE/RMSE/MAPE with zero-masking, as in the literature. Report alongside published baselines, and say our model is not tuned for freeways.
- Plus the Silk Board SIM numbers B already logs at start-up.

## 6. Step 5: local LLM comparison

- Ollama (OpenAI-compatible) entry in `config/app.yaml`; candidates Qwen3 8B, one other 8–9B, one 3B; JSON-schema output, temperature 0, fixed seed; benchmark-only deadline raised.
- Measure: S23-style combined cases, rules-only vs each model; report parsing accuracy on a labelled set including injection attempts.
- Needs the laptop's GPU/RAM to pick sizes.

## 7. Why real loop data can't drive the live system

- **It can't react.** Our system changes signals and diverts traffic; recorded loop data (PeMS, METR-LA) would show the same speeds whatever we did, so with/without comparisons and outcome checks become meaningless.
- **Different roads.** Public loop sets are Los Angeles and Bay Area freeways; their sensors don't map onto Silk Board's segments. No public Bengaluru loop data exists that we found.
- **Live TomTom (A9)** is real but its terms keep its values off our bus.
- So real loop data is used **open-loop** only: the forecasting benchmark (step 4), and possibly incident detection on PeMS-style data later.

## 8. Calls I made (for the user to check)

Camera range 120 m / view ±45° / 60 m without direction; 10 s camera latency; approval policies `approve_after_s=20` and `timeouts_only`; METR-LA and PEMS-BAY as the forecast sets; `vision/` and `bench/` as new folders; camera agent inside the world thread; SYNTHETIC tag for camera observations.
