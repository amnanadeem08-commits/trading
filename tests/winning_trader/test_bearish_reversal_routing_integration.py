"""Integration and runtime routing tests for Bearish Reversal Dip-Buyer Strategy (TASK-WTSE-023).

Verifies Sprint-018 Phase C:
- T-INT-01: Runtime shared engine registers Bearish Reversal Dip-Buyer mapped exclusively to BEARISH.
- T-INT-02: BEARISH regime routes exclusively to Bearish Reversal Dip-Buyer.
- T-INT-03: BULLISH and BREAKOUT regimes strictly exclude Bearish Reversal Dip-Buyer.
- T-INT-04: SIDEWAYS and HIGH_VOLATILITY regimes strictly exclude Bearish Reversal Dip-Buyer.
- T-INT-05: UNCERTAIN regime preserves immediate fail-closed WAIT with zero strategy evaluations.
- T-INT-06: End-to-end multi-candle execution generates approved BUY decision upon valid lower-band reclaim.
- T-INT-07: End-to-end execution generates non-BUY (HOLD/WAIT) when criteria reject (no reclaim or freefall).
- T-INT-08: Strictly spot long-only runtime invariance (entry_rules.sell is None; zero short-selling capability).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import pytest

from api.runtime import get_shared_wtse_engine
from market_data.models.candle import Candle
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


def _make_reversal_candles(
    *,
    count: int = 70,
    market: str = "binance_spot",
    symbol: str = "BTCUSDT",
    dip_magnitude: float = 8.0,
    bounce_magnitude: float = 4.5,
    bounce_volume: float = 4500.0,
    base_volume: float = 1000.0,
) -> tuple[Candle, ...]:
    """Synthesize deterministic chronological candles with an oversold lower-band reclaim."""
    start = datetime(2026, 11, 8, 0, 0, tzinfo=UTC)
    candles: list[Candle] = []
    p = 100.0

    # 1. 50 baseline candles (establishing baseline indicators)
    for i in range(50):
        ts = start + timedelta(hours=i)
        c = p + (0.5 if i % 2 == 0 else -0.5)
        candles.append(
            Candle(
                record_id=f"{market}:{symbol}:{i}",
                dataset_id=market,
                symbol_id=symbol,
                timestamp=ts,
                open=round(p, 4),
                high=round(max(p, c) + 0.2, 4),
                low=round(min(p, c) - 0.2, 4),
                close=round(c, 4),
                volume=round(base_volume, 2),
                sequence=i,
            )
        )
        p = c

    # 2. 18 Orderly descending candles (establishing downtrend and lowering RSI)
    for i in range(50, 68):
        ts = start + timedelta(hours=i)
        c = p - 0.8
        candles.append(
            Candle(
                record_id=f"{market}:{symbol}:{i}",
                dataset_id=market,
                symbol_id=symbol,
                timestamp=ts,
                open=round(p, 4),
                high=round(p + 0.2, 4),
                low=round(c - 0.2, 4),
                close=round(c, 4),
                volume=round(base_volume * 1.2, 2),
                sequence=i,
            )
        )
        p = c

    # 3. Bar 68 (t-1): Sharp drop closing deeply below lower band
    ts_68 = start + timedelta(hours=68)
    c_68 = p - dip_magnitude
    candles.append(
        Candle(
            record_id=f"{market}:{symbol}:68",
            dataset_id=market,
            symbol_id=symbol,
            timestamp=ts_68,
            open=round(p, 4),
            high=round(max(p, c_68) + 0.2, 4),
            low=round(min(p, c_68) - 0.5, 4),
            close=round(c_68, 4),
            volume=round(base_volume * 2.5, 2),
            sequence=68,
        )
    )
    p = c_68

    # 4. Bar 69 (t): Rebound crossing back above lower band with strong volume
    ts_69 = start + timedelta(hours=69)
    c_69 = p + bounce_magnitude
    candles.append(
        Candle(
            record_id=f"{market}:{symbol}:69",
            dataset_id=market,
            symbol_id=symbol,
            timestamp=ts_69,
            open=round(p, 4),
            high=round(max(p, c_69) + 0.4, 4),
            low=round(min(p, c_69) - 0.2, 4),
            close=round(c_69, 4),
            volume=round(bounce_volume, 2),
            sequence=69,
        )
    )

    return tuple(candles)


def test_01_runtime_engine_registers_bearish_reversal_strategy() -> None:
    """T-INT-01: Verify runtime engine registration contains the bearish strategy mapped exclusively to BEARISH."""
    engine = get_shared_wtse_engine()
    assert len(engine.strategies) == 4

    strats_by_name = {s.name: s for s in engine.strategies}
    assert "Bearish Reversal Dip-Buyer" in strats_by_name

    strategy = strats_by_name["Bearish Reversal Dip-Buyer"]
    suitable_regimes = engine.regime_router.get_suitable_regimes(strategy)

    assert suitable_regimes == {MarketRegime.BEARISH}
    assert MarketRegime.BULLISH not in suitable_regimes
    assert MarketRegime.BREAKOUT not in suitable_regimes
    assert MarketRegime.SIDEWAYS not in suitable_regimes
    assert MarketRegime.HIGH_VOLATILITY not in suitable_regimes
    assert MarketRegime.UNCERTAIN not in suitable_regimes


def test_02_bearish_regime_routes_exclusively_to_dip_buyer() -> None:
    """T-INT-02: In confirmed BEARISH regime, only Bearish Reversal Dip-Buyer is evaluated."""
    engine = get_shared_wtse_engine()
    router = engine.regime_router

    eligible = router.filter_eligible(engine.strategies, MarketRegime.BEARISH)
    assert len(eligible) == 1
    assert eligible[0].name == "Bearish Reversal Dip-Buyer"

    # Confirm trend and mean-reversion strategies are excluded
    eligible_names = {s.name for s in eligible}
    assert "EMA Crossover with RSI Confirmation" not in eligible_names
    assert "MACD with Volume Confirmation" not in eligible_names
    assert "Bollinger Mean Reversion" not in eligible_names


def test_03_exclusion_of_bearish_strategy_from_bullish_and_breakout() -> None:
    """T-INT-03: Verify Bearish Reversal Dip-Buyer is never evaluated in BULLISH or BREAKOUT."""
    engine = get_shared_wtse_engine()
    router = engine.regime_router

    # Bullish
    eligible_bull = router.filter_eligible(engine.strategies, MarketRegime.BULLISH)
    eligible_bull_names = {s.name for s in eligible_bull}
    assert "Bearish Reversal Dip-Buyer" not in eligible_bull_names
    assert eligible_bull_names == {
        "EMA Crossover with RSI Confirmation",
        "MACD with Volume Confirmation",
    }

    # Breakout
    eligible_break = router.filter_eligible(engine.strategies, MarketRegime.BREAKOUT)
    eligible_break_names = {s.name for s in eligible_break}
    assert "Bearish Reversal Dip-Buyer" not in eligible_break_names
    assert eligible_break_names == {
        "EMA Crossover with RSI Confirmation",
        "MACD with Volume Confirmation",
    }


def test_04_exclusion_of_bearish_strategy_from_sideways_and_high_volatility() -> None:
    """T-INT-04: Verify Bearish Reversal Dip-Buyer is never evaluated in SIDEWAYS or HIGH_VOLATILITY."""
    engine = get_shared_wtse_engine()
    router = engine.regime_router

    # Sideways
    eligible_side = router.filter_eligible(engine.strategies, MarketRegime.SIDEWAYS)
    eligible_side_names = {s.name for s in eligible_side}
    assert "Bearish Reversal Dip-Buyer" not in eligible_side_names
    assert eligible_side_names == {"Bollinger Mean Reversion"}

    # High Volatility
    eligible_vol = router.filter_eligible(engine.strategies, MarketRegime.HIGH_VOLATILITY)
    assert len(eligible_vol) == 0


def test_05_uncertain_regime_preserves_immediate_wait() -> None:
    """T-INT-05: Verify UNCERTAIN regime short-circuits to WAIT with zero strategy evaluations."""
    engine = get_shared_wtse_engine()
    router = engine.regime_router

    # Empty eligible strategies for UNCERTAIN
    eligible_unc = router.filter_eligible(engine.strategies, MarketRegime.UNCERTAIN)
    assert len(eligible_unc) == 0

    # Insufficient candle history triggers UNCERTAIN
    candles = make_bearish_candles(count=30, symbol="BTCUSDT")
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
    assert len(decision.ranked_candidates) == 0
    assert decision.strategy_id is None


def test_06_end_to_end_bearish_buy_decision_generation() -> None:
    """T-INT-06: Verify WinningTraderEngine.analyze() generates approved BUY decision upon valid lower-band reclaim."""
    engine = get_shared_wtse_engine()
    candles = _make_reversal_candles(count=70, market="binance_spot", symbol="BTCUSDT")

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        available_capital=10_000.0,
        portfolio_value=100_000.0,
    )

    assert decision.regime == MarketRegime.BEARISH
    assert decision.decision_state == DecisionState.BUY
    assert decision.strategy_name == "Bearish Reversal Dip-Buyer"
    assert decision.risk_verdict == "approved"
    assert decision.entry_reference is not None and decision.entry_reference > 0.0
    assert decision.stop_loss_reference is not None and decision.stop_loss_reference < decision.entry_reference
    assert decision.take_profit_reference is not None and decision.take_profit_reference > decision.entry_reference
    assert decision.position_size is not None and decision.position_size > 0
    assert decision.confidence > 0.0
    assert decision.data_quality_ok is True


def test_07_end_to_end_bearish_hold_when_filters_reject() -> None:
    """T-INT-07: Verify engine generates non-BUY (HOLD/WAIT) when criteria reject (prolonged downtrend without reclaim)."""
    engine = get_shared_wtse_engine()

    # Steady drop without bounce or reclaim
    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_bearish_candles(count=70, symbol="BTCUSDT")

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        as_of=eval_time,
        available_capital=10_000.0,
        portfolio_value=100_000.0,
    )

    assert decision.regime == MarketRegime.BEARISH
    assert decision.decision_state != DecisionState.BUY
    assert decision.decision_state in {DecisionState.HOLD, DecisionState.WAIT}
    assert decision.strategy_name == "Bearish Reversal Dip-Buyer"


def test_08_spot_long_only_invariance_in_runtime() -> None:
    """T-INT-08: Verify runtime engine cannot emit short orders from bearish strategy."""
    engine = get_shared_wtse_engine()
    strats_by_name = {s.name: s for s in engine.strategies}
    bearish_strat = strats_by_name["Bearish Reversal Dip-Buyer"]

    # Invariant 1: Structural contract forbids sell entry rule
    assert bearish_strat.entry_rules.buy is not None
    assert bearish_strat.entry_rules.sell is None

    # Invariant 2: Runtime engine with no active position cannot emit SELL
    candles = _make_reversal_candles(count=70)
    decision = engine.analyze(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        current_position=None,
        available_capital=10_000.0,
        portfolio_value=100_000.0,
    )

    assert decision.decision_state != DecisionState.SELL
    assert decision.decision_state in {DecisionState.BUY, DecisionState.HOLD, DecisionState.WAIT}
