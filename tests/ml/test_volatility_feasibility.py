"""Unit tests for TASK-ML-011: Volatility Forecasting Feasibility Audit.

Validates:
1. Target causality and absence of lookahead bias.
2. Feature causality and point-in-time calculation.
3. Purge window guarantees in walk-forward cross-validation.
4. Mathematical properties of QLIKE and volatility metrics.
5. Stylized facts calculations and Ljung-Box test.
6. Dataset integrity and separation between BTC and ETH.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from market_data import HistoricalDatasetPipeline
from scripts.audit_volatility_feasibility import (
    compute_candidate_features,
    compute_qlike_loss,
    compute_stylized_facts,
    compute_target_volatility,
    compute_volatility_metrics,
    evaluate_purged_walk_forward_for_horizon,
)


def test_target_causality_and_no_lookahead() -> None:
    """Verify that target volatility at index t uses strictly future returns t+1 to t+H."""
    # Synthetic return series of 50 points
    rng = np.random.default_rng(42)
    r = rng.normal(0.0, 0.01, size=50)

    # Compute target for horizon 4
    # For candle index t=25: target uses r[25: 29]
    tgt_1 = compute_target_volatility(r, horizon=4)
    vol_t25_orig = tgt_1["realized_vols"][25 - 24]  # offset by LOOKBACK_WARMUP=24

    # Mutate return at t=24 (PAST return relative to candle 25)
    r_mutated_past = r.copy()
    r_mutated_past[24] = 999.0
    tgt_mutated_past = compute_target_volatility(r_mutated_past, horizon=4)
    vol_t25_after_past = tgt_mutated_past["realized_vols"][25 - 24]

    # Past return mutation MUST NOT affect target at candle 25
    assert math.isclose(vol_t25_orig, vol_t25_after_past, rel_tol=1e-9)

    # Now mutate future return at t=26 (within target window [25: 29])
    r_mutated_future = r.copy()
    r_mutated_future[26] = 999.0
    tgt_mutated_future = compute_target_volatility(r_mutated_future, horizon=4)
    vol_t25_after_future = tgt_mutated_future["realized_vols"][25 - 24]

    # Future return mutation MUST change target at candle 25
    assert not math.isclose(vol_t25_orig, vol_t25_after_future, rel_tol=1e-3)


def test_feature_causality_and_no_future_leak() -> None:
    """Verify that candidate features at candle t use strictly data <= t."""
    n = 60
    closes = np.linspace(100.0, 200.0, n)
    highs = closes * 1.01
    lows = closes * 0.99
    opens = closes * 1.001
    volumes = np.full(n, 1000.0)
    r = np.log(closes[1:] / closes[:-1])

    feats_orig = compute_candidate_features(closes, highs, lows, opens, volumes, r)
    feat_val_t30 = feats_orig["trail_vol_24"][30]

    # Mutate close at candle t=31 (future relative to candle 30)
    closes_mut = closes.copy()
    closes_mut[31] = 99999.0
    r_mut = np.log(closes_mut[1:] / closes_mut[:-1])
    feats_mut = compute_candidate_features(closes_mut, highs, lows, opens, volumes, r_mut)

    # Features at candle 30 MUST remain identical
    assert math.isclose(feat_val_t30, feats_mut["trail_vol_24"][30], rel_tol=1e-9)
    assert math.isclose(feats_orig["parkinson_24"][30], feats_mut["parkinson_24"][30], rel_tol=1e-9)
    assert math.isclose(feats_orig["ewma_vol"][30], feats_mut["ewma_vol"][30], rel_tol=1e-9)


def test_purge_window_strictly_prevents_overlap() -> None:
    """Verify that walk-forward cross validation purges exactly H bars between train and val."""
    n = 1200
    closes = np.exp(np.cumsum(np.random.default_rng(123).normal(0.0001, 0.005, size=n)))
    highs = closes * 1.005
    lows = closes * 0.995
    opens = closes
    volumes = np.full(n, 500.0)
    r = np.log(closes[1:] / closes[:-1])

    features = compute_candidate_features(closes, highs, lows, opens, volumes, r)

    for horizon in (4, 12, 24):
        wf = evaluate_purged_walk_forward_for_horizon(
            r,
            features,
            horizon=horizon,
            n_folds=3,
            min_train_size=720,
            val_size=168,
            holdout_size=100,
        )

        assert wf["purge_window_bars"] == horizon
        for fold in wf["fold_results"]:
            assert fold["purged_indices_count"] == horizon
            # Check boundary: train_end + 1 + horizon == val_start
            assert fold["train_end_idx"] + 1 + horizon == fold["val_start_idx"]
            # Leakage test: the target of the last training candle spans to:
            # (train_end_idx) + horizon
            # This must be strictly less than val_start_idx
            last_train_target_end = fold["train_end_idx"] + horizon
            assert last_train_target_end < fold["val_start_idx"]


def test_qlike_loss_properties() -> None:
    """Verify standard econometric properties of QLIKE loss function."""
    y_true = np.array([0.02, 0.03, 0.015, 0.04], dtype=np.float64)

    # 1. Perfect forecast has zero loss
    loss_perfect = compute_qlike_loss(y_true, y_true)
    assert math.isclose(loss_perfect, 0.0, abs_tol=1e-9)

    # 2. Imperfect forecast has positive loss
    y_pred_higher = y_true * 1.5
    loss_higher = compute_qlike_loss(y_true, y_pred_higher)
    assert loss_higher > 0.0

    # 3. Asymmetric penalty: under-forecasting is penalized more severely than over-forecasting
    # Under-forecast by 50% (factor 0.5) vs Over-forecast by 50% (factor 1.5)
    y_under = y_true * 0.5
    y_over = y_true * 1.5
    loss_under = compute_qlike_loss(y_true, y_under)
    loss_over = compute_qlike_loss(y_true, y_over)
    msg = f"QLIKE penalty error: under={loss_under} over={loss_over}"
    assert loss_under > loss_over, msg

    # 4. Numerical stability with tiny positive numbers
    y_tiny = np.array([1e-6, 2e-6], dtype=np.float64)
    loss_tiny = compute_qlike_loss(y_tiny, y_tiny * 1.1)
    assert math.isfinite(loss_tiny)


def test_volatility_metrics_consistency() -> None:
    """Verify calculation of MAE, RMSE, MSE, Bias, Ratio, and R2."""
    y_true = np.array([2.0, 4.0, 6.0, 8.0], dtype=np.float64)
    y_pred = np.array([2.5, 3.5, 6.5, 7.5], dtype=np.float64)

    m = compute_volatility_metrics(y_true, y_pred)
    assert math.isclose(m["mae"], 0.5, abs_tol=1e-9)
    assert math.isclose(m["rmse"], 0.5, abs_tol=1e-9)
    assert math.isclose(m["mse"], 0.25, abs_tol=1e-9)
    assert math.isclose(m["bias"], 0.0, abs_tol=1e-9)
    assert math.isclose(m["ratio"], 1.0, abs_tol=1e-9)
    assert m["r2"] > 0.9


def test_stylized_facts_and_volatility_clustering() -> None:
    """Verify that GARCH(1,1) simulated data exhibits volatility clustering."""
    rng = np.random.default_rng(999)
    n = 2000
    omega = 1e-5
    alpha = 0.15
    beta = 0.80
    h = np.zeros(n)
    r = np.zeros(n)
    h[0] = omega / (1.0 - alpha - beta)
    for t in range(1, n):
        h[t] = omega + alpha * (r[t - 1] ** 2) + beta * h[t - 1]
        r[t] = rng.normal(0.0, math.sqrt(h[t]))

    facts = compute_stylized_facts(r, max_lag=24)
    raw_acf1 = facts["autocorrelations"]["raw_returns"]["lag_1"]
    abs_acf1 = facts["autocorrelations"]["absolute_returns"]["lag_1"]

    # Absolute return autocorrelation must be significantly greater than raw return autocorrelation
    assert abs_acf1 > raw_acf1
    assert abs_acf1 > 0.12

    # Ljung-Box test for absolute returns must reject null of no autocorrelation (p < 0.01)
    lb_abs = facts["ljung_box"]["absolute_returns"][24]
    assert lb_abs["p_value"] < 0.01


def test_dataset_integrity_and_separation() -> None:
    """Verify that BTC and ETH datasets exist, verify checksums, and are separate."""
    pipeline = HistoricalDatasetPipeline()
    btc_path = Path("data/research/crypto/BTC_USDT_1h")
    eth_path = Path("data/research/crypto/ETH_USDT_1h")

    btc_res = pipeline.load_from_directory(btc_path, verify_checksum=True)
    eth_res = pipeline.load_from_directory(eth_path, verify_checksum=True)

    assert btc_res.manifest.record_count == 2160
    assert eth_res.manifest.record_count == 2160
    assert btc_res.manifest.checksum != eth_res.manifest.checksum
    assert btc_res.manifest.symbol_id == "BTC/USDT"
    assert eth_res.manifest.symbol_id == "ETH/USDT"
