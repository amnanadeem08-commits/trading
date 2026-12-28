"""Executive Portfolio Audit Tearsheet generator for read-only Binance Spot holdings."""

from __future__ import annotations

import html
from datetime import UTC, datetime
from typing import Sequence

from portfolio_sync.contracts import PortfolioHolding, PortfolioSyncDiagnostics, PortfolioSyncResult


def generate_portfolio_tearsheet_markdown(
    result: PortfolioSyncResult,
    diagnostics: PortfolioSyncDiagnostics | None = None,
) -> str:
    """Generate an executive Markdown tearsheet for Binance Spot portfolio holdings."""
    diag = diagnostics or result.diagnostics
    holdings = result.holdings
    total_val = sum(h.current_value_usdt for h in holdings)
    stable_val = sum(h.current_value_usdt for h in holdings if h.is_stable_balance)
    volatile_val = total_val - stable_val

    auth_status = diag.authentication_status.value
    conn_str = "CONNECTED" if diag.binance_connected else "DISCONNECTED"

    md = f"""# Executive Portfolio Audit Tearsheet: Binance Spot

**Audit Identifier:** `PORTFOLIO-AUDIT-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}`  
**Generated At:** {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S UTC')}  
**Gateway Mode:** Read-Only (`LIVE_TRADING_ENABLED=False`)  
**Connection Status:** **{conn_str}** | **Authentication:** `{auth_status}`

---

## 1. Portfolio Net Worth & Asset Distribution

| Metric | Valuation (USDT) | Weight % | Notes |
|:---|:---|:---|:---|
| **Total Portfolio Valuation** | **${total_val:,.2f}** | **100.0%** | Valued Spot & Earn holdings |
| **Stable Cash Reserves (USDT/USDC/FDUSD)** | **${stable_val:,.2f}** | **{(stable_val/total_val*100) if total_val > 0 else 0.0:.1f}%** | Liquid quote / capital reserve |
| **Volatile Risk Assets** | **${volatile_val:,.2f}** | **{(volatile_val/total_val*100) if total_val > 0 else 0.0:.1f}%** | Crypto equity exposure |
| **Active Valued Holdings Count** | **{len(holdings)}** | - | Above minimum valuation threshold |

---

## 2. Valued Asset Inventory

| Asset | Type | Quantity | Unit Price | Value (USDT) | Weight % |
|:---|:---|:---|:---|:---|:---|
"""
    for h in holdings:
        weight = (h.current_value_usdt / total_val * 100) if total_val > 0 else 0.0
        md += f"| **{h.asset}** | {h.holding_type} | {h.quantity:,.4f} | ${h.current_price:,.2f} | ${h.current_value_usdt:,.2f} | {weight:.1f}% |\n"

    if not holdings:
        md += "| *No holdings valued above the minimum threshold ($1.00 USDT).* | - | - | - | - | - |\n"

    md += f"""
---

## 3. Read-Only Gateway Diagnostics

| Diagnostic Metric | Count / State | Description |
|:---|:---|:---|
| **Non-Zero Balances Returned** | {diag.non_zero_balance_count} | Total asset balances returned by exchange |
| **Mapped Assets** | {diag.mapped_asset_count} | Assets mapped to canonical quote pairs (including LD* Earn) |
| **Active Trading Markets** | {diag.valid_market_count} | Pairs with active trading status on Binance Spot |
| **Successfully Valued** | {diag.successfully_valued_count} | Pairs with valid live ticker marks |
| **Above Dust Threshold** | {diag.above_threshold_count} | Holdings exceeding dust threshold filter |
| **Final Portfolio Holdings** | {diag.final_holding_count} | Net holdings displayed in dashboard |

---

## 4. Platform Security & Read-Only Audit Signature

> [!NOTE]
> **Safety and Access Guarantees:**  
> This portfolio audit was compiled via strictly read-only CCXT Spot gateway adapters. All broker automation, leverage, withdrawal, and order-execution routes remain permanently disabled. Account credentials are read securely from local environment files and never logged or reflected over unauthenticated interfaces.
"""
    return md


def generate_portfolio_tearsheet_html(
    result: PortfolioSyncResult,
    diagnostics: PortfolioSyncDiagnostics | None = None,
) -> str:
    """Generate an executive self-contained HTML tearsheet for Binance Spot portfolio holdings."""
    diag = diagnostics or result.diagnostics
    holdings = result.holdings
    total_val = sum(h.current_value_usdt for h in holdings)
    stable_val = sum(h.current_value_usdt for h in holdings if h.is_stable_balance)
    volatile_val = total_val - stable_val

    rows = ""
    for h in holdings:
        weight = (h.current_value_usdt / total_val * 100) if total_val > 0 else 0.0
        type_badge = "#e0e7ff; color: #3730a3;" if h.holding_type == "Spot" else "#fef3c7; color: #92400e;"
        rows += f"""<tr>
            <td><strong>{html.escape(h.asset)}</strong></td>
            <td><span style="background: {type_badge} padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600;">{html.escape(h.holding_type)}</span></td>
            <td>{h.quantity:,.4f}</td>
            <td>${h.current_price:,.2f}</td>
            <td style="font-weight: 600;">${h.current_value_usdt:,.2f}</td>
            <td>{weight:.1f}%</td>
        </tr>"""

    if not holdings:
        rows = "<tr><td colspan='6' style='text-align: center; color: #64748b; padding: 20px;'>No active holdings valued above minimum threshold.</td></tr>"

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Executive Portfolio Audit Tearsheet — Binance Spot</title>
<style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: #f8fafc; color: #1e293b; margin: 0; padding: 32px; }}
    .container {{ max-width: 960px; margin: 0 auto; background: #ffffff; border-radius: 12px; box-shadow: 0 4px 16px rgba(0,0,0,0.06); padding: 36px; border: 1px solid #e2e8f0; }}
    .header {{ border-bottom: 2px solid #e2e8f0; padding-bottom: 20px; margin-bottom: 24px; }}
    .badge {{ display: inline-block; background: #ecfdf5; color: #065f46; padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; margin-bottom: 8px; }}
    h1 {{ margin: 8px 0; font-size: 26px; color: #0f172a; }}
    .meta {{ font-size: 13px; color: #64748b; line-height: 1.6; }}
    .grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; margin: 24px 0; }}
    .card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 18px; text-align: center; }}
    .card .label {{ font-size: 12px; color: #64748b; text-transform: uppercase; font-weight: 600; margin-bottom: 6px; }}
    .card .val {{ font-size: 24px; font-weight: 700; color: #0f172a; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 16px; font-size: 13px; }}
    th, td {{ padding: 10px 12px; text-align: left; border-bottom: 1px solid #e2e8f0; }}
    th {{ background: #f1f5f9; color: #475569; font-weight: 600; }}
    .notice {{ background: #f0fdf4; border: 1px solid #bbf7d0; border-left: 4px solid #22c55e; padding: 16px; border-radius: 6px; margin-top: 32px; font-size: 12px; color: #166534; line-height: 1.5; }}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <span class="badge">Khaldun Trade Intelligence · Read-Only Portfolio Audit</span>
        <h1>Executive Portfolio Tearsheet: Binance Spot</h1>
        <div class="meta">
            <strong>Authentication:</strong> {html.escape(diag.authentication_status.value)} · <strong>Connection:</strong> {"CONNECTED" if diag.binance_connected else "DISCONNECTED"}<br>
            <strong>Generated:</strong> {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S UTC')}
        </div>
    </div>

    <div class="grid">
        <div class="card">
            <div class="label">Total Net Worth</div>
            <div class="val" style="color: #059669;">${total_val:,.2f}</div>
        </div>
        <div class="card">
            <div class="label">Stable Cash Reserves</div>
            <div class="val">${stable_val:,.2f}</div>
        </div>
        <div class="card">
            <div class="label">Volatile Crypto Holdings</div>
            <div class="val">${volatile_val:,.2f}</div>
        </div>
    </div>

    <h2 style="font-size: 18px; margin-top: 32px; color: #0f172a;">Valued Asset Inventory</h2>
    <table>
        <thead>
            <tr>
                <th>Asset</th>
                <th>Type</th>
                <th>Quantity</th>
                <th>Mark Price</th>
                <th>Valuation (USDT)</th>
                <th>Portfolio Weight</th>
            </tr>
        </thead>
        <tbody>
            {rows}
        </tbody>
    </table>

    <div class="notice">
        <strong>Read-Only Safety Guarantee:</strong> All broker automation, leverage, withdrawal, and order execution features remain disabled. Account credentials are read strictly from protected environment variables and are never stored or logged.
    </div>
</div>
</body>
</html>
"""
    return html_doc
