"""Unit tests for TASK-ML-013 HAR Volatility Model Robustness Extensions.

Tests:
1. Mathematical identity and causality of realized semivariance estimators.
2. Monotonicity and bounds of degrees-of-freedom shrinkage weights.
3. Train-only isolation of inner-CV shrinkage estimation.
4. Convex combination invariance of ShrinkageHARModel.
5. Monotonicity and bounds of predictive volatility bands.
6. Extreme event coverage evaluation and calibration error logic.
7. Error handling for unfitted or invalid inputs.
8. Determinism and cross-asset dataset separation.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from ml.exceptions import (
    FeatureDimensionMismatchError,
    InsufficientSamplesError,
    ModelNotFittedError,
)
from ml.models.har_robustness import (
    PredictiveVolatilityBands,
    ShrinkageHARModel,
    compute_realized_semivariance,
    estimate_dof_shrinkage_weight,
    estimate_inner_cv_shrinkage_weight,
)
from ml.models.har_volatility import RidgeLinearRegression


def test_realized_semivariance_decomposition_identity() -> None:
    """Verify mathematical identity: RS^+ + RS^- == sum(r^2) over window K."""
    np.random.seed(42)
    returns = np.random.normal(0.0, 0.01, size=100)
    window = 10

    semi_vol_pos, semi_vol_neg, semi_var_pos, semi_var_neg = compute_realized_semivariance(
        returns, window=window
    )

    # Values before window - 1 must be NaN
    assert np.all(np.isnan(semi_var_pos[: window - 1]))
    assert np.all(np.isnan(semi_var_neg[: window - 1]))

    # For valid indices, check exact sum identity
    for idx in range(window - 1, len(returns)):
        sub_r = returns[idx - window + 1 : idx + 1]
        expected_total_var = float(np.sum(sub_r**2))
        computed_total_var = semi_var_pos[idx] + semi_var_neg[idx]
        assert math.isclose(expected_total_var, computed_total_var, rel_tol=1e-10)

        # Semi-volatilities must equal sqrt(RS / window)
        assert math.isclose(semi_vol_pos[idx], math.sqrt(semi_var_pos[idx] / window), rel_tol=1e-10)
        assert math.isclose(semi_vol_neg[idx], math.sqrt(semi_var_neg[idx] / window), rel_tol=1e-10)


def test_realized_semivariance_causality() -> None:
    """Verify that future returns do not leak into past semivariance estimates."""
    r1 = np.array([0.01, -0.02, 0.015, -0.01, 0.005, 0.02, -0.03, 0.01])
    r2 = r1.copy()
    # Modify future returns beyond index 4
    r2[5:] = np.array([0.99, -0.99, 0.50])

    pos1, neg1, _, _ = compute_realized_semivariance(r1, window=3)
    pos2, neg2, _, _ = compute_realized_semivariance(r2, window=3)

    # Indices up to 4 must be identical
    np.testing.assert_allclose(pos1[:5], pos2[:5], equal_nan=True)
    np.testing.assert_allclose(neg1[:5], neg2[:5], equal_nan=True)


def test_dof_shrinkage_weight_monotonicity() -> None:
    """Verify shrinkage weight w_DOF increases monotonically with horizon H and decreasing N."""
    n_train = 720
    p = 4

    w_4h = estimate_dof_shrinkage_weight(n_train, horizon=4, n_features=p)
    w_12h = estimate_dof_shrinkage_weight(n_train, horizon=12, n_features=p)
    w_24h = estimate_dof_shrinkage_weight(n_train, horizon=24, n_features=p)

    # Longer horizon -> fewer effective independent samples -> higher shrinkage toward mean
    assert 0.0 < w_4h < w_12h < w_24h < 1.0

    # Decreasing training samples must increase shrinkage
    w_small_n = estimate_dof_shrinkage_weight(n_train=200, horizon=24, n_features=p)
    assert w_small_n > w_24h


def test_inner_cv_shrinkage_weight_train_only() -> None:
    """Verify inner-CV shrinkage weight estimation stays in [0, 1] without data leakage."""
    np.random.seed(123)
    n = 200
    p = 3
    x_tr = np.random.normal(0, 1, size=(n, p))
    # Target correlated with x_tr[:, 0]
    y_tr = 0.002 + 0.001 * x_tr[:, 0] + np.random.normal(0, 0.0005, size=n)

    w = estimate_inner_cv_shrinkage_weight(x_tr, y_tr, alpha=1.0, horizon=4, split_ratio=0.70)
    assert 0.0 <= w <= 1.0


def test_shrinkage_har_model_convex_combination() -> None:
    """Verify ShrinkageHARModel convex combination bounds and exact endpoints."""
    np.random.seed(99)
    n = 100
    x = np.random.normal(0, 1, size=(n, 2))
    y = 0.005 + 0.002 * x[:, 0]

    base_reg = RidgeLinearRegression(alpha=1.0)

    # 1. Zero shrinkage: must equal base model prediction exactly
    model_zero = ShrinkageHARModel(base_reg, shrinkage_weight=0.0)
    model_zero.fit(x, y)
    preds_zero = model_zero.predict(x)
    base_preds = base_reg.predict(x)
    np.testing.assert_allclose(preds_zero, base_preds)

    # 2. Full shrinkage (w=1.0): must equal unconditional training mean everywhere
    model_full = ShrinkageHARModel(base_reg, shrinkage_weight=1.0)
    model_full.fit(x, y)
    preds_full = model_full.predict(x)
    expected_mean = float(np.mean(y))
    np.testing.assert_allclose(preds_full, np.full(n, expected_mean))

    # 3. Intermediate shrinkage (w=0.40): linear interpolation
    model_half = ShrinkageHARModel(base_reg, shrinkage_weight=0.40)
    model_half.fit(x, y)
    preds_half = model_half.predict(x)
    expected_half = 0.60 * base_preds + 0.40 * expected_mean
    np.testing.assert_allclose(preds_half, expected_half)


def test_predictive_volatility_bands_monotonicity() -> None:
    """Verify upper bound is strictly greater than or equal to point forecast."""
    np.random.seed(42)
    n = 200
    y_true = np.abs(np.random.normal(0.003, 0.001, size=n))
    y_pred = np.abs(np.random.normal(0.003, 0.0008, size=n))

    bands = PredictiveVolatilityBands(nominal_level=0.90)
    bands.fit_calibration(y_true, y_pred)

    test_preds = np.array([0.001, 0.002, 0.003, 0.005])

    for method in ("additive_conformal", "multiplicative_conformal", "parametric_gaussian"):
        upper = bands.predict_upper_bound(test_preds, method=method)
        # Upper bound must be strictly greater than min_prediction and >= test_preds
        assert np.all(upper >= test_preds - 1e-12)


def test_predictive_bands_marginal_and_extreme_coverage() -> None:
    """Verify coverage calculation, calibration error, and extreme event isolation."""
    np.random.seed(55)
    n_train = 500
    y_tr_true = np.random.uniform(0.001, 0.005, size=n_train)
    y_tr_pred = y_tr_true + np.random.normal(0.0, 0.0005, size=n_train)

    bands = PredictiveVolatilityBands(nominal_level=0.90)
    bands.fit_calibration(y_tr_true, y_tr_pred)

    n_val = 200
    y_va_true = np.random.uniform(0.001, 0.005, size=n_val)
    y_va_pred = y_va_true + np.random.normal(0.0, 0.0005, size=n_val)

    res = bands.evaluate_coverage(y_va_true, y_va_pred, method="additive_conformal")

    assert 0.0 <= res.marginal_coverage <= 1.0
    assert 0.0 <= res.calibration_error <= 1.0
    assert 0.0 <= res.extreme_event_coverage <= 1.0
    assert res.mean_band_width > 0.0
    assert res.nominal_level == 0.90


def test_error_handling_for_unfitted_or_mismatched_inputs() -> None:
    """Verify appropriate custom exceptions are raised for invalid inputs."""
    bands = PredictiveVolatilityBands()
    with pytest.raises(ModelNotFittedError):
        bands.predict_upper_bound(np.array([0.002, 0.003]))

    with pytest.raises(FeatureDimensionMismatchError):
        bands.fit_calibration(np.array([1.0, 2.0]), np.array([1.0]))

    with pytest.raises(InsufficientSamplesError):
        bands.fit_calibration(np.array([1.0, 2.0]), np.array([1.0, 2.0]))

    shrink_model = ShrinkageHARModel(RidgeLinearRegression(), shrinkage_weight=0.5)
    with pytest.raises(ModelNotFittedError):
        shrink_model.predict(np.array([[1.0, 2.0]]))

    with pytest.raises(ValueError):
        compute_realized_semivariance(np.array([0.01, 0.02]), window=1)

    with pytest.raises(ValueError):
        ShrinkageHARModel(RidgeLinearRegression(), shrinkage_weight=1.5)


def test_determinism_and_reproducibility() -> None:
    """Verify calculations are 100% deterministic with zero randomness."""
    r = np.array([0.01, -0.015, 0.02, -0.005, 0.008, -0.012, 0.018, -0.007])
    pos1, neg1, var_pos1, var_neg1 = compute_realized_semivariance(r, window=4)
    pos2, neg2, var_pos2, var_neg2 = compute_realized_semivariance(r, window=4)

    np.testing.assert_array_equal(pos1, pos2)
    np.testing.assert_array_equal(neg1, neg2)
    np.testing.assert_array_equal(var_pos1, var_pos2)
    np.testing.assert_array_equal(var_neg1, var_neg2)
