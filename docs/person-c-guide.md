# Person C guide: what the system does and where the code is

A reading guide for C's code (bus, coordinator, API, UI) plus answers to common questions. Written 2026-12-04 against branch `c/experience`.

## 1. The big picture

The system is a set of independent "agents" that never call each other. Each one only **publishes messages** on a shared **bus** and **subscribes** to the message types it cares about.

- **A (world):** SUMO traffic simulator; produces road data, applies commands, predicts impact.
- **B (decisions):** detects incidents, proposes fixes, runs the Guard (safety rules).
- **C (us):** the bus itself, coordinating proposals, approvals, traces, explanations, citizen reports, the UI.

A's and B's real code is not wired in yet; **fixtures** (pre-written message streams in `fixtures/*.jsonl`) stand in for them.

## 2. Reading order

### 2.1 What a message looks like
1. `contracts/messages.py`: `Envelope` is the header on every message: `msg_id`, `type` (topic, e.g. `road.state`), `source` (who sent it), `ts_sim` (simulator clock), `correlation_id` (ties one incident's messages together), `provenance` (REAL / SIM / SYNTHETIC). Below it are the messages C publishes: `ObsReport`, `InterventionProposal`, `InterventionPlan`, `OperatorResponse`, …
2. `contracts/topics.py`: who may publish each topic. Key line: `exec.command` only from `guard`.
3. `fixtures/S02.jsonl`: one crash scenario, one message per line. Read it top to bottom:
   - `road.state`: sensors see speeds drop on Sarjapura Road
   - `event.incident` SUSPECTED → CONFIRMED: B's detector
   - 3 × `intervention.proposal`: B's signal, routing and info agents each suggest something
   - `intervention.plan`: C's coordinator merges them into options
   - `eval.result`: A's simulator predicts each option's impact
   - `decision.choice`: B picks the best option
   - `decision.guarded`: B's Guard checks rules and sets a tier per action: AUTO (just do it), AUTO_NOTIFY (do it, tell the operator), APPROVE (needs a human), BLOCKED
   - `exec.command` / `exec.result`: the automatic actions are applied
   - `outcome.measure`: did it help?

### 2.2 The bus (C1)
- `bus/bus.py`: `publish()` checks permission, drops duplicates, logs, and queues the message for each subscriber. Each subscriber runs in its own task, so a crashing or slow agent never stops the others.
- `bus/replay.py`: reads a fixture and publishes it line by line with the same time gaps (the "fake world").
- `bus/log.py`: every message goes to `data/logs/*.jsonl`, so any run can be replayed.

### 2.3 `run.py`
Creates the bus, starts C's agents (coordinator, report parser, approval desk, trace store, explainer) and the web server, then replays a fixture (`--world=fake`) or starts A's SUMO world (`--world=real`). `--llm=off|cache|live` chooses no LLM, saved replies, or real calls.

### 2.4 C's agents

| File | What it does |
|---|---|
| `coordinator/merge.py` | Rule merge (pure logic). Two agents want the same junction → emergency > safety > incident > flow; records each conflict; builds 2–4 options: full, conservative (auto-safe actions only), alternative route. |
| `coordinator/agent.py` | Coordinator agent. Collects proposals for 5 sim s, calls `merge`; if 2+ factors coincide (several incidents, rain, ambulance, school hours) asks the LLM for extra options. Publishes `intervention.plan`. |
| `coordinator/llm_client.py` | The one place that talks to an LLM. Any OpenAI-compatible provider or Anthropic; retries only 429/5xx/network errors with backoff, falls back to the next provider, stops at 6 s total, caches replies in `data/llm_cache/` for offline demos. |
| `coordinator/llm_plan.py` | Builds the LLM request; discards any LLM option with unknown road ids or action kinds. |
| `coordinator/report_parser.py` | Citizen text → claim + place. Keyword rules when the LLM is down, per-sender rate limit, duplicates, "ignore your rules…" text flagged suspicious. |
| `coordinator/explainer.py` | The "why" sentence: a template, or the LLM's paraphrase only if every number and id in it exists in the trace. |
| `coordinator/trace.py` | Stores every message with a `correlation_id` in SQLite and assembles one trace per incident. |
| `coordinator/views.py` | Read-only shapes for A's and B's messages; C's one adapter for them. |
| `bot/telegram.py` | Optional Telegram bot: messages sent to it become `obs.report`. |

### 2.5 The API
- `api/routes.py`: REST endpoints (`/api/approvals`, `/api/operator/response`, `/api/reports`, `/api/demo/adversarial`, …).
- `api/approvals.py`: the approval desk. Turns `decision.guarded` into cards, one answer per action (second click → 409 "already handled"), reason required to reject, countdown on server time.
- `api/ws.py`: WebSocket. Full snapshot on connect, then every bus message live.
- `api/snapshot.py`: builds the snapshot and the plain-words timeline text.

### 2.6 The UI (`ui/`, dev server on http://localhost:5173 or 5174)

```
┌ Header: title, sim clock, REAL/SIM/SYNTHETIC legend, operator id,
│         AUTO↔manual toggle, "Adversarial test", scenario picker
├ KPI strip: open incidents · pending approvals · active actions ·
│            mean corridor speed · conflicts (each with its SIM/REAL tag)
├──────────────── Map ────────────────┬──── Approvals column ────────┐
│ roads coloured by level of service  │ cards: what / where / why /  │
│ (A green … F red), dashed = forecast│ impact vs do-nothing / rules │
│ red ! = incident (hollow=suspected) │ / confidence / countdown     │
│ amber PENDING / green DONE / red    │ [Approve A] [Reject R]       │
│ BLOCKED action labels               │ [Approve safe part S]        │
│                                     │ Active actions + revert      │
├ Tabs: Timeline · Decision card · Reports · Forecast ───────────────┘
```
- **Timeline:** every agent message in plain words (the multi-agent conversation).
- **Decision card:** trigger → evidence → options (★ chosen; blocked ones show the failed rule) → rule checks with margins → why → expected vs measured.
- **Reports:** type a citizen report, see how it was parsed (place, claim, suspicious/duplicate).
- **Forecast:** small chart of predicted speed.
- Grey values = data older than 15 sim s; red banner = connection lost.

UI code: `ui/src/App.tsx` (layout), `ui/src/core/store.ts` (reducer: WebSocket frames → screen state), `ui/src/core/ws.ts` (connect/reconnect), `ui/src/components/` (one file per panel), `ui/src/core/mock.ts` (`?mock=S02` runs with no backend).

### 2.7 Try it
1. `uv run python run.py --world=fake --brains=fake --llm=off --scenario=S02` and `npm --prefix ui run dev`; open the console and watch S02 replay (~40 s); approve the card.
2. `http://localhost:5173/?mock=S07`: the school-zone rejection (rule R08), no backend needed.
3. Read `coordinator/merge.py` next to `tests/c/test_merge.py`; the tests show what each function must do.

## 3. Questions and answers

### Q1. What has A pushed since, and is anything duplicated?
Pulled `origin/a/setup` on 2026-12-04: three new tasks. B still has no branch.

| A task | What it adds | Touches C? |
|---|---|---|
| A8 scenario injector (`world/injector.py`, `world/scenarios/*.yaml`) | Loads real-sim scenarios (crash, breakdown, road works, waterlogging, rain, ambulance, surge, sensor fault, clear) and `trigger(event)` for demo buttons. | Complements C's fixtures (fixtures are the fake world, the injector is the real one). `/api/demo/scenario` returns 501 for the real world; it should call `Injector.load(name)`. |
| A5 weather and context (`world/weather.py`, `data/context.py`) | `obs.weather`, `context.road`, `context.restriction`; consumes our `obs.advisory` via `context.advisory(...)`. | Yes, see the duplicate below. |
| A7 look-ahead (`world/evaluator.py`, `world/eval_worker.py`) | Plays each plan option forward on a copy of the sim; adds `do_nothing` itself; returns `eval.result` with an extra `detail` field. Takes our plan options as dicts with `option_id` and `actions`, which matches `PlanOption`. | Compatible. Our views ignore `detail`. Note A's measurement: at AM peak, 4 options take 13.6 s, so the 8 s budget returns `timeout` (the card then shows "not evaluated"). |

**Duplicated, and conflicting:** `obs.advisory` is now defined twice.
- C (`contracts/messages.py`): `segment_id, kind, start_sim, end_sim (optional), source_text, operator_id`.
- A (`world/messages.py`): `segment_id, kind, from_s, to_s (required), source_text`, extra fields forbidden.

C publishes it and A consumes it, so as things stand A would reject every advisory we send (`operator_id` is an unknown field and the time fields have other names). Fix for the test-and-fix session: rename ours to `from_s` / `to_s`, make `to_s` required, and either drop `operator_id` (the operator is in the trace via `operator.response`) or ask A to add it. Everything else A added (EvalResult, ObsWeather, ContextRoad, ContextRestriction) is A's to own and does not overlap with C's models. `Envelope` and `Action` exist in both files on purpose, with identical fields, until A moves to `contracts/`.

### Q2. What plans can the agents make?
A plan is 2–4 **options**; each option is a list of **actions**. The action kinds (from the team plan, matched to A's executor) are:

| Action | What it does in the sim | Default tier |
|---|---|---|
| `SIGNAL_RETIME` | change green times at one junction (from the next cycle) | AUTO_NOTIFY |
| `GREEN_CORRIDOR` | turn signals green ahead of an ambulance, release behind it | APPROVE (fast track, 30 s card) |
| `DIVERSION` | reroute a share (≤ 40 %) of chosen vehicle classes off a segment, via a route | APPROVE |
| `VMS_TEMPLATE` | show a pre-approved message on a sign | AUTO |
| `VMS_FREETEXT` | show any text on a sign | APPROVE |
| `SPEED_ADVISORY` | advise a lower speed on segments | AUTO_NOTIFY |
| `VSL` | variable speed limit | APPROVE |
| `LANE_CLOSURE` | close one lane | APPROVE |
| `LANE_REVERSAL` | reverse a lane (A's executor refuses it for now) | APPROVE, never auto |
| `DISPATCH_RECOMMEND` | recommend police/tow/ambulance to a place | HUMAN_ONLY (never executes) |

There is **no "stop all traffic" or full road closure action**. A closure is a *restriction* (a fact about the road, coming from road works or a police advisory through `obs.advisory`), not something the system does. The coordinator's options are labelled **full** (all winning actions), **conservative** (only the auto-safe kinds: VMS template, speed advisory, signal retime), **alt_route** (the runner-up diversion), and **llm** (extra options from the LLM when 2+ factors coincide).

### Q3. How are places found in report text? Can we use the user's location?
No location API is used; it runs offline. Order:
1. The LLM (if on) suggests a `segment_id`; it is accepted only if that id exists in `net.info`.
2. Otherwise a local **gazetteer**: `reports.landmarks` in `config/app.yaml` (name or Hindi/Tamil alias → segment id) plus the road names in `net.info`.
3. No match or several matches (e.g. "Sarjapura Road" matches 38 segments) → `segment_id = null` plus a question for the operator.

**User location: yes, and it is the better source.** Telegram can attach a shared location (latitude/longitude) to a message. We would snap it to the nearest segment using the road shapes already in `net.info` (no external API), and use it to break ties ("Sarjapura Road" + a point → the right one). Rules to keep: ask, never require; store only the snapped segment id, not the raw coordinates; tag the report REAL. The UI report box could do the same with the browser's location permission, but for an operator console that is less useful. Not built yet; about one small function plus a bot change.

### Q4. Are decisions made every 5 sim seconds? How do we justify the response time?
No. **Decisions are event-driven, not on a timer.** Three different clocks:
- **Sensors:** `road.state` every 5 sim s (A).
- **Coordinator:** when a proposal arrives it waits up to 5 sim s for related proposals, then publishes one plan. At 1× speed that is at most 5 s of real time.
- **Everything else** reacts to messages the moment they arrive.

The full response chain, as the plan budgets it:

| Stage | Budget |
|---|---|
| Detect an incident | ≤ 90 sim s (B's target: needs evidence from two sources, so one noisy sample or one fake report never triggers it) |
| Collect proposals and merge | ≤ 5 sim s |
| Look-ahead | ≤ 8 s wall per option, in parallel (A7) |
| LLM (only if 2+ factors) | ≤ 6 s, then rules |
| Auto actions (VMS, speed advisory, retime) | applied as soon as the Guard clears them |
| Human approval | 120 s card; 30 s for an ambulance corridor, after which the safe part runs on its own |

How to justify it to judges:
- **Signals cannot change faster than a cycle.** Retimes apply at the next cycle boundary (90 s cycle here), and the Guard rate-limits to one retime per junction per two cycles. Deciding every second would not change the road any sooner; it would only cause flapping.
- **Most of the time is spent on being sure, on purpose.** Two-source confirmation is what stops a single fake report or a red-light queue from diverting traffic. That trade is a design choice we can name.
- **Urgent cases skip the queue.** Ambulance corridors are fast-tracked (30 s card, safe two-junction subset runs automatically), and auto-tier actions need no human at all.
- **The window is a setting.** `coordinator.window_sim_s` in `config/app.yaml`; we can show it at 2 s for emergencies if asked. The slow part is detection and humans, not the software.
- Do not quote real-world system timings (e.g. SCATS) unless checked at source.

### Q5. How large an area does it cover?
One corridor around **Silk Board, Bengaluru**: bounding box 77.611–77.634 E, 12.912–12.932 N, about **2.5 km × 2.2 km (≈ 5.5 km²)**, with **7 signalised junctions** and about 3,440 road segments (SUMO edges, including small side streets). That matches the plan's decision: one corridor, 6–8 junctions, enough room for diversions and still fast. It is not city-scale and we must not claim it is; look-ahead at AM peak already needs ~14 s for 4 options.

### Q6. Email alerts for users who want them?
Possible, and it fits the design as one more C agent that only subscribes and never acts:
- **Agent** `coordinator/notify.py`: subscribes to `event.incident` (CONFIRMED and CLEARED only) and confirmed `obs.advisory`; matches subscribers by area or segment; sends a short email. Rate-limited, with a quiet period per subscriber.
- **Sending:** Python's built-in `smtplib` (no new dependency) with SMTP credentials in `.env`, or a provider API. For the offline demo, write emails to `data/outbox/` instead of sending.
- **Subscribing:** a small form in the UI or a `/subscribe` bot command; stored in SQLite with explicit opt-in and an unsubscribe link.
- **Extra backend:** about 100 lines plus one table and one form. Email addresses are personal data: store only with consent, let people delete them, never log them.
- **Priority:** the plan puts "phone push" (C12, P2) near the top of the drop list; email is the same kind of feature. Do it only after P0/P1 is green, and instead of another P2 item, not on top.

### Q7. Should the fixtures stop containing a plan, so the coordinator's plan is the one decisions use?
What happens now: S02 and S23 contain a hand-written `intervention.plan` (`plan-S23-1`), and the fake decision messages that follow (`eval.result`, `decision.choice`, `decision.guarded`) refer to that plan's ids. Our real coordinator also runs, reads the same proposals, and publishes its own plan (`plan-inc-S23-1-1`, which in S23 includes an LLM option). So every replay has **two plans**, and the decision card is built from the fixture's plan. The coordinator's work, including the LLM option, never reaches a decision. That hides exactly what S23 is meant to show (LLM vs rules).

Two ways out:
- **(Recommended) Change the fixtures:** remove the hand-written plan and make the later fake messages refer to the coordinator's ids. Those ids are deterministic (`plan-<incident>-<n>`, options `…-full`, `…-llm1`), so `fixtures/build.py` can generate matching ones. Result: the real coordinator runs in the default mode, and its LLM option can be evaluated, chosen and shown on the card.
- **Skip the coordinator when brains are fake:** simpler, but then C's central multi-agent piece never runs in the default mode (`main` must run with `--brains=fake`), so the demo and CP1 never exercise it.

Once B's real chooser and Guard are connected, they read the coordinator's plan directly and the fixtures no longer matter for this.

**What "fake" means here.** The fixtures are a recording of what A's and B's agents *would* say (incident, proposals, evaluation, choice, Guard verdict, commands, outcome), so C can run and be tested before their code is connected. Only `road.state` comes from A's real SUMO recording. A recording cannot react, which is why it pointed at its own hand-written plan. The other option considered was a small reacting fake chooser and Guard that answers whatever plan is published (B's `FakeGuard` in the team plan); not chosen for now.

**Decision (2026-12-04): change the fixtures (option 1).** Done:
- `fixtures/build.py` no longer writes `intervention.plan`. The fake `eval.result`, `decision.choice` and `decision.guarded` use the coordinator's ids: `plan-inc-<S>-1-1` with options `-full`, `-conservative`, `-alt_route` (S07), `-llm1` (S23, from the cached LLM reply). A sensor tick after the 5 s window makes the coordinator publish before the evaluations arrive.
- `tests/c/test_fixture_plans.py` replays every fixture through the real coordinator and fails if a fake decision refers to an option the coordinator did not produce. If the coordinator's merge or the S23 LLM cache changes, rebuild with `uv run python fixtures/build.py` and this test says whether the fixtures still line up.
- UI mock mode has no coordinator, so `build.py` also saves the coordinator's real plans to `fixtures/mock/coordinator_plans.jsonl`; mock mode inserts each one after its incident's proposals.
- Checked live: S02 gives one plan, both options evaluated and scored, the coordinator's `-full` option chosen and on the approval card. S23 mock shows "Full response" (rules, 0.72, chosen) next to "Divert and slow" (LLM, 0.69).
- Known side effect: `data/trace.sqlite` survives restarts and replays reuse the same incident ids, so repeated runs pile up in one trace. Delete `data/trace.sqlite*` between demo runs (or give fake runs a fresh database; logged in `tasks/todo.md`).

### Q8. How do the models actually influence decisions?
Models (ML and the LLM) change **what is known, what is proposed, and how options rank**. They never decide what is allowed and never execute anything; that is the Guard (plain code, no ML) and the operator.

| Model | Owner | Concretely changes |
|---|---|---|
| Evidence fusion (noisy-OR over sensors) | B | Whether an incident exists and its confidence. Confidence < 0.6 raises an action's tier one step (e.g. AUTO_NOTIFY → APPROVE), so a less certain system asks a human more often. Reports alone never confirm. |
| Incident detector (speed z-score) | B | When the whole chain starts; kind (crash vs breakdown) picks a milder or stronger response. |
| Forecaster (gradient boosting, else persistence) | B | Routing chooses diversion paths on forecast speeds, so it avoids a road that will jam in 10 min; "J5 will jam in ~8 min" alerts appear before the queue. |
| Safety-risk scorer | B | A risk above 0.7 makes the safety agent propose a speed advisory even with no incident; risk factors appear on the map. |
| Look-ahead simulation | A | The predicted delay, queue, conflicts and ambulance ETA of each option, which the chooser scores against doing nothing (weights: safety 0.35, delay 0.30, emergency 0.20, disruption 0.10, equity 0.05). An option must beat do-nothing by 5 %. |
| Bandit (learning from outcomes) | B | Reorders options that are within 10 % of the best, based on what worked before in similar conditions; can act alone only among AUTO options. |
| LLM: plan layer | C | Adds extra options only when 2+ factors coincide; never removes the rule option; unknown ids are dropped; every LLM option goes through the same Guard checks (S15 shows an illegal one blocked). |
| LLM: report parser | C | Turns free text into a claim and place, which enters fusion as a weak source (weight 0.35). |
| LLM: explainer | C | Only the wording of the "why"; rejected if it adds any number or id not in the trace. |

So, concretely: models decide **which incidents the system believes**, **which options are on the table**, **which option ranks first**, and **how much human approval is needed** (through confidence). They do not decide which rules apply, whether something is blocked, or whether anything runs. With the LLM off, the system still works with rules only (S14).

### Q9. Can we reuse anything from God's Eye, theTraffic or the MapComplete surveillance map?
**God's Eye ("WorldView").** It polls free public feeds (US city camera stills, OpenSky flights, CelesTrak satellites, USGS earthquakes) and draws them over Google 3D tiles. None of that covers Bengaluru roads, so there is no data to take. Only two ideas carry over: clicking a camera pin plays its clip with YOLO boxes on the map (already plan item C9), and drawing SUMO vehicles as moving dots. Skip the 3D tiles (they need an API key and the network, which breaks offline) and the non-traffic layers.

**[theTraffic](https://www.thetraffic.in/console).**
- Signal junctions: every OSM `highway=traffic_signals` point, fetched through Overpass.
- Signal timings: 124 Bengaluru Traffic Police timing sheets on OpenCity, giving cycle length and green time per phase by time window. They are 2010–2018 snapshots with no offsets, and every row needs a person to check it. Everything else on the site (GPS trip collection, learned models) is design only.

**[MapComplete surveillance](https://mapcomplete.org/surveillance.html).** OSM `man_made=surveillance` points: about 2,818 in Bengaluru, 988 tagged as watching traffic, and 1,866 with a viewing direction (theTraffic's snapshot of 2026-09-09). ODbL licence, so credit "© OpenStreetMap contributors". A pin means someone mapped a camera there, not that it is working.

Decisions:
- **Live CCTV: no.** Bengaluru has no public feed. Camera evidence stays as plan item A4: our own clips run through YOLO offline, then replayed.
- **Camera positions: yes.** Run one Overpass query for `man_made=surveillance` in the corridor's bounding box, save the result to a file, and load it into `net.info.cameras`. That list is empty today (`world/network.py:70`), and `MapView.tsx` already draws camera pins. The code is A's (`world/`), so A loads it or approves C doing it. Never query Overpass live during the demo.
- **Signal timings: yes, by hand.** Where OpenCity has sheets for our 7 junctions, copy their cycle and green times by hand into A's world config as the baseline timings, and cite the source. Don't write a PDF parser.
- **Map style: optional.** OpenFreeMap tiles (dark style, no API key) may replace the OSM raster base map; keep the plain-background fallback for offline.
- **Skip:** theTraffic's trip-based timing estimators, Google 3D tiles, and the flight, satellite and earthquake layers.


## 4. Decision log

Every decision taken in chat about C's slice, newest last. Add a line here whenever a new one is made.

| Date | Decision | Why / where |
|---|---|---|
| 2026-12-04 | C writes only its own part of `contracts/` (envelope, C's messages, topic permissions, fixtures loader); A's and B's messages are read loosely through `coordinator/views.py` until they add theirs. | User choice; spec §3.2–3.3. |
| 2026-12-04 | Scope for now: C P0 + LLM-backed P1 (C1–C9). C10 playbook views, C11 demo director, C12 later. | User choice. |
| 2026-12-04 | LLM stays provider-neutral: one client for any OpenAI-compatible host (Groq, OpenRouter, …) plus Anthropic, raw `httpx`, no vendor SDK; providers and fallback order in `config/app.yaml`, keys in `.env`. Retries only 429/5xx/network, backoff, 6 s deadline, then cache, then rules. | User asked to keep it general; omniout reliability rules. `providers: []` is still empty. |
| 2026-12-04 | Work on branch `c/experience`, based on A's `a/setup` (A owns `pyproject.toml`/`uv.lock`; a second project file on `main` would conflict). Never merge into `main` or other branches from here. | My call, accepted. |
| 2026-12-04 | Never add Claude as a contributor: no `Co-Authored-By`, no "Generated with" footers, no Claude mention in commits or PRs, until the user says otherwise. | User rule. |
| 2026-12-04 | Build split: one foundation agent, then three parallel agents (Platform, Brain, UI) on disjoint files; I review and merge. | Approach A in the spec. |
| 2026-12-04 | `--world=fake` / `--brains=fake` mean fixture replay (A's and B's fakes don't exist yet). | Spec §2. |
| 2026-12-04 | Topic table: `eval.result` and `outcome.measure` are published by A (plus `brains.*` for B's FakeEvaluator on `eval.result`). | Team plan topic table; fixed in `contracts/topics.py`. |
| 2026-12-04 | Fixture files are pinned to LF line endings (`.gitattributes`); `llm.mode` is quoted `"off"` in YAML. | Windows checkout broke the determinism test; YAML read `off` as `False`. |
| 2026-12-04 | Fixtures no longer contain a plan; their fake decisions use the real coordinator's ids, and the UI mock mode uses the coordinator's saved plans. | Option 1 of Q7 (user choice). Option 2, a reacting fake chooser/Guard, was not chosen. |
| 2026-12-04 | Chat decisions are recorded in this guide (Q&A plus this log). | User request. |
| 2026-12-04 | Push `c/experience` to `origin` only; no merge, no PR. | User request. |
| 2026-12-04 | Build the remaining planned tasks C10 (playbook and learning views) and C11 (demo director) now; leave fixes that need A/B merges (advisory shape, real-world scenario button, LLM-down banner, real SUMO runs) for later. | User request; design in spec §10. |
| 2026-12-04 | C10 shows similar past episodes but does not yet turn them into `origin="playbook"` plan options; the "Promote?" button stays disabled until B11 exists. | Smaller option named in spec §10.1. |
| 2026-12-04 | C11 demo reset clears trace, approval cards, live state and coordinator counters, so repeated runs give the same ids (also fixes the trace pile-up). Screen recording is manual (Win+Alt+R or OBS), documented in `docs/demo/script.md`. | Spec §10.2. |
| 2026-12-04 | New config keys `paths.playbook_db` and `demo.steps` (the 5-minute storyboard) were added up front so the two parallel agents never edit the same file. | Same split rule as before. |
| 2026-12-04 | Learning and Demo are tabs in the bottom panel (not header buttons), and similar past incidents appear under the decision card. | Least layout risk; wired at merge. |
| 2026-12-04 | Replaying a recorded log skips the plans and parsed reports that C's live agents publish again, so a log replay does not show two plans. | Found at merge; `run.regenerated`. |
| 2026-12-04 | Added the missing `policy.proposal` topic (B → C) to `contracts/topics.py`. | Team plan topic table; needed by the Learning tab. |
| 2026-12-04 | Look-ahead limit raised from 8 s to 30 s on branch `experimental` (from `integration/all`): in the joined run two 600 s copies took 22.1 s on S05, so at 8 s and 15 s the ambulance card never appeared. B's chooser still asks for 8 s; `integration/run.py` passes the world's limit instead. Run-to-run noise of up to ~4 % in delay (sublane model) is still open. | User choice of 30 s over a 300 s horizon; measured. |
| 2026-12-05 | Crash clips replaced by four Wikimedia Commons photos (CC BY 2.0 / BY-SA 3.0 / BY-SA 4.0, licence and author read per file, no personality-rights warnings) so they can be committed and shown; the earlier CCTV frames had an unverifiable upstream licence. The CCTV-trained crash classifier scores only crash-04 above the 0.8 video-mode threshold; the threshold was not lowered. | User asked for redistributable crash media. |
| 2026-12-05 | Silk Board scenarios get readable names (e.g. `crash-hosur-road`) as a `name:` field; `--scenario` accepts the name or the S-number. Files keep their S-number ids, which A, B, C and the team plan use. | Renaming files would touch 194 references in 35 files. |

Open items still to decide or fix are tracked in `tasks/todo.md` (outside the repo) and in Q1/Q7 above: the duplicate `obs.advisory` shape with A, the trace database piling up across runs, the LLM provider list, and the contract additions to agree with A and B.
