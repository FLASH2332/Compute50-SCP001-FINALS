"""Forecast benchmark: metrics, split, alignment on a tiny synthetic matrix (test fixture, not data)."""

from __future__ import annotations

import numpy as np

from bench import forecast_public as fp


def _synthetic(n_t: int = 400, n_s: int = 3):
    """Test fixture: speed = 10*sensor + time index, so any misalignment shows up exactly."""
    base = np.arange(n_t, dtype=np.float32)[:, None] + 10.0 * np.arange(1, n_s + 1)[None, :]
    start = np.datetime64("2012-03-01T00:00:00", "ns").astype(np.int64)  # a Thursday
    ts = start + np.arange(n_t, dtype=np.int64) * 300 * 1_000_000_000
    return base, ts


def test_masked_metrics_ignore_zero_targets():
    y = np.array([10.0, 0.0, 20.0, 0.0])
    pred = np.array([12.0, 99.0, 15.0, 50.0])  # errors at zero targets must not count
    mae, rmse, mape = fp.masked_metrics(y, pred)
    assert mae == (2 + 5) / 2
    assert np.isclose(rmse, np.sqrt((4 + 25) / 2))
    assert np.isclose(mape, (2 / 10 + 5 / 20) / 2 * 100)


def test_masked_metrics_all_missing_is_nan():
    assert np.isnan(fp.masked_metrics(np.zeros(3), np.ones(3))[0])


def test_split_boundaries_7_1_2():
    tr, va = fp.split_bounds(1000)
    assert (tr, va) == (700, 800)
    tr, va = fp.split_bounds(34272)  # METR-LA
    assert tr == 23990 and 34272 - va == 6854
    assert 0 < tr < va < 34272


def test_time_slots_weekday_and_hour():
    _, ts = _synthetic(300)
    slots, hours = fp.time_slots(ts)
    # 2012-03-01 is a Thursday = weekday 3 (Monday = 0)
    assert slots[0] == 3 * 288 and hours[0] == 0
    assert slots[12] == 3 * 288 + 12 and np.isclose(hours[12], 1.0)
    assert slots[288] == 4 * 288  # next day


def test_horizon_alignment_target_is_h_steps_ahead():
    v, ts = _synthetic()
    p = fp.prepare(v, ts)
    t = np.array([10, 20])
    s = np.array([0, 2])
    for h in fp.HORIZONS_STEPS:
        X, y = fp.make_xy(p, t, s, h)
        np.testing.assert_array_equal(y, v[t + h, s])
        np.testing.assert_array_equal(X[:, 0], v[t, s])  # current = persistence
        np.testing.assert_array_equal(X[:, 1], v[t - 1, s])
        np.testing.assert_array_equal(X[:, 2], v[t - 2, s])


def test_no_leakage_inputs_never_use_future():
    v, ts = _synthetic()
    h = 6
    p1 = fp.prepare(v, ts)
    v2 = v.copy()
    v2[101:] += 1000.0  # change everything after the origin
    p2 = fp.prepare(v2, ts)
    t, s = np.array([100]), np.array([1])
    X1, y1 = fp.make_xy(p1, t, s, h)
    X2, y2 = fp.make_xy(p2, t, s, h)
    assert y1[0] != y2[0]  # the target does change ...
    np.testing.assert_array_equal(X1[:, :3], X2[:, :3])  # ... the inputs at/before origin do not


def test_origins_stay_inside_their_split():
    n = 400
    tr_end, va_end = fp.split_bounds(n)
    for h in fp.HORIZONS_STEPS:
        for lo_s, hi_s in [(0, tr_end), (tr_end, va_end), (va_end, n)]:
            lo, hi = fp.origin_range(lo_s, hi_s, h)
            assert lo - 2 >= lo_s  # lags in split
            assert (hi - 1) + h <= hi_s - 1  # target in split


def test_historical_average_uses_train_only():
    v, ts = _synthetic(n_t=2016 * 2)  # two weeks
    p = fp.prepare(v, ts)
    v2 = v.copy()
    v2[p.train_end :] = 999.0  # test-period change must not move HA
    p2 = fp.prepare(v2, ts)
    np.testing.assert_array_equal(p.ha, p2.ha)


def test_forward_fill_is_causal_and_leaves_targets_raw():
    v = np.array([[0.0], [5.0], [0.0], [0.0], [7.0]], dtype=np.float32)
    f = fp.forward_fill(v, np.array([3.0], dtype=np.float32))
    np.testing.assert_array_equal(f[:, 0], [3, 5, 5, 5, 7])
    ts = np.arange(5, dtype=np.int64) * 300 * 1_000_000_000
    p = fp.prepare(v, ts)
    _, y = fp.make_xy(p, np.array([2]), np.array([0]), 1)
    assert y[0] == 0.0  # missing stays 0 so the metric masks it


def test_run_dataset_smoke_gbr_beats_persistence_on_seasonal_signal():
    rng = np.random.default_rng(0)
    n_t, n_s = 2016 * 3, 4
    _, ts = _synthetic(n_t, n_s)
    slot = (np.arange(n_t) % 288) / 288.0
    base = 50 + 15 * np.sin(2 * np.pi * slot)[:, None] + 5 * np.arange(n_s)[None, :]
    v = (base + rng.normal(0, 1.0, (n_t, n_s))).astype(np.float32)
    rows = fp.run_dataset("TEST-FIXTURE", v, ts, n_train=5000, n_val=2000)
    assert len(rows) == 3 * 3
    by = {(r["horizon_min"], r["model"]): r for r in rows}
    for hz in (15, 30, 60):
        assert by[(hz, "gbr")]["rmse"] < by[(hz, "persistence")]["rmse"]
        assert by[(hz, "gbr")]["n_train_rows"] <= 5000
