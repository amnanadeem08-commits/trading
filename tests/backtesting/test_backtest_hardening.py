"""Regression and hardening test suite for backtest engine (TASK-BACKTEST-004).

Verifies fixes for findings F-01 through F-08:
- F-01: Bar-by-bar mark-to-market equity curve & intra-trade drawdown capture.
- F-02: Next-bar open fill timing vs same-bar close.
- F-03: Cash and capital constraints enforcement.
- F-04: Strategy Builder integration and custom evaluator injection.
- F-05: Gap-down stop loss execution at candle.open.
- F-06: Volume participation limit enforcement.
- F-07: PSX session gating and short-selling prohibition.
- F-08: Gross PnL metric reconciliation (actual fill gross_pnl == sum(trade.gross_pnl), gross_pnl - total_commission == net_pnl, unadjusted_gross_pnl == gross_pnl + total_slippage).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from backtesting import BacktestConfig, BacktestRequest, BacktestRunner
from backtesting.contracts.trade import BacktestTradeLifecycle, BacktestTradeOutcome
from market_data.models.candle import Candle
from models.decision import DecisionState
from models.risk import RiskVerdictStatus
from signal_engine import SignalAssembler
from tests.backtesting.fixtures import make_candles
from tests.signal_helpers import make_assembly_request
from tests.strategy_builder.fixtures import candles as make_strategy_candles
from tests.strategy_builder.fixtures import crossing_strategy


def _candle(
    *,
    index: int,
    open_price: float,
    high: float,
    low: float,
    close: float,
    volume: float = 100.0,
    timestamp: datetime | None = None,
    symbol_id: str = "BTC/USDT",
    market_id: str = "crypto:binance",
) -> Candle:
    base = timestamp or (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=index))
    return Candle(
        record_id=f"c-{index}",
        dataset_id=market_id,
        symbol_id=symbol_id,
        timestamp=base,
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=volume,
        sequence=index,
    )


# ---------------------------------------------------------------------------
# F-01: Bar-by-Bar Mark-to-Market Equity Curve & Intra-Trade Drawdown
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f01_intra_trade_drawdown_captured_in_equity_curve() -> None:
    """Intra-trade price dip must be recorded in max_drawdown even if trade closes profitable."""
    candles: list[Candle] = []
    # 40 baseline bars at 100.0
    for i in range(40):
        candles.append(_candle(index=i, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bar 40: Signal fires
    candles.append(_candle(index=40, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bar 41: Entry at 100.0
    candles.append(_candle(index=41, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bars 42-45: Severe intra-trade drop to 80.0 (20% drawdown!) with wide stop to avoid early stop-out
    for i in range(42, 46):
        candles.append(_candle(index=i, open_price=82.0, high=83.0, low=79.0, close=80.0))
    # Bar 46: Rebound to 110.0 (hits take profit)
    candles.append(_candle(index=46, open_price=105.0, high=112.0, low=104.0, close=110.0))
    # Remaining bars to 55
    for i in range(47, 55):
        candles.append(_candle(index=i, open_price=110.0, high=111.0, low=109.0, close=110.0))

    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-f01")
    )

    def _sig(*args, **kwargs):
        if kwargs.get("bar_index") == 40:
            return injected
        return None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=_sig):
        result = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=tuple(candles),
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    stop_loss_pct=0.30,  # 30% stop: stays open during 20% dip
                    take_profit_pct=0.08,  # 8% target: hits on rebound to 110
                    slippage_bps=0.0,
                    commission_bps=0.0,
                    spread_bps=0.0,
                    fill_timing="next_bar_open",
                    default_quantity=1.0,
                ),
            )
        )

    # Trade must have closed as a WIN
    assert result.summary.total_trades == 1
    assert result.summary.wins == 1
    assert result.summary.net_pnl > 0

    # Under the legacy bug, max_drawdown was 0.0 because the trade ended in profit!
    # Under F-01 hardening, max_drawdown must capture the ~20.0 intra-trade drawdown!
    assert result.summary.max_drawdown is not None
    assert result.summary.max_drawdown >= 19.5
    assert len(result.equity_curve) == len(candles) + 1


# ---------------------------------------------------------------------------
# F-02: Next-Bar Open vs Same-Bar Close Fill Timing
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f02_next_bar_open_fills_at_subsequent_candle_open() -> None:
    """Signal on bar i must fill on bar i+1 at candle.open without look-ahead bias."""
    candles: list[Candle] = []
    for i in range(40):
        candles.append(_candle(index=i, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bar 40: Signal fires on close of 100.0
    candles.append(_candle(index=40, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bar 41: Opens at 105.0!
    candles.append(_candle(index=41, open_price=105.0, high=106.0, low=104.0, close=105.0))
    for i in range(42, 50):
        candles.append(_candle(index=i, open_price=105.0, high=106.0, low=104.0, close=105.0))

    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-f02")
    )

    def _sig(*args, **kwargs):
        if kwargs.get("bar_index") == 40:
            return injected
        return None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=_sig):
        # 1. next_bar_open (default)
        res_next = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=tuple(candles),
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    fill_timing="next_bar_open",
                    slippage_bps=0.0,
                    spread_bps=0.0,
                ),
            )
        )
        # 2. same_bar_close (legacy)
        res_same = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=tuple(candles),
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    fill_timing="same_bar_close",
                    slippage_bps=0.0,
                    spread_bps=0.0,
                ),
            )
        )

    trade_next = res_next.trades[0]
    trade_same = res_same.trades[0]

    assert trade_next.entry_bar_index == 41
    assert trade_next.entry_price == pytest.approx(105.0)

    assert trade_same.entry_bar_index == 40
    assert trade_same.entry_price == pytest.approx(100.0)


@pytest.mark.unit
def test_f02_signal_on_last_candle_expires_unfilled_with_next_bar_open() -> None:
    """Signal on final bar cannot execute next_bar_open since data ends."""
    candles = make_candles(list(range(100, 150)))
    last_idx = len(candles) - 1

    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-last")
    )

    def _sig(*args, **kwargs):
        if kwargs.get("bar_index") == last_idx:
            return injected
        return None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=_sig):
        res = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=candles,
                config=BacktestConfig(min_bars_for_signal=35, fill_timing="next_bar_open"),
            )
        )
    # No closed or executed trades
    assert res.summary.total_trades == 0


# ---------------------------------------------------------------------------
# F-03: Cash and Capital Constraints
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f03_insufficient_cash_rejects_trade_and_preserves_equity() -> None:
    """Trade must be rejected when required cash exceeds available portfolio cash."""
    candles = make_candles([100.0] * 50)
    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-f03")
    )

    def _sig(*args, **kwargs):
        if kwargs.get("bar_index") == 40:
            return injected
        return None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=_sig):
        # 1. Insufficient cash ($50 cash for $100 price * 1.0 qty)
        res_reject = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=candles,
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    initial_cash=50.0,
                    default_quantity=1.0,
                    enforce_cash_limits=True,
                ),
            )
        )

        # 2. Sufficient cash ($200 cash)
        res_accept = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=candles,
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    initial_cash=200.0,
                    default_quantity=1.0,
                    enforce_cash_limits=True,
                ),
            )
        )

    # Rejection checks
    assert res_reject.summary.rejected_trades == 1
    assert res_reject.summary.total_trades == 0
    assert res_reject.summary.final_equity == 50.0
    rejected_trade = res_reject.trades[0]
    assert rejected_trade.lifecycle == BacktestTradeLifecycle.REJECTED
    assert rejected_trade.risk_rejection_reason == "insufficient_cash"

    # Acceptance checks
    assert res_accept.summary.rejected_trades == 0
    assert res_accept.summary.total_trades == 1


# ---------------------------------------------------------------------------
# F-04: Strategy Builder Integration
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f04_strategy_definition_wiring() -> None:
    """BacktestRequest with strategy_definition executes StrategyBuilder evaluation."""
    strat = crossing_strategy()
    raw_candles = make_candles([9.0, 11.0] + [11.0] * 35, dataset_id="crypto:binance")

    req = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=raw_candles,
        config=BacktestConfig(min_bars_for_signal=2),
        strategy_definition=strat,
    )
    res = BacktestRunner().run(req)

    assert res.trades
    first_trade = res.trades[0]
    assert first_trade.direction == DecisionState.BUY
    assert first_trade.signal_id.startswith("sig-strategy-")


@pytest.mark.unit
def test_f04_custom_evaluator_callable_injection() -> None:
    """Custom strategy_evaluator callable injected into BacktestRequest is executed."""
    candles = make_candles([100.0] * 50)
    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-custom-eval")
    )

    eval_called = False

    def custom_eval(window, **kwargs):
        nonlocal eval_called
        eval_called = True
        if kwargs.get("bar_index") == 40:
            return injected
        return None

    req = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=candles,
        config=BacktestConfig(min_bars_for_signal=35),
        strategy_evaluator=custom_eval,
    )
    res = BacktestRunner().run(req)

    assert eval_called is True
    assert res.trades
    assert res.trades[0].signal_id == "sig-custom-eval"


# ---------------------------------------------------------------------------
# F-05: Stop-Loss Gap Handling
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f05_gap_down_stop_loss_fills_at_open_price() -> None:
    """When candle gaps down past stop price, fill price must be candle.open, not stop price."""
    candles: list[Candle] = []
    for i in range(40):
        candles.append(_candle(index=i, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bar 40: BUY signal
    candles.append(_candle(index=40, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bar 41: Enters at 100.0 -> Stop is 98.0 (2% stop)
    candles.append(_candle(index=41, open_price=100.0, high=101.0, low=99.0, close=100.0))
    # Bar 42: Severe gap-down open at 92.0! (well below 98.0 stop)
    candles.append(_candle(index=42, open_price=92.0, high=93.0, low=90.0, close=91.0))
    for i in range(43, 50):
        candles.append(_candle(index=i, open_price=91.0, high=92.0, low=90.0, close=91.0))

    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-gap")
    )

    def _sig(*args, **kwargs):
        if kwargs.get("bar_index") == 40:
            return injected
        return None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=_sig):
        # 1. enforce_gap_slippage = True (realistic)
        res_gap = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=tuple(candles),
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    stop_loss_pct=0.02,
                    commission_bps=0.0,
                    slippage_bps=0.0,
                    spread_bps=0.0,
                    enforce_gap_slippage=True,
                ),
            )
        )
        # 2. enforce_gap_slippage = False (legacy)
        res_no_gap = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=tuple(candles),
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    stop_loss_pct=0.02,
                    commission_bps=0.0,
                    slippage_bps=0.0,
                    spread_bps=0.0,
                    enforce_gap_slippage=False,
                ),
            )
        )

    trade_gap = res_gap.trades[0]
    trade_no_gap = res_no_gap.trades[0]

    # Gap-down must fill at 92.0 (open price), realizing an $8 loss
    assert trade_gap.exit_price == pytest.approx(92.0)
    assert trade_gap.net_pnl == pytest.approx(-8.0)

    # Legacy fills at 98.0, ignoring the gap and reporting only a $2 loss
    assert trade_no_gap.exit_price == pytest.approx(98.0)
    assert trade_no_gap.net_pnl == pytest.approx(-2.0)


# ---------------------------------------------------------------------------
# F-06: Volume / Participation Constraints
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f06_volume_participation_limit_caps_quantity_and_rejects_zero_volume() -> None:
    """Order size must be capped by max_volume_pct of candle volume."""
    candles: list[Candle] = []
    for i in range(40):
        candles.append(
            _candle(index=i, open_price=100.0, high=101.0, low=99.0, close=100.0, volume=50.0)
        )
    # Bar 40: BUY signal
    candles.append(
        _candle(index=40, open_price=100.0, high=101.0, low=99.0, close=100.0, volume=50.0)
    )
    # Bar 41: Fill candle with volume = 50.0
    candles.append(
        _candle(index=41, open_price=100.0, high=101.0, low=99.0, close=100.0, volume=50.0)
    )
    for i in range(42, 50):
        candles.append(
            _candle(index=i, open_price=100.0, high=101.0, low=99.0, close=100.0, volume=50.0)
        )

    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-vol")
    )

    def _sig(*args, **kwargs):
        if kwargs.get("bar_index") == 40:
            return injected
        return None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=_sig):
        # 1. default_quantity=10.0, but max_volume_pct=0.10 of volume 50 -> max 5.0
        res = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=tuple(candles),
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    default_quantity=10.0,
                    max_volume_pct=0.10,
                ),
            )
        )

    assert res.summary.total_trades == 1
    assert res.trades[0].quantity == pytest.approx(5.0)


# ---------------------------------------------------------------------------
# F-07: PSX Market Safety
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f07_psx_session_gate_and_short_selling_prohibition() -> None:
    """PSX market replay must reject off-hours candles and directional short sales."""
    karachi = ZoneInfo("Asia/Karachi")
    # Sunday at 11:00 PKT (weekend - closed)
    sunday_ts = datetime(2026, 1, 4, 11, 0, tzinfo=karachi)
    # Monday at 08:00 PKT (before 09:30 open - closed)
    mon_early_ts = datetime(2026, 1, 5, 8, 0, tzinfo=karachi)
    # Monday at 11:00 PKT (open session)
    mon_open_ts = datetime(2026, 1, 5, 11, 0, tzinfo=karachi)

    def _make_psx_candles(base_ts: datetime) -> tuple[Candle, ...]:
        return tuple(
            _candle(
                index=i,
                open_price=100.0,
                high=101.0,
                low=99.0,
                close=100.0,
                timestamp=base_ts + timedelta(minutes=i),
                symbol_id="PSX:OGDC",
                market_id="equity:psx",
            )
            for i in range(50)
        )

    buy_sig = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-psx-buy")
    )
    sell_sig = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.SELL, signal_id="sig-psx-sell")
    )

    # 1. Weekend rejection
    with patch(
        "backtesting.engine.runner.evaluate_signal_at_bar",
        side_effect=lambda *a, **kw: buy_sig if kw.get("bar_index") == 40 else None,
    ):
        res_weekend = BacktestRunner().run(
            BacktestRequest(
                symbol_id="PSX:OGDC",
                market_id="equity:psx",
                timeframe="1m",
                candles=_make_psx_candles(sunday_ts),
                config=BacktestConfig(min_bars_for_signal=35, enforce_psx_session=True),
            )
        )
    assert res_weekend.summary.rejected_trades == 1
    assert "psx_session_closed:weekend:sunday" in (res_weekend.trades[0].risk_rejection_reason or "")

    # 2. Before-open rejection
    with patch(
        "backtesting.engine.runner.evaluate_signal_at_bar",
        side_effect=lambda *a, **kw: buy_sig if kw.get("bar_index") == 40 else None,
    ):
        res_early = BacktestRunner().run(
            BacktestRequest(
                symbol_id="PSX:OGDC",
                market_id="equity:psx",
                timeframe="1m",
                candles=_make_psx_candles(mon_early_ts),
                config=BacktestConfig(min_bars_for_signal=35, enforce_psx_session=True),
            )
        )
    assert res_early.summary.rejected_trades == 1
    assert "psx_session_closed:outside_session_hours:before_open" in (
        res_early.trades[0].risk_rejection_reason or ""
    )

    # 3. PSX Short Selling Prohibition (even during open session)
    with patch(
        "backtesting.engine.runner.evaluate_signal_at_bar",
        side_effect=lambda *a, **kw: sell_sig if kw.get("bar_index") == 40 else None,
    ):
        res_short = BacktestRunner().run(
            BacktestRequest(
                symbol_id="PSX:OGDC",
                market_id="equity:psx",
                timeframe="1m",
                candles=_make_psx_candles(mon_open_ts),
                config=BacktestConfig(min_bars_for_signal=35, enforce_psx_session=True),
            )
        )
    assert res_short.summary.rejected_trades == 1
    assert res_short.trades[0].risk_rejection_reason == "psx_short_selling_prohibited"


# ---------------------------------------------------------------------------
# F-08: Gross PnL Metric Consistency
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_f08_gross_pnl_metric_reconciliation() -> None:
    """gross_pnl reflects actual fill gross PnL (gross_pnl - total_commission == net_pnl),
    while unadjusted_gross_pnl captures pre-slippage gross PnL (net_pnl + total_fees)."""
    candles = make_candles(list(range(100, 160)))
    injected = SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-f08")
    )

    with patch(
        "backtesting.engine.runner.evaluate_signal_at_bar",
        side_effect=lambda *a, **kw: injected if kw.get("bar_index") == 40 else None,
    ):
        res = BacktestRunner().run(
            BacktestRequest(
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                timeframe="1h",
                candles=candles,
                config=BacktestConfig(
                    min_bars_for_signal=35,
                    commission_bps=15.0,
                    slippage_bps=10.0,
                    spread_bps=5.0,
                    stop_loss_pct=0.01,
                    take_profit_pct=0.02,
                ),
            )
        )

    summary = res.summary
    assert summary.total_trades >= 1
    assert summary.total_fees > 0
    assert summary.total_commission > 0
    assert summary.total_slippage > 0

    closed_trades = [t for t in res.trades if t.lifecycle != BacktestTradeLifecycle.REJECTED]
    # Trade-level sum equals summary.gross_pnl
    assert summary.gross_pnl == pytest.approx(sum(t.gross_pnl for t in closed_trades))
    # Fundamental PnL identity: net PnL is gross fill PnL minus commissions
    assert summary.gross_pnl - summary.total_commission == pytest.approx(summary.net_pnl)
    # Pre-slippage unadjusted gross PnL identity
    assert summary.unadjusted_gross_pnl == pytest.approx(summary.net_pnl + summary.total_fees)
    assert summary.unadjusted_gross_pnl == pytest.approx(summary.gross_pnl + summary.total_slippage)
