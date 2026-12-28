"""Tests for FilePaperTradingStore durable persistence and replay recovery."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from models.common import utc_now
from models.decision import DecisionSource, DecisionState
from paper_trading.contracts.fill import FillConfig, SimulatedFill
from paper_trading.contracts.journal import PaperJournalEntry, PaperJournalTradeState
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.contracts.paper_request import PaperSessionStatus
from paper_trading.exceptions import PaperRecordImmutableError, PaperStorageError
from paper_trading.storage.file_store import (
    FilePaperTradingStore,
    StorageProcessLock,
)


def _sample_order(request_id: str = "req-1", symbol: str = "BTCUSDT") -> PaperOrderRequest:
    return PaperOrderRequest(
        request_id=request_id,
        session_id=f"sess-{request_id}",
        signal_id=f"sig-{request_id}",
        symbol_id=symbol,
        market_id="crypto:binance",
        side=PaperOrderSide.BUY,
        decision=DecisionState.BUY,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.75,
        reference_price=50_000.0,
        quantity=1.0,
        invalidation_condition="Break below 48000",
        risk_exposure_impact="1.0% portfolio",
        prompt_version="1.0.0",
        feature_snapshot_version="1.0.0",
    )


def _sample_fill(
    fill_id: str = "fill-1", request_id: str = "req-1", symbol: str = "BTCUSDT"
) -> SimulatedFill:
    return SimulatedFill(
        fill_id=fill_id,
        trade_id=f"trade-{fill_id}",
        session_id=f"sess-{request_id}",
        request_id=request_id,
        signal_id=f"sig-{request_id}",
        symbol_id=symbol,
        market_id="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        reference_price=50_000.0,
        fill_price=50_050.0,
        slippage=25.0,
        commission=10.0,
        spread=15.0,
        notional=50_050.0,
        filled_at=utc_now(),
    )


def _sample_journal(journal_id: str = "j-1", request_id: str = "req-1") -> PaperJournalEntry:
    ts = utc_now()
    return PaperJournalEntry(
        journal_id=journal_id,
        session_id=f"sess-{request_id}",
        signal_id=f"sig-{request_id}",
        symbol_id="BTCUSDT",
        market_id="crypto:binance",
        timeframe="1h",
        direction=DecisionState.BUY,
        side=PaperOrderSide.BUY,
        trade_state=PaperJournalTradeState.OPEN,
        lifecycle_status="filled",
        session_status=PaperSessionStatus.FILLED,
        risk_decision=DecisionState.BUY,
        risk_gate_passed=True,
        risk_gate_reasons=(),
        recorded_at=ts,
        filled_at=ts,
        closed_at=None,
        entry_price=50_000.0,
        exit_price=None,
        fill_price=50_050.0,
        stop_price=48_000.0,
        target_price=55_000.0,
        commission=10.0,
        slippage=25.0,
        fees=50.0,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
    )


def test_file_store_initialization_and_properties(tmp_path: Path) -> None:
    store_dir = tmp_path / "paper_store"
    store = FilePaperTradingStore(base_dir=store_dir)
    assert store_dir.exists()
    assert store.base_dir == store_dir
    assert store.orders_path == store_dir / "orders.jsonl"
    assert store.fills_path == store_dir / "fills.jsonl"
    assert store.positions_path == store_dir / "positions.jsonl"
    assert store.pnl_path == store_dir / "pnl.jsonl"
    assert store.journal_path == store_dir / "journal.jsonl"
    assert len(store.list_orders()) == 0
    assert len(store.list_fills()) == 0


def test_file_store_record_order_idempotent(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    order = _sample_order("req-100")

    recorded1 = store.record_order(order)
    recorded2 = store.record_order(order)

    assert recorded1 == order
    assert recorded2 == order
    assert len(store.list_orders()) == 1
    assert store.has_order_for_signal("sig-req-100")
    assert store.has_order_for_session("sess-req-100")
    assert store.get_order("req-100") == order


def test_file_store_record_order_immutability(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    order1 = _sample_order("req-immutable")
    store.record_order(order1)

    order2 = order1.model_copy(update={"reference_price": 55_000.0})
    with pytest.raises(PaperRecordImmutableError):
        store.record_order(order2)


def test_file_store_fills_positions_and_pnl(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    ts = utc_now()

    fill = _sample_fill("fill-1", "req-1")
    store.record_fill(fill)
    assert store.get_fill("fill-1") == fill
    assert len(store.list_fills()) == 1

    # Idempotent fill recording
    store.record_fill(fill)
    assert len(store.list_fills()) == 1

    # Immutability
    bad_fill = fill.model_copy(update={"fill_price": 99_999.0})
    with pytest.raises(PaperRecordImmutableError):
        store.record_fill(bad_fill)

    pos = PositionLedgerEntry(
        position_id="pos-1",
        symbol="BTCUSDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50_000.0,
        fill_price=50_050.0,
        status=PositionStatus.OPEN,
        opened_at=ts,
        closed_at=None,
        fill_id="fill-1",
        trade_id="trade-fill-1",
    )
    store.record_position(pos)
    assert len(store.list_positions()) == 1
    assert store.open_for_symbol("BTCUSDT") == pos
    assert len(store.open_positions()) == 1

    pnl = PnLLedgerEntry(
        trade_id="trade-fill-1",
        position_id="pos-1",
        symbol="BTCUSDT",
        market="crypto:binance",
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=10.0,
        slippage=25.0,
        running_equity=99_990.0,
        drawdown=10.0,
        timestamp=ts,
        fill_id="fill-1",
    )
    store.record_pnl(pnl)
    assert len(store.list_pnl_entries()) == 1
    assert store.latest_pnl() == pnl


def test_file_store_journal_entries(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    journal = _sample_journal("j-1", "req-1")
    store.record_journal_entry(journal)
    assert store.get_journal_entry("j-1") == journal
    assert len(store.list_journal_entries()) == 1

    # Idempotent re-record
    store.record_journal_entry(journal)
    assert len(store.list_journal_entries()) == 1

    # Immutability
    bad_j = journal.model_copy(update={"timeframe": "4h"})
    with pytest.raises(PaperRecordImmutableError):
        store.record_journal_entry(bad_j)


def test_file_store_replay_restoration(tmp_path: Path) -> None:
    store_dir = tmp_path / "replay_test"
    ts = utc_now()

    # Step 1: Write state in first process instance
    store1 = FilePaperTradingStore(base_dir=store_dir)
    order = _sample_order("req-replay-1")
    fill = _sample_fill("fill-replay-1", "req-replay-1")
    pos_open = PositionLedgerEntry(
        position_id="pos-replay-1",
        symbol="BTCUSDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50_000.0,
        fill_price=50_050.0,
        status=PositionStatus.OPEN,
        opened_at=ts,
        closed_at=None,
        fill_id="fill-replay-1",
        trade_id="trade-fill-replay-1",
    )
    pos_closed = PositionLedgerEntry(
        position_id="pos-replay-1",
        symbol="BTCUSDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50_000.0,
        fill_price=55_000.0,
        status=PositionStatus.CLOSED,
        opened_at=ts,
        closed_at=ts,
        fill_id="fill-replay-2",
        trade_id="trade-fill-replay-2",
    )
    pnl = PnLLedgerEntry(
        trade_id="trade-fill-replay-1",
        position_id="pos-replay-1",
        symbol="BTCUSDT",
        market="crypto:binance",
        realized_pnl=4_950.0,
        unrealized_pnl=0.0,
        commission=20.0,
        slippage=25.0,
        running_equity=104_930.0,
        drawdown=0.0,
        timestamp=ts,
        fill_id="fill-replay-1",
    )
    journal = _sample_journal("j-replay-1", "req-replay-1")
    store1.record_order(order)
    store1.record_fill(fill)
    store1.record_position(pos_open)
    store1.record_position(pos_closed)
    store1.record_pnl(pnl)
    store1.record_journal_entry(journal)

    # Step 2: New store instance simulating process restart
    store2 = FilePaperTradingStore(base_dir=store_dir)
    assert len(store2.list_orders()) == 1
    assert store2.get_order("req-replay-1") == order
    assert len(store2.list_fills()) == 1
    assert store2.get_fill("fill-replay-1") == fill
    assert len(store2.list_positions()) == 2
    assert len(store2.list_pnl_entries()) == 1
    assert len(store2.list_journal_entries()) == 1
    assert store2.get_journal_entry("j-replay-1") == journal

    # Verify portfolio state computed from replayed transactions
    portfolio = store2.compute_portfolio_state(FillConfig(initial_cash=100_000.0))
    assert portfolio.cash > 100_000.0
    assert len(portfolio.closed_positions) == 1
    assert len(portfolio.open_positions) == 0


def test_file_store_corrupted_lines_across_all_files(tmp_path: Path) -> None:
    store_dir = tmp_path / "corrupt_all_test"
    store_dir.mkdir(parents=True)

    # Write corrupt lines into orders, fills, positions, pnl, journal
    (store_dir / "orders.jsonl").write_text("{bad order json}\n", encoding="utf-8")
    (store_dir / "fills.jsonl").write_text("{bad fill json}\n", encoding="utf-8")
    (store_dir / "positions.jsonl").write_text("{bad position json}\n", encoding="utf-8")
    (store_dir / "pnl.jsonl").write_text("{bad pnl json}\n", encoding="utf-8")
    (store_dir / "journal.jsonl").write_text("{bad journal json}\n", encoding="utf-8")

    store = FilePaperTradingStore(base_dir=store_dir)
    assert len(store.corrupted_records) == 5
    filenames = {c.file_path.name for c in store.corrupted_records}
    assert filenames == {
        "orders.jsonl",
        "fills.jsonl",
        "positions.jsonl",
        "pnl.jsonl",
        "journal.jsonl",
    }


def test_file_store_storage_errors_and_capacity(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path, max_records=1)
    order1 = _sample_order("req-cap-1")
    store.record_order(order1)

    order2 = _sample_order("req-cap-2")
    with pytest.raises(PaperStorageError, match="Store capacity exceeded"):
        store.record_order(order2)

    # Test file write OSError handling
    fill = _sample_fill("fill-err", "req-err")
    orig_open = Path.open

    def mock_open(self, *args, **kwargs):
        if "fills.jsonl" in str(self):
            raise OSError("Disk full simulated")
        return orig_open(self, *args, **kwargs)

    with (
        patch.object(Path, "open", mock_open),
        pytest.raises(PaperStorageError, match="Failed to append"),
    ):
        store.record_fill(fill)


def test_storage_process_lock_context_manager(tmp_path: Path) -> None:
    lock_file = tmp_path / ".test.lock"
    lock = StorageProcessLock(lock_file)
    with lock:
        assert lock._file is not None
    assert lock._file is None
