"""Forecasting benchmark on public freeway data (METR-LA, PEMS-BAY), literature protocol.

B's forecaster (gradient boosting, same hyper-parameters and 7-column feature order as
`brains/train_forecast.py`) against persistence and historical average (by time of week).
Run: uv run python -m bench.fetch_forecast_data && uv run python -m bench.forecast_public

Protocol (DCRNN, Li et al. 2018): chronological 7:1:2 split, 5-min steps, horizons 15/30/60 min
(3/6/12 steps), MAE / RMSE / MAPE where targets equal to 0 (missing) are ignored.
Data are REAL (public loop detectors); every number computed here is computed by us.
"""

from __future__ import annotations

import argparse
import csv
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor

from brains.train_forecast import HistoricalAverageModel

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(__file__).parent / "data"
RESULTS_DIR = ROOT / "data" / "results"

STEP_MIN = 5
HORIZONS_STEPS = (3, 6, 12)  # 15, 30, 60 min
SLOTS_PER_DAY = 288
SLOTS_PER_WEEK = 7 * SLOTS_PER_DAY
SEED = 42
N_TRAIN_ROWS = 300_000  # (origin, sensor) rows per horizon, drawn at random from the train period
N_VAL_ROWS = 100_000
# Same as brains.train_forecast.train_and_benchmark
GBR_PARAMS = dict(n_estimators=60, max_depth=3, learning_rate=0.08)

DATASETS = {
    "METR-LA": ("metr-la.h5", "mph"),
    "PEMS-BAY": ("pems-bay.h5", "mph"),
}

# Published numbers: Y. Li et al., DCRNN, ICLR 2018 (arXiv:1707.01926v3), Table 1.
# (MAE, RMSE, MAPE %) per horizon in minutes. HA does not depend on the horizon.
PUBLISHED = {
    "METR-LA": {
        "HA": {15: (4.16, 7.80, 13.0), 30: (4.16, 7.80, 13.0), 60: (4.16, 7.80, 13.0)},
        "ARIMA (Kalman)": {15: (3.99, 8.21, 9.6), 30: (5.15, 10.45, 12.7), 60: (6.90, 13.23, 17.4)},
        "DCRNN": {15: (2.77, 5.38, 7.3), 30: (3.15, 6.45, 8.8), 60: (3.60, 7.59, 10.5)},
    },
    "PEMS-BAY": {
        "HA": {15: (2.88, 5.59, 6.8), 30: (2.88, 5.59, 6.8), 60: (2.88, 5.59, 6.8)},
        "ARIMA (Kalman)": {15: (1.62, 3.30, 3.5), 30: (2.33, 4.76, 5.4), 60: (3.38, 6.50, 8.3)},
        "DCRNN": {15: (1.38, 2.95, 2.9), 30: (1.74, 3.97, 3.9), 60: (2.07, 4.74, 4.9)},
    },
}


# --- data ---


def load_h5(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Speed matrix (time x sensor, float32) and timestamps (ns since epoch) from a DCRNN .h5."""
    import h5py

    with h5py.File(path, "r") as f:
        grp = f[next(iter(f.keys()))]  # 'df' (METR-LA) or 'speed' (PEMS-BAY)
        values = np.asarray(grp["block0_values"], dtype=np.float32)
        ts = np.asarray(grp["axis1"], dtype=np.int64)
    return values, ts


def split_bounds(n: int) -> tuple[int, int]:
    """(train_end, val_end): train = [0, train_end), val = [train_end, val_end), test = rest.

    7:1:2 in time order, as in the DCRNN data script (test = round(0.2 n), train = round(0.7 n)).
    """
    n_test = round(n * 0.2)
    n_train = round(n * 0.7)
    return n_train, n - n_test


def time_slots(ts_ns: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(slot of week 0..2015 with Monday 00:00 = 0, hour of day as float)."""
    sec = ts_ns // 1_000_000_000
    day = sec // 86400
    weekday = (day + 3) % 7  # 1970-01-01 was a Thursday
    sod = sec % 86400
    slot = weekday * SLOTS_PER_DAY + sod // (STEP_MIN * 60)
    return slot.astype(np.int64), (sod / 3600.0).astype(np.float32)


# --- metrics ---


def masked_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> tuple[float, float, float]:
    """MAE, RMSE, MAPE (%) over entries whose target is not 0 and not NaN (0 = missing)."""
    y_true = np.asarray(y_true, dtype=np.float64)
    y_pred = np.asarray(y_pred, dtype=np.float64)
    m = (y_true != 0) & ~np.isnan(y_true)
    if not m.any():
        return float("nan"), float("nan"), float("nan")
    err = y_pred[m] - y_true[m]
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err**2)))
    mape = float(np.mean(np.abs(err) / np.abs(y_true[m])) * 100.0)
    return mae, rmse, mape


# --- features ---


def forward_fill(values: np.ndarray, fallback: np.ndarray) -> np.ndarray:
    """Replace 0 (missing) by the last non-zero value of the same sensor (causal); leading
    gaps get `fallback[sensor]`. Used for model inputs only; targets keep their zeros."""
    v = values.astype(np.float32, copy=True)
    v[v == 0] = np.nan
    t_idx = np.where(~np.isnan(v), np.arange(v.shape[0])[:, None], -1)
    t_idx = np.maximum.accumulate(t_idx, axis=0)
    out = np.take_along_axis(v, np.maximum(t_idx, 0), axis=0)
    out[t_idx < 0] = np.broadcast_to(fallback, v.shape)[t_idx < 0]
    return out


def historical_average(values: np.ndarray, slots: np.ndarray, train_end: int) -> np.ndarray:
    """Mean non-zero speed per (slot of week, sensor) over the TRAIN period only.
    A slot without data uses the sensor's train mean. Shape (SLOTS_PER_WEEK, sensors)."""
    tr = values[:train_end].astype(np.float64)
    s = slots[:train_end]
    ok = tr > 0
    sums = np.zeros((SLOTS_PER_WEEK, tr.shape[1]))
    cnt = np.zeros((SLOTS_PER_WEEK, tr.shape[1]))
    np.add.at(sums, s, np.where(ok, tr, 0.0))
    np.add.at(cnt, s, ok.astype(np.float64))
    sensor_mean = np.where(ok.sum(0) > 0, (np.where(ok, tr, 0.0)).sum(0) / np.maximum(ok.sum(0), 1), 0.0)
    ha = np.where(cnt > 0, sums / np.maximum(cnt, 1), sensor_mean[None, :])
    return ha.astype(np.float32)


@dataclass
class Prepared:
    values: np.ndarray  # raw, 0 = missing
    filled: np.ndarray  # forward-filled inputs
    netmean: np.ndarray  # mean of `filled` over sensors, per time step
    ha: np.ndarray  # (slots of week, sensors), train only
    slots: np.ndarray
    hours: np.ndarray
    train_end: int
    val_end: int


def prepare(values: np.ndarray, ts_ns: np.ndarray) -> Prepared:
    train_end, val_end = split_bounds(len(values))
    slots, hours = time_slots(ts_ns)
    ha = historical_average(values, slots, train_end)
    sensor_mean = ha.mean(0)
    filled = forward_fill(values, sensor_mean)
    return Prepared(values, filled, filled.mean(1), ha, slots, hours, train_end, val_end)


def origin_range(start: int, end: int, h: int) -> tuple[int, int]:
    """First and last+1 origin t inside [start, end): lags t-2.. and target t+h stay in the split."""
    return start + 2, end - h


def make_xy(p: Prepared, t: np.ndarray, s: np.ndarray, h: int) -> tuple[np.ndarray, np.ndarray]:
    """Features (7 columns, order of brains.forecast.ForecastFeatures) and target for rows (t, s).

    cols: current, lag1, lag2, network-mean speed at t (stands in for the upstream-neighbour
    speed, no graph is used), hour of day, rain (0: none in the data), historical average for
    the TARGET time slot (calendar is known ahead). Sensor id is NOT a feature (pooled model).
    """
    cur = p.filled[t, s]
    X = np.column_stack(
        [
            cur,
            p.filled[t - 1, s],
            p.filled[t - 2, s],
            p.netmean[t],
            p.hours[t],
            np.zeros(len(t), dtype=np.float32),
            p.ha[p.slots[t + h], s],
        ]
    ).astype(np.float32)
    return X, p.values[t + h, s]


def sample_rows(
    p: Prepared, lo: int, hi: int, h: int, n: int, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """n random (origin, sensor) rows with origin in [lo, hi) and a non-missing target."""
    n_sens = p.values.shape[1]
    total = (hi - lo) * n_sens
    flat = rng.choice(total, size=min(total, int(n * 1.3) + 100), replace=False)
    t = lo + flat // n_sens
    s = flat % n_sens
    keep = p.values[t + h, s] > 0
    t, s = t[keep][:n], s[keep][:n]
    return t, s


def predict_chunked(model, X: np.ndarray, chunk: int = 400_000) -> np.ndarray:
    return np.concatenate([model.predict(X[i : i + chunk]) for i in range(0, len(X), chunk)])


# --- benchmark ---


def run_dataset(name: str, values: np.ndarray, ts_ns: np.ndarray, seed: int = SEED,
                n_train: int = N_TRAIN_ROWS, n_val: int = N_VAL_ROWS) -> list[dict]:
    """Rows of results for one network, one per (horizon, model)."""
    p = prepare(values, ts_ns)
    n_sens = values.shape[1]
    rows: list[dict] = []
    for steps in HORIZONS_STEPS:
        t0 = time.time()
        minutes = steps * STEP_MIN
        rng = np.random.default_rng(seed + steps)
        tr_t, tr_s = sample_rows(p, *origin_range(0, p.train_end, steps), steps, n_train, rng)
        va_t, va_s = sample_rows(p, *origin_range(p.train_end, p.val_end, steps), steps, n_val, rng)
        X_tr, y_tr = make_xy(p, tr_t, tr_s, steps)
        X_va, y_va = make_xy(p, va_t, va_s, steps)
        gbr = GradientBoostingRegressor(random_state=seed, **GBR_PARAMS).fit(X_tr, y_tr)
        fit_s = time.time() - t0

        # selection on validation (same rule as B: lowest RMSE), reported next to test numbers
        val_rmse = {
            "persistence": masked_metrics(y_va, X_va[:, 0])[1],
            "historical_avg": masked_metrics(y_va, HistoricalAverageModel().predict(X_va))[1],
            "gbr": masked_metrics(y_va, gbr.predict(X_va))[1],
        }
        selected = min(val_rmse, key=val_rmse.get)

        # test: every (origin, sensor); targets of 0 are masked inside masked_metrics
        lo, hi = origin_range(p.val_end, len(values), steps)
        t_all = np.repeat(np.arange(lo, hi), n_sens)
        s_all = np.tile(np.arange(n_sens), hi - lo)
        X_te, y_te = make_xy(p, t_all, s_all, steps)
        preds = {
            "persistence": X_te[:, 0],
            "historical_avg": HistoricalAverageModel().predict(X_te),
            "gbr": predict_chunked(gbr, X_te),
        }
        n_valid = int((y_te > 0).sum())
        for model, pred in preds.items():
            mae, rmse, mape = masked_metrics(y_te, pred)
            rows.append(dict(
                dataset=name, horizon_min=minutes, model=model, mae=mae, rmse=rmse, mape=mape,
                n_test_targets=n_valid, n_train_rows=len(y_tr), fit_s=round(fit_s, 1),
                selected_on_val=(model == selected), source="computed by us (REAL data)",
            ))
        print(f"{name} {minutes} min: fit {fit_s:.0f} s, total {time.time() - t0:.0f} s, "
              f"selected on val: {selected}", flush=True)
    return rows


def published_rows() -> list[dict]:
    rows = []
    for ds, models in PUBLISHED.items():
        for model, by_h in models.items():
            for minutes, (mae, rmse, mape) in by_h.items():
                rows.append(dict(
                    dataset=ds, horizon_min=minutes, model=model, mae=mae, rmse=rmse, mape=mape,
                    n_test_targets="", n_train_rows="", fit_s="", selected_on_val="",
                    source="published: Li et al. 2018 (DCRNN) Table 1",
                ))
    return rows


# --- Silk Board SIM numbers B logs at start-up ---


def silkboard_sim_notes() -> list[str]:
    """The notes `DecisionPipeline.train_forecaster` returns (integration/run.py logs them at
    start-up) for the recorded Silk Board AM peak. SIM data."""
    from brains.person_a_adapter import load_person_a_net_info
    from brains.pipeline import DecisionPipeline
    from brains.silkboard_graph import load_silkboard_graph
    from decision_contracts.fakes import FakeEvaluator

    rec = ROOT / "data" / "recordings" / "am_peak_seed1.jsonl.gz"
    net = ROOT / "data" / "recordings" / "net_info.json.gz"
    if not rec.exists() or not net.exists():
        return ["recording missing: data/recordings/am_peak_seed1.jsonl.gz"]
    pipe = DecisionPipeline(evaluator=FakeEvaluator(), load_person_a_profiles=True)
    pipe.upstream_map = load_silkboard_graph().upstream_map
    results = pipe.train_forecaster(rec, load_person_a_net_info(net))
    return [note for _, _, note in results.values()]


# --- output ---

CSV_FIELDS = ["dataset", "horizon_min", "model", "mae", "rmse", "mape", "n_test_targets",
              "n_train_rows", "fit_s", "selected_on_val", "source"]


def write_csv(rows: list[dict], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: (round(r[k], 4) if isinstance(r[k], float) else r[k]) for k in CSV_FIELDS})


def render_markdown(rows: list[dict], sb_notes: list[str] | None, meta: dict[str, str]) -> str:
    out = [
        "# Forecasting benchmark on public freeway data",
        "",
        "Data: REAL (METR-LA, PEMS-BAY loop-detector speeds, mph). Rows tagged `ours` are computed by us "
        "with `bench/forecast_public.py`; rows tagged `published` are copied from the DCRNN paper.",
        "",
        "**Our model is not tuned for freeways.** It is the gradient-boosting forecaster built for the Silk Board "
        "corridor (60 trees, depth 3, 7 features), with no road graph and no hyper-parameter search. "
        "The published DCRNN is a graph neural network trained on these datasets. Do not read this table as a "
        "claim that our model competes with it; it shows how our forecaster behaves on data others use, "
        "and that on MAE and RMSE it is better than persistence and historical average at every horizon (MAPE is not always better: persistence is ahead at 15 min).",
        "",
        "## Protocol",
        "",
        "- Chronological split 7:1:2 (train / validation / test) over the time axis; 5-min steps; "
        "horizons 15 / 30 / 60 min (3 / 6 / 12 steps ahead of the last observed step).",
        "- Metrics: MAE, RMSE, MAPE (%) over test targets that are not 0 (0 means missing); all sensors, all test origins.",
        "- Persistence: the last observed value (a missing input is replaced by the sensor's last valid value). "
        "Historical average: mean valid speed per sensor and 5-min slot of the week, from the train period only.",
        "- Ours (gradient boosting): `GradientBoostingRegressor(n_estimators=60, max_depth=3, learning_rate=0.08)`, "
        "same as `brains/train_forecast.py`, one model per horizon, all sensors pooled. "
        "The sensor id is not a feature. Features, in the order of `ForecastFeatures`: current speed, lag 1, lag 2, "
        "network-mean speed (replaces the upstream-neighbour speed; no graph used), hour of day, rain (always 0), "
        "historical average for the target time slot.",
        f"- Training rows: {meta['n_train']:,} random (origin, sensor) rows per horizon from the train period "
        f"(numpy seed {SEED} + steps), rows with a missing target dropped. Validation: {meta['n_val']:,} rows, "
        "used only to pick the best of the three models by RMSE (column `selected on val`, same rule as B's trainer). "
        "Test: all rows, no subsampling.",
        f"- Run time: {meta['runtime']}.",
        "",
        "Differences from the paper's setup: DCRNN uses 12 input steps and a sequence model; we use 3. "
        "The split is the same 7:1:2 in time order. Data files are a Hugging Face mirror of the DCRNN release "
        "(see `bench/data/SOURCES.md`).",
        "",
    ]
    for ds in DATASETS:
        out += [f"## {ds}", "", "| horizon | model | MAE | RMSE | MAPE % | source | selected on val |",
                "| --- | --- | --- | --- | --- | --- | --- |"]
        for hz in (15, 30, 60):
            sel = [r for r in rows if r["dataset"] == ds and r["horizon_min"] == hz]
            order = {"persistence": 0, "historical_avg": 1, "gbr": 2, "HA": 3, "ARIMA (Kalman)": 4, "DCRNN": 5}
            for r in sorted(sel, key=lambda r: order.get(r["model"], 9)):
                ours = r["source"].startswith("computed")
                name = {"gbr": "gradient boosting (ours)", "persistence": "persistence (ours)",
                        "historical_avg": "historical average (ours)"}.get(r["model"], r["model"])
                tag = "ours, REAL data" if ours else "published, Li et al. 2018"
                mark = "yes" if r["selected_on_val"] is True else ""
                out.append(f"| {hz} min | {name} | {r['mae']:.2f} | {r['rmse']:.2f} | {r['mape']:.1f} | {tag} | {mark} |")
        out.append("")
    if sb_notes:
        out += ["## Silk Board (SIM)", "",
                "Source: `DecisionPipeline.train_forecaster` on `data/recordings/am_peak_seed1.jsonl.gz` "
                "(simulated AM peak, SUMO; this is what `integration/run.py` logs at start-up). "
                "Speeds in m/s, RMSE on the last 30 % of simulated time (SIM data, not real traffic).", ""]
        out += [f"- {n}" for n in sb_notes]
        out.append("")
    out += ["## Citation", "",
            "Y. Li, R. Yu, C. Shahabi, Y. Liu, Diffusion Convolutional Recurrent Neural Network: Data-Driven "
            "Traffic Forecasting, ICLR 2018, arXiv:1707.01926 (v3), Table 1. Published HA, ARIMA (Kalman) and DCRNN "
            "numbers are theirs, on their own split and windows; the paper calls DCRNN's 60-min column \"1 hour\".", ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR)
    ap.add_argument("--out-dir", type=Path, default=RESULTS_DIR)
    ap.add_argument("--n-train", type=int, default=N_TRAIN_ROWS)
    ap.add_argument("--n-val", type=int, default=N_VAL_ROWS)
    ap.add_argument("--no-silkboard", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    ours: list[dict] = []
    for name, (fname, _unit) in DATASETS.items():
        path = args.data_dir / fname
        if not path.exists():
            print(f"{name}: {path} missing, run bench.fetch_forecast_data first")
            continue
        values, ts = load_h5(path)
        ours += run_dataset(name, values, ts, n_train=args.n_train, n_val=args.n_val)
    if not ours:
        raise SystemExit("no data files found")
    sb = None if args.no_silkboard else silkboard_sim_notes()
    rows = ours + published_rows()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(rows, args.out_dir / "forecast_public.csv")
    meta = {"n_train": args.n_train, "n_val": args.n_val,
            "runtime": f"{(time.time() - t0) / 60:.1f} min on {__import__('os').cpu_count()} CPUs"}
    (args.out_dir / "forecast_public.md").write_text(render_markdown(rows, sb, meta), encoding="utf-8")
    print("wrote", args.out_dir / "forecast_public.md")


if __name__ == "__main__":
    main()
