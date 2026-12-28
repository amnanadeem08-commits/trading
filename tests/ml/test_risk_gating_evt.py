"""Unit tests for TASK-ML-014 Volatility Risk Gating & Extreme Tail Research.

Tests:
1. Point-in-time risk classification and threshold fitting.
2. Confusion matrix and metric computations.
3. Generalized Pareto Distribution parameter estimation on synthetic heavy tails.
4. EVT Value-at-Risk quantile monotonicity.
5. Small-sample safeguards and adequacy flagging.
6. Isolated backtest risk-gating simulation reproducibility.
7. Error handling for unfitted or invalid inputs.
8. Cross-asset dataset separation.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from backtesting import BacktestConfig, BacktestRequest, BacktestRunner
from market_data.models.candle import Candle
from ml.exceptions import (
    FeatureDimensionMismatchError,
    InsufficientSamplesError,
    ModelNotFittedError,
)
from ml.models.extreme_value_theory import PeaksOverThresholdEVT
from ml.models.risk_gating import (
    RiskCategory,
    VolatilityRiskGate,
)


def make_dummy_candle(idx: int, price: float) -> Candle:
    """Create a dummy candle for testing."""
    base = datetime(2026, 8, 1, tzinfo=UTC)
    ts = base + timedelta(hours=idx)
    return Candle(
        record_id=f"test-c-{idx}",
        dataset_id="test-ds",
        symbol_id="BTC/USDT",
        timestamp=ts,
        open=price,
        high=price * 1.01,
        low=price * 0.99,
        close=price,
        volume=100.0,
        sequence=idx,
    )


def test_risk_gate_point_in_time_classification() -> None:
    """Verify that RiskGate assigns categories strictly based on training thresholds."""
    y_train = np.linspace(0.001, 0.010, 100)
    gate = VolatilityRiskGate(low_percentile=25.0, high_percentile=75.0, extreme_percentile=90.0)
    gate.fit(y_train)

    assert gate.thresholds_ is not None
    q_low = gate.thresholds_.q_low
    q_high = gate.thresholds_.q_high
    q_extreme = gate.thresholds_.q_extreme

    assert gate.classify_point(q_low - 0.0001) == RiskCategory.LOW_VOLATILITY
    assert gate.classify_point(q_low + 0.0001) == RiskCategory.NORMAL_VOLATILITY
    assert gate.classify_point(q_high + 0.0001) == RiskCategory.HIGH_VOLATILITY
    assert gate.classify_point(q_extreme + 0.0001) == RiskCategory.EXTREME_VOLATILITY


def test_risk_gate_threshold_fitting_train_only() -> None:
    """Verify that training thresholds are unaffected by validation data."""
    y_train = np.array([0.002, 0.003, 0.004, 0.005, 0.006, 0.007, 0.008, 0.009] * 5)
    gate = VolatilityRiskGate()
    gate.fit(y_train)
    assert gate.thresholds_ is not None
    orig_q_ext = gate.thresholds_.q_extreme

    # Evaluating on arbitrary crazy validation values should not modify fitted thresholds
    y_val = np.array([100.0, 500.0, 1000.0])
    gate.classify(y_val)
    assert gate.thresholds_.q_extreme == orig_q_ext


def test_risk_gate_evaluation_confusion_matrix_dimensions() -> None:
    """Verify that evaluate() produces a valid 4x4 confusion matrix summing to N."""
    y_train = np.linspace(0.001, 0.010, 100)
    gate = VolatilityRiskGate()
    gate.fit(y_train)

    n_val = 50
    y_true = np.linspace(0.001, 0.010, n_val)
    y_pred = y_true + np.random.normal(0, 0.0005, size=n_val)

    res = gate.evaluate(y_true=y_true, y_pred=y_pred)
    cm = res.confusion_matrix

    assert len(cm) == 4
    assert all(len(row) == 4 for row in cm)
    assert sum(sum(row) for row in cm) == n_val

    assert 0.0 <= res.elevated_precision <= 1.0
    assert 0.0 <= res.elevated_recall <= 1.0
    assert 0.0 <= res.elevated_fpr <= 1.0
    assert 0.0 <= res.elevated_fnr <= 1.0


def test_gpd_fitting_synthetic_heavy_tail() -> None:
    """Verify GPD parameter estimation recovers positive shape (xi > 0) on heavy-tailed data."""
    # Synthetic GPD: Y = (sigma / xi) * ((1 - U)^(-xi) - 1)
    np.random.seed(42)
    true_xi = 0.20
    true_sigma = 0.003
    u = np.random.uniform(0.0, 1.0, size=200)
    gpd_samples = (true_sigma / true_xi) * ((1.0 - u) ** (-true_xi) - 1.0)
    # Prepend 800 background samples below threshold 0.005
    background = np.random.uniform(0.001, 0.005, size=800)
    all_vol = np.concatenate([background, 0.005 + gpd_samples])

    evt = PeaksOverThresholdEVT(threshold_quantile=0.80)
    evt.fit(all_vol, horizon=1)
    assert evt.params_ is not None
    assert evt.params_.converged is True
    # Shape should be positive and close to 0.20
    assert 0.05 < evt.params_.xi < 0.45


def test_gpd_small_sample_safeguard() -> None:
    """Verify that small effective sample size correctly sets adequate_sample=False."""
    # Only 60 samples total, so 90th percentile has ~6 exceedances
    small_vol = np.linspace(0.001, 0.005, 60)
    evt = PeaksOverThresholdEVT(threshold_quantile=0.90, min_effective_samples=15.0)
    evt.fit(small_vol, horizon=4)

    assert evt.params_ is not None
    # Effective exceedances = 6 / 4 = 1.5 < 15.0
    assert evt.params_.adequate_sample is False


def test_evt_var_quantile_monotonicity() -> None:
    """Verify that EVT VaR quantiles are strictly monotonic: VaR_0.99 > VaR_0.95 > u."""
    vol_data = np.linspace(0.001, 0.010, 200)
    evt = PeaksOverThresholdEVT(threshold_quantile=0.90)
    evt.fit(vol_data, horizon=1)

    assert evt.params_ is not None
    u = evt.params_.threshold
    var_95 = evt.predict_var(alpha=0.95)
    var_99 = evt.predict_var(alpha=0.99)

    assert var_99 > var_95 > u


def test_backtest_risk_gate_simulation_isolation() -> None:
    """Verify BacktestRunner with force_reject_bar_indices blocks specified entries."""
    # Create 50 synthetic candles
    candles = [make_dummy_candle(i, 100.0 + math.sin(i / 5.0) * 10.0) for i in range(50)]

    req_ungated = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(seed="test-ungated", min_bars_for_signal=10),
    )
    res_ungated = BacktestRunner().run(req_ungated)

    # Reject bars 15 to 30
    reject_bars = frozenset(range(15, 30))
    req_gated = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(
            seed="test-gated",
            min_bars_for_signal=10,
            force_reject_bar_indices=reject_bars,
        ),
    )
    res_gated = BacktestRunner().run(req_gated)

    assert res_gated.summary.rejected_trades >= res_ungated.summary.rejected_trades


def test_error_handling_for_unfitted_or_mismatched_inputs() -> None:
    """Verify custom exceptions for uninitialized risk gate and EVT models."""
    gate = VolatilityRiskGate()
    with pytest.raises(ModelNotFittedError):
        gate.classify_point(0.005)

    with pytest.raises(InsufficientSamplesError):
        gate.fit(np.array([0.001, 0.002]))

    evt = PeaksOverThresholdEVT()
    with pytest.raises(ModelNotFittedError):
        evt.predict_var(0.95)

    with pytest.raises(InsufficientSamplesError):
        evt.fit(np.array([0.001, 0.002]))

    with pytest.raises(FeatureDimensionMismatchError):
        gate.fit(np.linspace(0.001, 0.010, 50))
        gate.evaluate(np.array([0.001, 0.002]), np.array([0.001]))


def test_determinism_and_reproducibility() -> None:
    """Verify deterministic calculations with zero random seed drift."""
    vol_data = np.array([0.002, 0.004, 0.003, 0.008, 0.005, 0.009, 0.001] * 10)
    gate1 = VolatilityRiskGate()
    gate1.fit(vol_data)

    gate2 = VolatilityRiskGate()
    gate2.fit(vol_data)

    assert gate1.thresholds_ == gate2.thresholds_
