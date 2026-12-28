"""Focused unit tests for stateful feature preprocessing and leakage prevention."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from ml import (
    ConstantFeatureColumnError,
    IdentityFeaturePipeline,
    InvalidFitPartitionError,
    MinMaxScalerPipeline,
    MissingFeatureColumnError,
    MissingFeatureValueError,
    NonFiniteFeatureError,
    PreprocessingConfig,
    PurgedWalkForwardSplitter,
    RobustScalerPipeline,
    StandardScalerPipeline,
    TimeSample,
    UnexpectedFeatureColumnError,
    UnfittedPipelineError,
    WalkForwardConfig,
    fit_fold_pipeline,
    transform_fold,
)


def _make_sample_records(
    n: int,
    *,
    base_val: float = 100.0,
    step: float = 1.0,
) -> list[dict[str, Any]]:
    """Helper to generate synthetic feature records."""
    base_dt = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    records: list[dict[str, Any]] = []
    for i in range(n):
        records.append(
            {
                "sample_id": f"s_{i:03d}",
                "timestamp": base_dt + timedelta(hours=i),
                "price": base_val + i * step,
                "volume": 1000.0 + i * 10.0,
            }
        )
    return records


# ---------------------------------------------------------------------------
# Test 1: Scaler statistics equal statistics calculated from training records only
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_scaler_statistics_equal_training_only() -> None:
    records = _make_sample_records(20, base_val=10.0, step=2.0)
    prices = [float(r["price"]) for r in records]
    expected_mean = float(np.mean(prices))
    expected_std = float(np.std(prices, ddof=0))
    expected_min = float(np.min(prices))
    expected_max = float(np.max(prices))

    pipeline = StandardScalerPipeline(feature_set_id="test-features")
    pipeline.fit(records, partition_type="train")

    assert pipeline.is_fitted is True
    stats = pipeline.state.columns["price"]
    assert math.isclose(stats.mean, expected_mean, rel_tol=1e-9)
    assert math.isclose(stats.std, expected_std, rel_tol=1e-9)
    assert math.isclose(stats.min_value, expected_min, rel_tol=1e-9)
    assert math.isclose(stats.max_value, expected_max, rel_tol=1e-9)


# ---------------------------------------------------------------------------
# Test 2: Extreme values in validation data do not change fitted training statistics
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_extreme_validation_values_do_not_leak_into_fitted_statistics() -> None:
    train_records = _make_sample_records(10, base_val=10.0, step=1.0)
    train_prices = [float(r["price"]) for r in train_records]
    expected_train_mean = float(np.mean(train_prices))  # 14.5
    expected_train_std = float(np.std(train_prices, ddof=0))

    val_records = _make_sample_records(5, base_val=10_000_000.0, step=100.0)

    pipeline = StandardScalerPipeline(feature_set_id="test-leak")
    pipeline.fit(train_records, partition_type="train")

    # Verify fitted parameters reflect ONLY training records
    stats_before = pipeline.state.columns["price"]
    assert math.isclose(stats_before.mean, expected_train_mean, rel_tol=1e-9)

    # Transform validation data containing extreme outliers
    val_feature_set = pipeline.transform(val_records)

    # Assert fitted pipeline state was completely unmutated by transforming validation data
    stats_after = pipeline.state.columns["price"]
    assert math.isclose(stats_after.mean, stats_before.mean, rel_tol=1e-9)
    assert math.isclose(stats_after.std, stats_before.std, rel_tol=1e-9)

    # Assert validation record scaling was computed strictly using training mean and std
    val_raw_price = float(val_records[0]["price"])
    expected_scaled_val = (val_raw_price - expected_train_mean) / expected_train_std
    actual_scaled_val = float(val_feature_set.records[0]["price"])
    assert math.isclose(actual_scaled_val, expected_scaled_val, rel_tol=1e-9)


# ---------------------------------------------------------------------------
# Test 3: Each walk-forward fold has an independent fitted state
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_walk_forward_folds_have_isolated_fitted_states() -> None:
    # 50 records with an upward trend in price
    records = _make_sample_records(50, base_val=100.0, step=2.0)
    splitter = PurgedWalkForwardSplitter(
        WalkForwardConfig(
            min_train_size=20,
            val_size=10,
            step_size=10,
            n_folds=2,
            label_horizon=timedelta(hours=1),
            enforce_min_train_after_purge=False,
        )
    )
    split_result = splitter.split(records)
    fold0 = split_result.folds[0]
    fold1 = split_result.folds[1]

    base_pipeline = StandardScalerPipeline(feature_set_id="fold-features")

    # Fit pipeline per fold using fit_fold_pipeline
    fitted_fold0 = fit_fold_pipeline(base_pipeline, fold0, records)
    fitted_fold1 = fit_fold_pipeline(base_pipeline, fold1, records)

    # Base pipeline must remain unfitted
    assert base_pipeline.is_fitted is False

    # Folds must have distinct fitted statistics reflecting their respective training sets
    mean_fold0 = fitted_fold0.state.columns["price"].mean
    mean_fold1 = fitted_fold1.state.columns["price"].mean

    # Fold 1 train has more samples and higher prices due to expanding window
    assert mean_fold0 < mean_fold1

    # Verify fold transformation
    train0, val0, _ = transform_fold(fitted_fold0, fold0, records)
    train1, val1, _ = transform_fold(fitted_fold1, fold1, records)

    assert len(train0.records) == fold0.train_size
    assert len(val0.records) == fold0.val_size
    assert len(train1.records) == fold1.train_size
    assert len(val1.records) == fold1.val_size


# ---------------------------------------------------------------------------
# Test 4: Calling transform before fit fails clearly
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_unfitted_transform_raises_clearly() -> None:
    records = _make_sample_records(5)
    pipeline = StandardScalerPipeline()

    assert pipeline.is_fitted is False
    with pytest.raises(UnfittedPipelineError, match="is not fitted"):
        pipeline.transform(records)

    with pytest.raises(UnfittedPipelineError, match="is not fitted"):
        _ = pipeline.state


# ---------------------------------------------------------------------------
# Test 5: Validation/test data cannot be passed to fit
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_fitting_on_validation_or_test_partitions_raises() -> None:
    records = _make_sample_records(10)
    pipeline = StandardScalerPipeline()

    with pytest.raises(
        InvalidFitPartitionError, match="Cannot fit feature pipeline on partition 'validation'"
    ):
        pipeline.fit(records, partition_type="validation")

    with pytest.raises(
        InvalidFitPartitionError, match="Cannot fit feature pipeline on partition 'val'"
    ):
        pipeline.fit(records, partition_type="val")

    with pytest.raises(
        InvalidFitPartitionError, match="Cannot fit feature pipeline on partition 'test'"
    ):
        pipeline.fit(records, partition_type="test")

    with pytest.raises(
        InvalidFitPartitionError, match="Cannot fit feature pipeline on partition 'holdout'"
    ):
        pipeline.fit(records, partition_type="holdout")

    # Partition type 'train' succeeds
    pipeline.fit(records, partition_type="train")
    assert pipeline.is_fitted is True


# ---------------------------------------------------------------------------
# Test 6: Feature order, names, sample alignment, and timestamps preserved
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_feature_order_names_and_sample_alignment_preserved() -> None:
    base_dt = datetime(2026, 4, 1, 0, 0, tzinfo=UTC)
    records = [
        {
            "sample_id": f"ID_{i}",
            "timestamp": base_dt + timedelta(hours=i),
            "z_feat": 10.0 + i,
            "a_feat": 5.0 + i,
        }
        for i in range(5)
    ]

    cfg = PreprocessingConfig(feature_columns=("a_feat", "z_feat"))
    pipeline = StandardScalerPipeline(config=cfg)
    pipeline.fit(records)

    transformed = pipeline.transform(records)

    for i in range(5):
        row = transformed.records[i]
        assert row["sample_id"] == f"ID_{i}"
        assert row["timestamp"] == base_dt + timedelta(hours=i)
        # Verify feature order
        feature_keys = [k for k in row if k not in ("sample_id", "timestamp")]
        assert feature_keys == ["a_feat", "z_feat"]


# ---------------------------------------------------------------------------
# Test 7: Missing value imputation behaviors
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_missing_value_imputation_behaviors() -> None:
    train_records = [
        {"val": 10.0},
        {"val": 20.0},
        {"val": 30.0},
    ]

    # Mean imputation (default)
    p_mean = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", impute_strategy="mean")
    ).fit(train_records)
    res_mean = p_mean.transform([{"val": None}])
    assert math.isclose(float(res_mean.records[0]["val"]), 20.0, rel_tol=1e-9)

    # Median imputation
    train_records_median = [
        {"val": 10.0},
        {"val": 20.0},
        {"val": 100.0},
    ]
    p_median = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", impute_strategy="median")
    ).fit(train_records_median)
    res_median = p_median.transform([{"val": None}])
    assert math.isclose(float(res_median.records[0]["val"]), 20.0, rel_tol=1e-9)

    # Raise on missing
    p_raise = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", impute_strategy="raise")
    ).fit(train_records)
    with pytest.raises(MissingFeatureValueError, match="Missing value encountered"):
        p_raise.transform([{"val": None}])


# ---------------------------------------------------------------------------
# Test 8: Non-finite value handling (inf, nan)
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_non_finite_value_handling() -> None:
    train_records = [{"val": 10.0}, {"val": 20.0}, {"val": 30.0}]

    # Clip strategy
    p_clip = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", non_finite_strategy="clip")
    ).fit(train_records)
    res_clip = p_clip.transform([{"val": float("inf")}, {"val": float("-inf")}])
    assert math.isclose(float(res_clip.records[0]["val"]), 30.0, rel_tol=1e-9)
    assert math.isclose(float(res_clip.records[1]["val"]), 10.0, rel_tol=1e-9)

    # Raise strategy
    p_raise = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", non_finite_strategy="raise")
    ).fit(train_records)
    with pytest.raises(NonFiniteFeatureError, match="Non-finite value"):
        p_raise.transform([{"val": float("inf")}])


# ---------------------------------------------------------------------------
# Test 9: Constant feature column handling
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_constant_feature_column_handling() -> None:
    train_records = [{"const_feat": 5.0}, {"const_feat": 5.0}, {"const_feat": 5.0}]

    # Zero policy (default: scales to 0.0 without div-by-zero error)
    p_zero = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="standard", constant_column_policy="zero")
    ).fit(train_records)
    res_zero = p_zero.transform([{"const_feat": 5.0}, {"const_feat": 10.0}])
    assert float(res_zero.records[0]["const_feat"]) == 0.0
    assert float(res_zero.records[1]["const_feat"]) == 0.0

    # Raise policy
    with pytest.raises(ConstantFeatureColumnError, match="zero variance"):
        StandardScalerPipeline(config=PreprocessingConfig(constant_column_policy="raise")).fit(
            train_records
        )


# ---------------------------------------------------------------------------
# Test 10: Unexpected and missing feature column handling
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_unexpected_and_missing_columns() -> None:
    train_records = [{"feat_a": 10.0, "feat_b": 20.0}]

    # Unexpected column dropped by default
    p_drop = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", unexpected_column_policy="drop")
    ).fit(train_records)
    res_drop = p_drop.transform([{"feat_a": 15.0, "feat_b": 25.0, "unseen_feat": 999.0}])
    assert "unseen_feat" not in res_drop.records[0]
    assert "feat_a" in res_drop.records[0]

    # Unexpected column raises when configured
    p_raise_unexp = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", unexpected_column_policy="raise")
    ).fit(train_records)
    with pytest.raises(
        UnexpectedFeatureColumnError, match="Unexpected feature column 'unseen_feat'"
    ):
        p_raise_unexp.transform([{"feat_a": 15.0, "feat_b": 25.0, "unseen_feat": 999.0}])

    # Missing column imputed with training mean
    p_imp_miss = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", missing_column_policy="impute")
    ).fit(train_records)
    res_miss = p_imp_miss.transform([{"feat_a": 15.0}])
    assert math.isclose(float(res_miss.records[0]["feat_b"]), 20.0, rel_tol=1e-9)

    # Missing column raises when configured
    p_raise_miss = StandardScalerPipeline(
        config=PreprocessingConfig(scaler_type="none", missing_column_policy="raise")
    ).fit(train_records)
    with pytest.raises(MissingFeatureColumnError, match="Feature column 'feat_b' is missing"):
        p_raise_miss.transform([{"feat_a": 15.0}])


# ---------------------------------------------------------------------------
# Test 11: MinMaxScaler and RobustScaler implementations
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_minmax_and_robust_scalers() -> None:
    train_records = [{"x": 10.0}, {"x": 20.0}, {"x": 30.0}]

    # MinMax [0.0, 1.0]
    p_minmax = MinMaxScalerPipeline(minmax_range=(0.0, 1.0)).fit(train_records)
    res_minmax = p_minmax.transform(train_records)
    assert math.isclose(float(res_minmax.records[0]["x"]), 0.0, rel_tol=1e-9)
    assert math.isclose(float(res_minmax.records[1]["x"]), 0.5, rel_tol=1e-9)
    assert math.isclose(float(res_minmax.records[2]["x"]), 1.0, rel_tol=1e-9)

    # RobustScaler (median=20.0, IQR=q75-q25=25.0-15.0=10.0)
    p_robust = RobustScalerPipeline().fit(train_records)
    res_robust = p_robust.transform(train_records)
    assert math.isclose(float(res_robust.records[1]["x"]), 0.0, rel_tol=1e-9)  # median -> 0.0
    assert math.isclose(float(res_robust.records[2]["x"]), 1.0, rel_tol=1e-9)  # (30-20)/10 -> 1.0


# ---------------------------------------------------------------------------
# Test 12: Repeated runs with same data are 100% deterministic
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_deterministic_repeated_runs() -> None:
    records = _make_sample_records(25)
    p1 = StandardScalerPipeline().fit(records)
    p2 = StandardScalerPipeline().fit(records)

    assert p1.state.train_hash == p2.state.train_hash

    res1 = p1.transform(records)
    res2 = p2.transform(records)

    assert len(res1.records) == len(res2.records)
    for r1, r2 in zip(res1.records, res2.records, strict=True):
        assert r1 == r2


# ---------------------------------------------------------------------------
# Test 13: Backward compatibility with TimeSample inputs and IdentityFeaturePipeline
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_timesample_inputs_and_identity_compatibility() -> None:
    base_dt = datetime(2026, 2, 1, 0, 0, tzinfo=UTC)
    time_samples = [
        TimeSample(
            index=i,
            timestamp=base_dt + timedelta(hours=i),
            label_end_time=base_dt + timedelta(hours=i + 1),
            sample_id=f"ts_{i}",
            metadata={"price": 100.0 + i, "vol": 50.0 + i},
        )
        for i in range(10)
    ]

    pipeline = StandardScalerPipeline()
    pipeline.fit(time_samples)

    transformed = pipeline.transform(time_samples)
    assert len(transformed.records) == 10
    assert transformed.records[0]["sample_id"] == "ts_0"
    assert "price" in transformed.records[0]
    assert "vol" in transformed.records[0]

    # IdentityFeaturePipeline backward compatibility
    ident = IdentityFeaturePipeline(
        feature_set_id="id-pipe",
        name="Ident",
        version="1.0.0",
        source_dataset_id="raw",
    )
    assert ident.is_fitted is True
    res_ident = ident.fit_transform([{"a": 1, "b": 2}])
    assert len(res_ident.records) == 1
