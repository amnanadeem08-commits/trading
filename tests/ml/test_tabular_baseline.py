"""Unit tests for leakage-safe tabular ML baseline model and walk-forward trainer."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from ml import (
    FeatureDimensionMismatchError,
    InsufficientSamplesError,
    InvalidLabelError,
    LogisticRegressionConfig,
    MLModel,
    ModelArtifact,
    ModelMetadata,
    ModelNotFittedError,
    PredictionResult,
    PreprocessingConfig,
    SingleClassDataError,
    TabularLogisticRegression,
    TimeSample,
    TrainingResult,
    WalkForwardConfig,
    WalkForwardModelEvaluation,
    WalkForwardTrainer,
    compute_classification_metrics,
)
from models.prediction import SignalDirection


def _generate_synthetic_dataset(
    n_samples: int = 100,
    *,
    seed: int = 42,
    base_val: float = 100.0,
    noise_level: float = 0.5,
) -> list[dict[str, Any]]:
    """Generate deterministic synthetic feature and target records with temporal structure."""
    rng = np.random.RandomState(seed)
    base_dt = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    records: list[dict[str, Any]] = []
    # Two features: feat_momentum and feat_volatility
    momentum = 0.0
    for i in range(n_samples):
        # Autoregressive momentum
        momentum = 0.7 * momentum + rng.normal(0.0, 1.0)
        volatility = float(np.abs(rng.normal(1.0, 0.3)))
        price = base_val + momentum * 2.0

        # Target label: 1 if forward momentum > 0, else 0
        latent = 0.8 * momentum - 0.3 * volatility + rng.normal(0.0, noise_level)
        target = 1.0 if latent > 0.0 else 0.0

        dt = base_dt + timedelta(hours=i)
        records.append(
            {
                "sample_id": f"s_{i:04d}",
                "timestamp": dt,
                "label_end_time": dt + timedelta(hours=2),  # 2h forward horizon
                "price": price,
                "feat_momentum": float(momentum),
                "feat_volatility": volatility,
                "target": target,
            }
        )
    return records


# ---------------------------------------------------------------------------
# Test 1: MLModel Contract Conformance
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_tabular_logistic_regression_satisfies_ml_model_contract() -> None:
    model = TabularLogisticRegression()
    assert isinstance(model, MLModel)
    assert model.model_id() == "tabular-logistic-baseline"
    assert model.name() == "Tabular Logistic Regression Baseline"
    assert model.version() == "1.0.0"

    metadata = model.metadata()
    assert isinstance(metadata, ModelMetadata)
    assert metadata.framework == "numpy"
    assert "tabular" in metadata.tags

    artifact = model.artifact()
    assert isinstance(artifact, ModelArtifact)
    assert artifact.model_id == "tabular-logistic-baseline"


# ---------------------------------------------------------------------------
# Test 2: Fit, Proba, Binary Prediction, and Evaluate
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_tabular_logistic_regression_fit_predict_and_evaluate() -> None:
    records = _generate_synthetic_dataset(60, seed=10)
    train_data = records[:40]
    val_data = records[40:]

    model = TabularLogisticRegression(
        config=LogisticRegressionConfig(
            learning_rate=0.1,
            max_iter=300,
            feature_columns=("feat_momentum", "feat_volatility"),
            random_state=42,
        )
    )

    assert model.is_fitted is False
    res = model.train(dataset_id="test-synth", parameters={"records": train_data})
    assert isinstance(res, TrainingResult)
    assert model.is_fitted is True
    assert len(model.weights) == 2
    assert isinstance(model.intercept, float)

    # Predict via MLModel contract
    val_inputs = tuple(val_data)
    pred_res = model.predict(inputs=val_inputs)
    assert isinstance(pred_res, PredictionResult)
    assert len(pred_res.outputs) == len(val_data)

    for out in pred_res.outputs:
        assert "sample_id" in out
        assert "probability" in out
        assert 0.0 <= out["probability"] <= 1.0
        assert out["prediction"] in (0, 1)
        assert out["direction"] in (SignalDirection.BUY.value, SignalDirection.SELL.value)
        assert 0.5 <= out["confidence"] <= 1.0

    # Evaluate via MLModel contract
    preds_with_target = tuple(
        {**out, "target": val_data[i]["target"]} for i, out in enumerate(pred_res.outputs)
    )
    eval_res = model.evaluate(dataset_id="test-synth", predictions=preds_with_target)
    assert eval_res.metrics.values["sample_count"] == 20.0
    assert 0.0 <= eval_res.metrics.values["accuracy"] <= 1.0
    assert 0.0 <= eval_res.metrics.values["f1_score"] <= 1.0


# ---------------------------------------------------------------------------
# Test 3: Unfitted Model Raises Fail-Closed
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_unfitted_model_raises_clearly() -> None:
    model = TabularLogisticRegression()
    dummy_x = np.array([[1.0, 2.0]])

    with pytest.raises(ModelNotFittedError, match="is not fitted"):
        model.predict_proba(dummy_x)

    with pytest.raises(ModelNotFittedError, match="is not fitted"):
        model.predict_binary(dummy_x)

    with pytest.raises(ModelNotFittedError, match="is not fitted"):
        model.predict(inputs=({"feat_a": 1.0},))

    with pytest.raises(ModelNotFittedError, match="is not fitted"):
        _ = model.weights

    with pytest.raises(ModelNotFittedError, match="is not fitted"):
        _ = model.intercept


# ---------------------------------------------------------------------------
# Test 4: Insufficient Samples & Single-Class Data Raise
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_insufficient_samples_and_single_class_training_raises() -> None:
    model = TabularLogisticRegression()

    # < 2 samples
    with pytest.raises(InsufficientSamplesError, match="minimum 2 required"):
        model.fit(np.array([[1.0]]), [1.0])

    # Single class all 1s
    with pytest.raises(SingleClassDataError, match="single class"):
        model.fit(np.array([[1.0], [2.0], [3.0]]), [1.0, 1.0, 1.0])

    # Single class all 0s
    with pytest.raises(SingleClassDataError, match="single class"):
        model.fit(np.array([[1.0], [2.0], [3.0]]), [0.0, 0.0, 0.0])


# ---------------------------------------------------------------------------
# Test 5: Invalid Target Labels Raise
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_invalid_target_labels_raise() -> None:
    model = TabularLogisticRegression()

    with pytest.raises(InvalidLabelError, match="expected 0 or 1"):
        model.fit(np.array([[1.0], [2.0]]), [0.0, 2.0])

    with pytest.raises(InvalidLabelError, match="expected 0 or 1"):
        model.fit(np.array([[1.0], [2.0]]), [0.0, float("nan")])

    with pytest.raises(InvalidLabelError, match="missing required target"):
        model.fit_records([{"feat": 1.0}, {"feat": 2.0}])


# ---------------------------------------------------------------------------
# Test 6: Feature Dimension Mismatch Raises
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_feature_dimension_mismatch_raises() -> None:
    model = TabularLogisticRegression()
    # Fit on 2 features
    model.fit(np.array([[1.0, 2.0], [3.0, 4.0]]), [0.0, 1.0])

    # Predict with 3 features
    with pytest.raises(FeatureDimensionMismatchError, match="expected 2 features, got 3"):
        model.predict_proba(np.array([[1.0, 2.0, 3.0]]))

    # Predict with 1 feature
    with pytest.raises(FeatureDimensionMismatchError, match="expected 2 features, got 1"):
        model.predict_proba(np.array([[1.0]]))


# ---------------------------------------------------------------------------
# Test 7: Determinism Across Repeated Runs
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_deterministic_results_with_seed() -> None:
    records = _generate_synthetic_dataset(50, seed=123)
    train_x = np.array([[r["feat_momentum"], r["feat_volatility"]] for r in records])
    train_y = np.array([r["target"] for r in records])

    m1 = TabularLogisticRegression(config=LogisticRegressionConfig(random_state=999))
    m1.fit(train_x, train_y)

    m2 = TabularLogisticRegression(config=LogisticRegressionConfig(random_state=999))
    m2.fit(train_x, train_y)

    np.testing.assert_array_equal(m1.weights, m2.weights)
    assert m1.intercept == m2.intercept
    assert m1.predict_proba(train_x).tolist() == m2.predict_proba(train_x).tolist()


# ---------------------------------------------------------------------------
# Test 8: Classification Metrics Computation and Majority Baseline
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_classification_metrics_and_majority_baseline() -> None:
    # 6 samples: 4 ones, 2 zeros
    y_true = [1, 1, 1, 1, 0, 0]
    y_pred = [1, 1, 1, 0, 0, 1]  # 3 TP, 1 FN, 1 TN, 1 FP

    metrics = compute_classification_metrics(y_true, y_pred, train_majority_class=1)

    assert metrics.sample_count == 6
    assert metrics.true_positives == 3
    assert metrics.false_positives == 1
    assert metrics.true_negatives == 1
    assert metrics.false_negatives == 1

    assert math.isclose(metrics.accuracy, 4.0 / 6.0)
    assert math.isclose(metrics.precision, 3.0 / 4.0)
    assert math.isclose(metrics.recall, 3.0 / 4.0)
    assert math.isclose(metrics.specificity, 1.0 / 2.0)
    assert math.isclose(metrics.balanced_accuracy, 0.5 * (0.75 + 0.5))

    # Majority baseline (predicting all 1s): 4/6 accuracy
    assert metrics.majority_class == 1
    assert math.isclose(metrics.majority_baseline_accuracy, 4.0 / 6.0)


# ---------------------------------------------------------------------------
# Test 9: End-to-End Walk-Forward Cross-Validation (Leakage-Safe)
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_walk_forward_training_end_to_end_leakage_safe() -> None:
    # 100 samples with 2h label horizon
    records = _generate_synthetic_dataset(100, seed=777)
    holdout = records[90:]
    cv_records = records[:90]

    split_cfg = WalkForwardConfig(
        min_train_size=40,
        val_size=15,
        step_size=15,
        label_horizon=timedelta(hours=2),
        mode="expanding",
        enforce_min_train_after_purge=False,
    )

    trainer = WalkForwardTrainer(
        split_config=split_cfg,
        preprocessing_config=PreprocessingConfig(scaler_type="standard"),
        model_config=LogisticRegressionConfig(learning_rate=0.08, max_iter=250),
        target_column="target",
    )

    eval_result: WalkForwardModelEvaluation = trainer.train_and_evaluate(
        cv_records,
        holdout_data=holdout,
    )

    assert len(eval_result.folds) >= 3
    assert 0.0 <= eval_result.mean_accuracy <= 1.0
    assert 0.0 <= eval_result.mean_f1 <= 1.0
    assert eval_result.cumulative_confusion_matrix["true_positives"] >= 0

    # Verify each fold had independent training preprocessing fingerprint
    hashes = [f.preprocessing_fingerprint for f in eval_result.folds]
    # In expanding window, each fold has more training samples -> different sha256 hash
    assert len(set(hashes)) == len(hashes)

    # Verify overlapping label horizons were purged in each fold
    for f in eval_result.folds:
        assert f.purged_count >= 1
        assert f.val_count == split_cfg.val_size
        assert "feat_momentum" in f.weights_summary

    # Verify holdout was evaluated separately
    assert eval_result.holdout_metrics is not None
    assert eval_result.holdout_metrics.sample_count == len(holdout)


# ---------------------------------------------------------------------------
# Test 10: Future Outliers in Validation Do Not Leak to Training
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_no_future_features_or_labels_leak_into_training() -> None:
    records = _generate_synthetic_dataset(60, seed=42)

    split_cfg = WalkForwardConfig(
        min_train_size=30,
        val_size=10,
        step_size=10,
        label_horizon=timedelta(hours=1),
        enforce_min_train_after_purge=False,
    )

    trainer = WalkForwardTrainer(split_config=split_cfg, target_column="target")
    eval_clean = trainer.train_and_evaluate(records)

    # Now create dirty records where validation features and targets have extreme outliers
    dirty_records = [dict(r) for r in records]
    for idx in range(30, 40):  # fold 0 validation indices
        dirty_records[idx]["feat_momentum"] = 999999.0
        dirty_records[idx]["feat_volatility"] = 999999.0

    eval_dirty = trainer.train_and_evaluate(dirty_records)

    # Fold 0 training weights and preprocessing hash must remain 100% identical!
    clean_fold0 = eval_clean.folds[0]
    dirty_fold0 = eval_dirty.folds[0]

    assert clean_fold0.preprocessing_fingerprint == dirty_fold0.preprocessing_fingerprint
    assert clean_fold0.weights_summary == dirty_fold0.weights_summary


# ---------------------------------------------------------------------------
# Test 11: Single Class in a Validation Fold Handled or Training Raises
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_single_class_in_fold_train_raises_cleanly() -> None:
    records = _generate_synthetic_dataset(50, seed=42)
    # Force all train samples to have target 0
    for r in records[:35]:
        r["target"] = 0.0

    split_cfg = WalkForwardConfig(
        min_train_size=30,
        val_size=10,
        step_size=10,
        enforce_min_train_after_purge=False,
    )
    trainer = WalkForwardTrainer(split_config=split_cfg, target_column="target")

    with pytest.raises(SingleClassDataError, match="contains only class"):
        trainer.train_and_evaluate(records)


# ---------------------------------------------------------------------------
# Test 12: TimeSample Input Structure Compatibility
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_timesample_input_structure_compatibility() -> None:
    records = _generate_synthetic_dataset(50, seed=123)
    time_samples = [
        TimeSample(
            sample_id=r["sample_id"],
            timestamp=r["timestamp"],
            label_end_time=r["label_end_time"],
            index=i,
            metadata={
                "feat_momentum": r["feat_momentum"],
                "feat_volatility": r["feat_volatility"],
                "target": r["target"],
            },
        )
        for i, r in enumerate(records)
    ]

    split_cfg = WalkForwardConfig(
        min_train_size=30,
        val_size=10,
        step_size=10,
        enforce_min_train_after_purge=False,
    )
    trainer = WalkForwardTrainer(split_config=split_cfg, target_column="target")
    eval_res = trainer.train_and_evaluate(time_samples)

    assert len(eval_res.folds) >= 1
    assert eval_res.folds[0].train_count >= 28
