"""Unit tests for WTSERiskEngine (T12 - T16)."""

from __future__ import annotations

import pytest

from risk.engine.risk_context import RiskContext
from risk.engine.risk_state import RiskState
from winning_trader.risk.wtse_risk_engine import WTSERiskEngine


@pytest.fixture
def risk_engine() -> WTSERiskEngine:
    return WTSERiskEngine(
        default_risk_pct=0.01,
        min_trade_size=10.0,
        max_position_size=50000.0,
        min_reward_to_risk=1.5,
        max_exposure_per_asset_pct=0.20,
    )


def test_t12_wtse_risk_engine_approves_valid_trade(risk_engine: WTSERiskEngine) -> None:
    """T12: Approve valid trade with accurate ATR-based position sizing."""
    res = risk_engine.evaluate_trade(
        available_capital=10000.0,
        entry_price=100.0,
        stop_loss_price=95.0,  # SL distance = 5.0
        take_profit_price=110.0,  # TP distance = 10.0, RR = 2.0 >= 1.5
        portfolio_value=10000.0,
        existing_exposure=0.0,
    )
    assert res.is_approved
    assert res.stop_loss_distance == 5.0
    assert res.reward_to_risk == 2.0
    # Risk amount = 10000 * 0.01 = 100
    # Unit size = 100 / 5 = 20 units
    assert res.position_size == 20.0
    assert res.position_value == 2000.0
    assert len(res.rejection_reasons) == 0
    assert res.risk_score == 1.0


def test_t13_wtse_risk_engine_rejects_sub_minimum_rr(risk_engine: WTSERiskEngine) -> None:
    """T13: Reject when reward-to-risk ratio is below minimum requirement (1.5)."""
    res = risk_engine.evaluate_trade(
        available_capital=10000.0,
        entry_price=100.0,
        stop_loss_price=95.0,  # SL distance = 5.0
        take_profit_price=106.0,  # TP distance = 6.0, RR = 1.2 < 1.5
    )
    assert not res.is_approved
    assert len(res.rejection_reasons) > 0
    assert any("reward-to-risk" in r.lower() for r in res.rejection_reasons)


def test_t14_wtse_risk_engine_rejects_exposure_limit(risk_engine: WTSERiskEngine) -> None:
    """T14: Reject when existing asset exposure already meets or exceeds limit (20%)."""
    # Capital = 10000, existing exposure = 2000 (20%) -> cannot accept any more exposure
    res = risk_engine.evaluate_trade(
        available_capital=10000.0,
        entry_price=100.0,
        stop_loss_price=99.0,
        take_profit_price=105.0,
        portfolio_value=10000.0,
        existing_exposure=2000.0,
    )
    assert not res.is_approved
    assert any("exposure" in r.lower() for r in res.rejection_reasons)

    # When existing exposure is 1500 (15%), position is safely clipped to 500 (5%)
    res_clipped = risk_engine.evaluate_trade(
        available_capital=10000.0,
        entry_price=100.0,
        stop_loss_price=99.0,
        take_profit_price=105.0,
        portfolio_value=10000.0,
        existing_exposure=1500.0,
    )
    assert res_clipped.is_approved
    assert res_clipped.position_value == 500.0
    assert res_clipped.position_size == 5.0
    assert res_clipped.risk_amount == 5.0  # strictly reduced risk ($5 < $100 risk budget)


def test_t15_wtse_risk_engine_rejects_capital_or_size(risk_engine: WTSERiskEngine) -> None:
    """T15: Reject when capital is insufficient for minimum trade size."""
    res = risk_engine.evaluate_trade(
        available_capital=5.0,  # Very low capital
        entry_price=100.0,
        stop_loss_price=90.0,
        take_profit_price=120.0,
    )
    assert not res.is_approved
    assert any("below minimum trade size" in r.lower() or "capital" in r.lower() for r in res.rejection_reasons)


def test_t16_wtse_risk_engine_rejection_reason_explicit(risk_engine: WTSERiskEngine) -> None:
    """T16: Ensure rejection reasons are always explicit, descriptive, and non-empty."""
    res_zero_sl = risk_engine.evaluate_trade(
        available_capital=10000.0,
        entry_price=100.0,
        stop_loss_price=100.0,  # Zero SL distance
        take_profit_price=110.0,
    )
    assert not res_zero_sl.is_approved
    assert len(res_zero_sl.rejection_reasons) > 0
    assert all(len(reason.strip()) > 5 for reason in res_zero_sl.rejection_reasons)


def test_wtse_risk_engine_assess_interface(risk_engine: WTSERiskEngine) -> None:
    """Verify abstract RiskEngine interface compliance via assess(context)."""
    ctx = RiskContext(
        risk_id="test-ctx-1",
        correlation_id="corr-1",
        trace_id="trace-1",
        input_data={
            "available_capital": 10000.0,
            "entry_price": 100.0,
            "stop_loss_price": 95.0,
            "take_profit_price": 110.0,
        },
    )
    result = risk_engine.assess(ctx)
    assert result.engine_id == "wtse_risk_engine"
    assert result.state == RiskState.APPROVED
    assert "position_size" in result.output
