"""Executive Tearsheet generator for backtest simulations."""

from __future__ import annotations

import html
from datetime import UTC, datetime

from backtesting.contracts.report import BacktestReport


def generate_backtest_tearsheet_markdown(report: BacktestReport) -> str:
    """Generate an executive Markdown tearsheet from a BacktestReport."""
    summary = report.summary
    strategy = report.strategy_config
    risk = report.risk_config
    sim = report.simulation_config

    initial_cash = sim.initial_cash
    net_pnl = summary.net_pnl
    return_pct = (net_pnl / initial_cash * 100) if initial_cash > 0 else 0.0
    win_rate_str = f"{summary.win_rate * 100:.1f}%" if summary.win_rate is not None else "n/a"
    pf_str = f"{summary.profit_factor:.2f}" if summary.profit_factor is not None else "n/a"
    dd_str = f"{summary.max_drawdown * 100:.2f}%" if summary.max_drawdown is not None else "n/a"
    avg_ret_str = f"{summary.average_return_pct:.2f}%" if summary.average_return_pct is not None else "n/a"
    avg_rr_str = f"{summary.average_risk_reward:.2f}" if summary.average_risk_reward is not None else "n/a"

    md = f"""# Executive Backtest Tearsheet: {report.symbol_id}

**Run Identifier:** `{report.run_id}`  
**Generated At:** {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S UTC')}  
**Target Market:** {report.market_id.upper()} | **Timeframe:** {report.timeframe}  
**Simulation Period:** {report.started_at.strftime('%Y-%m-%d')} to {report.completed_at.strftime('%Y-%m-%d')} ({report.candles_processed:,} candles processed)

---

## 1. Executive Performance Summary

| Metric | Result | Benchmark / Target |
|:---|:---|:---|
| **Ending Equity** | **${summary.final_equity:,.2f}** | Initial: ${initial_cash:,.2f} |
| **Gross Fill PnL** | **${summary.gross_pnl:,.2f}** | Realized fill PnL (embeds spread & slippage) |
| **Commission** | **${summary.total_commission:,.2f}** | Broker/exchange fees ({sim.commission_bps} bps) |
| **Slippage** | **${summary.total_slippage:,.2f}** | Modeled execution drag ({sim.slippage_bps} bps) |
| **Total Friction** | **${summary.total_fees:,.2f}** | Total economic friction: Commission + Slippage |
| **Unadjusted Gross PnL** | **${(summary.unadjusted_gross_pnl if summary.unadjusted_gross_pnl is not None else summary.gross_pnl + summary.total_slippage):,.2f}** | Pre-slippage gross reference |
| **Net Realized PnL** | **${net_pnl:,.2f} ({return_pct:+.2f}%)** | Net = Gross Fill PnL - Commission |
| **Total Closed Trades** | **{summary.total_trades}** | {summary.wins} Wins / {summary.losses} Losses / {summary.breakeven_trades} Breakeven |
| **Win Rate** | **{win_rate_str}** | Rejected Signals: {summary.rejected_trades} |
| **Profit Factor** | **{pf_str}** | Min Target: > 1.25 |
| **Maximum Drawdown** | **{dd_str}** | Risk Threshold: < 20.0% |
| **Average Return per Trade** | **{avg_ret_str}** | Avg Risk/Reward: {avg_rr_str} |

---

## 2. Strategy & Risk Parameters

| Parameter | Configuration Value |
|:---|:---|
| **Strategy Profile** | `{strategy.strategy_version}` |
| **Min Warmup Bars** | {strategy.min_bars_for_signal} bars |
| **Deterministic Seed** | `{strategy.seed}` |
| **Stop Loss Bound** | {risk.stop_loss_pct:.2%} |
| **Take Profit Target** | {risk.take_profit_pct:.2%} |
| **Risk Gate Required** | `{risk.require_risk_approval}` |
| **Order Quantity** | {sim.default_quantity} units |
| **Slippage Modeling** | {sim.slippage_bps} bps (Gap-down fill protected) |
| **Commission Modeling** | {sim.commission_bps} bps |

---

## 3. Trade Execution Log

| Trade ID | Direction | Entry Time | Entry Price | Exit Time | Exit Price | Return % | Net P&L | Exit Reason |
|:---|:---|:---|:---|:---|:---|:---|:---|:---|
"""
    for trade in report.trades:
        entry_t = trade.entry_at.strftime("%Y-%m-%d %H:%M") if trade.entry_at else "n/a"
        exit_t = trade.exit_at.strftime("%Y-%m-%d %H:%M") if trade.exit_at else "n/a"
        ret_pct = f"{trade.return_pct:+.2f}%" if trade.return_pct is not None else "n/a"
        net_trade_pnl = f"${trade.net_pnl:+,.2f}" if trade.net_pnl is not None else "$0.00"
        direction_str = trade.direction.value if hasattr(trade.direction, "value") else str(trade.direction)
        exit_p = f"${trade.exit_price:,.2f}" if trade.exit_price is not None else "n/a"
        md += f"| `{trade.trade_id[:8]}` | {direction_str} | {entry_t} | ${trade.entry_price:,.2f} | {exit_t} | {exit_p} | {ret_pct} | {net_trade_pnl} | {trade.exit_reason or 'CLOSED'} |\n"

    if not report.trades:
        md += "| *No closed trades executed during this backtest window.* | - | - | - | - | - | - | - | - |\n"

    md += """
---

## 4. Regulatory & Analytical Disclaimers

> [!IMPORTANT]
> **Simulated Historical Performance Notice:**  
> This tearsheet was produced by an automated deterministic backtest runner for research, strategy validation, and educational analytics only. Past simulated performance does not guarantee future live trading results. Execution assumptions include modeled slippage, commission friction, and point-in-time candle delivery, but cannot fully replicate unexpected market liquidity shortfalls, exchange disconnections, or systemic counterparty defaults. Khaldun Trade does not provide financial advice or guarantee returns.
"""
    return md


def generate_backtest_tearsheet_html(report: BacktestReport) -> str:
    """Generate a clean self-contained HTML tearsheet from a BacktestReport."""
    summary = report.summary
    strategy = report.strategy_config
    risk = report.risk_config
    sim = report.simulation_config

    initial_cash = sim.initial_cash
    net_pnl = summary.net_pnl
    return_pct = (net_pnl / initial_cash * 100) if initial_cash > 0 else 0.0
    win_rate_str = f"{summary.win_rate * 100:.1f}%" if summary.win_rate is not None else "n/a"
    pf_str = f"{summary.profit_factor:.2f}" if summary.profit_factor is not None else "n/a"
    dd_str = f"{summary.max_drawdown * 100:.2f}%" if summary.max_drawdown is not None else "n/a"
    pnl_color = "#10b981" if net_pnl >= 0 else "#ef4444"

    trades_rows = ""
    for trade in report.trades:
        entry_t = trade.entry_at.strftime("%Y-%m-%d %H:%M") if trade.entry_at else "n/a"
        exit_t = trade.exit_at.strftime("%Y-%m-%d %H:%M") if trade.exit_at else "n/a"
        ret_pct = f"{trade.return_pct:+.2f}%" if trade.return_pct is not None else "n/a"
        trade_color = "#10b981" if (trade.net_pnl or 0) >= 0 else "#ef4444"
        direction_str = trade.direction.value if hasattr(trade.direction, "value") else str(trade.direction)
        exit_p = f"${trade.exit_price:,.2f}" if trade.exit_price is not None else "n/a"
        trades_rows += f"""<tr>
            <td style="font-family: monospace;">{html.escape(trade.trade_id[:8])}</td>
            <td><strong>{html.escape(direction_str)}</strong></td>
            <td>{entry_t}</td>
            <td>${trade.entry_price:,.2f}</td>
            <td>{exit_t}</td>
            <td>{exit_p}</td>
            <td style="color: {trade_color}; font-weight: bold;">{ret_pct}</td>
            <td style="color: {trade_color}; font-weight: bold;">${(trade.net_pnl or 0):+,.2f}</td>
            <td><span style="background: #f3f4f6; padding: 2px 6px; border-radius: 4px; font-size: 11px;">{html.escape(trade.exit_reason or 'CLOSED')}</span></td>
        </tr>"""

    if not report.trades:
        trades_rows = "<tr><td colspan='9' style='text-align: center; color: #6b7280; padding: 16px;'>No closed trades executed during this window.</td></tr>"

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Executive Backtest Tearsheet — {html.escape(report.symbol_id)}</title>
<style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: #f8fafc; color: #1e293b; margin: 0; padding: 32px; }}
    .container {{ max-width: 1040px; margin: 0 auto; background: #ffffff; border-radius: 12px; box-shadow: 0 4px 16px rgba(0,0,0,0.06); padding: 36px; border: 1px solid #e2e8f0; }}
    .header {{ border-bottom: 2px solid #e2e8f0; padding-bottom: 20px; margin-bottom: 24px; }}
    .badge {{ display: inline-block; background: #e0e7ff; color: #3730a3; padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; margin-bottom: 8px; }}
    h1 {{ margin: 8px 0; font-size: 26px; color: #0f172a; }}
    .meta {{ font-size: 13px; color: #64748b; line-height: 1.6; }}
    .grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin: 24px 0; }}
    .card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; text-align: center; }}
    .card .label {{ font-size: 12px; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px; font-weight: 600; margin-bottom: 6px; }}
    .card .val {{ font-size: 22px; font-weight: 700; color: #0f172a; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 16px; font-size: 13px; }}
    th, td {{ padding: 10px 12px; text-align: left; border-bottom: 1px solid #e2e8f0; }}
    th {{ background: #f1f5f9; color: #475569; font-weight: 600; }}
    .disclaimer {{ background: #fffbeb; border: 1px solid #fef3c7; border-left: 4px solid #f59e0b; padding: 16px; border-radius: 6px; margin-top: 32px; font-size: 12px; color: #92400e; line-height: 1.5; }}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <span class="badge">Khaldun Trade Intelligence · Deterministic Simulation</span>
        <h1>Executive Backtest Tearsheet: {html.escape(report.symbol_id)}</h1>
        <div class="meta">
            <strong>Run ID:</strong> {html.escape(report.run_id)} · <strong>Market:</strong> {html.escape(report.market_id.upper())} · <strong>Timeframe:</strong> {html.escape(report.timeframe)}<br>
            <strong>Period:</strong> {report.started_at.strftime('%Y-%m-%d')} to {report.completed_at.strftime('%Y-%m-%d')} ({report.candles_processed:,} candles) · <strong>Generated:</strong> {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S UTC')}
        </div>
    </div>

    <div class="grid">
        <div class="card">
            <div class="label">Ending Equity</div>
            <div class="val">${summary.final_equity:,.2f}</div>
        </div>
        <div class="card">
            <div class="label">Net Realized P&L</div>
            <div class="val" style="color: {pnl_color};">${net_pnl:,.2f} ({return_pct:+.2f}%)</div>
        </div>
        <div class="card">
            <div class="label">Win Rate</div>
            <div class="val">{win_rate_str}</div>
        </div>
        <div class="card">
            <div class="label">Profit Factor</div>
            <div class="val">{pf_str}</div>
        </div>
        <div class="card">
            <div class="label">Total Closed Trades</div>
            <div class="val">{summary.total_trades}</div>
        </div>
        <div class="card">
            <div class="label">Max Drawdown</div>
            <div class="val" style="color: #ef4444;">{dd_str}</div>
        </div>
        <div class="card">
            <div class="label">Total Friction (Fees)</div>
            <div class="val">${summary.total_fees:,.2f}</div>
        </div>
        <div class="card">
            <div class="label">Strategy Profile</div>
            <div class="val" style="font-size: 15px; margin-top: 6px;">{html.escape(strategy.strategy_version[:20])}</div>
        </div>
    </div>

    <h2 style="font-size: 18px; margin-top: 32px; color: #0f172a;">Trade Execution History</h2>
    <table>
        <thead>
            <tr>
                <th>Trade ID</th>
                <th>Side</th>
                <th>Entry Time</th>
                <th>Entry Price</th>
                <th>Exit Time</th>
                <th>Exit Price</th>
                <th>Return %</th>
                <th>Net P&L</th>
                <th>Exit Reason</th>
            </tr>
        </thead>
        <tbody>
            {trades_rows}
        </tbody>
    </table>

    <div class="disclaimer">
        <strong>Notice:</strong> This tearsheet was produced by an automated deterministic backtest runner for research and strategy validation only. Execution assumptions include modeled slippage, commission friction, and point-in-time candle delivery. Khaldun Trade does not provide financial advice or guarantee returns.
    </div>
</div>
</body>
</html>
"""
    return html_content
