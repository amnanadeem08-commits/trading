"""Append-only position ledger."""

from __future__ import annotations

from threading import RLock

from paper_trading.contracts.ledger import PositionLedgerEntry, PositionStatus
from paper_trading.execution_scope import (
    canonical_position_key,
    group_open_positions_by_key,
)


class PositionLedger:
    """Append-only position ledger (no updates/deletes)."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._entries: list[PositionLedgerEntry] = []

    def append(self, entry: PositionLedgerEntry) -> PositionLedgerEntry:
        with self._lock:
            self._entries.append(entry)
            return entry

    def _rollback_append(self, entry: PositionLedgerEntry) -> None:
        """Remove the last row only if it is this entry (failed open compensation)."""
        with self._lock:
            if self._entries and self._entries[-1] is entry:
                self._entries.pop()

    def entries(self) -> tuple[PositionLedgerEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def _latest_per_position_id(self) -> list[PositionLedgerEntry]:
        latest: dict[str, PositionLedgerEntry] = {}
        for entry in self._entries:
            latest.pop(entry.position_id, None)
            latest[entry.position_id] = entry
        return list(latest.values())

    def open_positions(self) -> tuple[PositionLedgerEntry, ...]:
        """Return all currently open positions based on latest row per position_id."""
        with self._lock:
            return tuple(
                e for e in self._latest_per_position_id() if e.status == PositionStatus.OPEN
            )

    def duplicate_open_position_groups(
        self,
    ) -> dict[tuple[str, str], tuple[PositionLedgerEntry, ...]]:
        """Return canonical symbol/venue groups that have more than one open position."""
        with self._lock:
            groups = group_open_positions_by_key(self.open_positions())
            return {key: tuple(rows) for key, rows in groups.items() if len(rows) > 1}

    def open_positions_for_symbol(
        self,
        symbol: str,
        market: str | None = None,
    ) -> tuple[PositionLedgerEntry, ...]:
        """Return all open rows matching a canonical symbol and optional venue."""
        with self._lock:
            rows = self.open_positions()
            matches: list[PositionLedgerEntry] = []
            for row in rows:
                row_key = canonical_position_key(row.market, row.symbol)
                if market is None:
                    if row_key[1] == canonical_position_key(row.market, symbol)[1]:
                        matches.append(row)
                else:
                    target_key = canonical_position_key(market, symbol)
                    if row_key == target_key:
                        matches.append(row)
            return tuple(matches)

    def open_for_symbol(
        self,
        symbol: str,
        market: str | None = None,
    ) -> PositionLedgerEntry | None:
        rows = self.open_positions_for_symbol(symbol, market)
        return rows[-1] if rows else None

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_default_position_ledger: PositionLedger | None = None
_ledger_lock = RLock()


def get_position_ledger() -> PositionLedger:
    global _default_position_ledger
    with _ledger_lock:
        if _default_position_ledger is None:
            _default_position_ledger = PositionLedger()
        return _default_position_ledger


def reset_position_ledger() -> None:
    global _default_position_ledger
    with _ledger_lock:
        _default_position_ledger = None
