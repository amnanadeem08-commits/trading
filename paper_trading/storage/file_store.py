"""Durable append-only file persistence store for paper trading."""

from __future__ import annotations

import json
import logging
import math
import os
import sys
import time
import uuid
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Any

from pydantic import ValidationError

from models.common import UTCDateTime, utc_now
from paper_trading.contracts.fill import FillConfig, SimulatedFill
from paper_trading.contracts.journal import PaperJournalEntry
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.contracts.portfolio import PaperPortfolioState
from paper_trading.exceptions import (
    PaperCurrencyMismatchError,
    PaperIntegrityError,
    PaperMarketMismatchError,
    PaperQuarantinePersistenceError,
    PaperRecordImmutableError,
    PaperStorageError,
    PaperStorageLockError,
    PaperTransactionError,
    PaperTransactionQuarantineError,
    PaperValuationError,
    TransactionOutcome,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CorruptedRecordInfo:
    """Diagnostic details of a corrupt or malformed line encountered during file store replay."""

    file_path: Path
    line_number: int
    raw_content: str
    error_message: str


@dataclass(frozen=True)
class IntegrityReport:
    """Integrity and reconciliation status across append-only persistence files."""

    is_clean: bool
    orphaned_orders: tuple[str, ...]
    incomplete_fills: tuple[str, ...]
    unmatched_positions: tuple[str, ...]
    missing_pnl_entries: tuple[str, ...]
    corrupted_records: tuple[CorruptedRecordInfo, ...]
    cross_market_entries: tuple[str, ...]
    total_orders: int
    total_fills: int
    total_positions: int
    total_pnl_entries: int
    total_journal_entries: int
    orphaned_fills: tuple[str, ...] = ()


class StorageProcessLock:
    """Safe cross-process file lock compatible with Windows and POSIX environments."""

    def __init__(
        self,
        lock_path: Path,
        *,
        timeout: float = 10.0,
        poll_interval: float = 0.05,
    ) -> None:
        self._lock_path = lock_path
        self._timeout = timeout
        self._poll_interval = poll_interval
        self._file: Any = None
        self._lock_count: int = 0

    def acquire(self) -> None:
        if self._lock_count > 0:
            self._lock_count += 1
            return
        start_time = time.monotonic()
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self._lock_path.open("a+b")

        while True:
            try:
                self._lock_file(self._file)
                self._lock_count = 1
                return
            except (OSError, PermissionError, BlockingIOError) as exc:
                elapsed = time.monotonic() - start_time
                if elapsed >= self._timeout:
                    self._file.close()
                    self._file = None
                    msg = (
                        f"Failed to acquire cross-process paper store lock on {self._lock_path} "
                        f"after {self._timeout:.1f}s timeout."
                    )
                    raise PaperStorageLockError(msg) from exc
                time.sleep(self._poll_interval)

    def release(self) -> None:
        if self._lock_count > 1:
            self._lock_count -= 1
            return
        if self._lock_count == 1:
            self._lock_count = 0
            if self._file is not None:
                try:
                    self._unlock_file(self._file)
                finally:
                    self._file.close()
                    self._file = None

    def _lock_file(self, file_obj: Any) -> None:
        if sys.platform == "win32":
            import msvcrt

            file_obj.seek(0)
            msvcrt.locking(file_obj.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_file(self, file_obj: Any) -> None:
        if sys.platform == "win32":
            import msvcrt

            file_obj.seek(0)
            msvcrt.locking(file_obj.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)

    def __enter__(self) -> StorageProcessLock:
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()


from paper_trading.market_session import is_crypto_market, is_psx_market


def _is_same_market(m1: str, m2: str) -> bool:
    if is_psx_market(m1) and is_psx_market(m2):
        return True
    if is_crypto_market(m1) and is_crypto_market(m2):
        return True
    return m1.strip().lower().split(":")[0] == m2.strip().lower().split(":")[0]


class FilePaperTradingStore:
    """Durable append-only store for paper trading sessions, fills, positions, pnl, and journals."""

    def __init__(
        self,
        base_dir: Path | str,
        *,
        market_id: str | None = None,
        quote_currency: str | None = None,
        max_records: int = 50_000,
        orders_filename: str = "orders.jsonl",
        fills_filename: str = "fills.jsonl",
        positions_filename: str = "positions.jsonl",
        pnl_filename: str = "pnl.jsonl",
        journal_filename: str = "journal.jsonl",
        transactions_filename: str = "transactions.jsonl",
        high_water_filename: str = "high_water_state.json",
        lock_timeout: float = 10.0,
    ) -> None:
        self._base_dir = Path(base_dir).resolve()
        self._market_id = market_id
        self._quote_currency = quote_currency
        self._max_records = max_records
        self._orders_path = self._base_dir / orders_filename
        self._fills_path = self._base_dir / fills_filename
        self._positions_path = self._base_dir / positions_filename
        self._pnl_path = self._base_dir / pnl_filename
        self._journal_path = self._base_dir / journal_filename
        self._transactions_path = self._base_dir / transactions_filename
        self._high_water_path = self._base_dir / high_water_filename
        self._quarantine_path = self._base_dir / "quarantine.jsonl"
        self._lock_path = self._base_dir / ".store.lock"

        self._lock = RLock()
        self._process_lock = StorageProcessLock(self._lock_path, timeout=lock_timeout)
        self._corrupted_records: list[CorruptedRecordInfo] = []
        self._transaction_log: list[dict[str, Any]] = []
        self._transaction_depth: int = 0
        self._transaction_effective_statuses: dict[str, str] = {}
        self._transaction_meta: dict[str, dict[str, Any]] = {}
        self._started_transaction_order: list[str] = []
        self._unresolved_transactions: dict[str, dict[str, Any]] = {}
        self._durable_unresolved: set[str] = set()
        self._raw_identity: dict[str, set[Any]] = {}
        self._market_prices: dict[str, tuple[float, UTCDateTime | None]] = {}
        self._price_metadata: dict[str, dict[str, Any]] = {}
        self._peak_equity: float | None = None
        self._max_drawdown: float = 0.0
        self._last_equity: float | None = None
        self._high_water_scopes: dict[str, dict[str, Any]] = {}
        # Uncommitted high-water observations keyed by fill_id. They become
        # durable only when the owning transaction commits.
        self._pending_high_water: dict[str, list[dict[str, Any]]] = {}

        # In-memory indexes populated upon load
        self._orders: list[PaperOrderRequest] = []
        self._orders_by_id: dict[str, PaperOrderRequest] = {}
        self._orders_by_signal_id: dict[str, PaperOrderRequest] = {}
        self._orders_by_session_id: dict[str, PaperOrderRequest] = {}

        self._fills: list[SimulatedFill] = []
        self._fills_by_id: dict[str, SimulatedFill] = {}

        self._positions: list[PositionLedgerEntry] = []
        self._pnl_entries: list[PnLLedgerEntry] = []

        self._journal_entries: list[PaperJournalEntry] = []
        self._journal_entries_by_id: dict[str, PaperJournalEntry] = {}

        self._base_dir.mkdir(parents=True, exist_ok=True)
        with self._lock, self._process_lock:
            self._load_from_disk()

    @property
    def market_id(self) -> str | None:
        return self._market_id

    @property
    def quote_currency(self) -> str | None:
        return self._quote_currency

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    @property
    def orders_path(self) -> Path:
        return self._orders_path

    @property
    def fills_path(self) -> Path:
        return self._fills_path

    @property
    def positions_path(self) -> Path:
        return self._positions_path

    @property
    def pnl_path(self) -> Path:
        return self._pnl_path

    @property
    def journal_path(self) -> Path:
        return self._journal_path

    @property
    def quarantine_path(self) -> Path:
        return self._quarantine_path

    @property
    def high_water_state_path(self) -> Path:
        return self._high_water_path

    @property
    def corrupted_records(self) -> tuple[CorruptedRecordInfo, ...]:
        return tuple(self._corrupted_records)

    @property
    def unresolved_transaction_ids(self) -> tuple[str, ...]:
        """Return transaction IDs whose durable outcome is still unresolved."""
        with self._lock:
            return tuple(sorted(self._unresolved_transactions))

    @property
    def is_quarantined(self) -> bool:
        """True while at least one unresolved transaction quarantines this portfolio."""
        with self._lock:
            return bool(self._unresolved_transactions)

    def reload(self) -> None:
        """Reload all state from disk."""
        with self._lock, self._process_lock:
            in_memory_only_unresolved = {
                tid: meta
                for tid, meta in self._unresolved_transactions.items()
                if tid not in self._durable_unresolved
            }
            self._orders.clear()
            self._orders_by_id.clear()
            self._orders_by_signal_id.clear()
            self._orders_by_session_id.clear()
            self._fills.clear()
            self._fills_by_id.clear()
            self._positions.clear()
            self._pnl_entries.clear()
            self._journal_entries.clear()
            self._transaction_log.clear()
            self._transaction_effective_statuses.clear()
            self._transaction_meta.clear()
            self._started_transaction_order.clear()
            self._unresolved_transactions.clear()
            self._durable_unresolved.clear()
            self._raw_identity.clear()
            self._journal_entries_by_id.clear()
            self._corrupted_records.clear()
            self._peak_equity = None
            self._max_drawdown = 0.0
            self._last_equity = None
            self._load_from_disk()
            for tid, meta in in_memory_only_unresolved.items():
                if tid not in self._transaction_effective_statuses:
                    self._record_in_memory_unresolved(tid, meta)

    def _assert_integrity(self) -> None:
        """Validate integrity and raise PaperIntegrityError if the store is corrupted or unreconciled."""
        report = self.verify_integrity()
        if not report.is_clean:
            details: dict[str, object] = {
                "orphaned_orders": report.orphaned_orders,
                "orphaned_fills": report.orphaned_fills,
                "incomplete_fills": report.incomplete_fills,
                "unmatched_positions": report.unmatched_positions,
                "missing_pnl_entries": report.missing_pnl_entries,
                "cross_market_entries": report.cross_market_entries,
                "corrupted_records": [
                    {
                        "file_path": str(c.file_path),
                        "line_number": c.line_number,
                        "raw_content": c.raw_content,
                        "error_message": c.error_message,
                    }
                    for c in report.corrupted_records
                ],
            }
            violations: list[str] = []
            if report.corrupted_records:
                violations.append(f"{len(report.corrupted_records)} corrupted record(s)")
            if report.orphaned_orders:
                violations.append(f"{len(report.orphaned_orders)} orphaned order(s)")
            if report.orphaned_fills:
                violations.append(f"{len(report.orphaned_fills)} orphaned fill(s)")
            if report.incomplete_fills:
                violations.append(f"{len(report.incomplete_fills)} incomplete fill(s)")
            if report.unmatched_positions:
                violations.append(f"{len(report.unmatched_positions)} unmatched position(s)")
            if report.missing_pnl_entries:
                violations.append(f"{len(report.missing_pnl_entries)} missing PnL entry(ies)")
            if report.cross_market_entries:
                violations.append(f"{len(report.cross_market_entries)} cross-market entry(ies)")
            summary = "; ".join(violations) or "unspecified integrity violation"
            raise PaperIntegrityError(
                f"Storage integrity check failed: {summary}. New transactions are blocked.",
                details=details,
            )

    @contextmanager
    def transaction(self) -> Generator[FilePaperTradingStore, None, None]:
        """Context manager holding cross-process lock and reloading fresh state from disk.

        Guarantees that read-check-execute-write sequences operate on authoritative,
        non-stale disk state and cannot be interleaved by concurrent processes.
        Fails closed with PaperIntegrityError if storage integrity is compromised.
        """
        with self._lock, self._process_lock:
            self.reload()
            self._assert_integrity()
            self._transaction_depth += 1
            try:
                yield self
            finally:
                self._transaction_depth -= 1

    # -------------------------------------------------------------------------
    # Disk Replay
    # -------------------------------------------------------------------------

    def _load_from_disk(self) -> None:
        """Replay all JSONL transaction files from disk."""
        # Authoritative durable portfolio high-water state (missing legacy file is safe).
        self._load_high_water_state()
        # 0. Transaction log (used for atomicity and crash recovery).
        # Fallback quarantine markers load first so a later WAL terminal marker
        # (committed/aborted) can still override them.
        self._transaction_log.clear()
        if self._quarantine_path.exists():
            with self._quarantine_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        txn = json.loads(line)
                        if isinstance(txn, dict) and txn.get("status") == "unresolved":
                            self._transaction_log.append(txn)
                    except (ValueError, json.JSONDecodeError) as exc:
                        self._corrupted_records.append(
                            CorruptedRecordInfo(
                                file_path=self._quarantine_path,
                                line_number=line_no,
                                raw_content=raw_line.rstrip("\r\n"),
                                error_message=str(exc),
                            )
                        )
                        logger.warning(
                            "Corrupted quarantine line at %s:%d: %s",
                            self._quarantine_path,
                            line_no,
                            exc,
                        )
        if self._transactions_path.exists():
            with self._transactions_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        txn = json.loads(line)
                        if isinstance(txn, dict):
                            self._transaction_log.append(txn)
                    except (ValueError, json.JSONDecodeError) as exc:
                        self._corrupted_records.append(
                            CorruptedRecordInfo(
                                file_path=self._transactions_path,
                                line_number=line_no,
                                raw_content=raw_line.rstrip("\r\n"),
                                error_message=str(exc),
                            )
                        )
                        logger.warning(
                            "Corrupted transaction line at %s:%d: %s",
                            self._transactions_path,
                            line_no,
                            exc,
                        )

        # 1. Orders
        if self._orders_path.exists():
            with self._orders_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        order = PaperOrderRequest.model_validate_json(line)
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        self._corrupted_records.append(
                            CorruptedRecordInfo(
                                file_path=self._orders_path,
                                line_number=line_no,
                                raw_content=raw_line.rstrip("\r\n"),
                                error_message=str(exc),
                            )
                        )
                        logger.warning(
                            "Corrupted order line at %s:%d: %s", self._orders_path, line_no, exc
                        )
                        continue

                    existing = self._orders_by_id.get(order.request_id)
                    if existing is not None:
                        if existing != order:
                            raise PaperRecordImmutableError(order.request_id)
                        continue

                    self._orders.append(order)
                    self._orders_by_id[order.request_id] = order
                    self._orders_by_signal_id[order.signal_id] = order
                    self._orders_by_session_id[order.session_id] = order

        # 2. Fills
        if self._fills_path.exists():
            with self._fills_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        fill = SimulatedFill.model_validate_json(line)
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        self._corrupted_records.append(
                            CorruptedRecordInfo(
                                file_path=self._fills_path,
                                line_number=line_no,
                                raw_content=raw_line.rstrip("\r\n"),
                                error_message=str(exc),
                            )
                        )
                        logger.warning(
                            "Corrupted fill line at %s:%d: %s", self._fills_path, line_no, exc
                        )
                        continue

                    existing_fill = self._fills_by_id.get(fill.fill_id)
                    if existing_fill is not None:
                        if existing_fill != fill:
                            raise PaperRecordImmutableError(fill.fill_id)
                        continue

                    self._fills.append(fill)
                    self._fills_by_id[fill.fill_id] = fill

        # 3. Positions
        if self._positions_path.exists():
            with self._positions_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        pos = PositionLedgerEntry.model_validate_json(line)
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        self._corrupted_records.append(
                            CorruptedRecordInfo(
                                file_path=self._positions_path,
                                line_number=line_no,
                                raw_content=raw_line.rstrip("\r\n"),
                                error_message=str(exc),
                            )
                        )
                        logger.warning(
                            "Corrupted position line at %s:%d: %s",
                            self._positions_path,
                            line_no,
                            exc,
                        )
                        continue
                    self._positions.append(pos)

        # 4. PnL entries
        if self._pnl_path.exists():
            with self._pnl_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        pnl = PnLLedgerEntry.model_validate_json(line)
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        self._corrupted_records.append(
                            CorruptedRecordInfo(
                                file_path=self._pnl_path,
                                line_number=line_no,
                                raw_content=raw_line.rstrip("\r\n"),
                                error_message=str(exc),
                            )
                        )
                        logger.warning(
                            "Corrupted pnl line at %s:%d: %s", self._pnl_path, line_no, exc
                        )
                        continue
                    self._pnl_entries.append(pnl)

        # 5. Journal entries
        if self._journal_path.exists():
            with self._journal_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        entry = PaperJournalEntry.model_validate_json(line)
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        self._corrupted_records.append(
                            CorruptedRecordInfo(
                                file_path=self._journal_path,
                                line_number=line_no,
                                raw_content=raw_line.rstrip("\r\n"),
                                error_message=str(exc),
                            )
                        )
                        logger.warning(
                            "Corrupted journal line at %s:%d: %s", self._journal_path, line_no, exc
                        )
                        continue

                    existing_entry = self._journal_entries_by_id.get(entry.journal_id)
                    if existing_entry is not None:
                        if existing_entry != entry:
                            raise PaperRecordImmutableError(entry.journal_id)
                        continue

                    self._journal_entries.append(entry)
                    self._journal_entries_by_id[entry.journal_id] = entry

        # Resolve exact WAL record identity, then hide records from uncommitted transactions.
        self._build_raw_identity()
        self._resolve_transaction_states()
        self._apply_transaction_visibility()

    def _build_raw_identity(self) -> None:
        """Index durable rows by exact transaction-specific identities."""
        self._raw_identity = {
            "orders": {o.request_id for o in self._orders},
            "fills": {f.fill_id for f in self._fills},
            "positions": {(p.position_id, p.fill_id) for p in self._positions},
            "pnl": {p.fill_id for p in self._pnl_entries},
            "journals": {j.journal_id for j in self._journal_entries},
        }

    @staticmethod
    def _normalize_identity_key(kind: str, item: Any) -> Any | None:
        if kind == "positions":
            if (
                isinstance(item, (list, tuple))
                and len(item) == 2
                and all(isinstance(x, str) and x for x in item)
            ):
                return (item[0], item[1])
            if isinstance(item, dict):
                pid = item.get("position_id")
                fid = item.get("fill_id")
                if isinstance(pid, str) and isinstance(fid, str) and pid and fid:
                    return (pid, fid)
            return None
        if isinstance(item, str) and item:
            return item
        return None

    def _derive_transaction_identity(
        self,
        meta: Mapping[str, Any],
    ) -> dict[str, list[Any]] | None:
        """Derive unambiguous record keys for one transaction, with legacy fallback.

        Legacy WAL entries have no ``record_identity``. Positions are matched by
        the exact ``(position_id, fill_id)`` pair, using the transaction's own
        fill/PnL identity. Ambiguous claims return None so callers fail closed.
        """
        raw_identity = meta.get("record_identity")
        identity_map = raw_identity if isinstance(raw_identity, Mapping) else {}
        records = meta.get("records") if isinstance(meta.get("records"), Mapping) else {}
        result: dict[str, list[Any]] = {}

        if "positions" in identity_map:
            keys: list[Any] = []
            for item in (identity_map.get("positions") or []):
                key = self._normalize_identity_key("positions", item)
                if key is None:
                    return None
                keys.append(key)
            result["positions"] = keys
        else:
            raw_positions = list(records.get("positions") or [])
            pos_keys: list[Any] = []
            for item in raw_positions:
                key = self._normalize_identity_key("positions", item)
                if key is not None:
                    pos_keys.append(key)
            if raw_positions and not pos_keys:
                raw_fills = list(records.get("fills") or [])
                raw_pnl = list(records.get("pnl") or [])
                if len(raw_positions) == len(raw_fills):
                    pos_keys = list(zip(raw_positions, raw_fills))
                elif len(raw_positions) == 1 and len(raw_pnl) == 1:
                    pos_keys = [(raw_positions[0], raw_pnl[0])]
                else:
                    return None
            result["positions"] = pos_keys

        for kind in ("orders", "fills", "pnl", "journals"):
            source = (
                identity_map.get(kind)
                if kind in identity_map
                else records.get(kind)
            )
            keys: list[Any] = []
            for item in (source or []):
                key = self._normalize_identity_key(kind, item)
                if key is None:
                    return None
                keys.append(key)
            result[kind] = keys

        if not any(result.values()):
            return None
        return result

    def _mark_transaction_anomaly(self, message: str) -> None:
        self._corrupted_records.append(
            CorruptedRecordInfo(
                file_path=self._transactions_path,
                line_number=0,
                raw_content="",
                error_message=message,
            )
        )
        logger.error("WAL transaction anomaly: %s", message)

    def _identity_present(self, identity: Mapping[str, Sequence[Any]]) -> bool:
        return all(
            key in self._raw_identity.get(kind, set())
            for kind, keys in identity.items()
            for key in keys
        )

    def _resolve_transaction_states(self) -> None:
        started_meta: dict[str, dict[str, Any]] = {}
        started_order: list[str] = []
        latest_terminal: dict[str, str] = {}
        meta_by_txn: dict[str, dict[str, Any]] = {}

        for txn in self._transaction_log:
            if not isinstance(txn, dict):
                continue
            tid = txn.get("transaction_id")
            if not isinstance(tid, str) or not tid:
                continue
            status = txn.get("status")
            meta = meta_by_txn.setdefault(tid, {})
            if isinstance(txn.get("records"), dict):
                meta["records"] = txn["records"]
            if isinstance(txn.get("record_identity"), dict):
                meta["record_identity"] = txn["record_identity"]
            if status == "started":
                if tid not in started_meta:
                    started_order.append(tid)
                started_meta[tid] = txn
            elif status in ("committed", "aborted", "unresolved"):
                latest_terminal[tid] = status
                if status == "unresolved" and isinstance(txn.get("reason"), str):
                    meta["reason"] = txn["reason"]

        for tid, st in started_meta.items():
            meta = meta_by_txn[tid]
            if "records" not in meta and isinstance(st.get("records"), dict):
                meta["records"] = st["records"]
            if "record_identity" not in meta and isinstance(st.get("record_identity"), dict):
                meta["record_identity"] = st["record_identity"]

        statuses: dict[str, str] = {}
        unresolved: dict[str, dict[str, Any]] = {}
        all_ids = list(started_order)
        for tid in meta_by_txn:
            if tid not in all_ids:
                all_ids.append(tid)

        for tid in all_ids:
            meta = meta_by_txn.get(tid, {})
            terminal = latest_terminal.get(tid)
            if terminal == "committed":
                statuses[tid] = "committed"
            elif terminal == "aborted":
                statuses[tid] = "aborted"
            elif terminal == "unresolved":
                statuses[tid] = "unresolved"
                unresolved[tid] = dict(meta)
            elif tid in started_meta:
                identity = self._derive_transaction_identity(meta)
                if identity is None:
                    self._mark_transaction_anomaly(
                        f"Transaction {tid} has no unambiguous record identity"
                    )
                    statuses[tid] = "invalid"
                elif self._identity_present(identity):
                    statuses[tid] = "committed"
                else:
                    statuses[tid] = "not_committed"

        self._transaction_effective_statuses = statuses
        self._transaction_meta = meta_by_txn
        self._started_transaction_order = started_order
        self._unresolved_transactions = unresolved
        self._durable_unresolved = set(unresolved)

    # -------------------------------------------------------------------------
    # Orders
    # -------------------------------------------------------------------------

    def _assert_public_single_record_write_allowed(self) -> None:
        """Block legacy single-record writes on quarantined or corrupt stores.

        Legacy incremental entity writes stay allowed so old callers can build
        partial states; WAL anomalies, corrupted records, quarantine markers
        and cross-market state fail closed.
        """
        if self._transaction_depth == 0:
            self.reload()
        if self._unresolved_transactions:
            raise PaperTransactionQuarantineError(
                tuple(sorted(self._unresolved_transactions))
            )
        cross_market: list[str] = []
        if self._market_id is not None:
            for o in self._orders:
                if not _is_same_market(self._market_id, o.market_id):
                    cross_market.append(f"order:{o.request_id}:{o.market_id}")
            for f in self._fills:
                if not _is_same_market(self._market_id, f.market_id):
                    cross_market.append(f"fill:{f.fill_id}:{f.market_id}")
            for p in self._positions:
                if not _is_same_market(self._market_id, p.market):
                    cross_market.append(f"position:{p.position_id}:{p.market}")
            for pnl in self._pnl_entries:
                if not _is_same_market(self._market_id, pnl.market):
                    cross_market.append(f"pnl:{pnl.trade_id}:{pnl.market}")
        else:
            distinct_markets = {p.market for p in self._positions}
            if len(distinct_markets) > 1:
                cross_market.append(f"mixed_markets:{','.join(sorted(distinct_markets))}")
        if self._corrupted_records or cross_market:
            details: dict[str, object] = {
                "corrupted_records": [
                    {
                        "file_path": str(c.file_path),
                        "line_number": c.line_number,
                        "raw_content": c.raw_content,
                        "error_message": c.error_message,
                    }
                    for c in self._corrupted_records
                ],
                "cross_market_entries": tuple(cross_market),
            }
            raise PaperIntegrityError(
                "Storage integrity check failed: legacy single-record write is blocked while the store is compromised.",
                details=details,
            )

    def record_order(self, order: PaperOrderRequest) -> PaperOrderRequest:
        """Persist a PaperOrderRequest into append-only orders.jsonl idempotently."""
        with self._lock, self._process_lock:
            self._assert_public_single_record_write_allowed()
            if self._market_id is not None and not _is_same_market(self._market_id, order.market_id):
                raise PaperMarketMismatchError(
                    f"Cannot record order for market '{order.market_id}' in store configured for '{self._market_id}'",
                    expected=self._market_id,
                    actual=order.market_id,
                )
            if self._quote_currency is not None and order.quote_currency and order.quote_currency != self._quote_currency:
                raise PaperCurrencyMismatchError(
                    f"Cannot record order with quote currency '{order.quote_currency}' in store configured for '{self._quote_currency}'",
                    expected=self._quote_currency,
                    actual=order.quote_currency,
                )
            existing = self._orders_by_id.get(order.request_id)
            if existing is not None:
                if existing != order:
                    raise PaperRecordImmutableError(order.request_id)
                return existing

            if len(self._orders) >= self._max_records:
                raise PaperStorageError(f"Store capacity exceeded: {self._max_records}")

            line = order.model_dump_json() + "\n"
            try:
                with self._orders_path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
            except OSError as exc:
                raise PaperStorageError(f"Failed to append to {self._orders_path}: {exc}") from exc

            self._orders.append(order)
            self._orders_by_id[order.request_id] = order
            self._orders_by_signal_id[order.signal_id] = order
            self._orders_by_session_id[order.session_id] = order
            return order

    def has_order_for_signal(self, signal_id: str) -> bool:
        with self._lock:
            return signal_id in self._orders_by_signal_id

    def has_order_for_session(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._orders_by_session_id

    def get_order(self, request_id: str) -> PaperOrderRequest | None:
        with self._lock:
            return self._orders_by_id.get(request_id)

    def list_orders(self) -> tuple[PaperOrderRequest, ...]:
        with self._lock:
            return tuple(self._orders)

    # -------------------------------------------------------------------------
    # Fills
    # -------------------------------------------------------------------------

    def record_fill(self, fill: SimulatedFill) -> SimulatedFill:
        """Persist a SimulatedFill into append-only fills.jsonl idempotently."""
        with self._lock, self._process_lock:
            self._assert_public_single_record_write_allowed()
            if self._market_id is not None and not _is_same_market(self._market_id, fill.market_id):
                raise PaperMarketMismatchError(
                    f"Cannot record fill for market '{fill.market_id}' in store configured for '{self._market_id}'",
                    expected=self._market_id,
                    actual=fill.market_id,
                )
            if self._quote_currency is not None and fill.quote_currency and fill.quote_currency != self._quote_currency:
                raise PaperCurrencyMismatchError(
                    f"Cannot record fill with quote currency '{fill.quote_currency}' in store configured for '{self._quote_currency}'",
                    expected=self._quote_currency,
                    actual=fill.quote_currency,
                )
            existing = self._fills_by_id.get(fill.fill_id)
            if existing is not None:
                if existing != fill:
                    raise PaperRecordImmutableError(fill.fill_id)
                return existing

            line = fill.model_dump_json() + "\n"
            try:
                with self._fills_path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
            except OSError as exc:
                raise PaperStorageError(f"Failed to append to {self._fills_path}: {exc}") from exc

            self._fills.append(fill)
            self._fills_by_id[fill.fill_id] = fill
            return fill

    def get_fill(self, fill_id: str) -> SimulatedFill | None:
        with self._lock:
            return self._fills_by_id.get(fill_id)

    def list_fills(self) -> tuple[SimulatedFill, ...]:
        with self._lock:
            return tuple(self._fills)

    # -------------------------------------------------------------------------
    # Positions
    # -------------------------------------------------------------------------

    def record_position(self, entry: PositionLedgerEntry) -> PositionLedgerEntry:
        """Persist a PositionLedgerEntry into append-only positions.jsonl."""
        with self._lock, self._process_lock:
            self._assert_public_single_record_write_allowed()
            if self._market_id is not None and not _is_same_market(self._market_id, entry.market):
                raise PaperMarketMismatchError(
                    f"Cannot record position for market '{entry.market}' in store configured for '{self._market_id}'",
                    expected=self._market_id,
                    actual=entry.market,
                )
            if self._quote_currency is not None and entry.currency and entry.currency != self._quote_currency:
                raise PaperCurrencyMismatchError(
                    f"Cannot record position with currency '{entry.currency}' in store configured for '{self._quote_currency}'",
                    expected=self._quote_currency,
                    actual=entry.currency,
                )
            existing_same = next(
                (
                    p
                    for p in self._positions
                    if p.position_id == entry.position_id and p.fill_id == entry.fill_id
                ),
                None,
            )
            if existing_same is not None and existing_same == entry:
                return existing_same
            line = entry.model_dump_json() + "\n"
            try:
                with self._positions_path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
            except OSError as exc:
                raise PaperStorageError(
                    f"Failed to append to {self._positions_path}: {exc}"
                ) from exc

            self._positions.append(entry)
            return entry

    def list_positions(self) -> tuple[PositionLedgerEntry, ...]:
        with self._lock:
            return tuple(self._positions)

    def _latest_positions_per_position_id(self) -> list[PositionLedgerEntry]:
        latest: dict[str, PositionLedgerEntry] = {}
        for entry in self._positions:
            latest.pop(entry.position_id, None)
            latest[entry.position_id] = entry
        return list(latest.values())

    def open_positions(self) -> tuple[PositionLedgerEntry, ...]:
        """Return all currently open positions based on latest row per position_id."""
        with self._lock:
            return tuple(
                entry
                for entry in self._latest_positions_per_position_id()
                if entry.status == PositionStatus.OPEN
            )

    def duplicate_open_position_groups(
        self,
    ) -> dict[tuple[str, str], tuple[PositionLedgerEntry, ...]]:
        """Return canonical symbol/venue groups with more than one open position."""
        from paper_trading.execution_scope import group_open_positions_by_key

        with self._lock:
            groups = group_open_positions_by_key(self.open_positions())
            return {key: tuple(rows) for key, rows in groups.items() if len(rows) > 1}

    def open_positions_for_symbol(
        self,
        symbol: str,
        market: str | None = None,
    ) -> tuple[PositionLedgerEntry, ...]:
        """Return all open rows matching a canonical symbol and optional venue."""
        from paper_trading.execution_scope import canonical_position_key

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

    def open_for_symbol(
        self,
        symbol: str,
        market: str | None = None,
    ) -> PositionLedgerEntry | None:
        """Find the latest open position for symbol, or None if none."""
        rows = self.open_positions_for_symbol(symbol, market)
        return rows[-1] if rows else None

    # -------------------------------------------------------------------------
    # PnL entries
    # -------------------------------------------------------------------------

    def record_pnl(self, entry: PnLLedgerEntry) -> PnLLedgerEntry:
        """Persist a PnLLedgerEntry into append-only pnl.jsonl."""
        with self._lock, self._process_lock:
            self._assert_public_single_record_write_allowed()
            if self._market_id is not None and not _is_same_market(self._market_id, entry.market):
                raise PaperMarketMismatchError(
                    f"Cannot record PnL entry for market '{entry.market}' in store configured for '{self._market_id}'",
                    expected=self._market_id,
                    actual=entry.market,
                )
            if self._quote_currency is not None and entry.currency and entry.currency != self._quote_currency:
                raise PaperCurrencyMismatchError(
                    f"Cannot record PnL entry with currency '{entry.currency}' in store configured for '{self._quote_currency}'",
                    expected=self._quote_currency,
                    actual=entry.currency,
                )
            line = entry.model_dump_json() + "\n"
            try:
                with self._pnl_path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
            except OSError as exc:
                raise PaperStorageError(f"Failed to append to {self._pnl_path}: {exc}") from exc

            self._pnl_entries.append(entry)
            return entry

    def list_pnl_entries(self) -> tuple[PnLLedgerEntry, ...]:
        with self._lock:
            return tuple(self._pnl_entries)

    def latest_pnl(self) -> PnLLedgerEntry | None:
        with self._lock:
            return self._pnl_entries[-1] if self._pnl_entries else None

    # -------------------------------------------------------------------------
    # Journal Entries
    # -------------------------------------------------------------------------

    def record_journal_entry(self, entry: PaperJournalEntry) -> PaperJournalEntry:
        """Persist a PaperJournalEntry into append-only journal.jsonl idempotently."""
        with self._lock, self._process_lock:
            self._assert_public_single_record_write_allowed()
            if self._market_id is not None and not _is_same_market(self._market_id, entry.market_id):
                raise PaperMarketMismatchError(
                    f"Cannot record journal entry for market '{entry.market_id}' in store configured for '{self._market_id}'",
                    expected=self._market_id,
                    actual=entry.market_id,
                )
            if self._quote_currency is not None and entry.currency and entry.currency != self._quote_currency:
                raise PaperCurrencyMismatchError(
                    f"Cannot record journal entry with currency '{entry.currency}' in store configured for '{self._quote_currency}'",
                    expected=self._quote_currency,
                    actual=entry.currency,
                )
            existing = self._journal_entries_by_id.get(entry.journal_id)
            if existing is not None:
                if existing != entry:
                    raise PaperRecordImmutableError(entry.journal_id)
                return existing

            line = entry.model_dump_json() + "\n"
            try:
                with self._journal_path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
            except OSError as exc:
                raise PaperStorageError(f"Failed to append to {self._journal_path}: {exc}") from exc

            self._journal_entries.append(entry)
            self._journal_entries_by_id[entry.journal_id] = entry
            return entry

    def get_journal_entry(self, journal_id: str) -> PaperJournalEntry | None:
        with self._lock:
            return self._journal_entries_by_id.get(journal_id)

    def list_journal_entries(self) -> tuple[PaperJournalEntry, ...]:
        with self._lock:
            return tuple(self._journal_entries)

    # -------------------------------------------------------------------------
    # Market Prices Cache
    # -------------------------------------------------------------------------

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
        with self._lock:
            return self._market_prices.get(symbol)

    def get_all_market_prices(self) -> dict[str, tuple[float, UTCDateTime | None]]:
        with self._lock:
            return dict(self._market_prices)

    # -------------------------------------------------------------------------
    # Atomic Transaction Batch
    # -------------------------------------------------------------------------

    def record_transaction(
        self,
        order: PaperOrderRequest,
        fill: SimulatedFill,
        position: PositionLedgerEntry,
        pnl: PnLLedgerEntry,
        journal_entries: Sequence[PaperJournalEntry] = (),
        *,
        transaction_id: str | None = None,
    ) -> tuple[PaperOrderRequest, SimulatedFill, PositionLedgerEntry, PnLLedgerEntry, tuple[PaperJournalEntry, ...]]:
        """Persist order, fill, position, pnl, and optional journal entries as an atomic disk transaction."""
        with self._lock, self._process_lock:
            # If called outside an active transaction context, reload fresh state under lock
            if self._transaction_depth == 0:
                self.reload()

            if self._unresolved_transactions:
                raise PaperTransactionQuarantineError(
                    tuple(sorted(self._unresolved_transactions))
                )

            # Safety gate: Fail closed if storage integrity is compromised
            self._assert_integrity()

            # 1. Market and currency validation
            if self._market_id is not None:
                for item_market, item_name in (
                    (order.market_id, "order"),
                    (fill.market_id, "fill"),
                    (position.market, "position"),
                    (pnl.market, "pnl"),
                ):
                    if not _is_same_market(self._market_id, item_market):
                        raise PaperMarketMismatchError(
                            f"Cannot record {item_name} for market '{item_market}' in store configured for '{self._market_id}'",
                            expected=self._market_id,
                            actual=item_market,
                        )
            if self._quote_currency is not None:
                for cur, item_name in (
                    (order.quote_currency, "order"),
                    (fill.quote_currency, "fill"),
                    (position.currency, "position"),
                    (pnl.currency, "pnl"),
                ):
                    if cur and cur != self._quote_currency:
                        raise PaperCurrencyMismatchError(
                            f"Cannot record {item_name} with currency '{cur}' in store configured for '{self._quote_currency}'",
                            expected=self._quote_currency,
                            actual=cur,
                        )

            # 2. Immutability checks
            existing_order = self._orders_by_id.get(order.request_id)
            if existing_order is not None and existing_order != order:
                raise PaperRecordImmutableError(order.request_id)

            existing_fill = self._fills_by_id.get(fill.fill_id)
            if existing_fill is not None and existing_fill != fill:
                raise PaperRecordImmutableError(fill.fill_id)

            existing_position = next(
                (
                    p
                    for p in self._positions
                    if p.position_id == position.position_id and p.fill_id == position.fill_id
                ),
                None,
            )
            if existing_position is not None and existing_position != position:
                raise PaperRecordImmutableError(position.position_id)

            existing_pnl = next(
                (p for p in reversed(self._pnl_entries) if p.fill_id == pnl.fill_id),
                None,
            )
            if existing_pnl is not None and existing_pnl != pnl:
                raise PaperRecordImmutableError(pnl.fill_id)

            existing_journals: list[PaperJournalEntry] = []
            all_journals_existing = True
            for j_entry in journal_entries:
                existing_j = self._journal_entries_by_id.get(j_entry.journal_id)
                if existing_j is None:
                    all_journals_existing = False
                elif existing_j != j_entry:
                    raise PaperRecordImmutableError(j_entry.journal_id)
                else:
                    existing_journals.append(existing_j)

            if (
                existing_order is not None
                and existing_fill is not None
                and existing_position is not None
                and existing_pnl is not None
                and all_journals_existing
            ):
                # Fully idempotent retry of an already committed bundle.
                self._flush_pending_for_fill_ids(pnl.fill_id, position.fill_id)
                return (
                    existing_order,
                    existing_fill,
                    existing_position,
                    existing_pnl,
                    tuple(existing_journals) if journal_entries else tuple(journal_entries),
                )

            if len(self._orders) >= self._max_records:
                raise PaperStorageError(f"Store capacity exceeded: {self._max_records}")

            # 3. Format lines
            order_line = (order.model_dump_json() + "\n") if existing_order is None else None
            fill_line = (fill.model_dump_json() + "\n") if existing_fill is None else None
            pos_line = (
                (position.model_dump_json() + "\n")
                if existing_position is None
                else None
            )
            pnl_line = (pnl.model_dump_json() + "\n") if existing_pnl is None else None
            new_journals = [j for j in journal_entries if j.journal_id not in self._journal_entries_by_id]
            j_lines = [
                (j, j.model_dump_json() + "\n")
                for j in new_journals
            ]

            txn_id = transaction_id or uuid.uuid4().hex
            txn_records = {
                "orders": [order.request_id] if existing_order is None else [],
                "fills": [fill.fill_id] if existing_fill is None else [],
                "positions": [position.position_id] if existing_position is None else [],
                "pnl": [pnl.fill_id] if existing_pnl is None else [],
                "journals": [j.journal_id for j in new_journals],
            }
            record_identity = {
                "orders": [order.request_id] if existing_order is None else [],
                "fills": [fill.fill_id] if existing_fill is None else [],
                "positions": (
                    [[position.position_id, position.fill_id]]
                    if existing_position is None
                    else []
                ),
                "pnl": [pnl.fill_id] if existing_pnl is None else [],
                "journals": [j.journal_id for j in new_journals],
            }
            started_line = (
                json.dumps(
                    {
                        "transaction_id": txn_id,
                        "status": "started",
                        "records": txn_records,
                        "record_identity": record_identity,
                        "created_at": utc_now().isoformat(),
                    }
                )
                + "\n"
            )
            committed_line = (
                json.dumps({"transaction_id": txn_id, "status": "committed"}) + "\n"
            )

            def _fsync_write(path: Path, line: str) -> None:
                with path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
                    os.fsync(f.fileno())

            # 4. Write transaction intent first (write-ahead).
            try:
                _fsync_write(self._transactions_path, started_line)
            except OSError as exc:
                self._discard_pending_for_fill_ids(pnl.fill_id, position.fill_id)
                raise PaperTransactionError(
                    f"Atomic transaction append failed: {exc}",
                    outcome=TransactionOutcome.NOT_COMMITTED,
                    transaction_id=txn_id,
                ) from exc

            # 5. Append to entity files.
            try:
                if order_line is not None:
                    _fsync_write(self._orders_path, order_line)
                if fill_line is not None:
                    _fsync_write(self._fills_path, fill_line)
                if pos_line is not None:
                    _fsync_write(self._positions_path, pos_line)
                if pnl_line is not None:
                    _fsync_write(self._pnl_path, pnl_line)
                for _, line in j_lines:
                    _fsync_write(self._journal_path, line)
            except OSError as exc:
                outcome = self._classify_and_record_failure(
                    txn_id,
                    txn_records,
                    record_identity,
                    reason=f"Atomic transaction append failed: {exc}",
                )
                if outcome == TransactionOutcome.COMMITTED:
                    self._flush_pending_for_fill_ids(pnl.fill_id, position.fill_id)
                elif outcome == TransactionOutcome.NOT_COMMITTED:
                    self._discard_pending_for_fill_ids(pnl.fill_id, position.fill_id)
                raise PaperTransactionError(
                    f"Atomic transaction append failed: {exc}",
                    outcome=outcome,
                    transaction_id=txn_id,
                ) from exc

            # 6. Mark committed.
            try:
                _fsync_write(self._transactions_path, committed_line)
            except OSError as exc:
                outcome = self._classify_and_record_failure(
                    txn_id,
                    txn_records,
                    record_identity,
                    reason=f"Atomic transaction commit marker failed: {exc}",
                )
                if outcome == TransactionOutcome.COMMITTED:
                    self._flush_pending_for_fill_ids(pnl.fill_id, position.fill_id)
                elif outcome == TransactionOutcome.NOT_COMMITTED:
                    self._discard_pending_for_fill_ids(pnl.fill_id, position.fill_id)
                raise PaperTransactionError(
                    f"Atomic transaction commit marker failed: {exc}",
                    outcome=outcome,
                    transaction_id=txn_id,
                ) from exc

            self._transaction_log.append(
                {
                    "transaction_id": txn_id,
                    "status": "committed",
                    "records": txn_records,
                    "record_identity": record_identity,
                }
            )
            self._transaction_effective_statuses[txn_id] = "committed"
            self._transaction_meta[txn_id] = {
                "records": txn_records,
                "record_identity": record_identity,
            }
            if txn_id not in self._started_transaction_order:
                self._started_transaction_order.append(txn_id)

            # 7. Update in-memory state
            if existing_order is None:
                self._orders.append(order)
                self._orders_by_id[order.request_id] = order
                self._orders_by_signal_id[order.signal_id] = order
                self._orders_by_session_id[order.session_id] = order

            if existing_fill is None:
                self._fills.append(fill)
                self._fills_by_id[fill.fill_id] = fill

            if existing_position is None:
                self._positions.append(position)
            if existing_pnl is None:
                self._pnl_entries.append(pnl)

            recorded_j = []
            for j, _ in j_lines:
                self._journal_entries.append(j)
                self._journal_entries_by_id[j.journal_id] = j
                recorded_j.append(j)

            self._flush_pending_for_fill_ids(pnl.fill_id, position.fill_id)
            return (
                existing_order or order,
                existing_fill or fill,
                existing_position or position,
                existing_pnl or pnl,
                tuple(recorded_j) if recorded_j else tuple(journal_entries),
            )

    # -------------------------------------------------------------------------
    # Integrity Verification
    # -------------------------------------------------------------------------

    def verify_integrity(self) -> IntegrityReport:
        """Audit persisted records for cross-market consistency, orphaned orders, and partial writes."""
        with self._lock:
            order_req_ids = {o.request_id for o in self._orders}
            fill_req_ids = {f.request_id for f in self._fills}

            orphaned_orders = tuple(o.request_id for o in self._orders if o.request_id not in fill_req_ids)
            orphaned_fills = tuple(f.fill_id for f in self._fills if f.request_id not in order_req_ids)

            pos_fill_ids = {p.fill_id for p in self._positions}
            incomplete_fills = tuple(f.fill_id for f in self._fills if f.fill_id not in pos_fill_ids)
            all_fill_ids = {f.fill_id for f in self._fills}
            unmatched_positions = tuple(p.position_id for p in self._positions if p.fill_id not in all_fill_ids)

            pnl_fill_ids = {p.fill_id for p in self._pnl_entries}
            missing_pnl_entries = tuple(f.fill_id for f in self._fills if f.fill_id not in pnl_fill_ids)

            cross_market: list[str] = []
            if self._market_id is not None:
                for o in self._orders:
                    if not _is_same_market(self._market_id, o.market_id):
                        cross_market.append(f"order:{o.request_id}:{o.market_id}")
                for f in self._fills:
                    if not _is_same_market(self._market_id, f.market_id):
                        cross_market.append(f"fill:{f.fill_id}:{f.market_id}")
                for p in self._positions:
                    if not _is_same_market(self._market_id, p.market):
                        cross_market.append(f"position:{p.position_id}:{p.market}")
                for pnl in self._pnl_entries:
                    if not _is_same_market(self._market_id, pnl.market):
                        cross_market.append(f"pnl:{pnl.trade_id}:{pnl.market}")
            else:
                distinct_markets = {p.market for p in self._positions}
                if len(distinct_markets) > 1:
                    cross_market.append(f"mixed_markets:{','.join(sorted(distinct_markets))}")

            is_clean = (
                not orphaned_orders
                and not orphaned_fills
                and not incomplete_fills
                and not unmatched_positions
                and not missing_pnl_entries
                and not self._corrupted_records
                and not cross_market
            )

            return IntegrityReport(
                is_clean=is_clean,
                orphaned_orders=orphaned_orders,
                incomplete_fills=incomplete_fills,
                unmatched_positions=unmatched_positions,
                missing_pnl_entries=missing_pnl_entries,
                corrupted_records=self.corrupted_records,
                cross_market_entries=tuple(cross_market),
                total_orders=len(self._orders),
                total_fills=len(self._fills),
                total_positions=len(self._positions),
                total_pnl_entries=len(self._pnl_entries),
                total_journal_entries=len(self._journal_entries),
                orphaned_fills=orphaned_fills,
            )

    # -------------------------------------------------------------------------
    # State Replay Helper for Portfolio / Ledgers
    # -------------------------------------------------------------------------

    def _append_transaction_marker_record(
        self,
        status: str,
        txn_id: str,
        *,
        records: Mapping[str, Any] | None = None,
        record_identity: Mapping[str, Any] | None = None,
        reason: str | None = None,
    ) -> bool:
        """Append a durable WAL status marker; return False when fsync fails."""
        payload: dict[str, Any] = {"transaction_id": txn_id, "status": status}
        if records is not None:
            payload["records"] = dict(records)
        if record_identity is not None:
            payload["record_identity"] = dict(record_identity)
        if reason:
            payload["reason"] = reason
        line = json.dumps(payload) + "\n"
        try:
            with self._transactions_path.open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
            return True
        except OSError as exc:
            logger.critical(
                "Failed to append durable transaction marker %s for %s: %s",
                status,
                txn_id,
                exc,
            )
            return False

    def _append_quarantine_fallback(
        self,
        txn_id: str,
        records: Mapping[str, Any],
        record_identity: Mapping[str, Any],
        reason: str,
    ) -> bool:
        """Append an unresolved marker to the fallback quarantine sidecar."""
        payload = {
            "transaction_id": txn_id,
            "status": "unresolved",
            "records": dict(records),
            "record_identity": dict(record_identity),
            "reason": reason,
        }
        line = json.dumps(payload) + "\n"
        try:
            with self._quarantine_path.open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
            return True
        except OSError as exc:
            logger.critical(
                "Failed to append fallback quarantine marker for %s: %s",
                txn_id,
                exc,
            )
            return False

    def _remove_quarantine_fallback(self, txn_id: str) -> bool:
        """Remove one transaction from the fallback quarantine sidecar."""
        if not self._quarantine_path.exists():
            return True
        try:
            with self._quarantine_path.open(encoding="utf-8") as f:
                lines = f.readlines()
            kept: list[str] = []
            removed = False
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    txn = json.loads(stripped)
                except (ValueError, json.JSONDecodeError):
                    # Keep malformed lines so corruption stays visible (fail closed).
                    kept.append(line if line.endswith("\n") else line + "\n")
                    continue
                if isinstance(txn, dict) and txn.get("transaction_id") == txn_id:
                    removed = True
                    continue
                kept.append(line if line.endswith("\n") else line + "\n")
            if not removed:
                return True
            tmp_path = self._quarantine_path.with_name(self._quarantine_path.name + ".tmp")
            with tmp_path.open("w", encoding="utf-8") as f:
                for line in kept:
                    f.write(line)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self._quarantine_path)
            return True
        except OSError as exc:
            logger.critical(
                "Failed to remove fallback quarantine marker for %s: %s",
                txn_id,
                exc,
            )
            return False

    def _record_in_memory_unresolved(self, txn_id: str, meta: Mapping[str, Any]) -> None:
        self._unresolved_transactions[txn_id] = dict(meta)
        self._transaction_meta[txn_id] = dict(meta)
        self._transaction_effective_statuses[txn_id] = "unresolved"
        if txn_id not in self._started_transaction_order:
            self._started_transaction_order.append(txn_id)

    def _persist_unresolved(
        self,
        txn_id: str,
        records: Mapping[str, Any],
        record_identity: Mapping[str, Any],
        *,
        reason: str = "",
    ) -> None:
        meta = {
            "records": dict(records),
            "record_identity": dict(record_identity),
            "reason": reason,
        }
        written = self._append_transaction_marker_record(
            "unresolved",
            txn_id,
            records=records,
            record_identity=record_identity,
            reason=reason,
        )
        if written:
            self._transaction_log.append(
                {
                    "transaction_id": txn_id,
                    "status": "unresolved",
                    "records": dict(records),
                    "record_identity": dict(record_identity),
                    "reason": reason,
                }
            )
            self._record_in_memory_unresolved(txn_id, meta)
            self._durable_unresolved.add(txn_id)
            return
        fallback_written = self._append_quarantine_fallback(
            txn_id,
            records,
            record_identity,
            reason,
        )
        self._record_in_memory_unresolved(txn_id, meta)
        if fallback_written:
            self._durable_unresolved.add(txn_id)
        raise PaperQuarantinePersistenceError(
            f"Failed to persist unresolved marker for transaction {txn_id}; portfolio stays quarantined in memory",
            transaction_id=txn_id,
        )

    def _classify_and_record_failure(
        self,
        txn_id: str,
        records: Mapping[str, Any],
        record_identity: Mapping[str, Any],
        *,
        reason: str,
    ) -> TransactionOutcome:
        outcome = self._reconcile_failed_transaction(txn_id)
        if outcome == TransactionOutcome.UNKNOWN:
            self._persist_unresolved(
                txn_id,
                records,
                record_identity,
                reason=reason,
            )
        elif outcome == TransactionOutcome.NOT_COMMITTED:
            written = self._append_transaction_marker_record(
                "aborted",
                txn_id,
                records=records,
                record_identity=record_identity,
            )
            if written:
                self._transaction_log.append(
                    {
                        "transaction_id": txn_id,
                        "status": "aborted",
                        "records": dict(records),
                        "record_identity": dict(record_identity),
                    }
                )
            self._transaction_meta[txn_id] = {
                "records": dict(records),
                "record_identity": dict(record_identity),
            }
            self._transaction_effective_statuses[txn_id] = "aborted"
        return outcome

    def reconcile_transaction_outcome(
        self,
        *,
        order_request_id: str,
        fill_id: str,
        position_id: str,
        pnl_fill_id: str,
        journal_ids: Sequence[str] = (),
        transaction_id: str | None = None,
    ) -> TransactionOutcome:
        """Re-establish an exact transaction outcome from durable state.

        Never guesses from shared ``position_id`` values. If the transaction's
        own record identity cannot be matched reliably, return UNKNOWN.
        """
        with self._lock, self._process_lock:
            try:
                self.reload()
                if self._corrupted_records:
                    return TransactionOutcome.UNKNOWN
                tid = transaction_id
                if tid is None:
                    matches: list[str] = []
                    wanted_position = (position_id, pnl_fill_id)
                    for cand in self._transaction_meta:
                        identity = self._derive_transaction_identity(
                            self._transaction_meta.get(cand, {})
                        )
                        if identity is None:
                            continue
                        if (
                            order_request_id in identity.get("orders", [])
                            and fill_id in identity.get("fills", [])
                            and (fill_id in identity.get("pnl", []) or pnl_fill_id in identity.get("pnl", []))
                            and wanted_position in identity.get("positions", [])
                            and all(j in identity.get("journals", []) for j in journal_ids)
                        ):
                            matches.append(cand)
                    if not matches:
                        # Synthetic store failures before any WAL write: no rows means not committed.
                        committed = (
                            order_request_id in self._orders_by_id
                            and fill_id in self._fills_by_id
                            and any(
                                p.position_id == position_id and p.fill_id == fill_id
                                for p in self._positions
                            )
                            and any(p.fill_id == pnl_fill_id for p in self._pnl_entries)
                            and all(j in self._journal_entries_by_id for j in journal_ids)
                        )
                        if committed:
                            self._flush_pending_for_fill_ids(pnl_fill_id, fill_id)
                        else:
                            self._discard_pending_for_fill_ids(pnl_fill_id, fill_id)
                        return (
                            TransactionOutcome.COMMITTED
                            if committed
                            else TransactionOutcome.NOT_COMMITTED
                        )
                    if len(matches) > 1:
                        return TransactionOutcome.UNKNOWN
                    tid = matches[0]
                meta = self._transaction_meta.get(tid) or self._unresolved_transactions.get(tid, {})
                if meta:
                    identity = self._derive_transaction_identity(meta)
                    if identity is None:
                        return TransactionOutcome.UNKNOWN
                    present = self._identity_present(identity)
                else:
                    present = (
                        order_request_id in self._raw_identity.get("orders", set())
                        and fill_id in self._raw_identity.get("fills", set())
                        and (position_id, fill_id) in self._raw_identity.get("positions", set())
                        and pnl_fill_id in self._raw_identity.get("pnl", set())
                        and all(j in self._raw_identity.get("journals", set()) for j in journal_ids)
                    )
                outcome = (
                    TransactionOutcome.COMMITTED
                    if present
                    else TransactionOutcome.NOT_COMMITTED
                )
                known_txn = tid in self._transaction_meta or tid in self._unresolved_transactions
                if known_txn:
                    status = "committed" if outcome == TransactionOutcome.COMMITTED else "aborted"
                    written = self._append_transaction_marker_record(
                        status,
                        tid,
                        records=meta.get("records") if meta else None,
                        record_identity=meta.get("record_identity") if meta else None,
                    )
                    if not written:
                        return TransactionOutcome.UNKNOWN
                    self._remove_quarantine_fallback(tid)
                    self.reload()
                    if self._corrupted_records:
                        return TransactionOutcome.UNKNOWN
                if outcome == TransactionOutcome.COMMITTED:
                    self._flush_pending_for_fill_ids(pnl_fill_id, fill_id)
                elif outcome == TransactionOutcome.NOT_COMMITTED:
                    self._discard_pending_for_fill_ids(pnl_fill_id, fill_id)
                return outcome
            except Exception:
                return TransactionOutcome.UNKNOWN

    def get_transaction_outcome(self, transaction_id: str) -> TransactionOutcome | None:
        """Return the durable resolved outcome for one transaction ID, if known."""
        with self._lock, self._process_lock:
            try:
                if self._transaction_depth == 0:
                    self.reload()
                if self._corrupted_records:
                    return TransactionOutcome.UNKNOWN
                if (
                    transaction_id not in self._transaction_effective_statuses
                    and transaction_id not in self._transaction_meta
                    and transaction_id not in self._unresolved_transactions
                ):
                    return None
                status = self._transaction_effective_statuses.get(transaction_id)
                if status == "committed":
                    return TransactionOutcome.COMMITTED
                if status in ("aborted", "not_committed"):
                    return TransactionOutcome.NOT_COMMITTED
                return TransactionOutcome.UNKNOWN
            except Exception:
                return TransactionOutcome.UNKNOWN

    def quarantine_transaction(
        self,
        *,
        transaction_id: str,
        records: Mapping[str, Any] | None = None,
        record_identity: Mapping[str, Any] | None = None,
        reason: str = "",
    ) -> bool:
        """Persist unresolved transaction identity and quarantine this portfolio."""
        with self._lock, self._process_lock:
            if (
                transaction_id in self._unresolved_transactions
                and transaction_id in self._durable_unresolved
            ):
                return True
            if transaction_id in self._unresolved_transactions:
                existing = self._unresolved_transactions[transaction_id]
                meta = {
                    "records": dict(existing.get("records") or records or {}),
                    "record_identity": dict(
                        existing.get("record_identity") or record_identity or {}
                    ),
                    "reason": str(existing.get("reason") or reason or ""),
                }
            else:
                meta = {
                    "records": dict(records or {}),
                    "record_identity": dict(record_identity or {}),
                    "reason": reason,
                }
            written = self._append_transaction_marker_record(
                "unresolved",
                transaction_id,
                records=meta["records"],
                record_identity=meta["record_identity"],
                reason=meta["reason"],
            )
            if written:
                self._transaction_log.append(
                    {
                        "transaction_id": transaction_id,
                        "status": "unresolved",
                        "records": meta["records"],
                        "record_identity": meta["record_identity"],
                        "reason": meta["reason"],
                    }
                )
                self._record_in_memory_unresolved(transaction_id, meta)
                self._durable_unresolved.add(transaction_id)
                return True
            fallback_written = self._append_quarantine_fallback(
                transaction_id,
                meta["records"],
                meta["record_identity"],
                meta["reason"],
            )
            self._record_in_memory_unresolved(transaction_id, meta)
            if fallback_written:
                self._durable_unresolved.add(transaction_id)
            raise PaperQuarantinePersistenceError(
                f"Failed to persist quarantine marker for transaction {transaction_id}; portfolio stays quarantined in memory",
                transaction_id=transaction_id,
            )

    def reconcile_unresolved_transactions(self) -> dict[str, TransactionOutcome]:
        """Explicitly reconcile all quarantined transactions from durable rows.

        Each transaction becomes COMMITTED only when every exact record key is
        durably present; otherwise it becomes NOT_COMMITTED. If state cannot be
        read reliably, the transaction stays UNKNOWN and quarantine remains.
        """
        with self._lock, self._process_lock:
            try:
                self.reload()
            except Exception:
                return {
                    tid: TransactionOutcome.UNKNOWN
                    for tid in self._unresolved_transactions
                }
            if self._corrupted_records:
                return {
                    tid: TransactionOutcome.UNKNOWN
                    for tid in self._unresolved_transactions
                }
            outcomes: dict[str, TransactionOutcome] = {}
            for tid, meta in list(self._unresolved_transactions.items()):
                identity = self._derive_transaction_identity(meta)
                if identity is None:
                    outcomes[tid] = TransactionOutcome.UNKNOWN
                    continue
                outcome = (
                    TransactionOutcome.COMMITTED
                    if self._identity_present(identity)
                    else TransactionOutcome.NOT_COMMITTED
                )
                status = "committed" if outcome == TransactionOutcome.COMMITTED else "aborted"
                written = self._append_transaction_marker_record(
                    status,
                    tid,
                    records=meta.get("records"),
                    record_identity=meta.get("record_identity"),
                )
                if not written:
                    outcomes[tid] = TransactionOutcome.UNKNOWN
                    continue
                self._remove_quarantine_fallback(tid)
                outcomes[tid] = outcome
                self._unresolved_transactions.pop(tid, None)
                self._transaction_effective_statuses[tid] = status
                pnl_ids = list(identity.get("pnl", []))
                records_meta = meta.get("records") or {}
                pnl_ids.extend(records_meta.get("pnl", []))
                if outcome == TransactionOutcome.COMMITTED:
                    self._flush_pending_for_fill_ids(*pnl_ids)
                elif outcome == TransactionOutcome.NOT_COMMITTED:
                    self._discard_pending_for_fill_ids(*pnl_ids)
            try:
                self.reload()
            except Exception:
                return {tid: TransactionOutcome.UNKNOWN for tid in outcomes}
            return outcomes

    def _reconcile_failed_transaction(self, txn_id: str) -> TransactionOutcome:
        """Classify a failed write from the durable state that recovery will see."""
        try:
            self.reload()
            if self._corrupted_records:
                return TransactionOutcome.UNKNOWN
            if txn_id not in self._transaction_meta:
                return TransactionOutcome.UNKNOWN
            status = self._transaction_effective_statuses.get(txn_id)
        except Exception:
            return TransactionOutcome.UNKNOWN
        if status == "committed":
            return TransactionOutcome.COMMITTED
        if status in ("not_committed", "aborted"):
            return TransactionOutcome.NOT_COMMITTED
        return TransactionOutcome.UNKNOWN

    def _committed_transaction_ids(self) -> set[str]:
        """Return transaction IDs whose resolved durable state is committed."""
        return {
            tid
            for tid, status in self._transaction_effective_statuses.items()
            if status == "committed"
        }

    def _apply_transaction_visibility(self) -> None:
        """Hide rows that belong to transactions not known to be committed.

        Rows match only exact record identities (positions require both
        ``position_id`` and ``fill_id``). Committed claims reserve their rows
        first, then uncommitted claims hide only remaining duplicate rows, so a
        failed close can never hide an earlier committed open row.
        """
        kinds = {
            "orders": (self._orders, lambda o: o.request_id),
            "fills": (self._fills, lambda f: f.fill_id),
            "positions": (self._positions, lambda p: (p.position_id, p.fill_id)),
            "pnl": (self._pnl_entries, lambda p: p.fill_id),
            "journals": (self._journal_entries, lambda j: j.journal_id),
        }
        available_maps: dict[str, dict[Any, list[int]]] = {}
        hidden_indexes: dict[str, set[int]] = {kind: set() for kind in kinds}
        for kind, (rows, key_getter) in kinds.items():
            available: dict[Any, list[int]] = {}
            for idx, row in enumerate(rows):
                available.setdefault(key_getter(row), []).append(idx)
            available_maps[kind] = available

        ordered_ids = list(self._started_transaction_order)
        for tid in self._transaction_meta:
            if tid not in ordered_ids:
                ordered_ids.append(tid)
        for tid in self._transaction_effective_statuses:
            if tid not in ordered_ids:
                ordered_ids.append(tid)
        committed_ids = [
            tid
            for tid in reversed(ordered_ids)
            if self._transaction_effective_statuses.get(tid) == "committed"
        ]
        uncommitted_ids = [
            tid
            for tid in reversed(ordered_ids)
            if self._transaction_effective_statuses.get(tid) in ("not_committed", "aborted")
        ]
        consumed_committed: set[tuple[str, Any]] = set()

        def _claim(tid: str, *, hide: bool) -> None:
            meta = self._transaction_meta.get(tid, {})
            identity = self._derive_transaction_identity(meta)
            if identity is None:
                return
            for kind, keys in identity.items():
                available = available_maps[kind]
                for key in keys:
                    stack = available.get(key)
                    if not stack:
                        if not hide and (kind, key) not in consumed_committed:
                            self._mark_transaction_anomaly(
                                f"Committed transaction {tid} record missing: {kind}={key}"
                            )
                        continue
                    idx = stack.pop()
                    if hide:
                        hidden_indexes[kind].add(idx)
                    else:
                        consumed_committed.add((kind, key))

        for tid in committed_ids:
            _claim(tid, hide=False)
        for tid in uncommitted_ids:
            _claim(tid, hide=True)

        if not any(hidden_indexes.values()):
            return

        if hidden_indexes["orders"]:
            self._orders = [
                o for idx, o in enumerate(self._orders) if idx not in hidden_indexes["orders"]
            ]
            self._orders_by_id = {o.request_id: o for o in self._orders}
            self._orders_by_signal_id = {o.signal_id: o for o in self._orders}
            self._orders_by_session_id = {o.session_id: o for o in self._orders}

        if hidden_indexes["fills"]:
            self._fills = [
                f for idx, f in enumerate(self._fills) if idx not in hidden_indexes["fills"]
            ]
            self._fills_by_id = {f.fill_id: f for f in self._fills}

        if hidden_indexes["positions"]:
            self._positions = [
                p for idx, p in enumerate(self._positions) if idx not in hidden_indexes["positions"]
            ]

        if hidden_indexes["pnl"]:
            self._pnl_entries = [
                p for idx, p in enumerate(self._pnl_entries) if idx not in hidden_indexes["pnl"]
            ]

        if hidden_indexes["journals"]:
            self._journal_entries = [
                e for idx, e in enumerate(self._journal_entries) if idx not in hidden_indexes["journals"]
            ]
            self._journal_entries_by_id = {e.journal_id: e for e in self._journal_entries}

    def compact_transaction_log(self) -> int:
        """Remove committed transaction entries from the transaction log.

        Uncommitted entries are retained so partial writes stay hidden.
        Returns the number of entries removed.
        """
        with self._lock, self._process_lock:
            if self._transaction_depth == 0:
                self.reload()

            committed_txn_ids = self._committed_transaction_ids()
            for tid in sorted(committed_txn_ids):
                if not self._remove_quarantine_fallback(tid):
                    logger.critical(
                        "Skipping transaction log compaction: fallback quarantine cleanup failed for %s",
                        tid,
                    )
                    return 0
            remaining = [
                txn for txn in self._transaction_log
                if not (isinstance(txn.get("transaction_id"), str) and txn["transaction_id"] in committed_txn_ids)
            ]
            removed = len(self._transaction_log) - len(remaining)
            if removed == 0:
                return 0

            tmp_path = self._transactions_path.with_name(self._transactions_path.name + ".tmp")
            with tmp_path.open("w", encoding="utf-8") as f:
                for txn in remaining:
                    f.write(json.dumps(txn) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self._transactions_path)
            self._transaction_log = remaining
            return removed

    # -------------------------------------------------------------------------
    # Durable Portfolio High-Water State
    # -------------------------------------------------------------------------

    def _high_water_scope_key(self) -> str:
        """Isolation key for durable high-water state inside this store directory."""
        market = (self._market_id or "*").strip().lower()
        currency = (self._quote_currency or "*").strip().upper()
        return f"{market}|{currency}"

    def _load_high_water_state(self) -> None:
        """Load the compact high-water state file. Missing legacy state is safe.

        A corrupted state file fails closed and never silently resets historical
        peak equity.
        """
        self._high_water_scopes = {}
        self._peak_equity = None
        self._max_drawdown = 0.0
        self._last_equity = None
        if not self._high_water_path.exists():
            return
        try:
            raw = self._high_water_path.read_text(encoding="utf-8")
            data = json.loads(raw) if raw.strip() else {}
            if not isinstance(data, dict):
                raise ValueError("root must be a JSON object")
            scopes = data.get("scopes", {})
            if not isinstance(scopes, dict):
                raise ValueError("scopes must be a JSON object")
            validated: dict[str, dict[str, Any]] = {}
            for key, entry in scopes.items():
                if not isinstance(key, str) or not isinstance(entry, dict):
                    raise ValueError("invalid scope entry")
                peak = entry.get("peak_equity")
                max_dd = entry.get("max_drawdown", 0.0)
                equity = entry.get("equity")
                updated_at = entry.get("updated_at")
                for label, value in (("peak_equity", peak), ("max_drawdown", max_dd)):
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(float(value))
                        or float(value) < 0.0
                    ):
                        raise ValueError(f"invalid {label}")
                if float(peak) <= 0.0:
                    raise ValueError("peak_equity must be positive")
                if equity is not None and (
                    isinstance(equity, bool)
                    or not isinstance(equity, (int, float))
                    or not math.isfinite(float(equity))
                ):
                    raise ValueError("invalid equity")
                if updated_at is not None and not isinstance(updated_at, str):
                    raise ValueError("invalid updated_at")
                validated[key] = {
                    "peak_equity": float(peak),
                    "max_drawdown": float(max_dd),
                    "equity": float(equity) if equity is not None else None,
                    "updated_at": updated_at,
                }
            self._high_water_scopes = validated
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise PaperStorageError(
                f"Corrupted high-water state file {self._high_water_path}: {exc}. "
                "Historical peak equity is not reset; repair or remove the file explicitly."
            ) from exc

        scoped = self._high_water_scopes.get(self._high_water_scope_key())
        if scoped is not None:
            self._peak_equity = float(scoped["peak_equity"])
            self._max_drawdown = float(scoped["max_drawdown"])
            self._last_equity = scoped.get("equity")

    def _write_high_water_state_locked(self) -> None:
        """Atomically write the compact high-water state file (caller holds process lock)."""
        self._high_water_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._high_water_path.with_name(self._high_water_path.name + ".tmp")
        payload = {"version": 1, "scopes": self._high_water_scopes}
        try:
            with tmp_path.open("w", encoding="utf-8") as f:
                json.dump(payload, f, sort_keys=True)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            tmp_path.replace(self._high_water_path)
        except OSError as exc:
            raise PaperStorageError(
                f"Failed to persist high-water state to {self._high_water_path}: {exc}"
            ) from exc

    def _persist_observation_locked(
        self,
        equity: float,
        peak_equity: float,
        max_drawdown: float,
        timestamp: UTCDateTime | None,
    ) -> tuple[float, float, bool]:
        """Idempotently persist one complete valuation observation for this scope.

        Re-reads the persisted high-water file under the cross-process lock before
        writing, so a stale in-memory instance cannot overwrite a higher persisted
        peak equity or maximum drawdown. Returns (peak_equity, max_drawdown, written).
        """
        key = self._high_water_scope_key()
        with self._process_lock:
            self._load_high_water_state()
            existing = self._high_water_scopes.get(key)
            if existing is not None:
                peak_equity = max(float(peak_equity), float(existing["peak_equity"]))
                max_drawdown = max(float(max_drawdown), float(existing["max_drawdown"]))
            updated_at = timestamp.isoformat() if timestamp is not None else None
            if existing is not None:
                if (
                    float(existing["peak_equity"]) == float(peak_equity)
                    and float(existing["max_drawdown"]) == float(max_drawdown)
                    and existing.get("equity") is not None
                    and float(existing["equity"]) == float(equity)
                ):
                    self._peak_equity = float(existing["peak_equity"])
                    self._max_drawdown = float(existing["max_drawdown"])
                    self._last_equity = float(existing["equity"])
                    return self._peak_equity, self._max_drawdown, False
                if updated_at is None:
                    updated_at = existing.get("updated_at")
            candidate = {
                "peak_equity": float(peak_equity),
                "max_drawdown": float(max_drawdown),
                "equity": float(equity),
                "updated_at": updated_at,
            }
            self._high_water_scopes[key] = candidate
            self._write_high_water_state_locked()
            self._peak_equity = candidate["peak_equity"]
            self._max_drawdown = candidate["max_drawdown"]
            self._last_equity = candidate["equity"]
            return self._peak_equity, self._max_drawdown, True

    def _peak_from_pnl(self, config: FillConfig | None = None) -> float:
        peak = config.initial_cash if config is not None else 0.0
        for pnl in self._pnl_entries:
            if self._market_id and not _is_same_market(self._market_id, pnl.market):
                continue
            if pnl.peak_equity is not None:
                peak = max(peak, pnl.peak_equity)
            else:
                peak = max(peak, pnl.running_equity + pnl.drawdown)
        return max(0.0, peak)

    def _max_drawdown_from_pnl(self) -> float:
        max_dd = 0.0
        for pnl in self._pnl_entries:
            if self._market_id and not _is_same_market(self._market_id, pnl.market):
                continue
            max_dd = max(max_dd, max(0.0, pnl.drawdown))
        return max_dd

    def get_high_water_state(self) -> dict[str, Any] | None:
        """Return persisted high-water state for this store scope, or None if absent."""
        with self._lock:
            scoped = self._high_water_scopes.get(self._high_water_scope_key())
            if scoped is None:
                return None
            return {
                "peak_equity": float(scoped["peak_equity"]),
                "max_drawdown": float(scoped["max_drawdown"]),
                "equity": (
                    float(scoped["equity"]) if scoped.get("equity") is not None else None
                ),
            }

    def list_high_water_states(self) -> dict[str, dict[str, Any]]:
        """Return read-only copies of all persisted high-water scopes (no writes)."""
        with self._lock:
            return {
                key: {
                    "peak_equity": float(entry["peak_equity"]),
                    "max_drawdown": float(entry["max_drawdown"]),
                    "equity": (
                        float(entry["equity"])
                        if entry.get("equity") is not None
                        else None
                    ),
                }
                for key, entry in self._high_water_scopes.items()
            }

    def _pending_high_water_bounds(self, key: str) -> tuple[float, float]:
        """Return the largest uncommitted peak and max drawdown for one scope."""
        peak = 0.0
        max_dd = 0.0
        for observations in self._pending_high_water.values():
            for obs in observations:
                if obs.get("scope") == key:
                    peak = max(peak, float(obs["peak_equity"]))
                    max_dd = max(max_dd, float(obs["max_drawdown"]))
        return peak, max_dd

    def discard_pending_observation(self, fill_id: str) -> None:
        """Discard uncommitted high-water observations for a failed fill.

        No state file write occurs; persisted state stays exactly as it was.
        """
        if not fill_id:
            return
        with self._lock, self._process_lock:
            removed = self._pending_high_water.pop(fill_id, None)
            if removed:
                self._load_high_water_state()

    def _discard_pending_for_fill_ids(self, *fill_ids: str) -> None:
        for fill_id in dict.fromkeys(fid for fid in fill_ids if fid):
            self.discard_pending_observation(fill_id)

    def _flush_pending_observations(self, fill_id: str) -> None:
        """Persist buffered high-water observations for one committed fill."""
        if not fill_id:
            return
        with self._lock, self._process_lock:
            observations = self._pending_high_water.get(fill_id)
            if not observations:
                return
            for idx, obs in enumerate(observations):
                if obs.get("scope") != self._high_water_scope_key():
                    continue
                try:
                    self._persist_observation_locked(
                        float(obs["equity"]),
                        float(obs["peak_equity"]),
                        float(obs["max_drawdown"]),
                        obs.get("updated_at"),
                    )
                except Exception:
                    self._pending_high_water[fill_id] = list(observations[idx:])
                    raise
            self._pending_high_water.pop(fill_id, None)

    def _flush_pending_for_fill_ids(self, *fill_ids: str) -> None:
        for fill_id in dict.fromkeys(fid for fid in fill_ids if fid):
            self._flush_pending_observations(fill_id)

    def record_valuation_observation(
        self,
        equity: float,
        timestamp: UTCDateTime | None = None,
        *,
        valuation_status: str = "marked_to_market",
        config: FillConfig | None = None,
        peak_equity: float | None = None,
        max_drawdown: float | None = None,
        defer_key: str | None = None,
    ) -> tuple[float, float]:
        """Explicitly record one portfolio valuation observation for this store scope.

        Only complete valuations advance the authoritative high-water mark.
        Incomplete, stale or invalid valuations are rejected as no-ops and never
        advance peak equity or maximum drawdown. Returns (peak_equity, max_drawdown).
        """
        if (
            isinstance(equity, bool)
            or not isinstance(equity, (int, float))
            or not math.isfinite(float(equity))
        ):
            raise PaperValuationError(
                f"Invalid portfolio valuation equity: {equity}",
                symbol="PORTFOLIO",
                reason="invalid_equity",
            )
        eq = float(equity)
        ts = timestamp or utc_now()
        with self._lock, self._process_lock:
            if self._transaction_depth == 0:
                self.reload()
            scope_key = self._high_water_scope_key()
            pending_peak, pending_max_dd = self._pending_high_water_bounds(scope_key)
            if valuation_status == "incomplete":
                base_peak = max(
                    self._peak_equity or 0.0,
                    self._peak_from_pnl(config),
                    pending_peak,
                )
                return base_peak, max(
                    self._max_drawdown,
                    self._max_drawdown_from_pnl(),
                    pending_max_dd,
                )
            base_peak = max(
                self._peak_equity or 0.0,
                self._peak_from_pnl(config),
                float(peak_equity or 0.0),
                pending_peak,
            )
            new_peak = max(base_peak, eq)
            base_max_dd = max(
                self._max_drawdown,
                self._max_drawdown_from_pnl(),
                float(max_drawdown or 0.0),
                pending_max_dd,
            )
            current_dd = max(0.0, new_peak - eq)
            new_max_dd = max(base_max_dd, current_dd)
            if defer_key is not None:
                self._pending_high_water.setdefault(defer_key, []).append(
                    {
                        "scope": scope_key,
                        "equity": eq,
                        "peak_equity": new_peak,
                        "max_drawdown": new_max_dd,
                        "updated_at": ts,
                    }
                )
                self._peak_equity = new_peak
                self._max_drawdown = new_max_dd
                self._last_equity = eq
                return new_peak, new_max_dd
            peak, max_dd, _ = self._persist_observation_locked(eq, new_peak, new_max_dd, ts)
            return peak, max_dd

    def compute_portfolio_state(
        self,
        config: FillConfig | None = None,
        *,
        current_prices: Mapping[str, float | tuple[float, Any]] | None = None,
        strict: bool = False,
        max_age_seconds: float | None = None,
        as_of: UTCDateTime | None = None,
        persist_high_water: bool = True,
    ) -> PaperPortfolioState:
        """Compute the current portfolio state from durably recorded positions and PnL
        with mark-to-market equity.

        Set ``persist_high_water=False`` for read-only callers: the persisted
        high-water state is read but never written.
        """
        cfg = config or FillConfig()
        with self._lock:
            target_market = self._market_id
            distinct_markets = {p.market for p in self._positions}
            if target_market is None and len(distinct_markets) > 1:
                raise PaperMarketMismatchError(
                    f"Cannot compute single portfolio state over mixed markets: {sorted(distinct_markets)}. "
                    "Use separate stores per market or configure market_id.",
                    expected="single_market",
                    actual=",".join(sorted(distinct_markets)),
                )

            cash = cfg.initial_cash
            peak_equity = cfg.initial_cash
            max_drawdown = 0.0

            relevant_positions = [
                p for p in self._positions
                if target_market is None or _is_same_market(target_market, p.market)
            ]
            relevant_pnl = [
                p for p in self._pnl_entries
                if target_market is None or _is_same_market(target_market, p.market)
            ]

            # Re-read persisted high-water state under the cross-process lock so
            # this computation never uses a stale in-memory peak.
            with self._process_lock:
                self._load_high_water_state()

            # Restore high-water mark from authoritative PnL rows and durable
            # mark-to-market high-water state for this isolated store scope.
            for pnl in relevant_pnl:
                max_drawdown = max(max_drawdown, max(0.0, pnl.drawdown))
                if pnl.peak_equity is not None:
                    peak_equity = max(peak_equity, pnl.peak_equity)
                else:
                    peak_equity = max(peak_equity, pnl.running_equity + pnl.drawdown)
            scoped = self._high_water_scopes.get(self._high_water_scope_key())
            if scoped is not None:
                peak_equity = max(peak_equity, float(scoped["peak_equity"]))
                max_drawdown = max(max_drawdown, float(scoped["max_drawdown"]))
            if self._peak_equity is not None:
                peak_equity = max(peak_equity, self._peak_equity)
            max_drawdown = max(max_drawdown, self._max_drawdown)
            pending_peak, pending_max_dd = self._pending_high_water_bounds(
                self._high_water_scope_key()
            )
            peak_equity = max(peak_equity, pending_peak)
            max_drawdown = max(max_drawdown, pending_max_dd)

            # Replay cash flow from fills
            for pos in relevant_positions:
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

            # Deduct commissions from pnl entries
            for pnl in relevant_pnl:
                cash -= pnl.commission

            open_rows = self.open_positions()
            closed_rows = tuple(e for e in relevant_positions if e.status == PositionStatus.CLOSED)

            from models.common import utc_now
            now = as_of or utc_now()

            effective_max_age = max_age_seconds
            if effective_max_age is None and config is not None:
                effective_max_age = config.get_max_age_seconds(target_market)

            if not open_rows:
                equity = cash
                unrealized_pnl = 0.0
                val_status = "cash_only"
                unpriced: tuple[str, ...] = ()
                unpriced_reasons: dict[str, str] = {}
                estimated_equity = None
            else:
                total_open_cost = sum(p.quantity * p.fill_price for p in open_rows)
                unpriced_list: list[str] = []
                unpriced_reasons: dict[str, str] = {}
                unrealized_pnl = 0.0
                priced_val = 0.0

                from paper_trading.market_session import is_valid_closing_mark_off_hours

                for p in open_rows:
                    raw_val = None
                    ts = None
                    is_closing = False
                    if current_prices is not None:
                        if p.symbol in current_prices:
                            v = current_prices[p.symbol]
                            if isinstance(v, tuple):
                                raw_val, ts = v[0], v[1]
                                if len(v) >= 3:
                                    is_closing = bool(v[2])
                            else:
                                # A bare float has no observation timestamp.
                                raw_val = v
                                ts = None
                    elif p.symbol in self._market_prices:
                        v = self._market_prices[p.symbol]
                        if isinstance(v, tuple):
                            raw_val, ts = v[0], v[1]
                        else:
                            raw_val = v
                        meta = self._price_metadata.get(p.symbol, {})
                        is_closing = meta.get("is_closing_price", False)

                    err = None
                    if raw_val is None:
                        err = "missing_price"
                    else:
                        try:
                            num = float(raw_val)
                            if num <= 0.0 or math.isnan(num) or math.isinf(num):
                                err = "invalid_price"
                            elif effective_max_age is not None:
                                if ts is None:
                                    err = "timestamp_unknown"
                                elif ts.tzinfo is None:
                                    err = "naive_timestamp"
                                elif is_closing or is_valid_closing_mark_off_hours(target_market, ts, as_of=now):
                                    pass
                                else:
                                    age = (now - ts).total_seconds()
                                    if age < 0:
                                        err = "future_timestamp"
                                    elif age > effective_max_age:
                                        err = "stale_price"
                        except (ValueError, TypeError):
                            err = "invalid_price"

                    if err is not None:
                        if strict:
                            raise PaperValuationError(
                                f"Cannot compute portfolio state: {err} for open position '{p.symbol}'. Entry price cannot be assumed.",
                                symbol=p.symbol,
                                reason=err,
                            )
                        unpriced_list.append(p.symbol)
                        unpriced_reasons[p.symbol] = err
                    else:
                        if p.side == PaperOrderSide.BUY:
                            unrealized_pnl += p.quantity * (num - p.fill_price)
                        elif p.side == PaperOrderSide.SELL:
                            unrealized_pnl += p.quantity * (p.fill_price - num)
                        priced_val += p.quantity * num

                unpriced = tuple(unpriced_list)
                if not unpriced:
                    equity = cash + total_open_cost + unrealized_pnl
                    val_status = "marked_to_market"
                    estimated_equity = None
                else:
                    equity = cash + priced_val
                    val_status = "incomplete"
                    unpriced_cost = sum(p.quantity * p.fill_price for p in open_rows if p.symbol in unpriced)
                    estimated_equity = cash + priced_val + unpriced_cost

            margin_used = sum(p.quantity * p.fill_price for p in open_rows)
            if val_status != "incomplete":
                peak_equity = max(peak_equity, equity)
                current_drawdown = max(0.0, peak_equity - equity)
                max_drawdown = max(max_drawdown, current_drawdown)
                if persist_high_water:
                    peak_equity, max_drawdown, _ = self._persist_observation_locked(
                        equity, peak_equity, max_drawdown, now
                    )
                    current_drawdown = max(0.0, peak_equity - equity)
                    max_drawdown = max(max_drawdown, current_drawdown)
            else:
                current_drawdown = None

            return PaperPortfolioState(
                cash=cash,
                equity=equity,
                margin_used=margin_used,
                free_margin=equity - margin_used,
                open_positions=open_rows,
                closed_positions=closed_rows,
                peak_equity=peak_equity,
                current_drawdown=current_drawdown,
                max_drawdown=max_drawdown,
                updated_at=now,
                unrealized_pnl=unrealized_pnl,
                valuation_status=val_status,
                unpriced_symbols=unpriced,
                unpriced_reasons=unpriced_reasons,
                estimated_equity=estimated_equity,
            )
