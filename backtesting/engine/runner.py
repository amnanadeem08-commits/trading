"""Deterministic backtest runner."""

from __future__ import annotations

import math
from dataclasses import dataclass

from backtesting.contracts.request import BacktestRequest
from backtesting.contracts.run import BacktestRunResult
from backtesting.contracts.trade import (
    BacktestTradeLifecycle,
    BacktestTradeOutcome,
    BacktestTradeResult,
)
from backtesting.engine.candle_feed import ChronologicalCandleFeed
from backtesting.engine.ids import resolve_run_id, trade_id_for_bar
from backtesting.engine.market_session import is_psx_market, validate_psx_session
from backtesting.engine.metrics import compute_backtest_summary
from backtesting.engine.position import OpenBacktestPosition
from backtesting.engine.pricing import compute_commission, compute_fill_price
from backtesting.engine.risk_evaluator import evaluate_backtest_risk, resolve_backtest_risk_verdict
from backtesting.engine.signal_evaluator import evaluate_signal_at_bar
from backtesting.exceptions import BacktestConfigurationError
from market_data.models.candle import Candle
from models.common import UTCDateTime
from models.decision import DecisionState
from models.risk import RiskVerdictStatus
from models.signal import ExplainableSignal
from strategy_builder.contracts import PositionContext, PositionSide


@dataclass(frozen=True, slots=True)
class _ExitDecision:
    price: float
    reason: str
    lifecycle: BacktestTradeLifecycle


@dataclass(frozen=True, slots=True)
class _PendingEntry:
    signal: ExplainableSignal
    bar_index: int
    timestamp: UTCDateTime
    risk_verdict_status: RiskVerdictStatus


def _stop_target_prices(
    *,
    direction: DecisionState,
    entry_price: float,
    stop_loss_pct: float,
    take_profit_pct: float,
) -> tuple[float, float]:
    if direction == DecisionState.BUY:
        stop = entry_price * (1.0 - stop_loss_pct)
        target = entry_price * (1.0 + take_profit_pct)
    elif direction == DecisionState.SELL:
        stop = entry_price * (1.0 + stop_loss_pct)
        target = entry_price * (1.0 - take_profit_pct)
    else:
        msg = f"Unsupported direction for stop/target: {direction}"
        raise BacktestConfigurationError(msg)
    return stop, target


def _resolve_stop_and_target(
    signal: ExplainableSignal,
    *,
    fill_price: float,
    stop_loss_pct: float,
    take_profit_pct: float,
) -> tuple[float, float, str]:
    config_stop, config_target = _stop_target_prices(
        direction=signal.decision,
        entry_price=fill_price,
        stop_loss_pct=stop_loss_pct,
        take_profit_pct=take_profit_pct,
    )

    # Dynamic Take-Profit
    target = config_target
    target_price_source = "config_fixed"
    dyn_tp = signal.indicator_values.get("take_profit_reference")
    if dyn_tp is not None:
        try:
            val_tp = float(dyn_tp)
            if (
                math.isfinite(val_tp)
                and val_tp > 0.0
                and (
                    (signal.decision == DecisionState.BUY and val_tp > fill_price)
                    or (signal.decision == DecisionState.SELL and val_tp < fill_price)
                )
            ):
                target = val_tp
                target_price_source = "strategy_dynamic"
        except ValueError:
            pass
        except TypeError:
            pass

    # Dynamic Stop-Loss
    stop = config_stop
    dyn_sl = signal.indicator_values.get("stop_loss_reference")
    if dyn_sl is None and signal.invalidation.price_level is not None:
        dyn_sl = signal.invalidation.price_level

    if dyn_sl is not None:
        try:
            val_sl = float(dyn_sl)
            if (
                math.isfinite(val_sl)
                and val_sl > 0.0
                and (
                    (signal.decision == DecisionState.BUY and val_sl < fill_price)
                    or (signal.decision == DecisionState.SELL and val_sl > fill_price)
                )
            ):
                stop = val_sl
        except ValueError:
            pass
        except TypeError:
            pass

    return stop, target, target_price_source


def _check_exit(
    position: OpenBacktestPosition,
    candle: Candle,
    *,
    enforce_gap_slippage: bool = True,
) -> _ExitDecision | None:
    if position.direction == DecisionState.BUY:
        if candle.low <= position.stop_price:
            exit_price = (
                min(position.stop_price, float(candle.open))
                if enforce_gap_slippage
                else position.stop_price
            )
            return _ExitDecision(
                price=exit_price,
                reason="stop_loss",
                lifecycle=BacktestTradeLifecycle.STOP_LOSS,
            )
        if position.invalidation_price is not None and candle.low <= position.invalidation_price:
            exit_price = (
                min(position.invalidation_price, float(candle.open))
                if enforce_gap_slippage
                else position.invalidation_price
            )
            return _ExitDecision(
                price=exit_price,
                reason="signal_exit",
                lifecycle=BacktestTradeLifecycle.SIGNAL_EXIT,
            )
        if candle.high >= position.target_price:
            exit_price = (
                max(position.target_price, float(candle.open))
                if enforce_gap_slippage
                else position.target_price
            )
            return _ExitDecision(
                price=exit_price,
                reason="take_profit",
                lifecycle=BacktestTradeLifecycle.TAKE_PROFIT,
            )
    elif position.direction == DecisionState.SELL:
        if candle.high >= position.stop_price:
            exit_price = (
                max(position.stop_price, float(candle.open))
                if enforce_gap_slippage
                else position.stop_price
            )
            return _ExitDecision(
                price=exit_price,
                reason="stop_loss",
                lifecycle=BacktestTradeLifecycle.STOP_LOSS,
            )
        if position.invalidation_price is not None and candle.high >= position.invalidation_price:
            exit_price = (
                max(position.invalidation_price, float(candle.open))
                if enforce_gap_slippage
                else position.invalidation_price
            )
            return _ExitDecision(
                price=exit_price,
                reason="signal_exit",
                lifecycle=BacktestTradeLifecycle.SIGNAL_EXIT,
            )
        if candle.low <= position.target_price:
            exit_price = (
                min(position.target_price, float(candle.open))
                if enforce_gap_slippage
                else position.target_price
            )
            return _ExitDecision(
                price=exit_price,
                reason="take_profit",
                lifecycle=BacktestTradeLifecycle.TAKE_PROFIT,
            )
    return None


def _gross_pnl(
    *,
    direction: DecisionState,
    entry_price: float,
    exit_price: float,
    quantity: float,
) -> float:
    if direction == DecisionState.BUY:
        return (exit_price - entry_price) * quantity
    return (entry_price - exit_price) * quantity


def _return_pct(*, net_pnl: float, entry_price: float, quantity: float) -> float | None:
    notional = entry_price * quantity
    if notional <= 0:
        return None
    return net_pnl / notional * 100.0


def _outcome_from_pnl(net_pnl: float) -> BacktestTradeOutcome:
    if net_pnl > 0:
        return BacktestTradeOutcome.WIN
    if net_pnl < 0:
        return BacktestTradeOutcome.LOSS
    return BacktestTradeOutcome.BREAKEVEN


def _close_position(
    position: OpenBacktestPosition,
    *,
    run_id: str,
    symbol_id: str,
    market_id: str,
    timeframe: str,
    exit_price: float,
    exit_at: UTCDateTime,
    exit_bar_index: int,
    exit_reason: str,
    lifecycle: BacktestTradeLifecycle,
    risk_verdict_status: RiskVerdictStatus,
    spread_bps: float,
    slippage_bps: float,
    commission_bps: float,
    target_price_source: str | None = None,
) -> BacktestTradeResult:
    exit_direction = (
        DecisionState.SELL
        if position.direction == DecisionState.BUY
        else DecisionState.BUY
    )
    exit_fill, _, exit_slippage_amt = compute_fill_price(
        exit_price,
        exit_direction,
        spread_bps=spread_bps,
        slippage_bps=slippage_bps,
    )
    exit_notional = exit_fill * position.quantity
    exit_commission = compute_commission(exit_notional, commission_bps)
    exit_slippage = exit_slippage_amt * position.quantity
    exit_fees = exit_commission + exit_slippage

    gross = _gross_pnl(
        direction=position.direction,
        entry_price=position.entry_price,
        exit_price=exit_fill,
        quantity=position.quantity,
    )
    total_commission = position.commission + exit_commission
    total_slippage = position.slippage + exit_slippage
    total_fees = total_commission + total_slippage
    # Net PnL deducts commission once from gross fill PnL; slippage is already in entry/exit fills
    net = gross - total_commission

    return BacktestTradeResult(
        trade_id=position.trade_id,
        run_id=run_id,
        signal_id=position.signal_id,
        symbol_id=symbol_id,
        market_id=market_id,
        timeframe=timeframe,
        direction=position.direction,
        lifecycle=lifecycle,
        risk_verdict_status=risk_verdict_status,
        entry_price=position.entry_price,
        exit_price=exit_fill,
        stop_price=position.stop_price,
        target_price=position.target_price,
        quantity=position.quantity,
        commission=total_commission,
        slippage=total_slippage,
        fees=total_fees,
        gross_pnl=gross,
        net_pnl=net,
        return_pct=_return_pct(
            net_pnl=net, entry_price=position.entry_price, quantity=position.quantity
        ),
        outcome=_outcome_from_pnl(net),
        entry_at=position.entry_at,
        exit_at=exit_at,
        entry_bar_index=position.entry_bar_index,
        exit_bar_index=exit_bar_index,
        exit_reason=exit_reason,
        target_price_source=target_price_source or getattr(position, "target_price_source", None),
    )


def _record_rejected_signal(
    signal: ExplainableSignal,
    *,
    run_id: str,
    symbol_id: str,
    market_id: str,
    timeframe: str,
    reference_price: float,
    bar_index: int,
    timestamp: UTCDateTime,
    quantity: float,
    stop_loss_pct: float,
    take_profit_pct: float,
    rejection_reason: str,
    risk_verdict_status: RiskVerdictStatus,
) -> BacktestTradeResult:
    stop, target, target_source = _resolve_stop_and_target(
        signal,
        fill_price=reference_price,
        stop_loss_pct=stop_loss_pct,
        take_profit_pct=take_profit_pct,
    )
    trade_id = trade_id_for_bar(
        run_id=run_id,
        bar_index=bar_index,
        direction=signal.decision.value,
        timestamp_iso=timestamp.isoformat(),
    )
    return BacktestTradeResult(
        trade_id=trade_id,
        run_id=run_id,
        signal_id=signal.signal_id,
        symbol_id=symbol_id,
        market_id=market_id,
        timeframe=timeframe,
        direction=signal.decision,
        lifecycle=BacktestTradeLifecycle.REJECTED,
        risk_verdict_status=risk_verdict_status,
        risk_rejection_reason=rejection_reason,
        entry_price=reference_price,
        exit_price=None,
        stop_price=stop,
        target_price=target,
        quantity=quantity,
        outcome=BacktestTradeOutcome.REJECTED,
        entry_at=timestamp,
        entry_bar_index=bar_index,
        exit_reason="risk_rejected",
        target_price_source=target_source,
    )


def _invalidation_price(signal: ExplainableSignal) -> float | None:
    level = signal.invalidation.price_level
    if level is None or level <= 0:
        return None
    return float(level)


def _open_position_from_signal(
    signal: ExplainableSignal,
    *,
    run_id: str,
    symbol_id: str,
    market_id: str,
    timeframe: str,
    reference_price: float,
    bar_index: int,
    timestamp: UTCDateTime,
    quantity: float,
    stop_loss_pct: float,
    take_profit_pct: float,
    spread_bps: float,
    slippage_bps: float,
    commission_bps: float,
    risk_verdict_status: RiskVerdictStatus,
) -> OpenBacktestPosition:
    fill_price, _, slippage_amt = compute_fill_price(
        reference_price,
        signal.decision,
        spread_bps=spread_bps,
        slippage_bps=slippage_bps,
    )
    notional = fill_price * quantity
    commission = compute_commission(notional, commission_bps)
    slippage = slippage_amt * quantity
    fees = commission + slippage
    stop, target, target_source = _resolve_stop_and_target(
        signal,
        fill_price=fill_price,
        stop_loss_pct=stop_loss_pct,
        take_profit_pct=take_profit_pct,
    )
    trade_id = trade_id_for_bar(
        run_id=run_id,
        bar_index=bar_index,
        direction=signal.decision.value,
        timestamp_iso=timestamp.isoformat(),
    )
    return OpenBacktestPosition(
        trade_id=trade_id,
        signal_id=signal.signal_id,
        direction=signal.decision,
        entry_price=fill_price,
        stop_price=stop,
        target_price=target,
        quantity=quantity,
        commission=commission,
        slippage=slippage,
        fees=fees,
        invalidation_price=_invalidation_price(signal),
        entry_at=timestamp,
        entry_bar_index=bar_index,
        risk_verdict_status=risk_verdict_status,
        target_price_source=target_source,
    )


def _is_wtse_signal(signal: ExplainableSignal) -> bool:
    """Determine whether an ExplainableSignal originated from WTSE."""
    if (
        signal.provenance is not None
        and signal.provenance.connector_version is not None
        and signal.provenance.connector_version.startswith("wtse")
    ):
        return True
    if (
        "position_size" in signal.indicator_values
        or "wtse_composite_score" in signal.indicators_used
    ):
        return True
    return False


def _resolve_signal_quantity(
    signal: ExplainableSignal,
    *,
    default_quantity: float,
    reference_price: float,
    cash: float,
    candle_volume: float,
    max_volume_pct: float | None,
    spread_bps: float = 0.0,
    slippage_bps: float = 0.0,
    commission_bps: float = 0.0,
    max_exposure_pct: float = 0.20,
    risk_budget_pct: float = 0.01,
    min_trade_size: float = 10.0,
) -> tuple[float | None, str | None]:
    """Resolve and validate execution quantity for a signal.

    Returns (quantity, rejection_reason). If quantity is None, trade is rejected.
    """
    is_wtse = _is_wtse_signal(signal)

    if is_wtse:
        raw_qty = signal.indicator_values.get("position_size")
        if raw_qty is None:
            raw_qty = signal.indicator_values.get("quantity")

        if raw_qty is None:
            return None, "missing_wtse_position_quantity"

        try:
            qty = float(raw_qty)
        except (ValueError, TypeError):
            return None, "invalid_wtse_position_quantity"

        if qty <= 0.0 or not math.isfinite(qty):
            return None, "invalid_wtse_position_quantity"

        if reference_price <= 0.0 or cash <= 0.0:
            return None, "invalid_reference_price_or_cash"

        # 1. Expected adverse entry fill price & cost per unit (including entry commission)
        expected_entry_fill, _, _ = compute_fill_price(
            reference_price,
            signal.decision,
            spread_bps=spread_bps,
            slippage_bps=slippage_bps,
        )
        entry_comm_rate = commission_bps / 10_000.0
        cost_per_unit = expected_entry_fill * (1.0 + entry_comm_rate)

        # 2. GAP-03: Control gap risk by recalculating allowable risk-based quantity
        sl_ref = signal.indicator_values.get("stop_loss_reference")
        if sl_ref is None and signal.invalidation.price_level is not None:
            sl_ref = signal.invalidation.price_level

        if sl_ref is not None:
            try:
                sl_price = float(sl_ref)
                if math.isfinite(sl_price) and sl_price > 0.0:
                    exit_dir = (
                        DecisionState.SELL
                        if signal.decision == DecisionState.BUY
                        else DecisionState.BUY
                    )
                    # Check if market has gapped at or beyond the stop-loss
                    if signal.decision == DecisionState.BUY and (
                        reference_price <= sl_price or expected_entry_fill <= sl_price
                    ):
                        return None, "gap_beyond_stop_loss"
                    if signal.decision == DecisionState.SELL and (
                        reference_price >= sl_price or expected_entry_fill >= sl_price
                    ):
                        return None, "gap_beyond_stop_loss"

                    # Compute expected exit fill at stop loss
                    expected_exit_fill, _, _ = compute_fill_price(
                        sl_price,
                        exit_dir,
                        spread_bps=spread_bps,
                        slippage_bps=slippage_bps,
                    )
                    gross_loss_per_unit = abs(expected_entry_fill - expected_exit_fill)
                    comm_per_unit = (expected_entry_fill + expected_exit_fill) * entry_comm_rate
                    projected_loss_per_unit = gross_loss_per_unit + comm_per_unit

                    if projected_loss_per_unit <= 0.0:
                        return None, "invalid_gap_risk"

                    risk_budget = cash * risk_budget_pct
                    max_qty_risk = risk_budget / projected_loss_per_unit
                    # Reduce quantity if gap increased the risk per unit
                    if qty > max_qty_risk:
                        qty = max_qty_risk
            except (ValueError, TypeError):
                pass

        # 3. GAP-02: Enforce 20% exposure ceiling at actual entry fill price including entry commission
        max_exposure_val = cash * max_exposure_pct
        if cost_per_unit > 0.0:
            max_qty_exposure = max_exposure_val / cost_per_unit
            if qty > max_qty_exposure:
                qty = max_qty_exposure

        # Re-verify minimum trade size after safe risk/exposure clipping
        if qty * expected_entry_fill < min_trade_size:
            return None, "gap_risk_exceeds_budget"
    else:
        qty = default_quantity

    effective_qty = _resolve_quantity(qty, candle_volume, max_volume_pct)
    if effective_qty <= 0.0:
        return None, "volume_participation_limit"

    return effective_qty, None


def _resolve_quantity(
    requested: float,
    candle_volume: float,
    max_volume_pct: float | None,
) -> float:
    if max_volume_pct is None:
        return requested
    if candle_volume <= 0.0:
        return 0.0
    return min(requested, candle_volume * max_volume_pct)


def _evaluate_signal_source(
    request: BacktestRequest,
    window: tuple[Candle, ...],
    bar_index: int,
    position: PositionContext | None = None,
) -> ExplainableSignal | None:
    if request.strategy_evaluator is not None:
        try:
            return request.strategy_evaluator(
                window,
                market_id=request.market_id,
                bar_index=bar_index,
                strategy_version=request.strategy_version,
                config_hash=request.config.seed,
                position=position,
            )
        except TypeError:
            if position is not None:
                return None
            return request.strategy_evaluator(
                window,
                market_id=request.market_id,
                bar_index=bar_index,
                strategy_version=request.strategy_version,
                config_hash=request.config.seed,
            )
    if request.strategy_definition is not None:
        from strategy_builder.adapters.backtesting import evaluate_strategy_signal_at_bar

        return evaluate_strategy_signal_at_bar(
            window,
            strategy=request.strategy_definition,
            market_id=request.market_id,
            timeframe=request.timeframe,
            bar_index=bar_index,
            config_hash=request.config.seed,
            position=position,
        )
    if position is not None:
        return None
    return evaluate_signal_at_bar(
        window,
        market_id=request.market_id,
        bar_index=bar_index,
        strategy_version=request.strategy_version,
        config_hash=request.config.seed,
    )


class BacktestRunner:
    """Replay historical candles through signal and risk boundaries."""

    def run(self, request: BacktestRequest) -> BacktestRunResult:
        config = request.config
        run_id = resolve_run_id(request)
        feed = ChronologicalCandleFeed(request.candles)
        if feed.total < config.min_bars_for_signal:
            msg = f"Need at least {config.min_bars_for_signal} candles; got {feed.total}"
            raise BacktestConfigurationError(msg)

        trades: list[BacktestTradeResult] = []
        recorded_trade_ids: set[str] = set()
        equity_curve: list[float] = [config.initial_cash]
        cash = config.initial_cash
        open_position: OpenBacktestPosition | None = None
        pending_entry: _PendingEntry | None = None
        started_at = request.candles[0].timestamp
        is_psx = is_psx_market(request.market_id)

        def _append_trade(trade: BacktestTradeResult) -> None:
            if trade.trade_id in recorded_trade_ids:
                return
            recorded_trade_ids.add(trade.trade_id)
            trades.append(trade)

        for index in range(feed.total):
            candle = feed.advance_to(index)
            position_exited_this_bar = False

            # 1. Fill pending entry at current bar open (next_bar_open timing)
            if pending_entry is not None:
                effective_qty, qty_rejection_reason = _resolve_signal_quantity(
                    pending_entry.signal,
                    default_quantity=config.default_quantity,
                    reference_price=float(candle.open),
                    cash=cash,
                    candle_volume=float(candle.volume),
                    max_volume_pct=config.max_volume_pct,
                    spread_bps=config.spread_bps,
                    slippage_bps=config.slippage_bps,
                    commission_bps=config.commission_bps,
                    max_exposure_pct=0.20,
                    risk_budget_pct=0.01,
                )
                if effective_qty is None or effective_qty <= 0.0:
                    rejected = _record_rejected_signal(
                        pending_entry.signal,
                        run_id=run_id,
                        symbol_id=request.symbol_id,
                        market_id=request.market_id,
                        timeframe=request.timeframe,
                        reference_price=float(candle.open),
                        bar_index=index,
                        timestamp=candle.timestamp,
                        quantity=config.default_quantity,
                        stop_loss_pct=config.stop_loss_pct,
                        take_profit_pct=config.take_profit_pct,
                        rejection_reason=qty_rejection_reason or "volume_participation_limit",
                        risk_verdict_status=pending_entry.risk_verdict_status,
                    )
                    _append_trade(rejected)
                    pending_entry = None
                else:
                    fill_price, _, _ = compute_fill_price(
                        float(candle.open),
                        pending_entry.signal.decision,
                        spread_bps=config.spread_bps,
                        slippage_bps=config.slippage_bps,
                    )
                    notional = fill_price * effective_qty
                    comm = compute_commission(notional, config.commission_bps)
                    total_entry_cost = notional + comm

                    # Revalidate exposure at actual fill price (including entry commission)
                    is_wtse_trade = _is_wtse_signal(pending_entry.signal)
                    if is_wtse_trade:
                        max_exp = cash * 0.20
                        if total_entry_cost > max_exp + 1e-6:
                            cost_unit = fill_price * (1.0 + config.commission_bps / 10_000.0)
                            effective_qty = max_exp / cost_unit
                            notional = fill_price * effective_qty
                            comm = compute_commission(notional, config.commission_bps)
                            total_entry_cost = notional + comm
                        if effective_qty <= 0.0 or notional < 10.0:
                            rejected = _record_rejected_signal(
                                pending_entry.signal,
                                run_id=run_id,
                                symbol_id=request.symbol_id,
                                market_id=request.market_id,
                                timeframe=request.timeframe,
                                reference_price=float(candle.open),
                                bar_index=index,
                                timestamp=candle.timestamp,
                                quantity=effective_qty,
                                stop_loss_pct=config.stop_loss_pct,
                                take_profit_pct=config.take_profit_pct,
                                rejection_reason="exposure_limit_exceeded",
                                risk_verdict_status=pending_entry.risk_verdict_status,
                            )
                            _append_trade(rejected)
                            pending_entry = None
                            continue

                    if config.enforce_cash_limits and cash < total_entry_cost:
                        rejected = _record_rejected_signal(
                            pending_entry.signal,
                            run_id=run_id,
                            symbol_id=request.symbol_id,
                            market_id=request.market_id,
                            timeframe=request.timeframe,
                            reference_price=float(candle.open),
                            bar_index=index,
                            timestamp=candle.timestamp,
                            quantity=effective_qty,
                            stop_loss_pct=config.stop_loss_pct,
                            take_profit_pct=config.take_profit_pct,
                            rejection_reason="insufficient_cash",
                            risk_verdict_status=pending_entry.risk_verdict_status,
                        )
                        _append_trade(rejected)
                        pending_entry = None
                    else:
                        candidate = _open_position_from_signal(
                            pending_entry.signal,
                            run_id=run_id,
                            symbol_id=request.symbol_id,
                            market_id=request.market_id,
                            timeframe=request.timeframe,
                            reference_price=float(candle.open),
                            bar_index=index,
                            timestamp=candle.timestamp,
                            quantity=effective_qty,
                            stop_loss_pct=config.stop_loss_pct,
                            take_profit_pct=config.take_profit_pct,
                            spread_bps=config.spread_bps,
                            slippage_bps=config.slippage_bps,
                            commission_bps=config.commission_bps,
                            risk_verdict_status=pending_entry.risk_verdict_status,
                        )
                        open_position = candidate
                        pending_entry = None

            # 2. Check exit on open position during current candle
            if open_position is not None:
                # 2a. Check stop-loss and take-profit (intra-bar price touch)
                exit_decision = _check_exit(
                    open_position,
                    candle,
                    enforce_gap_slippage=config.enforce_gap_slippage,
                )

                # 2b. If no protective exit, check in-position strategy exit rules at current bar
                if exit_decision is None:
                    window = feed.history_window()
                    if len(window) >= config.min_bars_for_signal:
                        pos_side = (
                            PositionSide.LONG
                            if open_position.direction == DecisionState.BUY
                            else PositionSide.SHORT
                        )
                        pos_context = PositionContext(
                            side=pos_side,
                            entry_price=open_position.entry_price,
                            position_id=open_position.trade_id,
                            quantity=open_position.quantity,
                            entry_at=open_position.entry_at,
                            entry_time=open_position.entry_at,
                            current_unrealized_pnl=_gross_pnl(
                                direction=open_position.direction,
                                entry_price=open_position.entry_price,
                                exit_price=float(candle.close),
                                quantity=open_position.quantity,
                            ),
                            highest_price=max(open_position.entry_price, float(candle.high)),
                        )
                        exit_signal = _evaluate_signal_source(
                            request, window, bar_index=index, position=pos_context
                        )
                        if exit_signal is not None and exit_signal.decision in {
                            DecisionState.FULL_EXIT,
                            DecisionState.SELL,
                        }:
                            rule_id = exit_signal.indicator_values.get("triggered_rule_ids")
                            reason = str(rule_id) if rule_id else "strategy_exit"
                            exit_decision = _ExitDecision(
                                price=float(candle.close),
                                reason=reason,
                                lifecycle=BacktestTradeLifecycle.SIGNAL_EXIT,
                            )

                if exit_decision is not None:
                    closed = _close_position(
                        open_position,
                        run_id=run_id,
                        symbol_id=request.symbol_id,
                        market_id=request.market_id,
                        timeframe=request.timeframe,
                        exit_price=exit_decision.price,
                        exit_at=candle.timestamp,
                        exit_bar_index=index,
                        exit_reason=exit_decision.reason,
                        lifecycle=exit_decision.lifecycle,
                        risk_verdict_status=open_position.risk_verdict_status,
                        spread_bps=config.spread_bps,
                        slippage_bps=config.slippage_bps,
                        commission_bps=config.commission_bps,
                        target_price_source=open_position.target_price_source,
                    )
                    _append_trade(closed)
                    cash += closed.net_pnl
                    open_position = None
                    position_exited_this_bar = True

            # 3. Signal evaluation and entry decision (if no open position and no pending entry)
            if open_position is None and pending_entry is None and not position_exited_this_bar:
                window = feed.history_window()
                if len(window) >= config.min_bars_for_signal:
                    signal = _evaluate_signal_source(request, window, bar_index=index)
                    if signal is not None and signal.decision in {
                        DecisionState.BUY,
                        DecisionState.SELL,
                    }:
                        # PSX Session Gate check
                        if config.enforce_psx_session and is_psx:
                            session = validate_psx_session(candle.timestamp)
                            if session.blocks_execution:
                                rejected = _record_rejected_signal(
                                    signal,
                                    run_id=run_id,
                                    symbol_id=request.symbol_id,
                                    market_id=request.market_id,
                                    timeframe=request.timeframe,
                                    reference_price=float(candle.close),
                                    bar_index=index,
                                    timestamp=candle.timestamp,
                                    quantity=config.default_quantity,
                                    stop_loss_pct=config.stop_loss_pct,
                                    take_profit_pct=config.take_profit_pct,
                                    rejection_reason=f"psx_session_closed:{session.reason}",
                                    risk_verdict_status=RiskVerdictStatus.REJECTED,
                                )
                                _append_trade(rejected)
                                signal = None

                        # PSX Short Selling Prohibition
                        if (
                            signal is not None
                            and config.enforce_psx_session
                            and is_psx
                            and signal.decision == DecisionState.SELL
                        ):
                            rejected = _record_rejected_signal(
                                signal,
                                run_id=run_id,
                                symbol_id=request.symbol_id,
                                market_id=request.market_id,
                                timeframe=request.timeframe,
                                reference_price=float(candle.close),
                                bar_index=index,
                                timestamp=candle.timestamp,
                                quantity=config.default_quantity,
                                stop_loss_pct=config.stop_loss_pct,
                                take_profit_pct=config.take_profit_pct,
                                rejection_reason="psx_short_selling_prohibited",
                                risk_verdict_status=RiskVerdictStatus.REJECTED,
                            )
                            _append_trade(rejected)
                            signal = None

                        # Risk evaluation
                        if signal is not None:
                            verdict = resolve_backtest_risk_verdict(
                                signal, bar_index=index, config=config
                            )
                            approved, reasons = evaluate_backtest_risk(
                                signal,
                                verdict=verdict,
                                require_approval=config.require_risk_approval,
                            )
                            if not approved:
                                rejected = _record_rejected_signal(
                                    signal,
                                    run_id=run_id,
                                    symbol_id=request.symbol_id,
                                    market_id=request.market_id,
                                    timeframe=request.timeframe,
                                    reference_price=float(candle.close),
                                    bar_index=index,
                                    timestamp=candle.timestamp,
                                    quantity=config.default_quantity,
                                    stop_loss_pct=config.stop_loss_pct,
                                    take_profit_pct=config.take_profit_pct,
                                    rejection_reason=reasons[0] if reasons else "risk_rejected",
                                    risk_verdict_status=verdict.status,
                                )
                                _append_trade(rejected)
                                signal = None

                        # Staging or immediate fill
                        if signal is not None:
                            if config.fill_timing == "next_bar_open":
                                pending_entry = _PendingEntry(
                                    signal=signal,
                                    bar_index=index,
                                    timestamp=candle.timestamp,
                                    risk_verdict_status=verdict.status,
                                )
                            else:
                                effective_qty, qty_rejection_reason = _resolve_signal_quantity(
                                    signal,
                                    default_quantity=config.default_quantity,
                                    reference_price=float(candle.close),
                                    cash=cash,
                                    candle_volume=float(candle.volume),
                                    max_volume_pct=config.max_volume_pct,
                                    spread_bps=config.spread_bps,
                                    slippage_bps=config.slippage_bps,
                                    commission_bps=config.commission_bps,
                                    max_exposure_pct=0.20,
                                    risk_budget_pct=0.01,
                                )
                                if effective_qty is None or effective_qty <= 0.0:
                                    rejected = _record_rejected_signal(
                                        signal,
                                        run_id=run_id,
                                        symbol_id=request.symbol_id,
                                        market_id=request.market_id,
                                        timeframe=request.timeframe,
                                        reference_price=float(candle.close),
                                        bar_index=index,
                                        timestamp=candle.timestamp,
                                        quantity=config.default_quantity,
                                        stop_loss_pct=config.stop_loss_pct,
                                        take_profit_pct=config.take_profit_pct,
                                        rejection_reason=qty_rejection_reason or "volume_participation_limit",
                                        risk_verdict_status=verdict.status,
                                    )
                                    _append_trade(rejected)
                                else:
                                    fill_price, _, _ = compute_fill_price(
                                        float(candle.close),
                                        signal.decision,
                                        spread_bps=config.spread_bps,
                                        slippage_bps=config.slippage_bps,
                                    )
                                    notional = fill_price * effective_qty
                                    comm = compute_commission(notional, config.commission_bps)
                                    total_entry_cost = notional + comm

                                    # Revalidate exposure at actual fill price (including entry commission)
                                    is_wtse_trade = _is_wtse_signal(signal)
                                    if is_wtse_trade:
                                        max_exp = cash * 0.20
                                        if total_entry_cost > max_exp + 1e-6:
                                            cost_unit = fill_price * (1.0 + config.commission_bps / 10_000.0)
                                            effective_qty = max_exp / cost_unit
                                            notional = fill_price * effective_qty
                                            comm = compute_commission(notional, config.commission_bps)
                                            total_entry_cost = notional + comm
                                        if effective_qty <= 0.0 or notional < 10.0:
                                            rejected = _record_rejected_signal(
                                                signal,
                                                run_id=run_id,
                                                symbol_id=request.symbol_id,
                                                market_id=request.market_id,
                                                timeframe=request.timeframe,
                                                reference_price=float(candle.close),
                                                bar_index=index,
                                                timestamp=candle.timestamp,
                                                quantity=effective_qty,
                                                stop_loss_pct=config.stop_loss_pct,
                                                take_profit_pct=config.take_profit_pct,
                                                rejection_reason="exposure_limit_exceeded",
                                                risk_verdict_status=verdict.status,
                                            )
                                            _append_trade(rejected)
                                            continue

                                    if config.enforce_cash_limits and cash < total_entry_cost:
                                        rejected = _record_rejected_signal(
                                            signal,
                                            run_id=run_id,
                                            symbol_id=request.symbol_id,
                                            market_id=request.market_id,
                                            timeframe=request.timeframe,
                                            reference_price=float(candle.close),
                                            bar_index=index,
                                            timestamp=candle.timestamp,
                                            quantity=effective_qty,
                                            stop_loss_pct=config.stop_loss_pct,
                                            take_profit_pct=config.take_profit_pct,
                                            rejection_reason="insufficient_cash",
                                            risk_verdict_status=verdict.status,
                                        )
                                        _append_trade(rejected)
                                    else:
                                        candidate = _open_position_from_signal(
                                            signal,
                                            run_id=run_id,
                                            symbol_id=request.symbol_id,
                                            market_id=request.market_id,
                                            timeframe=request.timeframe,
                                            reference_price=float(candle.close),
                                            bar_index=index,
                                            timestamp=candle.timestamp,
                                            quantity=effective_qty,
                                            stop_loss_pct=config.stop_loss_pct,
                                            take_profit_pct=config.take_profit_pct,
                                            spread_bps=config.spread_bps,
                                            slippage_bps=config.slippage_bps,
                                            commission_bps=config.commission_bps,
                                            risk_verdict_status=verdict.status,
                                        )
                                        if candidate.trade_id not in recorded_trade_ids:
                                            open_position = candidate

            # 4. Mark-to-market portfolio equity at the end of this bar
            if open_position is not None:
                if open_position.direction == DecisionState.BUY:
                    unrealized_gross = (
                        float(candle.close) - open_position.entry_price
                    ) * open_position.quantity
                else:
                    unrealized_gross = (
                        open_position.entry_price - float(candle.close)
                    ) * open_position.quantity
                bar_equity = cash + unrealized_gross - open_position.fees
            else:
                bar_equity = cash
            equity_curve.append(bar_equity)

        # 5. End of data handling: force close open positions
        if open_position is not None:
            last = feed.current()
            closed = _close_position(
                open_position,
                run_id=run_id,
                symbol_id=request.symbol_id,
                market_id=request.market_id,
                timeframe=request.timeframe,
                exit_price=float(last.close),
                exit_at=last.timestamp,
                exit_bar_index=feed.current_index,
                exit_reason="end_of_data",
                lifecycle=BacktestTradeLifecycle.END_OF_DATA,
                risk_verdict_status=open_position.risk_verdict_status,
                spread_bps=config.spread_bps,
                slippage_bps=config.slippage_bps,
                commission_bps=config.commission_bps,
                target_price_source=open_position.target_price_source,
            )
            _append_trade(closed)
            cash += closed.net_pnl
            equity_curve[-1] = cash
            open_position = None

        completed_at = feed.current().timestamp
        summary = compute_backtest_summary(
            tuple(trades),
            candles_processed=feed.total,
            initial_cash=config.initial_cash,
            equity_curve=tuple(equity_curve),
        )
        return BacktestRunResult(
            run_id=run_id,
            symbol_id=request.symbol_id,
            market_id=request.market_id,
            timeframe=request.timeframe,
            strategy_version=request.strategy_version,
            trades=tuple(trades),
            summary=summary,
            started_at=started_at,
            completed_at=completed_at,
            equity_curve=tuple(equity_curve),
        )
