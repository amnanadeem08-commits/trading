"""Unit tests for multi-symbol temporal alignment and walk-forward cross-validation.

Verifies:
1. Multi-symbol sample validation, contracts, and timezone UTC enforcement.
2. Composite key uniqueness (symbol_id, timestamp) and DuplicateSymbolTimestampError.
3. Contemporaneous observations (distinct symbols at same timestamp) deterministically sorted.
4. Staggered trading sessions and missing bars preserved point-in-time without synthetic imputation.
5. Market session semantics (continuous Crypto 24/7 vs PSX 09:30-15:30 PKT).
6. Timestamp-indivisible walk-forward cross-validation partitions (no contemporaneous split).
7. Per-symbol dynamic label horizon purging without cross-symbol leakage.
8. Clean symbol isolation in fold indices (train_indices_by_symbol, val_indices_by_symbol).
9. Rolling window and embargo boundary behavior.
10. Deterministic alignment output under arbitrary input shuffling.
11. Leakage prevention: validation outliers do not mutate fitted preprocessing state.
12. End-to-end integration with WalkForwardTrainer and TabularLogisticRegression.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from ml import (
    DuplicateSymbolTimestampError,
    LogisticRegressionConfig,
    MarketCalendarMismatchError,
    MultiSymbolAligner,
    MultiSymbolSample,
    MultiSymbolWalkForwardSplitter,
    StandardScalerPipeline,
    TimeSample,
    WalkForwardConfig,
    WalkForwardTrainer,
    validate_market_session,
)


def _generate_synthetic_multi_symbol_data(
    symbols: list[str] | None = None,
    n_timestamps: int = 40,
    seed: int = 42,
) -> list[MultiSymbolSample]:
    """Generate synthetic multi-symbol panel observations with deterministic features."""
    if symbols is None:
        symbols = ["BTC/USDT", "ETH/USDT"]
    rng = np.random.RandomState(seed)
    base_dt = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    samples: list[MultiSymbolSample] = []
    for t_idx in range(n_timestamps):
        ts = base_dt + timedelta(hours=t_idx)
        for sym_idx, sym in enumerate(symbols):
            feat_1 = float(rng.normal(0.0, 1.0) + sym_idx * 0.5)
            feat_2 = float(rng.normal(1.0, 0.2))
            latent = 0.6 * feat_1 - 0.4 * feat_2 + rng.normal(0.0, 0.1)
            target = 1.0 if latent > 0.0 else 0.0

            s = MultiSymbolSample(
                symbol_id=sym,
                market_id="crypto",
                timestamp=ts,
                label_end_time=ts + timedelta(hours=1),
                features={"feat_mom": feat_1, "feat_vol": feat_2},
                target=target,
                metadata={"synthetic_seed": seed},
            )
            samples.append(s)
    return samples


def test_multi_symbol_sample_validation_and_records() -> None:
    """Verify MultiSymbolSample validation, UTC normalization, and dictionary conversions."""
    naive_ts = datetime(2026, 3, 1, 12, 0)
    sample = MultiSymbolSample(
        symbol_id="ENGRO",
        market_id="psx",
        timestamp=naive_ts,
        label_end_time=naive_ts + timedelta(hours=1),
        features={"f1": 10.5, "f2": -2.3},
        target=1.0,
        metadata={"custom": "info"},
    )

    # 1. Ensure UTC awareness
    assert sample.timestamp.tzinfo == UTC
    assert sample.label_end_time is not None
    assert sample.label_end_time.tzinfo == UTC

    # 2. Check flat dictionary record
    rec = sample.to_record()
    assert rec["symbol_id"] == "ENGRO"
    assert rec["symbol"] == "ENGRO"
    assert rec["market_id"] == "psx"
    assert rec["timestamp"] == sample.timestamp
    assert rec["label_end_time"] == sample.label_end_time
    assert rec["target"] == 1.0
    assert rec["f1"] == 10.5
    assert rec["f2"] == -2.3
    assert rec["custom"] == "info"

    # 3. Check conversion to standard TimeSample
    ts_sample = sample.to_time_sample()
    assert isinstance(ts_sample, TimeSample)
    assert ts_sample.symbol_id == "ENGRO"
    assert ts_sample.market_id == "psx"
    assert ts_sample.timestamp == sample.timestamp
    assert ts_sample.label_end_time == sample.label_end_time
    assert ts_sample.metadata["target"] == 1.0
    assert ts_sample.metadata["f1"] == 10.5


def test_multi_symbol_aligner_dict_input_zero_target_preserved() -> None:
    """Verify dictionary input with target=0.0 preserves target and does not drop to None."""
    ts = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    raw_dict = {
        "symbol_id": "BTC/USDT",
        "timestamp": ts,
        "label_end_time": ts + timedelta(hours=1),
        "target": 0.0,
        "feat_mom": 1.5,
    }
    aligner = MultiSymbolAligner()
    dataset = aligner.align([raw_dict])
    assert len(dataset) == 1
    sample = dataset.samples[0]
    assert sample.target == 0.0
    rec = sample.to_record()
    assert rec["target"] == 0.0


def test_multi_symbol_aligner_duplicate_raises() -> None:
    """Verify duplicate (symbol_id, timestamp) raises DuplicateSymbolTimestampError."""
    ts = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    s1 = MultiSymbolSample(
        symbol_id="BTC/USDT",
        timestamp=ts,
        features={"f": 1.0},
    )
    s2 = MultiSymbolSample(
        symbol_id="BTC/USDT",
        timestamp=ts,
        features={"f": 2.0},
    )

    aligner = MultiSymbolAligner()
    with pytest.raises(DuplicateSymbolTimestampError) as exc_info:
        aligner.align([s1, s2])

    assert "BTC/USDT" in str(exc_info.value)
    assert ts.isoformat() in str(exc_info.value)


def test_multi_symbol_aligner_distinct_symbols_same_timestamp() -> None:
    """Distinct symbols at identical timestamp are aligned and deterministically sorted."""
    ts = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    s_eth = MultiSymbolSample(
        symbol_id="ETH/USDT",
        timestamp=ts,
        features={"f": 2.0},
    )
    s_btc = MultiSymbolSample(
        symbol_id="BTC/USDT",
        timestamp=ts,
        features={"f": 1.0},
    )
    s_sol = MultiSymbolSample(
        symbol_id="SOL/USDT",
        timestamp=ts,
        features={"f": 3.0},
    )

    # Pass in shuffled order
    aligner = MultiSymbolAligner()
    dataset = aligner.align([s_eth, s_sol, s_btc])

    assert dataset.total_samples == 3
    assert len(dataset) == 3
    assert len(dataset.unique_timestamps) == 1
    assert dataset.symbols == ("BTC/USDT", "ETH/USDT", "SOL/USDT")

    # Sequence sorted alphabetically by symbol_id for same timestamp
    assert dataset.samples[0].symbol_id == "BTC/USDT"
    assert dataset.samples[1].symbol_id == "ETH/USDT"
    assert dataset.samples[2].symbol_id == "SOL/USDT"

    # Global sequence indices cleanly set
    assert [s.index for s in dataset.samples] == [0, 1, 2]


def test_multi_symbol_aligner_missing_bars_and_liquidity_gaps() -> None:
    """Missing observations across symbols are preserved point-in-time without imputation."""
    base_dt = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t0 = base_dt
    t1 = base_dt + timedelta(hours=1)
    t2 = base_dt + timedelta(hours=2)
    t3 = base_dt + timedelta(hours=3)

    # Symbol A has bars at T0, T1, T3 (missing T2)
    # Symbol B has bars at T0, T2, T3 (missing T1)
    samples = [
        MultiSymbolSample(symbol_id="A", timestamp=t0, features={"p": 10.0}),
        MultiSymbolSample(symbol_id="A", timestamp=t1, features={"p": 11.0}),
        MultiSymbolSample(symbol_id="A", timestamp=t3, features={"p": 12.0}),
        MultiSymbolSample(symbol_id="B", timestamp=t0, features={"p": 20.0}),
        MultiSymbolSample(symbol_id="B", timestamp=t2, features={"p": 21.0}),
        MultiSymbolSample(symbol_id="B", timestamp=t3, features={"p": 22.0}),
    ]

    aligner = MultiSymbolAligner()
    dataset = aligner.align(samples)

    # 6 total samples, 4 unique timestamps
    assert dataset.total_samples == 6
    assert len(dataset.unique_timestamps) == 4
    assert dataset.unique_timestamps == (t0, t1, t2, t3)

    # Check composition per timestamp
    by_ts: dict[datetime, list[str]] = {}
    for s in dataset.samples:
        by_ts.setdefault(s.timestamp, []).append(s.symbol_id)

    assert by_ts[t0] == ["A", "B"]
    assert by_ts[t1] == ["A"]  # B is unobserved; NOT forward-filled
    assert by_ts[t2] == ["B"]  # A is unobserved; NOT forward-filled
    assert by_ts[t3] == ["A", "B"]


def test_market_session_validation() -> None:
    """Verify market session rules for continuous Crypto 24/7 vs PSX business hours."""
    # 1. PSX weekday session hours: Mon-Fri 09:30 - 15:30 PKT (Asia/Karachi UTC+5)
    # 2026-01-05 is a Monday. 10:00 PKT == 05:00 UTC.
    psx_valid = datetime(2026, 1, 5, 5, 0, tzinfo=UTC)
    assert validate_market_session(psx_valid, "psx") is True

    # PSX before open: 08:30 PKT == 03:30 UTC
    psx_early = datetime(2026, 1, 5, 3, 30, tzinfo=UTC)
    assert validate_market_session(psx_early, "psx") is False
    with pytest.raises(MarketCalendarMismatchError) as exc_early:
        validate_market_session(psx_early, "psx", raise_on_error=True)
    assert "outside PSX session hours" in str(exc_early.value)

    # PSX after close: 16:00 PKT == 11:00 UTC
    psx_late = datetime(2026, 1, 5, 11, 0, tzinfo=UTC)
    assert validate_market_session(psx_late, "psx") is False
    with pytest.raises(MarketCalendarMismatchError) as exc_late:
        validate_market_session(psx_late, "psx", raise_on_error=True)
    assert "outside PSX session hours" in str(exc_late.value)

    # PSX weekend: 2026-01-10 is a Saturday
    psx_weekend = datetime(2026, 1, 10, 6, 0, tzinfo=UTC)
    assert validate_market_session(psx_weekend, "psx") is False
    with pytest.raises(MarketCalendarMismatchError) as exc_wk:
        validate_market_session(psx_weekend, "psx", raise_on_error=True)
    assert "closed on weekends" in str(exc_wk.value)

    # 2. Crypto 24/7 continuous: any day/time is valid
    crypto_weekend = datetime(2026, 1, 10, 3, 0, tzinfo=UTC)
    assert validate_market_session(crypto_weekend, "crypto") is True

    # 3. Aligner with strict session validation
    aligner_strict = MultiSymbolAligner(validate_market_hours=True)
    with pytest.raises(MarketCalendarMismatchError):
        aligner_strict.align(
            [
                MultiSymbolSample(symbol_id="LUCK", market_id="psx", timestamp=psx_weekend),
            ]
        )


def test_multi_symbol_walk_forward_timestamp_indivisibility() -> None:
    """Split boundaries must keep all contemporaneous observations at timestamp T together."""
    # 2 symbols across 30 timestamps
    samples = _generate_synthetic_multi_symbol_data(
        symbols=["BTC/USDT", "ETH/USDT"],
        n_timestamps=30,
        seed=123,
    )
    aligner = MultiSymbolAligner()
    dataset = aligner.align(samples)

    config = WalkForwardConfig(
        min_train_size=10,
        val_size=5,
        step_size=5,
        n_folds=3,
        purge_overlap_strict=True,
    )
    splitter = MultiSymbolWalkForwardSplitter(config)
    result = splitter.split(dataset)

    assert len(result.folds) == 3

    for fold in result.folds:
        train_samples = [dataset.samples[i] for i in fold.train_indices]
        val_samples = [dataset.samples[i] for i in fold.val_indices]

        train_ts = {s.timestamp for s in train_samples}
        val_ts = {s.timestamp for s in val_samples}

        # CRITICAL: Train and validation timestamps must be completely disjoint
        intersection = train_ts.intersection(val_ts)
        assert len(intersection) == 0, (
            f"Fold {fold.fold_index} leaked contemporaneous timestamps: {intersection}"
        )

        # Chronological boundary: max train timestamp strictly precedes min val timestamp
        assert max(train_ts) < min(val_ts)

        # All symbols present at timestamp T must be in the same partition
        for ts in val_ts:
            contemporaneous = [s.index for s in dataset.samples if s.timestamp == ts]
            for idx in contemporaneous:
                assert idx in fold.val_indices, (
                    f"Observation {idx} at timestamp {ts} missing from validation partition"
                )


def test_multi_symbol_walk_forward_purging_per_symbol() -> None:
    """Overlapping label horizons must be purged per observation without cross-symbol leakage."""
    base_dt = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t0 = base_dt
    t1 = base_dt + timedelta(hours=1)
    val_start = base_dt + timedelta(hours=2)
    val_end = base_dt + timedelta(hours=3)

    # At T1:
    # Symbol A has 2-hour horizon (label_end = T1 + 2h = T3 > val_start -> MUST PURGE)
    # Symbol B has 30-min horizon (label_end = T1 + 30m < val_start -> MUST KEEP)
    samples = [
        # T0 (train)
        MultiSymbolSample(
            symbol_id="A",
            timestamp=t0,
            label_end_time=t1,
            features={"f": 1.0},
        ),
        MultiSymbolSample(
            symbol_id="B",
            timestamp=t0,
            label_end_time=t1,
            features={"f": 2.0},
        ),
        # T1 (candidate train)
        MultiSymbolSample(
            symbol_id="A",
            timestamp=t1,
            label_end_time=t1 + timedelta(hours=2),  # overlaps with val_start!
            features={"f": 3.0},
        ),
        MultiSymbolSample(
            symbol_id="B",
            timestamp=t1,
            label_end_time=t1 + timedelta(minutes=30),  # resolves before val_start!
            features={"f": 4.0},
        ),
        # T2 (val_start)
        MultiSymbolSample(
            symbol_id="A",
            timestamp=val_start,
            label_end_time=val_start + timedelta(hours=1),
            features={"f": 5.0},
        ),
        MultiSymbolSample(
            symbol_id="B",
            timestamp=val_start,
            label_end_time=val_start + timedelta(hours=1),
            features={"f": 6.0},
        ),
        # T3 (val_end)
        MultiSymbolSample(
            symbol_id="A",
            timestamp=val_end,
            label_end_time=val_end + timedelta(hours=1),
            features={"f": 7.0},
        ),
        MultiSymbolSample(
            symbol_id="B",
            timestamp=val_end,
            label_end_time=val_end + timedelta(hours=1),
            features={"f": 8.0},
        ),
    ]

    aligner = MultiSymbolAligner()
    dataset = aligner.align(samples)

    config = WalkForwardConfig(
        min_train_size=2,
        val_size=2,
        purge_overlap_strict=True,
        enforce_min_train_after_purge=False,
    )
    splitter = MultiSymbolWalkForwardSplitter(config)
    result = splitter.split(dataset)

    assert len(result.folds) == 1
    fold = result.folds[0]

    # Symbol A at T1 (index 2) must be purged
    # Symbol B at T1 (index 3) must NOT be purged
    purged_samples = [dataset.samples[i] for i in fold.purged_indices]
    assert len(purged_samples) == 1
    assert purged_samples[0].symbol_id == "A"
    assert purged_samples[0].timestamp == t1

    clean_train_samples = [dataset.samples[i] for i in fold.train_indices]
    clean_sym_t1 = [s.symbol_id for s in clean_train_samples if s.timestamp == t1]
    assert clean_sym_t1 == ["B"]


def test_multi_symbol_walk_forward_symbol_isolation_in_folds() -> None:
    """Verify fold indices by symbol cleanly partition observations."""
    samples = _generate_synthetic_multi_symbol_data(
        symbols=["BTC", "ETH", "SOL"],
        n_timestamps=25,
        seed=777,
    )
    aligner = MultiSymbolAligner()
    dataset = aligner.align(samples)

    config = WalkForwardConfig(
        min_train_size=10,
        val_size=5,
        step_size=5,
        n_folds=2,
    )
    splitter = MultiSymbolWalkForwardSplitter(config)
    result = splitter.split(dataset)

    for fold in result.folds:
        # Check train_indices_by_symbol
        all_train_from_syms: list[int] = []
        for sym, idx_list in fold.train_indices_by_symbol.items():
            for i in idx_list:
                assert dataset.samples[i].symbol_id == sym
            all_train_from_syms.extend(idx_list)

        assert sorted(all_train_from_syms) == sorted(fold.train_indices)

        # Check val_indices_by_symbol
        all_val_from_syms: list[int] = []
        for sym, idx_list in fold.val_indices_by_symbol.items():
            for i in idx_list:
                assert dataset.samples[i].symbol_id == sym
            all_val_from_syms.extend(idx_list)

        assert sorted(all_val_from_syms) == sorted(fold.val_indices)


def test_multi_symbol_walk_forward_rolling_and_embargo() -> None:
    """Verify rolling window constraints and post-validation embargo."""
    base_dt = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    timestamps = [base_dt + timedelta(hours=i) for i in range(20)]

    samples: list[MultiSymbolSample] = []
    for ts in timestamps:
        for sym in ["BTC", "ETH"]:
            samples.append(
                MultiSymbolSample(
                    symbol_id=sym,
                    timestamp=ts,
                    label_end_time=ts + timedelta(hours=1),
                    features={"f": 1.0},
                )
            )

    aligner = MultiSymbolAligner()
    dataset = aligner.align(samples)

    # Rolling window of max 5 timestamps, val_size=3, embargo=2 hours
    config = WalkForwardConfig(
        mode="rolling",
        min_train_size=4,
        max_train_size=5,
        val_size=3,
        step_size=3,
        n_folds=2,
        embargo=timedelta(hours=2),
    )
    splitter = MultiSymbolWalkForwardSplitter(config)
    result = splitter.split(dataset)

    assert len(result.folds) == 2
    for fold in result.folds:
        train_samples = [dataset.samples[i] for i in fold.train_indices]
        train_ts = {s.timestamp for s in train_samples}
        assert len(train_ts) <= 5, "Rolling window exceeded max_train_size timestamps"

        # Check embargo indices
        if fold.embargoed_indices:
            val_samples = [dataset.samples[i] for i in fold.val_indices]
            val_end_t = max(s.timestamp for s in val_samples)
            for emb_idx in fold.embargoed_indices:
                emb_sample = dataset.samples[emb_idx]
                assert emb_sample.timestamp > val_end_t
                assert emb_sample.timestamp < val_end_t + timedelta(hours=2)


def test_deterministic_alignment_across_runs_with_shuffling() -> None:
    """Alignment order is 100% deterministic regardless of input permutation."""
    raw_samples = _generate_synthetic_multi_symbol_data(
        symbols=["BTC/USDT", "ETH/USDT", "PAXG/USDT"],
        n_timestamps=20,
        seed=999,
    )
    aligner = MultiSymbolAligner()
    reference_ds = aligner.align(raw_samples)
    ref_records = reference_ds.to_records()

    # Repeat 5 times with different random shuffles of the input samples
    for seed in [1, 42, 100, 2026, 9999]:
        shuffled = list(raw_samples)
        random.Random(seed).shuffle(shuffled)
        shuffled_ds = aligner.align(shuffled)
        shuffled_records = shuffled_ds.to_records()

        assert shuffled_ds.unique_timestamps == reference_ds.unique_timestamps
        assert shuffled_ds.symbols == reference_ds.symbols
        assert len(shuffled_records) == len(ref_records)

        for i in range(len(ref_records)):
            assert shuffled_records[i]["symbol_id"] == ref_records[i]["symbol_id"]
            assert shuffled_records[i]["timestamp"] == ref_records[i]["timestamp"]
            assert shuffled_records[i]["feat_mom"] == ref_records[i]["feat_mom"]
            assert shuffled_records[i]["index"] == ref_records[i]["index"]


def test_future_data_leakage_validation_outlier_isolation() -> None:
    """Extreme validation partition outliers must not mutate fitted training statistics."""
    samples = _generate_synthetic_multi_symbol_data(
        symbols=["BTC", "ETH"],
        n_timestamps=20,
        seed=42,
    )
    aligner = MultiSymbolAligner()
    dataset = aligner.align(samples)

    config = WalkForwardConfig(min_train_size=10, val_size=5, n_folds=1)
    splitter = MultiSymbolWalkForwardSplitter(config)
    result = splitter.split(dataset)
    fold = result.folds[0]

    # Baseline fit on training records
    records_clean = dataset.to_records()
    train_records_clean = [records_clean[i] for i in fold.train_indices]

    pipeline = StandardScalerPipeline()
    pipeline.fit_transform(train_records_clean)
    fitted_means = {k: v.mean for k, v in pipeline.state.columns.items()}
    fitted_stds = {k: v.std for k, v in pipeline.state.columns.items()}

    # Inject extreme 1e9 outlier into validation records
    records_corrupted = dataset.to_records()
    for val_idx in fold.val_indices:
        records_corrupted[val_idx]["feat_mom"] = 1e9
        records_corrupted[val_idx]["feat_vol"] = 1e9

    # Re-extract training records and re-fit
    train_records_after = [records_corrupted[i] for i in fold.train_indices]
    pipeline_after = StandardScalerPipeline()
    pipeline_after.fit_transform(train_records_after)

    # CRITICAL: Training statistics must be completely identical
    assert {k: v.mean for k, v in pipeline_after.state.columns.items()} == fitted_means
    assert {k: v.std for k, v in pipeline_after.state.columns.items()} == fitted_stds
    assert pipeline_after.state.train_hash == pipeline.state.train_hash


def test_walk_forward_trainer_multi_symbol_end_to_end() -> None:
    """End-to-end integration: WalkForwardTrainer with multi-symbol dataset and baseline."""
    samples = _generate_synthetic_multi_symbol_data(
        symbols=["BTC/USDT", "ETH/USDT"],
        n_timestamps=35,
        seed=555,
    )
    aligner = MultiSymbolAligner()
    dataset = aligner.align(samples)

    split_config = WalkForwardConfig(
        min_train_size=15,
        val_size=5,
        step_size=5,
        n_folds=2,
        purge_overlap_strict=True,
    )
    model_config = LogisticRegressionConfig(
        max_iter=200,
        l2_penalty=1e-4,
        random_state=42,
    )
    trainer = WalkForwardTrainer(
        split_config=split_config,
        model_config=model_config,
    )

    eval_result = trainer.train_and_evaluate(dataset)

    # Verify fold metrics and aggregate metrics
    assert len(eval_result.folds) == 2
    assert 0.0 <= eval_result.mean_accuracy <= 1.0
    assert 0.0 <= eval_result.mean_balanced_accuracy <= 1.0
    assert 0.0 <= eval_result.mean_f1 <= 1.0
    assert "true_positives" in eval_result.cumulative_confusion_matrix

    # Verify fold summaries
    for f in eval_result.folds:
        assert f.train_count > 0
        assert f.val_count > 0
        assert f.metrics.accuracy >= 0.0
        assert "feat_mom" in f.weights_summary
        assert "feat_vol" in f.weights_summary
        assert "__intercept__" in f.weights_summary
