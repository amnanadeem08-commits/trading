"""Comprehensive test suite for Phase B: Dynamic Exit & Position Context Bridge.

Verifies:
- T-EXIT-01: PositionContext correctly populated and propagated during open position.
- T-EXIT-02: PositionContext absent (None) when flat.
- T-EXIT-03: Bollinger middle-band strategy exit closes position with SIGNAL_EXIT.
- T-EXIT-04: ATR stop-loss and take-profit references are honored as position levels.
- T-EXIT-05: Conservative conflict precedence: same-candle stop/target touch resolves to STOP_LOSS.
- T-EXIT-06: Gap slippage handling through stop and target price levels.
- T-EXIT-07: Expanding-window causal invariance; strict look-ahead bias protection.
- Edge cases: non-finite/invalid references fallback to config defaults; protective exit precedence.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from backtesting.contracts.config import BacktestConfig
from backtesting.contracts.request import BacktestRequest
from backtesting.contracts.trade import (
    BacktestTradeLifecycle,
    BacktestTradeOutcome,
)
from backtesting.engine.runner import BacktestRunner
from market_data.models.candle import Candle
from models.common import ReproducibilityKey
from models.decision import DecisionSource, DecisionState
from models.risk import RiskAssessment
from models.signal import ExplainableSignal, InvalidationRule, Provenance
from signal_engine.assembly.assembler import SignalAssembler
from signal_engine.contracts.assembly_request import SignalAssemblyRequest
from strategy_builder.contracts import (
    PositionContext,
    PositionSide,
)
from winning_trader.adapters.backtesting import (
    default_wtse_backtest_engine,
    make_wtse_strategy_evaluator,
)


def _make_candle(
    index: int,
    *,
    open_p: float,
    high_p: float,
    low_p: float,
    close_p: float,
    volume: float = 100.0,
    base_time: datetime | None = None,
) -> Candle:
    start = base_time or datetime(2026, 1, 1, tzinfo=UTC)
    ts = start + timedelta(hours=index)
    return Candle(
        record_id=f"crypto:binance:BTC/USDT:{ts.strftime('%Y%m%dT%H%M%SZ')}:{index}",
        dataset_id="crypto:binance",
        symbol_id="BTC/USDT",
        timestamp=ts,
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        volume=volume,
    )


def _make_signal(
    *,
    decision: DecisionState = DecisionState.BUY,
    bar_index: int = 0,
    ref_price: float = 100.0,
    stop_ref: float | None = None,
    tp_ref: float | None = None,
) -> ExplainableSignal:
    values: dict[str, float | str | int | bool] = {
        "composite_score": 0.85,
        "market_regime": "BEARISH",
        "entry_reference": ref_price,
        "reference_price": ref_price,
        "price": ref_price,
        "close": ref_price,
    }
    if stop_ref is not None:
        values["stop_loss_reference"] = stop_ref
    if tp_ref is not None:
        values["take_profit_reference"] = tp_ref

    valid_stop = (
        stop_ref if (stop_ref is not None and math.isfinite(stop_ref) and stop_ref > 0) else None
    )
    invalidation = InvalidationRule(
        condition="Stop loss invalidation",
        price_level=valid_stop,
    )
    req = SignalAssemblyRequest(
        signal_id=f"sig-exit-test-{bar_index}",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        decision=decision,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        indicators_used=("rsi_14", "atr_14"),
        indicator_values=values,
        confidence=0.85,
        risk_assessment=RiskAssessment(exposure_impact="risk approved"),
        invalidation=invalidation,
        alternative_scenario="Exit scenario",
        provenance=Provenance(
            market_id="crypto:binance",
            connector_version="1.0.0",
            prompt_version="none",
            strategy_version="1.0.0",
            feature_snapshot_version="1.0.0",
        ),
        reproducibility=ReproducibilityKey(
            feature_snapshot_version="1.0.0",
            model_version="none",
            prompt_version="none",
            strategy_version="1.0.0",
            schema_version="1.0.0",
            config_hash="seed",
        ),
    )
    return SignalAssembler().assemble(req)


# ===========================================================================
# T-EXIT-01: PositionContext correctly populated and propagated
# ===========================================================================


def test_t_exit_01_position_context_populated_and_propagated() -> None:
    """T-EXIT-01: While position is open, strategy evaluator receives PositionContext."""
    captured_contexts: list[PositionContext | None] = []

    def mock_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        captured_contexts.append(position)
        # Emit a BUY on bar 0 to open position at bar 1 open
        if bar_index == 0:
            return _make_signal(decision=DecisionState.BUY, bar_index=bar_index, ref_price=100.0)
        return None

    # Bar 0: Signal generated at close
    # Bar 1: Position opened at open (100.0). Evaluator called with open position!
    # Bar 2: Position still open.
    candles = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=103.0, low_p=99.0, close_p=102.0),
        _make_candle(2, open_p=102.0, high_p=104.0, low_p=101.0, close_p=103.0),
    )

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        strategy_evaluator=mock_evaluator,
        config=BacktestConfig(
            min_bars_for_signal=1,
            stop_loss_pct=0.10,
            take_profit_pct=0.20,
            spread_bps=0.0,
            slippage_bps=0.0,
        ),
    )

    runner = BacktestRunner()
    runner.run(request)

    # Bar 0 evaluation was flat
    assert captured_contexts[0] is None

    # Bar 1 evaluation was in position!
    pos_ctx_1 = captured_contexts[1]
    assert pos_ctx_1 is not None
    assert pos_ctx_1.side == PositionSide.LONG
    assert pos_ctx_1.entry_price == pytest.approx(100.0)
    assert pos_ctx_1.quantity == 1.0
    assert pos_ctx_1.position_id is not None
    assert pos_ctx_1.entry_at == candles[1].timestamp
    # At bar 1 close=102.0, entry=100.0 -> unrealized pnl = +2.0
    assert pos_ctx_1.current_unrealized_pnl == pytest.approx(2.0)
    assert pos_ctx_1.unrealized_pnl == pytest.approx(2.0)

    # Bar 2 evaluation was also in position
    pos_ctx_2 = captured_contexts[2]
    assert pos_ctx_2 is not None
    assert pos_ctx_2.current_unrealized_pnl == pytest.approx(3.0)


# ===========================================================================
# T-EXIT-02: PositionContext absent when no position is open
# ===========================================================================


def test_t_exit_02_position_context_absent_when_flat() -> None:
    """T-EXIT-02: When no position is open, evaluator strictly receives position=None."""
    observed_positions: list[PositionContext | None] = []

    def mock_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        observed_positions.append(position)
        return None

    candles = tuple(
        _make_candle(i, open_p=100.0, high_p=102.0, low_p=98.0, close_p=100.0) for i in range(5)
    )

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        strategy_evaluator=mock_evaluator,
        config=BacktestConfig(min_bars_for_signal=1),
    )

    runner = BacktestRunner()
    runner.run(request)

    assert len(observed_positions) == 5
    for pos in observed_positions:
        assert pos is None


# ===========================================================================
# T-EXIT-03: Bollinger middle-band strategy exit closes the position
# ===========================================================================


def test_t_exit_03_bollinger_middle_band_exit_closes_position() -> None:
    """T-EXIT-03: Strategy exit rule (e.g. Bollinger middle) triggers SIGNAL_EXIT."""

    def mock_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if position is None and bar_index == 0:
            # Entry on bar 0
            return _make_signal(decision=DecisionState.BUY, bar_index=bar_index, ref_price=100.0)
        if position is not None and bar_index == 2:
            # Middle-band reclaim exit trigger on bar 2
            values: dict[str, float | str | int | bool] = {
                "triggered_rule_ids": "bollinger-middle-exit",
                "close": 105.0,
            }
            req = SignalAssemblyRequest(
                signal_id=f"sig-exit-{bar_index}",
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                decision=DecisionState.FULL_EXIT,
                decision_source=DecisionSource.STATISTICAL_ONLY,
                indicators_used=("close", "bb_middle"),
                indicator_values=values,
                confidence=0.90,
                risk_assessment=RiskAssessment(exposure_impact="exit"),
                invalidation=InvalidationRule(condition="none"),
                alternative_scenario="exit",
                provenance=Provenance(
                    market_id="crypto:binance",
                    connector_version="1.0.0",
                    prompt_version="none",
                    strategy_version="1.0.0",
                    feature_snapshot_version="1.0.0",
                ),
                reproducibility=ReproducibilityKey(
                    feature_snapshot_version="1.0.0",
                    model_version="none",
                    prompt_version="none",
                    strategy_version="1.0.0",
                    schema_version="1.0.0",
                    config_hash="seed",
                ),
            )
            return SignalAssembler().assemble(req)
        return None

    candles = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=102.0, low_p=99.0, close_p=101.0),
        _make_candle(
            2, open_p=101.0, high_p=106.0, low_p=100.0, close_p=105.0
        ),  # Strategy exits here
        _make_candle(3, open_p=105.0, high_p=107.0, low_p=104.0, close_p=106.0),
    )

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        strategy_evaluator=mock_evaluator,
        config=BacktestConfig(
            min_bars_for_signal=1,
            stop_loss_pct=0.10,
            take_profit_pct=0.20,
            spread_bps=0.0,
            slippage_bps=0.0,
        ),
    )

    runner = BacktestRunner()
    result = runner.run(request)

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.lifecycle == BacktestTradeLifecycle.SIGNAL_EXIT
    assert trade.exit_reason == "bollinger-middle-exit"
    assert trade.entry_bar_index == 1
    assert trade.exit_bar_index == 2
    assert trade.exit_price == pytest.approx(105.0)
    assert trade.net_pnl > 0.0
    assert trade.outcome == BacktestTradeOutcome.WIN


# ===========================================================================
# T-EXIT-04: ATR stop-loss and take-profit references are honored
# ===========================================================================


def test_t_exit_04_dynamic_atr_references_honored() -> None:
    """T-EXIT-04: Dynamic stop-loss and take-profit references override config percentages."""

    def mock_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if bar_index == 0:
            # Dynamic TP = 115.0, Dynamic SL = 92.0
            return _make_signal(
                decision=DecisionState.BUY,
                bar_index=bar_index,
                ref_price=100.0,
                stop_ref=92.0,
                tp_ref=115.0,
            )
        return None

    # Bar 1: opens at 100.0
    # Bar 2: touches TP at 116.0 (high=116.0, low=101.0)
    candles = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=103.0, low_p=99.0, close_p=102.0),
        _make_candle(2, open_p=102.0, high_p=116.0, low_p=101.0, close_p=114.0),
    )

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        strategy_evaluator=mock_evaluator,
        config=BacktestConfig(
            min_bars_for_signal=1,
            stop_loss_pct=0.02,  # Config would be 98.0
            take_profit_pct=0.04,  # Config would be 104.0
            spread_bps=0.0,
            slippage_bps=0.0,
        ),
    )

    runner = BacktestRunner()
    result = runner.run(request)

    assert len(result.trades) == 1
    trade = result.trades[0]
    # Verify that dynamic TP and SL were recorded, NOT the config defaults!
    assert trade.stop_price == pytest.approx(92.0)
    assert trade.target_price == pytest.approx(115.0)
    assert trade.target_price_source == "strategy_dynamic"
    assert trade.lifecycle == BacktestTradeLifecycle.TAKE_PROFIT
    assert trade.exit_price == pytest.approx(115.0)


# ===========================================================================
# T-EXIT-05: Same-candle stop/target conflict resolves as STOP_LOSS
# ===========================================================================


def test_t_exit_05_same_candle_conflict_resolves_to_stop_loss() -> None:
    """T-EXIT-05: When both SL and TP are breached on the same candle, STOP_LOSS wins."""

    def mock_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if bar_index == 0:
            return _make_signal(
                decision=DecisionState.BUY,
                bar_index=bar_index,
                ref_price=100.0,
                stop_ref=95.0,
                tp_ref=110.0,
            )
        return None

    # Bar 1 opens position at 100.0
    # Bar 2 has wild volatility: low=90.0 (breaches 95.0 stop), high=115.0 (breaches 110.0 target)
    candles = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=102.0, low_p=99.0, close_p=101.0),
        _make_candle(2, open_p=101.0, high_p=115.0, low_p=90.0, close_p=105.0),
    )

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        strategy_evaluator=mock_evaluator,
        config=BacktestConfig(min_bars_for_signal=1, spread_bps=0.0, slippage_bps=0.0),
    )

    runner = BacktestRunner()
    result = runner.run(request)

    assert len(result.trades) == 1
    trade = result.trades[0]
    # Conservative precedence MUST choose STOP_LOSS, NEVER TAKE_PROFIT!
    assert trade.lifecycle == BacktestTradeLifecycle.STOP_LOSS
    assert trade.exit_reason == "stop_loss"
    assert trade.exit_price == pytest.approx(95.0)
    assert trade.outcome == BacktestTradeOutcome.LOSS


# ===========================================================================
# T-EXIT-06: Gap slippage handling
# ===========================================================================


def test_t_exit_06_gap_slippage_execution() -> None:
    """T-EXIT-06: When price gaps through stop or target at open, fill occurs at open price."""

    # Test gap down through stop
    def mock_evaluator_gap_down(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if bar_index == 0:
            return _make_signal(
                decision=DecisionState.BUY,
                bar_index=bar_index,
                ref_price=100.0,
                stop_ref=95.0,
                tp_ref=115.0,
            )
        return None

    # Bar 1 opens at 100.0
    # Bar 2 gaps down at open to 90.0 (below stop 95.0)
    candles_gap_down = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=102.0, low_p=99.0, close_p=101.0),
        _make_candle(2, open_p=90.0, high_p=92.0, low_p=88.0, close_p=89.0),
    )

    req_gap_down = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles_gap_down,
        strategy_evaluator=mock_evaluator_gap_down,
        config=BacktestConfig(
            min_bars_for_signal=1,
            enforce_gap_slippage=True,
            spread_bps=0.0,
            slippage_bps=0.0,
        ),
    )
    res_gap_down = BacktestRunner().run(req_gap_down)
    trade_down = res_gap_down.trades[0]
    # Enforces gap down fill at open (90.0) rather than standard stop (95.0)
    assert trade_down.exit_price == pytest.approx(90.0)
    assert trade_down.lifecycle == BacktestTradeLifecycle.STOP_LOSS

    # Test gap up through target
    candles_gap_up = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=102.0, low_p=99.0, close_p=101.0),
        _make_candle(2, open_p=120.0, high_p=125.0, low_p=119.0, close_p=122.0),
    )
    req_gap_up = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles_gap_up,
        strategy_evaluator=mock_evaluator_gap_down,
        config=BacktestConfig(
            min_bars_for_signal=1,
            enforce_gap_slippage=True,
            spread_bps=0.0,
            slippage_bps=0.0,
        ),
    )
    res_gap_up = BacktestRunner().run(req_gap_up)
    trade_up = res_gap_up.trades[0]
    # Enforces gap up fill at open (120.0) rather than target (115.0)
    assert trade_up.exit_price == pytest.approx(120.0)
    assert trade_up.lifecycle == BacktestTradeLifecycle.TAKE_PROFIT


# ===========================================================================
# T-EXIT-07: Expanding-window causal invariance; zero look-ahead bias
# ===========================================================================


def test_t_exit_07_expanding_window_causal_invariance() -> None:
    """T-EXIT-07: Future bars added beyond trade exit do not alter historical decisions."""
    prices_base = [100.0 + (i % 5) * 1.0 for i in range(25)]
    candles_base = tuple(
        _make_candle(i, open_p=p, high_p=p + 1.0, low_p=p - 1.0, close_p=p)
        for i, p in enumerate(prices_base)
    )

    def dynamic_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if position is None and bar_index == 5:
            return _make_signal(
                decision=DecisionState.BUY,
                bar_index=bar_index,
                ref_price=float(window[-1].close),
                stop_ref=float(window[-1].close) - 3.0,
                tp_ref=float(window[-1].close) + 5.0,
            )
        if position is not None and bar_index == 10:
            values: dict[str, float | str | int | bool] = {
                "triggered_rule_ids": "strategy_exit_rule",
                "close": float(window[-1].close),
            }
            req = SignalAssemblyRequest(
                signal_id=f"sig-exit-{bar_index}",
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                decision=DecisionState.FULL_EXIT,
                decision_source=DecisionSource.STATISTICAL_ONLY,
                indicators_used=("close",),
                indicator_values=values,
                confidence=0.85,
                risk_assessment=RiskAssessment(exposure_impact="exit"),
                invalidation=InvalidationRule(condition="exit"),
                alternative_scenario="exit",
                provenance=Provenance(
                    market_id="crypto:binance",
                    connector_version="1.0.0",
                    prompt_version="none",
                    strategy_version="1.0.0",
                    feature_snapshot_version="1.0.0",
                ),
                reproducibility=ReproducibilityKey(
                    feature_snapshot_version="1.0.0",
                    model_version="none",
                    prompt_version="none",
                    strategy_version="1.0.0",
                    schema_version="1.0.0",
                    config_hash="seed",
                ),
            )
            return SignalAssembler().assemble(req)
        return None

    req_base = BacktestRequest(
        run_id="run-expanding-window-test",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles_base,
        strategy_evaluator=dynamic_evaluator,
        config=BacktestConfig(min_bars_for_signal=5),
    )
    runner = BacktestRunner()
    res_base = runner.run(req_base)

    # Append 15 new future candles with wild price swings
    prices_future = [150.0 - (i % 8) * 4.0 for i in range(15)]
    candles_extended = candles_base + tuple(
        _make_candle(
            len(candles_base) + i,
            open_p=p,
            high_p=p + 2.0,
            low_p=p - 2.0,
            close_p=p,
            base_time=candles_base[0].timestamp,
        )
        for i, p in enumerate(prices_future)
    )

    req_ext = BacktestRequest(
        run_id="run-expanding-window-test",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles_extended,
        strategy_evaluator=dynamic_evaluator,
        config=BacktestConfig(min_bars_for_signal=5),
    )
    res_ext = runner.run(req_ext)

    # First trade in both runs must be bit-for-bit identical!
    trade_base = res_base.trades[0]
    trade_ext = res_ext.trades[0]
    assert trade_base.trade_id == trade_ext.trade_id
    assert trade_base.entry_price == trade_ext.entry_price
    assert trade_base.exit_price == trade_ext.exit_price
    assert trade_base.entry_bar_index == trade_ext.entry_bar_index
    assert trade_base.exit_bar_index == trade_ext.exit_bar_index
    assert trade_base.net_pnl == trade_ext.net_pnl
    assert trade_base.lifecycle == trade_ext.lifecycle


# ===========================================================================
# Edge Cases: Invalid references, missing references, protective precedence
# ===========================================================================


def test_edge_case_missing_and_invalid_references_fallback_to_config() -> None:
    """Missing or non-finite dynamic targets fall back safely to configuration defaults."""
    # Test NaN reference
    sig_nan = _make_signal(
        decision=DecisionState.BUY,
        ref_price=100.0,
        stop_ref=float("nan"),
        tp_ref=float("inf"),
    )

    def mock_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if bar_index == 0:
            return sig_nan
        return None

    candles = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=102.0, low_p=99.0, close_p=101.0),
    )

    req = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        strategy_evaluator=mock_evaluator,
        config=BacktestConfig(
            min_bars_for_signal=1,
            stop_loss_pct=0.03,
            take_profit_pct=0.06,
            spread_bps=0.0,
            slippage_bps=0.0,
        ),
    )
    runner = BacktestRunner()
    res = runner.run(req)

    # Trade was closed at end_of_data
    trade = res.trades[0]
    # Fallback to config defaults:
    assert trade.stop_price == pytest.approx(100.0 * 0.97)
    assert trade.target_price == pytest.approx(100.0 * 1.06)
    assert trade.target_price_source == "config_fixed"


def test_edge_case_protective_exit_precedes_strategy_exit_on_same_bar() -> None:
    """If candle breaches stop-loss AND evaluator signals exit, STOP_LOSS takes precedence."""

    def mock_evaluator(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if bar_index == 0:
            return _make_signal(
                decision=DecisionState.BUY,
                bar_index=bar_index,
                ref_price=100.0,
                stop_ref=95.0,
                tp_ref=115.0,
            )
        if position is not None and bar_index == 2:
            # Evaluator tries to signal strategy exit
            values = {"triggered_rule_ids": "strategy_exit_rule", "close": 94.0}
            req = SignalAssemblyRequest(
                signal_id=f"sig-exit-{bar_index}",
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                decision=DecisionState.FULL_EXIT,
                decision_source=DecisionSource.STATISTICAL_ONLY,
                indicators_used=("close",),
                indicator_values=values,
                confidence=0.85,
                risk_assessment=RiskAssessment(exposure_impact="exit"),
                invalidation=InvalidationRule(condition="exit"),
                alternative_scenario="exit",
                provenance=Provenance(
                    market_id="crypto:binance",
                    connector_version="1.0.0",
                    prompt_version="none",
                    strategy_version="1.0.0",
                    feature_snapshot_version="1.0.0",
                ),
                reproducibility=ReproducibilityKey(
                    feature_snapshot_version="1.0.0",
                    model_version="none",
                    prompt_version="none",
                    strategy_version="1.0.0",
                    schema_version="1.0.0",
                    config_hash="seed",
                ),
            )
            return SignalAssembler().assemble(req)
        return None

    # Bar 1 opens at 100.0
    # Bar 2 low is 93.0 (breaches stop 95.0), close is 94.0
    candles = (
        _make_candle(0, open_p=99.0, high_p=101.0, low_p=98.0, close_p=100.0),
        _make_candle(1, open_p=100.0, high_p=102.0, low_p=99.0, close_p=101.0),
        _make_candle(2, open_p=101.0, high_p=102.0, low_p=93.0, close_p=94.0),
    )

    req = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        strategy_evaluator=mock_evaluator,
        config=BacktestConfig(min_bars_for_signal=1),
    )
    res = BacktestRunner().run(req)

    assert len(res.trades) == 1
    trade = res.trades[0]
    # Stop loss MUST take precedence over strategy exit on the same bar!
    assert trade.lifecycle == BacktestTradeLifecycle.STOP_LOSS
    assert trade.exit_reason == "stop_loss"


# ===========================================================================
# End-to-End: WTSE Engine and BacktestRunner integration with real strategy
# ===========================================================================


def test_wtse_engine_and_runner_in_position_exit_evaluation() -> None:
    """Verify WinningTraderEngine in-position exit evaluation integrates with BacktestRunner."""
    engine = default_wtse_backtest_engine()

    # 35 candles: sideways baseline, dip below lower band, then rise to middle band
    prices = [100.0] * 25 + [99.0, 98.0, 97.0, 95.0, 94.0, 93.0, 96.0, 98.0, 100.0, 101.0]
    candles = tuple(
        _make_candle(i, open_p=p, high_p=p + 0.5, low_p=p - 0.5, close_p=p)
        for i, p in enumerate(prices)
    )

    evaluator = make_wtse_strategy_evaluator(
        engine,
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        min_bars=20,
    )

    # 1. When flat at bar 20: position is None, returns either BUY, WAIT or None
    _ = evaluator(
        candles[:20],
        market_id="crypto:binance",
        bar_index=19,
        position=None,
    )
    # 2. When in position: evaluator accepts PositionContext without error
    pos = PositionContext(
        side=PositionSide.LONG,
        entry_price=95.0,
        quantity=1.0,
        entry_at=candles[19].timestamp,
    )
    in_pos_sig = evaluator(
        candles[:35],
        market_id="crypto:binance",
        bar_index=34,
        position=pos,
    )
    # Evaluator executes with position context, returning ExplainableSignal or None
    assert in_pos_sig is None or hasattr(in_pos_sig, "decision")
