# bench

## Full-system benchmark (`run_system.py`)

```
uv run python -m bench.run_system --scenarios S02 S05 --seeds 1 2 3 --workers 2
uv run pytest tests/bench -m "not slow"     # maths and noise rule
uv run pytest tests/bench -m slow           # one 150 s real run (S02, system_no_llm)
```

Options: `--scenarios --seeds --seconds --warmup --workers --policies --controllers --llm`. Defaults match
`world/benchmark.py` (900 s window after 120 s warm-up), seeds 1 2 3. Output: `data/results/system_benchmark.md`
and `.csv` (one row per run). All numbers SIM.

Rows: `fixed_time`, `actuated`, `max_pressure` (A's `run_one`), `system` (LLM per `--llm` or config) and
`system_no_llm`. System rows run once per approval policy:

- `approve_after_s`: a simulated operator approves every pending card 20 simulated seconds after it appears.
- `timeouts_only`: nobody clicks; cards expire.

## How the system runs here

`integration.run.System` with `paced=False`, no twin, no UI. Approval deadlines (desk and B's timeout check)
use simulated time instead of wall time, otherwise an unpaced run would never reach them. The world waits
(up to 5 s wall per step) when it is more than 15 simulated seconds ahead of the decision side.

## Reading the results

- A difference from `fixed_time` smaller than the largest of both standard deviations over seeds and 4 % of the
  fixed-time mean (assumed noise floor, from the design) is printed "no difference".
- The look-ahead keeps its 30 s wall-clock limit. In an unpaced run the world keeps going while it computes, so
  the simulated time a decision takes depends on the machine and on `--workers`. Use few workers (default 2) and
  compare only runs from the same machine; the header records commit, machine and LLM mode.
- Baseline rows have no sensors (as in A's benchmark); system rows have them, and sensor-fault events run.
- Scenario events the injector cannot apply yet (unknown types) are dropped from system runs and counted in
  `skipped_events`; the baselines would fail on them and that run is reported on stderr and left out.
- `time_to_detect_s` is the first `event.incident` on the event's segment minus the event time; a run with no
  detection leaves it empty (see `detected`). `false_incidents` counts incident ids on segments with no injected
  event.
