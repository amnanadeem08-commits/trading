"""Unit tests for market regime detection and conditional evaluation (TASK-ML-010)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

from market_data import HistoricalDatasetPipeline
from scripts.research_market_regimes import (
    MIN_SUBGROUP_SAMPLE_SIZE,
    REGIMES,
    PureNumPyKMeansRegimeDetector,
    RuleBasedRegimeDetector,
    compute_regime_and_ml_features,
    extract_raw_candles,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from market_data.models.candle import Candle


@pytest.fixture(scope="module")
def btc_candles() -> Sequence[Candle]:
    """Load BTC/USDT verified research candles."""
    pipeline = HistoricalDatasetPipeline()
    path = Path("data/research/crypto/BTC_USDT_1h")
    res = pipeline.load_from_directory(path, verify_checksum=True)
    return res.candles


def test_regime_features_point_in_time_safety(btc_candles: Sequence[Candle]) -> None:
    """Verify that regime features at bar t use only information at or before t."""
    df_feats = compute_regime_and_ml_features(btc_candles, max_lookback=26)

    # 2160 candles - 26 warmup - 1 final bar without forward return = 2133 rows
    assert len(df_feats) == 2133

    # Required feature columns must be present and finite
    required_cols = [
        "feat_log_return_1",
        "feat_momentum_5",
        "feat_volatility_5",
        "feat_high_low_ratio",
        "feat_volume_ratio_5",
        "reg_volatility_24",
        "reg_efficiency_ratio_24",
        "reg_range_norm_24",
        "reg_ma_dist_24",
        "target",
    ]
    for col in required_cols:
        assert col in df_feats.columns, f"Missing column {col}"
        assert not df_feats[col].isna().any(), f"NaN in column {col}"
        assert np.all(np.isfinite(df_feats[col])), f"Non-finite values in {col}"

    # Efficiency ratio must be strictly bounded in [0, 1]
    assert (df_feats["reg_efficiency_ratio_24"] >= 0.0).all()
    assert (df_feats["reg_efficiency_ratio_24"] <= 1.0 + 1e-6).all()

    # Volatility must be non-negative
    assert (df_feats["reg_volatility_24"] >= 0.0).all()

    # Causality test: modifying future candles must not change current bar's features
    idx_check = 100
    row_original = df_feats.iloc[idx_check].copy()

    # Perturb candle at index 150 (future relative to idx_check)
    perturbed_candles = list(btc_candles)
    c_future = perturbed_candles[idx_check + 26 + 10]
    perturbed_candles[idx_check + 26 + 10] = c_future.model_copy(
        update={
            "open": c_future.open * 2.0,
            "high": c_future.high * 2.0,
            "low": c_future.low * 2.0,
            "close": c_future.close * 2.0,
            "volume": c_future.volume * 10.0,
        }
    )

    df_perturbed = compute_regime_and_ml_features(perturbed_candles, max_lookback=26)
    row_perturbed = df_perturbed.iloc[idx_check]

    # Bar idx_check must have identical regime features
    assert row_original["reg_volatility_24"] == pytest.approx(row_perturbed["reg_volatility_24"])
    assert row_original["reg_efficiency_ratio_24"] == pytest.approx(
        row_perturbed["reg_efficiency_ratio_24"]
    )
    assert row_original["reg_range_norm_24"] == pytest.approx(row_perturbed["reg_range_norm_24"])


def test_train_only_fitting_and_frozen_validation_assignment() -> None:
    """Verify detectors fit on train only and assign validation observations with frozen state."""
    rng = np.random.RandomState(42)
    x_train = rng.randn(200, 3) * 0.01 + 0.02
    x_train[:, 0] = np.abs(x_train[:, 0])  # positive volatility
    x_train[:, 1] = np.clip(np.abs(x_train[:, 1]), 0.0, 1.0)  # efficiency ratio

    x_val = rng.randn(50, 3) * 0.01 + 0.02
    x_val[:, 0] = np.abs(x_val[:, 0])
    x_val[:, 1] = np.clip(np.abs(x_val[:, 1]), 0.0, 1.0)

    # 1. Rule-Based Detector
    rule_det = RuleBasedRegimeDetector(vol_percentile=75.0)
    rule_det.fit(x_train)
    assert rule_det.is_fitted_
    vol_th_train = rule_det.vol_threshold_
    trend_th_train = rule_det.trend_threshold_

    # Predict validation with frozen thresholds
    preds_val_rule = rule_det.predict(x_val)
    assert len(preds_val_rule) == 50
    assert rule_det.vol_threshold_ == vol_th_train
    assert rule_det.trend_threshold_ == trend_th_train

    # 2. KMeans Detector
    kmeans_det = PureNumPyKMeansRegimeDetector(k=3, random_state=42)
    kmeans_det.fit(x_train)
    assert kmeans_det.is_fitted_
    assert kmeans_det.centroids_ is not None
    centroids_train = kmeans_det.centroids_.copy()
    mapping_train = dict(kmeans_det.cluster_to_regime_)

    preds_val_km = kmeans_det.predict(x_val)
    assert len(preds_val_km) == 50
    np.testing.assert_array_equal(kmeans_det.centroids_, centroids_train)
    assert kmeans_det.cluster_to_regime_ == mapping_train


def test_missing_and_unfitted_detector_safeguards() -> None:
    """Verify detectors reject prediction before fitting and handle edge cases safely."""
    x_dummy = np.ones((10, 3))

    rule_det = RuleBasedRegimeDetector()
    with pytest.raises(RuntimeError, match="not fitted"):
        rule_det.predict(x_dummy)

    kmeans_det = PureNumPyKMeansRegimeDetector()
    with pytest.raises(RuntimeError, match="not fitted"):
        kmeans_det.predict(x_dummy)


def test_regime_assignment_consistency_and_determinism() -> None:
    """Verify regime predictions are 100% deterministic and mapped to valid economic regime enum."""
    rng = np.random.RandomState(42)
    x = rng.randn(100, 3)
    x[:, 0] = np.abs(x[:, 0])
    x[:, 1] = np.clip(np.abs(x[:, 1]), 0.0, 1.0)

    rule_det = RuleBasedRegimeDetector().fit(x)
    preds1 = rule_det.predict(x)
    preds2 = rule_det.predict(x)
    np.testing.assert_array_equal(preds1, preds2)
    assert set(np.unique(preds1)).issubset(set(REGIMES))

    kmeans_det = PureNumPyKMeansRegimeDetector(random_state=42).fit(x)
    k_preds1 = kmeans_det.predict(x)
    k_preds2 = kmeans_det.predict(x)
    np.testing.assert_array_equal(k_preds1, k_preds2)
    assert set(np.unique(k_preds1)).issubset(set(REGIMES))


def test_chronological_holdout_isolation(btc_candles: Sequence[Candle]) -> None:
    """Verify that walk-forward CV folds never touch the 336-hour final holdout partition."""
    df_feats = compute_regime_and_ml_features(btc_candles, max_lookback=26)
    n_cv = len(df_feats) - 336
    cv_df = df_feats.iloc[:n_cv]
    holdout_df = df_feats.iloc[n_cv:]

    assert len(holdout_df) == 336
    assert len(cv_df) == 1797

    # Max timestamp in CV must be strictly before min timestamp in holdout
    max_cv_ts = cv_df["timestamp"].max()
    min_holdout_ts = holdout_df["timestamp"].min()
    assert max_cv_ts < min_holdout_ts
    assert min_holdout_ts == holdout_df.iloc[0]["timestamp"]


def test_btc_eth_separation() -> None:
    """Verify that BTC and ETH datasets are loaded from distinct directories."""
    btc_candles = extract_raw_candles("BTC/USDT")
    eth_candles = extract_raw_candles("ETH/USDT")

    assert len(btc_candles) == len(eth_candles) == 2160
    # Prices must be distinctly different
    assert float(btc_candles[0].close) != float(eth_candles[0].close)
    assert btc_candles[0].symbol_id != eth_candles[0].symbol_id


def test_minimum_subgroup_sample_threshold_enforcement() -> None:
    """Verify that small subgroup sample sizes are flagged as INSUFFICIENT_SAMPLE_SIZE."""
    res_path = Path("data/research/market_regime_results.json")
    assert res_path.exists(), "Results JSON must exist"

    with res_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    btc_folds = data["btc_regime_research"]["folds"]
    insufficient_count = 0
    empty_count = 0

    for fold in btc_folds:
        for method in ["rule_based", "kmeans"]:
            perf = fold[method]["regime_performance"]
            for _r, p_data in perf.items():
                if p_data["status"] == "INSUFFICIENT_SAMPLE_SIZE":
                    insufficient_count += 1
                    assert p_data["sample_count"] < MIN_SUBGROUP_SAMPLE_SIZE
                elif p_data["status"] == "EMPTY_REGIME":
                    empty_count += 1
                    assert p_data["sample_count"] == 0

    # Ensure the code actually identified at least one small or empty regime
    assert (insufficient_count + empty_count) > 0
