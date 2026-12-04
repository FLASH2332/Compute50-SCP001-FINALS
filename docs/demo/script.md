# Demo script (5 minutes)

Storyboard source: `config/app.yaml` `demo.steps`. In the Demo director panel each step button does reset + replay of its fixture, so every run starts from the same state and plan ids repeat (`plan-inc-S02-1-1`).

Start: `uv run python run.py --world=fake --brains=fake --llm=cache --speed 1` then open http://127.0.0.1:8000. Operator id in the header: your name.

## Steps

| # | Time | Speaker | Click | Say / show |
|---|------|---------|-------|-----------|
| 1 | 0:00 | C | Nothing. Console idle. | Problem (Bengaluru corridor jams, operators drown in signals) and the one-line pitch. |
| 2 | 0:30 | A | **Calm corridor** is disabled (needs A's real world, no fixture). Show the map and the REAL / SIM / SYNTHETIC tags in the header legend. | Sources and provenance. Say plainly the scenario is simulated. |
| 3 | 0:50 | A | Demo director: **Crash, two-source confirmation**. About 35 s in, a card appears in the Approvals column: click **Approve** on it. Open the incident in the Decision tab. | Two sources confirm, status SUSPECTED then CONFIRMED, one approval, outcome measured. |
| 4 | 1:40 | B | **Proposals, school-zone rejection**. Open the decision card. | Option blocked by rule R08 on the school route. |
| 5 | 2:20 | C | **Ambulance, one-click corridor**. A 30 s fast-track card appears: click **Approve**. | One click, decision card shows why. |
| 6 | 2:50 | B | **Rain changes the plan** is disabled (needs A's real world). Say what it would show; do not improvise numbers. | Skip unless the real world is up. |
| 7 | 3:00 | B | **Fake report refused**. Open the Reports tab. | Stays SUSPECTED, no action. |
| 8 | 3:20 | B | **Illegal proposal blocked** (or header **Adversarial test**). | Guard blocks R01 and R09. |
| 9 | 3:45 | C | **Crash + rain + ambulance + school** (S23, LLM mode cache). Compare options: the rules-only option and the `-llm1` option. | LLM adds an option; rules and Guard still decide. |
| 10 | 4:20 | A | Open the Learning tab. | Learning curve; with/without scoreboard. Only numbers that were checked. |
| 11 | 4:45 | C | Nothing. Read the limits. | Limits and next steps (see do-not-claim list). |

## Fallbacks, in this order

1. **Cached-LLM live run.** If the LLM or Wi-Fi misbehaves: restart with `--llm=cache` (recorded answers, no network). Check the badge in the panel reads `LLM: cache`. If a step shows no `-llm1` option, say so honestly: rules-only.
2. **Log replay.** If the live run breaks: Demo director, pick a log in **Recorded log**, **Replay log**. Logs are the `data/logs/*.jsonl` files of earlier good runs. The panel resets first, so the screen is clean.
3. **Recorded video.** Play the fallback video from the desktop (full screen, mute, narrate over it). Say it is a recording.

## Recording the fallback video

Do one clean run of the full script, then record it.
- Windows Game Bar: Win+Alt+R starts and stops recording of the focused window. Files land in `Videos\Captures`.
- OBS: Window Capture of the browser, 1080p, 30 fps, MP4.
Record with Wi-Fi on and again with Wi-Fi off (cache mode); keep the better one. Copy the video to the demo laptop and a USB stick.

## Do not claim

- Live city CCTV or live city data: sources are simulated or recorded.
- Real signal control: the executor changes a simulation (SUMO), not real signals.
- City-scale performance: the demo is one corridor.
- IRC compliance: rules are modelled on IRC practice, not certified.
- "Beats SCATS" or any comparison against a named commercial system.
- Research numbers that nobody has checked against their source.

## Pre-demo checklist

- [ ] `uv sync` and `cd ui; npm install; npm run build` done on the demo laptop; `uv run pytest tests/contracts tests/c -q` and `npm test` pass.
- [ ] `data/llm_cache/` is populated (panel shows no "Offline run is not ready" warning).
- [ ] At least one good log in `data/logs/` and the recorded video on disk.
- [ ] Run each enabled step once from the Demo director; each starts from a clean screen after reset (the trace db does not need to be deleted by hand).
- [ ] **Wi-Fi-off run:** turn Wi-Fi off, start with `--llm=cache`, run the whole script, confirm nothing errors and the S23 step still shows its LLM option. Turn Wi-Fi back on.
- [ ] Browser zoom 100 percent, notifications off, battery charger plugged in, operator id set.
- [ ] Everyone knows their step and the fallback order.
