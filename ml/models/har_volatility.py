"""Heterogeneous Autoregressive Realized Volatility (HAR-RV) model implementations.

Implements:
1. RidgeLinearRegression: Analytical vectorized closed-form Ridge (L2) regression
   with train-only standardization, GCV hyperparameter selection, and Newey-West
   HAC standard error inference.
2. HARVolatilityModel: Parsimonious economic volatility forecasting model conforming
   to the MLModel contract, supporting standard HAR-RV (hourly, daily, weekly) and
   HAR-RV-GK (enhanced with Parkinson and Garman-Klass range-based volatility).

Pure NumPy implementation. Research-only; zero trading or live execution integration.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

import numpy as np

from ml.evaluation.evaluation_result import EvaluationResult, EvaluationState
from ml.evaluation.metrics import EvaluationMetrics
from ml.exceptions import (
    FeatureDimensionMismatchError,
    InsufficientSamplesError,
    ModelNotFittedError,
    NonFiniteFeatureError,
)
from ml.inference.prediction_result import PredictionResult
from ml.models.model import MLModel
from ml.training.training_job import TrainingJobState
from ml.training.training_result import TrainingResult
from models.common import utc_now


def compute_newey_west_covariance(
    x_matrix: np.ndarray,
    residuals: np.ndarray,
    bandwidth: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute Newey-West (1987) HAC covariance, standard errors, t-statistics, and p-values.

    Uses Bartlett kernel with lag truncation parameter bandwidth = L.
    Cov(beta) = (X^T X)^(-1) * (N * Omega) * (X^T X)^(-1)
    """
    n, p = x_matrix.shape
    if n <= p:
        msg = f"Sample size N={n} must exceed parameter count p={p} for HAC inference."
        raise InsufficientSamplesError(msg)

    # u_t = e_t * x_t (N, p)
    u = x_matrix * residuals[:, None]

    # Lag 0 sample covariance
    gamma_0 = (u.T @ u) / n
    omega = gamma_0.copy()

    # Sum over Bartlett weighted autocovariances
    for l_idx in range(1, bandwidth + 1):
        weight = 1.0 - (l_idx / (bandwidth + 1.0))
        gamma_l = (u[l_idx:].T @ u[:-l_idx]) / n
        omega += weight * (gamma_l + gamma_l.T)

    # Ensure omega is symmetric
    omega = 0.5 * (omega + omega.T)

    xtx = x_matrix.T @ x_matrix
    xtx_inv = np.linalg.pinv(xtx)

    cov_beta = xtx_inv @ (n * omega) @ xtx_inv
    # Ensure positive diagonal
    diag_cov = np.maximum(0.0, np.diag(cov_beta))
    se = np.sqrt(diag_cov)

    # Replace zero standard errors to prevent division by zero
    safe_se = np.where(se > 0.0, se, 1e-12)

    return cov_beta, se, safe_se, diag_cov


class RidgeLinearRegression:
    """Analytical closed-form Ridge (L2) regression in pure NumPy with train-only scaling."""

    def __init__(
        self,
        alpha: float = 1.0,
        fit_intercept: bool = True,
        min_prediction: float = 1e-6,
    ) -> None:
        if alpha < 0.0:
            raise ValueError(f"Alpha must be non-negative, got {alpha}")
        self.alpha = alpha
        self.fit_intercept = fit_intercept
        self.min_prediction = min_prediction

        # Fitted state
        self.coef_: np.ndarray | None = None
        self.intercept_: float = 0.0
        self.scaler_mean_: np.ndarray | None = None
        self.scaler_scale_: np.ndarray | None = None
        self.is_fitted_: bool = False
        self.feature_names_: list[str] = []

    def fit(
        self,
        x_raw: np.ndarray,
        y_raw: np.ndarray,
        feature_names: Sequence[str] | None = None,
    ) -> RidgeLinearRegression:
        """Fit Ridge regression strictly on training observations."""
        if not np.all(np.isfinite(x_raw)):
            raise NonFiniteFeatureError("Input feature matrix contains NaN or Inf")
        if not np.all(np.isfinite(y_raw)):
            raise NonFiniteFeatureError("Target array contains NaN or Inf")

        n, p = x_raw.shape
        if n < 2:
            raise InsufficientSamplesError(f"Insufficient samples to fit Ridge regression: N={n}")

        if feature_names is not None:
            if len(feature_names) != p:
                raise FeatureDimensionMismatchError(
                    f"Feature names count {len(feature_names)} != feature count {p}"
                )
            self.feature_names_ = list(feature_names)
        else:
            self.feature_names_ = [f"feat_{i}" for i in range(p)]

        # 1. Train-only feature standardization
        self.scaler_mean_ = np.mean(x_raw, axis=0)
        scale = np.std(x_raw, axis=0, ddof=0)
        scale[scale == 0.0] = 1.0
        self.scaler_scale_ = scale

        x_scaled = (x_raw - self.scaler_mean_) / self.scaler_scale_

        # 2. Centering target for intercept
        if self.fit_intercept:
            self.intercept_ = float(np.mean(y_raw))
            y_centered = y_raw - self.intercept_
        else:
            self.intercept_ = 0.0
            y_centered = y_raw

        # 3. Closed-form Ridge solution: beta = (X^T X + alpha * I)^(-1) X^T y
        xtx = x_scaled.T @ x_scaled
        identity = np.eye(p, dtype=np.float64)
        regularized_system = xtx + self.alpha * identity

        # Numerical solve using cholesky or lstsq fallback
        try:
            self.coef_ = np.linalg.solve(regularized_system, x_scaled.T @ y_centered)
        except np.linalg.LinAlgError:
            self.coef_ = np.linalg.lstsq(regularized_system, x_scaled.T @ y_centered, rcond=None)[0]

        self.is_fitted_ = True
        return self

    def predict(self, x_raw: np.ndarray) -> np.ndarray:
        """Predict out-of-sample targets using frozen training-fitted parameters."""
        if (
            not self.is_fitted_
            or self.coef_ is None
            or self.scaler_mean_ is None
            or self.scaler_scale_ is None
        ):
            raise ModelNotFittedError("RidgeLinearRegression is not fitted")

        if not np.all(np.isfinite(x_raw)):
            raise NonFiniteFeatureError("Prediction feature matrix contains NaN or Inf")

        if x_raw.shape[1] != len(self.coef_):
            raise FeatureDimensionMismatchError(
                f"Feature dimension mismatch: expected {len(self.coef_)}, got {x_raw.shape[1]}"
            )

        # Apply frozen training scaler
        x_scaled = (x_raw - self.scaler_mean_) / self.scaler_scale_

        # Point predictions
        preds = self.intercept_ + x_scaled @ self.coef_

        # Non-negative volatility projection
        clipped = np.maximum(preds, self.min_prediction)
        return np.asarray(clipped, dtype=np.float64)

    def tune_alpha_gcv(
        self,
        x_raw: np.ndarray,
        y_raw: np.ndarray,
        candidate_alphas: Sequence[float] = (0.01, 0.1, 1.0, 10.0, 100.0, 1000.0),
    ) -> float:
        """Select optimal alpha via Generalized Cross-Validation (GCV) on training partition."""
        n, p = x_raw.shape
        mu_x = np.mean(x_raw, axis=0)
        scale_x = np.std(x_raw, axis=0, ddof=0)
        scale_x[scale_x == 0.0] = 1.0
        x_scaled = (x_raw - mu_x) / scale_x

        y_mean = float(np.mean(y_raw))
        y_centered = y_raw - y_mean

        # Singular Value Decomposition of X_scaled: X = U S V^T
        try:
            _, s_vals, _ = np.linalg.svd(x_scaled, full_matrices=False)
            s_sq = np.asarray(s_vals**2, dtype=np.float64)
        except np.linalg.LinAlgError:
            s_sq = np.asarray(np.linalg.eigvalsh(x_scaled.T @ x_scaled), dtype=np.float64)

        best_alpha = candidate_alphas[0]
        lowest_gcv = float("inf")

        identity = np.eye(p)
        xtx = x_scaled.T @ x_scaled

        for a in candidate_alphas:
            try:
                beta_a = np.linalg.solve(xtx + a * identity, x_scaled.T @ y_centered)
            except np.linalg.LinAlgError:
                continue

            y_hat = y_mean + x_scaled @ beta_a
            mse = float(np.mean((y_raw - y_hat) ** 2))

            # Effective degrees of freedom: Tr(H_a) = sum_i (s_i^2 / (s_i^2 + a))
            tr_h = float(np.sum(s_sq / (s_sq + a)))
            denom = max(1e-5, (1.0 - tr_h / n)) ** 2
            gcv_score = mse / denom

            if gcv_score < lowest_gcv:
                lowest_gcv = gcv_score
                best_alpha = a

        self.alpha = best_alpha
        return best_alpha


@dataclass(frozen=True)
class HARConfig:
    """Configuration for HAR-RV volatility forecasting model."""

    model_type: Literal["HAR-RV", "HAR-RV-GK"] = "HAR-RV"
    alpha: float = 1.0
    tune_alpha: bool = True
    candidate_alphas: tuple[float, ...] = (0.01, 0.1, 1.0, 10.0, 100.0, 1000.0)
    fit_intercept: bool = True
    horizon: int = 4
    min_prediction: float = 1e-6


class HARVolatilityModel(MLModel):
    """Heterogeneous Autoregressive Realized Volatility forecasting model.

    Implements:
    - HAR-RV: multi-component model with hourly, daily (24h), and weekly (168h) components.
    - HAR-RV-GK: enhanced with Parkinson and Garman-Klass range-based volatility.
    """

    def __init__(
        self,
        *,
        model_id: str = "har-rv-volatility",
        name: str = "HAR-RV Volatility Model",
        version: str = "1.0.0",
        config: HARConfig | None = None,
    ) -> None:
        self._model_id = model_id
        self._name = name
        self._version = version
        self.config = config or HARConfig()

        self.ridge_ = RidgeLinearRegression(
            alpha=self.config.alpha,
            fit_intercept=self.config.fit_intercept,
            min_prediction=self.config.min_prediction,
        )
        self.is_fitted_: bool = False
        self.feature_names_: list[str] = []
        self.hac_summary_: dict[str, Any] = {}

    def model_id(self) -> str:
        return self._model_id

    def name(self) -> str:
        return self._name

    def version(self) -> str:
        return self._version

    def fit_model(
        self,
        x_train: np.ndarray,
        y_train: np.ndarray,
        feature_names: Sequence[str],
        bandwidth: int | None = None,
    ) -> HARVolatilityModel:
        """Fit model with optional train-only GCV alpha tuning and Newey-West HAC inference."""
        if self.config.tune_alpha:
            self.ridge_.tune_alpha_gcv(
                x_train, y_train, candidate_alphas=self.config.candidate_alphas
            )

        self.ridge_.fit(x_train, y_train, feature_names=feature_names)
        self.is_fitted_ = True
        self.feature_names_ = list(feature_names)

        # Compute HAC Newey-West inference
        bw = bandwidth if bandwidth is not None else max(1, self.config.horizon - 1)
        preds_train = self.ridge_.predict(x_train)
        resids_train = y_train - preds_train

        if (
            self.ridge_.scaler_mean_ is None
            or self.ridge_.scaler_scale_ is None
            or self.ridge_.coef_ is None
        ):
            raise ModelNotFittedError("Ridge regression failed to fit parameters.")

        x_scaled = (x_train - self.ridge_.scaler_mean_) / self.ridge_.scaler_scale_
        _, se, safe_se, _ = compute_newey_west_covariance(x_scaled, resids_train, bandwidth=bw)

        t_stats = self.ridge_.coef_ / safe_se
        p_vals = np.array([float(math.erfc(abs(t) / math.sqrt(2.0))) for t in t_stats])

        coef_map: dict[str, Any] = {}
        for i, name in enumerate(self.feature_names_):
            coef_map[name] = {
                "coef": float(self.ridge_.coef_[i]),
                "hac_se": float(se[i]),
                "t_stat": float(t_stats[i]),
                "p_value": float(p_vals[i]),
                "is_significant_5pct": bool(p_vals[i] < 0.05),
            }

        self.hac_summary_ = {
            "bandwidth": bw,
            "alpha": self.ridge_.alpha,
            "intercept": self.ridge_.intercept_,
            "coefficients": coef_map,
        }

        return self

    def predict_volatility(self, x_matrix: np.ndarray) -> np.ndarray:
        """Predict future realized volatility on unseen out-of-sample data."""
        if not self.is_fitted_:
            raise ModelNotFittedError(f"Model {self._model_id} is not fitted.")
        return self.ridge_.predict(x_matrix)

    def train(self, *, dataset_id: str, parameters: dict[str, Any]) -> TrainingResult:
        """Domain MLModel interface implementation."""
        x_data = parameters.get("x_train")
        y_data = parameters.get("y_train")
        feat_names = parameters.get("feature_names", [])
        if x_data is None or y_data is None:
            raise InsufficientSamplesError("train requires 'x_train' and 'y_train' in parameters")

        bw = parameters.get("bandwidth", self.config.horizon - 1)
        self.fit_model(np.asarray(x_data), np.asarray(y_data), feat_names, bandwidth=bw)

        return TrainingResult(
            job_id=str(uuid4()),
            model_id=self.model_id(),
            dataset_id=dataset_id,
            state=TrainingJobState.COMPLETED,
            artifact_uri=f"memory://models/{self.model_id()}/{self.version()}",
            metrics={
                "alpha": float(self.ridge_.alpha),
                "intercept": float(self.ridge_.intercept_),
            },
            metadata={"hac_summary": str(self.hac_summary_)},
            completed_at=utc_now(),
        )

    def predict(self, *, inputs: tuple[dict[str, Any], ...]) -> PredictionResult:
        """Domain MLModel inference interface."""
        if not self.is_fitted_:
            raise ModelNotFittedError(f"Model {self._model_id} is not fitted.")

        x_rows = []
        for inp in inputs:
            row = [float(inp.get(fn, 0.0)) for fn in self.feature_names_]
            x_rows.append(row)

        preds = self.predict_volatility(np.array(x_rows, dtype=np.float64))
        outputs = tuple(
            {"index": idx, "predicted_volatility": float(p)} for idx, p in enumerate(preds)
        )
        return PredictionResult(
            inference_id=str(uuid4()),
            model_id=self.model_id(),
            model_version=self.version(),
            outputs=outputs,
            metadata={"count": str(len(inputs))},
            completed_at=utc_now(),
        )

    def evaluate(
        self,
        *,
        dataset_id: str,
        predictions: tuple[dict[str, Any], ...],
    ) -> EvaluationResult:
        """Domain MLModel evaluation interface."""
        evaluation_id = str(uuid4())
        metrics = EvaluationMetrics(
            evaluation_id=evaluation_id,
            model_id=self.model_id(),
            values={"count": float(len(predictions))},
        )
        return EvaluationResult(
            evaluation_id=evaluation_id,
            model_id=self.model_id(),
            dataset_id=dataset_id,
            state=EvaluationState.COMPLETED,
            metrics=metrics,
        )
