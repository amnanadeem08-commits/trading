"""Paper portfolio manager (PAPER-004, TASK-PAPER-013)."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from datetime import datetime
from threading import RLock
from typing import Any

from models.common import UTCDateTime, utc_now
from paper_trading.contracts.fill import FillConfig
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.contracts.portfolio import PaperPortfolioState
from paper_trading.exceptions import (
    PaperCurrencyMismatchError,
    PaperDuplicateOpenPositionError,
    PaperInsufficientCashError,
    PaperMarketMismatchError,
    PaperOrchestrationError,
    PaperShortSellRejectedError,
    PaperValuationError,
)
from paper_trading.execution_scope import (
    authorize_execution_market,
    canonical_position_key,
    group_open_positions_by_key,
)
from paper_trading.ledger.pnl_ledger import PnLLedger
from paper_trading.ledger.position_ledger import PositionLedger
from paper_trading.market_session import is_crypto_market, is_psx_market

logger = logging.getLogger(__name__)


def _is_same_market(m1: str, m2: str) -> bool:
    if is_psx_market(m1) and is_psx_market(m2):
        return True
    if is_crypto_market(m1) and is_crypto_market(m2):
        return True
    return m1.strip().lower().split(":")[0] == m2.strip().lower().split(":")[0]


class PaperPortfolioManager:
    """Maintains cash/equity from append-only ledgers and mark-to-market prices."""

    def __init__(
        self,
        *,
        config: FillConfig,
        position_ledger: PositionLedger | None = None,
        pnl_ledger: PnLLedger | None = None,
        market_id: str | None = None,
        quote_currency: str | None = None,
        state_store: Any = None,
    ) -> None:
        self._config = config
        self._position_ledger = position_ledger or PositionLedger()
        self._pnl_ledger = pnl_ledger or PnLLedger()
        self._market_id = market_id
        self._quote_currency = quote_currency
        self._lock = RLock()
        self._market_prices: dict[str, tuple[float, UTCDateTime | None]] = {}
        self._price_metadata: dict[str, dict[str, Any]] = {}

        # Recompute cash from transactions if ledgers already contain entries
        if self._position_ledger.entries() or self._pnl_ledger.entries():
            self._cash = self._recompute_cash()
        else:
            self._cash = config.initial_cash

        self._peak_equity = self._restore_peak_equity()
        self._max_drawdown = self._restore_max_drawdown()
        self._state_store = state_store

    @property
    def cash(self) -> float:
        with self._lock:
            return self._cash

    @property
    def position_ledger(self) -> PositionLedger:
        return self._position_ledger

    @property
    def pnl_ledger(self) -> PnLLedger:
        return self._pnl_ledger

    @property
    def market_id(self) -> str | None:
        return self._market_id

    @property
    def quote_currency(self) -> str | None:
        return self._quote_currency

    def _recompute_cash(self) -> float:
        """Replay cash flow from position fills and commission debits."""
        cash = self._config.initial_cash
        for pos in self._position_ledger.entries():
            if self._market_id and not _is_same_market(self._market_id, pos.market):
                continue
            notional = pos.quantity * pos.fill_price
            if pos.status == PositionStatus.OPEN:
                if pos.side == PaperOrderSide.BUY:
                    cash -= notional
                elif pos.side == PaperOrderSide.SELL:
                    cash += notional
            elif pos.status == PositionStatus.CLOSED:
                if pos.side == PaperOrderSide.BUY:
                    cash += notional
                elif pos.side == PaperOrderSide.SELL:
                    cash -= notional
        for pnl in self._pnl_ledger.entries():
            if self._market_id and not _is_same_market(self._market_id, pnl.market):
                continue
            cash -= pnl.commission
        return cash

    def _restore_peak_equity(self) -> float:
        """Restore the authoritative peak equity from PnL ledger rows.

                 ``drawdown`` is an absolute currency amount, not a percentage or a signed
         value: on complete rows ``drawdown = max(0, peak_equity - running_equity)``.
         New rows store ``peak_equity`` directly. Legacy rows without that field fall
         back to ``running_equity + drawdown``. That fallback is not guaranteed for
         incomplete valuations or short positions.
         """
        candidates = [self._config.initial_cash]
        for pnl in self._pnl_ledger.entries():
            if self._market_id and not _is_same_market(self._market_id, pnl.market):
                continue
            if pnl.peak_equity is not None:
                candidates.append(pnl.peak_equity)
            else:
                candidates.append(pnl.running_equity + pnl.drawdown)
        return max(candidates)

    def _restore_max_drawdown(self) -> float:
        """Restore the largest observed drawdown from PnL ledger rows (never negative)."""
        candidates = [0.0]
        for pnl in self._pnl_ledger.entries():
            if self._market_id and not _is_same_market(self._market_id, pnl.market):
                continue
            candidates.append(max(0.0, pnl.drawdown))
        return max(candidates)

    def bind_state_store(self, store: Any) -> None:
        """Bind the durable portfolio store used to persist mark-to-market high-water state."""
        with self._lock:
            self._state_store = store

    def restore_high_water_from_store(self, store: Any = None) -> None:
        """Merge persisted high-water state into this manager (restart / reload recovery)."""
        with self._lock:
            target = store if store is not None else self._state_store
            peak = self._restore_peak_equity()
            max_dd = self._restore_max_drawdown()
            if target is not None:
                stored = target.get_high_water_state()
                if stored:
                    peak = max(peak, float(stored.get("peak_equity") or 0.0))
                    max_dd = max(max_dd, float(stored.get("max_drawdown") or 0.0))
            self._peak_equity = peak
            self._max_drawdown = max_dd

    def _discard_store_pending_high_water(self, fill_id: str) -> None:
        """Discard uncommitted high-water observations after a rolled-back fill."""
        store = self._state_store
        discard = getattr(store, "discard_pending_observation", None)
        if discard is None:
            return
        try:
            discard(fill_id)
        except Exception:
            logger.exception(
                "Failed to discard pending high-water state for fill %s", fill_id
            )

    def _record_complete_valuation(
        self,
        equity: float,
        timestamp: UTCDateTime,
        *,
        defer_key: str | None = None,
    ) -> tuple[float, float, float]:
        """Record one complete, valid valuation observation.

        Advances the authoritative mark-to-market high-water mark and maximum
        drawdown. When ``defer_key`` is given, durable persistence is deferred
        until that fill's transaction commits. Returns
        (peak_equity, current_drawdown, max_drawdown).
        """
        self._peak_equity = max(self._peak_equity, equity)
        current_drawdown = max(0.0, self._peak_equity - equity)
        self._max_drawdown = max(self._max_drawdown, current_drawdown)
        if self._state_store is not None:
            peak, max_dd = self._state_store.record_valuation_observation(
                equity=equity,
                timestamp=timestamp,
                valuation_status="marked_to_market",
                config=self._config,
                peak_equity=self._peak_equity,
                max_drawdown=self._max_drawdown,
                defer_key=defer_key,
            )
            self._peak_equity = max(self._peak_equity, peak)
            self._max_drawdown = max(self._max_drawdown, max_dd)
            current_drawdown = max(0.0, self._peak_equity - equity)
        return self._peak_equity, current_drawdown, self._max_drawdown

    def set_market_price(
        self,
        symbol: str,
        price: float,
        timestamp: UTCDateTime | None = None,
        *,
        is_closing_price: bool = False,
    ) -> bool:
        """Register or update a valid market price for a symbol.

        Monotonic Sequence:
        Rejects an incoming quote if an existing cached quote for the symbol
        has a newer observation timestamp, or if incoming timestamp is missing
        while existing quote has a validated timestamp.
        """
        if not isinstance(price, (int, float)) or isinstance(price, bool) or price <= 0.0 or math.isnan(price) or math.isinf(price):
            raise PaperValuationError(
                f"Invalid market price for '{symbol}': {price}. Price must be a positive finite number.",
                symbol=symbol,
                reason="invalid_price",
            )
        if timestamp is not None:
            if not isinstance(timestamp, datetime):
                raise PaperValuationError(
                    f"Invalid market price timestamp for '{symbol}': expected UTC datetime or None, got {type(timestamp).__name__}.",
                    symbol=symbol,
                    reason="invalid_timestamp",
                )
            if timestamp.tzinfo is None:
                raise PaperValuationError(
                    f"Invalid market price timestamp for '{symbol}': naive datetime is rejected. Timestamps must be timezone-aware (UTC).",
                    symbol=symbol,
                    reason="naive_timestamp",
                )

        with self._lock:
            existing = self._market_prices.get(symbol)
            existing_ts = existing[1] if existing is not None else None
            if existing_ts is not None and timestamp is not None and timestamp < existing_ts:
                # Out-of-order older quote rejected!
                return False

            final_ts = timestamp if timestamp is not None else existing_ts
            self._market_prices[symbol] = (float(price), final_ts)
            self._price_metadata[symbol] = {
                "source_time": final_ts,
                "receipt_time": utc_now(),
                "is_closing_price": is_closing_price,
            }
            return True

    def get_market_price_metadata(self, symbol: str) -> dict[str, Any] | None:
        """Get price metadata (source time, receipt time, closing mark flag)."""
        with self._lock:
            meta = self._price_metadata.get(symbol)
            return dict(meta) if meta is not None else None

    def update_market_prices(
        self,
        prices: Mapping[str, float | tuple[float, UTCDateTime | None] | tuple[float, UTCDateTime | None, bool]],
    ) -> None:
        """Batch update market prices from a mapping."""
        for sym, val in prices.items():
            if isinstance(val, tuple):
                if len(val) >= 3:
                    p, ts, is_closing = val[0], val[1], val[2]
                    self.set_market_price(sym, p, ts, is_closing_price=bool(is_closing))
                else:
                    p, ts = val[0], val[1]
                    self.set_market_price(sym, p, ts)
            else:
                self.set_market_price(sym, val)

    def get_market_price(self, symbol: str) -> tuple[float, UTCDateTime | None] | None:
        """Get registered market price and timestamp for a symbol."""
        with self._lock:
            return self._market_prices.get(symbol)

    def get_all_market_prices(self) -> dict[str, tuple[float, UTCDateTime | None]]:
        """Return a copy of all registered market prices."""
        with self._lock:
            return dict(self._market_prices)

    def _resolve_market_price(
        self,
        symbol: str,
        current_prices: Mapping[str, float | tuple[float, UTCDateTime | None]] | None = None,
        *,
        max_age_seconds: float | None = None,
        as_of: UTCDateTime | None = None,
    ) -> tuple[float, str | None]:
        """Resolve current market price for a symbol. Returns (price, error_reason)."""
        raw_val = None
        ts = None
        is_closing = False

        if current_prices is not None:
            if symbol in current_prices:
                val = current_prices[symbol]
                if isinstance(val, tuple):
                    raw_val, ts = val[0], val[1]
                    if len(val) >= 3:
                        is_closing = bool(val[2])
                else:
                    raw_val = val
                    # A bare float has no observation timestamp. It must fail closed
                    # under a freshness TTL instead of using the position open time.
                    ts = None
            else:
                return 0.0, "missing_price"
        elif symbol in self._market_prices:
            raw_val, ts = self._market_prices[symbol]
            meta = self._price_metadata.get(symbol, {})
            is_closing = meta.get("is_closing_price", False)

        if raw_val is None:
            return 0.0, "missing_price"

        try:
            num = float(raw_val)
        except (ValueError, TypeError):
            return 0.0, "invalid_price"

        if num <= 0.0 or math.isnan(num) or math.isinf(num):
            return 0.0, "invalid_price"

        # Determine effective freshness TTL
        effective_ttl = max_age_seconds
        if effective_ttl is None and self._config is not None:
            effective_ttl = self._config.get_max_age_seconds(self._market_id)

        if effective_ttl is not None:
            if ts is None:
                # Missing timestamp cannot bypass freshness validation!
                return 0.0, "timestamp_unknown"

            if ts.tzinfo is None:
                return 0.0, "naive_timestamp"

            now = as_of or utc_now()
            if now.tzinfo is None:
                raise PaperValuationError("as_of evaluation timestamp must be timezone-aware (UTC).", symbol=symbol, reason="naive_timestamp")

            # Check if quote qualifies as an authoritative off-hours closing mark
            from paper_trading.market_session import is_valid_closing_mark_off_hours
            if is_closing or is_valid_closing_mark_off_hours(self._market_id, ts, as_of=now):
                # Valid off-hours closing mark; accepted for off-hours valuation
                pass
            else:
                age = (now - ts).total_seconds()
                if age < 0:
                    return 0.0, "future_timestamp"
                if age > effective_ttl:
                    return 0.0, "stale_price"

        return num, None

    def open_positions(self) -> tuple[PositionLedgerEntry, ...]:
        """Return open positions based on latest entry per position_id (not per symbol)."""
        with self._lock:
            latest: dict[str, PositionLedgerEntry] = {}
            for entry in self._position_ledger.entries():
                if self._market_id and not _is_same_market(self._market_id, entry.market):
                    continue
                latest.pop(entry.position_id, None)
                latest[entry.position_id] = entry
            return tuple(e for e in latest.values() if e.status == PositionStatus.OPEN)

    def open_positions_for_symbol(
        self,
        symbol: str,
        market: str | None = None,
    ) -> tuple[PositionLedgerEntry, ...]:
        """Return open positions matching canonical symbol and optional venue."""
        with self._lock:
            rows = self.open_positions()
            matches: list[PositionLedgerEntry] = []
            for row in rows:
                try:
                    row_key = canonical_position_key(row.market, row.symbol)
                    if market is None:
                        target_symbol = canonical_position_key(row.market, symbol)[1]
                        if row_key[1] == target_symbol:
                            matches.append(row)
                    else:
                        target_key = canonical_position_key(market, symbol)
                        if row_key == target_key:
                            matches.append(row)
                except ValueError:
                    if row.symbol == symbol and (market is None or row.market == market):
                        matches.append(row)
            return tuple(matches)

    def duplicate_open_position_groups(
        self,
    ) -> dict[tuple[str, str], tuple[PositionLedgerEntry, ...]]:
        """Return canonical symbol/venue groups with more than one open row."""
        with self._lock:
            groups = group_open_positions_by_key(self.open_positions())
            return {key: tuple(rows) for key, rows in groups.items() if len(rows) > 1}

    def closed_positions(self) -> tuple[PositionLedgerEntry, ...]:
        """Return all closed positions."""
        with self._lock:
            return tuple(
                e for e in self._position_ledger.entries()
                if e.status == PositionStatus.CLOSED and (not self._market_id or _is_same_market(self._market_id, e.market))
            )

    def compute_unrealized_pnl(
        self,
        current_prices: Mapping[str, float | tuple[float, UTCDateTime | None]] | None = None,
        *,
        strict: bool = False,
        max_age_seconds: float | None = None,
        as_of: UTCDateTime | None = None,
    ) -> tuple[float, tuple[str, ...], dict[str, str]]:
        """Compute total unrealized PnL and return (pnl, unpriced_symbols, unpriced_reasons).

        If strict=True and any open position lacks a valid, fresh price,
        raises PaperValuationError.
        """
        with self._lock:
            open_rows = self.open_positions()
            if not open_rows:
                return 0.0, (), {}

            total_unrealized = 0.0
            unpriced: list[str] = []
            unpriced_reasons: dict[str, str] = {}

            for pos in open_rows:
                price, err = self._resolve_market_price(
                    pos.symbol,
                    current_prices=current_prices,
                    max_age_seconds=max_age_seconds,
                    as_of=as_of,
                )
                if err is not None:
                    if strict:
                        raise PaperValuationError(
                            f"Cannot calculate unrealized PnL: {err} for open position '{pos.symbol}'. "
                            "Entry price cannot be silently assumed.",
                            symbol=pos.symbol,
                            reason=err,
                        )
                    unpriced.append(pos.symbol)
                    unpriced_reasons[pos.symbol] = err
                    continue

                if pos.side == PaperOrderSide.BUY:
                    total_unrealized += pos.quantity * (price - pos.fill_price)
                elif pos.side == PaperOrderSide.SELL:
                    total_unrealized += pos.quantity * (pos.fill_price - price)

            return total_unrealized, tuple(unpriced), unpriced_reasons

    def _compute_equity(
        self,
        current_prices: Mapping[str, float | tuple[float, UTCDateTime | None]] | None = None,
        *,
        strict: bool = False,
        max_age_seconds: float | None = None,
        as_of: UTCDateTime | None = None,
    ) -> tuple[float, float, str, tuple[str, ...], dict[str, str], float | None]:
        """Compute equity and unrealized PnL.

        Returns (equity, unrealized_pnl, valuation_status, unpriced_symbols, unpriced_reasons, estimated_equity).
        """
        open_rows = self.open_positions()
        if not open_rows:
            return self._cash, 0.0, "cash_only", (), {}, None

        unrealized_pnl, unpriced, unpriced_reasons = self.compute_unrealized_pnl(
            current_prices,
            strict=strict,
            max_age_seconds=max_age_seconds,
            as_of=as_of,
        )

        total_open_cost = sum(
            p.quantity * p.fill_price if p.side == PaperOrderSide.BUY else -p.quantity * p.fill_price
            for p in open_rows
        )

        if not unpriced:
            equity = self._cash + total_open_cost + unrealized_pnl
            return equity, unrealized_pnl, "marked_to_market", (), {}, None

        # Incomplete valuation: some positions have no valid fresh market price
        priced_positions = [p for p in open_rows if p.symbol not in unpriced]
        priced_val = 0.0
        for p in priced_positions:
            pr, _ = self._resolve_market_price(
                p.symbol,
                current_prices=current_prices,
                as_of=as_of,
                max_age_seconds=max_age_seconds,
            )
            priced_val += p.quantity * pr if p.side == PaperOrderSide.BUY else -p.quantity * pr

        incomplete_equity = self._cash + priced_val
        unpriced_positions = [p for p in open_rows if p.symbol in unpriced]
        unpriced_cost = sum(
            p.quantity * p.fill_price if p.side == PaperOrderSide.BUY else -p.quantity * p.fill_price
            for p in unpriced_positions
        )
        estimated_equity = self._cash + priced_val + unpriced_cost

        return incomplete_equity, unrealized_pnl, "incomplete", unpriced, unpriced_reasons, estimated_equity

    def rollback_open(
        self,
        position: PositionLedgerEntry,
        pnl: PnLLedgerEntry,
        *,
        old_cash: float,
        old_peak: float,
        old_max_drawdown: float | None = None,
        had_price: bool,
        old_price: tuple[float, UTCDateTime | None] | None,
        had_meta: bool,
        old_meta: dict[str, Any] | None,
    ) -> None:
        """Undo an in-memory open when durable persistence fails."""
        with self._lock:
            self._position_ledger._rollback_append(position)
            self._pnl_ledger._rollback_append(pnl)
            self._cash = old_cash
            self._peak_equity = old_peak
            self._max_drawdown = (
                old_max_drawdown
                if old_max_drawdown is not None
                else self._restore_max_drawdown()
            )
            if had_price and old_price is not None:
                self._market_prices[position.symbol] = old_price
                if had_meta and old_meta is not None:
                    self._price_metadata[position.symbol] = old_meta
            else:
                self._market_prices.pop(position.symbol, None)
                self._price_metadata.pop(position.symbol, None)
            self._discard_store_pending_high_water(pnl.fill_id)

    def rollback_close(
        self,
        position: PositionLedgerEntry,
        pnl: PnLLedgerEntry,
        *,
        old_cash: float,
        old_peak: float,
        old_max_drawdown: float | None = None,
    ) -> None:
        """Undo an in-memory close when durable persistence fails."""
        with self._lock:
            self._position_ledger._rollback_append(position)
            self._pnl_ledger._rollback_append(pnl)
            self._cash = old_cash
            self._peak_equity = old_peak
            self._max_drawdown = (
                old_max_drawdown
                if old_max_drawdown is not None
                else self._restore_max_drawdown()
            )
            self._discard_store_pending_high_water(pnl.fill_id)

    def apply_open(
        self,
        *,
        position_id: str,
        trade_id: str,
        fill_id: str,
        symbol: str,
        market: str,
        side: PaperOrderSide,
        quantity: float,
        entry_price: float,
        fill_price: float,
        commission: float,
        slippage: float,
        timestamp: UTCDateTime,
        currency: str | None = None,
        current_price: float | None = None,
    ) -> tuple[PositionLedgerEntry, PnLLedgerEntry, PaperPortfolioState]:
        """Open a new position and record PnL snapshot.

        Enforces cash protection: rejects BUY when available cash cannot cover
        notional plus commission, preventing negative cash.
        """
        if self._market_id is not None and not _is_same_market(self._market_id, market):
            raise PaperMarketMismatchError(
                f"Cannot open position in market '{market}' on portfolio manager configured for '{self._market_id}'",
                expected=self._market_id,
                actual=market,
            )
        if self._quote_currency is not None and currency is not None and currency != self._quote_currency:
            raise PaperCurrencyMismatchError(
                f"Cannot open position with currency '{currency}' on portfolio manager configured for '{self._quote_currency}'",
                expected=self._quote_currency,
                actual=currency,
            )
        # Binance Spot-only execution scope and strict long-only guard.
        # These run before locks, prices, ledgers, or cash change.
        authorize_execution_market(market)
        if side == PaperOrderSide.SELL:
            raise PaperShortSellRejectedError(
                f"SELL rejected for '{symbol}': SELL cannot open a new position; paper trading is long-only",
                symbol=symbol,
            )
        notional = quantity * fill_price
        with self._lock:
            # At most one open position per canonical symbol and venue. Check before
            # any cash, price, ledger, or store mutation can occur.
            try:
                target_key = canonical_position_key(market, symbol)
            except ValueError as exc:
                raise PaperOrchestrationError(
                    f"Cannot open position for '{symbol}' in market '{market}': {exc}"
                ) from exc
            matching_open = [
                row
                for row in self.open_positions()
                if canonical_position_key(row.market, row.symbol) == target_key
            ]
            if matching_open:
                ids = tuple(row.position_id for row in matching_open)
                if len(matching_open) > 1:
                    message = (
                        f"Cannot open position for '{symbol}' in market '{market}': "
                        f"pre-existing duplicate open positions {ids} exist; repair requires separate approval"
                    )
                else:
                    message = (
                        f"Duplicate open position rejected for '{symbol}' in market '{market}': "
                        f"open position {ids[0]} already exists"
                    )
                raise PaperDuplicateOpenPositionError(
                    message,
                    symbol=symbol,
                    market=market,
                    position_ids=ids,
                )
            required_cash = 0.0
            if side == PaperOrderSide.BUY:
                required_cash = notional + commission
                if self._cash < required_cash:
                    raise PaperInsufficientCashError(
                        f"Insufficient cash for BUY {symbol}: required {required_cash:.4f} "
                        f"(notional {notional:.4f} + commission {commission:.4f}), "
                        f"available {self._cash:.4f}",
                        required=required_cash,
                        available=self._cash,
                    )

            if current_price is not None:
                if (
                    isinstance(current_price, (int, float))
                    and not isinstance(current_price, bool)
                    and current_price > 0.0
                    and not (math.isnan(current_price) or math.isinf(current_price))
                ):
                    if timestamp is not None and timestamp.tzinfo is None:
                        raise PaperValuationError(
                            f"Invalid current market price timestamp for '{symbol}': naive datetime is rejected.",
                            symbol=symbol,
                            reason="naive_timestamp",
                        )
                else:
                    raise PaperValuationError(
                        f"Invalid current market price for '{symbol}': {current_price}. Price must be a positive finite number.",
                        symbol=symbol,
                        reason="invalid_price",
                    )

            position = PositionLedgerEntry(
                position_id=position_id,
                symbol=symbol,
                market=market,
                currency=currency,
                side=side,
                quantity=quantity,
                entry_price=entry_price,
                fill_price=fill_price,
                status=PositionStatus.OPEN,
                opened_at=timestamp,
                closed_at=None,
                fill_id=fill_id,
                trade_id=trade_id,
            )

            old_cash = self._cash
            old_peak = self._peak_equity
            old_max_drawdown = self._max_drawdown
            had_price = symbol in self._market_prices
            old_price = self._market_prices.get(symbol)
            had_meta = symbol in self._price_metadata
            old_meta = self._price_metadata.get(symbol)
            pnl_row: PnLLedgerEntry | None = None
            try:
                if current_price is not None:
                    self.set_market_price(symbol, current_price, timestamp=timestamp)
                if side == PaperOrderSide.BUY:
                    self._cash -= required_cash
                elif side == PaperOrderSide.SELL:
                    self._cash += notional - commission
                self._position_ledger.append(position)

                equity, _, val_status, _, _, _ = self._compute_equity(as_of=timestamp)
                if val_status == "incomplete":
                    # Incomplete valuation: do not update peak equity or persist false drawdown!
                    last_drawdown = self._pnl_ledger.entries()[-1].drawdown if self._pnl_ledger.entries() else 0.0
                    drawdown = last_drawdown
                else:
                    self._peak_equity = max(self._peak_equity, equity)
                    drawdown = max(0.0, self._peak_equity - equity)
                    self._max_drawdown = max(self._max_drawdown, drawdown)

                pnl_row = PnLLedgerEntry(
                    trade_id=trade_id,
                    position_id=position_id,
                    symbol=symbol,
                    market=market,
                    currency=currency,
                    realized_pnl=0.0,
                    unrealized_pnl=0.0,
                    commission=commission,
                    slippage=slippage,
                    running_equity=equity,
                    drawdown=drawdown,
                    peak_equity=self._peak_equity,
                    timestamp=timestamp,
                    fill_id=fill_id,
                )
                self._pnl_ledger.append(pnl_row)
                return position, pnl_row, self.snapshot(
                    timestamp, _defer_high_water_key=fill_id
                )
            except Exception:
                self._position_ledger._rollback_append(position)
                if pnl_row is not None:
                    self._pnl_ledger._rollback_append(pnl_row)
                self._cash = old_cash
                self._peak_equity = old_peak
                self._max_drawdown = old_max_drawdown
                if had_price:
                    self._market_prices[symbol] = old_price  # type: ignore[assignment]
                else:
                    self._market_prices.pop(symbol, None)
                if had_meta:
                    self._price_metadata[symbol] = old_meta  # type: ignore[assignment]
                else:
                    self._price_metadata.pop(symbol, None)
                self._discard_store_pending_high_water(fill_id)
                raise

    def apply_close(
        self,
        open_position: PositionLedgerEntry,
        *,
        trade_id: str,
        fill_id: str,
        fill_price: float,
        commission: float,
        slippage: float,
        timestamp: UTCDateTime,
        currency: str | None = None,
    ) -> tuple[PositionLedgerEntry, PnLLedgerEntry, PaperPortfolioState]:
        """Close an open position and realize PnL."""
        if open_position.status != PositionStatus.OPEN:
            raise PaperOrchestrationError(
                f"Cannot close position {open_position.position_id}: status={open_position.status}"
            )
        if self._market_id is not None and not _is_same_market(self._market_id, open_position.market):
            raise PaperMarketMismatchError(
                f"Cannot close position in market '{open_position.market}' on portfolio manager configured for '{self._market_id}'",
                expected=self._market_id,
                actual=open_position.market,
            )
        # Existing legacy records marked generic "crypto" may still be closed.
        authorize_execution_market(open_position.market, allow_generic_crypto=True)
        res_currency = currency or open_position.currency
        qty = open_position.quantity
        with self._lock:
            try:
                target_key = canonical_position_key(open_position.market, open_position.symbol)
            except ValueError as exc:
                raise PaperOrchestrationError(
                    f"Cannot close position {open_position.position_id}: {exc}"
                ) from exc
            matching_open = [
                row
                for row in self.open_positions()
                if canonical_position_key(row.market, row.symbol) == target_key
            ]
            if len(matching_open) > 1:
                ids = tuple(row.position_id for row in matching_open)
                raise PaperDuplicateOpenPositionError(
                    f"Refusing automatic exit for '{open_position.symbol}' in market "
                    f"'{open_position.market}': multiple open positions {ids} exist; "
                    "repair requires separate approval",
                    symbol=open_position.symbol,
                    market=open_position.market,
                    position_ids=ids,
                )
            old_cash = self._cash
            old_peak = self._peak_equity
            old_max_drawdown = self._max_drawdown
            closed: PositionLedgerEntry | None = None
            pnl_row: PnLLedgerEntry | None = None
            try:
                if open_position.side == PaperOrderSide.BUY:
                    realized = (fill_price - open_position.entry_price) * qty - commission
                    self._cash += qty * fill_price - commission
                else:
                    realized = (open_position.entry_price - fill_price) * qty - commission
                    self._cash -= qty * fill_price + commission

                closed = PositionLedgerEntry(
                    position_id=open_position.position_id,
                    symbol=open_position.symbol,
                    market=open_position.market,
                    currency=res_currency,
                    side=open_position.side,
                    quantity=qty,
                    entry_price=open_position.entry_price,
                    fill_price=fill_price,
                    status=PositionStatus.CLOSED,
                    opened_at=open_position.opened_at,
                    closed_at=timestamp,
                    fill_id=fill_id,
                    trade_id=trade_id,
                )
                self._position_ledger.append(closed)

                equity, _, val_status, _, _, _ = self._compute_equity(as_of=timestamp)
                if val_status == "incomplete":
                    # Incomplete valuation: do not update peak equity or persist false drawdown!
                    last_drawdown = self._pnl_ledger.entries()[-1].drawdown if self._pnl_ledger.entries() else 0.0
                    drawdown = last_drawdown
                else:
                    self._peak_equity = max(self._peak_equity, equity)
                    drawdown = max(0.0, self._peak_equity - equity)
                    self._max_drawdown = max(self._max_drawdown, drawdown)

                pnl_row = PnLLedgerEntry(
                    trade_id=trade_id,
                    position_id=open_position.position_id,
                    symbol=open_position.symbol,
                    market=open_position.market,
                    currency=res_currency,
                    realized_pnl=realized,
                    unrealized_pnl=0.0,
                    commission=commission,
                    slippage=slippage,
                    running_equity=equity,
                    drawdown=drawdown,
                    peak_equity=self._peak_equity,
                    timestamp=timestamp,
                    fill_id=fill_id,
                )
                self._pnl_ledger.append(pnl_row)
                return closed, pnl_row, self.snapshot(
                    timestamp, _defer_high_water_key=fill_id
                )
            except Exception:
                if closed is not None:
                    self._position_ledger._rollback_append(closed)
                if pnl_row is not None:
                    self._pnl_ledger._rollback_append(pnl_row)
                self._cash = old_cash
                self._peak_equity = old_peak
                self._max_drawdown = old_max_drawdown
                self._discard_store_pending_high_water(fill_id)
                raise

    def snapshot(
        self,
        timestamp: UTCDateTime,
        *,
        current_prices: Mapping[str, float | tuple[float, UTCDateTime | None]] | None = None,
        strict: bool = False,
        max_age_seconds: float | None = None,
        _defer_high_water_key: str | None = None,
    ) -> PaperPortfolioState:
        """Capture the current portfolio state with mark-to-market valuation."""
        with self._lock:
            open_rows = self.open_positions()
            closed_rows = self.closed_positions()
            equity, unrealized, val_status, unpriced, unpriced_reasons, est_equity = self._compute_equity(
                current_prices=current_prices,
                strict=strict,
                max_age_seconds=max_age_seconds,
                as_of=timestamp,
            )
            # Only complete, valid, fresh valuations advance the authoritative
            # high-water mark. Incomplete/stale/invalid valuations never do.
            if val_status != "incomplete":
                peak_equity, current_drawdown, max_drawdown = self._record_complete_valuation(
                    equity, timestamp, defer_key=_defer_high_water_key
                )
            else:
                peak_equity = self._peak_equity
                current_drawdown = None
                max_drawdown = self._max_drawdown
            margin_used = sum(p.quantity * p.fill_price for p in open_rows)
            return PaperPortfolioState(
                cash=self._cash,
                equity=equity,
                margin_used=margin_used,
                free_margin=equity - margin_used,
                open_positions=open_rows,
                closed_positions=closed_rows,
                peak_equity=peak_equity,
                current_drawdown=current_drawdown,
                max_drawdown=max_drawdown,
                updated_at=timestamp,
                unrealized_pnl=unrealized,
                valuation_status=val_status,
                unpriced_symbols=unpriced,
                unpriced_reasons=unpriced_reasons,
                estimated_equity=est_equity,
            )
