"""Strictly read-only multi-strategy performance attribution service for WTSE (Sprint-013).

Provides deterministic join between WTSETraceabilityRecord / orders / fills and PnLLedgerEntry
to compute strategy-level performance analytics:
- Closed trade counts
- Win rate %
- Gross profit and gross loss
- Net realized PnL
- Profit factor
- Fee and transaction costs drag
- Maximum drawdown ($ and %)
- Sequential equity curves per strategy
- Transparent handling of unlinked trades as UNATTRIBUTED
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from models.common import PlatformModel
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.engine.file_store import FilePredictionValidationStore
from winning_trader.reporting.paper_performance import EquityPoint
from winning_trader.reporting.traceability import list_wtse_traceability_records


class StrategyPerformanceSummary(PlatformModel):
    """Aggregated performance metrics for a specific strategy definition."""

    strategy_id: str = Field(min_length=1)
    strategy_name: str = Field(min_length=1)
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
    equity_curve: tuple[EquityPoint, ...] = ()


class MultiStrategyPerformanceReport(PlatformModel):
    """Container report aggregating all attributed strategies and unattributed trades."""

    strategies: tuple[StrategyPerformanceSummary, ...] = ()
    unattributed: StrategyPerformanceSummary | None = None
    total_trades: int = 0
    net_realized_pnl: float = 0.0
    total_fees_and_costs: float = 0.0


def _build_strategy_summary(
    strategy_id: str,
    strategy_name: str,
    pnl_entries: list[Any],
    fee_total: float,
    initial_equity: float = 100_000.0,
) -> StrategyPerformanceSummary:
    """Compute performance metrics and equity curve for a list of PnLLedgerEntry items."""
    realized_entries = [p for p in pnl_entries if getattr(p, "realized_pnl", 0.0) != 0.0]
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
        profit_factor = 999.99
    else:
        profit_factor = 0.0

    # Sequential equity curve & drawdown tracking
    equity_curve_points: list[EquityPoint] = []
    current_equity = initial_equity
    peak_equity = initial_equity
    max_drawdown = 0.0
    max_drawdown_pct = 0.0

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

    return StrategyPerformanceSummary(
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        total_trades=total_trades,
        winning_trades=winning_trades,
        losing_trades=losing_trades,
        win_rate=round(win_rate, 4),
        gross_profit=round(gross_profit, 2),
        gross_loss=round(gross_loss, 2),
        net_realized_pnl=round(net_realized_pnl, 2),
        profit_factor=profit_factor,
        total_fees_and_costs=round(fee_total, 2),
        max_drawdown=round(max_drawdown, 2),
        max_drawdown_pct=round(max_drawdown_pct * 100.0, 2),
        equity_curve=tuple(equity_curve_points),
    )


def compute_strategy_performance_summary(
    store: FilePaperTradingStore | None,
    validation_store: FilePredictionValidationStore | None = None,
    initial_equity: float = 100_000.0,
) -> MultiStrategyPerformanceReport:
    """Compute multi-strategy performance metrics by deterministically joining ledgers.

    Safety:
    - Purely read-only access to FilePaperTradingStore.
    - Zero write locks acquired.
    - Unresolved trades bucketed into UNATTRIBUTED without raising exceptions.
    - Deterministic dictionary mapping with stable string keys (zero Python hash()).
    """
    if store is None:
        return MultiStrategyPerformanceReport()

    try:
        orders = store.list_orders()
        fills = store.list_fills()
        positions = store.list_positions()
        pnl_entries = store.list_pnl_entries()
        journal_entries = store.list_journal_entries()
    except Exception:
        return MultiStrategyPerformanceReport()

    # 1. Build resolution indexes
    # Maps: request_id -> (strategy_id, strategy_name)
    order_strat_map: dict[str, tuple[str, str]] = {}
    session_strat_map: dict[str, tuple[str, str]] = {}
    fill_strat_map: dict[str, tuple[str, str]] = {}
    pos_strat_map: dict[str, tuple[str, str]] = {}

    # Inspect stored orders
    for order in orders:
        meta = getattr(order, "metadata", {}) or {}
        strat_id = meta.get("strategy_id")
        strat_name = meta.get("strategy_name")
        if strat_id or strat_name:
            resolved_id = str(strat_id or "wtse")
            resolved_name = str(strat_name or resolved_id)
            if order.request_id:
                order_strat_map[order.request_id] = (resolved_id, resolved_name)
            if order.session_id:
                session_strat_map[order.session_id] = (resolved_id, resolved_name)

    # Inspect traceability records
    trace_records = list_wtse_traceability_records(
        store=store,
        validation_store=validation_store,
        limit=500,
    )
    for rec in trace_records:
        if rec.strategy_id or rec.strategy_name:
            resolved_id = str(rec.strategy_id or "wtse")
            resolved_name = str(rec.strategy_name or resolved_id)
            strat_tuple = (resolved_id, resolved_name)
            if rec.session_id:
                session_strat_map[rec.session_id] = strat_tuple
            if rec.client_order_id:
                order_strat_map[rec.client_order_id] = strat_tuple
            if rec.fill_id:
                fill_strat_map[rec.fill_id] = strat_tuple
            if rec.position_id:
                pos_strat_map[rec.position_id] = strat_tuple

    # Propagate through fills
    for f in fills:
        if f.fill_id in fill_strat_map:
            continue
        if f.request_id and f.request_id in order_strat_map:
            fill_strat_map[f.fill_id] = order_strat_map[f.request_id]
        elif f.session_id and f.session_id in session_strat_map:
            fill_strat_map[f.fill_id] = session_strat_map[f.session_id]

    # Propagate through positions
    for pos in positions:
        pos_id = pos.position_id
        if pos_id in pos_strat_map:
            continue
        pos_fill = getattr(pos, "fill_id", None)
        if pos_fill and pos_fill in fill_strat_map:
            pos_strat_map[pos_id] = fill_strat_map[pos_fill]
        else:
            open_fills = getattr(pos, "open_fills", ())
            for of in open_fills:
                if of in fill_strat_map:
                    pos_strat_map[pos_id] = fill_strat_map[of]
                    break

    # Propagate through journal entries
    for j in journal_entries:
        strat_tuple: tuple[str, str] | None = None
        if j.session_id in session_strat_map:
            strat_tuple = session_strat_map[j.session_id]
        if strat_tuple:
            if j.fill_id and j.fill_id not in fill_strat_map:
                fill_strat_map[j.fill_id] = strat_tuple
            if j.position_id and j.position_id not in pos_strat_map:
                pos_strat_map[j.position_id] = strat_tuple

    # 2. Attribute Fees
    strat_fees: dict[str, float] = {}
    total_all_fees = 0.0
    for f in fills:
        cost = (getattr(f, "commission", 0.0) or 0.0) + (getattr(f, "slippage", 0.0) or 0.0)
        total_all_fees += cost
        resolved_strat = fill_strat_map.get(f.fill_id)
        if resolved_strat is None and f.request_id in order_strat_map:
            resolved_strat = order_strat_map[f.request_id]
        if resolved_strat is None and f.session_id in session_strat_map:
            resolved_strat = session_strat_map[f.session_id]

        bucket_name = resolved_strat[1] if resolved_strat else "UNATTRIBUTED"
        strat_fees[bucket_name] = strat_fees.get(bucket_name, 0.0) + cost

    # 3. Attribute Realized PnL entries
    strat_pnl: dict[str, list[Any]] = {}
    strat_ids: dict[str, str] = {}
    total_realized_trades = 0
    total_all_net_pnl = 0.0

    realized_entries = [p for p in pnl_entries if getattr(p, "realized_pnl", 0.0) != 0.0]

    for pnl in realized_entries:
        total_realized_trades += 1
        total_all_net_pnl += pnl.realized_pnl

        resolved_strat = None
        pnl_fill = getattr(pnl, "fill_id", None)
        if pnl_fill and pnl_fill in fill_strat_map:
            resolved_strat = fill_strat_map[pnl_fill]
        elif pnl.position_id and pnl.position_id in pos_strat_map:
            resolved_strat = pos_strat_map[pnl.position_id]

        if resolved_strat:
            s_id, s_name = resolved_strat
        else:
            s_id, s_name = "unattributed", "UNATTRIBUTED"

        if s_name not in strat_pnl:
            strat_pnl[s_name] = []
            strat_ids[s_name] = s_id
        strat_pnl[s_name].append(pnl)

    # 4. Build summaries
    summaries: list[StrategyPerformanceSummary] = []
    unattributed_summary: StrategyPerformanceSummary | None = None

    for s_name, entries in strat_pnl.items():
        s_id = strat_ids.get(s_name, s_name.lower())
        fees = strat_fees.get(s_name, 0.0)
        summary = _build_strategy_summary(
            strategy_id=s_id,
            strategy_name=s_name,
            pnl_entries=entries,
            fee_total=fees,
            initial_equity=initial_equity,
        )
        if s_name == "UNATTRIBUTED":
            unattributed_summary = summary
        else:
            summaries.append(summary)

    # If there are unattributed fees but no unattributed trades
    if "UNATTRIBUTED" in strat_fees and unattributed_summary is None:
        unattributed_summary = StrategyPerformanceSummary(
            strategy_id="unattributed",
            strategy_name="UNATTRIBUTED",
            total_fees_and_costs=round(strat_fees["UNATTRIBUTED"], 2),
        )

    # Sort summaries deterministically by strategy_name
    summaries.sort(key=lambda s: s.strategy_name)

    return MultiStrategyPerformanceReport(
        strategies=tuple(summaries),
        unattributed=unattributed_summary,
        total_trades=total_realized_trades,
        net_realized_pnl=round(total_all_net_pnl, 2),
        total_fees_and_costs=round(total_all_fees, 2),
    )
