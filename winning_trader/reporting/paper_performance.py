"""Strictly read-only paper trading performance aggregator for WTSE (Sprint-012).

Computes performance metrics, equity curves, drawdown series, and open position
summaries from persisted ledger records without mutating underlying stores.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from models.common import PlatformModel
from paper_trading.contracts.ledger import PositionStatus
from paper_trading.storage.file_store import FilePaperTradingStore


class EquityPoint(PlatformModel):
    """Snapshot point on a cumulative paper equity curve."""

    timestamp: datetime
    equity: float
    realized_pnl: float
    drawdown: float = 0.0
    drawdown_pct: float = 0.0


class PaperPerformanceSummary(PlatformModel):
    """Aggregated forward paper trading performance metrics."""

    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    net_realized_pnl: float = 0.0
    profit_factor: float = 0.0
    total_fees_and_costs: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    open_positions_count: int = 0
    total_unrealized_pnl: float = 0.0
    equity_curve: tuple[EquityPoint, ...] = ()
    open_positions: tuple[dict[str, Any], ...] = ()


def compute_paper_performance_summary(
    store: FilePaperTradingStore | None,
    initial_equity: float = 100_000.0,
) -> PaperPerformanceSummary:
    """Compute performance metrics and equity curve in strictly read-only mode."""
    if store is None:
        return PaperPerformanceSummary()

    try:
        pnl_entries = store.list_pnl_entries()
        positions = store.list_positions()
        fills = store.list_fills()
    except Exception:
        return PaperPerformanceSummary()

    # Calculate fee and transaction costs drag from fills
    total_fees = 0.0
    for f in fills:
        total_fees += (f.commission or 0.0) + (f.slippage or 0.0)

    # Filter realized trade PnL entries (exclude zero-pnl opening entries if any)
    realized_entries = [p for p in pnl_entries if p.realized_pnl != 0.0]

    total_trades = len(realized_entries)
    winning_trades = sum(1 for p in realized_entries if p.realized_pnl > 0.0)
    losing_trades = sum(1 for p in realized_entries if p.realized_pnl < 0.0)
    win_rate = (winning_trades / total_trades) if total_trades > 0 else 0.0

    gross_profit = sum(p.realized_pnl for p in realized_entries if p.realized_pnl > 0.0)
    gross_loss = abs(sum(p.realized_pnl for p in realized_entries if p.realized_pnl < 0.0))
    net_realized_pnl = gross_profit - gross_loss

    if gross_loss > 0.0:
        profit_factor = round(gross_profit / gross_loss, 2)
    elif gross_profit > 0.0:
        profit_factor = float("inf")
    else:
        profit_factor = 0.0

    # Build sequential equity curve and track peak drawdown
    equity_curve_points: list[EquityPoint] = []
    current_equity = initial_equity
    peak_equity = initial_equity
    max_drawdown = 0.0
    max_drawdown_pct = 0.0

    # Initial anchor point
    start_time = (
        getattr(realized_entries[0], "timestamp", getattr(realized_entries[0], "recorded_at", None))
        if realized_entries
        else None
    ) or datetime.now(UTC)
    equity_curve_points.append(
        EquityPoint(
            timestamp=start_time,
            equity=round(current_equity, 2),
            realized_pnl=0.0,
            drawdown=0.0,
            drawdown_pct=0.0,
        )
    )

    for entry in realized_entries:
        current_equity += entry.realized_pnl
        if current_equity > peak_equity:
            peak_equity = current_equity

        dd = peak_equity - current_equity
        dd_pct = (dd / peak_equity) if peak_equity > 0.0 else 0.0

        if dd > max_drawdown:
            max_drawdown = dd
        if dd_pct > max_drawdown_pct:
            max_drawdown_pct = dd_pct

        ts = getattr(entry, "timestamp", getattr(entry, "recorded_at", datetime.now(UTC)))
        equity_curve_points.append(
            EquityPoint(
                timestamp=ts,
                equity=round(current_equity, 2),
                realized_pnl=round(entry.realized_pnl, 2),
                drawdown=round(dd, 2),
                drawdown_pct=round(dd_pct * 100.0, 2),
            )
        )

    # Inspect open positions
    open_pos_summary: list[dict[str, Any]] = []
    total_unrealized = 0.0
    for pos in positions:
        if pos.status == PositionStatus.OPEN:
            pos_unrealized = getattr(pos, "unrealized_pnl", 0.0)
            avg_price = getattr(pos, "entry_price", getattr(pos, "average_price", 0.0))
            total_unrealized += pos_unrealized
            open_pos_summary.append(
                {
                    "position_id": pos.position_id,
                    "symbol": pos.symbol,
                    "side": pos.side.value if hasattr(pos.side, "value") else str(pos.side),
                    "quantity": pos.quantity,
                    "average_price": avg_price,
                    "unrealized_pnl": round(pos_unrealized, 2),
                    "opened_at": pos.opened_at.isoformat() if pos.opened_at else None,
                }
            )

    return PaperPerformanceSummary(
        total_trades=total_trades,
        winning_trades=winning_trades,
        losing_trades=losing_trades,
        win_rate=round(win_rate, 4),
        gross_profit=round(gross_profit, 2),
        gross_loss=round(gross_loss, 2),
        net_realized_pnl=round(net_realized_pnl, 2),
        profit_factor=profit_factor if profit_factor != float("inf") else 999.99,
        total_fees_and_costs=round(total_fees, 2),
        max_drawdown=round(max_drawdown, 2),
        max_drawdown_pct=round(max_drawdown_pct * 100.0, 2),
        open_positions_count=len(open_pos_summary),
        total_unrealized_pnl=round(total_unrealized, 2),
        equity_curve=tuple(equity_curve_points),
        open_positions=tuple(open_pos_summary),
    )
