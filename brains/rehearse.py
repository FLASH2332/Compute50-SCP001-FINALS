"""B10: 30-episode seeded rehearsal producing the bandit learning curve."""

from __future__ import annotations

import json
import random
from pathlib import Path

from decision_contracts.messages import OptionScore, OutcomeMeasure, Provenance
from brains.bandit import ContextualBandit


def run_rehearsal(
    n_episodes: int = 30,
    seed: int = 42,
    out_path: str | Path | None = None,
) -> list[dict[str, object]]:
    """Run `n_episodes` seeded incidents and return learning curve points."""
    rng = random.Random(seed)
    bandit = ContextualBandit(seed=seed)
    ctx = ContextualBandit.context_key("crash", hour=9, is_rain=False)
    true_probs = {"arm_retime": 0.85, "arm_divert": 0.45}
    scored = [
        OptionScore(option_id="arm_retime", total=0.25),
        OptionScore(option_id="arm_divert", total=0.24),
    ]

    curve: list[dict[str, object]] = []
    wins = 0
    for ep in range(1, n_episodes + 1):
        chosen = bandit.select_among_near_best(ctx, scored)
        assert chosen is not None
        p = true_probs[chosen]
        verdict = "better" if rng.random() < p else "worse"
        if verdict == "better":
            wins += 1
        outcome = OutcomeMeasure(
            source="outcomes",
            ts_sim=float(ep * 300),
            ts_wall=float(ep),
            correlation_id=f"reh-{ep}",
            provenance=Provenance.SIM,
            decision_id=f"d-{ep}",
            verdict=verdict,  # type: ignore[arg-type]
        )
        bandit.update(ctx, chosen, outcome)
        curve.append(
            {
                "episode": ep,
                "chosen": chosen,
                "verdict": verdict,
                "cumulative_win_rate": round(wins / ep, 4),
            }
        )

    if out_path is not None:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(curve, indent=2), encoding="utf-8")

    return curve
