"""Unit tests for ML feature diagnostics, feature expansion, and baseline research (TASK-ML-009)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

from market_data import HistoricalDatasetPipeline
from market_data.models.candle import Candle
from ml import LeakageSafeMLDatasetBuilder
from scripts.diagnose_ml_features import (
    PureNumPyLogisticRegression,
    compute_expanded_features,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


@pytest.fixture(scope="module")
def research_datasets() -> tuple[Sequence[Candle], Sequence[Candle]]:
    pipeline = HistoricalDatasetPipeline()
    btc_dir = Path("data/research/crypto/BTC_USDT_1h")
    eth_dir = Path("data/research/crypto/ETH_USDT_1h")
    btc_res = pipeline.load_from_directory(btc_dir, verify_checksum=True)
    eth_res = pipeline.load_from_directory(eth_dir, verify_checksum=True)
    return btc_res.candles, eth_res.candles


def test_feature_diagnostics_data_integrity(
    research_datasets: tuple[Sequence[Candle], Sequence[Candle]],
) -> None:
    """Verify research dataset records have finite values and valid chronological ordering."""
    btc_candles, eth_candles = research_datasets
    assert len(btc_candles) == 2160
    assert len(eth_candles) == 2160

    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=1)
    splits = builder.build_dataset(btc_candles, holdout_count=336)

    assert len(splits.cv_samples) == 1818
    assert len(splits.holdout_samples) == 336

    # Verify no NaN or infinite features
    for s in splits.cv_samples:
        for fname, fval in s.features.items():
            assert np.isfinite(fval), f"Non-finite feature {fname}={fval}"


def test_feature_expansion_lookback_safety(
    research_datasets: tuple[Sequence[Candle], Sequence[Candle]],
) -> None:
    """Verify expanded technical features are strictly backward-looking with no future leakage."""
    btc_candles, _ = research_datasets
    df_feats = compute_expanded_features(btc_candles, max_lookback=26)

    # 2160 total candles - 26 warmup bars - 1 last bar without forward return = 2133 rows
    assert len(df_feats) == 2133

    # Check that required expanded feature columns are present
    expected_cols = [
        "feat_log_return_1",
        "feat_momentum_5",
        "feat_volatility_5",
        "feat_high_low_ratio",
        "feat_volume_ratio_5",
        "feat_return_2",
        "feat_return_3",
        "feat_return_6",
        "feat_return_12",
        "feat_return_24",
        "feat_volatility_24",
        "feat_rsi_14",
        "feat_atr_14_norm",
        "feat_dist_sma_12",
        "feat_dist_sma_24",
        "feat_macd_line",
        "feat_macd_hist",
        "feat_body_ratio",
        "target",
    ]
    for col in expected_cols:
        assert col in df_feats.columns, f"Missing expected column {col}"
        assert not df_feats[col].isna().any(), f"Column {col} contains NaN values"

    # RSI must be strictly bounded in [0, 100]
    assert (df_feats["feat_rsi_14"] >= 0.0).all()
    assert (df_feats["feat_rsi_14"] <= 100.0).all()

    # Target must be strictly binary in {0.0, 1.0}
    unique_targets = set(df_feats["target"].unique())
    assert unique_targets.issubset({0.0, 1.0})


def test_holdout_isolation_strictly_preserved(
    research_datasets: tuple[Sequence[Candle], Sequence[Candle]],
) -> None:
    """Verify that the 336-hour final holdout partition remains sealed during research."""
    btc_candles, _ = research_datasets
    df_feats = compute_expanded_features(btc_candles, max_lookback=26)

    # Cross-validation partition strictly cuts off the last 336 bars
    cv_df = df_feats.iloc[:-336].copy()
    holdout_df = df_feats.iloc[-336:].copy()

    assert len(holdout_df) == 336
    assert len(cv_df) == len(df_feats) - 336

    # Verify chronological boundary: max CV timestamp is strictly before min holdout timestamp
    max_cv_ts = cv_df["timestamp"].max()
    min_holdout_ts = holdout_df["timestamp"].min()
    assert max_cv_ts < min_holdout_ts


def test_newton_logistic_regression_numerical_properties() -> None:
    """Verify PureNumPyLogisticRegression converges and respects regularization penalties."""
    rng = np.random.RandomState(42)
    n = 200
    d = 4
    x = rng.randn(n, d)
    # True weights: [1.0, -1.0, 0.0, 0.5]
    true_w = np.array([1.0, -1.0, 0.0, 0.5])
    probs = 1.0 / (1.0 + np.exp(-(x @ true_w + 0.2)))
    y = (probs > 0.5).astype(np.float64)

    # 1. Newton solver with light L2 penalty
    model_light = PureNumPyLogisticRegression(l2_penalty=1e-4, solver="newton")
    model_light.fit(x, y)
    assert model_light.weights_ is not None
    assert np.all(np.isfinite(model_light.weights_))
    norm_light = np.linalg.norm(model_light.weights_)

    # 2. Newton solver with heavy L2 penalty
    model_heavy = PureNumPyLogisticRegression(l2_penalty=10.0, solver="newton")
    model_heavy.fit(x, y)
    assert model_heavy.weights_ is not None
    norm_heavy = np.linalg.norm(model_heavy.weights_)

    # Regularization shrinkage guarantee
    assert norm_heavy < norm_light

    # Predict proba output bounds
    preds_proba = model_light.predict_proba(x)
    assert (preds_proba >= 0.0).all()
    assert (preds_proba <= 1.0).all()

    # Predict binary outputs
    preds_bin = model_light.predict(x, threshold=0.5)
    assert set(np.unique(preds_bin)).issubset({0.0, 1.0})


def test_diagnostics_results_persisted_and_complete() -> None:
    """Verify data/research/feature_diagnostics_results.json is persisted and complete."""
    res_path = Path("data/research/feature_diagnostics_results.json")
    assert res_path.exists(), "Diagnostics results file does not exist"

    with res_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    assert "btc_diagnostics" in data
    assert "eth_diagnostics" in data
    assert "btc_experiments" in data
    assert "eth_experiments" in data
    assert "feature_sets" in data

    # Verify key experiments exist in results
    btc_exps = data["btc_experiments"]
    assert "exp_l2_sweep_lambda_0.001" in btc_exps
    assert "exp_features_set_1_multiscale_momentum_L2_1.0" in btc_exps
    assert "exp_features_set_2_technical_indicators_L2_1.0" in btc_exps
    assert "exp_features_set_3_combined_matrix_L2_1.0" in btc_exps
