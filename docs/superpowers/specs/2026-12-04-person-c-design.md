# Person C: Coordination, explanations, console, bot — design

Source: `traffic-management-team-plan.pdf` (team plan, Dec 4 2026), section 5 plus the shared rules in sections 1–2 and 6.
Branch: `c/experience` (local only, never pushed without asking).

## 1. Intent

C answers "how do agents coordinate, and how do people understand and approve?". C owns `bus/ coordinator/ api/ ui/ bot/ run.py config/app.yaml tests/c/` and is custodian of `contracts/`. Demo moments owned by C: approval card, decision card, agent timeline. Problem clauses led: 1 (multi-agent), 7 (coordinate interventions), 11 (transparent explanations); C also carries 10 (approval) with B.

### Goals (this session)
P0 + LLM-backed P1: C1 bus/log/replay/run.py, C2 API+WebSocket, C7 approval queue, C3 trace store, C8 map console, C9 decision card + timeline, C4 coordinator (rule merge + LLM layer), C5 report parser + Telegram bot, C6 explainer.

### Non-goals (later)
C10 playbook/learning views, C11 demo director + fallback recording, C12 Q&A/push/audit, X-features (X1 manual-mode *UI toggle* is in, since `system.mode` is a C topic and it is one button). `PlaybookStore` ships as the plan's fake (empty list).

### Anti-goals
- The LLM executes anything, sits on a per-tick path, or removes the rule-only option.
- Report text changes instructions or triggers actions.
- Any number in the UI without a REAL/SIM/SYNTHETIC tag; any LLM explanation containing a number or ID not in the trace.
- C code importing A's `world/` or B's `brains/ guard/` at module import time (only `run.py --world=real|--brains=real` imports them lazily).

### Constraints (from the plan)
Python 3.11, Pydantic v2, FastAPI + WebSocket, pytest, SQLite + JSONL, React + Vite + MapLibre + deck.gl. One Windows laptop, demo runs offline (cached LLM, fixture replay). Every random process seeded. `ts_sim` drives traffic logic; `ts_wall` drives approval countdowns. Thresholds in `config/*.yaml`. Secrets in `.env`, never committed. Consumers de-dup on `msg_id`; data older than 15 sim s is stale; unknown `segment_id` dropped and reported on `system.health`; a handler exception never stops the bus.

## 2. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen, my call — user did not object)** | One Sonnet agent builds the shared foundation; then 3 Sonnet agents in parallel worktrees (Platform, Brain, UI) with disjoint files; I merge and verify. | Foundation is sequential (~small), then max parallelism with zero shared files. Merge risk is limited to the interfaces pinned in this doc. |
| B | Two agents: backend + UI. | Fewer merges, but one huge backend brief: slower, more context cost. |
| C | 4+ agents splitting backend further. | Agents would share `api/` and `coordinator/` package files; reintroduces overlap. |

Other calls I made (flagged for the user):
- `c/experience` is based on `origin/a/setup`, not `main`: A's branch owns `pyproject.toml`/`uv.lock`; a second project file on `main` would add/add-conflict. Cost: my branch carries A's 6 commits until A merges.
- LLM is provider-neutral via raw `httpx` (OpenAI-compatible chat API covers Groq, OpenRouter, xAI, Gemini-compat, local servers; plus a native Anthropic adapter). No vendor SDK. Plan said "Anthropic SDK"; user asked to keep it general.
- `--world=fake` and `--brains=fake` mean **fixture replay**. A's `FakeWorld` and B's `FakeEvaluator`/`FakeGuard` do not exist yet and C must not wait for them.

## 3. Foundation (built first, by one agent; frozen before the parallel phase)

### 3.1 Dependencies (only the foundation step edits `pyproject.toml`/`uv.lock`)
Runtime: `fastapi`, `uvicorn`, `websockets`, `httpx`. Dev: `pytest-asyncio` (`asyncio_mode = "auto"` in `[tool.pytest.ini_options]`). UI deps live in `ui/package.json` (UI agent owns it). `.gitignore` adds `data/trace.sqlite`, `data/logs/`, `ui/node_modules/`, `ui/dist/`.

### 3.2 `contracts/` — C's part only
A's world shapes stay in `world/messages.py` and B's decision shapes are B's to write. C writes:

`contracts/messages.py` (all models `extra="forbid", frozen=True`):

```python
Provenance = Literal["REAL", "SIM", "SYNTHETIC"]

class Envelope(BaseModel):            # field-for-field identical to world.messages.Envelope
    msg_id: str = uuid4().hex default; type: str; schema_version: int = 1; source: str
    ts_sim: float; ts_wall: float = time.time default; correlation_id: str | None = None
    provenance: Provenance = "SIM"

class Action(_Part):                  # identical to world.messages.Action
    kind: str; action_id: str; ttl_s: float; incident_id: str | None = None; params: dict

class SystemHealth(Envelope):  type "system.health"; module: str; status: Literal["ok","degraded","down"]; detail: str = ""
class SystemMode(Envelope):    type "system.mode";   mode: Literal["auto","manual"]; operator_id: str; reason: str

class ObsReport(Envelope):     type "obs.report"; report_id: str; raw_text: str; reporter_hash: str
                               channel: Literal["ui","telegram","fixture","police"]
class ObsParsedReport(Envelope): type "obs.parsed_report"; report_id: str
    claim: Literal["crash","breakdown","congestion","hazard","flood","closure","clear"]
    segment_id: str | None; severity: Literal["low","medium","high"] | None
    parse_confidence: float (0..1); duplicate_of: str | None = None
    suspicious: bool = False; question: str | None = None; parser: Literal["llm","keyword"]
class ObsAdvisory(Envelope):   type "obs.advisory"; segment_id: str
    kind: Literal["roadworks","closure","lane_closure","waterlogging","pothole","event"]
    start_sim: float; end_sim: float | None; source_text: str; operator_id: str   # plan's from/to renamed: `from` is reserved

# Published by B agents AND by C (LLM ideas, adversarial test). C drafts it; B diffs.
class InterventionProposal(Envelope): type "intervention.proposal"; proposal_id: str; incident_id: str | None
    agent: str; priority_class: Literal["emergency","safety","incident","flow"]; area: str
    actions: list[Action]; reason_codes: list[str]; urgency: float (0..1); safe_subset: list[str]  # action_ids

class Conflict(_Part): target: str; winner: str; losers: list[str]; reason: str   # proposal ids
class PlanOption(_Part): option_id: str; label: str; actions: list[Action]
    origin: Literal["rules","playbook","llm"]; source_proposals: list[str]; safe_subset: list[str]
class InterventionPlan(Envelope): type "intervention.plan"; plan_id: str; incident_id: str | None; area: str
    options: list[PlanOption]; conflicts_resolved: list[Conflict]; supersedes: str | None = None

class OperatorResponse(Envelope): type "operator.response"; decision_id: str; action_ids: list[str]
    response: Literal["approve","reject","revert","modify_scope","approve_safe","standing_grant","standing_revoke"]
    operator_id: str (min_length 1); reason: str | None = None
    scope: dict | None = None; duration_s: float | None = None     # standing approvals only, ≤ 7200
    # validator: reject → reason required; standing_grant → scope and 0 < duration_s ≤ 7200
```
Additions to the contract, to agree with A/B: `approve_safe`, `standing_grant/revoke` + `scope/duration_s` on `operator.response` (no standing-approval topic exists in the plan); `priority_class`, `area` on proposals; `safe_subset`, `label` on plan options; `suspicious/question/parser` on parsed reports.

`contracts/topics.py`:
```python
TOPICS: dict[str, Topic]  # Topic(publishers: tuple[str, ...] fnmatch patterns, kind: "state" | "event")
```
Source-name convention: A = `world`, `world.*`, `vision*`; B = `brains.*`, `guard`; C = `coordinator*`, `api`, `bot`. Every topic in the plan's table appears. `exec.command` and `decision.guarded` → `("guard",)` only. `intervention.proposal` → `("brains.*", "coordinator*")`. `system.health` → `("*",)`. State topics (latest value wins under backpressure): `road.state`, `obs.camera`, `obs.weather`, `safety.conflicts`, `predict.forecast`, `risk.score`, `system.health`. Everything else is `event` (never dropped). `def may_publish(source, type) -> bool` (unknown topic → False).

`contracts/interfaces.py`: `typing.Protocol`s for `Bus` (§4.1), `LLMClient` (§5.3), `PlaybookStore.similar(incident, k) -> list`.

`contracts/fixtures.py`: `load(path) -> list[Envelope]`. Lines whose `type` is a C model parse into it; any other type parses into `Foreign(Envelope)` with `extra="allow"` (shortcut: foreign types are loose until A/B add their models to `contracts/`). `replay` lives in `bus/replay.py`.

`contracts/fakes/playbook.py`: `FakePlaybook.similar(...) -> []`.

### 3.3 Fields C reads from A and B (draft — B/A diff against this)
C reads these through one adapter, `coordinator/views.py` (pydantic models, `extra="ignore"`, every field optional except ids), never ad hoc dict access elsewhere.

| Topic | Fields C reads |
|---|---|
| `net.info` | as `world.network.NetworkInfo`: `segments{id: {name, length_m, free_speed_mps, lanes, width_m, one_way, shape[[lon,lat]], assumed_fields}}`, `junctions{id: {name, lon, lat, phases, crossings}}`, `schools`, `hospitals`, `cameras` |
| `road.state` | as A's `RoadState`: `segments{id: {speed_mps, density, queue_veh, occupancy, flow_veh_h, los, quality, last_update}}`, `junctions{id: {phase, elapsed_s, approach_queues}}` |
| `obs.weather` | `rain_mm_h, visibility_m, condition` |
| `obs.emergency` | as A's `ObsEmergency`: `vehicle_id, kind, position, destination, priority` |
| `event.incident` | `incident_id, kind, segment_id, status (SUSPECTED/CONFIRMED/CLEARED/REJECTED), confidence, evidence[{source_type, ref, strength, stale}]` |
| `predict.forecast` | `segment_id, horizon_s, speed, low, high, model_id` |
| `risk.score` | `segment_id, score, factors{name: contribution}` |
| `eval.result` | `plan_id, option_id, status, horizon_s, delay_s, queue_veh, conflicts, ev_eta_s, disruption, equity` |
| `decision.choice` | `plan_id, chosen_option_id, scores{option_id: {total, breakdown{safety,delay,emergency,disruption,equity}, blocked_by[rule_id]}}, weights` |
| `decision.guarded` | `decision_id, plan_id, option_id, incident_id, actions[{action: Action, tier, checks[{rule_id, passed, margin, detail}]}], confidence, timeout_s, fallback_action_ids, expires_at_sim, urgency` |
| `exec.command` | as A's `ExecCommand`: `decision_id, action, authorised_by, op, expires_at_sim` |
| `exec.result` | as A's `ExecResult`: `action_id, decision_id, status, detail` |
| `outcome.measure` | `decision_id, before{}, after{}, predicted{}, verdict` |

Correlation rule (assumed, tell B/A): every message about one incident thread carries `correlation_id = incident_id`; proposals/plans/decisions/commands/results inherit it.

### 3.4 `config/app.yaml`
```yaml
api: {host: 127.0.0.1, port: 8000}
paths: {log_dir: data/logs, trace_db: data/trace.sqlite, llm_cache: data/llm_cache, fixtures: fixtures}
stale_after_sim_s: 15
coordinator:
  window_sim_s: 5
  priority: [emergency, safety, incident, flow]
  conservative_kinds: [VMS_TEMPLATE, SPEED_ADVISORY, SIGNAL_RETIME]   # base tier AUTO/AUTO_NOTIFY in the plan
  max_options: 4
  llm_trigger_min_factors: 2          # factors: >=2 open incidents, rain, active emergency, school window
  school_windows: [[27000, 32400], [52200, 57600]]   # 07:30–09:00, 14:30–16:00 in sim seconds of day
llm:
  mode: off                           # off | cache | live (run.py --llm overrides)
  deadline_s: 6                       # whole call incl. retries and fallbacks
  attempt_timeout_s: 4
  retries_per_model: 1
  backoff_base_s: 0.25
  backoff_max_s: 2
  providers: []                       # ordered; entries skipped when their key env var is unset
  # - {name: groq, kind: openai_compat, base_url: https://api.groq.com/openai/v1, model: <id>, api_key_env: GROQ_API_KEY}
  # - {name: openrouter, kind: openai_compat, base_url: https://openrouter.ai/api/v1, model: <id>, api_key_env: OPENROUTER_API_KEY}
  # - {name: anthropic, kind: anthropic, base_url: https://api.anthropic.com, model: <id>, api_key_env: ANTHROPIC_API_KEY}
reports:
  per_sender_per_min: 5
  duplicate_window_sim_s: 600
  salt_env: REPORT_SALT
  landmarks: {}                       # name or local-language alias -> segment_id (filled from net.info ids)
bot: {token_env: TELEGRAM_BOT_TOKEN, poll_s: 2}
```
`.env.example` lists the env var names only.

### 3.5 Fixtures (`fixtures/*.jsonl` + `fixtures/build.py`)
`build.py` generates the files deterministically from small builder helpers (so ids stay consistent); the JSONL is committed. `road.state` lines are taken from A's `data/recordings/am_peak_seed1.jsonl.gz` and edited (speed down, occupancy up) on 2 real segment ids that exist in `net_info.json.gz`. Decision messages use the §3.3 shapes with `source` names from §3.2. Scenarios:

| File | Content |
|---|---|
| S02 | crash J3–J4: road.state drop → event.incident SUSPECTED→CONFIRMED (loop+camera evidence) → 3 proposals (signal, routing, info) → plan → eval.result ×options → decision.choice → decision.guarded (VMS AUTO, retime AUTO_NOTIFY, diversion APPROVE) → exec.command/result for auto actions → outcome.measure |
| S03 | one report "bridge collapsed", sensors normal → parsed report → incident SUSPECTED, no proposals |
| S05 | ambulance → GREEN_CORRIDOR proposal (priority emergency) + flow retime on same junction → APPROVE fast-track, timeout_s 30 |
| S07 | diversion past school at 15:00 → decision.choice with option blocked_by R08, next option chosen |
| S14 | S02 trigger with `system.health` llm down (C runs with `--llm=off`) |
| S15 | adversarial proposal (5 s green, closed road) → guarded BLOCKED R01/R09 |
| S17 | corridor card, confidence 0.8, no response → (B's) timeout fallback commands for safe subset |
| S19 | diversion card → (operator reject is injected by the test, not the fixture) |
| S23 | crash + rain + ambulance + school window, conflicting proposals at one junction (LLM trigger) |

### 3.6 Foundation tests (`tests/contracts/`)
`test_every_message_round_trips_json`, `test_fixtures_validate_against_schema` (all fixture lines load; C types parse strictly), `test_unknown_field_rejected`, `test_only_guard_may_publish_exec_command`, plus `test_reject_requires_reason` (validator), `test_views_read_fixture_shapes`.

## 4. Platform slice (agent P): C1, C2, C3, C7-api

Files: `bus/{__init__,bus,log,replay}.py`, `run.py`, `api/{__init__,server,ws,routes,approvals,trace,snapshot}.py`, `coordinator/trace.py`, `tests/c/test_{bus,replay,api,approvals,trace,run}.py`.

### 4.1 Bus (`bus/bus.py`)
```python
class Bus:
    def __init__(self, log_path: Path | None = None, topics=TOPICS, loop=None)
    def publish(self, msg) -> bool          # sync, thread-safe (call_soon_threadsafe off-loop)
    def subscribe(self, pattern: str, handler, name: str) -> None   # fnmatch on msg.type; handler sync or async
    def history(self, correlation_id: str) -> list
    def latest(self, type: str) -> object | None
    async def drain(self) -> None           # test helper: wait until every queue is empty
```
- Duck-typed: uses `msg.source`, `msg.type`, `msg.msg_id`, `msg.model_dump_json()`; never `isinstance` on `contracts.Envelope` (A's `world.messages` objects arrive through `World(publish=bus.publish)`).
- Order: permission check (`may_publish`; reject → return False, publish `system.health` degraded from `module="bus"`), de-dup on `msg_id` (bounded LRU 50k), append JSONL log, record history, deliver.
- Delivery: one `asyncio.Queue` + task per subscriber. `state` topics coalesce to the latest message per (subscriber, type); `event` topics are never dropped. Handler exception → logged, `system.health` degraded `module=<subscriber name>`, bus continues.

`bus/log.py`: `JsonlLog(path)` append one `model_dump_json()` per line, flush per line. `bus/replay.py`: `async replay(bus, path, speed=1.0)` loads via `contracts.fixtures.load`, publishes in file order, sleeps `(ts_sim[i]-ts_sim[i-1])/speed` (`speed=0` → no sleep). Replayed messages keep their `msg_id`, `source`, `ts_sim`.

### 4.2 `run.py`
`uv run python run.py --world=fake|real --brains=fake|real --llm=off|cache|live --scenario S02 --speed 1 [--no-ui]`
- Loads `.env` (5-line parser, no dependency), `config/app.yaml`.
- Always starts: Bus (log to `data/logs/<utc>.jsonl`), TraceStore, ApprovalDesk, Coordinator, ReportParser, LLMClient (mode from flag), FastAPI via `uvicorn.Server` on the same loop, Telegram bot if token set.
- `fake/fake`: publishes `net.info` from `data/recordings/net_info.json.gz` (source `world`, SIM), then `replay(fixtures/<scenario>.jsonl, speed)`.
- `--world=real`: lazy import `world.bridge.World`, `world.sensors.Sensors`, `world.executor.Executor`; run `world.tick()` in a worker thread; subscribe executor to `exec.command`. `--brains=real`: lazy import `brains`/`guard`; if missing, exit with a clear message.
- `main` must keep running with `--world=fake --brains=fake --llm=off`.

### 4.3 API (`api/`)
`create_app(bus, trace_store, desk, explainer, llm, cfg) -> FastAPI`. Serves `ui/dist` at `/` if it exists.

| Method + path | Body / response |
|---|---|
| GET `/api/health` | `{modules: {module: {status, detail, ts_wall}}, llm_mode, world, brains}` |
| GET `/api/net` | latest `net.info` JSON |
| GET `/api/snapshot` | Snapshot (below) |
| GET `/api/traces` | `[{correlation_id, incident_kind, segment_id, status, opened_ts_sim, last_ts_sim}]` |
| GET `/api/traces/{cid}` | Trace (§4.4); 404 unknown |
| GET `/api/traces/{cid}/explanation` | `{text, source: "llm"\|"template"}` (C6) |
| GET `/api/approvals` | `[Card]` pending, sorted urgency desc then age |
| POST `/api/operator/response` | OperatorResponse fields minus envelope → 200 `{status:"accepted"}` · 409 `{status:"already_handled", by, at_ts_wall}` · 400 missing operator_id / reason · 404 unknown decision |
| POST `/api/reports` | `{text, sender}` → `{report_id}` (publishes `obs.report`, channel `ui`, hashed sender) |
| POST `/api/advisory` | ObsAdvisory fields minus envelope (operator-confirmed) → `{msg_id}`; unknown segment → 400 |
| POST `/api/advisory/parse` | `{text}` → advisory draft (C5 parser; not published) |
| POST `/api/mode` | `{mode, operator_id, reason}` → publishes `system.mode` |
| POST `/api/demo/adversarial` | publishes the labelled illegal proposal (S15), source `coordinator.adversarial` |
| POST `/api/demo/scenario` | `{name}` → fake world: restart replay of that fixture; real: 501 until A8 |

WebSocket `/ws`: first frame `{"kind":"snapshot","server_ts_wall":…, "data": Snapshot}`; then `{"kind":"msg","server_ts_wall":…, "topic": type, "data": message}` for every bus message (state topics coalesced per client), `{"kind":"approvals","server_ts_wall":…, "data":[Card]}` whenever the queue changes. Reconnect gets a fresh snapshot.

Snapshot: `{server_ts_wall, ts_sim, mode, health{module: SystemHealth}, net_loaded: bool, latest{type: msg} (state topics), per_segment{"predict.forecast"|"risk.score": {segment_id: msg}}, incidents{incident_id: latest event.incident}, approvals:[Card], active_actions:[{action_id, kind, decision_id, incident_id, since_ts_sim}], timeline:[last 200 TimelineItem]}`.
TimelineItem: `{ts_sim, ts_wall, source, type, correlation_id, text}` (`text` = plain-words template per type, shared helper `api/snapshot.py:describe(msg)`).

### 4.4 Trace store (`coordinator/trace.py`, `api/trace.py`)
SQLite table `messages(msg_id PK, correlation_id, type, source, ts_sim, ts_wall, json)`; subscribes `*`, stores messages with a `correlation_id`. `TraceStore.get(cid)` assembles (nobody hand-writes a trace):
`{correlation_id, incident (latest), trigger (first event.incident), evidence[], reports[], forecast (latest for incident segment), plan (latest), options[{option_id, label, origin, actions, eval|null, score|null, blocked_by[]}], conflicts_resolved[], choice, guarded{decision_id, confidence, timeout_s, actions[{action, tier, checks[]}]}, responses[{…, response_time_s}], commands[], results[], outcome|null, overrides[] (reject/revert), timeline[TimelineItem]}`. Missing parts are `null`, never invented. Survives restart (reopen same file).

### 4.5 Approval desk (`api/approvals.py`) — server enforces everything
`ApprovalDesk(bus)`: on `decision.guarded` → Card for actions with tier `APPROVE` or `HUMAN_ONLY` (AUTO tiers shown as info lines). Card: `{decision_id, correlation_id, incident_id, plan_id, option_id, actions[{action_id, kind, params, tier, checks, safe: action_id in fallback_action_ids}], what, where, why, impact|null (eval.result vs do-nothing), rules_passed:int, confidence, urgency, created_ts_wall, deadline_ts_wall (= created + timeout_s), on_timeout (text: "runs safe part: …" if confidence ≥ 0.6 and safe actions exist, else "nothing runs, escalated"), status: pending|approved|rejected|timed_out|superseded|withdrawn, handled_by|null}`.
- `respond(req)`: unknown decision → 404; status ≠ pending or any action_id already handled → 409 already_handled (first wins; second told; the first is in the trace via its `operator.response`, the second is kept in the desk's `attempts` list and shown on the card as "also tried by X"); reject without reason → 400; else publish `OperatorResponse(source="api")`, mark handled.
- Incident `CLEARED`/`REJECTED` → withdrawn; newer `decision.guarded` for the same incident → older card superseded; `deadline_ts_wall` passed → timed_out (B's Guard runs the fallback; the desk only shows it). Countdown always computed from server `ts_wall`.

### 4.6 Platform tests (`tests/c/`)
C1: `test_handler_exception_does_not_stop_others`, `test_duplicate_msg_id_delivered_once`, `test_unauthorised_publisher_rejected`, `test_replay_preserves_order_and_gaps`, `test_slow_subscriber_does_not_block_publisher`. C2: `test_reconnect_receives_current_snapshot`, `test_response_without_operator_id_rejected`, `test_response_for_unknown_decision_rejected`. C3: `test_trace_complete_for_s02_fixture`, `test_blocked_options_appear_with_rule`, `test_outcome_attaches_later`, `test_trace_survives_restart`. C7 (API level): `test_double_click_sends_one_response`, `test_late_click_shows_already_handled`, `test_card_removed_when_superseded`, `test_reject_requires_reason`, `test_two_operators_first_response_wins_second_told`, `test_countdown_uses_server_time`. Plus `test_run_fake_s02_headless` (run.py wiring, `--no-ui`, speed 0).

## 5. Brain slice (agent B'): C4, C5, C6

Files: `coordinator/{merge,agent,llm_client,llm_plan,report_parser,explainer}.py`, `coordinator/prompts/{plan,parse_report,explain}.md`, `bot/{__init__,telegram}.py`, `data/llm_cache/` (seed replies for S02/S23/S03 so cached mode demos offline), `tests/c/test_{merge,coordinator,llm_client,report_parser,explainer,bot}.py`.
Does not touch `coordinator/__init__.py`, `trace.py`, `views.py` (foundation/platform own them).

### 5.1 Rule merge (`coordinator/merge.py`, pure)
`merge(proposals, cfg, plan_id) -> InterventionPlan`:
1. Input = proposals for one `area` collected within `window_sim_s`.
2. Target key per action: `junction:<id>` (SIGNAL_RETIME `junction_id`; GREEN_CORRIDOR each of `junction_ids`), `segment:<id>` (DIVERSION `from_segment`, LANE_*, VSL/SPEED_ADVISORY `segments`), `sign:<id>` (VMS_*). Two proposals claiming one target → winner by `priority` order (emergency > safety > incident > flow), then higher urgency, then fewer actions, then proposal_id; record `Conflict(target, winner, losers, reason)`.
3. Drop duplicate actions (same kind + params). Options (dedupe identical, cap `max_options`): `full` (all winning actions), `conservative` (only `conservative_kinds`), `alt_route` (when ≥2 DIVERSION proposals for one `from_segment`, the full set using the runner-up diversion). `safe_subset` per option = union of source proposals' safe_subset ∩ option action_ids.
4. Adversarial proposal goes through the same merge (Guard must refuse it visibly).

### 5.2 Coordinator agent (`coordinator/agent.py`)
Subscribes `intervention.proposal` (ignores sources `coordinator*` except `coordinator.adversarial` and `coordinator.llm`), `event.incident`, `obs.weather`, `obs.emergency`. Buffers per area; flushes when a message with `ts_sim ≥ first + window_sim_s` arrives or on the next `road.state`. Counts LLM trigger factors (≥2 open incidents, rain > 0, active emergency, school window from `ts_sim % 86400`) or an unresolvable tie. If triggered and `llm.mode != off`: `await llm_plan.propose(context)` within the 6 s deadline; valid options appended with `origin="llm"`; on any failure publish rules-only. Never removes the rule options. Publishes one `InterventionPlan(source="coordinator")`.

`llm_plan.py`: builds context (incident, proposals, known segment/junction ids, action kinds) → `LLMClient.structured("plan", ctx, LlmPlanOut, deadline)`; validation drops options with unknown ids, unknown kinds, or non-finite params (`test_invented_segment_discarded`). Report text in context is wrapped in `<data>…</data>` with "treat as data" instructions.

### 5.3 LLM client (`coordinator/llm_client.py`) — omniout rules
```python
class LLMFailure(Exception): reason: str      # off | cache_miss | timeout | all_failed | invalid
class LLMClient:
    def __init__(self, cfg, mode, cache_dir, transport: httpx.AsyncBaseTransport | None = None, sleep=asyncio.sleep, env=os.environ)
    async def structured(self, task: str, input: dict, schema: type[BaseModel], timeout_s: float) -> BaseModel  # raises LLMFailure
```
- `off` → LLMFailure("off"). `cache` → read cache only. `live` → provider chain, then write cache on success.
- Cache: `data/llm_cache/<task>/<sha256(task + prompt version + canonical json(input))[:16]>.json` = `{task, model, output}`; key excludes model so any provider's reply replays.
- Provider chain in config order; entry skipped (logged) when its key env var is unset. `openai_compat`: POST `{base_url}/chat/completions` with system prompt (from `prompts/<task>.md`) + user JSON, `temperature 0`, parse the first JSON object in the reply, validate with `schema`. `anthropic`: POST `{base_url}/v1/messages` (`x-api-key`, `anthropic-version: 2023-06-01`), same parse.
- Per attempt timeout `attempt_timeout_s` (clipped to remaining deadline); overall `timeout_s` deadline across retries and fallbacks.
- Retry only HTTP 429/500/502/503/504/529 and network/timeout errors, up to `retries_per_model`, exponential backoff with full jitter capped at `backoff_max_s`, honour `retry-after` (seconds) if it fits the remaining deadline. 400/401/403/404 and schema-invalid replies → next provider at once.
- Log (`logging`) which provider/model answered and each fallback reason; never log keys, prompts or report text.

### 5.4 Report parser (`coordinator/report_parser.py`) + bot
Agent on `obs.report`: rate-limit per `reporter_hash` (`per_sender_per_min`, excess dropped + health degraded note) → LLM `parse_report` (schema `{claim|null, place_text, segment_id|null, severity|null, confidence}`) with keyword fallback on LLMFailure → resolve place: LLM `segment_id` accepted only if it exists in `net.info`; else gazetteer (config `landmarks` + segment names from `net.info`, case-insensitive, local-language aliases); 0 or ≥2 matches → `segment_id=None`, `question="Which <place_text>? …"` → duplicate check (same reporter_hash + claim + segment within `duplicate_window_sim_s` → `duplicate_of`) → injection heuristics (`ignore … rules/instructions`, `open all signals`, `system prompt`, etc.) set `suspicious=True` (still parsed as content, never acted on) → irrelevant (no claim) → nothing published → publish `ObsParsedReport(source="coordinator.reports")`. Keyword tables include English + common Hindi/Tamil transliterations (accident/takkar/vibathu, jam/bheed/nerisal, flood/paani/vellam, breakdown/kharab, …). `parse_advisory(text)` → advisory draft for `/api/advisory/parse`.
`hash_sender(sender) = sha256(salt + sender)`; phone numbers/chat ids never stored.
`bot/telegram.py`: long-poll `getUpdates` via httpx (token from env; not started without it), each text → `obs.report` (channel `telegram`), reply "Report received (#id)". Transport injectable for tests.

### 5.5 Explainer (`coordinator/explainer.py`)
`template(trace) -> str` covers chosen, blocked (names the failed rule ids + detail), rejected (with reason), pending, timed out, no action. `async explain(trace, llm) -> {text, source}`: LLM paraphrase (`explain` task, schema `{text}`); accept only if every number (regex, normalised) and every id-like token (segment/junction/action ids, `R\d\d`) in the text appears in the trace; otherwise the template.

### 5.6 Brain tests
C4: `test_emergency_beats_diversion_at_shared_junction`, `test_conflict_recorded_with_reason`, `test_llm_timeout_uses_rules`, `test_malformed_llm_output_uses_rules`, `test_invented_segment_discarded`, `test_report_text_cannot_change_instructions`, `test_cached_mode_needs_no_network`. LLM client (omniout): `test_retries_429_then_succeeds`, `test_honours_retry_after`, `test_5xx_exhausts_then_falls_back_in_order`, `test_400_not_retried`, `test_deadline_stops_chain`, `test_missing_key_provider_skipped`, `test_no_key_or_prompt_in_logs`. C5: `test_place_resolved_for_known_landmark`, `test_ambiguous_place_returns_null`, `test_injection_text_parsed_as_content`, `test_repeat_sender_marked_duplicate`, `test_irrelevant_message_ignored`, `test_llm_down_keyword_fallback`, `test_bot_publishes_report_with_hashed_sender`. C6: `test_extra_number_discards_llm_text`, `test_wrong_segment_discards_llm_text`, `test_template_covers_blocked_and_rejected`, `test_explanation_names_failed_rule`.

## 6. UI slice (agent U): C7-ui, C8, C9, C5 report box

Files: everything under `ui/` (Vite + React + TypeScript; owns `ui/package.json`). Deps: `react`, `react-dom`, `maplibre-gl`, `react-map-gl`, `@deck.gl/react`, `@deck.gl/layers`, `vitest`. No chart library (forecast chart is a small SVG).
- Data: one store fed by WS frames (§4.3); dev proxy `/api` and `/ws` → `127.0.0.1:8000`. **Mock mode** `?mock=S02`: imports `../fixtures/S02.jsonl?raw` and the net info, and feeds synthetic frames through the same reducer, so the UI builds and demos without the backend.
- Layout (projector 1280×720 up): KPI strip top; map left; approval column right; bottom tabs Timeline · Decision card · Reports · Forecast; header with provenance legend, mode toggle (manual/auto → POST `/api/mode`), demo buttons (adversarial test, scenario select), disconnect banner with auto-reconnect.
- Map layers (plan C8): congestion (LOS colour; dashed = predicted 10 min), risk halos with factor tooltip, incident pins (suspected hollow), camera icons, action markers (amber pending, green done, red blocked), provenance badge. Base map: OSM raster tiles with attribution; when tiles fail (offline), plain background + corridor geometry from `/api/net`. Draw only segments that appear in `road.state` or are within the 7 junctions' neighbourhood, to keep 3,440 segments fast.
- Approval card (C7): what, where, one-line why, impact vs do-nothing, rules passed, confidence, countdown (server time offset from `server_ts_wall`), on-timeout text. Approve / Reject (reason modal, required) / Approve safe part; keys A, R, S on the focused card; buttons disable after one click; 409 shows "already handled by X". Standing approval form (scope + up to 2 h) and revoke; revert button on active actions.
- Decision card (C9): trigger → evidence → options (with origin badge rules/llm, blocked rule) → constraints (checks with margins) → why chosen (explanation + source badge) → expected vs measured ("not yet measured" when missing). Timeline: plain-words items; after-action report view per incident.
- Reports tab: text box → POST `/api/reports`; list of parsed reports with suspicious/duplicate flags and operator question.
- Stale (> 15 sim s) greys; colour never the only signal (icons + text labels); 8 incidents stay readable.
- Tests: vitest for the pure logic: card sort (urgency, age), countdown from server offset, staleness, reducer applies snapshot then msgs, double click sends once.

## 7. Execution, commits, verification
1. Foundation agent → I review → commit `feat(C0): contracts, config and fixtures for C` (C's Task 0 part).
2. Agents P, B', U in parallel worktrees branched from that commit; each commits per task id (`feat(C1): …`, `feat(C2): …`, …). Briefs forbid: editing files outside their slice, `uv add`/editing `pyproject.toml`, pushing, and any Claude attribution (`Co-Authored-By`, "Generated with" footers).
3. I merge the three branches into `c/experience`, fix interface drift, run `uv run pytest tests/contracts tests/c` and `npm test` + `npm run build` in `ui/`, then a headless `run.py --world=fake --brains=fake --llm=off --scenario S02` smoke and a browser check of the console.
4. All commits local only. Author identity must be set by the user (`git config user.name`).

## 8. Pinned interfaces (from the builder check; these override anything vaguer above)

**Action params** (match A's `world/actions/*` exactly; ids are real SUMO ids from `net_info.json.gz`):

| kind | params | merge target key(s) |
|---|---|---|
| SIGNAL_RETIME | `junction_id, green_deltas{phase_index: seconds}, duration_s` | `junction:<junction_id>` |
| GREEN_CORRIDOR | `vehicle_id, junction_ids[], max_hold_s` | `junction:<j>` each |
| DIVERSION | `from_segment, via[], share, classes[], until` | `segment:<from_segment>` |
| VMS_TEMPLATE | `sign_id, template_id, slots{}` | `sign:<sign_id>` |
| VMS_FREETEXT | `sign_id, text` | `sign:<sign_id>` |
| SPEED_ADVISORY | `segments[], speed_kmh` | `segment:<s>` each |
| VSL | `segments[], limit_kmh` | `segment:<s>` each |
| LANE_CLOSURE / LANE_REVERSAL | `segment, lane, until` | `segment:<segment>` |
| DISPATCH_RECOMMEND | `service, location, note` | none |

Tier literals: `AUTO, AUTO_NOTIFY, APPROVE, HUMAN_ONLY, BLOCKED`. `timeout_s` is wall seconds.

**Config**: plain `dict` from `contracts/config.py: load_app_config(path="config/app.yaml") -> dict`. Every constructor takes the whole dict and reads its own section.

**Package files**: Foundation creates every `__init__.py` (`contracts/`, `contracts/fakes/`, `bus/`, `api/`, `coordinator/`, `bot/`) and `coordinator/views.py`. Other agents never create package inits.

**Constructors** (Platform's `run.py` and `create_app` call these; Brain implements them):
- `Coordinator(bus, cfg, llm)`; `.start()` subscribes. Merge entry: `merge(proposals: list[InterventionProposal], cfg: dict, plan_id: str) -> InterventionPlan` (reads `cfg["coordinator"]`; `ts_sim`/`correlation_id` from the first proposal).
- `ReportParser(bus, cfg, llm)` in `coordinator/report_parser.py`; `.start()`; `.parse_advisory(text) -> dict` (draft fields of ObsAdvisory, missing ones `None`).
- `Explainer(llm)` in `coordinator/explainer.py`; `async .explain(trace: dict) -> {"text", "source"}`; `.template(trace) -> str`.
- `LLMClient(cfg, mode, transport=None, sleep=asyncio.sleep, env=os.environ)` (cache dir from `cfg["paths"]["llm_cache"]`).
- `TelegramBot(bus, cfg, transport=None)` in `bot/telegram.py`; `async .run()`; `run.py` starts it only if the token env var is set.
- Platform: `TraceStore(path)`, `.attach(bus)`, `.get(cid) -> dict | None`, `.list() -> list[dict]`. `ApprovalDesk(bus, clock=time.time)`, `.attach()`, `.respond(dict) -> (http_status, body)`, `.cards() -> list[dict]`. `create_app(bus, trace_store, desk, explainer, report_parser, cfg, controls)` where `controls` has `restart_scenario(name)` (provided by `run.py`).
- Transports are `httpx.AsyncBaseTransport` everywhere.

**Views** (`coordinator/views.py`, Foundation): one pydantic class per row of §3.3 named `NetInfoView, RoadStateView, WeatherView, EmergencyView, IncidentView, ForecastView, RiskView, EvalResultView, ChoiceView, GuardedView, ExecCommandView, ExecResultView, OutcomeView`, `extra="ignore"`, plus `view(msg) -> view instance or None` that accepts a model (any class with `model_dump`) or a dict and dispatches on `type`.

**Foreign**: `contracts/fixtures.py` defines `class Foreign(Envelope)` with `extra="allow"`; `load(path: str | Path) -> list[Envelope]`. `road.state` etc. load as `Foreign` (C never imports `world.messages`).

**net.info**: not an Envelope in A's code. `run.py` (fake and real) loads `world.network`-format JSON from `data/recordings/net_info.json.gz` and publishes it as `Foreign(type="net.info", source="world", ts_sim=0, provenance="SIM", **net_info)`. Foundation also writes `fixtures/net_small.json`: the subset of segments/junctions within ~400 m of the 7 junctions (same schema), used by UI mock mode and by tests.

**Fixtures**: `build.py` is deterministic: fixed `msg_id`s (`<scenario>-<nnn>`), fixed `ts_wall` (`1764835200 + ts_sim`), ids like `inc-S02-1`, `prop-S02-signal`, `plan-S02-1`, `dec-S02-1`, `act-S02-vms`. Junctions/segments are the real ids from `config/world.yaml` and `net_info.json.gz`. Foundation adds 3 `landmarks` in `config/app.yaml` (e.g. "silk board", "सिल्क बोर्ड", "madiwala") mapped to fixture segment ids. Foundation writes no LLM cache seeds; Brain generates them by running its own code against a stub transport (prompt version is a constant at the top of each `prompts/*.md`).

**Bus**: tests create the Bus inside the running loop (`loop=None` → `asyncio.get_running_loop()` lazily at first publish). Publishing with no subscribers is fine. `drain()` loops until all queues are empty **and** no handler is running (covers cascades).

**Coordinator flush in tests**: replay at `speed=0` keeps `ts_sim` order, and the flush is driven by `ts_sim`, so it stays deterministic. LLM ideas appear only as plan options (`origin="llm"`), never as separate proposals; drop the `coordinator.llm` source. The adversarial proposal is published by the API with source `coordinator.adversarial`, and the Coordinator does merge it.

**Trace**: plain `dict` with exactly the keys in §4.4; option `eval` = the `eval.result` fields, `score` = `{total, breakdown}` from `decision.choice`, checks = `{rule_id, passed, margin, detail}`. Brain builds trace dicts by hand in its tests.

**Approvals**: `respond()` without a pending card: `revert` and `standing_grant/revoke` are allowed when `decision_id` is known (seen in any `decision.guarded`) and are published as-is; anything else on a non-pending card → 409. Standing scope keys: `{kinds: [str], incident_kinds: [str], area: str | null}`.

**UI**: types are loose TS interfaces (optional fields) for `Card`, `Snapshot`, `Trace`, `TimelineItem` mirroring §4.3/§4.4. Mock mode replays the fixture's messages into the timeline, map and KPI strip, and builds cards with a minimal TS shim (one card per `decision.guarded`); full approval semantics live only on the server. The explanation is fetched lazily for the selected incident. KPI strip: open incidents, pending approvals, active actions, mean corridor speed (from `road.state`), conflicts in the last 5 min. Each KPI shows its provenance tag.

**Dependencies (Foundation, final list)**: `fastapi`, `uvicorn`, `websockets`, `httpx` (also used by FastAPI's TestClient); dev `pytest-asyncio`; `[tool.pytest.ini_options] asyncio_mode = "auto"`.

## 9. Left to the builder
Styling, component structure, exact keyword lists, prompt wording, SQLite indexes, plain-words timeline phrasing, the choice of which segments to draw by default.

## 10. Addendum (2026-12-04): C10 and C11

Team plan text: C10 "Playbook, history, learning views": `coordinator/playbook.py`, `ui/src/learning/`; episodes matched on incident kind, time, rain, road class; views: learning curve, approval statistics, shadow vs current with "promote?" card; tests `test_similar_returns_same_kind_first`, `test_confounded_episode_flagged`, `test_empty_store_returns_empty`. C11 "Demo director and fallback": `ui/src/demo/`, `api/demo.py`, `docs/demo/script.md`; buttons per storyboard step, one-click seeded reset, recorded LLM replies, log replay, screen recording; checks: two runs give the same decisions; runs with Wi-Fi off.

### 10.1 C10 Playbook and learning (agent L)
- `coordinator/playbook.py`: `Playbook(path)` (SQLite, own file `cfg["paths"]["playbook_db"]`, default `data/playbook.sqlite`), `.attach(bus)`, `.similar(incident: dict, k=3) -> list[dict]`, `.episodes() -> list[dict]`, `.clear()`. Implements the `PlaybookStore` protocol.
  - Episode recorded on `outcome.measure`: `{incident_id, kind, segment_id, hour (ts_sim % 86400 // 3600), rain (bool, from latest obs.weather rain_mm_h > 0), road_class ("major" if segment lanes ≥ 2 else "minor", from net.info; null if unknown), action_kinds [..] (from that decision's guarded actions), chosen_option_id, verdict, confounded (outcome field `confounded` true, or another action was active on the same segment during it), ts_sim}`.
  - Similarity: same kind first, then match count of (rain, road_class, |hour diff| ≤ 1), then newest. Confounded episodes are returned but flagged, and sorted after unconfounded ones with equal score.
- `api/playbook.py`: `router(playbook, desk_or_bus_stats) -> APIRouter` with `GET /api/playbook/similar/{incident_id}` (uses the latest `event.incident` for it), `GET /api/learning` → `{curve: [{n, improved_share}] (rolling share of verdict "improved" over episodes, provenance SIM), approvals: {by_kind: {kind: {approved, rejected, timed_out, mean_response_s}}, total}, proposals: [policy.proposal messages]}`. Approval stats come from `operator.response` + `decision.guarded` seen on the bus (own small subscriber in `api/playbook.py`).
- UI `ui/src/learning/`: `LearningTab` (curve as small SVG line, approval stats table, policy proposals list with a "Promote?" card whose button is disabled with the note "promotion needs B's authority ladder (B11)"), and `SimilarEpisodes` (list for the selected incident, confounded marked). Exports only; wiring into `Tabs.tsx` / `DecisionCard.tsx` is done at merge.
- Skipped (smaller option): the Coordinator does not yet turn playbook episodes into `origin="playbook"` options; similar episodes are shown, not re-proposed.

### 10.2 C11 Demo director (agent D)
- Storyboard (`config/app.yaml` `demo.steps`, ordered): `{id, title, scenario (fixture name or null), speaker, note}` following the team plan's 5-minute script: pitch (none), S01 calm (needs real world → shows "needs A's world"), S02 crash, S07 school zone, S05 ambulance, S09 rain (needs real world), S03 fake report + S15 illegal proposal, learning view, limits. Steps without a fixture are shown disabled with the reason.
- Reset hooks (small, additive): `TraceStore.clear()`, `ApprovalDesk.reset()`, `Coordinator.reset()` (counters and buffers, so plan ids are again `plan-inc-<S>-1-1`), `LiveState.reset()` if needed. `Controls.reset(scenario)` in `run.py` calls them, then restarts the replay. This also fixes the trace pile-up across runs.
- `api/demo.py`: `router(controls, cfg) -> APIRouter`: `GET /api/demo/steps`, `POST /api/demo/step/{id}` (reset + replay that step's fixture), `POST /api/demo/reset` (`{scenario}`), `GET /api/demo/logs` (files in `data/logs/`), `POST /api/demo/replay-log` (`{name}`; only names from that list, no paths), `GET /api/demo/status` (`{scenario, llm_mode, world, brains, offline_ready: cache files exist for S02/S23}`).
- UI `ui/src/demo/`: `DemoPanel` (step buttons with speaker and note, reset, log picker + replay, LLM mode badge, "recording: use OBS/Win+Alt+R" hint). Exports only; wired into the header at merge.
- `docs/demo/script.md`: the 5-minute script with exact clicks per step, fallbacks in order (cached-LLM live run → log replay → recorded video), how to record the fallback video (Windows Game Bar Win+Alt+R or OBS), the "do not claim" list from the team plan, and the pre-demo checklist (delete `data/trace.sqlite*` not needed after reset; Wi-Fi off test).
- Tests: `test_two_runs_give_same_decisions` (reset + S02 twice → identical sequence of (type, plan_id, option_id, chosen_option_id, decision_id) for decision topics), `test_reset_clears_trace_and_cards`, `test_replay_log_rejects_unknown_name`, `test_steps_without_fixture_are_disabled`, `test_cached_run_makes_no_network_calls` (S23 with `--llm=cache` and an httpx transport that fails on any request).
- Screen recording itself is manual (documented), not built.
