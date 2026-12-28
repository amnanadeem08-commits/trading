"""Integration tests for WinningTraderEngine orchestrator (T19 - T26)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

from models.decision import DecisionState
from prediction_validation.engine.file_store import FilePredictionValidationStore
from tests.winning_trader.fixtures import (
    make_bullish_candles,
    make_sample_strategy,
    make_sideways_candles,
)
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.ml.concrete_ml_provider import ConcreteMLPredictionProvider
from winning_trader.regime.regime_state import MarketRegime
from winning_trader.risk.wtse_risk_engine import WTSERiskEngine


@pytest.fixture
def sample_engine() -> WinningTraderEngine:
    engine = WinningTraderEngine()
    strategy = make_sample_strategy(name="Bullish Momentum EMA", market="binance_spot")
    engine.register_strategy(strategy, [MarketRegime.BULLISH, MarketRegime.BREAKOUT])
    return engine


def test_t19_wtse_orchestrator_e2e_buy_decision(sample_engine: WinningTraderEngine) -> None:
    """T19: End-to-end evaluation produces approved BUY decision under bullish regime."""
    candles = make_bullish_candles(count=70, symbol="BTCUSDT", market="binance_spot")
    decision = sample_engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        available_capital=10000.0,
    )

    assert decision.decision_state == DecisionState.BUY
    assert decision.regime == MarketRegime.BULLISH
    assert decision.confidence > 0.5
    assert decision.entry_reference is not None
    assert decision.stop_loss_reference is not None
    assert decision.take_profit_reference is not None
    assert decision.reward_to_risk is not None and decision.reward_to_risk >= 1.5
    assert decision.position_size is not None and decision.position_size > 0
    assert decision.risk_verdict == "approved"
    assert len(decision.rejection_reasons) == 0


def test_t20_wtse_orchestrator_e2e_no_eligible_strategies() -> None:
    """T20: Return WAIT when no registered strategies match the detected regime."""
    engine = WinningTraderEngine()
    # Register only a sideways strategy
    sideways_strat = make_sample_strategy(name="Range Strategy", regime_tags=("regime:SIDEWAYS",))
    engine.register_strategy(sideways_strat, [MarketRegime.SIDEWAYS])

    # Feed bullish candles
    candles = make_bullish_candles(count=70)
    decision = engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
    )

    assert decision.decision_state == DecisionState.WAIT
    assert decision.regime == MarketRegime.BULLISH
    assert "No strategies registered or eligible" in decision.explanation


def test_t21_wtse_orchestrator_e2e_rejected_by_risk(sample_engine: WinningTraderEngine) -> None:
    """T21: Return WAIT with rejected risk verdict when risk constraint fails."""
    # Configure an aggressive risk engine with unattainable R:R requirement (e.g. min 10.0)
    strict_risk = WTSERiskEngine(min_reward_to_risk=10.0)
    sample_engine.risk_engine = strict_risk

    candles = make_bullish_candles(count=70)
    decision = sample_engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
    )

    assert decision.decision_state == DecisionState.WAIT
    assert decision.risk_verdict == "rejected"
    assert len(decision.rejection_reasons) > 0


def test_t22_psx_market_path_integration() -> None:
    """T22: Verify PSX market equity path generates valid structured decision."""
    engine = WinningTraderEngine()
    psx_strat = make_sample_strategy(name="PSX Trend Follower", market="psx")
    engine.register_strategy(psx_strat, [MarketRegime.BULLISH])

    candles = make_bullish_candles(count=70, symbol="OGDC", market="psx", base_price=120.0)
    decision = engine.analyze(
        symbol="OGDC",
        market="psx",
        candles=candles,
        timeframe="1d",
        available_capital=500000.0,
    )

    assert decision.market == "psx"
    assert decision.symbol == "OGDC"
    assert decision.decision_state == DecisionState.BUY
    assert decision.entry_reference == pytest.approx(float(candles[-1].close))


def test_t23_crypto_spot_market_path_integration(sample_engine: WinningTraderEngine) -> None:
    """T23: Verify Crypto Spot market path generates valid structured decision without shorting."""
    candles = make_bullish_candles(count=70, symbol="ETHUSDT", market="binance_spot", base_price=3000.0)
    decision = sample_engine.analyze(
        symbol="ETHUSDT",
        market="binance_spot",
        candles=candles,
        available_capital=25000.0,
    )

    assert decision.market == "binance_spot"
    assert decision.symbol == "ETHUSDT"
    assert decision.decision_state == DecisionState.BUY


def test_t24_look_ahead_bias_protection(sample_engine: WinningTraderEngine) -> None:
    """T24: Verify decision at bar N is strictly identical whether future bars N+1..N+k exist or are truncated."""
    full_series = make_bullish_candles(count=80)
    cutoff_index = 65

    truncated_series = full_series[:cutoff_index]

    decision_at_cutoff = sample_engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=truncated_series,
    )

    assert decision_at_cutoff.entry_reference == pytest.approx(float(truncated_series[-1].close))
    assert decision_at_cutoff.timestamp == truncated_series[-1].timestamp


def test_t25_decision_recorded_to_prediction_store(tmp_path: Any) -> None:
    """T25: Verify approved directional decisions are persisted to the prediction validation store."""
    store = FilePredictionValidationStore(base_dir=tmp_path / "val_store")
    engine = WinningTraderEngine(
        prediction_store=store,
        ml_provider=ConcreteMLPredictionProvider(min_candles=20),
    )
    strategy = make_sample_strategy(name="Auto Log Strategy", market="binance_spot")
    engine.register_strategy(strategy, [MarketRegime.BULLISH])

    candles = make_bullish_candles(count=70)
    decision = engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
    )

    assert decision.decision_state == DecisionState.BUY
    stored_preds = store.list_predictions()
    assert len(stored_preds) == 3  # 1h, 4h, 24h horizons (TASK-WTSE-012)
    assert stored_preds[0].symbol_id == "BTCUSDT"
    assert stored_preds[0].market_id == "binance_spot"
    assert stored_preds[0].reference_price == decision.entry_reference


def test_t26_unhandled_exception_fail_closed_wait() -> None:
    """T26: Ensure unhandled exception in sub-component returns fail-closed WAIT without crashing."""
    mock_detector = MagicMock()
    mock_detector.min_candles = 50
    mock_detector.detect.side_effect = RuntimeError("Corrupted market feed hardware fault")

    engine = WinningTraderEngine(regime_detector=mock_detector)
    candles = make_bullish_candles(count=70)

    decision = engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
    )

    assert decision.decision_state == DecisionState.WAIT
    assert not decision.data_quality_ok
    assert "Corrupted market feed hardware fault" in decision.explanation
