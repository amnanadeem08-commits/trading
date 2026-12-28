"""Unit tests for LeakageSafeMLDatasetBuilder and point-in-time dataset construction.

Verifies:
1. Feature lookback window invariance: future candles never leak into earlier features.
2. Label horizon assignment: target direction and explicit label_end_time.
3. Trailing horizon samples: samples extending beyond history have target=None.
4. Chronological holdout isolation: CV and holdout partitions are strictly disjoint.
5. Ingestion-to-ML integration: pipeline -> dataset builder -> aligner -> splitter -> trainer.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from market_data import (
    Candle,
    HistoricalDatasetPipeline,
)
from ml import (
    FeatureEngineeringError,
    InsufficientDataError,
    LabelHorizonError,
    LeakageSafeMLDatasetBuilder,
    LogisticRegressionConfig,
    MLDatasetSplits,
    MultiSymbolAligner,
    MultiSymbolWalkForwardSplitter,
    WalkForwardConfig,
    WalkForwardTrainer,
)


def _generate_synthetic_candles(
    symbol: str = "BTC/USDT",
    n_candles: int = 50,
    base_price: float = 100.0,
    seed: int = 42,
    freq_hours: int = 1,
) -> list[Candle]:
    """Generate realistic synthetic candle series."""
    rng = np.random.RandomState(seed)
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    candles: list[Candle] = []
    current_price = base_price

    for i in range(n_candles):
        ts = base_ts + timedelta(hours=i * freq_hours)
        log_ret = float(rng.normal(0.0005, 0.015))
        current_price = max(1.0, current_price * math.exp(log_ret))

        high_noise = abs(float(rng.normal(0.0, 0.005)))
        low_noise = abs(float(rng.normal(0.0, 0.005)))
        high_p = current_price * (1.0 + high_noise) + 0.1
        low_p = max(0.5, current_price * (1.0 - low_noise) - 0.1)
        open_p = (high_p + low_p) / 2.0
        volume = float(rng.uniform(100.0, 1000.0))

        c = Candle(
            record_id=f"candle:{symbol}:{ts.isoformat()}:{i}",
            dataset_id=f"ds_{symbol}",
            symbol_id=symbol,
            timestamp=ts,
            open=open_p,
            high=high_p,
            low=low_p,
            close=current_price,
            volume=volume,
            sequence=i,
        )
        candles.append(c)

    return candles


def test_builder_initialization_and_validation() -> None:
    """Verify input argument validation and minimum candle count enforcement."""
    with pytest.raises(FeatureEngineeringError):
        LeakageSafeMLDatasetBuilder(lookback_bars=0)

    with pytest.raises(LabelHorizonError):
        LeakageSafeMLDatasetBuilder(horizon_bars=0)

    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=2)
    candles = _generate_synthetic_candles(n_candles=7)  # requires >= 5 + 2 + 1 = 8

    with pytest.raises(InsufficientDataError) as exc:
        builder.build_dataset(candles)
    assert "need at least 8 bars" in str(exc.value)

    # Inconsistent symbol detection
    candles_mixed = _generate_synthetic_candles(symbol="BTC/USDT", n_candles=10)
    # Alter symbol of one candle
    altered = Candle(
        record_id="altered",
        dataset_id="ds",
        symbol_id="ETH/USDT",
        timestamp=candles_mixed[3].timestamp,
        open=100.0,
        high=105.0,
        low=95.0,
        close=101.0,
        volume=10.0,
        sequence=3,
    )
    candles_mixed[3] = altered

    with pytest.raises(FeatureEngineeringError) as exc_sym:
        builder.build_dataset(candles_mixed, symbol_id="BTC/USDT")
    assert "does not match dataset symbol" in str(exc_sym.value)


def test_point_in_time_feature_invariance_against_future_data() -> None:
    """Modifying future candles must strictly NOT affect features at earlier timestamps."""
    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=2)
    candles_original = _generate_synthetic_candles(n_candles=30, seed=123)

    # Build dataset on original candles
    splits_orig = builder.build_dataset(candles_original)

    # Mutate candles at index 20 onwards (shock price and volume)
    candles_mutated: list[Candle] = []
    for idx, c in enumerate(candles_original):
        if idx >= 20:
            mutated_c = Candle(
                record_id=c.record_id,
                dataset_id=c.dataset_id,
                symbol_id=c.symbol_id,
                timestamp=c.timestamp,
                open=c.open * 5.0,
                high=c.high * 5.0,
                low=c.low * 5.0,
                close=c.close * 5.0,
                volume=c.volume * 10.0,
                sequence=c.sequence,
            )
            candles_mutated.append(mutated_c)
        else:
            candles_mutated.append(c)

    splits_mutated = builder.build_dataset(candles_mutated)

    # Samples correspond to candle indices 5 through 19 (which occur before the mutation at 20)
    # Sample at candle index 19 uses window [14, 19] - none of which touch index 20+
    # Therefore, features for samples 0 to 14 (indices 5 to 19) must be exactly identical
    samples_orig_cv = splits_orig.cv_samples
    samples_mut_cv = splits_mutated.cv_samples

    for k in range(15):  # candle indices 5 to 19
        orig_s = samples_orig_cv[k]
        mut_s = samples_mut_cv[k]

        assert orig_s.sample_id == mut_s.sample_id
        assert orig_s.timestamp == mut_s.timestamp
        # Feature dictionaries must be identical
        for feat_name, feat_val in orig_s.features.items():
            assert feat_val == pytest.approx(mut_s.features[feat_name], abs=1e-12), (
                f"Feature {feat_name} at sample {k} leaked future data!"
            )


def test_forward_return_direction_and_label_end_time() -> None:
    """Verify target matches forward return direction and label_end_time equals T_{i+H}."""
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    prices = [100.0, 101.0, 102.0, 101.0, 103.0, 105.0, 98.0, 110.0]
    candles: list[Candle] = []
    for i, p in enumerate(prices):
        ts = base_ts + timedelta(hours=i)
        candles.append(
            Candle(
                record_id=f"c:{i}",
                dataset_id="test",
                symbol_id="BTC/USDT",
                timestamp=ts,
                open=p,
                high=p + 2.0,
                low=p - 2.0,
                close=p,
                volume=100.0,
                sequence=i,
            )
        )

    # Lookback=3, horizon=1
    builder = LeakageSafeMLDatasetBuilder(lookback_bars=3, horizon_bars=1)
    splits = builder.build_dataset(candles)

    # Candle index 3 (prices[3]=101.0): forward at index 4 is prices[4]=103.0 (up) -> target=1.0
    s_idx0 = splits.cv_samples[0]
    assert s_idx0.metadata["candle_index"] == 3
    assert s_idx0.metadata["reference_price"] == 101.0
    assert s_idx0.label_end_time == candles[4].timestamp
    assert s_idx0.target == 1.0

    # Candle index 5 (prices[5]=105.0): forward at index 6 is prices[6]=98.0 (down) -> target=0.0
    s_idx2 = splits.cv_samples[2]
    assert s_idx2.metadata["candle_index"] == 5
    assert s_idx2.metadata["reference_price"] == 105.0
    assert s_idx2.label_end_time == candles[6].timestamp
    assert s_idx2.target == 0.0


def test_trailing_horizon_samples_unlabeled() -> None:
    """Verify trailing H samples do not have forward target and have target=None."""
    candles = _generate_synthetic_candles(n_candles=25, seed=42)
    lookback = 4
    horizon = 3

    builder = LeakageSafeMLDatasetBuilder(lookback_bars=lookback, horizon_bars=horizon)
    splits = builder.build_dataset(candles)

    # Total bars where lookback exists: 25 - 4 = 21 bars (indices 4 to 24)
    # Forward horizon 3 requires target index i + 3 < 25.
    # Indices 22, 23, 24 have target index 25, 26, 27 which exceed 24.
    # So exactly 3 trailing samples cannot be labeled.
    assert len(splits.unlabeled_samples) == horizon
    assert len(splits.cv_samples) == 21 - horizon

    for s in splits.unlabeled_samples:
        assert s.target is None
        assert s.label_end_time is None
        # But features must still be valid and computed point-in-time!
        assert len(s.features) == 5
        assert all(isinstance(v, float) for v in s.features.values())


def test_holdout_partitioning_chronological_and_disjoint() -> None:
    """Holdout set is strictly chronological and completely disjoint from CV set."""
    candles = _generate_synthetic_candles(n_candles=60, seed=777)
    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=1)

    splits = builder.build_dataset(candles, holdout_count=10)

    assert len(splits.holdout_samples) == 10
    assert len(splits.cv_samples) > 0

    cv_timestamps = [s.timestamp for s in splits.cv_samples]
    holdout_timestamps = [s.timestamp for s in splits.holdout_samples]

    # Strictly chronological
    assert max(cv_timestamps) < min(holdout_timestamps)

    # Strictly disjoint sample IDs
    cv_ids = {s.sample_id for s in splits.cv_samples}
    holdout_ids = {s.sample_id for s in splits.holdout_samples}
    assert cv_ids.isdisjoint(holdout_ids)


def test_end_to_end_pipeline_and_model_training_integration() -> None:
    """Integration: HistoricalDatasetPipeline -> LeakageSafeMLDatasetBuilder
    -> Aligner -> Splitter -> Trainer.
    """
    # 1. Pipeline ingestion
    raw_candles = _generate_synthetic_candles(symbol="BTC/USDT", n_candles=50, seed=99)
    pipeline = HistoricalDatasetPipeline()
    ingestion_result = pipeline.ingest(
        raw_candles,
        symbol_id="BTC/USDT",
        market_id="crypto",
        timeframe="1h",
    )
    assert ingestion_result.manifest.record_count == 50
    assert ingestion_result.manifest.completeness_ratio == 1.0

    # 2. ML Dataset building
    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=1)
    splits: MLDatasetSplits = builder.build_dataset(
        ingestion_result.candles,
        symbol_id="BTC/USDT",
        market_id="crypto",
        holdout_count=5,
    )
    assert len(splits.cv_samples) > 20
    assert len(splits.holdout_samples) == 5

    # 3. Multi-Symbol Alignment
    aligner = MultiSymbolAligner()
    panel = aligner.align(splits.cv_samples)
    assert len(panel.samples) == len(splits.cv_samples)

    # 4. Walk-Forward Cross-Validation Splitter
    wf_config = WalkForwardConfig(
        min_train_size=15,
        val_size=5,
        step_size=5,
        label_horizon=timedelta(hours=1),
    )
    splitter = MultiSymbolWalkForwardSplitter(wf_config)
    split_result = splitter.split(panel.samples)
    assert len(split_result.folds) >= 2

    # 5. Train TabularLogisticRegression with WalkForwardTrainer and StandardScalerPipeline
    trainer = WalkForwardTrainer(
        split_config=wf_config,
        model_config=LogisticRegressionConfig(max_iter=200, random_state=42),
    )

    cv_results = trainer.train_and_evaluate(panel, holdout_data=splits.holdout_samples)

    # Assert valid fold execution and metrics
    assert len(cv_results.folds) == len(split_result.folds)
    assert 0.0 <= cv_results.mean_accuracy <= 1.0
    assert cv_results.holdout_metrics is not None
    assert 0.0 <= cv_results.holdout_metrics.accuracy <= 1.0
