"""Tabular ML baseline model implementation using pure NumPy."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import numpy as np

from ml.evaluation.classification_evaluator import (
    compute_classification_metrics,
)
from ml.evaluation.evaluation_result import EvaluationResult, EvaluationState
from ml.evaluation.metrics import EvaluationMetrics
from ml.exceptions import (
    FeatureDimensionMismatchError,
    InsufficientSamplesError,
    InvalidLabelError,
    ModelNotFittedError,
    SingleClassDataError,
)
from ml.inference.prediction_result import PredictionResult
from ml.models.model import MLModel
from ml.models.model_metadata import ModelMetadata
from ml.training.training_job import TrainingJobState
from ml.training.training_result import TrainingResult
from models.common import utc_now
from models.prediction import SignalDirection

_DEFAULT_IGNORE_COLUMNS: tuple[str, ...] = (
    "sample_id",
    "timestamp",
    "label_end_time",
    "index",
    "id",
    "dt",
    "symbol",
    "symbol_id",
    "market_id",
)


@dataclass(frozen=True)
class LogisticRegressionConfig:
    """Hyperparameters and configuration for TabularLogisticRegression."""

    learning_rate: float = 0.05
    l2_penalty: float = 1e-4
    max_iter: int = 500
    tolerance: float = 1e-6
    fit_intercept: bool = True
    threshold: float = 0.5
    random_state: int | None = 42
    target_column: str = "target"
    feature_columns: tuple[str, ...] | None = None
    ignore_columns: tuple[str, ...] = _DEFAULT_IGNORE_COLUMNS


class TabularLogisticRegression(MLModel):
    """Interpretable, leakage-safe tabular binary logistic regression baseline.

    Uses pure vectorized NumPy batch gradient descent with L2 (Ridge) regularization.
    Designed specifically for directional binary classification (e.g. BUY vs SELL).
    """

    def __init__(
        self,
        *,
        model_id: str = "tabular-logistic-baseline",
        name: str = "Tabular Logistic Regression Baseline",
        version: str = "1.0.0",
        config: LogisticRegressionConfig | None = None,
    ) -> None:
        self._model_id = model_id
        self._name = name
        self._version = version
        self._config = config or LogisticRegressionConfig()

        self._is_fitted: bool = False
        self._weights: np.ndarray | None = None
        self._intercept: float = 0.0
        self._feature_names: tuple[str, ...] = ()
        self._loss_history: list[float] = []
        self._train_sample_count: int = 0
        self._fitted_at: datetime | None = None
        self._train_majority_class: int = 0

    # -----------------------------------------------------------------------
    # MLModel Abstract Interface Properties
    # -----------------------------------------------------------------------
    def model_id(self) -> str:
        return self._model_id

    def name(self) -> str:
        return self._name

    def version(self) -> str:
        return self._version

    @property
    def is_fitted(self) -> bool:
        """Check whether the model parameters have been fitted."""
        return self._is_fitted

    @property
    def weights(self) -> np.ndarray:
        """Learned feature coefficients."""
        if not self._is_fitted or self._weights is None:
            raise ModelNotFittedError(f"Model '{self._model_id}' is not fitted.")
        return self._weights.copy()

    @property
    def intercept(self) -> float:
        """Learned bias/intercept."""
        if not self._is_fitted:
            raise ModelNotFittedError(f"Model '{self._model_id}' is not fitted.")
        return self._intercept

    @property
    def feature_names(self) -> tuple[str, ...]:
        """Ordered feature column names learned during fit."""
        return self._feature_names

    @property
    def train_majority_class(self) -> int:
        """Majority class index (0 or 1) observed during training."""
        return self._train_majority_class

    def metadata(self) -> ModelMetadata:
        meta = super().metadata()
        return meta.model_copy(
            update={
                "framework": "numpy",
                "tags": ("tabular", "baseline", "logistic_regression", "directional"),
            }
        )

    # -----------------------------------------------------------------------
    # Fitting & Training
    # -----------------------------------------------------------------------
    def fit(
        self,
        features: np.ndarray,
        y: Sequence[int | float | bool] | np.ndarray,
        feature_names: Sequence[str] | None = None,
    ) -> TabularLogisticRegression:
        """Fit model coefficients using feature matrix and binary target vector y.

        Args:
            features: 2D numpy array of shape (n_samples, n_features).
            y: 1D array of shape (n_samples,) containing binary labels in {0, 1}.
            feature_names: Optional sequence of feature names.

        Raises:
            InsufficientSamplesError: If n_samples < 2.
            SingleClassDataError: If y contains only 1 class.
            InvalidLabelError: If y contains non-finite or non-binary values.
        """
        x_mat = np.asarray(features, dtype=np.float64)
        if x_mat.ndim != 2:
            raise ValueError(f"Expected 2D feature matrix, got shape {x_mat.shape}")

        n_samples, n_features = x_mat.shape
        if n_samples < 2:
            msg = f"Cannot fit model with only {n_samples} samples; minimum 2 required."
            raise InsufficientSamplesError(msg)

        y_arr = np.asarray(y, dtype=np.float64).flatten()
        if len(y_arr) != n_samples:
            msg = f"Sample count mismatch: X has {n_samples} samples but y has {len(y_arr)} labels"
            raise ValueError(msg)

        # Validate binary labels
        for idx, val in enumerate(y_arr):
            if not math.isfinite(val) or val not in (0.0, 1.0):
                msg = f"Invalid target label '{val}' at sample {idx}; expected 0 or 1"
                raise InvalidLabelError(msg)

        unique_classes = np.unique(y_arr)
        if len(unique_classes) < 2:
            msg = (
                f"Training data contains only single class {unique_classes.tolist()}. "
                f"Binary logistic regression requires at least two classes (0 and 1)."
            )
            raise SingleClassDataError(msg)

        # Record majority class
        pos_count = int(np.sum(y_arr == 1.0))
        neg_count = n_samples - pos_count
        self._train_majority_class = 1 if pos_count >= neg_count else 0

        # Initialize weights deterministically
        if self._config.random_state is not None:
            rng = np.random.RandomState(self._config.random_state)
            weights = rng.normal(0.0, 0.01, size=n_features).astype(np.float64)
        else:
            weights = np.zeros(n_features, dtype=np.float64)

        intercept = 0.0
        lr = self._config.learning_rate
        l2 = self._config.l2_penalty
        max_iter = self._config.max_iter
        tol = self._config.tolerance
        fit_intercept = self._config.fit_intercept

        loss_history: list[float] = []

        # Vectorized Gradient Descent
        for _ in range(max_iter):
            linear_output = np.dot(x_mat, weights)
            if fit_intercept:
                linear_output += intercept

            # Numerically stable sigmoid
            clipped = np.clip(linear_output, -500.0, 500.0)
            probs = 1.0 / (1.0 + np.exp(-clipped))

            # Binary cross entropy + L2 penalty
            eps = 1e-15
            probs_clipped = np.clip(probs, eps, 1.0 - eps)
            bce_loss = -np.mean(
                y_arr * np.log(probs_clipped) + (1.0 - y_arr) * np.log(1.0 - probs_clipped)
            )
            loss = float(bce_loss + 0.5 * l2 * np.sum(weights**2))
            loss_history.append(loss)

            # Error gradient
            error = probs - y_arr  # shape (n_samples,)
            grad_w = (np.dot(x_mat.T, error) / n_samples) + (l2 * weights)

            step_w = lr * grad_w
            weights -= step_w

            if fit_intercept:
                grad_b = float(np.mean(error))
                intercept -= lr * grad_b

            # Convergence check
            if np.linalg.norm(step_w) < tol:
                break

        self._weights = weights
        self._intercept = intercept if fit_intercept else 0.0
        self._loss_history = loss_history
        self._train_sample_count = n_samples
        self._fitted_at = datetime.now(UTC)
        self._is_fitted = True

        if feature_names is not None:
            self._feature_names = tuple(feature_names)
        elif self._config.feature_columns is not None:
            self._feature_names = tuple(self._config.feature_columns)
        else:
            self._feature_names = tuple(f"feat_{i}" for i in range(n_features))

        return self

    def fit_records(
        self,
        records: Sequence[dict[str, Any]],
        target_column: str | None = None,
    ) -> TabularLogisticRegression:
        """Extract features and targets from record dictionaries and fit."""
        tgt_col = target_column or self._config.target_column
        feature_cols = self._resolve_feature_columns(records, tgt_col)

        x_list: list[list[float]] = []
        y_list: list[float] = []

        for idx, rec in enumerate(records):
            if tgt_col not in rec or rec[tgt_col] is None:
                msg = f"Record at index {idx} missing required target column '{tgt_col}'"
                raise InvalidLabelError(msg)
            raw_target = rec[tgt_col]
            try:
                y_list.append(float(raw_target))
            except (ValueError, TypeError) as err:
                msg = f"Cannot convert target '{raw_target}' at index {idx} to float"
                raise InvalidLabelError(msg) from err

            row = [float(rec.get(col, 0.0)) for col in feature_cols]
            x_list.append(row)

        x_matrix = np.array(x_list, dtype=np.float64)
        y_arr = np.array(y_list, dtype=np.float64)
        return self.fit(x_matrix, y_arr, feature_names=feature_cols)

    def train(self, *, dataset_id: str, parameters: dict[str, Any]) -> TrainingResult:
        """Execute model training via MLModel interface contract."""
        records = parameters.get("records")
        if not records or not isinstance(records, (list, tuple)):
            msg = "Training parameters must supply a non-empty 'records' sequence"
            raise ValueError(msg)

        tgt_col = parameters.get("target_column", self._config.target_column)
        self.fit_records(records, target_column=tgt_col)

        final_loss = self._loss_history[-1] if self._loss_history else 0.0
        weights_norm = float(np.linalg.norm(self.weights))

        return TrainingResult(
            job_id=str(uuid4()),
            model_id=self.model_id(),
            dataset_id=dataset_id,
            state=TrainingJobState.COMPLETED,
            artifact_uri=f"memory://models/{self.model_id()}/{self.version()}",
            metrics={
                "loss": final_loss,
                "iterations": float(len(self._loss_history)),
                "weights_norm": weights_norm,
                "train_sample_count": float(self._train_sample_count),
                "majority_class": float(self._train_majority_class),
            },
            metadata={
                "target_column": str(tgt_col),
                "feature_count": str(len(self._feature_names)),
            },
            completed_at=utc_now(),
        )

    # -----------------------------------------------------------------------
    # Inference & Prediction
    # -----------------------------------------------------------------------
    def predict_proba(self, features: np.ndarray) -> np.ndarray:
        """Compute predicted continuous probability P(y=1|x) for each sample.

        Returns 1D array of shape (n_samples,) with probabilities in [0.0, 1.0].
        """
        if not self._is_fitted or self._weights is None:
            raise ModelNotFittedError(f"Model '{self._model_id}' is not fitted.")

        x_mat = np.asarray(features, dtype=np.float64)
        if x_mat.ndim == 1:
            x_mat = x_mat.reshape(1, -1)

        _n_samples, n_features = x_mat.shape
        expected_features = len(self._weights)
        if n_features != expected_features:
            msg = (
                f"Feature dimension mismatch: expected {expected_features} features, "
                f"got {n_features}"
            )
            raise FeatureDimensionMismatchError(msg)

        linear = np.dot(x_mat, self._weights) + self._intercept
        clipped = np.clip(linear, -500.0, 500.0)
        probs = 1.0 / (1.0 + np.exp(-clipped))
        return np.asarray(probs.flatten(), dtype=np.float64)

    def predict_binary(self, features: np.ndarray, threshold: float | None = None) -> np.ndarray:
        """Compute discrete binary predictions {0, 1}."""
        thresh = threshold if threshold is not None else self._config.threshold
        probs = self.predict_proba(features)
        preds = np.where(probs >= thresh, 1, 0)
        return np.asarray(preds, dtype=np.int64)

    def predict(self, *, inputs: tuple[dict[str, Any], ...]) -> PredictionResult:
        """Run inference on input record dictionaries via MLModel interface."""
        if not self._is_fitted:
            raise ModelNotFittedError(f"Model '{self._model_id}' is not fitted.")

        x_list: list[list[float]] = []
        sample_ids: list[str] = []

        for idx, rec in enumerate(inputs):
            sid = str(rec.get("sample_id", f"s_{idx}"))
            sample_ids.append(sid)
            row = [float(rec.get(col, 0.0)) for col in self._feature_names]
            x_list.append(row)

        x_matrix = np.array(x_list, dtype=np.float64)
        probs = self.predict_proba(x_matrix)
        preds = np.where(probs >= self._config.threshold, 1, 0)

        outputs: list[dict[str, Any]] = []
        for idx, p in enumerate(probs):
            pred_int = int(preds[idx])
            direction = SignalDirection.BUY.value if pred_int == 1 else SignalDirection.SELL.value
            confidence = float(p if pred_int == 1 else 1.0 - p)
            outputs.append(
                {
                    "sample_id": sample_ids[idx],
                    "probability": float(p),
                    "prediction": pred_int,
                    "direction": direction,
                    "confidence": confidence,
                }
            )

        return PredictionResult(
            inference_id=str(uuid4()),
            model_id=self.model_id(),
            model_version=self.version(),
            outputs=tuple(outputs),
            metadata={
                "threshold": str(self._config.threshold),
                "count": str(len(inputs)),
            },
            completed_at=utc_now(),
        )

    def evaluate(
        self,
        *,
        dataset_id: str,
        predictions: tuple[dict[str, Any], ...],
    ) -> EvaluationResult:
        """Evaluate model predictions against true labels if embedded in predictions."""
        evaluation_id = str(uuid4())
        y_true: list[float] = []
        y_pred: list[float] = []
        y_prob: list[float] = []

        for rec in predictions:
            if "target" in rec:
                y_true.append(float(rec["target"]))
            elif "actual" in rec:
                y_true.append(float(rec["actual"]))
            elif "y_true" in rec:
                y_true.append(float(rec["y_true"]))

            if "prediction" in rec:
                y_pred.append(float(rec["prediction"]))
            elif "direction" in rec:
                y_pred.append(1.0 if rec["direction"] == SignalDirection.BUY.value else 0.0)

            if "probability" in rec:
                y_prob.append(float(rec["probability"]))

        if not y_true or len(y_true) != len(y_pred):
            metrics = EvaluationMetrics(
                evaluation_id=evaluation_id,
                model_id=self.model_id(),
            ).register("record_count", float(len(predictions)))
            return EvaluationResult(
                evaluation_id=evaluation_id,
                model_id=self.model_id(),
                dataset_id=dataset_id,
                state=EvaluationState.COMPLETED,
                metrics=metrics,
            )

        cls_metrics = compute_classification_metrics(
            y_true=y_true,
            y_pred=y_pred,
            y_prob=y_prob if len(y_prob) == len(y_true) else None,
            train_majority_class=self._train_majority_class,
        )

        eval_metrics = EvaluationMetrics(
            evaluation_id=evaluation_id,
            model_id=self.model_id(),
            values=cls_metrics.to_dict(),
        )
        return EvaluationResult(
            evaluation_id=evaluation_id,
            model_id=self.model_id(),
            dataset_id=dataset_id,
            state=EvaluationState.COMPLETED,
            metrics=eval_metrics,
        )

    # -----------------------------------------------------------------------
    # Helper Column Resolution
    # -----------------------------------------------------------------------
    def _resolve_feature_columns(
        self,
        records: Sequence[dict[str, Any]],
        target_column: str,
    ) -> tuple[str, ...]:
        if self._config.feature_columns is not None:
            return tuple(self._config.feature_columns)

        first_rec = records[0] if records else {}
        cols: list[str] = []
        for k in sorted(first_rec.keys()):
            if k == target_column:
                continue
            if k in self._config.ignore_columns:
                continue
            cols.append(k)

        if not cols:
            raise ValueError("No feature columns identified in training records.")
        return tuple(cols)
