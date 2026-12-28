"""Phase F Validation Test Suite for TASK-WTSE-022.

Tests cover:
F1 — Market normalization, manifest validation, exception boundary, and negative test cases.
F2 — Risk sizing, fee & slippage quantification, all-in risk vs nominal risk ceiling preservation.
F3 — Strategy registration, canonical compatibility, regime routing, and high-volatility fail-closed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import uuid

import pytest

from backtesting.contracts.config import BacktestConfig
from backtesting.contracts.request import BacktestRequest
from backtesting.contracts.trade import BacktestTradeLifecycle
from backtesting.engine.position import OpenBacktestPosition
from backtesting.engine.request_builder import make_backtest_assembly_request
from backtesting.engine.runner import BacktestRunner, _close_position
from market_data.models.candle import Candle
from models.common import ReproducibilityKey
from models.decision import DecisionSource, DecisionState
from models.market import (
    CANONICAL_MARKET_CRYPTO_BINANCE,
    CANONICAL_MARKET_PMEX,
    CANONICAL_MARKET_PSX,
    is_market_compatible,
    normalize_market_id,
)
from models.risk import RiskAssessment, RiskVerdictStatus
from models.signal import ExplainableSignal, InvalidationRule, Provenance
from signal_engine.assembly.assembler import SignalAssembler
from scripts.run_wtse_historical_campaign import FailedAssetResult, run_wtse_historical_campaign
from strategy_builder.examples import (
    bearish_reversal_dip_buyer_strategy,
    bollinger_mean_reversion_strategy,
    ema_crossover_rsi_strategy,
    macd_volume_confirmation_strategy,
)
from winning_trader.adapters.backtesting import WTSEBacktestAdapter
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.regime.regime_state import MarketRegime
from winning_trader.risk.wtse_risk_engine import WTSERiskEngine, WTSERiskEvaluation


def _make_dummy_candle(idx: int, price: float, ts: datetime) -> Candle:
    return Candle(
        record_id=f"rec-{idx}",
        dataset_id="crypto:binance",
        symbol_id="BTCUSDT",
        timestamp=ts,
        open=price,
        high=price * 1.01,
        low=price * 0.99,
        close=price,
        volume=100.0,
    )


# ==============================================================================
# F1: Canonical Market Normalization & Manifest Exception Boundary
# ==============================================================================


class TestPhaseF1MarketFallbackAndManifestSafety:
    """Validate F1 requirements: strict canonical normalization and fail-closed isolation."""

    @pytest.mark.parametrize(
        ("input_market", "expected_canonical"),
        [
            ("crypto", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("crypto:binance", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("binance_spot", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("binance", CANONICAL_MARKET_CRYPTO_BINANCE),
            ("psx", CANONICAL_MARKET_PSX),
            ("psx:equity", CANONICAL_MARKET_PSX),
            ("psx_regular", CANONICAL_MARKET_PSX),
            ("pmex", CANONICAL_MARKET_PMEX),
            ("pmex:commodity", CANONICAL_MARKET_PMEX),
        ],
    )
    def test_valid_market_identifiers_normalize_correctly(
        self, input_market: str, expected_canonical: str
    ) -> None:
        assert normalize_market_id(input_market, fail_closed=True) == expected_canonical

    @pytest.mark.parametrize(
        "invalid_market",
        [
            None,
            "",
            "   ",
            "forex:oanda",
            "nyse",
            "nasdaq:aapl",
            "unknown_exchange",
        ],
    )
    def test_invalid_and_unsupported_markets_fail_closed(
        self, invalid_market: str | None
    ) -> None:
        with pytest.raises(ValueError, match="(Market identifier|Unsupported market)"):
            normalize_market_id(invalid_market, fail_closed=True)

    def test_never_silently_substitutes_binance_for_unsupported_market(self) -> None:
        """Verify unknown market does NOT return Binance when fail_closed=False either."""
        result = normalize_market_id("forex:oanda", fail_closed=False)
        assert result != CANONICAL_MARKET_CRYPTO_BINANCE
        assert result == "forex:oanda"

    def test_campaign_runner_isolates_manifest_failures_in_dataset_boundary(self) -> None:
        """Verify invalid market manifests are recorded in failed_assets, preserving valid datasets."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)

            # Create an invalid dataset (empty whitespace market_id)
            inv_dir = tmp_path / "invalid_dataset"
            inv_dir.mkdir()
            inv_manifest = {
                "dataset_id": "test_invalid",
                "symbol_id": "BADCOIN",
                "market_id": "   ",  # Whitespace-only market ID (passes string length, fails strip())
                "timeframe": "1h",
                "expected_interval_seconds": 3600,
                "record_count": 5,
                "expected_record_count": 5,
                "checksum": "dummy",
            }
            with (inv_dir / "manifest.json").open("w", encoding="utf-8") as f:
                json.dump(inv_manifest, f)
            with (inv_dir / "candles.jsonl").open("w", encoding="utf-8") as f:
                for i in range(5):
                    ts = datetime(2025, 1, 1, i, tzinfo=timezone.utc).isoformat()
                    f.write(
                        json.dumps({
                            "record_id": f"rec-{i}",
                            "dataset_id": "test_invalid",
                            "symbol_id": "BADCOIN",
                            "timestamp": ts,
                            "open": 100.0,
                            "high": 105.0,
                            "low": 95.0,
                            "close": 102.0,
                            "volume": 100.0,
                        }) + "\n"
                    )

            # Create an unsupported market dataset
            unsupported_dir = tmp_path / "unsupported_dataset"
            unsupported_dir.mkdir()
            unsup_manifest = {
                "dataset_id": "test_unsup",
                "symbol_id": "EURUSD",
                "market_id": "forex:oanda",  # Unsupported market
                "timeframe": "1h",
                "expected_interval_seconds": 3600,
                "record_count": 5,
                "expected_record_count": 5,
                "checksum": "dummy",
            }
            with (unsupported_dir / "manifest.json").open("w", encoding="utf-8") as f:
                json.dump(unsup_manifest, f)
            with (unsupported_dir / "candles.jsonl").open("w", encoding="utf-8") as f:
                for i in range(5):
                    ts = datetime(2025, 1, 1, i, tzinfo=timezone.utc).isoformat()
                    f.write(
                        json.dumps({
                            "record_id": f"rec-{i}",
                            "dataset_id": "test_unsup",
                            "symbol_id": "EURUSD",
                            "timestamp": ts,
                            "open": 1.1,
                            "high": 1.11,
                            "low": 1.09,
                            "close": 1.105,
                            "volume": 100.0,
                        }) + "\n"
                    )

            output_dir = tmp_path / "campaign_out"
            output_dir.mkdir()

            result = run_wtse_historical_campaign(
                dataset_dirs=[inv_dir, unsupported_dir],
                output_dir=output_dir,
                initial_cash=10000.0,
                verify_checksums=False,
            )

            # Both datasets should fail cleanly and be recorded in failed_assets
            assert len(result.failed_assets) == 2
            error_msgs = [f.error_message for f in result.failed_assets]
            assert any("Missing or empty market_id" in m for m in error_msgs), f"Actual: {error_msgs}"
            assert any("Unsupported market identifier" in m for m in error_msgs)
            assert len(result.asset_results) == 0


# ==============================================================================
# F2: Complete Risk and Transaction Cost Quantification & Sizing
# ==============================================================================


class TestPhaseF2RiskAndTransactionCostValidation:
    """Validate F2 requirements: fee/slippage quantification and strict risk ceiling preservation."""

    def test_nominal_risk_budget_and_exposure_ceiling_defaults(self) -> None:
        """Verify nominal risk budget is 1.0% and exposure ceiling is 20%."""
        engine = WTSERiskEngine()
        assert engine.default_risk_pct == 0.01
        assert engine.max_exposure_per_asset_pct == 0.20

    def test_quantifies_fees_and_slippage_in_evaluation(self) -> None:
        """Verify estimated_fees and all_in_risk_amount are quantified correctly."""
        engine = WTSERiskEngine(fee_pct=0.001, slippage_pct=0.0005)  # 10 bps fee, 5 bps slippage
        # Capital 10,000, 1% risk budget = 100
        # Entry 100, Stop Loss 95 -> sl_distance = 5
        # Nominal sizing: unit_size = 100 / 5 = 20 units
        # pos_val = 20 * 100 = 2000 (20% of 10,000, exactly at ceiling)
        # Friction per unit = (0.001 + 0.0005) * (100 + 95) = 0.0015 * 195 = 0.2925
        # Total estimated fees = 20 * 0.2925 = 5.85
        # Nominal risk = 20 * 5 = 100.0
        # All-in risk = 100.0 + 5.85 = 105.85
        res = engine.evaluate_trade(
            available_capital=10000.0,
            entry_price=100.0,
            stop_loss_price=95.0,
            take_profit_price=110.0,
            all_in_risk=False,
        )

        assert res.is_approved is True
        assert res.position_size == 20.0
        assert res.position_value == 2000.0
        assert res.risk_amount == 100.0
        assert res.estimated_fees == 5.85
        assert res.all_in_risk_amount == 105.85

    def test_all_in_risk_sizing_strictly_preserves_1_pct_risk_ceiling(self) -> None:
        """Verify that when all_in_risk=True, total loss (stop loss + fees + slippage) <= 1%."""
        engine = WTSERiskEngine(fee_pct=0.001, slippage_pct=0.0005, all_in_risk=True)
        available_capital = 10000.0
        risk_budget = available_capital * 0.01  # $100.0

        # Entry 100, Stop Loss 95
        # Friction per unit = 0.0015 * (100 + 95) = 0.2925
        # Effective loss per unit = 5.0 + 0.2925 = 5.2925
        # Unit size = 100 / 5.2925 = 18.89466...
        # Pos val = 18.89466 * 100 = 1889.47 (< 2000 ceiling, no clipping needed)
        # Nominal risk = 18.89466 * 5 = 94.47
        # Estimated fees = 18.89466 * 0.2925 = 5.53
        # All-in risk = 94.47 + 5.53 = 100.00
        res = engine.evaluate_trade(
            available_capital=available_capital,
            entry_price=100.0,
            stop_loss_price=95.0,
            take_profit_price=110.0,
        )

        assert res.is_approved is True
        assert res.position_size <= 18.90
        assert res.all_in_risk_amount <= risk_budget + 1e-2
        assert res.risk_amount < risk_budget  # Price risk is smaller to leave room for fees
        assert res.risk_amount + res.estimated_fees <= risk_budget + 1e-2

    def test_all_in_risk_sizing_with_exposure_clipping_preserves_both_ceilings(self) -> None:
        """Verify clipping preserves both 20% exposure ceiling and <= 1% all-in risk ceiling."""
        engine = WTSERiskEngine(fee_pct=0.001, slippage_pct=0.0005, all_in_risk=True)
        available_capital = 10000.0
        # Entry 100, Stop Loss 98 (very tight SL: sl_distance = 2)
        # Unclipped unit size would be ~ 100 / (2 + 0.297) = 43.53 units -> $4353 position (> $2000 cap)
        # Sizing must clip pos_val to $2000 -> unit_size = 20 units
        res = engine.evaluate_trade(
            available_capital=available_capital,
            entry_price=100.0,
            stop_loss_price=98.0,
            take_profit_price=105.0,
            portfolio_value=10000.0,
        )

        assert res.is_approved is True
        assert res.position_value == 2000.0
        assert res.position_size == 20.0
        # Total all-in risk for 20 units = 20 * (2.0 + 0.0015 * 198) = 20 * 2.297 = 45.94 <= 100.0
        assert res.all_in_risk_amount <= 100.0
        assert res.all_in_risk_amount == 45.94

    def test_safe_sizing_rejects_when_impossible(self) -> None:
        """Verify fail-closed rejection on invalid parameters."""
        engine = WTSERiskEngine(fee_pct=0.001, slippage_pct=0.0005, all_in_risk=True)

        # Zero capital
        res_zero_cap = engine.evaluate_trade(
            available_capital=0.0,
            entry_price=100.0,
            stop_loss_price=95.0,
            take_profit_price=110.0,
        )
        assert res_zero_cap.is_approved is False
        assert "Available capital must be strictly positive" in res_zero_cap.rejection_reasons

        # Zero entry price
        res_zero_entry = engine.evaluate_trade(
            available_capital=10000.0,
            entry_price=0.0,
            stop_loss_price=95.0,
            take_profit_price=110.0,
        )
        assert res_zero_entry.is_approved is False
        assert "Entry price must be strictly positive" in res_zero_entry.rejection_reasons

        # Zero stop loss distance
        res_zero_sl = engine.evaluate_trade(
            available_capital=10000.0,
            entry_price=100.0,
            stop_loss_price=100.0,
            take_profit_price=110.0,
        )
        assert res_zero_sl.is_approved is False
        assert "Stop loss distance must be positive" in res_zero_sl.rejection_reasons

        # Clipped position size below minimum trade size
        res_tiny = engine.evaluate_trade(
            available_capital=100.0,  # 1% is $1.00 risk budget
            entry_price=100.0,
            stop_loss_price=80.0,  # sl_distance = 20 -> unit_size = 1/20 = 0.05 -> pos_val = $5 (< min $10)
            take_profit_price=150.0,
        )
        assert res_tiny.is_approved is False
        assert any("below minimum trade size" in r for r in res_tiny.rejection_reasons)


# ==============================================================================
# F3: Strategy Registration, Canonical Compatibility & Regime Routing
# ==============================================================================


class TestPhaseF3StrategyAndRegimeValidation:
    """Validate F3 requirements: strategy registrations, market compatibility, and regime routing."""

    def test_all_strategies_registered_and_compatible_with_canonical_market(self) -> None:
        """Verify all 4 built-in strategies are compatible with crypto:binance."""
        strategies = [
            bearish_reversal_dip_buyer_strategy(),
            ema_crossover_rsi_strategy(),
            macd_volume_confirmation_strategy(),
            bollinger_mean_reversion_strategy(),
        ]
        assert len(strategies) == 4

        for strat in strategies:
            assert is_market_compatible(strat.market, CANONICAL_MARKET_CRYPTO_BINANCE)
            assert strat.required_indicators is not None

    def test_bollinger_strategy_parameters_verified(self) -> None:
        """Verify Bollinger Mean Reversion strategy parameters are window=20, num_std=2.0."""
        b_strat = bollinger_mean_reversion_strategy()
        bb_indicators = {ind.indicator_id: ind for ind in b_strat.required_indicators}
        assert "bb_lower" in bb_indicators
        assert "bb_middle" in bb_indicators
        assert "bb_upper" in bb_indicators
        assert bb_indicators["bb_lower"].period == 20
        assert bb_indicators["bb_lower"].standard_deviations == 2.0
        assert bb_indicators["bb_middle"].period == 20
        assert bb_indicators["bb_upper"].period == 20
        assert bb_indicators["bb_upper"].standard_deviations == 2.0

    def test_high_volatility_regime_fails_closed(self) -> None:
        """Verify HIGH_VOLATILITY regime produces zero trade entries (fail-closed safety)."""
        engine = WinningTraderEngine()
        engine.register_strategy(bearish_reversal_dip_buyer_strategy())
        engine.register_strategy(ema_crossover_rsi_strategy())
        engine.register_strategy(macd_volume_confirmation_strategy())
        engine.register_strategy(bollinger_mean_reversion_strategy())

        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        # Construct candles with huge swings to trigger high volatility or forced regime
        candles = [
            _make_dummy_candle(
                i,
                50000.0 * (1.20 if i % 2 == 0 else 0.80),
                base_ts + timedelta(hours=i),
            )
            for i in range(50)
        ]

        # Analyze in crypto:binance
        result = engine.analyze(
            symbol="BTCUSDT",
            candles=candles,
            market="crypto:binance",
            available_capital=10000.0,
        )

        # In high volatility or uncertain regime, decision state must be WAIT
        assert result.decision_state == DecisionState.WAIT
        assert result.entry_reference is None


# ==============================================================================
# F2 (Phase F2): Runtime Risk-to-Execution Integration Validation
# ==============================================================================


class TestPhaseF2RuntimeRiskToExecutionIntegration:
    """Validate Phase F2: all-in risk mode activation, cost propagation, size contract, and adverse exit fill."""

    def test_all_in_risk_mode_and_costs_propagate_to_risk_engine(self) -> None:
        """Verify that WTSEBacktestAdapter passes all-in risk mode and actual config costs into engine.analyze."""
        analyze_calls: list[dict] = []
        eval_calls: list[dict] = []

        class SpyRiskEngine(WTSERiskEngine):
            def evaluate_trade(self, **kwargs):
                eval_calls.append(kwargs)
                return super().evaluate_trade(**kwargs)

        spy_risk = SpyRiskEngine()
        engine = WinningTraderEngine(risk_engine=spy_risk)
        engine.register_strategy(ema_crossover_rsi_strategy(), regimes=["BULLISH", "BREAKOUT"])

        orig_analyze = engine.analyze

        def spy_analyze(*args, **kwargs):
            analyze_calls.append(kwargs)
            return orig_analyze(*args, **kwargs)

        engine.analyze = spy_analyze

        config = BacktestConfig(
            initial_cash=100_000.0,
            commission_bps=10.0,  # 0.0010
            slippage_bps=5.0,     # 0.0005
            spread_bps=5.0,       # 0.0005
            min_bars_for_signal=35,
        )

        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        # Create steady upward trend to generate BULLISH regime
        candles = [
            _make_dummy_candle(i, 50000.0 + i * 100.0, base_ts + timedelta(hours=i))
            for i in range(40)
        ]

        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
        )

        adapter = WTSEBacktestAdapter(engine=engine)
        # Run adapter
        adapter.run(request)

        # 1. Verify engine.analyze received all-in risk mode and exact costs from config
        assert len(analyze_calls) > 0, "Expected engine.analyze to be called during simulation"
        for call in analyze_calls:
            assert call.get("all_in_risk") is True, "all_in_risk must be True"
            assert abs(call.get("fee_pct", 0.0) - 0.0010) < 1e-6, "fee_pct must match 10 bps (0.0010)"
            assert abs(call.get("slippage_pct", 0.0) - 0.0005) < 1e-6, "slippage_pct must match 5 bps (0.0005)"
            assert abs(call.get("spread_pct", 0.0) - 0.0005) < 1e-6, "spread_pct must match 5 bps (0.0005)"

        # 2. Verify risk_engine.evaluate_trade receives the passed parameters
        last_call = analyze_calls[-1]
        engine.risk_engine.evaluate_trade(
            available_capital=100000.0,
            entry_price=50000.0,
            stop_loss_price=48000.0,
            take_profit_price=54000.0,
            fee_pct=last_call.get("fee_pct"),
            slippage_pct=last_call.get("slippage_pct"),
            spread_pct=last_call.get("spread_pct"),
            all_in_risk=last_call.get("all_in_risk"),
        )
        assert len(eval_calls) > 0
        last_eval = eval_calls[-1]
        assert last_eval.get("all_in_risk") is True
        assert abs(last_eval.get("fee_pct", 0.0) - 0.0010) < 1e-6
        assert abs(last_eval.get("slippage_pct", 0.0) - 0.0005) < 1e-6
        assert abs(last_eval.get("spread_pct", 0.0) - 0.0005) < 1e-6

    def test_all_in_risk_sizing_includes_full_costs_within_1_pct_budget(self) -> None:
        """Verify WTSERiskEngine sizing guarantees stop loss + spread + slippage + fees <= 1.0% capital."""
        risk_engine = WTSERiskEngine(default_risk_pct=0.01)

        available_capital = 100_000.0
        risk_budget = 1000.0  # 1% of 100,000
        entry_price = 50_000.0
        stop_loss_price = 48_500.0  # 1,500 distance (3%)
        take_profit_price = 54_500.0  # 4,500 distance (9%, R:R = 3.0)

        fee_pct = 0.0010      # 10 bps
        slippage_pct = 0.0005  # 5 bps
        spread_pct = 0.0005    # 5 bps

        eval_res = risk_engine.evaluate_trade(
            available_capital=available_capital,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            fee_pct=fee_pct,
            slippage_pct=slippage_pct,
            spread_pct=spread_pct,
            all_in_risk=True,
        )

        assert eval_res.is_approved is True
        assert eval_res.position_size > 0.0

        # Verify all-in risk amount does not breach the 1% risk budget ($1,000.00)
        assert eval_res.all_in_risk_amount <= risk_budget + 1e-6

        # Verify total friction rate is 20 bps on entry + exit
        total_friction_rate = fee_pct + slippage_pct + spread_pct  # 0.0020
        expected_friction_per_unit = total_friction_rate * (entry_price + stop_loss_price)
        expected_all_in = eval_res.position_size * (abs(entry_price - stop_loss_price) + expected_friction_per_unit)
        assert expected_all_in <= risk_budget + 1e-2

    @staticmethod
    def _make_wtse_signal(
        signal_id: str,
        indicator_values: dict,
        decision: DecisionState = DecisionState.BUY,
        is_wtse: bool = True,
    ) -> ExplainableSignal:
        req = make_backtest_assembly_request(
            signal_id=signal_id,
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            decision=decision,
            decision_source=DecisionSource.STATISTICAL_ONLY,
            indicators_used=("wtse_composite_score",),
            indicator_values=indicator_values,
            confidence=0.85,
            risk_assessment=RiskAssessment(exposure_impact="normal", notes="test"),
            invalidation=InvalidationRule(condition="test stop", price_level=48000.0),
            alternative_scenario="none",
            provenance=Provenance(
                market_id="crypto:binance",
                connector_version="wtse-backtest-1.0.0" if is_wtse else "other-connector-1.0.0",
                prompt_version="none",
                strategy_version="1.0.0",
                feature_snapshot_version="wtse-features-1.0.0",
            ),
            reproducibility=ReproducibilityKey(
                feature_snapshot_version="wtse-features-1.0.0",
                model_version="none",
                prompt_version="none",
                strategy_version="1.0.0",
                schema_version="1.0.0",
                config_hash="test",
            ),
        )
        return SignalAssembler().assemble(req)

    def test_backtest_runner_consumes_wtse_position_size(self) -> None:
        """Verify BacktestRunner executes the exact position quantity specified by WTSE."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = [
            _make_dummy_candle(i, 50000.0, base_ts + timedelta(hours=i))
            for i in range(40)
        ]

        expected_qty = 0.35
        raw_signal = self._make_wtse_signal(
            "sig-wtse-test-qty-1",
            {
                "position_size": expected_qty,
                "quantity": expected_qty,
                "composite_score": 0.85,
                "entry_reference": 50000.0,
            },
        )

        signal_emitted = False

        def mock_evaluator(window, **kwargs):
            nonlocal signal_emitted
            if not signal_emitted and len(window) >= 35:
                signal_emitted = True
                return raw_signal
            return None

        config = BacktestConfig(
            initial_cash=100_000.0,
            default_quantity=1.0,  # Legacy default must NOT be used
            min_bars_for_signal=35,
            fill_timing="next_bar_open",
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=mock_evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        # Verify trade executed with WTSE quantity (0.35), NOT legacy default (1.0)
        executed_trades = [t for t in result.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
        assert len(executed_trades) >= 1
        assert executed_trades[0].quantity == expected_qty

    def test_backtest_runner_enforces_20_pct_exposure_ceiling(self) -> None:
        """Verify BacktestRunner clips WTSE quantity exceeding 20% portfolio equity."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = [
            _make_dummy_candle(i, 50000.0, base_ts + timedelta(hours=i))
            for i in range(40)
        ]

        # Initial cash = 100,000 -> 20% exposure cap is $20,000.
        # At price 50,000, max allowed quantity is 20,000 / 50,000 = 0.40.
        # Signal requests 1.0 unit ($50,000 -> 50% exposure).
        signal_qty = 1.0
        raw_signal = self._make_wtse_signal(
            "sig-wtse-test-exp-1",
            {
                "position_size": signal_qty,
                "composite_score": 0.85,
                "entry_reference": 50000.0,
            },
        )

        signal_emitted = False

        def mock_evaluator(window, **kwargs):
            nonlocal signal_emitted
            if not signal_emitted and len(window) >= 35:
                signal_emitted = True
                return raw_signal
            return None

        config = BacktestConfig(
            initial_cash=100_000.0,
            min_bars_for_signal=35,
            fill_timing="next_bar_open",
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=mock_evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        executed_trades = [t for t in result.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
        assert len(executed_trades) >= 1
        # Clipped by exposure ceiling including entry spread, slippage, and commission
        t = executed_trades[0]
        entry_notional = t.quantity * t.entry_price
        entry_commission = entry_notional * (config.commission_bps / 10_000.0)
        total_entry_cost = entry_notional + entry_commission
        assert total_entry_cost <= 100_000.0 * 0.20 + 1e-6
        expected_qty = 20_000.0 / (t.entry_price * (1.0 + config.commission_bps / 10_000.0))
        assert abs(t.quantity - expected_qty) < 1e-4

    def test_missing_or_invalid_wtse_position_quantity_fails_closed(self) -> None:
        """Verify missing or non-positive WTSE quantity rejects trade execution with descriptive reason."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = [
            _make_dummy_candle(i, 50000.0, base_ts + timedelta(hours=i))
            for i in range(40)
        ]

        for bad_val, expected_reason in [
            (None, "missing_wtse_position_quantity"),
            (0.0, "invalid_wtse_position_quantity"),
            (-0.5, "invalid_wtse_position_quantity"),
            ("not_a_number", "invalid_wtse_position_quantity"),
        ]:
            ind_vals = {"composite_score": 0.85}
            if bad_val is not None:
                ind_vals["position_size"] = bad_val

            sig = self._make_wtse_signal(
                f"sig-wtse-test-reject-{uuid.uuid4().hex[:6]}",
                ind_vals,
            )

            emitted = False

            def evaluator_fn(window, *, s=sig, **kwargs):
                nonlocal emitted
                if not emitted and len(window) >= 35:
                    emitted = True
                    return s
                return None

            config = BacktestConfig(
                initial_cash=100_000.0,
                min_bars_for_signal=35,
                fill_timing="next_bar_open",
            )
            request = BacktestRequest(
                symbol_id="BTCUSDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=candles,
                config=config,
                strategy_evaluator=evaluator_fn,
            )

            runner = BacktestRunner()
            result = runner.run(request)

            rejected_trades = [t for t in result.trades if t.lifecycle == BacktestTradeLifecycle.REJECTED]
            assert len(rejected_trades) >= 1
            assert rejected_trades[0].risk_rejection_reason == expected_reason

    def test_exit_spread_and_slippage_applied_adversely_on_long_close(self) -> None:
        """Verify closing a long position executes a SELL order with adverse exit fill price."""
        from backtesting.engine.position import OpenBacktestPosition
        from backtesting.engine.runner import _close_position
        from models.risk import RiskVerdictStatus

        pos = OpenBacktestPosition(
            trade_id="trade-test-exit-1",
            signal_id="sig-test-1",
            direction=DecisionState.BUY,
            entry_price=50_000.0,
            stop_price=48_000.0,
            target_price=55_000.0,
            quantity=0.5,
            commission=5.0,
            slippage=2.5,
            fees=7.5,
            invalidation_price=48_000.0,
            risk_verdict_status=RiskVerdictStatus.APPROVED,
            entry_at=datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc),
            entry_bar_index=10,
        )

        exit_ref_price = 52_000.0
        closed_trade = _close_position(
            pos,
            run_id="run-test",
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            exit_price=exit_ref_price,
            exit_at=datetime(2025, 1, 1, 5, 0, tzinfo=timezone.utc),
            exit_bar_index=15,
            exit_reason="take_profit",
            lifecycle=BacktestTradeLifecycle.TAKE_PROFIT,
            risk_verdict_status=RiskVerdictStatus.APPROVED,
            spread_bps=5.0,     # 5 bps spread
            slippage_bps=5.0,   # 5 bps slippage
            commission_bps=10.0, # 10 bps commission
        )

        # For long position (BUY), closing executes SELL:
        # Exit fill must be STRICTLY LESS than exit_ref_price (bid spread + downward slippage)
        assert closed_trade.exit_price is not None
        assert closed_trade.exit_price < exit_ref_price, (
            f"Expected exit fill price ({closed_trade.exit_price}) to be less than "
            f"reference price ({exit_ref_price}) due to adverse bid spread and slippage"
        )

        # Verify exact calculation
        # Spread amt = 52000 * 0.0005 = 26.0 -> after spread = 51974.0
        # Slippage amt = 51974 * 0.0005 = 25.987 -> fill price = 51948.013
        expected_exit_fill = (52_000.0 * (1.0 - 0.0005)) * (1.0 - 0.0005)
        assert abs(closed_trade.exit_price - expected_exit_fill) < 1e-4


class TestPhaseF22AccountingAndGapRiskValidation:
    """Comprehensive validation suite for Phase F2.2 execution accounting and gap-risk corrections."""

    @staticmethod
    def _make_wtse_signal(
        signal_id: str,
        indicator_values: dict[str, Any],
        decision: DecisionState = DecisionState.BUY,
        is_wtse: bool = True,
        price_level: float = 48000.0,
    ) -> ExplainableSignal:
        req = make_backtest_assembly_request(
            signal_id=signal_id,
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            decision=decision,
            decision_source=DecisionSource.STATISTICAL_ONLY,
            indicators_used=("wtse_composite_score",) if is_wtse else ("rsi_14",),
            indicator_values=indicator_values,
            confidence=0.85,
            risk_assessment=RiskAssessment(exposure_impact="normal", notes="test"),
            invalidation=InvalidationRule(condition="test stop", price_level=price_level),
            alternative_scenario="none",
            provenance=Provenance(
                market_id="crypto:binance",
                connector_version="wtse-backtest-1.0.0" if is_wtse else "legacy-connector-1.0.0",
                prompt_version="none",
                strategy_version="1.0.0",
                feature_snapshot_version="wtse-features-1.0.0",
            ),
            reproducibility=ReproducibilityKey(
                feature_snapshot_version="wtse-features-1.0.0",
                model_version="none",
                prompt_version="none",
                strategy_version="1.0.0",
                schema_version="1.0.0",
                config_hash="test",
            ),
        )
        return SignalAssembler().assemble(req)

    def test_gap_01_slippage_deducted_exactly_once_reconciliation_winning_and_losing(self) -> None:
        """GAP-01: Net PnL deducts commissions once from gross fill PnL; slippage is not deducted twice."""
        from backtesting.engine.position import OpenBacktestPosition
        from backtesting.engine.pricing import compute_fill_price
        from backtesting.engine.runner import _close_position
        from models.risk import RiskVerdictStatus

        for scenario, exit_ref in [("winning", 55_000.0), ("losing", 45_000.0)]:
            entry_ref = 50_000.0
            quantity = 0.5
            spread_bps = 5.0      # 0.0005
            slippage_bps = 5.0    # 0.0005
            commission_bps = 10.0 # 0.0010

            entry_fill, entry_spread_amt, entry_slip_amt = compute_fill_price(
                entry_ref, DecisionState.BUY, spread_bps=spread_bps, slippage_bps=slippage_bps
            )
            entry_notional = entry_fill * quantity
            entry_commission = entry_notional * (commission_bps / 10_000.0)
            entry_slippage = entry_slip_amt * quantity

            pos = OpenBacktestPosition(
                trade_id=f"trade-{scenario}-1",
                signal_id=f"sig-{scenario}-1",
                direction=DecisionState.BUY,
                entry_price=entry_fill,
                stop_price=48_000.0,
                target_price=55_000.0,
                quantity=quantity,
                commission=entry_commission,
                slippage=entry_slippage,
                fees=entry_commission + entry_slippage,
                invalidation_price=48_000.0,
                risk_verdict_status=RiskVerdictStatus.APPROVED,
                entry_at=datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc),
                entry_bar_index=10,
            )

            closed_trade = _close_position(
                pos,
                run_id="run-gap01",
                symbol_id="BTCUSDT",
                market_id="crypto:binance",
                timeframe="1h",
                exit_price=exit_ref,
                exit_at=datetime(2025, 1, 1, 5, 0, tzinfo=timezone.utc),
                exit_bar_index=15,
                exit_reason="take_profit" if scenario == "winning" else "stop_loss",
                lifecycle=BacktestTradeLifecycle.TAKE_PROFIT if scenario == "winning" else BacktestTradeLifecycle.STOP_LOSS,
                risk_verdict_status=RiskVerdictStatus.APPROVED,
                spread_bps=spread_bps,
                slippage_bps=slippage_bps,
                commission_bps=commission_bps,
            )

            # 1. Gross fill PnL equals (exit_fill - entry_fill) * quantity
            assert closed_trade.gross_pnl is not None
            expected_gross = (closed_trade.exit_price - closed_trade.entry_price) * quantity
            assert abs(closed_trade.gross_pnl - expected_gross) < 1e-6

            # 2. Net PnL equals gross fill PnL minus total commissions
            expected_net = closed_trade.gross_pnl - closed_trade.commission
            assert abs(closed_trade.net_pnl - expected_net) < 1e-6

            # 3. Mathematical reconciliation with reference prices and costs:
            # Net PnL must equal (exit_ref - entry_ref) * qty - total_spread - total_slippage - total_commission
            exit_fill, exit_spread_amt, exit_slip_amt = compute_fill_price(
                exit_ref, DecisionState.SELL, spread_bps=spread_bps, slippage_bps=slippage_bps
            )
            total_spread = (entry_spread_amt + exit_spread_amt) * quantity
            total_slippage = (entry_slip_amt + exit_slip_amt) * quantity
            total_commission = closed_trade.commission
            unadjusted_gross = (exit_ref - entry_ref) * quantity
            reconciled_net = unadjusted_gross - total_spread - total_slippage - total_commission

            assert abs(closed_trade.net_pnl - reconciled_net) < 1e-4, (
                f"{scenario} net PnL ({closed_trade.net_pnl}) failed to reconcile with "
                f"unadjusted gross ({unadjusted_gross}) - spread ({total_spread}) "
                f"- slippage ({total_slippage}) - commission ({total_commission}) = {reconciled_net}"
            )

            # 4. Total fees equal commission + slippage
            assert abs(closed_trade.fees - (closed_trade.commission + closed_trade.slippage)) < 1e-6

    def test_gap_02_exposure_enforced_at_actual_fill_next_bar_open(self) -> None:
        """GAP-02: Exposure ceiling <= 20.00% under next_bar_open, including entry commission."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = [
            _make_dummy_candle(i, 50000.0, base_ts + timedelta(hours=i))
            for i in range(40)
        ]

        # Request 1.0 unit ($50,000 -> 50% exposure of 100,000 cash)
        raw_signal = self._make_wtse_signal(
            "sig-wtse-gap02-open",
            {"position_size": 1.0, "composite_score": 0.85, "entry_reference": 50000.0},
        )
        emitted = False

        def evaluator(window, **kwargs):
            nonlocal emitted
            if not emitted and len(window) >= 36:
                emitted = True
                return raw_signal
            return None

        config = BacktestConfig(
            initial_cash=100_000.0,
            min_bars_for_signal=35,
            fill_timing="next_bar_open",
            spread_bps=5.0,
            slippage_bps=5.0,
            commission_bps=10.0,
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        executed = [t for t in result.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
        assert len(executed) >= 1
        t = executed[0]

        entry_notional = t.quantity * t.entry_price
        entry_commission = entry_notional * (config.commission_bps / 10_000.0)
        total_entry_exposure = entry_notional + entry_commission

        # Total entry exposure must be strictly <= 20% of initial cash ($20,000.00)
        max_exposure = config.initial_cash * 0.20
        assert total_entry_exposure <= max_exposure + 1e-6, (
            f"Entry exposure {total_entry_exposure} exceeded 20% ceiling {max_exposure}"
        )
        # Quantity should be exactly max_exposure / (entry_price * (1 + comm_rate))
        expected_qty = max_exposure / (t.entry_price * (1.0 + config.commission_bps / 10_000.0))
        assert abs(t.quantity - expected_qty) < 1e-5

    def test_gap_02_exposure_enforced_at_actual_fill_same_bar_close(self) -> None:
        """GAP-02: Exposure ceiling <= 20.00% under same_bar_close, including entry commission."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = [
            _make_dummy_candle(i, 50000.0, base_ts + timedelta(hours=i))
            for i in range(40)
        ]

        raw_signal = self._make_wtse_signal(
            "sig-wtse-gap02-close",
            {"position_size": 1.0, "composite_score": 0.85, "entry_reference": 50000.0},
        )
        emitted = False

        def evaluator(window, **kwargs):
            nonlocal emitted
            if not emitted and len(window) >= 36:
                emitted = True
                return raw_signal
            return None

        config = BacktestConfig(
            initial_cash=100_000.0,
            min_bars_for_signal=35,
            fill_timing="same_bar_close",
            spread_bps=5.0,
            slippage_bps=5.0,
            commission_bps=10.0,
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        executed = [t for t in result.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
        assert len(executed) >= 1
        t = executed[0]

        entry_notional = t.quantity * t.entry_price
        entry_commission = entry_notional * (config.commission_bps / 10_000.0)
        total_entry_exposure = entry_notional + entry_commission

        max_exposure = config.initial_cash * 0.20
        assert total_entry_exposure <= max_exposure + 1e-6
        expected_qty = max_exposure / (t.entry_price * (1.0 + config.commission_bps / 10_000.0))
        assert abs(t.quantity - expected_qty) < 1e-5

    def test_gap_03_next_bar_gap_up_reduces_quantity_to_preserve_1_pct_budget(self) -> None:
        """GAP-03: Next-bar gap-up recalculates risk and reduces quantity to preserve 1.0% risk budget."""
        from backtesting.engine.pricing import compute_fill_price

        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = []
        for i in range(40):
            # Normal candle around 50,000
            price = 50000.0
            # At bar 36 (next bar after signal at 35), gap up to 52,000!
            if i >= 36:
                price = 52000.0
            candles.append(_make_dummy_candle(i, price, base_ts + timedelta(hours=i)))

        # Signal emitted at bar 35 (price 50,000, stop 49,000 -> 1,000 distance)
        # Sized at bar 35 for 1,000 distance -> e.g. 0.90 BTC ($900 risk + fees ~= $1,000)
        raw_signal = self._make_wtse_signal(
            "sig-wtse-gap03-gapup",
            {
                "position_size": 0.90,
                "composite_score": 0.85,
                "entry_reference": 50000.0,
                "stop_loss_reference": 49000.0,
            },
            price_level=49000.0,
        )
        emitted = False

        def evaluator(window, **kwargs):
            nonlocal emitted
            if not emitted and len(window) >= 36:
                emitted = True
                return raw_signal
            return None

        config = BacktestConfig(
            initial_cash=100_000.0,
            min_bars_for_signal=35,
            fill_timing="next_bar_open",
            spread_bps=5.0,
            slippage_bps=5.0,
            commission_bps=10.0,
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        executed = [t for t in result.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
        assert len(executed) >= 1
        t = executed[0]

        # 1. Quantity must be reduced well below original 0.90 because stop distance expanded to 3,000+
        assert t.quantity < 0.90, f"Expected quantity to be reduced from 0.90, got {t.quantity}"

        # 2. Stop price must remain exactly 49,000.0 (never widened)
        assert abs(t.stop_price - 49000.0) < 1e-6

        # 3. Projected all-in stop-out loss from actual entry fill (at 52,000 open) to 49,000 stop fill
        # must remain strictly <= 1.0% of initial cash ($1,000.00)
        expected_exit_fill, _, _ = compute_fill_price(
            49000.0, DecisionState.SELL, spread_bps=config.spread_bps, slippage_bps=config.slippage_bps
        )
        gross_loss = (t.entry_price - expected_exit_fill) * t.quantity
        comm_rate = config.commission_bps / 10_000.0
        total_comm = (t.entry_price + expected_exit_fill) * t.quantity * comm_rate
        all_in_projected_loss = gross_loss + total_comm

        risk_budget = config.initial_cash * 0.01  # $1,000.00
        assert all_in_projected_loss <= risk_budget + 1e-4, (
            f"Projected all-in stop-out loss ({all_in_projected_loss}) exceeded 1% budget ({risk_budget})"
        )

    def test_gap_03_next_bar_gap_beyond_stop_loss_rejects_safely(self) -> None:
        """GAP-03: Next-bar open gapping at or beyond stop loss rejects trade with clear reason."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = []
        for i in range(40):
            price = 50000.0
            # At bar 36, market gaps down below the stop price of 48,000 to 47,500
            if i >= 36:
                price = 47500.0
            candles.append(_make_dummy_candle(i, price, base_ts + timedelta(hours=i)))

        raw_signal = self._make_wtse_signal(
            "sig-wtse-gap03-beyond-sl",
            {
                "position_size": 0.40,
                "composite_score": 0.85,
                "entry_reference": 50000.0,
                "stop_loss_reference": 48000.0,
            },
            price_level=48000.0,
        )
        emitted = False

        def evaluator(window, **kwargs):
            nonlocal emitted
            if not emitted and len(window) >= 36:
                emitted = True
                return raw_signal
            return None

        config = BacktestConfig(
            initial_cash=100_000.0,
            min_bars_for_signal=35,
            fill_timing="next_bar_open",
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        rejected = [t for t in result.trades if t.lifecycle == BacktestTradeLifecycle.REJECTED]
        assert len(rejected) >= 1
        assert rejected[0].risk_rejection_reason == "gap_beyond_stop_loss"

        # Verify no open position was created
        executed = [t for t in result.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
        assert len(executed) == 0

    def test_gap_03_gap_risk_exceeds_budget_rejects_when_safe_quantity_below_min_trade_size(self) -> None:
        """GAP-03: When adverse gap requires quantity below min trade size ($10), reject safely."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = []
        for i in range(40):
            price = 50000.0
            # Very huge gap up at bar 36 to 80,000 when stop is at 49,000 (distance = 31,000)
            if i >= 36:
                price = 80000.0
            candles.append(_make_dummy_candle(i, price, base_ts + timedelta(hours=i)))

        # Very small cash balance $200 -> 1% risk budget is only $2.00
        # Stop distance of 31,000 + friction -> allowable qty is $2 / 31,100 ~= 0.000064
        # Notional at 80,000 = 0.000064 * 80,000 = $5.12 (< $10 min trade size)
        raw_signal = self._make_wtse_signal(
            "sig-wtse-gap03-min-size",
            {
                "position_size": 0.01,
                "composite_score": 0.85,
                "entry_reference": 50000.0,
                "stop_loss_reference": 49000.0,
            },
            price_level=49000.0,
        )
        emitted = False

        def evaluator(window, **kwargs):
            nonlocal emitted
            if not emitted and len(window) >= 36:
                emitted = True
                return raw_signal
            return None

        config = BacktestConfig(
            initial_cash=200.0,  # $2.00 risk budget
            min_bars_for_signal=35,
            fill_timing="next_bar_open",
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        rejected = [t for t in result.trades if t.lifecycle == BacktestTradeLifecycle.REJECTED]
        assert len(rejected) >= 1
        assert rejected[0].risk_rejection_reason in ("gap_risk_exceeds_budget", "insufficient_cash")

    def test_non_wtse_legacy_signals_preserve_existing_behavior(self) -> None:
        """Legacy non-WTSE signals maintain default quantity and bypass WTSE gap-risk recalculation."""
        base_ts = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = [
            _make_dummy_candle(i, 50000.0, base_ts + timedelta(hours=i))
            for i in range(40)
        ]

        # Create a non-WTSE signal: no WTSE provenance, no position_size in indicators
        legacy_sig = self._make_wtse_signal(
            signal_id="sig-legacy-1",
            indicator_values={"rsi_14": 25.0},
            is_wtse=False,
        )

        emitted = False

        def evaluator(window, **kwargs):
            nonlocal emitted
            if not emitted and len(window) >= 36:
                emitted = True
                return legacy_sig
            return None

        config = BacktestConfig(
            initial_cash=100_000.0,
            default_quantity=1.5,
            min_bars_for_signal=35,
            fill_timing="next_bar_open",
        )
        request = BacktestRequest(
            symbol_id="BTCUSDT",
            market_id="crypto:binance",
            timeframe="1h",
            candles=candles,
            config=config,
            strategy_evaluator=evaluator,
        )

        runner = BacktestRunner()
        result = runner.run(request)

        executed = [t for t in result.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
        assert len(executed) >= 1
        # Preserves default_quantity (1.5) without requiring WTSE position_size
        assert abs(executed[0].quantity - 1.5) < 1e-6

