"""Isolated unit and contract tests for Bearish Reversal Dip-Buyer Strategy (TASK-WTSE-020).

Verifies Sprint-018 Phase B:
- T-DIP-01: Valid oversold reversal BUY under Binance Spot parameterization.
- T-DIP-02: Valid oversold reversal BUY under PSX Equity parameterization.
- T-DIP-03: Strictly spot long-only invariance (entry_rules.sell is None).
- T-DIP-04: Extreme freefall / knife-catch rejection (RSI <= 15 emits HOLD).
- T-DIP-05: RSI rebound ceiling rejection (RSI > 36 on crypto emits HOLD).
- T-DIP-06: PSX provisional tighter ceiling (RSI=34.5 passes crypto ceiling but fails PSX ceiling 33).
- T-DIP-07: Prolonged downtrend continuation without reclaim emits HOLD.
- T-DIP-08: Weak volume and zero-volume rejection (volume <= volume_sma_20 emits HOLD).
- T-DIP-09: Dynamic ATR protection rules (1.5x ATR stop-loss, 3.0x ATR take-profit).
- T-DIP-10: Middle Bollinger Band mean-reversion exit rule (close > bb_middle).
- T-DIP-11: Deterministic strategy ID and version hash stability.
- T-DIP-12: Insufficient history / warm-up handling fails closed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import pytest

from market_data.models.candle import Candle
from strategy_builder.contracts import (
    ComparisonOperator,
    ComparisonRule,
    IndicatorKind,
    ProtectionKind,
    StrategyOutcome,
)
from strategy_builder.evaluation.evaluator import StrategyEvaluator
from strategy_builder.exceptions import StrategyValidationError
from strategy_builder.examples import bearish_reversal_dip_buyer_strategy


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

    # 1. 50 Neutral baseline candles (RSI ~45-50)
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

    # 4. Bar 69 (t): Rebound crossing back above lower band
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


def test_dip_01_valid_reversal_buy_crypto() -> None:
    """T-DIP-01: Valid oversold reversal generates BUY on Binance Spot."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")
    candles = _make_reversal_candles(market="binance_spot", symbol="BTCUSDT")

    evaluator = StrategyEvaluator()
    result = evaluator.evaluate(strategy, candles, market="binance_spot", timeframe="1h")

    assert result.valid is True
    assert result.outcome == StrategyOutcome.BUY
    assert "bb-lower-reclaim" in result.triggered_rule_ids
    assert "volume-confirm-accumulation" in result.triggered_rule_ids
    assert "rsi-oversold-ceiling" in result.triggered_rule_ids
    assert "rsi-freefall-floor" in result.triggered_rule_ids

    # Verify indicator sanity
    vals = result.indicator_values
    assert 15.0 < vals["rsi_14"] < 36.0
    assert vals["close"] > vals["bb_lower"]
    assert vals["volume"] > vals["volume_sma_20"]
    assert vals["atr_14"] > 0.0


def test_dip_02_valid_reversal_buy_psx() -> None:
    """T-DIP-02: Valid oversold reversal generates BUY on PSX Equity under tighter ceiling."""
    strategy = bearish_reversal_dip_buyer_strategy("psx")
    candles = _make_reversal_candles(
        market="psx",
        symbol="SYS.KA",
        dip_magnitude=8.0,
        bounce_magnitude=3.8,  # slightly tighter bounce keeping RSI under 33
        bounce_volume=5000.0,
    )

    evaluator = StrategyEvaluator()
    result = evaluator.evaluate(strategy, candles, market="psx", timeframe="1h")

    assert result.valid is True
    assert result.outcome == StrategyOutcome.BUY
    vals = result.indicator_values
    assert 15.0 < vals["rsi_14"] < 33.0
    assert vals["close"] > vals["bb_lower"]
    assert vals["volume"] > vals["volume_sma_20"]


def test_dip_03_spot_long_only_contract() -> None:
    """T-DIP-03: Strategy is strictly spot long-only with sell entry rules omitted."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")
    assert strategy.entry_rules.buy is not None
    assert strategy.entry_rules.sell is None
    assert "spot_only" in strategy.tags
    assert "bearish" in strategy.tags


def test_dip_04_extreme_freefall_knife_catch_rejection() -> None:
    """T-DIP-04: Freefall collapse (RSI <= 15) fails freefall floor rule and emits HOLD."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")
    # Giant dip without meaningful bounce leaves RSI deeply collapsed (< 15)
    candles = _make_reversal_candles(
        market="binance_spot",
        symbol="BTCUSDT",
        dip_magnitude=25.0,
        bounce_magnitude=0.5,
        bounce_volume=4000.0,
    )

    evaluator = StrategyEvaluator()
    result = evaluator.evaluate(strategy, candles, market="binance_spot", timeframe="1h")

    assert result.valid is True
    assert result.outcome == StrategyOutcome.HOLD
    assert "rsi-freefall-floor" not in result.triggered_rule_ids


def test_dip_05_rsi_rebound_ceiling_rejection() -> None:
    """T-DIP-05: Late entry with RSI > 36.0 is rejected to prevent chasing extended bounces."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")
    # Oversized bounce pushes RSI past the 36.0 early-reversal window
    candles = _make_reversal_candles(
        market="binance_spot",
        symbol="BTCUSDT",
        dip_magnitude=5.0,
        bounce_magnitude=8.0,
        bounce_volume=4500.0,
    )

    evaluator = StrategyEvaluator()
    result = evaluator.evaluate(strategy, candles, market="binance_spot", timeframe="1h")

    assert result.valid is True
    assert result.outcome == StrategyOutcome.HOLD
    assert "rsi-oversold-ceiling" not in result.triggered_rule_ids


def test_dip_06_psx_tighter_rsi_ceiling_enforcement() -> None:
    """T-DIP-06: Bounce with RSI between 33 and 36 passes crypto ceiling but fails PSX ceiling."""
    crypto_strat = bearish_reversal_dip_buyer_strategy("binance_spot")
    psx_strat = bearish_reversal_dip_buyer_strategy("psx")

    evaluator = StrategyEvaluator()

    # Candles yielding RSI ~34.96
    crypto_candles = _make_reversal_candles(
        market="binance_spot",
        symbol="BTCUSDT",
        dip_magnitude=6.0,
        bounce_magnitude=6.5,
        bounce_volume=4500.0,
    )
    psx_candles = _make_reversal_candles(
        market="psx",
        symbol="SYS.KA",
        dip_magnitude=6.0,
        bounce_magnitude=6.5,
        bounce_volume=4500.0,
    )

    # Passes crypto ceiling (36.0)
    crypto_res = evaluator.evaluate(crypto_strat, crypto_candles, market="binance_spot", timeframe="1h")
    assert crypto_res.valid is True
    assert crypto_res.outcome == StrategyOutcome.BUY
    assert 33.0 < crypto_res.indicator_values["rsi_14"] < 36.0

    # Fails provisional PSX ceiling (33.0)
    psx_res = evaluator.evaluate(psx_strat, psx_candles, market="psx", timeframe="1h")
    assert psx_res.valid is True
    assert psx_res.outcome == StrategyOutcome.HOLD
    assert "rsi-oversold-ceiling" not in psx_res.triggered_rule_ids
    assert psx_res.indicator_values["rsi_14"] > 33.0


def test_dip_07_prolonged_downtrend_without_reclaim() -> None:
    """T-DIP-07: Consecutive drops below lower band without a crossing-above reclaim emit HOLD."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")
    # Dip on bar 68, but bar 69 continues downward rather than reclaiming
    candles = _make_reversal_candles(
        market="binance_spot",
        symbol="BTCUSDT",
        dip_magnitude=8.0,
        bounce_magnitude=-2.0,  # continued decline
        bounce_volume=4500.0,
    )

    evaluator = StrategyEvaluator()
    result = evaluator.evaluate(strategy, candles, market="binance_spot", timeframe="1h")

    assert result.valid is True
    assert result.outcome == StrategyOutcome.HOLD
    assert "bb-lower-reclaim" not in result.triggered_rule_ids


def test_dip_08_weak_and_zero_volume_rejection() -> None:
    """T-DIP-08: Reclaim with weak or zero volume fails volume confirmation rule and emits HOLD."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")

    # Case A: Sub-average volume
    candles_weak_vol = _make_reversal_candles(
        market="binance_spot",
        symbol="BTCUSDT",
        bounce_volume=500.0,  # far below 1400 baseline
    )
    evaluator = StrategyEvaluator()
    res_weak = evaluator.evaluate(strategy, candles_weak_vol, market="binance_spot", timeframe="1h")
    assert res_weak.valid is True
    assert res_weak.outcome == StrategyOutcome.HOLD
    assert "volume-confirm-accumulation" not in res_weak.triggered_rule_ids

    # Case B: Zero volume
    candles_zero_vol = _make_reversal_candles(
        market="binance_spot",
        symbol="BTCUSDT",
        bounce_volume=0.0,
    )
    res_zero = evaluator.evaluate(strategy, candles_zero_vol, market="binance_spot", timeframe="1h")
    assert res_zero.valid is True
    assert res_zero.outcome == StrategyOutcome.HOLD
    assert "volume-confirm-accumulation" not in res_zero.triggered_rule_ids


def test_dip_09_atr_protection_rule_contracts() -> None:
    """T-DIP-09: Verifies ATR multiple stop-loss (1.5x) and take-profit (3.0x) contracts."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")

    assert strategy.stop_loss_rule.kind == ProtectionKind.ATR_MULTIPLE
    assert strategy.stop_loss_rule.value == 1.5
    assert strategy.stop_loss_rule.indicator_id == "atr_14"

    assert strategy.take_profit_rule.kind == ProtectionKind.ATR_MULTIPLE
    assert strategy.take_profit_rule.value == 3.0
    assert strategy.take_profit_rule.indicator_id == "atr_14"


def test_dip_10_bollinger_middle_exit_rule() -> None:
    """T-DIP-10: Exit rule contract requires crossing above middle Bollinger band."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")
    exit_rule = strategy.exit_rules

    assert isinstance(exit_rule, ComparisonRule)
    assert exit_rule.rule_id == "bb-middle-mean-reversion-exit"
    assert exit_rule.operator == ComparisonOperator.GREATER_THAN
    assert getattr(exit_rule.left, "indicator_id", None) == "close"
    assert getattr(exit_rule.right, "indicator_id", None) == "bb_middle"


def test_dip_11_deterministic_identity_and_version_hash() -> None:
    """T-DIP-11: Strategy ID and version hash are deterministic and unique per market."""
    s_crypto_1 = bearish_reversal_dip_buyer_strategy("binance_spot")
    s_crypto_2 = bearish_reversal_dip_buyer_strategy("binance_spot")
    s_psx = bearish_reversal_dip_buyer_strategy("psx")

    assert s_crypto_1.strategy_id == s_crypto_2.strategy_id
    assert s_crypto_1.version_hash == s_crypto_2.version_hash
    assert s_crypto_1.strategy_id.startswith("strategy-")

    # PSX has distinct market identity and hash due to distinct parameterization
    assert s_crypto_1.strategy_id != s_psx.strategy_id
    assert s_crypto_1.market == "binance_spot"
    assert s_psx.market == "psx"


def test_dip_12_warmup_and_insufficient_history() -> None:
    """T-DIP-12: Less than required candle history fails closed with StrategyValidationError."""
    strategy = bearish_reversal_dip_buyer_strategy("binance_spot")
    short_candles = _make_reversal_candles(count=70)[:10]  # only 10 candles

    evaluator = StrategyEvaluator()
    # Strategy requires at least 20 periods for Bollinger Bands
    result = evaluator.evaluate(strategy, short_candles, market="binance_spot", timeframe="1h")
    assert result.outcome == StrategyOutcome.HOLD
    assert result.valid is False
    assert "Evaluation failed closed to HOLD" in result.explanation
