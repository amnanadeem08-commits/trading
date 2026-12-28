"""Execute deterministic fills and update ledgers (PAPER-004, TASK-PAPER-013)."""

from __future__ import annotations

import hashlib
import math

from models.common import UTCDateTime, utc_now
from models.decision import DecisionState
from paper_trading.contracts.fill import FillConfig, SimulatedFill
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.contracts.portfolio import PaperPortfolioState
from paper_trading.exceptions import (
    PaperCloseQuantityMismatchError,
    PaperDuplicateOpenPositionError,
    PaperInsufficientCashError,
    PaperOrchestrationError,
    PaperShortSellRejectedError,
)
from paper_trading.execution_scope import (
    authorize_execution_market,
    canonical_position_key,
    resolve_execution_market,
)
from paper_trading.fill.engine import compute_commission, compute_fill_price
from paper_trading.ledger.position_ledger import PositionLedger
from paper_trading.portfolio.manager import PaperPortfolioManager


def _deterministic_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]
    return f"{prefix}-{digest}"


class FillExecutionResult:
    """Outcome of a simulated fill execution."""

    __slots__ = (
        "closed_position",
        "fill",
        "pnl_entry",
        "portfolio",
        "position_entry",
    )

    def __init__(
        self,
        *,
        fill: SimulatedFill,
        position_entry: PositionLedgerEntry,
        pnl_entry: PnLLedgerEntry,
        portfolio: PaperPortfolioState,
        closed_position: PositionLedgerEntry | None = None,
    ) -> None:
        self.fill = fill
        self.position_entry = position_entry
        self.pnl_entry = pnl_entry
        self.portfolio = portfolio
        self.closed_position = closed_position


class SimulatedFillExecutor:
    """Deterministic fill executor — no live brokers, no randomness."""

    def __init__(
        self,
        *,
        config: FillConfig | None = None,
        portfolio_manager: PaperPortfolioManager | None = None,
        position_ledger: PositionLedger | None = None,
    ) -> None:
        self._config = config or FillConfig()
        if portfolio_manager is not None:
            self._portfolio = portfolio_manager
        else:
            self._portfolio = PaperPortfolioManager(
                config=self._config,
                position_ledger=position_ledger,
            )

    @property
    def config(self) -> FillConfig:
        return self._config

    @property
    def portfolio_manager(self) -> PaperPortfolioManager:
        return self._portfolio

    def execute(
        self,
        order: PaperOrderRequest,
        *,
        timestamp: UTCDateTime | None = None,
        fill_fraction: float | None = None,
    ) -> FillExecutionResult:
        """Execute a deterministic simulated fill for a mapped paper order."""
        if order.side == PaperOrderSide.FLAT or order.decision == DecisionState.HOLD:
            raise PaperOrchestrationError("Cannot fill FLAT/HOLD orders")
        if order.side not in {PaperOrderSide.BUY, PaperOrderSide.SELL}:
            raise PaperOrchestrationError(f"Unsupported paper order side: {order.side}")
        # Lowest shared execution boundary: fail closed before any state mutation.
        # New opens require explicit Binance Spot identity; generic "crypto" is
        # accepted only on an exit path that closes a legacy record.
        if order.side == PaperOrderSide.BUY:
            authorize_execution_market(order.market_id)
        else:
            authorize_execution_market(order.market_id, allow_generic_crypto=True)
        if order.reference_price is None or order.reference_price <= 0:
            raise PaperOrchestrationError("reference_price required for simulated fill")

        ts = timestamp or utc_now()
        qty = order.quantity if order.quantity is not None else self._config.default_quantity
        fraction = fill_fraction if fill_fraction is not None else self._config.fill_fraction
        filled_qty = qty * fraction
        if filled_qty <= 0:
            raise PaperOrchestrationError("filled quantity must be > 0")

        closed_position: PositionLedgerEntry | None = None
        existing: PositionLedgerEntry | None = None

        try:
            order_key = canonical_position_key(order.market_id, order.symbol_id)
            matching_open = self._portfolio.open_positions_for_symbol(
                order.symbol_id, order.market_id
            )
        except ValueError as exc:
            raise PaperOrchestrationError(
                f"Cannot execute order for '{order.symbol_id}': {exc}"
            ) from exc
        if len(matching_open) > 1:
            ids = tuple(row.position_id for row in matching_open)
            raise PaperDuplicateOpenPositionError(
                f"Refusing automatic exit for '{order.symbol_id}' in market "
                f"'{order.market_id}': multiple open positions {ids} exist; "
                "repair requires separate approval",
                symbol=order.symbol_id,
                market=order.market_id,
                position_ids=ids,
            )
        if matching_open:
            existing = matching_open[-1]

        # Strict long-only: SELL must close an existing long position in the same
        # permitted market. Partial closes and quantity mismatches are rejected
        # before any calculation can mutate portfolio state.
        if order.side == PaperOrderSide.SELL:
            if existing is None or existing.side != PaperOrderSide.BUY:
                raise PaperShortSellRejectedError(
                    f"SELL rejected for '{order.symbol_id}': no open BUY position exists "
                    "and short positions are forbidden",
                    symbol=order.symbol_id,
                )
            existing_key = canonical_position_key(existing.market, existing.symbol)
            if existing_key != order_key:
                raise PaperShortSellRejectedError(
                    f"SELL rejected for '{order.symbol_id}': no open BUY position in the same "
                    "permitted market",
                    symbol=order.symbol_id,
                )
            if not math.isclose(filled_qty, existing.quantity, rel_tol=1e-9, abs_tol=1e-9):
                raise PaperCloseQuantityMismatchError(
                    f"SELL rejected for '{order.symbol_id}': partial closes are unsupported; "
                    f"open quantity is {existing.quantity}, requested {filled_qty}",
                    symbol=order.symbol_id,
                    expected_quantity=existing.quantity,
                    actual_quantity=filled_qty,
                )
        elif existing is not None:
            # Exact idempotent replay: same request, session, timestamp and quantity
            # produce the same deterministic fill id. Return the existing fill
            # without mutating portfolio state; real duplicates still fail closed.
            replay_price, replay_spread, replay_slippage = compute_fill_price(
                order.reference_price,
                order.side,
                config=self._config,
            )
            replay_seed = (
                f"{order.request_id}|{order.session_id}|{ts.isoformat()}|"
                f"{filled_qty}|{replay_price}"
            )
            replay_fill_id = _deterministic_id("fill", replay_seed)
            if existing.fill_id == replay_fill_id and existing.status == PositionStatus.OPEN:
                replay_pnl = next(
                    (
                        row
                        for row in reversed(self._portfolio.pnl_ledger.entries())
                        if row.fill_id == existing.fill_id
                    ),
                    None,
                )
                if replay_pnl is not None:
                    replay_fill = SimulatedFill(
                        fill_id=existing.fill_id,
                        trade_id=existing.trade_id,
                        session_id=order.session_id,
                        request_id=order.request_id,
                        signal_id=order.signal_id,
                        symbol_id=existing.symbol,
                        market_id=existing.market,
                        quote_currency=existing.currency or order.quote_currency,
                        side=existing.side,
                        quantity=existing.quantity,
                        reference_price=existing.entry_price,
                        fill_price=existing.fill_price,
                        slippage=existing.quantity * replay_slippage,
                        commission=replay_pnl.commission,
                        spread=existing.quantity * replay_spread,
                        notional=existing.quantity * existing.fill_price,
                        filled_at=existing.opened_at,
                    )
                    return FillExecutionResult(
                        fill=replay_fill,
                        position_entry=existing,
                        pnl_entry=replay_pnl,
                        portfolio=self._portfolio.snapshot(),
                        closed_position=None,
                    )
            ids = tuple(row.position_id for row in matching_open)
            raise PaperDuplicateOpenPositionError(
                f"Duplicate open position rejected for '{order.symbol_id}' in market "
                f"'{order.market_id}': open position {ids[0]} already exists",
                symbol=order.symbol_id,
                market=order.market_id,
                position_ids=ids,
            )

        fill_price, spread_amt, slippage_amt = compute_fill_price(
            order.reference_price,
            order.side,
            config=self._config,
        )
        notional = filled_qty * fill_price
        commission = compute_commission(notional, self._config.commission_bps)

        if order.side == PaperOrderSide.SELL:
            id_seed = (
                f"{order.request_id}|{order.session_id}|{ts.isoformat()}|{filled_qty}|{fill_price}"
            )
            fill_id = _deterministic_id("fill", id_seed)
            trade_id = _deterministic_id("trade", id_seed)

            fill = SimulatedFill(
                fill_id=fill_id,
                trade_id=trade_id,
                session_id=order.session_id,
                request_id=order.request_id,
                signal_id=order.signal_id,
                symbol_id=order.symbol_id,
                market_id=order.market_id,
                quote_currency=order.quote_currency,
                side=order.side,
                quantity=filled_qty,
                reference_price=order.reference_price,
                fill_price=fill_price,
                slippage=slippage_amt * filled_qty,
                commission=commission,
                spread=spread_amt * filled_qty,
                notional=notional,
                filled_at=ts,
            )

            closed, pnl_row, portfolio = self._portfolio.apply_close(
                existing,
                trade_id=trade_id,
                fill_id=fill_id,
                fill_price=fill_price,
                commission=commission,
                slippage=slippage_amt * filled_qty,
                timestamp=ts,
                currency=order.quote_currency,
            )
            closed_position = closed
            return FillExecutionResult(
                fill=fill,
                position_entry=closed,
                pnl_entry=pnl_row,
                portfolio=portfolio,
                closed_position=closed,
            )

        # Pre-check cash for BUY opening orders
        if order.side == PaperOrderSide.BUY:
            required_cash = notional + commission
            if self._portfolio.cash < required_cash:
                raise PaperInsufficientCashError(
                    f"Insufficient cash for BUY {order.symbol_id}: required {required_cash:.4f} "
                    f"(notional {notional:.4f} + commission {commission:.4f}), "
                    f"available {self._portfolio.cash:.4f}",
                    required=required_cash,
                    available=self._portfolio.cash,
                )

        if order.side == PaperOrderSide.SELL:
            # Defensive guard: SELL must never fall through to apply_open.
            raise PaperShortSellRejectedError(
                f"SELL rejected for '{order.symbol_id}': SELL cannot open a new position",
                symbol=order.symbol_id,
            )

        id_seed = (
            f"{order.request_id}|{order.session_id}|{ts.isoformat()}|{filled_qty}|{fill_price}"
        )
        fill_id = _deterministic_id("fill", id_seed)
        trade_id = _deterministic_id("trade", id_seed)
        position_id = _deterministic_id("pos", id_seed)

        fill = SimulatedFill(
            fill_id=fill_id,
            trade_id=trade_id,
            session_id=order.session_id,
            request_id=order.request_id,
            signal_id=order.signal_id,
            symbol_id=order.symbol_id,
            market_id=order.market_id,
            quote_currency=order.quote_currency,
            side=order.side,
            quantity=filled_qty,
            reference_price=order.reference_price,
            fill_price=fill_price,
            slippage=slippage_amt * filled_qty,
            commission=commission,
            spread=spread_amt * filled_qty,
            notional=notional,
            filled_at=ts,
        )

        position, pnl_row, portfolio = self._portfolio.apply_open(
            position_id=position_id,
            trade_id=trade_id,
            fill_id=fill_id,
            symbol=order.symbol_id,
            market=order.market_id,
            currency=order.quote_currency,
            side=order.side,
            quantity=filled_qty,
            entry_price=order.reference_price,
            fill_price=fill_price,
            commission=commission,
            slippage=slippage_amt * filled_qty,
            timestamp=ts,
            current_price=order.reference_price,
        )
        return FillExecutionResult(
            fill=fill,
            position_entry=position,
            pnl_entry=pnl_row,
            portfolio=portfolio,
            closed_position=closed_position,
        )
