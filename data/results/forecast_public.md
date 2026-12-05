# Forecasting benchmark on public freeway data

Data: REAL (METR-LA, PEMS-BAY loop-detector speeds, mph). Rows tagged `ours` are computed by us with `bench/forecast_public.py`; rows tagged `published` are copied from the DCRNN paper.

**Our model is not tuned for freeways.** It is the gradient-boosting forecaster built for the Silk Board corridor (60 trees, depth 3, 7 features), with no road graph and no hyper-parameter search. The published DCRNN is a graph neural network trained on these datasets. Do not read this table as a claim that our model competes with it; it shows how our forecaster behaves on data others use, and that on MAE and RMSE it is better than persistence and historical average at every horizon (MAPE is not always better: persistence is ahead at 15 min).

## Protocol

- Chronological split 7:1:2 (train / validation / test) over the time axis; 5-min steps; horizons 15 / 30 / 60 min (3 / 6 / 12 steps ahead of the last observed step).
- Metrics: MAE, RMSE, MAPE (%) over test targets that are not 0 (0 means missing); all sensors, all test origins.
- Persistence: the last observed value (a missing input is replaced by the sensor's last valid value). Historical average: mean valid speed per sensor and 5-min slot of the week, from the train period only.
- Ours (gradient boosting): `GradientBoostingRegressor(n_estimators=60, max_depth=3, learning_rate=0.08)`, same as `brains/train_forecast.py`, one model per horizon, all sensors pooled. The sensor id is not a feature. Features, in the order of `ForecastFeatures`: current speed, lag 1, lag 2, network-mean speed (replaces the upstream-neighbour speed; no graph used), hour of day, rain (always 0), historical average for the target time slot.
- Training rows: 300,000 random (origin, sensor) rows per horizon from the train period (numpy seed 42 + steps), rows with a missing target dropped. Validation: 100,000 rows, used only to pick the best of the three models by RMSE (column `selected on val`, same rule as B's trainer). Test: all rows, no subsampling.
- Run time: 2.4 min on 4 CPUs.

Differences from the paper's setup: DCRNN uses 12 input steps and a sequence model; we use 3. The split is the same 7:1:2 in time order. Data files are a Hugging Face mirror of the DCRNN release (see `bench/data/SOURCES.md`).

## METR-LA

| horizon | model | MAE | RMSE | MAPE % | source | selected on val |
| --- | --- | --- | --- | --- | --- | --- |
| 15 min | persistence (ours) | 3.50 | 6.42 | 8.6 | ours, REAL data |  |
| 15 min | historical average (ours) | 4.19 | 7.85 | 13.0 | ours, REAL data |  |
| 15 min | gradient boosting (ours) | 3.20 | 5.73 | 8.9 | ours, REAL data | yes |
| 15 min | HA | 4.16 | 7.80 | 13.0 | published, Li et al. 2018 |  |
| 15 min | ARIMA (Kalman) | 3.99 | 8.21 | 9.6 | published, Li et al. 2018 |  |
| 15 min | DCRNN | 2.77 | 5.38 | 7.3 | published, Li et al. 2018 |  |
| 30 min | persistence (ours) | 4.21 | 8.05 | 10.9 | ours, REAL data |  |
| 30 min | historical average (ours) | 4.19 | 7.85 | 13.0 | ours, REAL data |  |
| 30 min | gradient boosting (ours) | 3.66 | 6.67 | 10.7 | ours, REAL data | yes |
| 30 min | HA | 4.16 | 7.80 | 13.0 | published, Li et al. 2018 |  |
| 30 min | ARIMA (Kalman) | 5.15 | 10.45 | 12.7 | published, Li et al. 2018 |  |
| 30 min | DCRNN | 3.15 | 6.45 | 8.8 | published, Li et al. 2018 |  |
| 60 min | persistence (ours) | 5.38 | 10.35 | 14.5 | ours, REAL data |  |
| 60 min | historical average (ours) | 4.19 | 7.86 | 13.0 | ours, REAL data |  |
| 60 min | gradient boosting (ours) | 4.00 | 7.41 | 12.1 | ours, REAL data | yes |
| 60 min | HA | 4.16 | 7.80 | 13.0 | published, Li et al. 2018 |  |
| 60 min | ARIMA (Kalman) | 6.90 | 13.23 | 17.4 | published, Li et al. 2018 |  |
| 60 min | DCRNN | 3.60 | 7.59 | 10.5 | published, Li et al. 2018 |  |

## PEMS-BAY

| horizon | model | MAE | RMSE | MAPE % | source | selected on val |
| --- | --- | --- | --- | --- | --- | --- |
| 15 min | persistence (ours) | 1.59 | 3.38 | 3.2 | ours, REAL data |  |
| 15 min | historical average (ours) | 2.63 | 5.23 | 6.2 | ours, REAL data |  |
| 15 min | gradient boosting (ours) | 1.55 | 3.05 | 3.4 | ours, REAL data | yes |
| 15 min | HA | 2.88 | 5.59 | 6.8 | published, Li et al. 2018 |  |
| 15 min | ARIMA (Kalman) | 1.62 | 3.30 | 3.5 | published, Li et al. 2018 |  |
| 15 min | DCRNN | 1.38 | 2.95 | 2.9 | published, Li et al. 2018 |  |
| 30 min | persistence (ours) | 2.17 | 4.95 | 4.6 | ours, REAL data |  |
| 30 min | historical average (ours) | 2.63 | 5.23 | 6.2 | ours, REAL data |  |
| 30 min | gradient boosting (ours) | 1.98 | 4.07 | 4.6 | ours, REAL data | yes |
| 30 min | HA | 2.88 | 5.59 | 6.8 | published, Li et al. 2018 |  |
| 30 min | ARIMA (Kalman) | 2.33 | 4.76 | 5.4 | published, Li et al. 2018 |  |
| 30 min | DCRNN | 1.74 | 3.97 | 3.9 | published, Li et al. 2018 |  |
| 60 min | persistence (ours) | 3.04 | 6.98 | 6.8 | ours, REAL data |  |
| 60 min | historical average (ours) | 2.63 | 5.23 | 6.2 | ours, REAL data |  |
| 60 min | gradient boosting (ours) | 2.28 | 4.72 | 5.5 | ours, REAL data | yes |
| 60 min | HA | 2.88 | 5.59 | 6.8 | published, Li et al. 2018 |  |
| 60 min | ARIMA (Kalman) | 3.38 | 6.50 | 8.3 | published, Li et al. 2018 |  |
| 60 min | DCRNN | 2.07 | 4.74 | 4.9 | published, Li et al. 2018 |  |

## Silk Board (SIM)

Source: `DecisionPipeline.train_forecaster` on `data/recordings/am_peak_seed1.jsonl.gz` (simulated AM peak, SUMO; this is what `integration/run.py` logs at start-up). Speeds in m/s, RMSE on the last 30 % of simulated time (SIM data, not real traffic).

- 300 s: GBR RMSE 7.0894 vs persistence 11.6267 vs historical 7.3616 on 1299 held-out rows -> gbr (SIM data)
- 600 s: GBR RMSE 7.7911 vs persistence 12.0381 vs historical 7.3836 on 658 held-out rows -> historical_avg (SIM data)
- not enough data for 900 s (0 rows): persistence used

## Citation

Y. Li, R. Yu, C. Shahabi, Y. Liu, Diffusion Convolutional Recurrent Neural Network: Data-Driven Traffic Forecasting, ICLR 2018, arXiv:1707.01926 (v3), Table 1. Published HA, ARIMA (Kalman) and DCRNN numbers are theirs, on their own split and windows; the paper calls DCRNN's 60-min column "1 hour".
