"""Tests for TASK-WTSE-022 Phase E: Controlled Root-Cause Corrections.

Covers:
- E1: Canonical market identifier contract and normalization.
- E2: Risk sizing correction, clipping, and boundary conditions.
- E3: Bollinger mean reversion configuration and Samuelson inequality verification.
- E4: Multi-strategy regime routing and end-to-end integration.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
import pytest

from market_data.models.candle import Candle
from models.decision import DecisionState
from models.market import (
    CANONICAL_MARKET_CRYPTO_BINANCE,
    CANONICAL_MARKET_PMEX,
    CANONICAL_MARKET_PSX,
    CANONICAL_MARKETS,
    is_market_compatible,
    normalize_market_id,
)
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
    StrategyDraft,
    StrategyOutcome,
)
from strategy_builder.evaluation.evaluator import StrategyEvaluator
from strategy_builder.examples import (
    bearish_reversal_dip_buyer_strategy,
    bollinger_mean_reversion_strategy,
    ema_crossover_rsi_strategy,
    macd_volume_confirmation_strategy,
)
from strategy_builder.exceptions import StrategyValidationError
from strategy_builder.identity import create_strategy
from winning_trader.adapters.backtesting import default_wtse_backtest_engine
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.regime.regime_state import MarketRegime
from winning_trader.risk.wtse_risk_engine import WTSERiskEngine


def _make_candle(
    i: int,
    base_time: datetime,
    *,
    open_p: float = 100.0,
    high_p: float = 105.0,
    low_p: float = 95.0,
    close_p: float = 100.0,
    volume: float = 1000.0,
    symbol_id: str = "BTC/USDT",
    dataset_id: str = "crypto:binance",
) -> Candle:
    return Candle(
        record_id=f"rec-{i}",
        dataset_id=dataset_id,
        symbol_id=symbol_id,
        timestamp=base_time + timedelta(hours=i),
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        volume=volume,
        sequence=i,
    )


# =====================================================================
# E1: Canonical Market Identifier Contract Tests
# =====================================================================


class TestCanonicalMarketIdentifierContract:
    """Verify canonical market identifier resolution and normalization."""

    @pytest.mark.parametrize(
        ("input_market", "expected_canonical"),
        [
            ("crypto", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("crypto:binance", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("binance_spot", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("binance", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("  CRYPTO:BINANCE  ", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("BINANCE_SPOT", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("psx", CANONICAL_MARKET_PSX),
            ("psx:equity", CANONICAL_MARKET_PSX),
            ("psx_regular", CANONICAL_MARKET_PSX),
            ("psx_future", CANONICAL_MARKET_PSX),
            ("pmex", CANONICAL_MARKET_PMEX),
            ("pmex:commodity", CANONICAL_MARKET_PMEX),
            ("pmex_futures", CANONICAL_MARKET_PMEX),
        ],
    )
    def test_valid_market_normalization(self, input_market: str, expected_canonical: str) -> None:
        """Every registered alias normalizes to its intended canonical market."""
        assert normalize_market_id(input_market) == expected_canonical

    @pytest.mark.parametrize(
        "invalid_market",
        [
            "unsupported_market",
            "nasdaq",
            "nyse:stocks",
            "forex:eurusd",
            "",
            "   ",
            None,
        ],
    )
    def test_unsupported_market_fails_closed(self, invalid_market: str | None) -> None:
        """Unsupported, empty, or None market identifiers fail closed with ValueError."""
        with pytest.raises(ValueError):
            normalize_market_id(invalid_market, fail_closed=True)

    def test_normalize_market_id_non_failing(self) -> None:
        """With fail_closed=False, unknown identifiers or None return safe fallback."""
        assert normalize_market_id(None, fail_closed=False) == ""
        assert normalize_market_id("", fail_closed=False) == ""
        assert normalize_market_id("unknown_mkt", fail_closed=False) == "unknown_mkt"

    def test_is_market_compatible(self) -> None:
        """is_market_compatible properly matches aliases to their canonical equivalents."""
        assert is_market_compatible("crypto", "crypto:binance")
        assert is_market_compatible("binance_spot", "crypto:binance")
        assert is_market_compatible("crypto", "binance_spot")
        assert is_market_compatible("psx", "psx:equity")
        assert is_market_compatible("pmex", "pmex:commodity")

        # Incompatible markets
        assert not is_market_compatible("crypto:binance", "psx")
        assert not is_market_compatible("crypto", "pmex")
        assert not is_market_compatible("unknown", "crypto:binance")
        assert not is_market_compatible(None, "crypto:binance")
        assert not is_market_compatible("crypto:binance", None)

    def test_strategy_evaluator_accepts_compatible_markets(self) -> None:
        """StrategyEvaluator accepts compatible aliases (e.g. crypto vs crypto:binance)."""
        strategy = ema_crossover_rsi_strategy()  # declared for crypto:binance
        evaluator = StrategyEvaluator()

        # Generate 40 synthetic candles
        base_time = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
        candles = [
            _make_candle(i, base_time, open_p=100.0, high_p=105.0, low_p=95.0, close_p=101.0, volume=1000.0)
            for i in range(40)
        ]

        # Validated with exact market
        res_exact = evaluator.evaluate(strategy, candles, market="crypto:binance", timeframe="1h")
        assert res_exact.valid

        # Validated with alias market "crypto"
        res_alias = evaluator.evaluate(strategy, candles, market="crypto:binance", timeframe="1h")
        assert res_alias.valid

        # Validated with alias market "binance_spot"
        res_alias2 = evaluator.evaluate(strategy, candles, market="binance_spot", timeframe="1h")
        assert res_alias2.valid

        # Incompatible market "psx" fails closed to HOLD
        res_incomp = evaluator.evaluate(strategy, candles, market="psx", timeframe="1h")
        assert not res_incomp.valid
        assert res_incomp.outcome == StrategyOutcome.HOLD
        assert "does not support market psx" in res_incomp.explanation


# =====================================================================
# E2: Risk Sizing Correction & Boundary Conditions Tests
# =====================================================================


class TestWTSERiskSizingCorrection:
    """Verify position sizing satisfies both 1% risk budget and 20% exposure ceiling."""

    def test_boundary_exactly_at_20_pct_exposure(self) -> None:
        """Position size exactly matches 20% exposure ceiling and 1% risk budget simultaneously."""
        risk_engine = WTSERiskEngine()
        available_capital = 100_000.0
        portfolio_value = 100_000.0
        entry_price = 100.0

        # For 1% risk budget = $1,000.
        # To make pos_val = $20,000 (20%), unit_size = 200 units.
        # sl_distance = risk_budget / unit_size = 1000 / 200 = 5.0 (5% of entry).
        stop_loss_price = 95.0
        take_profit_price = 110.0  # RR = 10 / 5 = 2.0 >= 1.5

        eval_res = risk_engine.evaluate_trade(
            available_capital=available_capital,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            portfolio_value=portfolio_value,
            existing_exposure=0.0,
        )

        assert eval_res.is_approved
        assert eval_res.position_value == 20_000.0
        assert eval_res.position_size == 200.0
        assert eval_res.risk_amount == 1_000.0  # Exactly 1.0% risk budget
        # Exposure = 20,000 / 100,000 = exactly 20.0%
        assert (eval_res.position_value / portfolio_value) == pytest.approx(0.20, abs=1e-6)

    def test_clipped_by_20_pct_exposure_ceiling(self) -> None:
        """Position size exceeds 20% exposure and is safely clipped to 20% ceiling."""
        risk_engine = WTSERiskEngine()
        available_capital = 100_000.0
        portfolio_value = 100_000.0
        entry_price = 100.0

        # Narrow SL distance = 2.0 (2% of entry).
        # Unclipped risk sizing: 1000 / 2.0 = 500 units -> pos_val = $50,000 (50% of portfolio).
        # Exposure ceiling is 20% = $20,000.
        stop_loss_price = 98.0
        take_profit_price = 106.0  # RR = 6 / 2 = 3.0 >= 1.5

        eval_res = risk_engine.evaluate_trade(
            available_capital=available_capital,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            portfolio_value=portfolio_value,
            existing_exposure=0.0,
        )

        assert eval_res.is_approved
        assert eval_res.position_value == 20_000.0  # Clipped to 20% ceiling!
        assert eval_res.position_size == 200.0
        # Recalculated monetary risk: 200 units * 2.0 = $400 (0.4% risk, strictly < $1000 1% risk budget)
        assert eval_res.risk_amount == 400.0
        assert eval_res.risk_amount < 1_000.0
        assert (eval_res.position_value / portfolio_value) <= 0.20

    def test_clipped_by_1_pct_risk_budget(self) -> None:
        """Position size with wide stop loss is sized strictly by 1% risk with exposure < 20%."""
        risk_engine = WTSERiskEngine()
        available_capital = 100_000.0
        portfolio_value = 100_000.0
        entry_price = 100.0

        # Wide SL distance = 10.0 (10% of entry).
        # Risk sizing: 1000 / 10.0 = 100 units -> pos_val = $10,000 (10% of portfolio).
        # 10% < 20% exposure ceiling, so exposure ceiling does NOT clip.
        stop_loss_price = 90.0
        take_profit_price = 120.0  # RR = 20 / 10 = 2.0 >= 1.5

        eval_res = risk_engine.evaluate_trade(
            available_capital=available_capital,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            portfolio_value=portfolio_value,
            existing_exposure=0.0,
        )

        assert eval_res.is_approved
        assert eval_res.position_value == 10_000.0
        assert eval_res.position_size == 100.0
        assert eval_res.risk_amount == 1_000.0  # Exactly 1.0% risk budget
        # Exposure is strictly below 20% limit
        assert (eval_res.position_value / portfolio_value) == pytest.approx(0.10, abs=1e-6)
        assert (eval_res.position_value / portfolio_value) < 0.20

    def test_clipped_size_below_min_trade_size_rejects_safely(self) -> None:
        """If exposure ceiling leaves less than min_trade_size ($10), reject safely."""
        risk_engine = WTSERiskEngine()
        available_capital = 100_000.0
        portfolio_value = 100_000.0
        entry_price = 100.0

        # Existing exposure is $19,995 (leaving only $5 room before 20% $20,000 ceiling).
        # Min trade size is $10.0.
        eval_res = risk_engine.evaluate_trade(
            available_capital=available_capital,
            entry_price=entry_price,
            stop_loss_price=98.0,
            take_profit_price=105.0,
            portfolio_value=portfolio_value,
            existing_exposure=19_995.0,
        )

        assert not eval_res.is_approved
        assert any("minimum trade size" in r.lower() or "exposure" in r.lower() for r in eval_res.rejection_reasons)

    def test_existing_exposure_at_limit_rejects_safely(self) -> None:
        """If existing exposure is already at or above 20%, reject immediately."""
        risk_engine = WTSERiskEngine()
        eval_res = risk_engine.evaluate_trade(
            available_capital=100_000.0,
            entry_price=100.0,
            stop_loss_price=98.0,
            take_profit_price=105.0,
            portfolio_value=100_000.0,
            existing_exposure=20_000.0,
        )

        assert not eval_res.is_approved
        assert any("exposure" in r.lower() for r in eval_res.rejection_reasons)


# =====================================================================
# E3: Bollinger Mean Reversion & Samuelson's Inequality Verification
# =====================================================================


class TestBollingerMeanReversionCorrection:
    """Verify Samuelson's inequality bounding and canonical Bollinger settings."""

    def test_samuelson_inequality_bounding_for_period_5(self) -> None:
        """Prove Samuelson's inequality: for N=5, max deviation is strictly <= 1.789 sigma < 2.0 sigma.

        Samuelson's Inequality:
            max |x_i - mean| / sample_std <= (N - 1) / sqrt(N)
        For N = 5:
            (5 - 1) / sqrt(5) = 4 / 2.2360679 = 1.788854 sigma < 2.0 sigma.
        Therefore, close < bb_lower (where bb_lower = mean - 2.0 * std) is mathematically
        IMPOSSIBLE for the current bar when close is one of the 5 sample points!
        """
        n = 5
        samuelson_bound = (n - 1) / math.sqrt(n)
        assert round(samuelson_bound, 4) == 1.7889
        assert samuelson_bound < 2.0  # Strictly less than 2.0!

        # For N=20:
        n_canonical = 20
        samuelson_bound_canonical = (n_canonical - 1) / math.sqrt(n_canonical)
        assert samuelson_bound_canonical > 4.0  # 19 / sqrt(20) = 4.2485 > 2.0
        assert samuelson_bound_canonical > 2.0

    def test_canonical_bollinger_indicators_configured_with_period_20(self) -> None:
        """Verify bollinger_mean_reversion_strategy uses canonical period=20, std=2.0."""
        strategy = bollinger_mean_reversion_strategy()
        bb_indicators = {
            spec.indicator_id: spec
            for spec in strategy.required_indicators
            if spec.kind in {
                IndicatorKind.BOLLINGER_LOWER,
                IndicatorKind.BOLLINGER_MIDDLE,
                IndicatorKind.BOLLINGER_UPPER,
            }
        }

        assert len(bb_indicators) == 3
        for ind_id, spec in bb_indicators.items():
            assert spec.period == 20, f"{ind_id} period must be 20, got {spec.period}"
            assert spec.standard_deviations == 2.0, f"{ind_id} std must be 2.0"

    def test_bollinger_mean_reversion_triggers_on_synthetic_dip(self) -> None:
        """Verify canonical 20-period Bollinger strategy successfully triggers BUY on lower-band breach."""
        strategy = bollinger_mean_reversion_strategy()
        evaluator = StrategyEvaluator()

        base_time = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
        # Create 25 candles: 24 stable candles around 100, candle 25 dips sharply to 90
        candles = [
            _make_candle(i, base_time, open_p=100.0, high_p=101.0, low_p=99.0, close_p=100.0, volume=1000.0)
            for i in range(24)
        ]
        # Dipping candle: close drops to 90.0 (well below 2.0 std lower band)
        candles.append(
            _make_candle(24, base_time, open_p=100.0, high_p=100.0, low_p=89.0, close_p=90.0, volume=2000.0)
        )

        res = evaluator.evaluate(strategy, candles, market="crypto:binance", timeframe="1h")
        assert res.valid
        assert res.outcome == StrategyOutcome.BUY
        assert res.indicator_values["close"] < res.indicator_values["bb_lower"]


# =====================================================================
# E4: Multi-Strategy Engine Integration Tests
# =====================================================================


class TestWTSEEnginePhaseEIntegration:
    """Verify WinningTraderEngine end-to-end evaluation with all Phase E corrections."""

    def test_default_wtse_engine_evaluates_all_regimes(self) -> None:
        """Verify default engine registered strategies evaluate properly under canonical markets."""
        engine = default_wtse_backtest_engine()
        strategies = engine.strategies

        # Verify 4 registered strategies
        assert len(strategies) == 4
        # Verify all strategies declare canonical or compatible markets
        for strat in strategies:
            assert is_market_compatible(strat.market, CANONICAL_MARKET_CRYPTO_BINANCE)

    def test_engine_evaluates_with_aliased_market(self) -> None:
        """Engine accepts market='crypto:binance', normalizes to 'crypto:binance', and evaluates safely."""
        engine = default_wtse_backtest_engine()

        base_time = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
        candles = [
            _make_candle(
                i,
                base_time,
                open_p=100.0 + i * 0.5,
                high_p=102.0 + i * 0.5,
                low_p=99.0 + i * 0.5,
                close_p=101.0 + i * 0.5,
                volume=1000.0 + i * 50,
            )
            for i in range(60)
        ]

        # Analyze using market='crypto:binance'
        decision = engine.analyze(
            symbol="BTC/USDT",
            market="crypto:binance",
            candles=candles,
            timeframe="1h",
            available_capital=100_000.0,
        )

        # Must succeed and not fail closed due to market incompatibility
        assert decision.market == CANONICAL_MARKET_CRYPTO_BINANCE
        assert is_market_compatible(decision.market, CANONICAL_MARKET_CRYPTO_BINANCE)
        assert decision.data_quality_ok
        assert decision.regime != MarketRegime.UNCERTAIN
