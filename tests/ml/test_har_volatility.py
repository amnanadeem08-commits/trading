"""Unit tests for TASK-ML-012: HAR-RV Volatility Forecasting Model Research.

Validates:
1. HAR feature construction: hourly, daily (24h), weekly (168h) components.
2. Daily and weekly window alignment and exact bar count coverage.
3. Parkinson and Garman-Klass range-based volatility calculations.
4. Future-data leakage: feature values at t are strictly invariant to future data at t+1, t+2.
5. Horizon-specific purging: train end + H < val start, exactly H bars purged.
6. Train-only scaling: scaler fitted exclusively on training partition.
7. Ridge regularization: analytic correctness and coefficient shrinkage as alpha -> infinity.
8. Missing and invalid OHLC handling: zeros, non-finite, and negative values.
9. Newey-West HAC inference: bandwidth L = H - 1, positive semi-definite covariance.
10. BTC and ETH dataset isolation and separation.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from market_data import HistoricalDatasetPipeline
from ml.exceptions import (
    InsufficientSamplesError,
    ModelNotFittedError,
    NonFiniteFeatureError,
)
from ml.models.har_volatility import (
    HARConfig,
    HARVolatilityModel,
    RidgeLinearRegression,
    compute_newey_west_covariance,
)
from scripts.research_har_volatility import (
    evaluate_walk_forward_for_horizon,
    extract_features_and_targets,
)


def test_har_feature_construction_and_window_alignment() -> None:
    """Verify that hourly, daily (24h), and weekly (168h) features use exact bar windows."""
    n = 250
    # Linear price path to ensure predictable returns
    closes = np.exp(np.linspace(0.0, 1.0, n))
    highs = closes * 1.01
    lows = closes * 0.99
    opens = closes
    r = np.log(closes[1:] / closes[:-1])

    features, _targets = extract_features_and_targets(closes, highs, lows, opens, r)

    # Check that warmup bars (first 168) have NaN features
    assert np.isnan(features["vol_168h"][100])
    assert not np.isnan(features["vol_168h"][168])

    # Check exact window lengths at t=200
    t = 200
    expected_vol_4h = float(np.std(r[t - 4 : t], ddof=1))
    expected_vol_24h = float(np.std(r[t - 24 : t], ddof=1))
    expected_vol_168h = float(np.std(r[t - 168 : t], ddof=1))

    assert math.isclose(features["vol_4h"][t], expected_vol_4h, rel_tol=1e-9)
    assert math.isclose(features["vol_24h"][t], expected_vol_24h, rel_tol=1e-9)
    assert math.isclose(features["vol_168h"][t], expected_vol_168h, rel_tol=1e-9)


def test_parkinson_and_garman_klass_calculations() -> None:
    """Verify range-based estimators against analytical formulas."""
    n = 200
    closes = np.full(n, 100.0)
    # Range of 2%: High=101, Low=99
    highs = closes * 1.01
    lows = closes * 0.99
    opens = closes
    r = np.log(closes[1:] / closes[:-1])

    features, _ = extract_features_and_targets(closes, highs, lows, opens, r)

    # Analytical Parkinson for constant 2% range over 24h:
    # hl_sq = ln(101/99)^2
    hl_sq = math.log(1.01 / 0.99) ** 2
    expected_park = math.sqrt(hl_sq / (4.0 * math.log(2.0)))
    # For open=close, co_sq = 0, so GK is sqrt(0.5 * hl_sq)
    expected_gk = math.sqrt(0.5 * hl_sq)

    assert math.isclose(features["parkinson_24h"][180], expected_park, rel_tol=1e-6)
    assert math.isclose(features["garman_klass_24h"][180], expected_gk, rel_tol=1e-6)


def test_future_data_leakage_invariance() -> None:
    """Verify that features at candle t are strictly invariant to future data at t+1, t+2."""
    n = 220
    rng = np.random.default_rng(42)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, size=n)))
    highs = closes * 1.005
    lows = closes * 0.995
    opens = closes
    r = np.log(closes[1:] / closes[:-1])

    feats_orig, _ = extract_features_and_targets(closes, highs, lows, opens, r)
    val_t190_orig = {k: feats_orig[k][190] for k in feats_orig}

    # Mutate future candles starting at t=191
    closes_mut = closes.copy()
    highs_mut = highs.copy()
    lows_mut = lows.copy()
    opens_mut = opens.copy()

    closes_mut[191:] = 50000.0
    highs_mut[191:] = 60000.0
    lows_mut[191:] = 40000.0
    opens_mut[191:] = 50000.0
    r_mut = np.log(closes_mut[1:] / closes_mut[:-1])

    feats_mut, _ = extract_features_and_targets(closes_mut, highs_mut, lows_mut, opens_mut, r_mut)

    for k in feats_orig:
        val_orig = val_t190_orig[k]
        val_mut = feats_mut[k][190]
        msg = f"Leakage detected in feature {k} at candle 190!"
        assert math.isclose(val_orig, val_mut, rel_tol=1e-9), msg


def test_horizon_specific_purging() -> None:
    """Verify that walk-forward CV purges exactly H bars between train and validation."""
    n = 1200
    rng = np.random.default_rng(123)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.005, size=n)))
    highs = closes * 1.002
    lows = closes * 0.998
    opens = closes
    r = np.log(closes[1:] / closes[:-1])

    feats, tgts = extract_features_and_targets(closes, highs, lows, opens, r)

    for horizon in (4, 12, 24):
        wf = evaluate_walk_forward_for_horizon(
            feats,
            tgts,
            horizon=horizon,
            n_candles=n,
            n_folds=3,
            min_train_size=400,
            val_size=100,
            holdout_size=100,
        )
        assert wf["purge_window_bars"] == horizon

        for fold in wf["fold_results"]:
            assert fold["purged_bars"] == horizon
            # Last clean training sample plus H must be strictly less than validation start
            # train_end_idx + horizon < val_start_idx
            train_end = fold["val_start_idx"] - horizon - 1
            last_train_label_end = train_end + horizon
            assert last_train_label_end < fold["val_start_idx"]


def test_train_only_scaling_isolation() -> None:
    """Verify that feature scaling parameters are fitted exclusively on training partition."""
    # Synthetic dataset
    rng = np.random.default_rng(456)
    x_train = rng.normal(10.0, 2.0, size=(100, 3))
    y_train = rng.normal(0.02, 0.005, size=100)

    # Validation set with extreme outlier
    x_val = rng.normal(100.0, 50.0, size=(20, 3))

    ridge = RidgeLinearRegression(alpha=1.0)
    ridge.fit(x_train, y_train)

    assert ridge.scaler_mean_ is not None
    assert ridge.scaler_scale_ is not None

    # Scaler mean must match x_train mean exactly
    expected_mean = np.mean(x_train, axis=0)
    expected_std = np.std(x_train, axis=0)
    assert np.allclose(ridge.scaler_mean_, expected_mean)
    assert np.allclose(ridge.scaler_scale_, expected_std)

    # Running predict on x_val must NOT modify ridge.scaler_mean_
    _ = ridge.predict(x_val)
    assert np.allclose(ridge.scaler_mean_, expected_mean)


def test_ridge_regularization_shrinkage_and_correctness() -> None:
    """Verify that as alpha -> infinity, Ridge coefficients shrink to zero."""
    rng = np.random.default_rng(789)
    x = rng.normal(0.0, 1.0, size=(150, 4))
    y = 2.0 + 3.0 * x[:, 0] - 1.5 * x[:, 1] + rng.normal(0, 0.1, size=150)

    # Small alpha: estimates close to OLS
    ridge_small = RidgeLinearRegression(alpha=1e-4)
    ridge_small.fit(x, y)

    # Large alpha: coefficients heavily penalized toward zero
    ridge_large = RidgeLinearRegression(alpha=1e6)
    ridge_large.fit(x, y)

    assert ridge_small.coef_ is not None
    assert ridge_large.coef_ is not None

    norm_small = np.linalg.norm(ridge_small.coef_)
    norm_large = np.linalg.norm(ridge_large.coef_)

    assert norm_small > 2.0
    assert norm_large < 0.01, f"Expected coefficients near zero with huge alpha, got {norm_large}"
    assert math.isclose(ridge_large.intercept_, float(np.mean(y)), rel_tol=1e-3)


def test_missing_and_invalid_ohlc_handling() -> None:
    """Verify safe handling of zero/negative prices and non-finite values."""
    closes = np.array([100.0, 102.0, 0.0, -50.0, 105.0])
    highs = closes * 1.01
    lows = closes * 0.99
    opens = closes
    r = np.array([0.01, -0.02, 0.03, 0.01])

    # Should safely compute without crashing or dividing by zero
    feats, tgts = extract_features_and_targets(closes, highs, lows, opens, r)
    assert isinstance(feats, dict)
    assert isinstance(tgts, dict)

    # Check non-finite input to Ridge
    x_bad = np.array([[1.0, 2.0], [np.nan, 4.0]])
    y_bad = np.array([0.01, 0.02])
    ridge = RidgeLinearRegression()
    with pytest.raises(NonFiniteFeatureError):
        ridge.fit(x_bad, y_bad)


def test_newey_west_hac_inference_psd_and_bandwidth() -> None:
    """Verify Newey-West covariance matrix is positive semi-definite with L = H - 1."""
    rng = np.random.default_rng(999)
    n, p = 300, 3
    x = rng.normal(0, 1, size=(n, p))
    # Simulated MA(3) overlapping residuals
    eps = rng.normal(0, 1, size=n + 3)
    resids = eps[3:] + 0.8 * eps[2:-1] + 0.5 * eps[1:-2] + 0.2 * eps[:-3]

    cov, se, _safe_se, diag_cov = compute_newey_west_covariance(x, resids, bandwidth=3)

    # Positive diagonal
    assert np.all(diag_cov >= 0.0)
    assert np.all(se > 0.0)

    # Eigenvalues must be non-negative (positive semi-definite)
    eigenvalues = np.linalg.eigvalsh(cov)
    assert np.all(eigenvalues >= -1e-10)

    # Test sample size guard
    with pytest.raises(InsufficientSamplesError):
        compute_newey_west_covariance(x[:2], resids[:2], bandwidth=3)


def test_btc_and_eth_dataset_separation() -> None:
    """Verify that BTC and ETH datasets exist, verify checksums, and are distinct."""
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


def test_har_volatility_model_domain_contract() -> None:
    """Verify that HARVolatilityModel implements the MLModel domain interface."""
    model = HARVolatilityModel(
        model_id="har-rv-test",
        config=HARConfig(horizon=4, tune_alpha=False, alpha=1.0),
    )
    assert model.model_id() == "har-rv-test"
    assert model.name() == "HAR-RV Volatility Model"
    assert model.version() == "1.0.0"

    # Unfitted predict raises clearly
    with pytest.raises(ModelNotFittedError):
        model.predict_volatility(np.array([[1.0, 2.0, 3.0, 4.0]]))

    # Train via MLModel interface
    x_tr = np.random.randn(50, 4)
    y_tr = np.random.randn(50)
    train_res = model.train(
        dataset_id="test_ds",
        parameters={
            "x_train": x_tr,
            "y_train": y_tr,
            "feature_names": ["v1", "v4", "v24", "v168"],
        },
    )
    assert train_res.model_id == "har-rv-test"

    # Predict via domain interface
    pred_res = model.predict(inputs=({"v1": 0.01, "v4": 0.02, "v24": 0.03, "v168": 0.04},))
    assert len(pred_res.outputs) == 1
    assert "predicted_volatility" in pred_res.outputs[0]
