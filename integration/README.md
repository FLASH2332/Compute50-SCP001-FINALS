# A, B and C together

```
uv sync --group vision
uv run python -m integration.run --scenario S05 --speed 1 --llm off
uv run pytest tests/integration
```

## For B and C

- B's `contracts/` is `decision_contracts/` here, its fixtures `fixtures/b/`. After merging a new
  B push, run `uv run python integration/rename_b.py` (import and path lines only).
- `contracts/topics.py` (C) has three more topics: `context.road`, `context.restriction`, `twin.kpi`.
- On the bus, action params have the world's form. The Guard only sees `integration/params.py` output.
- A phase delta applies to the first green of its group. One aimed elsewhere is blocked.
- Report severity low/medium/high is 0.3/0.6/0.9, and a plan about an unconfirmed incident gets
  confidence 0.5. Both are demo values.

## What does not work yet (seen on the real simulation, 4 December 2026)

| What | Seen | Where |
| --- | --- | --- |
| No crash is detected | S02, S29, S37, S38: no `event.incident` in 7 simulated minutes | On S02's road the profile is 8.1 ± 6.3 m/s, so a standing queue is only -1.3 deviations; the detector needs -2.5 (`data/profiles.csv.gz`, `brains/incident.py`) |
| Look-ahead is too slow | S05: both options timed out at 8 s, so do-nothing was chosen and no card appeared | `world/evaluator.py` with B's 600 s horizon and 8 s limit |
| Silk Board cannot be retimed | R01 blocks any retime: one of its greens is 5 s | `guard/rules.py` against the imported signal program |
| Revert | Nothing issues a revert command (S21, S22, S41) | B |
| Standing approvals | Not connected from the console to B's store | integration |

Found by reading the code, not by running it: the retime rate limit R15 never fires (nothing records
the last retime), the pipeline gives the signal agent no phase-to-approach map, and R05 has no
conflicting-movement data.

Approvals expire in simulated time: at `--speed 5` an operator has a fifth of the card's countdown.
The React console was not tried; only the API behind it.

The end-to-end test uses a stand-in look-ahead for the reason above.
