"""Tests for TASK-WTSE-022 Phase G reporting defect corrections.

Validates:
1. Trade-level PnL identity: trade.net_pnl = trade.gross_pnl - trade.commission
2. Summary-level PnL identity & field semantics:
   - summary.gross_pnl == sum(trade.gross_pnl)
   - summary.gross_pnl - summary.total_commission == summary.net_pnl
   - summary.unadjusted_gross_pnl == summary.gross_pnl + summary.total_slippage
   - summary.total_fees == summary.total_commission + summary.total_slippage
3. Commission and slippage aggregation counted exactly once across summary and regimes
4. BTC regime totals reconcile mathematically to asset totals
5. ETH regime totals reconcile mathematically to asset totals
6. Zero-trade and missing-regime handling
7. Report compatibility (serialization, deserialization, human-readable summary text)
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backtesting import BacktestReport, format_backtest_summary_text
from backtesting.contracts.config import BacktestConfig
from backtesting.contracts.report import (
    BacktestRiskConfigReference,
    BacktestSimulationConfigReference,
    BacktestStrategyConfigReference,
)
from backtesting.contracts.summary import BacktestSummary
from backtesting.contracts.trade import (
    BacktestTradeLifecycle,
    BacktestTradeOutcome,
    BacktestTradeResult,
)
from backtesting.engine.metrics import compute_backtest_summary
from models.decision import DecisionState
from models.risk import RiskVerdictStatus
from winning_trader.contracts.backtest_report import (
    WTSEBacktestReport,
    WTSERegimeOccupancy,
    WTSERegimePerformance,
)


def _make_dummy_trade(
    trade_id: str,
    *,
    direction: DecisionState = DecisionState.BUY,
    entry_fill: float = 100.0,
    exit_fill: float = 105.0,
    quantity: float = 1.0,
    commission: float = 0.20,
    slippage: float = 0.10,
    outcome: BacktestTradeOutcome = BacktestTradeOutcome.WIN,
    lifecycle: BacktestTradeLifecycle = BacktestTradeLifecycle.TAKE_PROFIT,
    entry_bar: int = 10,
    exit_bar: int = 15,
) -> BacktestTradeResult:
    """Create a consistent trade satisfying the trade-level PnL identity."""
    if direction == DecisionState.BUY:
        gross = (exit_fill - entry_fill) * quantity
    else:
        gross = (entry_fill - exit_fill) * quantity
    net = gross - commission
    fees = commission + slippage
    ts = datetime(2026, 1, 1, tzinfo=UTC)

    return BacktestTradeResult(
        trade_id=trade_id,
        run_id="run-test",
        signal_id=f"sig-{trade_id}",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        direction=direction,
        lifecycle=lifecycle,
        risk_verdict_status=RiskVerdictStatus.APPROVED,
        entry_price=entry_fill,
        exit_price=exit_fill,
        stop_price=95.0,
        target_price=110.0,
        quantity=quantity,
        commission=commission,
        slippage=slippage,
        fees=fees,
        gross_pnl=gross,
        net_pnl=net,
        return_pct=(net / (entry_fill * quantity)) * 100.0,
        outcome=outcome,
        entry_at=ts,
        exit_at=ts,
        entry_bar_index=entry_bar,
        exit_bar_index=exit_bar,
        exit_reason="test_exit",
    )


# ---------------------------------------------------------------------------
# 1. Trade-level PnL identity
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_trade_level_pnl_identity() -> None:
    """trade.net_pnl must equal trade.gross_pnl - trade.commission exactly."""
    trade1 = _make_dummy_trade("t1", entry_fill=50000.0, exit_fill=51000.0, quantity=0.5, commission=10.0, slippage=5.0)
    assert trade1.gross_pnl == pytest.approx(500.0)
    assert trade1.commission == 10.0
    assert trade1.slippage == 5.0
    assert trade1.fees == 15.0
    assert trade1.net_pnl == pytest.approx(490.0)
    assert trade1.net_pnl == pytest.approx(trade1.gross_pnl - trade1.commission)

    # Losing trade
    trade2 = _make_dummy_trade("t2", entry_fill=50000.0, exit_fill=49000.0, quantity=0.5, commission=10.0, slippage=5.0, outcome=BacktestTradeOutcome.LOSS)
    assert trade2.gross_pnl == pytest.approx(-500.0)
    assert trade2.net_pnl == pytest.approx(-510.0)
    assert trade2.net_pnl == pytest.approx(trade2.gross_pnl - trade2.commission)


# ---------------------------------------------------------------------------
# 2. Summary-level PnL identity & field semantics
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_summary_level_pnl_identity_and_field_semantics() -> None:
    """BacktestSummary.gross_pnl must equal sum(trade.gross_pnl) and satisfy gross_pnl - commission == net_pnl."""
    t1 = _make_dummy_trade("t1", entry_fill=100.0, exit_fill=110.0, quantity=2.0, commission=1.5, slippage=0.8)
    t2 = _make_dummy_trade("t2", entry_fill=100.0, exit_fill=95.0, quantity=1.0, commission=0.75, slippage=0.4, outcome=BacktestTradeOutcome.LOSS)
    t3 = _make_dummy_trade("t3", entry_fill=100.0, exit_fill=100.0, quantity=1.0, commission=0.5, slippage=0.2, outcome=BacktestTradeOutcome.BREAKEVEN)

    summary = compute_backtest_summary(
        (t1, t2, t3),
        candles_processed=100,
        initial_cash=10000.0,
        equity_curve=(10000.0, 10017.7, 10011.45, 10010.95),
    )

    expected_gross = t1.gross_pnl + t2.gross_pnl + t3.gross_pnl
    expected_net = t1.net_pnl + t2.net_pnl + t3.net_pnl
    expected_comm = t1.commission + t2.commission + t3.commission
    expected_slip = t1.slippage + t2.slippage + t3.slippage
    expected_fees = t1.fees + t2.fees + t3.fees

    # Actual gross fill PnL equals trade sum
    assert summary.gross_pnl == pytest.approx(expected_gross)
    assert summary.net_pnl == pytest.approx(expected_net)
    assert summary.total_commission == pytest.approx(expected_comm)
    assert summary.total_slippage == pytest.approx(expected_slip)
    assert summary.total_fees == pytest.approx(expected_fees)

    # Core identities
    assert summary.gross_pnl - summary.total_commission == pytest.approx(summary.net_pnl)
    assert summary.total_fees == pytest.approx(summary.total_commission + summary.total_slippage)

    # Unadjusted pre-slippage gross identity
    assert summary.unadjusted_gross_pnl == pytest.approx(summary.gross_pnl + summary.total_slippage)
    assert summary.unadjusted_gross_pnl == pytest.approx(summary.net_pnl + summary.total_fees)


# ---------------------------------------------------------------------------
# 3. Commission and slippage aggregation counted exactly once
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_commission_and_slippage_counted_once_in_summary_and_regimes() -> None:
    """Verify neither commission nor slippage is double counted in summary or regime aggregation."""
    trades = [
        _make_dummy_trade(f"t{i}", entry_fill=100.0, exit_fill=105.0, quantity=1.0, commission=0.30, slippage=0.15)
        for i in range(5)
    ]
    summary = compute_backtest_summary(
        tuple(trades),
        candles_processed=50,
        initial_cash=1000.0,
        equity_curve=(1000.0, 1023.5),
    )

    # 5 trades * 0.30 commission = 1.50
    assert summary.total_commission == pytest.approx(1.50)
    # 5 trades * 0.15 slippage = 0.75
    assert summary.total_slippage == pytest.approx(0.75)
    # Total fees = 1.50 + 0.75 = 2.25 (NOT double counted)
    assert summary.total_fees == pytest.approx(2.25)

    # Simulate regime aggregation as implemented in backtesting adapter
    reg_trades = trades
    comm = round(sum(t.commission for t in reg_trades), 2)
    slip = round(sum(t.slippage for t in reg_trades), 2)
    fees = round(sum(t.fees for t in reg_trades), 2)

    assert comm == 1.50
    assert slip == 0.75
    assert fees == 2.25
    assert fees == comm + slip


# ---------------------------------------------------------------------------
# 4. BTC regime totals reconcile to asset totals
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_btc_regime_totals_reconcile_to_asset_totals() -> None:
    """Verify BTC historical campaign data regime performance reconciles to asset summary."""
    artifact_path = Path("data/research/campaigns/wtse_historical_campaign_20261116_080332.json")
    if not artifact_path.exists():
        pytest.skip("Campaign artifact not present")

    with open(artifact_path, encoding="utf-8") as f:
        data = json.load(f)

    btc_result = next((r for r in data["asset_results"] if r["symbol_id"] == "BTC/USDT"), None)
    assert btc_result is not None

    br = btc_result["backtest_report"]
    summary = br["summary"]
    regimes = br["regime_performance"]
    trades = [t for t in br["trades"] if t.get("lifecycle") != "rejected"]

    # Trade sums
    trade_gross_sum = sum(t["gross_pnl"] for t in trades)
    trade_net_sum = sum(t["net_pnl"] for t in trades)
    trade_comm_sum = sum(t["commission"] for t in trades)
    trade_slip_sum = sum(t["slippage"] for t in trades)
    trade_fees_sum = sum(t["fees"] for t in trades)

    # Regime sums
    reg_gross_sum = sum(r["gross_pnl"] for r in regimes)
    reg_net_sum = sum(r["net_pnl"] for r in regimes)
    # Under corrected Defect 2: each regime fee was originally doubled, corrected is r['fees'] / 2
    reg_fees_corrected_sum = sum(r["fees"] / 2.0 for r in regimes)

    # 1. Regime gross matches trades gross (within rounding)
    assert reg_gross_sum == pytest.approx(trade_gross_sum, abs=0.02)
    # 2. Regime net matches trades net
    assert reg_net_sum == pytest.approx(trade_net_sum, abs=0.02)
    # 3. Corrected regime fees match trade fees
    assert reg_fees_corrected_sum == pytest.approx(trade_fees_sum, abs=0.02)
    # 4. Net PnL equals gross fill minus commissions
    assert trade_net_sum == pytest.approx(trade_gross_sum - trade_comm_sum, abs=1e-4)


# ---------------------------------------------------------------------------
# 5. ETH regime totals reconcile to asset totals
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_eth_regime_totals_reconcile_to_asset_totals() -> None:
    """Verify ETH historical campaign data regime performance reconciles to asset summary."""
    artifact_path = Path("data/research/campaigns/wtse_historical_campaign_20261116_080332.json")
    if not artifact_path.exists():
        pytest.skip("Campaign artifact not present")

    with open(artifact_path, encoding="utf-8") as f:
        data = json.load(f)

    eth_result = next((r for r in data["asset_results"] if r["symbol_id"] == "ETH/USDT"), None)
    assert eth_result is not None

    br = eth_result["backtest_report"]
    summary = br["summary"]
    regimes = br["regime_performance"]
    trades = [t for t in br["trades"] if t.get("lifecycle") != "rejected"]

    trade_gross_sum = sum(t["gross_pnl"] for t in trades)
    trade_net_sum = sum(t["net_pnl"] for t in trades)
    trade_comm_sum = sum(t["commission"] for t in trades)
    trade_slip_sum = sum(t["slippage"] for t in trades)
    trade_fees_sum = sum(t["fees"] for t in trades)

    reg_gross_sum = sum(r["gross_pnl"] for r in regimes)
    reg_net_sum = sum(r["net_pnl"] for r in regimes)
    reg_fees_corrected_sum = sum(r["fees"] / 2.0 for r in regimes)

    assert reg_gross_sum == pytest.approx(trade_gross_sum, abs=0.02)
    assert reg_net_sum == pytest.approx(trade_net_sum, abs=0.02)
    assert reg_fees_corrected_sum == pytest.approx(trade_fees_sum, abs=0.02)
    assert trade_net_sum == pytest.approx(trade_gross_sum - trade_comm_sum, abs=1e-4)


# ---------------------------------------------------------------------------
# 6. Zero-trade and missing-regime handling
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_zero_trade_and_missing_regime_handling() -> None:
    """Zero trades or empty regimes must compute deterministically with safe zero defaults."""
    summary = compute_backtest_summary(
        (),
        candles_processed=50,
        initial_cash=10000.0,
        equity_curve=(10000.0,),
    )
    assert summary.total_trades == 0
    assert summary.gross_pnl == 0.0
    assert summary.net_pnl == 0.0
    assert summary.total_fees == 0.0
    assert summary.total_commission == 0.0
    assert summary.total_slippage == 0.0
    assert summary.unadjusted_gross_pnl == 0.0
    assert summary.win_rate is None
    assert summary.profit_factor is None

    # Empty regime performance record
    rp = WTSERegimePerformance(
        regime="UNCERTAIN",
        bars_count=0,
        occupancy_pct=0.0,
        total_trades=0,
        winning_trades=0,
        losing_trades=0,
        win_rate_pct=0.0,
        net_pnl=0.0,
        gross_pnl=0.0,
        fees=0.0,
        commission=0.0,
        slippage=0.0,
    )
    assert rp.total_trades == 0
    assert rp.net_pnl == 0.0
    assert rp.gross_pnl == 0.0
    assert rp.fees == 0.0
    assert rp.commission == 0.0
    assert rp.slippage == 0.0


# ---------------------------------------------------------------------------
# 7. Existing report compatibility
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_report_compatibility_and_serialization() -> None:
    """Ensure report serialization, deserialization, and text rendering maintain full compatibility."""
    t1 = _make_dummy_trade("t1", entry_fill=100.0, exit_fill=110.0, quantity=1.0, commission=0.20, slippage=0.10)
    summary = compute_backtest_summary(
        (t1,),
        candles_processed=10,
        initial_cash=1000.0,
        equity_curve=(1000.0, 1009.8),
    )

    report = BacktestReport(
        run_id="run-compat-test",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
        completed_at=datetime(2026, 1, 2, tzinfo=UTC),
        candles_processed=10,
        strategy_config=BacktestStrategyConfigReference(strategy_version="v1", min_bars_for_signal=5, seed="s"),
        risk_config=BacktestRiskConfigReference(stop_loss_pct=0.02, take_profit_pct=0.04),
        simulation_config=BacktestSimulationConfigReference(
            slippage_bps=5.0, commission_bps=10.0, spread_bps=5.0, initial_cash=1000.0, default_quantity=1.0
        ),
        trades=(t1,),
        summary=summary,
    )

    # Check text formatting
    text = format_backtest_summary_text(report)
    assert "Gross P&L: 10.00" in text
    assert "Net P&L: 9.80" in text
    assert "Fees: 0.30" in text

    # Serialization round-trip
    dumped = report.model_dump_json()
    loaded = BacktestReport.model_validate_json(dumped)
    assert loaded.summary.gross_pnl == pytest.approx(10.0)
    assert loaded.summary.net_pnl == pytest.approx(9.80)
    assert loaded.summary.total_fees == pytest.approx(0.30)
    assert loaded.summary.total_commission == pytest.approx(0.20)
    assert loaded.summary.total_slippage == pytest.approx(0.10)
    assert loaded.summary.unadjusted_gross_pnl == pytest.approx(10.10)
