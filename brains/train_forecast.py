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
    selected_model_id: str  # "gbr" or "persistence"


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

    if m_gbr.rmse < m_pers.rmse:
        selected = "gbr"
        chosen_model: GradientBoostingRegressor | None = gbr
    else:
        selected = "persistence"
        chosen_model = None

    report = ForecastBenchmarkReport(
        horizon_s=horizon_s,
        gbr=m_gbr,
        persistence=m_pers,
        historical_avg=m_hist,
        selected_model_id=selected,
    )
    return chosen_model, report
