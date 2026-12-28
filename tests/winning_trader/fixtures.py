"""Deterministic test fixtures for winning_trader test suite."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import math

from market_data.models.candle import Candle
from strategy_builder.contracts import (
    ComparisonOperator,
    ComparisonRule,
    ConstantOperand,
    EntryRules,
    GroupOperator,
    IndicatorKind,
    IndicatorOperand,
    IndicatorSpec,
    ProtectionKind,
    ProtectionRule,
    RuleGroup,
    StrategyDefinition,
    StrategyDraft,
)
from strategy_builder.identity import create_strategy


def make_bullish_candles(
    count: int = 70,
    symbol: str = "BTCUSDT",
    market: str = "binance_spot",
    base_price: float = 100.0,
    end_time: datetime | None = None,
) -> tuple[Candle, ...]:
    """Generate deterministic bullish candles with rising EMAs and strong momentum."""
    end = end_time or datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    start = end - timedelta(hours=count)
    candles: list[Candle] = []

    price = base_price
    for i in range(count):
        ts = start + timedelta(hours=i + 1)
        # Steady upward drift with minor deterministic oscillation
        increment = 0.5 + 0.1 * math.sin(i * 0.5)
        open_p = price
        close_p = price + increment
        high_p = close_p + 0.3
        low_p = open_p - 0.2
        vol = 1000.0 + 10.0 * i

        candles.append(
            Candle(
                record_id=f"{market}:{symbol}:{ts.strftime('%Y%m%dT%H%M%SZ')}:{i}",
                dataset_id=market,
                symbol_id=symbol,
                timestamp=ts,
                open=round(open_p, 4),
                high=round(high_p, 4),
                low=round(low_p, 4),
                close=round(close_p, 4),
                volume=round(vol, 2),
                sequence=i,
            )
        )
        price = close_p

    return tuple(candles)


def make_bearish_candles(
    count: int = 70,
    symbol: str = "BTCUSDT",
    market: str = "binance_spot",
    base_price: float = 200.0,
) -> tuple[Candle, ...]:
    """Generate deterministic bearish candles with falling EMAs."""
    end = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    start = end - timedelta(hours=count)
    candles: list[Candle] = []

    price = base_price
    for i in range(count):
        ts = start + timedelta(hours=i + 1)
        decrement = 0.6 + 0.1 * math.cos(i * 0.4)
        open_p = price
        close_p = price - decrement
        high_p = open_p + 0.2
        low_p = close_p - 0.3
        vol = 1000.0 + 5.0 * i

        candles.append(
            Candle(
                record_id=f"{market}:{symbol}:{ts.strftime('%Y%m%dT%H%M%SZ')}:{i}",
                dataset_id=market,
                symbol_id=symbol,
                timestamp=ts,
                open=round(open_p, 4),
                high=round(high_p, 4),
                low=round(low_p, 4),
                close=round(close_p, 4),
                volume=round(vol, 2),
                sequence=i,
            )
        )
        price = close_p

    return tuple(candles)


def make_sideways_candles(
    count: int = 70,
    symbol: str = "BTCUSDT",
    market: str = "binance_spot",
    center_price: float = 100.0,
) -> tuple[Candle, ...]:
    """Generate deterministic sideways candles with low volatility and range oscillation."""
    end = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    start = end - timedelta(hours=count)
    candles: list[Candle] = []

    for i in range(count):
        ts = start + timedelta(hours=i + 1)
        offset = 0.8 * math.sin(i * 0.6)
        open_p = center_price + offset
        close_p = center_price - offset
        high_p = max(open_p, close_p) + 0.3
        low_p = min(open_p, close_p) - 0.3
        vol = 500.0

        candles.append(
            Candle(
                record_id=f"{market}:{symbol}:{ts.strftime('%Y%m%dT%H%M%SZ')}:{i}",
                dataset_id=market,
                symbol_id=symbol,
                timestamp=ts,
                open=round(open_p, 4),
                high=round(high_p, 4),
                low=round(low_p, 4),
                close=round(close_p, 4),
                volume=round(vol, 2),
                sequence=i,
            )
        )

    return tuple(candles)


def make_high_volatility_candles(
    count: int = 70,
    symbol: str = "BTCUSDT",
    market: str = "binance_spot",
    base_price: float = 100.0,
) -> tuple[Candle, ...]:
    """Generate deterministic high-volatility candles with ATR/price >= 4%."""
    end = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    start = end - timedelta(hours=count)
    candles: list[Candle] = []

    price = base_price
    for i in range(count):
        ts = start + timedelta(hours=i + 1)
        # Large swings
        swing = 6.0 * (1 if i % 2 == 0 else -1)
        open_p = price
        close_p = price + swing
        high_p = max(open_p, close_p) + 4.0
        low_p = min(open_p, close_p) - 4.0
        vol = 2500.0

        candles.append(
            Candle(
                record_id=f"{market}:{symbol}:{ts.strftime('%Y%m%dT%H%M%SZ')}:{i}",
                dataset_id=market,
                symbol_id=symbol,
                timestamp=ts,
                open=round(open_p, 4),
                high=round(high_p, 4),
                low=round(low_p, 4),
                close=round(close_p, 4),
                volume=round(vol, 2),
                sequence=i,
            )
        )
        price = max(50.0, close_p)

    return tuple(candles)


def make_breakout_candles(
    count: int = 70,
    symbol: str = "BTCUSDT",
    market: str = "binance_spot",
) -> tuple[Candle, ...]:
    """Generate sideways candles followed by a high-volume price breakout."""
    base = make_sideways_candles(count - 1, symbol=symbol, market=market, center_price=100.0)
    last_ts = base[-1].timestamp + timedelta(hours=1)
    # Huge bar breaking recent 100 center with 4x volume
    breakout_bar = Candle(
        record_id=f"{market}:{symbol}:{last_ts.strftime('%Y%m%dT%H%M%SZ')}:{count - 1}",
        dataset_id=market,
        symbol_id=symbol,
        timestamp=last_ts,
        open=100.5,
        high=115.0,
        low=100.0,
        close=114.5,
        volume=2500.0,
        sequence=count - 1,
    )
    return (*base, breakout_bar)


def make_sample_strategy(
    name: str = "Trend Following EMA",
    market: str = "binance_spot",
    regime_tags: tuple[str, ...] = ("regime:BULLISH", "regime:BREAKOUT"),
) -> StrategyDefinition:
    """Create a valid deterministic StrategyDefinition for testing."""
    draft = StrategyDraft(
        name=name,
        version="1.0.0",
        market=market,
        supported_timeframes=("1h", "1d", "4h", "15m"),
        entry_rules=EntryRules(
            buy=RuleGroup(
                rule_id="entry-buy-group",
                operator=GroupOperator.AND,
                children=(
                    ComparisonRule(
                        rule_id="ema-cross-fast-slow",
                        operator=ComparisonOperator.GREATER_THAN,
                        left=IndicatorOperand(indicator_id="ema_fast"),
                        right=IndicatorOperand(indicator_id="ema_slow"),
                    ),
                ),
            ),
        ),
        exit_rules=ComparisonRule(
            rule_id="exit-rule-rsi",
            operator=ComparisonOperator.GREATER_THAN,
            left=IndicatorOperand(indicator_id="rsi"),
            right=ConstantOperand(value=80.0),
        ),
        risk_configuration_reference="default_risk",
        stop_loss_rule=ProtectionRule(
            kind=ProtectionKind.PERCENTAGE,
            value=0.08,
        ),
        take_profit_rule=ProtectionRule(
            kind=ProtectionKind.PERCENTAGE,
            value=0.16,
        ),
        required_indicators=(
            IndicatorSpec(
                indicator_id="ema_fast",
                kind=IndicatorKind.EMA,
                period=20,
            ),
            IndicatorSpec(
                indicator_id="ema_slow",
                kind=IndicatorKind.EMA,
                period=50,
            ),
            IndicatorSpec(
                indicator_id="atr",
                kind=IndicatorKind.ATR,
                period=14,
            ),
            IndicatorSpec(
                indicator_id="rsi",
                kind=IndicatorKind.RSI,
                period=14,
            ),
        ),
        tags=regime_tags,
    )
    return create_strategy(draft)
