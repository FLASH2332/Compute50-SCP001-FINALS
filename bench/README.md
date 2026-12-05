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


## Local LLM comparison

`bench/llm_compare.py` compares the keyword rules with local models served by Ollama (OpenAI-compatible API) on two suites:
labelled citizen reports (`bench/llm_cases/reports.jsonl`: 76 cases, English/Hindi/Kannada/Tamil mixes, 14 prompt-injection
attempts; SYNTHETIC) and the recorded fixtures S02, S05, S07, S14, S17, S19, S23 replayed through the real Coordinator
(`bench/llm_cases/situations.json`; SIM; the preferred option is the one the recorded decision picked).
Settings (candidates, temperature 0, seed, JSON-schema output, raised deadline) are in `config/app.yaml` under `bench_llm`.
Target machine: 8 GB VRAM, 16 GB RAM, so 8B models at 4-bit and a 3B as the low-end option.

Try the harness without a GPU (fake models, deterministic):

```
uv run python -m bench.llm_compare --stub --out /tmp/llm_stub
```

On the GPU machine:

```
ollama pull qwen3:8b-q4_K_M
ollama pull llama3.1:8b-instruct-q4_K_M
ollama pull qwen2.5:3b-instruct-q4_K_M
ollama list                                   # tags must match bench_llm.candidates in config/app.yaml
OLLAMA_CONTEXT_LENGTH=8192 ollama serve       # the combined cases are long; the default context may truncate them
uv run python -m bench.llm_compare            # all candidates, GPU and RAM detected via nvidia-smi
uv run python -m bench.llm_compare --models qwen3:8b-q4_K_M --base-url http://localhost:11434/v1
```

Notes:
- Detection needs `nvidia-smi`; otherwise pass `--gpu "name" --vram-gb 8 --ram-gb 16`. For a CPU-only run use `--gpu none --vram-gb 0`.
- `--limit 20` runs only the first 20 report cases (quick check). The first call of each model includes loading time; run twice if p95 matters.
- Output: `data/results/llm_compare.md` and `.csv`. Each row has model, quantisation, backend, GPU, CPU, VRAM, RAM. New rows
  are merged into the existing files per machine; the report has one table per machine, never mixed.
- Rows with backend `stub` come from the fake models and prove nothing about real ones; delete them (and their md section) before sharing.
- Qwen3 runs with thinking off (`reasoning_effort: none`). If your Ollama is older and ignores it, p50 will be high and JSON may break.
- To use Ollama in the live system, uncomment the `ollama` entry under `llm.providers` in `config/app.yaml` (`keyless: true` needs no key).
- A model that is not pulled returns HTTP 404 on every call: JSON valid shows 0% and the run prints a warning.

## Public forecasting benchmark (`forecast_public.py`)

```
uv run python -m bench.fetch_forecast_data   # METR-LA, PEMS-BAY into bench/data/ (gitignored)
uv run python -m bench.forecast_public       # writes data/results/forecast_public.md and .csv
```

Sources, licences and checksums: `bench/data/SOURCES.md`.
