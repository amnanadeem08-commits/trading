"""Safety correction tests for M3-P3 findings F1-F4.

Covers:
- F1: permanent UNKNOWN quarantine, no rollback, no success, reconciliation.
- F2: exact WAL transaction-record matching and legacy compatibility.
- F3: lifecycle/audit consistency for provisional/committed/failed/unresolved.
- F4: rollback removes only the exact entry created by the failed operation.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from audit import AuditLogger, InMemoryAuditStore
from config.settings import get_settings
from events import EventBus, InMemoryEventPersistenceStore
from models.common import utc_now
from models.decision import DecisionState
from models.risk import RiskVerdictStatus
from paper_trading import (
    FillConfig,
    PaperTradingOrchestrator,
    build_paper_risk_verdict,
)
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.contracts.fill import SimulatedFill
from paper_trading.contracts.journal import PaperJournalEntry
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.contracts.paper_request import (
    PaperOrchestrationResult,
    PaperSessionStatus,
)
from paper_trading.exceptions import (
    PaperIntegrityError,
    PaperQuarantinePersistenceError,
    PaperRecordImmutableError,
    PaperRegistrationError,
    PaperTransactionError,
    PaperTransactionQuarantineError,
    TransactionOutcome,
)
from paper_trading.fill.executor import SimulatedFillExecutor
from paper_trading.journal import reset_paper_journal_store
from paper_trading.journal.service import (
    PaperJournalService,
    set_default_paper_journal_service,
)
from paper_trading.journal.store import PaperJournalStore
from paper_trading.lifecycle import (
    PaperTradingLifecycleService,
    set_default_paper_lifecycle_service,
)
from paper_trading.registry.paper_registry import PaperSessionRegistry, reset_paper_registry
from paper_trading.storage.file_store import FilePaperTradingStore
from signal_engine import SignalAssembler
from tests.paper_trading.test_file_store import (
    _sample_fill,
    _sample_journal,
    _sample_order,
)
from tests.signal_helpers import make_assembly_request
from tests.winning_trader.test_wtse_paper_trading import _make_wtse_decision
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeStatus,
    auto_paper_trade_wtse_decision,
)

INITIAL_CASH = 100_000.0


@pytest.fixture(autouse=True)
def _isolated_state():
    reset_paper_registry()
    reset_paper_journal_store()
    set_default_paper_journal_service(None)
    event_store = InMemoryEventPersistenceStore()
    audit_store = InMemoryAuditStore()
    service = PaperTradingLifecycleService(
        event_bus=EventBus(persistence=event_store),
        audit_logger=AuditLogger(audit_store),
    )
    set_default_paper_lifecycle_service(service)
    yield SimpleNamespace(
        event_store=event_store,
        audit_store=audit_store,
        service=service,
    )
    set_default_paper_lifecycle_service(None)
    reset_paper_registry()
    reset_paper_journal_store()
    set_default_paper_journal_service(None)


def _store(tmp_path: Path) -> FilePaperTradingStore:
    return FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")


def _plain_store(tmp_path: Path) -> FilePaperTradingStore:
    return FilePaperTradingStore(base_dir=tmp_path)


def _orchestrator() -> PaperTradingOrchestrator:
    return PaperTradingOrchestrator(
        registry=PaperSessionRegistry(),
        settings=get_settings(),
        fill_executor=SimulatedFillExecutor(config=FillConfig(initial_cash=INITIAL_CASH)),
    )


def _row(symbol: str, signal: str, price: float) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "market": "crypto:binance",
        "signal": signal,
        "price": price,
        "confidence": 0.9,
        "timestamp": utc_now(),
    }


def _buy_row(symbol: str = "BTCUSDT", price: float = 50_000.0) -> dict[str, Any]:
    return _row(symbol, "buy", price)


def _sell_row(symbol: str = "BTCUSDT", price: float = 51_000.0) -> dict[str, Any]:
    return _row(symbol, "sell", price)


def _buy_decision(
    decision_id: str = "dec-buy-1", symbol: str = "BTC/USDT", price: float = 50_000.0
):
    return _make_wtse_decision(
        decision_id=decision_id,
        symbol=symbol,
        market="crypto:binance",
        decision_state=DecisionState.BUY,
        entry_reference=price,
        position_size=0.1,
        timestamp=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )


def _run_adapter(
    adapter: str,
    *,
    store: FilePaperTradingStore,
    orchestrator: PaperTradingOrchestrator,
    row: dict[str, Any] | None = None,
    decision: Any | None = None,
) -> Any:
    if adapter == "scanner":
        return auto_paper_trade_scanner_results(
            [row or _buy_row()],
            default_market_id="crypto:binance",
            store=store,
            orchestrator=orchestrator,
            enabled=True,
        )
    return auto_paper_trade_wtse_decision(
        decision or _buy_decision(),
        store=store,
        orchestrator=orchestrator,
        enabled=True,
    )


def _assert_blocked(result: Any, adapter: str) -> None:
    if adapter == "scanner":
        assert result == ()
    else:
        assert result.status == WTSEPaperTradeStatus.ERROR


def _assert_succeeded(result: Any, adapter: str) -> None:
    if adapter == "scanner":
        assert len(result) == 1
    else:
        assert result.status == WTSEPaperTradeStatus.FILLED


def _assert_duplicate_skipped(result: Any, adapter: str) -> None:
    if adapter == "scanner":
        assert result == ()
    else:
        assert result.status == WTSEPaperTradeStatus.SKIPPED_DUPLICATE


def _position(
    position_id: str,
    fill_id: str,
    *,
    status: PositionStatus = PositionStatus.OPEN,
    symbol: str = "BTCUSDT",
) -> PositionLedgerEntry:
    ts = utc_now()
    return PositionLedgerEntry(
        position_id=position_id,
        symbol=symbol,
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50_000.0,
        fill_price=50_050.0,
        status=status,
        opened_at=ts,
        closed_at=ts if status == PositionStatus.CLOSED else None,
        fill_id=fill_id,
        trade_id=f"trade-{fill_id}",
    )


def _pnl(position_id: str, fill_id: str, *, symbol: str = "BTCUSDT") -> PnLLedgerEntry:
    return PnLLedgerEntry(
        trade_id=f"trade-{fill_id}",
        position_id=position_id,
        symbol=symbol,
        market="crypto:binance",
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=10.0,
        slippage=25.0,
        running_equity=99_990.0,
        drawdown=10.0,
        timestamp=utc_now(),
        fill_id=fill_id,
    )


def _txn_bundle(
    tag: str,
    *,
    position_id: str,
    fill_id: str,
    request_id: str | None = None,
    status: PositionStatus = PositionStatus.OPEN,
    journal_id: str | None = None,
) -> tuple[
    PaperOrderRequest,
    SimulatedFill,
    PositionLedgerEntry,
    PnLLedgerEntry,
    PaperJournalEntry,
]:
    req = request_id or f"req-{tag}"
    return (
        _sample_order(req),
        _sample_fill(fill_id, req),
        _position(position_id, fill_id, status=status),
        _pnl(position_id, fill_id),
        _sample_journal(journal_id or f"j-{tag}", req),
    )


class _FsyncFailProxy:
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __enter__(self) -> _FsyncFailProxy:
        self._inner.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        return self._inner.__exit__(exc_type, exc, tb)

    def write(self, data: str) -> Any:
        return self._inner.write(data)

    def flush(self) -> Any:
        return self._inner.flush()

    def fileno(self) -> int:
        raise OSError("simulated fsync failure")


def _store_fault(target: str, *, occurrence: int = 1, mode: str = "open"):
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        orig_open = Path.open
        counts = {"n": 0}

        def mock_open(self: Path, *args: Any, **kwargs: Any):
            open_mode = args[0] if args else kwargs.get("mode", "r")
            if "a" in str(open_mode) and Path(self).name == target:
                counts["n"] += 1
                if counts["n"] == occurrence:
                    if mode == "open":
                        raise OSError(f"simulated append failure on {target}")
                    real = orig_open(self, *args, **kwargs)
                    return _FsyncFailProxy(real)
            return orig_open(self, *args, **kwargs)

        with patch.object(Path, "open", mock_open):
            yield

    return _ctx()


class _PermanentUnknownStore(FilePaperTradingStore):
    """Raises UNKNOWN before writing; reconciliation always stays UNKNOWN."""

    def record_transaction(self, *args: Any, **kwargs: Any):
        raise PaperTransactionError(
            "simulated permanent unknown before write",
            outcome=TransactionOutcome.UNKNOWN,
            transaction_id=kwargs.get("transaction_id"),
        )

    def reconcile_transaction_outcome(self, *args: Any, **kwargs: Any):
        return TransactionOutcome.UNKNOWN


class _PermanentUnknownAfterCommitStore(FilePaperTradingStore):
    """Commits durably then raises UNKNOWN; reconciliation always stays UNKNOWN."""

    def record_transaction(self, *args: Any, **kwargs: Any):
        super().record_transaction(*args, **kwargs)
        raise PaperTransactionError(
            "simulated permanent unknown after commit",
            outcome=TransactionOutcome.UNKNOWN,
            transaction_id=kwargs.get("transaction_id"),
        )

    def reconcile_transaction_outcome(self, *args: Any, **kwargs: Any):
        return TransactionOutcome.UNKNOWN


# ---------------------------------------------------------------------------
# F1: permanent UNKNOWN quarantine and explicit reconciliation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_unknown_before_write_quarantines_until_explicit_reconciliation(
    tmp_path: Path, adapter: str
) -> None:
    store = _PermanentUnknownStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    cash_before = manager.cash

    result = _run_adapter(adapter, store=store, orchestrator=orch)
    _assert_blocked(result, adapter)

    # UNKNOWN must not roll back manager/registry/journal state silently.
    assert len(manager.open_positions()) == 1
    assert orch.has_pending_unknown_transactions
    txn_ids = orch.pending_unknown_transaction_ids()
    assert len(txn_ids) == 1
    txn_id = txn_ids[0]
    assert orch.registry.size == 1
    assert len(orch._journal.list_entries()) == 1
    failed_session = orch._journal.list_entries()[0].session_id
    assert failed_session != ""

    # Durable quarantine survives a fresh store (restart).
    fresh = _store(tmp_path)
    assert txn_id in fresh.unresolved_transaction_ids
    assert fresh.is_quarantined
    assert fresh.list_orders() == ()
    assert fresh.list_fills() == ()
    assert fresh.list_positions() == ()

    # Both adapters block new trades while quarantined, even with a fresh orchestrator.
    other_orch = _orchestrator()
    if adapter == "scanner":
        blocked = auto_paper_trade_scanner_results(
            [_buy_row("ETHUSDT", 3_000.0)],
            default_market_id="crypto:binance",
            store=fresh,
            orchestrator=other_orch,
            enabled=True,
        )
        assert blocked == ()
    else:
        blocked = auto_paper_trade_wtse_decision(
            _buy_decision("dec-blocked-eth", "ETH/USDT", 3_000.0),
            store=fresh,
            orchestrator=other_orch,
            enabled=True,
        )
        assert blocked.status == WTSEPaperTradeStatus.ERROR
        assert "quarantined" in " ".join(blocked.reasons).lower()

    # An unrelated portfolio in a separate directory is unaffected.
    separate_store = _store(tmp_path / "separate")
    separate_orch = _orchestrator()
    if adapter == "scanner":
        separate_result = _run_adapter(
            adapter,
            store=separate_store,
            orchestrator=separate_orch,
            row=_buy_row("ETHUSDT", 3_000.0),
        )
    else:
        separate_result = _run_adapter(
            adapter,
            store=separate_store,
            orchestrator=separate_orch,
            decision=_buy_decision("dec-separate-eth", "ETH/USDT", 3_000.0),
        )
    _assert_succeeded(separate_result, adapter)
    assert separate_store.unresolved_transaction_ids == ()
    assert separate_store.verify_integrity().is_clean

    # Explicit reconciliation classifies absent rows as NOT_COMMITTED and clears quarantine.
    outcomes = orch.reconcile_pending_transactions(fresh)
    assert outcomes == {txn_id: TransactionOutcome.NOT_COMMITTED}
    assert not orch.has_pending_unknown_transactions
    assert fresh.unresolved_transaction_ids == ()
    assert fresh.is_quarantined is False
    assert manager.open_positions() == ()
    assert manager.cash == pytest.approx(cash_before)
    assert orch.registry.size == 0
    assert failed_session not in {
        e.session_id for e in orch._journal.list_entries()
    }
    assert fresh.verify_integrity().is_clean

    # Retry now succeeds, and duplicate protection is preserved.
    retry_row = _buy_row()
    retry = _run_adapter(adapter, store=fresh, orchestrator=orch, row=retry_row)
    _assert_succeeded(retry, adapter)
    duplicate = _run_adapter(adapter, store=fresh, orchestrator=orch, row=retry_row)
    _assert_duplicate_skipped(duplicate, adapter)
    assert len(fresh.list_orders()) == 1
    assert len(fresh.list_positions()) == 1
    assert orch.registry.size == 1


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_unknown_after_commit_emits_no_success_until_reconciled(
    tmp_path: Path, adapter: str, _isolated_state: Any
) -> None:
    store = _PermanentUnknownAfterCommitStore(
        base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT"
    )
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    row = _buy_row()

    result = _run_adapter(adapter, store=store, orchestrator=orch, row=row)
    _assert_blocked(result, adapter)

    txn_id = orch.pending_unknown_transaction_ids()[0]
    events = list(_isolated_state.event_store.list_events())
    statuses = {e.payload.get("lifecycle_status") for e in events}
    assert statuses == {"provisional", "unresolved"}
    assert all(e.payload.get("transaction_id") == txn_id for e in events)
    assert {e.payload.get("transaction_outcome") for e in events} == {"provisional", "unknown"}
    assert "committed" not in {e.payload.get("transaction_outcome") for e in events}

    fresh = _store(tmp_path)
    assert txn_id in fresh.unresolved_transaction_ids
    assert fresh.is_quarantined

    # Explicit reconciliation detects all exact rows and classifies COMMITTED.
    outcomes = orch.reconcile_pending_transactions(fresh)
    assert outcomes == {txn_id: TransactionOutcome.COMMITTED}
    assert fresh.unresolved_transaction_ids == ()
    assert fresh.is_quarantined is False
    assert not orch.has_pending_unknown_transactions
    assert len(manager.open_positions()) == 1

    # Success events appear once, only after reconciliation.
    events_after = list(_isolated_state.event_store.list_events())
    committed = [
        e for e in events_after if e.payload.get("transaction_outcome") == "committed"
    ]
    assert {e.payload.get("lifecycle_status") for e in committed} == {
        "filled",
        "position_opened",
    }
    assert len(committed) == 2
    assert all(e.payload.get("transaction_id") == txn_id for e in committed)

    # Rows stay intact and a duplicate retry adds no events.
    assert len(fresh.list_orders()) == 1
    assert len(fresh.list_fills()) == 1
    assert len(fresh.list_positions()) == 1
    assert len(fresh.list_pnl_entries()) == 1
    assert len(fresh.list_journal_entries()) == 1
    assert fresh.verify_integrity().is_clean

    event_count = _isolated_state.event_store.count()
    audit_count = _isolated_state.audit_store.count()
    duplicate = _run_adapter(adapter, store=fresh, orchestrator=orch, row=row)
    _assert_duplicate_skipped(duplicate, adapter)
    assert _isolated_state.event_store.count() == event_count
    assert _isolated_state.audit_store.count() == audit_count


def test_record_transaction_fails_closed_while_quarantined(tmp_path: Path) -> None:
    store = _plain_store(tmp_path)
    store.quarantine_transaction(
        transaction_id="txn-q",
        records={"orders": ["req-q"]},
        record_identity={"orders": ["req-q"]},
        reason="simulated unknown",
    )
    order, fill, pos, pnl, journal = _txn_bundle("q", position_id="pos-q", fill_id="fill-q")
    with pytest.raises(PaperTransactionQuarantineError):
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
        )


# ---------------------------------------------------------------------------
# F2: exact WAL record matching
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fail_target", ["orders.jsonl", "fills.jsonl", "positions.jsonl", "pnl.jsonl"]
)
def test_failed_close_hidden_and_retry_no_duplicates(tmp_path: Path, fail_target: str) -> None:
    store = _plain_store(tmp_path)
    shared_position = "pos-shared"
    open_order, open_fill, open_pos, open_pnl, open_journal = _txn_bundle(
        "open", position_id=shared_position, fill_id="fill-open"
    )
    store.record_transaction(
        order=open_order,
        fill=open_fill,
        position=open_pos,
        pnl=open_pnl,
        journal_entries=(open_journal,),
        transaction_id="txn-open",
    )

    close_order, close_fill, close_pos, close_pnl, close_journal = _txn_bundle(
        "close",
        position_id=shared_position,
        fill_id="fill-close",
        status=PositionStatus.CLOSED,
    )
    with (
        _store_fault(fail_target, occurrence=1, mode="open"),
        pytest.raises(PaperTransactionError) as exc_info,
    ):
        store.record_transaction(
            order=close_order,
            fill=close_fill,
            position=close_pos,
            pnl=close_pnl,
            journal_entries=(close_journal,),
            transaction_id="txn-close",
        )
    assert exc_info.value.outcome == TransactionOutcome.NOT_COMMITTED

    # Reload: earlier committed open is visible, failed close is hidden.
    reloaded = _plain_store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    assert [p.fill_id for p in reloaded.list_positions()] == ["fill-open"]
    open_row = reloaded.open_for_symbol("BTCUSDT")
    assert open_row is not None
    assert open_row.fill_id == "fill-open"
    assert reloaded.verify_integrity().is_clean
    assert len(reloaded.corrupted_records) == 0

    # Retry with the same record IDs succeeds without duplicates or loss.
    retry_store = _plain_store(tmp_path)
    retry_store.record_transaction(
        order=close_order,
        fill=close_fill,
        position=close_pos,
        pnl=close_pnl,
        journal_entries=(close_journal,),
        transaction_id="txn-close-2",
    )
    after = _plain_store(tmp_path)
    assert len(after.list_orders()) == 2
    assert len(after.list_fills()) == 2
    assert len(after.list_positions()) == 2
    assert len(after.list_pnl_entries()) == 2
    assert len(after.list_journal_entries()) == 2
    assert sorted(p.fill_id for p in after.list_positions()) == ["fill-close", "fill-open"]
    assert after.open_for_symbol("BTCUSDT") is None
    assert after.verify_integrity().is_clean


def test_multiple_reopen_close_cycles_with_shared_position_id(tmp_path: Path) -> None:
    store = _plain_store(tmp_path)
    shared_position = "pos-cycle"
    bundles = [
        ("c1", "fill-c1", PositionStatus.OPEN),
        ("c2", "fill-c2", PositionStatus.CLOSED),
        ("c3", "fill-c3", PositionStatus.OPEN),
        ("c4", "fill-c4", PositionStatus.CLOSED),
    ]
    for tag, fill_id, status in bundles:
        order, fill, pos, pnl, journal = _txn_bundle(
            tag, position_id=shared_position, fill_id=fill_id, status=status
        )
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
            transaction_id=f"txn-{tag}",
        )

    reloaded = _plain_store(tmp_path)
    assert len(reloaded.list_orders()) == 4
    assert len(reloaded.list_fills()) == 4
    assert len(reloaded.list_positions()) == 4
    assert len(reloaded.list_pnl_entries()) == 4
    assert len(reloaded.list_journal_entries()) == 4
    assert all(p.position_id == shared_position for p in reloaded.list_positions())
    assert reloaded.open_for_symbol("BTCUSDT") is None
    assert reloaded.verify_integrity().is_clean


def test_legacy_wal_started_close_is_hidden_and_open_visible(tmp_path: Path) -> None:
    store = _plain_store(tmp_path)
    shared_position = "pos-legacy"
    open_order, open_fill, open_pos, open_pnl, open_journal = _txn_bundle(
        "legacy-open", position_id=shared_position, fill_id="fill-legacy-open"
    )
    store.record_transaction(
        order=open_order,
        fill=open_fill,
        position=open_pos,
        pnl=open_pnl,
        journal_entries=(open_journal,),
        transaction_id="txn-legacy-open",
    )

    # Simulate a legacy WAL: remove record_identity from existing entries.
    txn_path = tmp_path / "transactions.jsonl"
    stripped: list[str] = []
    for raw in txn_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        data = json.loads(raw)
        data.pop("record_identity", None)
        stripped.append(json.dumps(data))
    txn_path.write_text("\n".join(stripped) + "\n", encoding="utf-8")

    # Failed legacy close: rows written except the journal row, and no terminal marker.
    close_order, close_fill, close_pos, close_pnl, _close_journal = _txn_bundle(
        "legacy-close",
        position_id=shared_position,
        fill_id="fill-legacy-close",
        status=PositionStatus.CLOSED,
    )
    for path, obj in (
        (tmp_path / "orders.jsonl", close_order),
        (tmp_path / "fills.jsonl", close_fill),
        (tmp_path / "positions.jsonl", close_pos),
        (tmp_path / "pnl.jsonl", close_pnl),
    ):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(obj.model_dump_json() + "\n")
    legacy_started = {
        "transaction_id": "txn-legacy-close",
        "status": "started",
        "records": {
            "orders": ["req-legacy-close"],
            "fills": ["fill-legacy-close"],
            "positions": [shared_position],
            "pnl": ["fill-legacy-close"],
            "journals": ["j-legacy-close"],
        },
    }
    with txn_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(legacy_started) + "\n")

    reloaded = _plain_store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    open_row = reloaded.open_for_symbol("BTCUSDT")
    assert open_row is not None
    assert open_row.fill_id == "fill-legacy-open"
    assert reloaded.verify_integrity().is_clean
    assert len(reloaded.corrupted_records) == 0


def test_legacy_entity_rows_only_remain_readable(tmp_path: Path) -> None:
    order, fill, pos, pnl, journal = _txn_bundle(
        "entities-only", position_id="pos-entities", fill_id="fill-entities"
    )
    for filename, obj in (
        ("orders.jsonl", order),
        ("fills.jsonl", fill),
        ("positions.jsonl", pos),
        ("pnl.jsonl", pnl),
        ("journal.jsonl", journal),
    ):
        (tmp_path / filename).write_text(obj.model_dump_json() + "\n", encoding="utf-8")

    reloaded = _plain_store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    assert reloaded.open_for_symbol("BTCUSDT") is not None
    assert reloaded.verify_integrity().is_clean
    assert len(reloaded.corrupted_records) == 0


def test_ambiguous_legacy_identity_fails_closed(tmp_path: Path) -> None:
    txn_path = tmp_path / "transactions.jsonl"
    ambiguous = {
        "transaction_id": "txn-ambiguous",
        "status": "started",
        "records": {"positions": ["pos-ambiguous"]},
    }
    txn_path.write_text(json.dumps(ambiguous) + "\n", encoding="utf-8")

    store = _plain_store(tmp_path)
    assert len(store.corrupted_records) >= 1
    assert "identity" in store.corrupted_records[0].error_message.lower()
    assert not store.verify_integrity().is_clean

    outcome = store.reconcile_transaction_outcome(
        order_request_id="req-ambiguous",
        fill_id="fill-ambiguous",
        position_id="pos-ambiguous",
        pnl_fill_id="fill-ambiguous",
        transaction_id="txn-ambiguous",
    )
    assert outcome == TransactionOutcome.UNKNOWN

    order, fill, pos, pnl, journal = _txn_bundle(
        "ambiguous-new", position_id="pos-new", fill_id="fill-new"
    )
    with pytest.raises(PaperIntegrityError):
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
        )
    with pytest.raises(PaperIntegrityError), store.transaction():
        pass


def test_unmatched_aborted_row_with_shared_position_id_does_not_hide_open(
    tmp_path: Path,
) -> None:
    store = _plain_store(tmp_path)
    shared_position = "pos-aborted"
    open_order, open_fill, open_pos, open_pnl, open_journal = _txn_bundle(
        "aborted-open", position_id=shared_position, fill_id="fill-aborted-open"
    )
    store.record_transaction(
        order=open_order,
        fill=open_fill,
        position=open_pos,
        pnl=open_pnl,
        journal_entries=(open_journal,),
        transaction_id="txn-aborted-open",
    )

    close_order, close_fill, close_pos, close_pnl, close_journal = _txn_bundle(
        "aborted-close",
        position_id=shared_position,
        fill_id="fill-aborted-close",
        status=PositionStatus.CLOSED,
    )
    for filename, obj in (
        ("orders.jsonl", close_order),
        ("fills.jsonl", close_fill),
        ("positions.jsonl", close_pos),
        ("pnl.jsonl", close_pnl),
        ("journal.jsonl", close_journal),
    ):
        with (tmp_path / filename).open("a", encoding="utf-8") as handle:
            handle.write(obj.model_dump_json() + "\n")
    aborted_started = {
        "transaction_id": "txn-aborted-close",
        "status": "started",
        "records": {
            "orders": ["req-aborted-close"],
            "fills": ["fill-aborted-close"],
            "positions": [shared_position],
            "pnl": ["fill-aborted-close"],
            "journals": ["j-aborted-close"],
        },
        "record_identity": {
            "orders": ["req-aborted-close"],
            "fills": ["fill-aborted-close"],
            "positions": [[shared_position, "fill-aborted-close"]],
            "pnl": ["fill-aborted-close"],
            "journals": ["j-aborted-close"],
        },
    }
    aborted = {
        "transaction_id": "txn-aborted-close",
        "status": "aborted",
        "records": {
            "orders": ["req-aborted-close"],
            "fills": ["fill-aborted-close"],
            "positions": [shared_position],
            "pnl": ["fill-aborted-close"],
            "journals": ["j-aborted-close"],
        },
        "record_identity": {
            "orders": ["req-aborted-close"],
            "fills": ["fill-aborted-close"],
            "positions": [[shared_position, "fill-aborted-close"]],
            "pnl": ["fill-aborted-close"],
            "journals": ["j-aborted-close"],
        },
    }
    with (tmp_path / "transactions.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(aborted_started) + "\n")
        handle.write(json.dumps(aborted) + "\n")

    reloaded = _plain_store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    open_row = reloaded.open_for_symbol("BTCUSDT")
    assert open_row is not None
    assert open_row.fill_id == "fill-aborted-open"
    assert reloaded.verify_integrity().is_clean


# ---------------------------------------------------------------------------
# F3: lifecycle and audit consistency
# ---------------------------------------------------------------------------


def test_not_committed_failure_emits_no_false_success_and_retry_dedupes(
    tmp_path: Path, _isolated_state: Any
) -> None:
    store = _store(tmp_path)
    orch = _orchestrator()
    row = _buy_row()

    with _store_fault("positions.jsonl", occurrence=1, mode="open"):
        failed = auto_paper_trade_scanner_results(
            [row],
            default_market_id="crypto:binance",
            store=store,
            orchestrator=orch,
            enabled=True,
        )
    assert failed == ()

    events = list(_isolated_state.event_store.list_events())
    by_status = {e.payload.get("lifecycle_status"): e for e in events}
    assert set(by_status) == {"provisional", "failed"}
    assert by_status["provisional"].payload["transaction_outcome"] == "provisional"
    assert by_status["failed"].payload["transaction_outcome"] == "not_committed"
    assert all(e.payload.get("transaction_id") for e in events)
    failed_txn = by_status["failed"].payload["transaction_id"]
    assert failed_txn == by_status["provisional"].payload["transaction_id"]
    assert "committed" not in {
        e.payload.get("transaction_outcome") for e in events
    }

    audits = list(_isolated_state.audit_store.read(market_id=events[0].market_id))
    assert len(audits) == len(events)
    audit_payloads = {
        json.loads(a.execution_result)["payload"]["lifecycle_status"]: json.loads(
            a.execution_result
        )["payload"]
        for a in audits
    }
    assert audit_payloads["failed"]["transaction_id"] == failed_txn
    assert audit_payloads["failed"]["transaction_outcome"] == "not_committed"
    assert audit_payloads["provisional"]["transaction_outcome"] == "provisional"

    # Retry succeeds and emits committed success events once.
    retried = auto_paper_trade_scanner_results(
        [row],
        default_market_id="crypto:binance",
        store=store,
        orchestrator=orch,
        enabled=True,
    )
    assert len(retried) == 1
    events_after = list(_isolated_state.event_store.list_events())
    committed = [
        e for e in events_after if e.payload.get("transaction_outcome") == "committed"
    ]
    assert {e.payload.get("lifecycle_status") for e in committed} == {
        "filled",
        "position_opened",
    }
    assert len(committed) == 2
    success_txn = committed[0].payload["transaction_id"]
    assert success_txn
    assert success_txn != failed_txn
    failed_events = [
        e for e in events_after if e.payload.get("lifecycle_status") == "failed"
    ]
    assert len(failed_events) == 1

    # Duplicate retry adds no events or audits.
    event_count = _isolated_state.event_store.count()
    audit_count = _isolated_state.audit_store.count()
    duplicate = auto_paper_trade_scanner_results(
        [row],
        default_market_id="crypto:binance",
        store=store,
        orchestrator=orch,
        enabled=True,
    )
    assert duplicate == ()
    assert _isolated_state.event_store.count() == event_count
    assert _isolated_state.audit_store.count() == audit_count


# ---------------------------------------------------------------------------
# F4: exact rollback identity
# ---------------------------------------------------------------------------


def _priced_signal(signal_id: str):
    return SignalAssembler().assemble(
        make_assembly_request(
            signal_id=signal_id,
            decision=DecisionState.BUY,
            confidence=0.65,
            indicator_values={"rsi_14": 42.0, "close": 100.0},
        )
    )


class _FixedRequestOrchestrator(PaperTradingOrchestrator):
    """Test helper that fixes the mapped order request_id for deterministic fill ids."""

    def __init__(self, *, fixed_request_id: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._fixed_request_id = fixed_request_id

    def map_signal(
        self,
        signal: Any,
        *,
        session_id: str,
        request_id: str | None = None,
        quantity: float | None = None,
        require_reference_price_for_directional: bool = True,
    ):
        return super().map_signal(
            signal,
            session_id=session_id,
            request_id=self._fixed_request_id,
            quantity=quantity,
            require_reference_price_for_directional=require_reference_price_for_directional,
        )


def test_rollback_preserves_earlier_success_and_removes_only_exact_operation() -> None:
    journal_store = PaperJournalStore()
    set_default_paper_journal_service(PaperJournalService(store=journal_store))

    signal = _priced_signal("sig-rb-1")
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)
    ts = utc_now()

    # First orchestrator: committed non-deferred fill.
    orch_a = _orchestrator()
    result_a = orch_a.execute_simulated_fill(
        signal,
        session_id="sess-rb",
        verdict=verdict,
        fill_timestamp=ts,
        quantity=2.0,
    )
    assert orch_a.registry.size == 1
    assert len(journal_store.list_entries()) == 1

    # A committed fill has no pending artifact; rollback is a strict no-op.
    assert (
        orch_a.rollback_simulated_fill(
            session_id="sess-rb",
            signal_id=signal.signal_id,
            fill_id=result_a.fill.fill_id,
        )
        is False
    )
    assert orch_a.registry.size == 1
    assert len(journal_store.list_entries()) == 1

    # Duplicate execution is still rejected by the registry.
    with pytest.raises(PaperRegistrationError):
        orch_a.execute_simulated_fill(
            signal,
            session_id="sess-rb",
            verdict=verdict,
            fill_timestamp=ts,
            quantity=2.0,
        )
    assert orch_a.registry.size == 1  # registry kept the earlier record; new one rejected

    # Second orchestrator (fresh registry, shared journal store) reuses the entry.
    fixed = _FixedRequestOrchestrator(
        registry=PaperSessionRegistry(),
        settings=get_settings(),
        fill_executor=SimulatedFillExecutor(config=FillConfig(initial_cash=INITIAL_CASH)),
        fixed_request_id=result_a.fill.request_id,
    )
    orch_b = fixed
    result_b = orch_b.execute_simulated_fill(
        signal,
        session_id="sess-rb",
        verdict=verdict,
        fill_timestamp=ts,
        quantity=2.0,
        transaction_id="txn-rb-b",
        defer_lifecycle=True,
    )
    assert result_b.fill.fill_id == result_a.fill.fill_id
    assert orch_b.registry.size == 1
    assert len(journal_store.list_entries()) == 1

    # Wrong transaction identity must not roll back.
    assert (
        orch_b.rollback_simulated_fill(
            session_id="sess-rb",
            signal_id=signal.signal_id,
            fill_id=result_b.fill.fill_id,
            transaction_id="txn-other",
        )
        is False
    )
    assert orch_b.registry.size == 1

    # Exact failed operation rollback removes only orch_b's session; earlier journal stays.
    assert (
        orch_b.rollback_simulated_fill(
            session_id="sess-rb",
            signal_id=signal.signal_id,
            fill_id=result_b.fill.fill_id,
            transaction_id="txn-rb-b",
        )
        is True
    )
    assert orch_b.registry.size == 0
    assert orch_a.registry.size == 1  # earlier orchestrator registry untouched
    assert len(journal_store.list_entries()) == 1

    # Journal store exact-identity removal.
    entry = journal_store.list_entries()[0]
    copy = entry.model_copy()
    assert journal_store.remove_entry(copy) is False
    assert len(journal_store.list_entries()) == 1
    assert journal_store.remove_entry(entry) is True
    assert journal_store.list_entries() == ()


def test_registry_rollback_requires_exact_record_object() -> None:
    registry = PaperSessionRegistry()
    result = PaperOrchestrationResult(
        session_id="sess-exact",
        signal_id="sig-exact",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        decision=DecisionState.BUY,
        status=PaperSessionStatus.FILLED,
        message="simulated fill",
    )
    record = registry.register(result)
    copy = record.model_copy()
    assert (
        registry._rollback_register(
            "sess-exact", signal_id="sig-exact", expected_record=copy
        )
        is False
    )
    assert registry.size == 1
    assert (
        registry._rollback_register(
            "sess-exact", signal_id="sig-exact", expected_record=record
        )
        is True
    )
    assert registry.size == 0


def test_legacy_remove_entries_for_fill_removes_at_most_one() -> None:
    journal_store = PaperJournalStore()
    first = _sample_journal("j-legacy-1", "req-legacy").model_copy(
        update={"fill_id": "fill-legacy"}
    )
    second = first.model_copy(update={"journal_id": "j-legacy-2"})
    journal_store.append(first)
    journal_store.append(second)
    assert len(journal_store.list_entries()) == 2

    removed = journal_store.remove_entries_for_fill(
        session_id=first.session_id, fill_id="fill-legacy"
    )
    assert removed == 1
    remaining = journal_store.list_entries()
    assert len(remaining) == 1
    assert remaining[0].journal_id == "j-legacy-1"


# ---------------------------------------------------------------------------
# Post-audit residual defect regression tests (1-7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_unresolved_marker_failure_uses_fallback_and_fails_closed(
    tmp_path: Path, adapter: str
) -> None:
    store = _store(tmp_path)
    with (
        _store_fault("transactions.jsonl", occurrence=1, mode="open"),
        pytest.raises(PaperQuarantinePersistenceError) as excinfo,
    ):
        store.quarantine_transaction(
            transaction_id="txn-fallback",
            records={"orders": ["req-fallback"]},
            record_identity={"orders": ["req-fallback"]},
            reason="simulated marker failure",
        )
    assert excinfo.value.transaction_id == "txn-fallback"
    assert excinfo.value.outcome == TransactionOutcome.UNKNOWN
    assert store.is_quarantined
    assert "txn-fallback" in store.unresolved_transaction_ids
    order, fill, pos, pnl, journal = _txn_bundle(
        "fallback-write", position_id="pos-fallback-write", fill_id="fill-fallback-write"
    )
    with pytest.raises(PaperTransactionQuarantineError):
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
        )

    # Restart loads the fallback sidecar and cannot silently lose quarantine.
    assert store.quarantine_path.exists()
    restarted = _store(tmp_path)
    assert restarted.is_quarantined
    assert "txn-fallback" in restarted.unresolved_transaction_ids
    with pytest.raises(PaperTransactionQuarantineError):
        restarted.record_order(order)

    # Explicit reconciliation clears both the marker and the fallback sidecar.
    outcomes = restarted.reconcile_unresolved_transactions()
    assert outcomes == {"txn-fallback": TransactionOutcome.NOT_COMMITTED}
    assert restarted.is_quarantined is False
    assert "txn-fallback" not in restarted.quarantine_path.read_text(encoding="utf-8")
    fresh = _store(tmp_path)
    assert fresh.is_quarantined is False
    assert fresh.compact_transaction_log() >= 0
    assert _store(tmp_path).is_quarantined is False


def test_unresolved_marker_failure_without_fallback_keeps_in_memory_quarantine(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    with (
        patch.object(store, "_append_transaction_marker_record", return_value=False),
        patch.object(store, "_append_quarantine_fallback", return_value=False),
        pytest.raises(PaperQuarantinePersistenceError),
    ):
        store.quarantine_transaction(
            transaction_id="txn-both-fail",
            records={"orders": ["req-both"]},
            record_identity={"orders": ["req-both"]},
            reason="simulated dual failure",
        )
    assert store.is_quarantined
    order, fill, pos, pnl, journal = _txn_bundle(
        "both-fail-write", position_id="pos-both", fill_id="fill-both"
    )
    with pytest.raises(PaperTransactionQuarantineError):
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
        )
    # A later retry can persist the still-quarantined transaction.
    assert store.quarantine_transaction(
        transaction_id="txn-both-fail",
        records={"orders": ["req-both"]},
        record_identity={"orders": ["req-both"]},
    ) is True
    assert _store(tmp_path).is_quarantined


@pytest.mark.parametrize(
    "method_name", ["order", "fill", "position", "pnl", "journal"]
)
def test_public_single_record_writes_fail_closed_while_quarantined(
    tmp_path: Path, method_name: str
) -> None:
    store = _plain_store(tmp_path)
    assert store.quarantine_transaction(
        transaction_id="txn-single-guard",
        records={},
        record_identity={},
    ) is True
    order, fill, pos, pnl, journal = _txn_bundle(
        "single-guard", position_id="pos-single-guard", fill_id="fill-single-guard"
    )
    writers = {
        "order": lambda: store.record_order(order),
        "fill": lambda: store.record_fill(fill),
        "position": lambda: store.record_position(pos),
        "pnl": lambda: store.record_pnl(pnl),
        "journal": lambda: store.record_journal_entry(journal),
    }
    with pytest.raises(PaperTransactionQuarantineError):
        writers[method_name]()


def test_public_single_record_writes_blocked_on_corrupted_store(tmp_path: Path) -> None:
    store = _plain_store(tmp_path)
    (tmp_path / "orders.jsonl").write_text("{not valid json\n", encoding="utf-8")
    order, fill, pos, pnl, journal = _txn_bundle(
        "corrupt-guard", position_id="pos-corrupt-guard", fill_id="fill-corrupt-guard"
    )
    writers = (
        lambda: store.record_order(order),
        lambda: store.record_fill(fill),
        lambda: store.record_position(pos),
        lambda: store.record_pnl(pnl),
        lambda: store.record_journal_entry(journal),
    )
    for call in writers:
        with pytest.raises(PaperIntegrityError):
            call()


def test_lifecycle_success_and_failure_require_matching_pending_transaction(
    _isolated_state: Any,
) -> None:
    orch = _orchestrator()
    signal = _priced_signal("sig-guard")
    other_signal = _priced_signal("sig-guard-other")
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)
    ts = utc_now()
    result = orch.execute_simulated_fill(
        signal,
        session_id="sess-guard",
        verdict=verdict,
        fill_timestamp=ts,
        quantity=1.0,
        transaction_id="txn-guard",
        defer_lifecycle=True,
    )
    event_count = _isolated_state.event_store.count()

    # Unregistered fill or mismatched identity must emit nothing.
    other_orch = _orchestrator()
    assert (
        other_orch.confirm_simulated_fill(
            signal=signal, result=result, transaction_id="txn-guard"
        )
        is False
    )
    assert (
        other_orch.fail_simulated_fill(
            signal=signal, result=result, transaction_id="txn-guard"
        )
        is False
    )
    assert orch.confirm_simulated_fill(signal=signal, result=result, transaction_id=None) is False
    assert orch.confirm_simulated_fill(signal=signal, result=result, transaction_id="") is False
    assert (
        orch.confirm_simulated_fill(
            signal=signal, result=result, transaction_id="txn-other"
        )
        is False
    )
    assert (
        orch.confirm_simulated_fill(
            signal=other_signal, result=result, transaction_id="txn-guard"
        )
        is False
    )
    assert orch.fail_simulated_fill(signal=signal, result=result, transaction_id=None) is False
    assert (
        orch.fail_simulated_fill(
            signal=signal, result=result, transaction_id="txn-other"
        )
        is False
    )
    assert _isolated_state.event_store.count() == event_count

    # Rollback tombstones the artifact; confirm is then rejected but fail still works once.
    assert (
        orch.rollback_simulated_fill(
            session_id="sess-guard",
            signal_id=signal.signal_id,
            fill_id=result.fill.fill_id,
            transaction_id="txn-guard",
        )
        is True
    )
    assert (
        orch.rollback_simulated_fill(
            session_id="sess-guard",
            signal_id=signal.signal_id,
            fill_id=result.fill.fill_id,
            transaction_id="txn-guard",
        )
        is False
    )
    assert _isolated_state.event_store.count() == event_count
    assert (
        orch.confirm_simulated_fill(
            signal=signal, result=result, transaction_id="txn-guard"
        )
        is False
    )
    assert _isolated_state.event_store.count() == event_count
    assert (
        orch.fail_simulated_fill(
            signal=signal, result=result, transaction_id="txn-guard", reason="failed"
        )
        is True
    )
    failed_count = _isolated_state.event_store.count()
    assert failed_count > event_count
    assert (
        orch.fail_simulated_fill(
            signal=signal, result=result, transaction_id="txn-guard", reason="failed"
        )
        is False
    )
    assert _isolated_state.event_store.count() == failed_count
    outcomes = {
        e.payload.get("transaction_outcome")
        for e in _isolated_state.event_store.list_events()
    }
    assert "committed" not in outcomes


def test_lifecycle_confirm_is_single_use_after_success(_isolated_state: Any) -> None:
    orch = _orchestrator()
    signal = _priced_signal("sig-confirm-once")
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)
    result = orch.execute_simulated_fill(
        signal,
        session_id="sess-confirm-once",
        verdict=verdict,
        fill_timestamp=utc_now(),
        quantity=1.0,
        transaction_id="txn-confirm-once",
        defer_lifecycle=True,
    )
    assert (
        orch.confirm_simulated_fill(
            signal=signal, result=result, transaction_id="txn-confirm-once"
        )
        is True
    )
    count = _isolated_state.event_store.count()
    assert (
        orch.confirm_simulated_fill(
            signal=signal, result=result, transaction_id="txn-confirm-once"
        )
        is False
    )
    assert (
        orch.fail_simulated_fill(
            signal=signal, result=result, transaction_id="txn-confirm-once"
        )
        is False
    )
    assert _isolated_state.event_store.count() == count


def test_execute_rolls_back_manager_state_when_artifact_registration_fails(
    _isolated_state: Any,
) -> None:
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    signal = _priced_signal("sig-pre-artifact")
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)
    cash_before = manager.cash
    peak_before = manager._peak_equity
    price_before = manager.get_market_price(signal.symbol_id)
    with patch.object(
        orch._journal,
        "record_fill_accepted_tracked",
        side_effect=RuntimeError("simulated journal failure"),
    ), pytest.raises(RuntimeError):
        orch.execute_simulated_fill(
            signal,
            session_id="sess-pre-artifact",
            verdict=verdict,
            fill_timestamp=utc_now(),
            quantity=1.0,
            transaction_id="txn-pre-artifact",
        )
    assert manager.cash == cash_before
    assert manager._peak_equity == peak_before
    assert manager.get_market_price(signal.symbol_id) == price_before
    assert len(manager.open_positions()) == 0
    assert orch.registry.size == 0
    assert orch._pending_fill_artifacts == {}
    outcomes = {
        e.payload.get("transaction_outcome")
        for e in _isolated_state.event_store.list_events()
    }
    assert "committed" not in outcomes


def test_terminal_only_aborted_wal_hides_entity_rows(tmp_path: Path) -> None:
    order, fill, pos, pnl, journal = _txn_bundle(
        "terminal-only", position_id="pos-terminal-only", fill_id="fill-terminal-only"
    )
    rows = {
        "orders.jsonl": order,
        "fills.jsonl": fill,
        "positions.jsonl": pos,
        "pnl.jsonl": pnl,
        "journal.jsonl": journal,
    }
    for filename, model in rows.items():
        (tmp_path / filename).write_text(model.model_dump_json() + "\n", encoding="utf-8")
    wal_entry = {
        "transaction_id": "txn-terminal-only",
        "status": "aborted",
        "records": {
            "orders": [order.request_id],
            "fills": [fill.fill_id],
            "positions": [pos.position_id],
            "pnl": [pnl.fill_id],
            "journals": [journal.journal_id],
        },
        "record_identity": {
            "orders": [order.request_id],
            "fills": [fill.fill_id],
            "positions": [[pos.position_id, pos.fill_id]],
            "pnl": [pnl.fill_id],
            "journals": [journal.journal_id],
        },
    }
    (tmp_path / "transactions.jsonl").write_text(
        json.dumps(wal_entry) + "\n", encoding="utf-8"
    )
    loaded = _plain_store(tmp_path)
    assert loaded.list_orders() == ()
    assert loaded.list_fills() == ()
    assert loaded.list_positions() == ()
    assert loaded.list_pnl_entries() == ()
    assert loaded.list_journal_entries() == ()


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_reconcile_pending_transactions_syncs_missing_store_outcomes(
    tmp_path: Path, adapter: str, _isolated_state: Any
) -> None:
    class _DropReconcileOutcomesStore(FilePaperTradingStore):
        def reconcile_unresolved_transactions(self):
            super().reconcile_unresolved_transactions()
            return {}

    store = _PermanentUnknownAfterCommitStore(
        base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT"
    )
    orch = _orchestrator()
    result = _run_adapter(adapter, store=store, orchestrator=orch)
    _assert_blocked(result, adapter)
    txn_ids = orch.pending_unknown_transaction_ids()
    assert len(txn_ids) == 1
    txn_id = txn_ids[0]

    fresh = _DropReconcileOutcomesStore(
        base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT"
    )
    outcomes = orch.reconcile_pending_transactions(fresh)
    assert outcomes == {txn_id: TransactionOutcome.COMMITTED}
    assert fresh.is_quarantined is False
    assert not orch.has_pending_unknown_transactions
    assert len(orch.fill_executor.portfolio_manager.open_positions()) == 1
    events = list(_isolated_state.event_store.list_events())
    committed = [
        e for e in events if e.payload.get("transaction_outcome") == "committed"
    ]
    assert len(committed) == 2
    assert all(e.payload.get("transaction_id") == txn_id for e in committed)


def test_reconcile_pending_fill_validates_entry_before_removing(
    _isolated_state: Any,
) -> None:
    orch = _orchestrator()
    assert orch.reconcile_pending_fill("txn-missing", TransactionOutcome.COMMITTED) is False
    orch._pending_unknown["txn-malformed"] = {
        "signal": "not-a-signal",
        "result": None,
        "reason": "bad entry",
        "old_cash": "bad",
        "old_peak": 1.0,
        "had_price": True,
        "old_price": None,
        "had_meta": False,
        "old_meta": None,
    }
    assert (
        orch.reconcile_pending_fill("txn-malformed", TransactionOutcome.COMMITTED) is False
    )
    assert "txn-malformed" in orch._pending_unknown
    assert (
        orch.reconcile_pending_fill("txn-malformed", TransactionOutcome.NOT_COMMITTED)
        is False
    )
    assert "txn-malformed" in orch._pending_unknown
    assert list(_isolated_state.event_store.list_events()) == []


def test_reconcile_no_wal_fallback_requires_exact_position_fill_pair(
    tmp_path: Path,
) -> None:
    # Legacy rows without WAL: same position_id but a different fill_id must not match.
    store = _plain_store(tmp_path / "mismatch")
    order, fill, _, pnl, _ = _txn_bundle(
        "exact-mismatch", position_id="pos-shared", fill_id="fill-exact"
    )
    store.record_order(order)
    store.record_fill(fill)
    store.record_position(_position("pos-shared", "fill-other"))
    store.record_pnl(pnl)
    outcome = store.reconcile_transaction_outcome(
        order_request_id=order.request_id,
        fill_id=fill.fill_id,
        position_id="pos-shared",
        pnl_fill_id=pnl.fill_id,
        transaction_id=None,
    )
    assert outcome == TransactionOutcome.NOT_COMMITTED

    # Exact (position_id, fill_id) pair matches in the no-WAL fallback.
    exact_store = _plain_store(tmp_path / "exact")
    order2, fill2, pos2, pnl2, _ = _txn_bundle(
        "exact-match", position_id="pos-exact", fill_id="fill-exact-2"
    )
    exact_store.record_order(order2)
    exact_store.record_fill(fill2)
    exact_store.record_position(pos2)
    exact_store.record_pnl(pnl2)
    outcome2 = exact_store.reconcile_transaction_outcome(
        order_request_id=order2.request_id,
        fill_id=fill2.fill_id,
        position_id=pos2.position_id,
        pnl_fill_id=pnl2.fill_id,
        transaction_id=None,
    )
    assert outcome2 == TransactionOutcome.COMMITTED


def test_reconcile_candidate_matching_requires_exact_position_fill_pair(
    tmp_path: Path,
) -> None:
    store = _plain_store(tmp_path)
    order, fill, _, pnl, _ = _txn_bundle(
        "candidate", position_id="pos-shared", fill_id="fill-tx"
    )
    position_with_other_fill = _position("pos-shared", "fill-other")
    store.record_transaction(
        order=order,
        fill=fill,
        position=position_with_other_fill,
        pnl=pnl,
        transaction_id="txn-candidate",
    )
    outcome = store.reconcile_transaction_outcome(
        order_request_id=order.request_id,
        fill_id=fill.fill_id,
        position_id="pos-shared",
        pnl_fill_id=pnl.fill_id,
        transaction_id=None,
    )
    assert outcome == TransactionOutcome.NOT_COMMITTED


def test_record_transaction_deduplicates_identical_bundle_and_rejects_conflict(
    tmp_path: Path,
) -> None:
    store = _plain_store(tmp_path)
    order, fill, pos, pnl, journal = _txn_bundle(
        "dup", position_id="pos-dup", fill_id="fill-dup"
    )
    first = store.record_transaction(
        order=order,
        fill=fill,
        position=pos,
        pnl=pnl,
        journal_entries=(journal,),
        transaction_id="txn-dup-1",
    )
    second = store.record_transaction(
        order=order,
        fill=fill,
        position=pos,
        pnl=pnl,
        journal_entries=(journal,),
        transaction_id="txn-dup-2",
    )
    assert first == second
    assert len(store.list_positions()) == 1
    assert len(store.list_pnl_entries()) == 1
    position_lines = [
        line
        for line in (tmp_path / "positions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(position_lines) == 1
    conflicting = pos.model_copy(
        update={"status": PositionStatus.CLOSED, "closed_at": utc_now()}
    )
    with pytest.raises(PaperRecordImmutableError):
        store.record_transaction(
            order=order,
            fill=fill,
            position=conflicting,
            pnl=pnl,
            journal_entries=(journal,),
        )
    assert len(store.list_positions()) == 1
