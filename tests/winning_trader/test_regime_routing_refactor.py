"""Unit and integration tests for WTSE Regime-Specific Strategy Routing Refactor (TASK-WTSE-019).

Verifies Sprint-018 Phase A:
- T-ROUTE-01: Runtime shared engine registers strategies strictly according to explicit regime matrix.
- T-ROUTE-02: RegimeRouter filters eligible strategies per regime accurately without cross-contamination.
- T-ROUTE-03: BEARISH regime in Phase A fails-closed cleanly to WAIT (pending Phase B strategy).
- T-ROUTE-04: UNCERTAIN regime fails-closed immediately to WAIT without strategy evaluation.
- T-ROUTE-05: SIDEWAYS regime evaluates only range/mean-reversion strategies.
- T-ROUTE-06: BULLISH regime evaluates only trend/breakout strategies.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import pytest

from api.runtime import get_shared_wtse_engine
from models.decision import DecisionState
from tests.winning_trader.fixtures import (
    make_bearish_candles,
    make_bullish_candles,
    make_sideways_candles,
)
from winning_trader.regime.regime_state import MarketRegime


@pytest.fixture(autouse=True)
def _reset_shared_runtime() -> None:
    import api.runtime as rt
    rt._SHARED_WTSE_ENGINE = None
    yield
    rt._SHARED_WTSE_ENGINE = None


def test_t_route_01_runtime_engine_regime_routing_matrix() -> None:
    """T-ROUTE-01: Verify shared runtime engine registers strategies to exact designated regimes."""
    engine = get_shared_wtse_engine()
    assert len(engine.strategies) == 4

    router = engine.regime_router
    strats_by_name = {s.name: s for s in engine.strategies}

    assert "EMA Crossover with RSI Confirmation" in strats_by_name
    assert "MACD with Volume Confirmation" in strats_by_name
    assert "Bollinger Mean Reversion" in strats_by_name
    assert "Bearish Reversal Dip-Buyer" in strats_by_name

    ema_strat = strats_by_name["EMA Crossover with RSI Confirmation"]
    macd_strat = strats_by_name["MACD with Volume Confirmation"]
    bb_strat = strats_by_name["Bollinger Mean Reversion"]
    bearish_strat = strats_by_name["Bearish Reversal Dip-Buyer"]

    # Verify EMA strategy suitability
    ema_regimes = router.get_suitable_regimes(ema_strat)
    assert ema_regimes == {MarketRegime.BULLISH, MarketRegime.BREAKOUT}
    assert MarketRegime.BEARISH not in ema_regimes
    assert MarketRegime.SIDEWAYS not in ema_regimes

    # Verify MACD strategy suitability
    macd_regimes = router.get_suitable_regimes(macd_strat)
    assert macd_regimes == {MarketRegime.BULLISH, MarketRegime.BREAKOUT}
    assert MarketRegime.BEARISH not in macd_regimes
    assert MarketRegime.SIDEWAYS not in macd_regimes

    # Verify Bollinger strategy suitability
    bb_regimes = router.get_suitable_regimes(bb_strat)
    assert bb_regimes == {MarketRegime.SIDEWAYS}
    assert MarketRegime.BULLISH not in bb_regimes
    assert MarketRegime.BEARISH not in bb_regimes
    assert MarketRegime.BREAKOUT not in bb_regimes

    # Verify Bearish Reversal Dip-Buyer strategy suitability (TASK-WTSE-023)
    bearish_regimes = router.get_suitable_regimes(bearish_strat)
    assert bearish_regimes == {MarketRegime.BEARISH}
    assert MarketRegime.BULLISH not in bearish_regimes
    assert MarketRegime.BREAKOUT not in bearish_regimes
    assert MarketRegime.SIDEWAYS not in bearish_regimes
    assert MarketRegime.HIGH_VOLATILITY not in bearish_regimes
    assert MarketRegime.UNCERTAIN not in bearish_regimes


def test_t_route_02_regime_filtering_accuracy() -> None:
    """T-ROUTE-02: RegimeRouter filters eligible strategies per regime accurately without cross-contamination."""
    engine = get_shared_wtse_engine()
    router = engine.regime_router

    # Bullish: exactly EMA and MACD
    eligible_bull = router.filter_eligible(engine.strategies, MarketRegime.BULLISH)
    eligible_bull_names = {s.name for s in eligible_bull}
    assert eligible_bull_names == {
        "EMA Crossover with RSI Confirmation",
        "MACD with Volume Confirmation",
    }

    # Breakout: exactly EMA and MACD
    eligible_break = router.filter_eligible(engine.strategies, MarketRegime.BREAKOUT)
    eligible_break_names = {s.name for s in eligible_break}
    assert eligible_break_names == {
        "EMA Crossover with RSI Confirmation",
        "MACD with Volume Confirmation",
    }

    # Sideways: exactly Bollinger Mean Reversion
    eligible_side = router.filter_eligible(engine.strategies, MarketRegime.SIDEWAYS)
    eligible_side_names = {s.name for s in eligible_side}
    assert eligible_side_names == {"Bollinger Mean Reversion"}

    # Bearish: exactly Bearish Reversal Dip-Buyer (TASK-WTSE-023)
    eligible_bear = router.filter_eligible(engine.strategies, MarketRegime.BEARISH)
    eligible_bear_names = {s.name for s in eligible_bear}
    assert eligible_bear_names == {"Bearish Reversal Dip-Buyer"}

    # Uncertain: strictly empty
    eligible_unc = router.filter_eligible(engine.strategies, MarketRegime.UNCERTAIN)
    assert len(eligible_unc) == 0


def test_t_route_03_bearish_regime_routing_behavior() -> None:
    """T-ROUTE-03: In Phase C (TASK-WTSE-023), BEARISH regime routes to Bearish Reversal Dip-Buyer.

    Without buy criteria met (e.g. prolonged drop without band reclaim), it safely produces HOLD.
    When no strategy is registered for BEARISH, it emits fail-closed WAIT.
    """
    engine = get_shared_wtse_engine()

    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_bearish_candles(count=70, symbol="BTCUSDT")

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        as_of=eval_time,
    )

    assert decision.regime == MarketRegime.BEARISH
    # In Phase C, Bearish Reversal Dip-Buyer is evaluated; with continuous downward trend (no reclaim), it emits HOLD
    assert decision.decision_state == DecisionState.HOLD
    assert decision.strategy_name == "Bearish Reversal Dip-Buyer"
    assert "Bearish Reversal Dip-Buyer recommends HOLD" in decision.explanation

    # Also verify un-registered fallback fail-closed behavior
    from winning_trader.engine.winning_trader_engine import WinningTraderEngine
    empty_engine = WinningTraderEngine()
    unreg_decision = empty_engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        as_of=eval_time,
    )
    assert unreg_decision.regime == MarketRegime.BEARISH
    assert unreg_decision.decision_state == DecisionState.WAIT
    assert "No strategies registered or eligible for detected regime BEARISH" in unreg_decision.explanation


def test_t_route_04_uncertain_regime_fails_closed_immediately() -> None:
    """T-ROUTE-04: UNCERTAIN regime immediately produces WAIT without evaluating any strategy."""
    engine = get_shared_wtse_engine()

    # Short history (< 50 candles) triggers UNCERTAIN
    candles = make_bullish_candles(count=30, symbol="BTCUSDT")

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
    )

    assert decision.regime == MarketRegime.UNCERTAIN
    assert decision.decision_state == DecisionState.WAIT
    assert decision.confidence == 0.0
    assert decision.data_quality_ok is False
    assert decision.strategy_id is None


def test_t_route_05_bullish_regime_evaluates_only_trend_strategies() -> None:
    """T-ROUTE-05: BULLISH regime evaluates trend/breakout strategies and never evaluates mean reversion."""
    engine = get_shared_wtse_engine()

    eval_time = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=70, symbol="BTCUSDT", end_time=eval_time)

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        as_of=eval_time,
    )

    assert decision.regime in {MarketRegime.BULLISH, MarketRegime.BREAKOUT}
    if decision.ranked_candidates:
        candidate_names = {c.strategy_name for c in decision.ranked_candidates}
        assert "Bollinger Mean Reversion" not in candidate_names
        assert any(
            name in candidate_names
            for name in ["EMA Crossover with RSI Confirmation", "MACD with Volume Confirmation"]
        )


def test_t_route_06_sideways_regime_evaluates_only_mean_reversion_strategy() -> None:
    """T-ROUTE-06: SIDEWAYS regime evaluates only Bollinger Mean Reversion, never trend strategies."""
    engine = get_shared_wtse_engine()

    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_sideways_candles(count=70, symbol="BTCUSDT")

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        as_of=eval_time,
    )

    if decision.regime == MarketRegime.SIDEWAYS and decision.ranked_candidates:
        candidate_names = {c.strategy_name for c in decision.ranked_candidates}
        assert "EMA Crossover with RSI Confirmation" not in candidate_names
        assert "MACD with Volume Confirmation" not in candidate_names
        assert "Bollinger Mean Reversion" in candidate_names
