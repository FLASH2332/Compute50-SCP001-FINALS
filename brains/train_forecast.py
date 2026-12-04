"""B3: Train GBR forecaster and benchmark against persistence & historical average."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor


@dataclass(frozen=True)
class BaselineMetrics:
    mae: float
    rmse: float


@dataclass(frozen=True)
class ForecastBenchmarkReport:
    horizon_s: int
    gbr: BaselineMetrics
    persistence: BaselineMetrics
    historical_avg: BaselineMetrics
    selected_model_id: str  # "gbr", "persistence" or "historical_avg" (lowest held-out RMSE)


class HistoricalAverageModel:
    """Predicts the same-hour normal speed (feature column 6); used when it beats GBR."""

    def predict(self, X: np.ndarray) -> np.ndarray:
        return np.asarray(X, dtype=float)[:, 6]


def _metrics(y_true: np.ndarray, y_pred: np.ndarray) -> BaselineMetrics:
    err = y_true - y_pred
    return BaselineMetrics(
        mae=round(float(np.mean(np.abs(err))), 4),
        rmse=round(float(np.sqrt(np.mean(err**2))), 4),
    )


def train_and_benchmark(
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_test: np.ndarray,
    y_test: np.ndarray,
    horizon_s: int = 900,
    seed: int = 42,
) -> tuple[GradientBoostingRegressor | None, ForecastBenchmarkReport]:
    """Train GBR and compare MAE/RMSE vs persistence (col 0) and historical avg (col 6)."""
    gbr = GradientBoostingRegressor(
        n_estimators=60, max_depth=3, learning_rate=0.08, random_state=seed
    )
    gbr.fit(X_train, y_train)
    pred_gbr = gbr.predict(X_test)
    pred_pers = X_test[:, 0]
    pred_hist = X_test[:, 6]

    m_gbr = _metrics(y_test, pred_gbr)
    m_pers = _metrics(y_test, pred_pers)
    m_hist = _metrics(y_test, pred_hist)

    # Ship whichever is best on held-out data; persistence wins ties (simplest, plan B3).
    candidates = [("persistence", m_pers.rmse), ("gbr", m_gbr.rmse), ("historical_avg", m_hist.rmse)]
    selected = min(candidates, key=lambda c: c[1])[0]
    chosen_model: GradientBoostingRegressor | HistoricalAverageModel | None
    if selected == "gbr":
        chosen_model = gbr
    elif selected == "historical_avg":
        chosen_model = HistoricalAverageModel()
    else:
        chosen_model = None

    report = ForecastBenchmarkReport(
        horizon_s=horizon_s,
        gbr=m_gbr,
        persistence=m_pers,
        historical_avg=m_hist,
        selected_model_id=selected,
    )
    return chosen_model, report


# --- Training on Person A's recorded road.state (SIM data), same features as the pipeline ---


def neighbour_speed(
    segment_id: str, speeds: dict[str, float], upstream_map: dict[str, list[str]]
) -> float | None:
    """Mean speed of the upstream segments that have data; the segment's own speed otherwise.

    The pipeline and the training set both use this, so training and use match.
    """
    ups = [speeds[u] for u in upstream_map.get(segment_id, []) if u in speeds]
    if ups:
        return float(sum(ups) / len(ups))
    return speeds.get(segment_id)


def build_dataset(
    road_states: list,
    free_speed: dict[str, float],
    hist_avg,
    horizon_s: int,
    upstream_map: dict[str, list[str]] | None = None,
    step_s: float = 5.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """X (7 features, ForecastFeatures order), y (speed `horizon_s` later), t (origin ts_sim).

    `road_states` are contract RoadState messages in time order; `hist_avg(segment, hour)`
    returns the normal speed for that hour or None.
    """
    ups = upstream_map or {}
    by_ts: dict[float, dict[str, float]] = {}
    for rs in road_states:
        by_ts[round(rs.ts_sim, 3)] = {sid: st.speed_mps for sid, st in rs.segments.items()}
    times = sorted(by_ts)
    rows: list[list[float]] = []
    ys: list[float] = []
    ts: list[float] = []
    for i, t in enumerate(times):
        target = by_ts.get(round(t + horizon_s, 3))
        if target is None or i < 2:
            continue
        now, lag1, lag2 = by_ts[t], by_ts[times[i - 1]], by_ts[times[i - 2]]
        if abs((t - times[i - 2]) - 2 * step_s) > 1e-6:
            continue  # a gap in the recording: lags would be wrong
        hour = int(t % 86400 // 3600)
        for sid, v in now.items():
            if sid not in lag1 or sid not in lag2 or sid not in target:
                continue
            free = free_speed.get(sid, 13.9)
            normal = hist_avg(sid, hour)
            rows.append([
                v,
                lag1[sid],
                lag2[sid],
                neighbour_speed(sid, now, ups) or v,
                float(hour),
                0.0,  # rain: the recording has none
                normal if normal is not None else free * 0.8,
            ])
            ys.append(target[sid])
            ts.append(t)
    return np.array(rows, dtype=float), np.array(ys, dtype=float), np.array(ts, dtype=float)


def train_from_road_states(
    road_states: list,
    free_speed: dict[str, float],
    hist_avg,
    horizons: tuple[int, ...] = (300, 600, 900),
    upstream_map: dict[str, list[str]] | None = None,
    test_share: float = 0.3,
    min_rows: int = 200,
    seed: int = 42,
) -> dict[int, tuple[GradientBoostingRegressor | None, ForecastBenchmarkReport | None, str]]:
    """Per horizon: (model or None, report or None, note). Split by time: the last
    `test_share` of origins is held out, so the test is on the future, not shuffled rows.
    A horizon without enough data returns no model and says so."""
    results: dict[int, tuple[GradientBoostingRegressor | None, ForecastBenchmarkReport | None, str]] = {}
    for h in horizons:
        X, y, t = build_dataset(road_states, free_speed, hist_avg, h, upstream_map)
        if len(y) < min_rows:
            results[h] = (None, None, f"not enough data for {h} s ({len(y)} rows): persistence used")
            continue
        cut = np.quantile(t, 1.0 - test_share)
        train, test = t < cut, t >= cut
        if train.sum() < min_rows // 2 or test.sum() < 20:
            results[h] = (None, None, f"not enough data for a time split at {h} s: persistence used")
            continue
        model, report = train_and_benchmark(X[train], y[train], X[test], y[test], horizon_s=h, seed=seed)
        note = (
            f"{h} s: GBR RMSE {report.gbr.rmse} vs persistence {report.persistence.rmse} "
            f"vs historical {report.historical_avg.rmse} on {int(test.sum())} held-out rows "
            f"-> {report.selected_model_id} (SIM data)"
        )
        results[h] = (model, report, note)
    return results


def fit_forecaster_from_recording(
    forecaster,
    recording_path,
    net_info,
    profiles,
    upstream_map: dict[str, list[str]] | None = None,
    horizons: tuple[int, ...] = (300, 600, 900),
) -> dict[int, tuple[GradientBoostingRegressor | None, ForecastBenchmarkReport | None, str]]:
    """Train on a Person A road.state recording and install the models that beat persistence.

    Horizons where GBR does not beat persistence keep persistence (plan B3), and the note says so.
    """
    import gzip
    import json

    from brains.person_a_adapter import adapt_person_a_message
    from decision_contracts.messages import RoadState

    road_states = []
    with gzip.open(recording_path, "rt", encoding="utf-8") as f:
        for line in f:
            for msg in adapt_person_a_message(json.loads(line)):
                if isinstance(msg, RoadState):
                    road_states.append(msg)
    free = {s.segment_id: s.free_speed_mps for s in net_info.segments}

    def hist_avg(sid: str, hour: int) -> float | None:
        prof = profiles.get(sid, hour)
        return prof.mean_mps if prof else None

    results = train_from_road_states(road_states, free, hist_avg, horizons, upstream_map)
    for h, (model, report, _note) in results.items():
        if model is not None and report is not None:
            chosen = {"gbr": report.gbr, "historical_avg": report.historical_avg}[report.selected_model_id]
            forecaster.set_model(
                h, model, f"{report.selected_model_id}-sim-h{h}", residual_std=chosen.rmse
            )
        else:
            forecaster.set_model(h, None, "persistence")
    return results
