"""Fault-injection tests for FilePaperTradingStore transaction atomicity."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from models.common import utc_now
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.exceptions import (
    PaperStorageError,
    PaperTransactionError,
    TransactionOutcome,
)
from paper_trading.storage.file_store import FilePaperTradingStore
from tests.paper_trading.test_file_store import _sample_fill, _sample_journal, _sample_order


def _sample_position(fill_id: str = "fill-tx", request_id: str = "req-tx") -> PositionLedgerEntry:
    ts = utc_now()
    return PositionLedgerEntry(
        position_id=f"pos-{fill_id}",
        symbol="BTCUSDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50_000.0,
        fill_price=50_050.0,
        status=PositionStatus.OPEN,
        opened_at=ts,
        closed_at=None,
        fill_id=fill_id,
        trade_id=f"trade-{fill_id}",
    )


def _sample_pnl(fill_id: str = "fill-tx", request_id: str = "req-tx") -> PnLLedgerEntry:
    ts = utc_now()
    return PnLLedgerEntry(
        trade_id=f"trade-{fill_id}",
        position_id=f"pos-{fill_id}",
        symbol="BTCUSDT",
        market="crypto:binance",
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=10.0,
        slippage=25.0,
        running_equity=99_990.0,
        drawdown=10.0,
        timestamp=ts,
        fill_id=fill_id,
    )


def _run_transaction(
    store: FilePaperTradingStore,
    fail_name: str | None = None,
    *,
    commit_fail: bool = False,
):
    order = _sample_order("req-tx")
    fill = _sample_fill("fill-tx", "req-tx")
    pos = _sample_position("fill-tx", "req-tx")
    pnl = _sample_pnl("fill-tx", "req-tx")
    journal = _sample_journal("j-tx", "req-tx")

    orig_open = Path.open
    txn_writes = {"count": 0}

    def mock_open(self, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        path_str = str(self)
        if "a" in str(mode):
            if fail_name and fail_name in path_str:
                raise OSError(f"simulated failure at {fail_name}")
            if commit_fail and "transactions.jsonl" in path_str:
                txn_writes["count"] += 1
                if txn_writes["count"] == 2:
                    raise OSError("simulated commit failure")
        return orig_open(self, *args, **kwargs)

    with patch.object(Path, "open", mock_open):
        if fail_name or commit_fail:
            with pytest.raises(PaperStorageError):
                store.record_transaction(
                    order=order,
                    fill=fill,
                    position=pos,
                    pnl=pnl,
                    journal_entries=(journal,),
                )
        else:
            store.record_transaction(
                order=order,
                fill=fill,
                position=pos,
                pnl=pnl,
                journal_entries=(journal,),
            )
    return store


@pytest.mark.parametrize(
    "fail_name", ["orders.jsonl", "fills.jsonl", "positions.jsonl", "pnl.jsonl"]
)
def test_transaction_rolls_back_on_stage_failure(tmp_path: Path, fail_name: str) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    _run_transaction(store, fail_name=fail_name)

    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded.list_orders()) == 0
    assert len(reloaded.list_fills()) == 0
    assert len(reloaded.list_positions()) == 0
    assert len(reloaded.list_pnl_entries()) == 0
    assert len(reloaded.list_journal_entries()) == 0
    assert reloaded.verify_integrity().is_clean


def test_transaction_recovers_when_commit_marker_missing_but_records_present(
    tmp_path: Path,
) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    _run_transaction(store, commit_fail=True)

    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    assert reloaded.verify_integrity().is_clean


def test_stage_failure_error_reports_not_committed_outcome(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    order = _sample_order("req-tx")
    fill = _sample_fill("fill-tx", "req-tx")
    pos = _sample_position("fill-tx", "req-tx")
    pnl = _sample_pnl("fill-tx", "req-tx")
    journal = _sample_journal("j-tx", "req-tx")

    orig_open = Path.open

    def mock_open(self, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if "a" in str(mode) and "positions.jsonl" in str(self):
            raise OSError("simulated stage failure")
        return orig_open(self, *args, **kwargs)

    with (
        patch.object(Path, "open", mock_open),
        pytest.raises(PaperTransactionError) as exc_info,
    ):
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
        )
    assert exc_info.value.outcome == TransactionOutcome.NOT_COMMITTED

    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert reloaded.list_orders() == ()
    assert reloaded.list_fills() == ()
    assert reloaded.list_positions() == ()
    assert reloaded.list_pnl_entries() == ()
    assert reloaded.list_journal_entries() == ()


def test_commit_marker_failure_error_reports_committed_outcome(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    order = _sample_order("req-tx")
    fill = _sample_fill("fill-tx", "req-tx")
    pos = _sample_position("fill-tx", "req-tx")
    pnl = _sample_pnl("fill-tx", "req-tx")
    journal = _sample_journal("j-tx", "req-tx")

    orig_open = Path.open
    txn_writes = {"count": 0}

    def mock_open(self, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if "a" in str(mode) and "transactions.jsonl" in str(self):
            txn_writes["count"] += 1
            if txn_writes["count"] == 2:
                raise OSError("simulated commit marker failure")
        return orig_open(self, *args, **kwargs)

    with (
        patch.object(Path, "open", mock_open),
        pytest.raises(PaperTransactionError) as exc_info,
    ):
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
        )
    assert exc_info.value.outcome == TransactionOutcome.COMMITTED

    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    assert reloaded.verify_integrity().is_clean


def test_reconciliation_failure_reports_unknown_outcome(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    order = _sample_order("req-tx")
    fill = _sample_fill("fill-tx", "req-tx")
    pos = _sample_position("fill-tx", "req-tx")
    pnl = _sample_pnl("fill-tx", "req-tx")
    journal = _sample_journal("j-tx", "req-tx")

    orig_open = Path.open
    txn_writes = {"count": 0}

    def mock_open(self, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if "a" in str(mode) and "transactions.jsonl" in str(self):
            txn_writes["count"] += 1
            if txn_writes["count"] == 2:
                raise OSError("simulated commit marker failure")
        return orig_open(self, *args, **kwargs)

    with (
        store.transaction(),
        patch.object(store, "reload", side_effect=OSError("simulated reload failure")),
        patch.object(Path, "open", mock_open),
        pytest.raises(PaperTransactionError) as exc_info,
    ):
        store.record_transaction(
            order=order,
            fill=fill,
            position=pos,
            pnl=pnl,
            journal_entries=(journal,),
        )
    assert exc_info.value.outcome == TransactionOutcome.UNKNOWN


def test_successful_transaction_persists_all_records(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    _run_transaction(store)

    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    assert reloaded.verify_integrity().is_clean
