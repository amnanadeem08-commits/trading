"""Phase A Unit and Integration Tests: WTSE Backtesting Adapter Matrix Alignment (TASK-WTSE-022).

Covers:
- T-ADAPT-01: Verify default_wtse_backtest_engine() contains all 4 strategies correctly mapped across their designated regimes.
- T-ADAPT-02: Verify that in BEARISH regime, only bearish_reversal_dip_buyer_strategy is evaluated and selected (spot long-only).
- T-ADAPT-03: Verify that in SIDEWAYS regime, only bollinger_mean_reversion_strategy is evaluated.
- T-ADAPT-04: Verify that in BULLISH and BREAKOUT regimes, ema_crossover_rsi_strategy and macd_volume_confirmation_strategy are evaluated.
- T-ADAPT-05: Verify that in HIGH_VOLATILITY and UNCERTAIN regimes, adapter emits None (fail-closed WAIT).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import pytest

from market_data.models.candle import Candle
from models.decision import DecisionState
from tests.winning_trader.fixtures import (
    make_bearish_candles,
    make_bullish_candles,
    make_sideways_candles,
)
from winning_trader.adapters.backtesting import (
    default_wtse_backtest_engine,
    make_wtse_strategy_evaluator,
    wtse_decision_to_signal,
)
from winning_trader.contracts.decision import WTSEDecision
from winning_trader.regime.regime_state import MarketRegime


def _create_candles(
    prices: list[float],
    *,
    start_time: datetime | None = None,
    symbol_id: str = "BTC/USDT",
    dataset_id: str = "crypto:binance",
    volume: float = 1000.0,
) -> list[Candle]:
    t0 = start_time or datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    candles: list[Candle] = []
    for idx, p in enumerate(prices):
        ts = t0 + timedelta(hours=idx)
        candles.append(
            Candle(
                record_id=f"c-{idx}",
                dataset_id=dataset_id,
                symbol_id=symbol_id,
                timestamp=ts,
                open=p,
                high=p * 1.01,
                low=p * 0.99,
                close=p * 1.002,
                volume=volume,
            )
        )
    return candles


# ---------------------------------------------------------------------------
# T-ADAPT-01: Canonical 4-Strategy Registration & Matrix Mappings
# ---------------------------------------------------------------------------


def test_t_adapt_01_default_backtest_engine_contains_all_four_strategies() -> None:
    """T-ADAPT-01: default_wtse_backtest_engine registers all 4 canonical strategies mapped to exact Sprint-018 matrix."""
    engine = default_wtse_backtest_engine()
    strats = engine.strategies

    assert len(strats) == 4, f"Expected 4 registered strategies, got {len(strats)}"

    strat_map = {s.name: s for s in strats}
    assert "EMA Crossover with RSI Confirmation" in strat_map
    assert "MACD with Volume Confirmation" in strat_map
    assert "Bollinger Mean Reversion" in strat_map
    assert "Bearish Reversal Dip-Buyer" in strat_map

    # Verify regime routing matrix
    router = engine.regime_router

    # 1. EMA Crossover -> BULLISH, BREAKOUT
    ema_regimes = router.get_suitable_regimes(strat_map["EMA Crossover with RSI Confirmation"])
    assert ema_regimes == {MarketRegime.BULLISH, MarketRegime.BREAKOUT}

    # 2. MACD Volume -> BULLISH, BREAKOUT
    macd_regimes = router.get_suitable_regimes(strat_map["MACD with Volume Confirmation"])
    assert macd_regimes == {MarketRegime.BULLISH, MarketRegime.BREAKOUT}

    # 3. Bollinger Mean Reversion -> SIDEWAYS
    bb_regimes = router.get_suitable_regimes(strat_map["Bollinger Mean Reversion"])
    assert bb_regimes == {MarketRegime.SIDEWAYS}

    # 4. Bearish Reversal Dip-Buyer -> BEARISH
    bearish_regimes = router.get_suitable_regimes(strat_map["Bearish Reversal Dip-Buyer"])
    assert bearish_regimes == {MarketRegime.BEARISH}


# ---------------------------------------------------------------------------
# T-ADAPT-02: BEARISH Regime Dynamic Selection & Spot Long-Only Invariance
# ---------------------------------------------------------------------------


def test_t_adapt_02_bearish_regime_routes_exclusively_to_dip_buyer() -> None:
    """T-ADAPT-02: Under BEARISH regime, only Bearish Reversal Dip-Buyer is eligible, preserving spot long-only invariance."""
    engine = default_wtse_backtest_engine()
    eligible = engine.regime_router.filter_eligible(engine.strategies, MarketRegime.BEARISH)

    assert len(eligible) == 1
    bearish_strat = eligible[0]
    assert bearish_strat.name == "Bearish Reversal Dip-Buyer"

    # Strict spot-only, long-only invariance: zero short entry
    assert bearish_strat.entry_rules.buy is not None
    assert bearish_strat.entry_rules.sell is None, "Bearish strategy must be strictly spot long-only with sell=None"

    # Non-bearish strategies must be excluded
    non_eligible_names = {s.name for s in engine.strategies if s.name != "Bearish Reversal Dip-Buyer"}
    for s in engine.strategies:
        if s.name in non_eligible_names:
            assert not engine.regime_router.is_suitable(s, MarketRegime.BEARISH)


# ---------------------------------------------------------------------------
# T-ADAPT-03: SIDEWAYS Regime Exclusivity
# ---------------------------------------------------------------------------


def test_t_adapt_03_sideways_regime_routes_exclusively_to_bollinger() -> None:
    """T-ADAPT-03: Under SIDEWAYS regime, only Bollinger Mean Reversion is eligible."""
    engine = default_wtse_backtest_engine()
    eligible = engine.regime_router.filter_eligible(engine.strategies, MarketRegime.SIDEWAYS)

    assert len(eligible) == 1
    bb_strat = eligible[0]
    assert bb_strat.name == "Bollinger Mean Reversion"

    # All other strategies must be excluded from SIDEWAYS
    for s in engine.strategies:
        if s.name != "Bollinger Mean Reversion":
            assert not engine.regime_router.is_suitable(s, MarketRegime.SIDEWAYS)


# ---------------------------------------------------------------------------
# T-ADAPT-04: BULLISH and BREAKOUT Trend Strategy Routing
# ---------------------------------------------------------------------------


def test_t_adapt_04_bullish_and_breakout_regimes_route_to_trend_strategies() -> None:
    """T-ADAPT-04: BULLISH and BREAKOUT regimes route exclusively to EMA Crossover and MACD Volume Confirmation."""
    engine = default_wtse_backtest_engine()

    for regime in (MarketRegime.BULLISH, MarketRegime.BREAKOUT):
        eligible = engine.regime_router.filter_eligible(engine.strategies, regime)
        eligible_names = {s.name for s in eligible}
        assert eligible_names == {"EMA Crossover with RSI Confirmation", "MACD with Volume Confirmation"}

        # Bearish dip buyer and Bollinger mean reversion must be excluded
        assert "Bearish Reversal Dip-Buyer" not in eligible_names
        assert "Bollinger Mean Reversion" not in eligible_names


# ---------------------------------------------------------------------------
# T-ADAPT-05: HIGH_VOLATILITY and UNCERTAIN Fail-Closed Behavior
# ---------------------------------------------------------------------------


def test_t_adapt_05_high_volatility_and_uncertain_fail_closed() -> None:
    """T-ADAPT-05: HIGH_VOLATILITY and UNCERTAIN regimes fail closed (emit WAIT / None signal)."""
    engine = default_wtse_backtest_engine()

    # 1. HIGH_VOLATILITY has zero eligible strategies
    eligible_high_vol = engine.regime_router.filter_eligible(engine.strategies, MarketRegime.HIGH_VOLATILITY)
    assert len(eligible_high_vol) == 0

    # 2. UNCERTAIN has zero eligible strategies
    eligible_uncertain = engine.regime_router.filter_eligible(engine.strategies, MarketRegime.UNCERTAIN)
    assert len(eligible_uncertain) == 0

    # 3. Insufficient history (< min_candles) triggers UNCERTAIN and emits WAIT with 0 candidates
    short_candles = _create_candles([100.0] * 5)
    decision = engine.analyze(
        symbol="BTC/USDT",
        market="crypto:binance",
        candles=short_candles,
        timeframe="1h",
    )
    assert decision.regime == MarketRegime.UNCERTAIN
    assert decision.decision_state == DecisionState.WAIT
    assert len(decision.ranked_candidates) == 0

    # Signal translation maps WAIT to None
    sig = wtse_decision_to_signal(decision, market_id="crypto:binance", symbol_id="BTC/USDT")
    assert sig is None


# ---------------------------------------------------------------------------
# Signal Translation: Dynamic Target & Stop References
# ---------------------------------------------------------------------------


def test_wtse_decision_to_signal_propagates_dynamic_targets() -> None:
    """Verify wtse_decision_to_signal attaches dynamic take_profit_reference and stop_loss_reference."""
    decision = WTSEDecision(
        symbol="BTC/USDT",
        market="crypto:binance",
        timestamp=datetime(2026, 11, 8, 12, 0, tzinfo=UTC),
        regime=MarketRegime.BEARISH,
        strategy_id="strat-bearish",
        strategy_name="Bearish Reversal Dip-Buyer",
        decision_state=DecisionState.BUY,
        entry_reference=100.0,
        stop_loss_reference=96.5,
        take_profit_reference=108.0,
        confidence=0.85,
        risk_verdict="approved",
        explanation="Bearish reversal dip buyer approved entry",
    )

    sig = wtse_decision_to_signal(decision, market_id="crypto:binance", symbol_id="BTC/USDT")
    assert sig is not None
    assert sig.decision == DecisionState.BUY
    assert sig.invalidation.price_level == 96.5
    assert sig.indicator_values["stop_loss_reference"] == 96.5
    assert sig.indicator_values["take_profit_reference"] == 108.0
