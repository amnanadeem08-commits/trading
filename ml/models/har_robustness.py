"""TASK-ML-013: HAR Volatility Model Robustness & Uncertainty Extensions.

Implements:
1. Downside and upside realized semi-variance / semi-volatility estimators
   (Patton & Sheppard, 2015).
2. Mean-anchored shrinkage models combining HAR-RV predictions with unconditional training mean
   using effective sample size (DOF) or train-only chronological cross-validation.
3. Uncertainty-aware predictive volatility bands (conformal residual quantiles and multiplicative
   scaling) with marginal coverage, calibration error, band sharpness, and extreme tail coverage.

Pure NumPy implementation. Strictly research-only; zero trading or live execution integration.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from ml.exceptions import (
    FeatureDimensionMismatchError,
    InsufficientSamplesError,
    ModelNotFittedError,
)
from ml.models.har_volatility import HARVolatilityModel, RidgeLinearRegression


def compute_realized_semivariance(
    returns: np.ndarray,
    window: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute point-in-time upside and downside realized semivariance and semi-volatility.

    For returns r_t over trailing lookback K:
    - Positive semivariance: RS^+(t) = sum_{i=0}^{K-1} r_{t-i}^2 * I(r_{t-i} > 0)
    - Downside semivariance: RS^-(t) = sum_{i=0}^{K-1} r_{t-i}^2 * I(r_{t-i} < 0)
    - Positive semi-volatility: sigma^+(t) = sqrt(RS^+(t) / K)
    - Downside semi-volatility: sigma^-(t) = sqrt(RS^-(t) / K)

    Parameters
    ----------
    returns : np.ndarray
        1D array of log returns of length N.
    window : int
        Trailing lookback window size K >= 2.

    Returns
    -------
    tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]
        (semi_vol_pos, semi_vol_neg, semi_var_pos, semi_var_neg), each of length N.
        Values before index `window` are NaN.
    """
    if window < 2:
        raise ValueError(f"Window must be at least 2, got {window}")

    n = len(returns)
    semi_var_pos = np.full(n, np.nan, dtype=np.float64)
    semi_var_neg = np.full(n, np.nan, dtype=np.float64)
    semi_vol_pos = np.full(n, np.nan, dtype=np.float64)
    semi_vol_neg = np.full(n, np.nan, dtype=np.float64)

    r_pos_sq = np.where(returns > 0.0, returns**2, 0.0)
    r_neg_sq = np.where(returns < 0.0, returns**2, 0.0)

    for t in range(window, n + 1):
        idx = t - 1
        pos_sum = float(np.sum(r_pos_sq[t - window : t]))
        neg_sum = float(np.sum(r_neg_sq[t - window : t]))

        semi_var_pos[idx] = pos_sum
        semi_var_neg[idx] = neg_sum
        semi_vol_pos[idx] = math.sqrt(pos_sum / window)
        semi_vol_neg[idx] = math.sqrt(neg_sum / window)

    return semi_vol_pos, semi_vol_neg, semi_var_pos, semi_var_neg


def estimate_dof_shrinkage_weight(
    n_train: int,
    horizon: int,
    n_features: int,
) -> float:
    """Calculate theoretical shrinkage weight toward unconditional mean based on effective DOF.

    Multi-step target aggregation induces an MA(H-1) error process. The effective
    sample size is N_eff = N_train / H.
    The Stein/variance-ratio shrinkage weight is:
    w = p / (p + N_eff) = (p * H) / (p * H + N_train)
    """
    if n_train <= 0 or horizon <= 0 or n_features <= 0:
        return 0.0

    n_eff = float(n_train) / float(horizon)
    w = float(n_features) / (float(n_features) + n_eff)
    return float(np.clip(w, 0.0, 1.0))


def estimate_inner_cv_shrinkage_weight(
    x_train: np.ndarray,
    y_train: np.ndarray,
    alpha: float,
    horizon: int,
    split_ratio: float = 0.70,
    grid_points: int = 21,
) -> float:
    """Estimate optimal shrinkage weight w in [0, 1] using inner temporal walk-forward split.

    Parameters
    ----------
    x_train : np.ndarray
        Training feature matrix (N, p).
    y_train : np.ndarray
        Training target array (N,).
    alpha : float
        Ridge regularization strength.
    horizon : int
        Forecasting horizon H (purge window).
    split_ratio : float
        Fraction of training observations allocated to early train.
    grid_points : int
        Number of candidate weights in [0.0, 1.0].

    Returns
    -------
    float
        Selected optimal weight w_cv in [0.0, 1.0].
    """
    n, p = x_train.shape
    split_idx = int(n * split_ratio)

    # Enforce purge window H between inner train and inner validation
    inner_train_end = split_idx - horizon
    if inner_train_end <= p or split_idx >= n:
        # Fallback to theoretical DOF weight if inner split has insufficient samples
        return estimate_dof_shrinkage_weight(n, horizon, p)

    x_inner_tr = x_train[:inner_train_end]
    y_inner_tr = y_train[:inner_train_end]

    x_inner_val = x_train[split_idx:]
    y_inner_val = y_train[split_idx:]

    inner_model = RidgeLinearRegression(alpha=alpha)
    inner_model.fit(x_inner_tr, y_inner_tr)
    y_hat_val = inner_model.predict(x_inner_val)
    mean_tr = float(np.mean(y_inner_tr))

    best_w = 0.0
    lowest_mse = float("inf")

    candidate_weights = np.linspace(0.0, 1.0, grid_points)
    for w in candidate_weights:
        pred_blend = (1.0 - w) * y_hat_val + w * mean_tr
        mse = float(np.mean((y_inner_val - pred_blend) ** 2))
        if mse < lowest_mse:
            lowest_mse = mse
            best_w = float(w)

    return best_w


@dataclass(frozen=True)
class PredictiveBandResult:
    """Evaluation result for uncertainty-aware predictive volatility bands."""

    nominal_level: float
    method: Literal["additive_conformal", "multiplicative_conformal", "parametric_gaussian"]
    marginal_coverage: float
    calibration_error: float
    mean_band_width: float
    extreme_event_coverage: float
    upper_bounds: np.ndarray


class PredictiveVolatilityBands:
    """Computes and evaluates uncertainty-aware predictive volatility bounds."""

    def __init__(
        self,
        nominal_level: float = 0.90,
        min_prediction: float = 1e-6,
    ) -> None:
        if not (0.50 < nominal_level < 1.0):
            raise ValueError(f"Nominal level must be in (0.5, 1.0), got {nominal_level}")
        self.nominal_level = nominal_level
        self.min_prediction = min_prediction

        # Fitted calibration parameters
        self.is_fitted_: bool = False
        self.q_additive_: float = 0.0
        self.q_multiplicative_: float = 1.0
        self.residual_std_: float = 0.0

    def fit_calibration(
        self,
        y_train_true: np.ndarray,
        y_train_pred: np.ndarray,
    ) -> PredictiveVolatilityBands:
        """Fit empirical quantiles strictly on training fold predictions and targets."""
        if len(y_train_true) != len(y_train_pred):
            raise FeatureDimensionMismatchError("Length of true and predicted targets must match")
        if len(y_train_true) < 10:
            raise InsufficientSamplesError(
                f"Need at least 10 samples to calibrate predictive bands, got {len(y_train_true)}"
            )

        residuals = y_train_true - y_train_pred
        percentile_val = self.nominal_level * 100.0

        # 1. Additive conformal residual quantile
        self.q_additive_ = float(np.percentile(residuals, percentile_val))

        # 2. Multiplicative scale factor quantile
        safe_pred = np.maximum(y_train_pred, self.min_prediction)
        ratios = y_train_true / safe_pred
        self.q_multiplicative_ = float(np.percentile(ratios, percentile_val))

        # 3. Parametric residual standard deviation
        self.residual_std_ = float(np.std(residuals, ddof=1))

        self.is_fitted_ = True
        return self

    def predict_upper_bound(
        self,
        y_pred: np.ndarray,
        method: Literal[
            "additive_conformal", "multiplicative_conformal", "parametric_gaussian"
        ] = "additive_conformal",
    ) -> np.ndarray:
        """Predict the 90th-percentile volatility upper bound."""
        if not self.is_fitted_:
            raise ModelNotFittedError("PredictiveVolatilityBands is not calibrated.")

        safe_pred = np.maximum(y_pred, self.min_prediction)

        if method == "additive_conformal":
            upper = safe_pred + self.q_additive_
        elif method == "multiplicative_conformal":
            upper = safe_pred * self.q_multiplicative_
        elif method == "parametric_gaussian":
            # Normal quantile z_0.90 ~ 1.28155
            z_score = 1.2815515655446004 if self.nominal_level == 0.90 else math.sqrt(2.0) * 0.90
            upper = safe_pred + z_score * self.residual_std_
        else:
            raise ValueError(f"Unknown method {method}")

        return np.asarray(np.maximum(upper, self.min_prediction), dtype=np.float64)

    def evaluate_coverage(
        self,
        y_true: np.ndarray,
        y_pred: np.ndarray,
        method: Literal[
            "additive_conformal", "multiplicative_conformal", "parametric_gaussian"
        ] = "additive_conformal",
        extreme_percentile: float = 90.0,
    ) -> PredictiveBandResult:
        """Evaluate marginal coverage, calibration error, width, and extreme-event coverage."""
        upper = self.predict_upper_bound(y_pred, method=method)

        # 1. Marginal coverage
        covered = y_true <= upper
        marginal_cov = float(np.mean(covered))
        cal_error = abs(marginal_cov - self.nominal_level)

        # 2. Mean band width (sharpness)
        width = float(np.mean(upper - y_pred))

        # 3. Extreme volatility coverage (top 10% realized volatility in test set)
        threshold = float(np.percentile(y_true, extreme_percentile))
        extreme_mask = y_true >= threshold
        if np.any(extreme_mask):
            extreme_cov = float(np.mean(y_true[extreme_mask] <= upper[extreme_mask]))
        else:
            extreme_cov = 1.0

        return PredictiveBandResult(
            nominal_level=self.nominal_level,
            method=method,
            marginal_coverage=marginal_cov,
            calibration_error=cal_error,
            mean_band_width=width,
            extreme_event_coverage=extreme_cov,
            upper_bounds=upper,
        )


class ShrinkageHARModel:
    """Mean-anchored shrinkage HAR model combining base predictions with training mean."""

    def __init__(
        self,
        base_model: RidgeLinearRegression | HARVolatilityModel,
        shrinkage_weight: float = 0.0,
    ) -> None:
        if not (0.0 <= shrinkage_weight <= 1.0):
            raise ValueError(f"Shrinkage weight must be in [0, 1], got {shrinkage_weight}")
        self.base_model = base_model
        self.shrinkage_weight = shrinkage_weight
        self.training_mean_: float | None = None
        self.is_fitted_: bool = False

    def fit(
        self,
        x_train: np.ndarray,
        y_train: np.ndarray,
        feature_names: Sequence[str] | None = None,
    ) -> ShrinkageHARModel:
        """Fit base model and record unconditional training mean."""
        if isinstance(self.base_model, RidgeLinearRegression):
            self.base_model.fit(x_train, y_train, feature_names=feature_names)
        elif isinstance(self.base_model, HARVolatilityModel):
            fn = feature_names or [f"f_{i}" for i in range(x_train.shape[1])]
            self.base_model.fit_model(x_train, y_train, feature_names=fn)

        self.training_mean_ = float(np.mean(y_train))
        self.is_fitted_ = True
        return self

    def predict(self, x_matrix: np.ndarray) -> np.ndarray:
        """Generate mean-anchored shrinkage prediction: (1 - w) * y_hat + w * mean_train."""
        if not self.is_fitted_ or self.training_mean_ is None:
            raise ModelNotFittedError("ShrinkageHARModel is not fitted")

        if isinstance(self.base_model, RidgeLinearRegression):
            base_pred = self.base_model.predict(x_matrix)
        else:
            base_pred = self.base_model.predict_volatility(x_matrix)

        w = self.shrinkage_weight
        shrunk = (1.0 - w) * base_pred + w * self.training_mean_
        return np.asarray(shrunk, dtype=np.float64)
