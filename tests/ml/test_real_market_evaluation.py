"""Unit tests for real-market walk-forward model evaluation on BTC/USDT and ETH/USDT."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from market_data import HistoricalDatasetPipeline
from ml import (
    LeakageSafeMLDatasetBuilder,
    LogisticRegressionConfig,
    MultiSymbolAligner,
    WalkForwardConfig,
    WalkForwardTrainer,
    compute_classification_metrics,
)


@pytest.fixture
def crypto_datasets() -> tuple[Path, Path]:
    research_dir = Path("data/research/crypto")
    btc_dir = research_dir / "BTC_USDT_1h"
    eth_dir = research_dir / "ETH_USDT_1h"

    if not btc_dir.exists() or not eth_dir.exists():
        pytest.skip("Acquired research datasets not found on disk")

    return btc_dir, eth_dir


def test_verify_real_market_datasets_integrity(crypto_datasets: tuple[Path, Path]) -> None:
    """Real market research datasets load and pass all schema, bounds, and checksum checks."""
    btc_dir, eth_dir = crypto_datasets
    pipeline = HistoricalDatasetPipeline()

    btc_res = pipeline.load_from_directory(btc_dir, verify_checksum=True)
    assert btc_res.manifest.symbol_id == "BTC/USDT"
    assert btc_res.manifest.record_count == 2160
    assert btc_res.manifest.completeness_ratio == 1.0
    assert btc_res.manifest.is_complete is True
    assert len(btc_res.manifest.gaps) == 0

    eth_res = pipeline.load_from_directory(eth_dir, verify_checksum=True)
    assert eth_res.manifest.symbol_id == "ETH/USDT"
    assert eth_res.manifest.record_count == 2160
    assert eth_res.manifest.completeness_ratio == 1.0
    assert eth_res.manifest.is_complete is True
    assert len(eth_res.manifest.gaps) == 0


def test_real_market_dataset_splits_and_holdout_isolation(
    crypto_datasets: tuple[Path, Path],
) -> None:
    """Point-in-time ML dataset builder partitions CV and holdout strictly chronologically."""
    btc_dir, _ = crypto_datasets
    pipeline = HistoricalDatasetPipeline()
    btc_res = pipeline.load_from_directory(btc_dir, verify_checksum=True)

    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=1, market_id="crypto")
    splits = builder.build_dataset(btc_res.candles, symbol_id="BTC/USDT", holdout_count=336)

    assert len(splits.holdout_samples) == 336
    assert len(splits.cv_samples) == 2160 - 5 - 1 - 336  # 1818 samples
    assert len(splits.unlabeled_samples) == 1

    cv_max_ts = max(s.timestamp for s in splits.cv_samples)
    holdout_min_ts = min(s.timestamp for s in splits.holdout_samples)
    assert cv_max_ts < holdout_min_ts

    cv_ids = {s.sample_id for s in splits.cv_samples}
    holdout_ids = {s.sample_id for s in splits.holdout_samples}
    assert cv_ids.isdisjoint(holdout_ids)


def test_real_market_walk_forward_evaluation_execution(
    crypto_datasets: tuple[Path, Path],
) -> None:
    """Purged walk-forward trainer executes cleanly over real BTC market data."""
    btc_dir, _ = crypto_datasets
    pipeline = HistoricalDatasetPipeline()
    btc_res = pipeline.load_from_directory(btc_dir, verify_checksum=True)

    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=1, market_id="crypto")
    splits = builder.build_dataset(btc_res.candles, symbol_id="BTC/USDT", holdout_count=336)

    aligner = MultiSymbolAligner()
    panel = aligner.align(splits.cv_samples)

    wf_config = WalkForwardConfig(
        min_train_size=720,
        val_size=168,
        step_size=168,
        label_horizon=timedelta(hours=1),
        mode="expanding",
    )
    trainer = WalkForwardTrainer(
        split_config=wf_config,
        model_config=LogisticRegressionConfig(max_iter=200, random_state=42),
    )

    evaluation = trainer.train_and_evaluate(panel, holdout_data=splits.holdout_samples)

    assert len(evaluation.folds) == 6
    for fold in evaluation.folds:
        assert fold.val_count == 168
        assert 0.0 <= fold.metrics.accuracy <= 1.0
        assert 0.0 <= fold.metrics.balanced_accuracy <= 1.0
        assert fold.metrics.brier_score >= 0.0
        assert fold.metrics.log_loss >= 0.0

    assert evaluation.holdout_metrics is not None
    assert evaluation.holdout_metrics.sample_count == 336
    assert 0.0 <= evaluation.holdout_metrics.accuracy <= 1.0


def test_baselines_mathematical_consistency() -> None:
    """Majority-class and persistence baseline definitions yield valid bounded metrics."""
    y_true = [1.0, 1.0, 0.0, 1.0, 0.0]
    # If training majority was 1.0:
    y_maj = [1.0, 1.0, 1.0, 1.0, 1.0]
    maj_m = compute_classification_metrics(y_true, y_maj, train_majority_class=1)
    assert maj_m.accuracy == 3.0 / 5.0
    assert maj_m.recall == 1.0
    assert maj_m.specificity == 0.0
    assert maj_m.balanced_accuracy == 0.50

    # Persistence predictions
    y_pers = [1.0, 0.0, 0.0, 1.0, 1.0]
    pers_m = compute_classification_metrics(y_true, y_pers)
    assert 0.0 <= pers_m.accuracy <= 1.0
    assert 0.0 <= pers_m.balanced_accuracy <= 1.0
