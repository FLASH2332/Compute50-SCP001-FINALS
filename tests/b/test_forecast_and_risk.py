"""Tests for B3 (Forecaster) and B4 (Safety-Risk Scorer)."""

from __future__ import annotations

import numpy as np

from brains.forecast import ForecastFeatures, SpeedForecaster
from brains.risk import RiskInputs, SafetyRiskScorer
from brains.train_forecast import train_and_benchmark


# --- B3: Forecaster ---


def test_missing_lags_fall_back_to_persistence() -> None:
    fc = SpeedForecaster()
    feat = ForecastFeatures(
        segment_id="seg-1",
        current_speed=8.5,
        lag1_speed=None,
        lag2_speed=None,
        neighbour_speed=9.0,
        hour=12,
        rain_mm_h=0.0,
        hist_avg_speed=11.0,
        free_speed_mps=13.9,
    )
    msg, _ = fc.predict(feat, 600, now_sim=100.0, correlation_id="c1")
    assert msg.model_id == "persistence"
    assert msg.speed == 8.5


def test_forecast_within_zero_and_free_flow() -> None:
    rng = np.random.default_rng(42)
    X = rng.uniform(0.0, 15.0, size=(80, 7))
    y = X[:, 0] * 0.8 + 1.0
    model, _ = train_and_benchmark(X[:60], y[:60], X[60:], y[60:], horizon_s=300)
    fc = SpeedForecaster()
    fc.set_model(300, model, "gbr")

    feat_low = ForecastFeatures("s1", 0.0, 0.0, 0.0, 0.0, 8, 20.0, 5.0, 13.9)
    feat_high = ForecastFeatures("s1", 13.9, 13.9, 13.9, 13.9, 8, 0.0, 13.9, 13.9)
    m1, _ = fc.predict(feat_low, 300, 10.0, "c1")
    m2, _ = fc.predict(feat_high, 300, 10.0, "c1")
    assert 0.0 <= m1.low <= m1.speed <= m1.high <= 13.9
    assert 0.0 <= m2.low <= m2.speed <= m2.high <= 13.9


def test_early_alert_only_when_two_consecutive_forecasts_cross() -> None:
    fc = SpeedForecaster(jam_speed_ratio=0.4)
    feat_jam = ForecastFeatures("s1", 3.0, None, None, None, 17, 0.0, 10.0, 13.9)
    feat_ok = ForecastFeatures("s1", 10.0, None, None, None, 17, 0.0, 10.0, 13.9)

    _, a1 = fc.predict(feat_jam, 600, 10.0, "c1")
    assert a1 is None  # first crossing alone does not alert

    _, a2 = fc.predict(feat_jam, 600, 70.0, "c1")
    assert a2 is not None and "s1" in a2.message

    _, a3 = fc.predict(feat_ok, 600, 130.0, "c1")
    assert a3 is None


def test_report_includes_both_baselines() -> None:
    rng = np.random.default_rng(7)
    X = rng.uniform(4.0, 13.0, size=(100, 7))
    y = 0.6 * X[:, 0] + 0.3 * X[:, 3] + 0.1 * X[:, 6]
    _, report = train_and_benchmark(X[:70], y[:70], X[70:], y[70:], horizon_s=900)
    assert report.persistence.mae >= 0.0
    assert report.persistence.rmse >= 0.0
    assert report.historical_avg.mae >= 0.0
    assert report.historical_avg.rmse >= 0.0
    assert report.selected_model_id in ("gbr", "persistence", "historical_avg")


# --- B4: Safety-Risk Scorer ---


def test_rain_raises_score() -> None:
    scorer = SafetyRiskScorer()
    dry = scorer.score(RiskInputs(segment_id="s1", rain_mm_h=0.0), 10.0, "c1")
    wet = scorer.score(RiskInputs(segment_id="s1", rain_mm_h=20.0), 20.0, "c1")
    assert wet.message.score > dry.message.score


def test_single_past_crash_does_not_make_black_spot() -> None:
    scorer = SafetyRiskScorer()
    ev = scorer.score(
        RiskInputs(segment_id="s1", past_crashes=1, exposure_years=0.5),
        10.0,
        "c1",
    )
    assert ev.message.factors["blackspot_eb"] < 0.05


def test_contributions_sum_to_score() -> None:
    scorer = SafetyRiskScorer()
    ev = scorer.score(
        RiskInputs(
            segment_id="s1",
            ttc_conflicts_per_min=3.0,
            speeding_share=0.5,
            rain_mm_h=12.0,
            in_school_window=True,
            is_school_zone=True,
            past_crashes=5,
            exposure_years=2.0,
            lit=False,
            is_night=True,
            has_pothole_or_waterlogging=True,
        ),
        10.0,
        "c1",
    )
    assert abs(sum(ev.message.factors.values()) - ev.message.score) < 1e-3


def test_school_factor_zero_outside_window() -> None:
    scorer = SafetyRiskScorer()
    ev = scorer.score(
        RiskInputs(segment_id="s1", in_school_window=False, is_school_zone=True),
        10.0,
        "c1",
    )
    assert ev.message.factors["school_window"] == 0.0


def test_alert_has_hysteresis() -> None:
    scorer = SafetyRiskScorer()
    # High risk >= 0.7 -> ON
    high = scorer.score(
        RiskInputs(
            segment_id="s1",
            ttc_conflicts_per_min=6.0,
            speeding_share=1.0,
            rain_mm_h=25.0,
            has_pothole_or_waterlogging=True,
        ),
        10.0,
        "c1",
    )
    assert high.message.score >= 0.7 and high.alert_active is True

    # Medium risk in [0.6, 0.7) -> stays ON due to hysteresis
    mid = scorer.score(
        RiskInputs(
            segment_id="s1",
            ttc_conflicts_per_min=6.0,
            speeding_share=1.0,
            rain_mm_h=12.5,
            has_pothole_or_waterlogging=True,
        ),
        20.0,
        "c1",
    )
    assert 0.6 <= mid.message.score < 0.7 and mid.alert_active is True

    # Low risk < 0.6 -> OFF
    low = scorer.score(RiskInputs(segment_id="s1", rain_mm_h=5.0), 30.0, "c1")
    assert low.message.score < 0.6 and low.alert_active is False
