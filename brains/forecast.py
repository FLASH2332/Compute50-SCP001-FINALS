"""B3: Speed forecaster (GBR with persistence fallback & 2-step early jam alert)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor

from decision_contracts.messages import PredictForecast, Provenance


@dataclass(frozen=True)
class ForecastFeatures:
    segment_id: str
    current_speed: float | None
    lag1_speed: float | None
    lag2_speed: float | None
    neighbour_speed: float | None
    hour: int
    rain_mm_h: float
    hist_avg_speed: float
    free_speed_mps: float


@dataclass(frozen=True)
class JamAlert:
    segment_id: str
    horizon_s: int
    predicted_speed: float
    message: str


class SpeedForecaster:
    """Predicts segment speeds at 300/600/900s with persistence fallback."""

    def __init__(
        self,
        jam_speed_ratio: float = 0.4,
        band_half_width_mps: float = 1.5,
    ) -> None:
        self.jam_speed_ratio = jam_speed_ratio
        self.band_half_width_mps = band_half_width_mps
        self._models: dict[int, GradientBoostingRegressor] = {}
        self._model_ids: dict[int, str] = {}
        self._residual_std: dict[int, float] = {}
        # Track consecutive jam crossings per (segment_id, horizon_s)
        self._jam_streak: dict[tuple[str, int], int] = {}

    def set_model(
        self,
        horizon_s: int,
        model: GradientBoostingRegressor | None,
        model_id: str,
        residual_std: float = 1.5,
    ) -> None:
        if model is not None:
            self._models[horizon_s] = model
        else:
            self._models.pop(horizon_s, None)
        self._model_ids[horizon_s] = model_id
        self._residual_std[horizon_s] = max(0.5, residual_std)

    def predict(
        self,
        feat: ForecastFeatures,
        horizon_s: Literal[300, 600, 900],
        now_sim: float,
        correlation_id: str,
    ) -> tuple[PredictForecast, JamAlert | None]:
        """Forecast and update the 2-consecutive-crossings jam alert for this horizon."""
        msg = self.predict_only(feat, horizon_s, now_sim, correlation_id)
        free = max(1.0, feat.free_speed_mps)
        pred = msg.speed

        # Two consecutive forecasts crossing below jam threshold -> early alert
        key = (feat.segment_id, int(horizon_s))
        if pred < self.jam_speed_ratio * free:
            self._jam_streak[key] = self._jam_streak.get(key, 0) + 1
        else:
            self._jam_streak[key] = 0

        alert: JamAlert | None = None
        if self._jam_streak[key] >= 2:
            mins = int(horizon_s // 60)
            alert = JamAlert(
                segment_id=feat.segment_id,
                horizon_s=int(horizon_s),
                predicted_speed=round(pred, 2),
                message=f"{feat.segment_id} will jam in about {mins} min",
            )

        return msg, alert

    def predict_only(
        self,
        feat: ForecastFeatures,
        horizon_s: Literal[300, 600, 900],
        now_sim: float,
        correlation_id: str,
    ) -> PredictForecast:
        """Forecast without touching the jam-alert streak."""
        free = max(1.0, feat.free_speed_mps)
        # Missing lags fall back to persistence
        has_all_lags = (
            feat.current_speed is not None
            and feat.lag1_speed is not None
            and feat.lag2_speed is not None
            and feat.neighbour_speed is not None
        )
        model = self._models.get(horizon_s)

        if not has_all_lags or model is None:
            raw = (
                feat.current_speed
                if feat.current_speed is not None
                else feat.hist_avg_speed
            )
            model_id = "persistence"
            half_band = self.band_half_width_mps
        else:
            x = np.array(
                [
                    [
                        feat.current_speed,
                        feat.lag1_speed,
                        feat.lag2_speed,
                        feat.neighbour_speed,
                        float(feat.hour),
                        feat.rain_mm_h,
                        feat.hist_avg_speed,
                    ]
                ],
                dtype=float,
            )
            raw = float(model.predict(x)[0])
            model_id = self._model_ids.get(horizon_s, "gbr")
            half_band = self._residual_std.get(horizon_s, self.band_half_width_mps)

        pred = max(0.0, min(free, raw))
        low = max(0.0, pred - half_band)
        high = min(free, pred + half_band)

        msg = PredictForecast(
            msg_id=str(uuid4()),
            source="forecast",
            ts_sim=now_sim,
            ts_wall=time.time(),
            correlation_id=correlation_id,
            provenance=Provenance.SIM,
            segment_id=feat.segment_id,
            horizon_s=horizon_s,
            speed=round(pred, 3),
            low=round(low, 3),
            high=round(high, 3),
            model_id=model_id,
        )
        return msg
