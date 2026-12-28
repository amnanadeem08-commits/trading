"""Comprehensive unit tests for purged walk-forward cross-validation splitter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from ml.validation import (
    DataLeakageError,
    DuplicateTimestampError,
    InsufficientDataError,
    InvalidSplitConfigError,
    LabelHorizonError,
    NonChronologicalDataError,
    PurgedWalkForwardSplitter,
    TimeSample,
    WalkForwardConfig,
    WalkForwardFold,
    normalize_samples,
    validate_fold_leakage,
)


def _make_hourly_samples(
    n: int,
    *,
    start: datetime | None = None,
    horizon_hours: int = 1,
) -> tuple[TimeSample, ...]:
    """Helper to generate n consecutive hourly TimeSamples."""
    base = start or datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    samples: list[TimeSample] = []
    horizon = timedelta(hours=horizon_hours)
    for i in range(n):
        ts = base + timedelta(hours=i)
        samples.append(
            TimeSample(
                index=i,
                timestamp=ts,
                label_end_time=ts + horizon,
                sample_id=f"hourly_{i:04d}",
                metadata={"close": 100.0 + i},
            )
        )
    return tuple(samples)


# ---------------------------------------------------------------------------
# Test 1: Basic expanding-window splits
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_basic_expanding_window_splits() -> None:
    # 100 hourly samples, horizon = 2 hours
    samples = _make_hourly_samples(100, horizon_hours=2)
    config = WalkForwardConfig(
        min_train_size=40,
        val_size=20,
        step_size=20,
        n_folds=3,
        mode="expanding",
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(samples)

    assert result.n_folds == 3
    assert result.total_samples == 100

    # Fold 0: val [40, 60). val_start = 2026-01-02 16:00 (hour 40).
    # Candidate train: [0, 40). Sample 39 has timestamp hour 39, label_end = hour 41 > 40 -> purged!
    # Sample 38 has timestamp hour 38, label_end = hour 40 <= 40 -> kept!
    fold0 = result.folds[0]
    assert fold0.fold_index == 0
    assert fold0.val_indices == tuple(range(40, 60))
    assert fold0.purged_indices == (39,)
    assert fold0.train_indices == tuple(range(0, 39))
    assert fold0.train_size == 39
    assert fold0.val_size == 20

    # Fold 1: val [60, 80). Candidate train: [0, 60). Purged: sample 59.
    fold1 = result.folds[1]
    assert fold1.fold_index == 1
    assert fold1.val_indices == tuple(range(60, 80))
    assert fold1.purged_indices == (59,)
    assert fold1.train_indices == tuple(range(0, 59))
    assert fold1.train_size == 59

    # Fold 2: val [80, 100). Candidate train: [0, 80). Purged: sample 79.
    fold2 = result.folds[2]
    assert fold2.fold_index == 2
    assert fold2.val_indices == tuple(range(80, 100))
    assert fold2.purged_indices == (79,)
    assert fold2.train_indices == tuple(range(0, 79))
    assert fold2.train_size == 79

    # Expanding window invariant: training size strictly increases
    assert fold0.train_size < fold1.train_size < fold2.train_size


# ---------------------------------------------------------------------------
# Test 2: Rolling-window maximum training size
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_rolling_window_max_training_size() -> None:
    samples = _make_hourly_samples(100, horizon_hours=1)
    # Rolling window with max_train_size = 30
    config = WalkForwardConfig(
        min_train_size=30,
        max_train_size=30,
        val_size=20,
        step_size=20,
        n_folds=3,
        mode="rolling",
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(samples)

    assert result.n_folds == 3

    # Fold 0: val [30, 50). Candidate train: [0, 30).
    fold0 = result.folds[0]
    assert fold0.val_indices == tuple(range(30, 50))
    assert len(fold0.train_indices) <= 30
    assert fold0.train_indices[0] == 0

    # Fold 1: val [50, 70). Candidate train: [20, 50).
    fold1 = result.folds[1]
    assert fold1.val_indices == tuple(range(50, 70))
    assert len(fold1.train_indices) <= 30
    assert fold1.train_indices[0] == 20
    assert 0 not in fold1.train_indices  # Older samples rolled out!

    # Fold 2: val [70, 90). Candidate train: [40, 70).
    fold2 = result.folds[2]
    assert fold2.val_indices == tuple(range(70, 90))
    assert len(fold2.train_indices) <= 30
    assert fold2.train_indices[0] == 40


# ---------------------------------------------------------------------------
# Test 3: Purging overlapping 1-hour and 24-hour label horizons
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_purging_overlapping_horizons_1h_and_24h() -> None:
    # Part A: 1-hour horizon on hourly bars
    samples_1h = _make_hourly_samples(50, horizon_hours=1)
    config_1h = WalkForwardConfig(
        min_train_size=20,
        val_size=10,
        n_folds=1,
        purge_overlap_strict=True,  # label_end >= val_start purges
        enforce_min_train_after_purge=False,
    )
    res_1h = PurgedWalkForwardSplitter(config_1h).split(samples_1h)
    fold_1h = res_1h.folds[0]
    # Sample 19 at hour 19 has label_end = hour 20. Val starts at hour 20.
    # With strict purge (label_end >= val_start), sample 19 is purged!
    assert 19 in fold_1h.purged_indices
    assert 19 not in fold_1h.train_indices

    # Part B: 24-hour horizon on hourly bars
    # With a 24-hour horizon, sample at hour 20 - 24h = hour -4
    # (all samples up to 19 overlap hour 20)
    samples_24h = _make_hourly_samples(100, horizon_hours=24)
    config_24h = WalkForwardConfig(
        min_train_size=20,
        val_size=20,
        n_folds=1,
        enforce_min_train_after_purge=False,
    )
    res_24h = PurgedWalkForwardSplitter(config_24h).split(samples_24h)
    fold_24h = res_24h.folds[0]
    # Val starts at index 20 (timestamp hour 20).
    # Any sample i whose timestamp + 24h > hour 20 must be purged!
    # Since all samples 0..19 have timestamps 0..19, their label ends are 24..43 > 20!
    # Therefore, ALL candidate samples 0..19 are purged!
    assert len(fold_24h.purged_indices) == 20
    assert len(fold_24h.train_indices) == 0

    # Part C: Sufficient training data to survive 24h purge
    # If candidate train has 60 samples [0, 60), val starts at 60 (hour 60):
    # Samples with timestamp + 24h > 60 => timestamp > 36 => samples 37..59 are purged (23 samples).
    # Samples 0..36 have timestamp <= 36 => timestamp + 24h <= 60 => kept!
    samples_120 = _make_hourly_samples(120, horizon_hours=24)
    res_60 = PurgedWalkForwardSplitter(
        WalkForwardConfig(
            min_train_size=30,
            val_size=20,
            n_folds=1,
            step_size=20,
            enforce_min_train_after_purge=False,
        )
    ).split(samples_120)
    # Verify that the purge boundary formula is exact:
    for fold in res_60.folds:
        for p_idx in fold.purged_indices:
            le_p = samples_120[p_idx].label_end_time
            assert le_p is not None
            assert le_p > fold.val_start
        for t_idx in fold.train_indices:
            le_t = samples_120[t_idx].label_end_time
            assert le_t is not None
            assert le_t <= fold.val_start


# ---------------------------------------------------------------------------
# Test 4: Irregular timestamps and non-hourly data
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_irregular_timestamps_and_non_hourly_data() -> None:
    # Irregular intervals: 5 min, 12 min, 45 min, 3 hours, weekend gap
    base = datetime(2026, 3, 1, 9, 15, tzinfo=UTC)
    minute_offsets = [
        0,
        5,
        17,
        30,
        45,
        90,
        150,
        210,
        300,
        420,
        600,
        800,
        1000,
        1440,
        2000,
        2880,
        4320,
        5000,
        6000,
        7200,
        8000,
        8500,
        9000,
        9500,
        10000,
    ]
    samples: list[TimeSample] = []
    # Horizon of 2 hours (120 minutes)
    horizon = timedelta(hours=2)
    for idx, mins in enumerate(minute_offsets):
        ts = base + timedelta(minutes=mins)
        samples.append(
            TimeSample(
                index=idx,
                timestamp=ts,
                label_end_time=ts + horizon,
                sample_id=f"irreg_{idx}",
            )
        )

    config = WalkForwardConfig(
        min_train_size=10,
        val_size=5,
        n_folds=2,
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(samples)

    assert result.n_folds == 2
    for fold in result.folds:
        # Verify purging strictly followed wall-clock timestamps, not bar counts
        val_start = fold.val_start
        for p_idx in fold.purged_indices:
            le_p = samples[p_idx].label_end_time
            assert le_p is not None
            assert le_p > val_start
        for t_idx in fold.train_indices:
            le_t = samples[t_idx].label_end_time
            assert le_t is not None
            assert le_t <= val_start


# ---------------------------------------------------------------------------
# Test 5: Embargo boundaries
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_embargo_boundaries() -> None:
    # 50 hourly samples
    samples = _make_hourly_samples(50, horizon_hours=1)
    # Fold test size = 5, embargo = 4 hours
    config = WalkForwardConfig(
        min_train_size=20,
        val_size=10,
        test_size=5,
        embargo=timedelta(hours=4),
        n_folds=1,
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(samples)

    fold = result.folds[0]
    assert fold.val_indices == tuple(range(20, 30))
    val_end_time = samples[29].timestamp
    embargo_cutoff = val_end_time + timedelta(hours=4)

    # Samples 30, 31, 32 fall strictly within the 4-hour window [hour 29, hour 33)
    assert len(fold.embargoed_indices) == 3
    assert fold.embargoed_indices == (30, 31, 32)

    # Test indices start strictly after embargo: 33, 34, 35, 36, 37
    assert fold.test_indices == (33, 34, 35, 36, 37)
    assert samples[fold.test_indices[0]].timestamp >= embargo_cutoff


# ---------------------------------------------------------------------------
# Test 6: Chronological ordering and partition disjointness
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_chronological_ordering_and_partition_disjointness() -> None:
    samples = _make_hourly_samples(80, horizon_hours=2)
    config = WalkForwardConfig(
        min_train_size=30,
        val_size=15,
        test_size=10,
        embargo=timedelta(hours=2),
        n_folds=2,
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(samples)

    for fold in result.folds:
        train_s = set(fold.train_indices)
        val_s = set(fold.val_indices)
        test_s = set(fold.test_indices or ())
        purged_s = set(fold.purged_indices)
        embargoed_s = set(fold.embargoed_indices)

        # Pairwise disjointness
        assert train_s.isdisjoint(val_s)
        assert train_s.isdisjoint(test_s)
        assert val_s.isdisjoint(test_s)
        assert train_s.isdisjoint(purged_s)
        assert test_s.isdisjoint(embargoed_s)

        # Chronological ordering of boundary timestamps
        assert fold.train_start is not None
        assert fold.train_end is not None
        assert fold.val_start is not None
        assert fold.val_end is not None
        assert fold.test_start is not None
        assert fold.test_end is not None

        assert fold.train_start <= fold.train_end
        assert fold.train_end < fold.val_start
        assert fold.val_start <= fold.val_end
        assert fold.val_end < fold.test_start
        assert fold.test_start <= fold.test_end


# ---------------------------------------------------------------------------
# Test 7: No label leakage between training, validation, and final test
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_no_label_leakage_between_train_val_and_final_test() -> None:
    samples = _make_hourly_samples(100, horizon_hours=4)
    config = WalkForwardConfig(
        min_train_size=30,
        val_size=20,
        final_test_size=20,
        n_folds=2,
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(samples)

    assert result.final_test_indices == tuple(range(80, 100))
    final_test_start = samples[80].timestamp

    for fold in result.folds:
        # Zero training indices in final test
        for t_idx in fold.train_indices:
            assert t_idx < 80
            le_t = samples[t_idx].label_end_time
            assert le_t is not None
            assert le_t <= fold.val_start
            assert le_t < final_test_start

        # Zero validation indices in final test
        for v_idx in fold.val_indices:
            assert v_idx < 80
            assert samples[v_idx].timestamp < final_test_start


# ---------------------------------------------------------------------------
# Test 8: Insufficient data and invalid configuration
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_insufficient_data_and_invalid_configuration() -> None:
    samples = _make_hourly_samples(20)

    # Empty samples
    with pytest.raises(InsufficientDataError):
        PurgedWalkForwardSplitter(WalkForwardConfig(min_train_size=5, val_size=5)).split([])

    # Insufficient samples for 1 fold
    with pytest.raises(InsufficientDataError):
        PurgedWalkForwardSplitter(WalkForwardConfig(min_train_size=15, val_size=10)).split(samples)

    # Invalid max_train_size < min_train_size
    with pytest.raises(InvalidSplitConfigError):
        WalkForwardConfig(min_train_size=20, max_train_size=10, val_size=5)

    # final_test_size >= total samples
    with pytest.raises(InsufficientDataError):
        PurgedWalkForwardSplitter(
            WalkForwardConfig(min_train_size=5, val_size=5, final_test_size=20)
        ).split(samples)

    # enforce_min_train_after_purge raises when purge drops train count below min
    samples_long = _make_hourly_samples(30, horizon_hours=10)
    splitter_strict = PurgedWalkForwardSplitter(
        WalkForwardConfig(
            min_train_size=20,
            val_size=10,
            enforce_min_train_after_purge=True,
        )
    )
    with pytest.raises(InsufficientDataError, match="Training sample count dropped"):
        splitter_strict.split(samples_long)


# ---------------------------------------------------------------------------
# Test 9: Duplicate and invalid timestamps
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_duplicate_and_invalid_timestamps() -> None:
    base = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    horizon = timedelta(hours=1)

    # Duplicate timestamps with default policy="raise"
    dup_samples = [
        TimeSample(index=0, timestamp=base, label_end_time=base + horizon),
        TimeSample(index=1, timestamp=base, label_end_time=base + horizon),
    ]
    with pytest.raises(DuplicateTimestampError):
        normalize_samples(dup_samples)

    # Duplicate timestamps with policy="allow"
    cfg_allow = WalkForwardConfig(min_train_size=1, val_size=1, duplicate_timestamp_policy="allow")
    res_allow = normalize_samples(dup_samples, config=cfg_allow)
    assert len(res_allow) == 2

    # Duplicate timestamps with policy="drop_duplicates"
    cfg_drop = WalkForwardConfig(
        min_train_size=1, val_size=1, duplicate_timestamp_policy="drop_duplicates"
    )
    res_drop = normalize_samples(dup_samples, config=cfg_drop)
    assert len(res_drop) == 1

    # Non-chronological timestamps
    non_chrono = [
        TimeSample(
            index=0, timestamp=base + timedelta(hours=1), label_end_time=base + timedelta(hours=2)
        ),
        TimeSample(index=1, timestamp=base, label_end_time=base + timedelta(hours=1)),
    ]
    with pytest.raises(NonChronologicalDataError):
        normalize_samples(non_chrono)

    # Negative label horizon (label_end before observation)
    neg_horizon = [
        TimeSample(index=0, timestamp=base, label_end_time=base - timedelta(hours=1)),
    ]
    with pytest.raises(LabelHorizonError):
        normalize_samples(neg_horizon)

    # Missing label horizon without config fallback
    missing_horizon = [{"timestamp": base}]
    with pytest.raises(LabelHorizonError, match="has no explicit label_end_time"):
        normalize_samples(missing_horizon)


# ---------------------------------------------------------------------------
# Test 10: Deterministic splits across repeated runs
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_deterministic_splits_across_repeated_runs() -> None:
    samples = _make_hourly_samples(60, horizon_hours=3)
    config = WalkForwardConfig(
        min_train_size=25,
        val_size=15,
        step_size=10,
        n_folds=2,
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)

    res1 = splitter.split(samples)
    res2 = splitter.split(samples)
    res3 = splitter.split(samples)

    assert res1.n_folds == res2.n_folds == res3.n_folds == 2

    for f1, f2, f3 in zip(res1.folds, res2.folds, res3.folds, strict=True):
        assert f1.train_indices == f2.train_indices == f3.train_indices
        assert f1.val_indices == f2.val_indices == f3.val_indices
        assert f1.purged_indices == f2.purged_indices == f3.purged_indices
        assert f1.train_start == f2.train_start == f3.train_start
        assert f1.val_end == f2.val_end == f3.val_end


# ---------------------------------------------------------------------------
# Test 11: Correct alignment of returned sample indices with source records
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_alignment_with_source_records() -> None:
    base = datetime(2026, 5, 1, 0, 0, tzinfo=UTC)
    records = [
        {
            "id": f"REC_{i:03d}",
            "timestamp": base + timedelta(hours=i),
            "close": 1000.0 + i * 5.0,
            "horizon": timedelta(hours=2),
        }
        for i in range(50)
    ]

    config = WalkForwardConfig(
        min_train_size=20,
        val_size=10,
        n_folds=1,
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(records)

    fold = result.folds[0]
    for idx in fold.train_indices:
        assert fold.train_sample_ids[fold.train_indices.index(idx)] == f"REC_{idx:03d}"
        assert records[idx]["id"] == f"REC_{idx:03d}"

    for idx in fold.val_indices:
        assert fold.val_sample_ids[fold.val_indices.index(idx)] == f"REC_{idx:03d}"
        assert records[idx]["id"] == f"REC_{idx:03d}"


# ---------------------------------------------------------------------------
# Test 12: Deliberately constructed leakage case that must be excluded
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_deliberate_leakage_case_excluded_and_caught() -> None:
    base = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    # 30 samples.
    # Normal samples have horizon of 1 hour.
    # Sample 19 (the last candidate training sample before validation at index 20)
    # is given an artificial 48-HOUR horizon that extends deep into the validation window!
    samples: list[TimeSample] = []
    for i in range(30):
        ts = base + timedelta(hours=i)
        horizon = timedelta(hours=48) if i == 19 else timedelta(hours=1)

        samples.append(
            TimeSample(
                index=i,
                timestamp=ts,
                label_end_time=ts + horizon,
                sample_id=f"leak_test_{i:02d}",
            )
        )

    config = WalkForwardConfig(
        min_train_size=20,
        val_size=10,
        n_folds=1,
        enforce_min_train_after_purge=False,
    )
    splitter = PurgedWalkForwardSplitter(config)
    result = splitter.split(samples)
    fold = result.folds[0]

    # Verification 1: The splitter MUST have purged sample 19!
    assert 19 in fold.purged_indices
    assert 19 not in fold.train_indices

    # Verification 2: validate_fold_leakage succeeds on the clean fold
    validate_fold_leakage(fold, samples, config=config)

    # Verification 3: If sample 19 is deliberately forced into training,
    # validate_fold_leakage MUST catch the leak and raise DataLeakageError!
    leaky_fold = WalkForwardFold(
        fold_index=0,
        train_indices=(*fold.train_indices, 19),  # Inject leaky sample 19!
        val_indices=fold.val_indices,
        purged_indices=(),
        val_start=fold.val_start,
        val_end=fold.val_end,
    )
    with pytest.raises(DataLeakageError, match=r"overlaps val_start.*Sample must be purged"):
        validate_fold_leakage(leaky_fold, samples, config=config)
