"""Unit tests for executive backtest and portfolio tearsheet generators."""

from __future__ import annotations

from datetime import UTC, datetime

from backtesting.contracts.config import BacktestConfig
from backtesting.contracts.report import BacktestReport
from backtesting.contracts.request import BacktestRequest
from backtesting.contracts.run import BacktestRunResult
from backtesting.contracts.summary import BacktestSummary
from backtesting.contracts.trade import (
    BacktestTradeLifecycle,
    BacktestTradeOutcome,
    BacktestTradeResult,
)
from backtesting.reporting.builder import build_backtest_report
from backtesting.reporting.tearsheet import (
    generate_backtest_tearsheet_html,
    generate_backtest_tearsheet_markdown,
)
from market_data.models.candle import Candle
from models.decision import DecisionState
from portfolio_sync.contracts import (
    PortfolioAuthenticationStatus,
    PortfolioHolding,
    PortfolioSyncDiagnostics,
    PortfolioSyncResult,
)
from portfolio_sync.tearsheet import (
    generate_portfolio_tearsheet_html,
    generate_portfolio_tearsheet_markdown,
)


def _build_mock_backtest_report() -> BacktestReport:
    config = BacktestConfig(
        initial_cash=10_000.0,
        default_quantity=0.1,
        slippage_bps=5.0,
        commission_bps=10.0,
        stop_loss_pct=0.03,
        take_profit_pct=0.06,
        seed="test-seed-1",
    )
    candle = Candle(
        record_id="c-001",
        dataset_id="ds-btc-1h",
        symbol_id="BTC/USDT",
        open=50000.0,
        high=51000.0,
        low=49500.0,
        close=50500.0,
        volume=100.0,
        timestamp=datetime(2026, 8, 1, 0, 0, tzinfo=UTC),
    )
    request = BacktestRequest(
        market_id="crypto",
        symbol_id="BTC/USDT",
        timeframe="1h",
        candles=(candle,),
        strategy_version="RSIMACDRule-v1",
        config=config,
    )
    summary = BacktestSummary(
        total_trades=2,
        wins=1,
        losses=1,
        breakeven_trades=0,
        rejected_trades=0,
        win_rate=0.5,
        gross_pnl=120.0,
        net_pnl=105.0,
        total_fees=15.0,
        average_return_pct=1.05,
        profit_factor=2.1,
        max_drawdown=0.045,
        average_risk_reward=2.0,
        candles_processed=500,
        final_equity=10_105.0,
    )
    trade1 = BacktestTradeResult(
        trade_id="trade-001",
        run_id="run-test-12345",
        signal_id="sig-001",
        symbol_id="BTC/USDT",
        market_id="crypto",
        timeframe="1h",
        direction=DecisionState.BUY,
        lifecycle=BacktestTradeLifecycle.TAKE_PROFIT,
        outcome=BacktestTradeOutcome.WIN,
        quantity=0.1,
        entry_price=50000.0,
        exit_price=53000.0,
        stop_price=48500.0,
        target_price=53000.0,
        entry_at=datetime(2026, 8, 1, 10, 0, tzinfo=UTC),
        exit_at=datetime(2026, 8, 1, 16, 0, tzinfo=UTC),
        entry_bar_index=10,
        exit_bar_index=16,
        gross_pnl=300.0,
        fees=10.0,
        net_pnl=290.0,
        return_pct=6.0,
        exit_reason="TAKE_PROFIT",
    )
    trade2 = BacktestTradeResult(
        trade_id="trade-002",
        run_id="run-test-12345",
        signal_id="sig-002",
        symbol_id="BTC/USDT",
        market_id="crypto",
        timeframe="1h",
        direction=DecisionState.BUY,
        lifecycle=BacktestTradeLifecycle.STOP_LOSS,
        outcome=BacktestTradeOutcome.LOSS,
        quantity=0.1,
        entry_price=53000.0,
        exit_price=51410.0,
        stop_price=51410.0,
        target_price=56180.0,
        entry_at=datetime(2026, 8, 2, 9, 0, tzinfo=UTC),
        exit_at=datetime(2026, 8, 2, 14, 0, tzinfo=UTC),
        entry_bar_index=33,
        exit_bar_index=38,
        gross_pnl=-159.0,
        fees=26.0,
        net_pnl=-185.0,
        return_pct=-3.0,
        exit_reason="STOP_LOSS",
    )
    run_result = BacktestRunResult(
        run_id="run-test-12345",
        symbol_id="BTC/USDT",
        market_id="crypto",
        timeframe="1h",
        strategy_version="RSIMACDRule-v1",
        trades=(trade1, trade2),
        summary=summary,
        started_at=datetime(2026, 8, 1, 0, 0, tzinfo=UTC),
        completed_at=datetime(2026, 8, 20, 0, 0, tzinfo=UTC),
    )
    return build_backtest_report(run_result, request=request)


def test_backtest_tearsheet_markdown_generation() -> None:
    report = _build_mock_backtest_report()
    md = generate_backtest_tearsheet_markdown(report)
    assert "# Executive Backtest Tearsheet: BTC/USDT" in md
    assert "$10,105.00" in md
    assert "$105.00" in md
    assert "50.0%" in md
    assert "2.10" in md
    assert "trade-00" in md
    assert "TAKE_PROFIT" in md
    assert "STOP_LOSS" in md
    assert "Simulated Historical Performance Notice" in md


def test_backtest_tearsheet_html_generation() -> None:
    report = _build_mock_backtest_report()
    html_out = generate_backtest_tearsheet_html(report)
    assert "<!DOCTYPE html>" in html_out
    assert "Executive Backtest Tearsheet: BTC/USDT" in html_out
    assert "$10,105.00" in html_out
    assert "trade-00" in html_out
    assert "TAKE_PROFIT" in html_out


def test_portfolio_tearsheet_markdown_and_html_generation() -> None:
    holding1 = PortfolioHolding(
        asset="BTC",
        scan_symbol="BTC/USDT",
        analysis_symbol="BTC/USDT",
        quantity=0.5,
        current_price=60_000.0,
        current_value_usdt=30_000.0,
        holding_type="Spot",
        is_stable_balance=False,
    )
    holding2 = PortfolioHolding(
        asset="USDT",
        scan_symbol="USDT/USDT",
        analysis_symbol="USDT/USDT",
        quantity=5_000.0,
        current_price=1.0,
        current_value_usdt=5_000.0,
        holding_type="Spot",
        is_stable_balance=True,
    )
    diagnostics = PortfolioSyncDiagnostics(
        binance_connected=True,
        authentication_status=PortfolioAuthenticationStatus.SUCCESS,
        non_zero_balance_count=5,
        mapped_asset_count=5,
        valid_market_count=4,
        successfully_valued_count=3,
        above_threshold_count=2,
        final_holding_count=2,
    )
    sync_result = PortfolioSyncResult(
        holdings=(holding1, holding2),
        warnings=(),
        diagnostics=diagnostics,
    )

    md = generate_portfolio_tearsheet_markdown(sync_result)
    assert "# Executive Portfolio Audit Tearsheet: Binance Spot" in md
    assert "$35,000.00" in md
    assert "$5,000.00" in md
    assert "$30,000.00" in md
    assert "CONNECTED" in md
    assert "Safety and Access Guarantees" in md

    html_out = generate_portfolio_tearsheet_html(sync_result)
    assert "<!DOCTYPE html>" in html_out
    assert "Executive Portfolio Tearsheet: Binance Spot" in html_out
    assert "$35,000.00" in html_out
    assert "BTC" in html_out
    assert "USDT" in html_out
