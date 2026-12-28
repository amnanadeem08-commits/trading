"""Tests for storage integrity fail-closed behavior (TASK-PAPER-018).

Verifies that detected, unreconciled storage corruption (orphaned orders, orphaned fills,
incomplete fills, missing PnL, corrupted records, cross-market records) blocks new
paper-trading transactions rather than silently appending additional records.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from models.decision import DecisionSource, DecisionState
from paper_trading.contracts.fill import SimulatedFill
from paper_trading.contracts.journal import PaperJournalEntry, PaperJournalTradeState
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.contracts.paper_request import PaperSessionStatus
from paper_trading.exceptions import PaperIntegrityError
from paper_trading.storage.file_store import FilePaperTradingStore


def _make_valid_bundle(
    session_id: str,
    signal_id: str,
    request_id: str,
    fill_id: str,
    position_id: str,
    symbol: str = "BTC/USDT",
    market: str = "crypto",
    quote_currency: str = "USDT",
    price: float = 50_000.0,
    quantity: float = 1.0,
    side: PaperOrderSide = PaperOrderSide.BUY,
) -> tuple[PaperOrderRequest, SimulatedFill, PositionLedgerEntry, PnLLedgerEntry, PaperJournalEntry]:
    now = datetime.now(UTC)
    notional = price * quantity
    commission = notional * 0.001

    order = PaperOrderRequest(
        request_id=request_id,
        session_id=session_id,
        signal_id=signal_id,
        symbol_id=symbol,
        market_id=market,
        quote_currency=quote_currency,
        side=side,
        decision=DecisionState.BUY if side == PaperOrderSide.BUY else DecisionState.SELL,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.85,
        reference_price=price,
        quantity=quantity,
        invalidation_condition="Price drop below SL",
        risk_exposure_impact="Low",
        prompt_version="1.0",
        feature_snapshot_version="1.0",
    )

    fill = SimulatedFill(
        fill_id=fill_id,
        trade_id=f"trade_{fill_id}",
        session_id=session_id,
        request_id=request_id,
        signal_id=signal_id,
        symbol_id=symbol,
        market_id=market,
        quote_currency=quote_currency,
        side=side,
        quantity=quantity,
        reference_price=price,
        fill_price=price,
        slippage=0.0,
        commission=commission,
        spread=0.0,
        notional=notional,
        filled_at=now,
    )

    pos = PositionLedgerEntry(
        position_id=position_id,
        symbol=symbol,
        market=market,
        currency=quote_currency,
        side=side,
        quantity=quantity,
        entry_price=price,
        fill_price=price,
        status=PositionStatus.OPEN,
        opened_at=now,
        closed_at=None,
        fill_id=fill_id,
        trade_id=fill.trade_id,
    )

    pnl = PnLLedgerEntry(
        trade_id=fill.trade_id,
        position_id=position_id,
        symbol=symbol,
        market=market,
        currency=quote_currency,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=commission,
        slippage=0.0,
        running_equity=100_000.0,
        drawdown=0.0,
        timestamp=now,
        fill_id=fill_id,
    )

    journal = PaperJournalEntry(
        journal_id=f"jour_{fill_id}",
        session_id=session_id,
        signal_id=signal_id,
        fill_id=fill_id,
        position_id=position_id,
        trade_id=fill.trade_id,
        symbol_id=symbol,
        market_id=market,
        currency=quote_currency,
        timeframe="1h",
        direction=DecisionState.BUY if side == PaperOrderSide.BUY else DecisionState.SELL,
        side=side,
        trade_state=PaperJournalTradeState.OPEN,
        lifecycle_status="filled",
        session_status=PaperSessionStatus.FILLED,
        risk_decision=DecisionState.BUY,
        recorded_at=now,
    )

    return order, fill, pos, pnl, journal


def _count_lines(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


# =============================================================================
# 1. Clean Store Tests
# =============================================================================


def test_clean_store_accepts_valid_transaction(tmp_path: Path) -> None:
    """A clean store accepts a valid transaction in both transaction() and direct modes."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    order1, fill1, pos1, pnl1, j1 = _make_valid_bundle(
        "sess_1", "sig_1", "req_1", "fill_1", "pos_1"
    )

    # 1. Inside transaction context
    with store.transaction():
        store.record_transaction(order1, fill1, pos1, pnl1, (j1,))

    assert store.verify_integrity().is_clean is True
    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1

    # 2. Direct record_transaction
    order2, fill2, pos2, pnl2, j2 = _make_valid_bundle(
        "sess_2", "sig_2", "req_2", "fill_2", "pos_2"
    )
    store.record_transaction(order2, fill2, pos2, pnl2, (j2,))

    assert store.verify_integrity().is_clean is True
    assert len(store.list_orders()) == 2
    assert len(store.list_fills()) == 2


# =============================================================================
# 2. Orphaned Order Tests
# =============================================================================


def test_orphaned_order_blocks_new_transaction(tmp_path: Path) -> None:
    """An orphaned order on disk must block new transactions from being opened or recorded."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    # Inject orphaned order directly into orders.jsonl
    order_orphan, _, _, _, _ = _make_valid_bundle(
        "sess_orphan", "sig_orphan", "req_orphan", "fill_orphan", "pos_orphan"
    )
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write(order_orphan.model_dump_json() + "\n")

    # Verification report detects orphaned order
    store.reload()
    report = store.verify_integrity()
    assert report.is_clean is False
    assert "req_orphan" in report.orphaned_orders

    # Attempting transaction() context must fail closed
    with pytest.raises(PaperIntegrityError) as exc_info:
        with store.transaction():
            pass
    assert "orphaned order" in str(exc_info.value)
    assert "req_orphan" in exc_info.value.details.get("orphaned_orders", ())

    # Attempting direct record_transaction must fail closed
    order_new, fill_new, pos_new, pnl_new, j_new = _make_valid_bundle(
        "sess_new", "sig_new", "req_new", "fill_new", "pos_new"
    )
    with pytest.raises(PaperIntegrityError):
        store.record_transaction(order_new, fill_new, pos_new, pnl_new, (j_new,))

    # Confirm zero new records written
    assert _count_lines(store.orders_path) == 1
    assert not store.fills_path.exists() or _count_lines(store.fills_path) == 0


# =============================================================================
# 3. Orphaned Fill Tests
# =============================================================================


def test_orphaned_fill_blocks_new_transaction(tmp_path: Path) -> None:
    """An orphaned fill (fill without matching order) must block new transactions."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    # Inject fill directly into fills.jsonl without an order
    _, fill_orphan, pos_orphan, pnl_orphan, _ = _make_valid_bundle(
        "sess_orphan", "sig_orphan", "req_orphan", "fill_orphan", "pos_orphan"
    )
    with store.fills_path.open("a", encoding="utf-8") as f:
        f.write(fill_orphan.model_dump_json() + "\n")
    with store.positions_path.open("a", encoding="utf-8") as f:
        f.write(pos_orphan.model_dump_json() + "\n")
    with store.pnl_path.open("a", encoding="utf-8") as f:
        f.write(pnl_orphan.model_dump_json() + "\n")

    store.reload()
    report = store.verify_integrity()
    assert report.is_clean is False
    assert "fill_orphan" in report.orphaned_fills

    with pytest.raises(PaperIntegrityError) as exc_info:
        with store.transaction():
            pass
    assert "orphaned fill" in str(exc_info.value)

    # Direct invocation also blocked
    order_new, fill_new, pos_new, pnl_new, j_new = _make_valid_bundle(
        "sess_new", "sig_new", "req_new", "fill_new", "pos_new"
    )
    with pytest.raises(PaperIntegrityError):
        store.record_transaction(order_new, fill_new, pos_new, pnl_new, (j_new,))


# =============================================================================
# 4. Incomplete Fill (Missing Position or PnL) Tests
# =============================================================================


def test_incomplete_fill_missing_position_blocks_new_transaction(tmp_path: Path) -> None:
    """A fill missing a corresponding position entry must block new transactions."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    order, fill, _, pnl, _ = _make_valid_bundle(
        "sess_inc", "sig_inc", "req_inc", "fill_inc", "pos_inc"
    )
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write(order.model_dump_json() + "\n")
    with store.fills_path.open("a", encoding="utf-8") as f:
        f.write(fill.model_dump_json() + "\n")
    with store.pnl_path.open("a", encoding="utf-8") as f:
        f.write(pnl.model_dump_json() + "\n")
    # positions.jsonl is deliberately omitted

    store.reload()
    report = store.verify_integrity()
    assert report.is_clean is False
    assert "fill_inc" in report.incomplete_fills

    with pytest.raises(PaperIntegrityError) as exc_info:
        with store.transaction():
            pass
    assert "incomplete fill" in str(exc_info.value)

    order_new, fill_new, pos_new, pnl_new, j_new = _make_valid_bundle(
        "sess_new", "sig_new", "req_new", "fill_new", "pos_new"
    )
    with pytest.raises(PaperIntegrityError):
        store.record_transaction(order_new, fill_new, pos_new, pnl_new, (j_new,))


def test_missing_pnl_entry_blocks_new_transaction(tmp_path: Path) -> None:
    """A fill missing a corresponding PnL entry must block new transactions."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    order, fill, pos, _, _ = _make_valid_bundle(
        "sess_inc", "sig_inc", "req_inc", "fill_inc", "pos_inc"
    )
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write(order.model_dump_json() + "\n")
    with store.fills_path.open("a", encoding="utf-8") as f:
        f.write(fill.model_dump_json() + "\n")
    with store.positions_path.open("a", encoding="utf-8") as f:
        f.write(pos.model_dump_json() + "\n")
    # pnl.jsonl is deliberately omitted

    store.reload()
    report = store.verify_integrity()
    assert report.is_clean is False
    assert "fill_inc" in report.missing_pnl_entries

    with pytest.raises(PaperIntegrityError) as exc_info:
        with store.transaction():
            pass
    assert "missing PnL entry" in str(exc_info.value)


# =============================================================================
# 5. Malformed or Corrupted Record Tests
# =============================================================================


def test_malformed_or_truncated_record_blocks_transactions(tmp_path: Path) -> None:
    """Malformed or truncated JSON in persistence files must fail closed without mutating files."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    # First write 1 valid transaction
    order1, fill1, pos1, pnl1, j1 = _make_valid_bundle(
        "sess_1", "sig_1", "req_1", "fill_1", "pos_1"
    )
    store.record_transaction(order1, fill1, pos1, pnl1, (j1,))
    assert store.verify_integrity().is_clean is True

    # Inject corrupted/truncated line into orders.jsonl
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write('{"request_id": "corrupt_1", "symbol_id": "BTC/US\n')  # truncated

    store.reload()
    report = store.verify_integrity()
    assert report.is_clean is False
    assert len(report.corrupted_records) == 1
    assert report.corrupted_records[0].line_number == 2

    # Attempting new transaction must fail closed
    with pytest.raises(PaperIntegrityError) as exc_info:
        with store.transaction():
            pass
    assert "corrupted record" in str(exc_info.value)
    details = exc_info.value.details
    assert len(details.get("corrupted_records", [])) == 1

    # Verify original file contents and line count are preserved
    assert _count_lines(store.orders_path) == 2
    assert _count_lines(store.fills_path) == 1
    assert _count_lines(store.positions_path) == 1
    assert _count_lines(store.pnl_path) == 1
    assert _count_lines(store.journal_path) == 1


# =============================================================================
# 6. Sequential-Write Crash Simulation
# =============================================================================


def test_failure_between_sequential_file_writes_detected_on_next_transaction(tmp_path: Path) -> None:
    """Simulate a crash after orders.jsonl append but before fills.jsonl append."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    order, fill, pos, pnl, j = _make_valid_bundle(
        "sess_crash", "sig_crash", "req_crash", "fill_crash", "pos_crash"
    )

    # Simulate sequential crash: write order, then process aborts
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write(order.model_dump_json() + "\n")

    # On restart / new store instance:
    restarted_store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    assert restarted_store.verify_integrity().is_clean is False

    # Next transaction must fail closed
    order_next, fill_next, pos_next, pnl_next, j_next = _make_valid_bundle(
        "sess_next", "sig_next", "req_next", "fill_next", "pos_next"
    )
    with pytest.raises(PaperIntegrityError):
        restarted_store.record_transaction(order_next, fill_next, pos_next, pnl_next, (j_next,))

    # Original files are unchanged
    assert _count_lines(restarted_store.orders_path) == 1
    assert not restarted_store.fills_path.exists() or _count_lines(restarted_store.fills_path) == 0


# =============================================================================
# 7. Rejected Transaction Writes Zero Records
# =============================================================================


def test_rejected_transaction_writes_no_additional_records(tmp_path: Path) -> None:
    """A rejected transaction must write zero records to orders, fills, positions, pnl, or journal."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    # Write 1 valid transaction
    order1, fill1, pos1, pnl1, j1 = _make_valid_bundle(
        "sess_1", "sig_1", "req_1", "fill_1", "pos_1"
    )
    store.record_transaction(order1, fill1, pos1, pnl1, (j1,))

    # Corrupt store by appending invalid line to fills.jsonl
    with store.fills_path.open("a", encoding="utf-8") as f:
        f.write("MALFORMED NON-JSON LINE\n")

    orders_bytes_before = store.orders_path.read_bytes()
    fills_bytes_before = store.fills_path.read_bytes()
    positions_bytes_before = store.positions_path.read_bytes()
    pnl_bytes_before = store.pnl_path.read_bytes()
    journal_bytes_before = store.journal_path.read_bytes()

    order2, fill2, pos2, pnl2, j2 = _make_valid_bundle(
        "sess_2", "sig_2", "req_2", "fill_2", "pos_2"
    )

    # Attempt transaction
    with pytest.raises(PaperIntegrityError):
        store.record_transaction(order2, fill2, pos2, pnl2, (j2,))

    # Assert exact byte equality across all 5 persistence files
    assert store.orders_path.read_bytes() == orders_bytes_before
    assert store.fills_path.read_bytes() == fills_bytes_before
    assert store.positions_path.read_bytes() == positions_bytes_before
    assert store.pnl_path.read_bytes() == pnl_bytes_before
    assert store.journal_path.read_bytes() == journal_bytes_before


# =============================================================================
# 8. Direct Invocation Cannot Bypass Gate
# =============================================================================


def test_direct_invocation_of_record_transaction_cannot_bypass_gate(tmp_path: Path) -> None:
    """Direct record_transaction() calls must reload disk state and fail closed if corrupted."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    # Inject an orphaned order into orders.jsonl out-of-band
    order_orphan, _, _, _, _ = _make_valid_bundle(
        "sess_orp", "sig_orp", "req_orp", "fill_orp", "pos_orp"
    )
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write(order_orphan.model_dump_json() + "\n")

    order_new, fill_new, pos_new, pnl_new, j_new = _make_valid_bundle(
        "sess_new", "sig_new", "req_new", "fill_new", "pos_new"
    )

    # Direct call WITHOUT store.transaction()
    with pytest.raises(PaperIntegrityError) as exc_info:
        store.record_transaction(order_new, fill_new, pos_new, pnl_new, (j_new,))

    assert "orphaned order" in str(exc_info.value)
    assert _count_lines(store.orders_path) == 1  # No new order added


# =============================================================================
# 9. Clean Store Replay and Restart
# =============================================================================


def test_clean_store_continues_to_work_after_reload_and_restart(tmp_path: Path) -> None:
    """A clean store continues to operate cleanly across reloads and process restarts."""
    store1 = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    order1, fill1, pos1, pnl1, j1 = _make_valid_bundle(
        "sess_1", "sig_1", "req_1", "fill_1", "pos_1"
    )
    store1.record_transaction(order1, fill1, pos1, pnl1, (j1,))
    assert store1.verify_integrity().is_clean is True

    # Reload in place
    store1.reload()
    assert store1.verify_integrity().is_clean is True

    # Restart in new instance
    store2 = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    assert store2.verify_integrity().is_clean is True
    assert len(store2.list_orders()) == 1

    order2, fill2, pos2, pnl2, j2 = _make_valid_bundle(
        "sess_2", "sig_2", "req_2", "fill_2", "pos_2"
    )
    store2.record_transaction(order2, fill2, pos2, pnl2, (j2,))
    assert store2.verify_integrity().is_clean is True
    assert len(store2.list_orders()) == 2
    assert len(store2.list_fills()) == 2


# =============================================================================
# 10. Backward Compatibility with Legacy Records
# =============================================================================


def test_legacy_records_remain_compatible_if_complete(tmp_path: Path) -> None:
    """Legacy records without quote_currency or currency fields remain compatible."""
    # Write complete legacy 4-tuple
    now = datetime.now(UTC).isoformat()
    order_dict = {
        "request_id": "req_leg",
        "session_id": "sess_leg",
        "signal_id": "sig_leg",
        "symbol_id": "BTC/USDT",
        "market_id": "crypto",
        "side": "BUY",
        "decision": "BUY",
        "decision_source": "statistical_only",
        "confidence": 0.85,
        "reference_price": 50000.0,
        "quantity": 1.0,
        "invalidation_condition": "SL",
        "risk_exposure_impact": "Low",
        "prompt_version": "1.0",
        "feature_snapshot_version": "1.0",
        "adapter_payload": {},
        "metadata": {},
    }
    fill_dict = {
        "fill_id": "fill_leg",
        "trade_id": "trade_leg",
        "session_id": "sess_leg",
        "request_id": "req_leg",
        "signal_id": "sig_leg",
        "symbol_id": "BTC/USDT",
        "market_id": "crypto",
        "side": "BUY",
        "quantity": 1.0,
        "reference_price": 50000.0,
        "fill_price": 50000.0,
        "slippage": 0.0,
        "commission": 50.0,
        "spread": 0.0,
        "notional": 50000.0,
        "filled_at": now,
        "deterministic": True,
        "llm_used": False,
        "signal_source": "technical_rules",
    }
    pos_dict = {
        "position_id": "pos_leg",
        "symbol": "BTC/USDT",
        "market": "crypto:binance",
        "side": "BUY",
        "quantity": 1.0,
        "entry_price": 50000.0,
        "fill_price": 50000.0,
        "status": "open",
        "opened_at": now,
        "closed_at": None,
        "fill_id": "fill_leg",
        "trade_id": "trade_leg",
    }
    pnl_dict = {
        "trade_id": "trade_leg",
        "position_id": "pos_leg",
        "symbol": "BTC/USDT",
        "market": "crypto:binance",
        "realized_pnl": 0.0,
        "unrealized_pnl": 0.0,
        "commission": 50.0,
        "slippage": 0.0,
        "running_equity": 100_000.0,
        "drawdown": 0.0,
        "timestamp": now,
        "fill_id": "fill_leg",
    }

    (tmp_path / "orders.jsonl").write_text(json.dumps(order_dict) + "\n", encoding="utf-8")
    (tmp_path / "fills.jsonl").write_text(json.dumps(fill_dict) + "\n", encoding="utf-8")
    (tmp_path / "positions.jsonl").write_text(json.dumps(pos_dict) + "\n", encoding="utf-8")
    (tmp_path / "pnl.jsonl").write_text(json.dumps(pnl_dict) + "\n", encoding="utf-8")

    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance")
    assert store.verify_integrity().is_clean is True

    # Recording a new modern transaction on top of legacy records works cleanly
    order2, fill2, pos2, pnl2, j2 = _make_valid_bundle(
        "sess_modern", "sig_modern", "req_modern", "fill_modern", "pos_modern"
    )
    store.record_transaction(order2, fill2, pos2, pnl2, (j2,))
    assert store.verify_integrity().is_clean is True
    assert len(store.list_orders()) == 2


# =============================================================================
# 11. Reentrancy and No Deadlock Tests
# =============================================================================


def test_nested_transaction_and_record_transaction_reentrancy_no_deadlock(tmp_path: Path) -> None:
    """Nested transaction contexts and record_transaction calls do not deadlock or fail."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    order1, fill1, pos1, pnl1, j1 = _make_valid_bundle(
        "sess_1", "sig_1", "req_1", "fill_1", "pos_1"
    )

    # Outer transaction block wrapping inner transaction and record_transaction
    with store.transaction():
        with store.transaction():
            store.record_transaction(order1, fill1, pos1, pnl1, (j1,))

    assert store.verify_integrity().is_clean is True
    assert len(store.list_orders()) == 1

    # Verify lock is completely free so another transaction can be acquired
    order2, fill2, pos2, pnl2, j2 = _make_valid_bundle(
        "sess_2", "sig_2", "req_2", "fill_2", "pos_2"
    )
    with store.transaction():
        store.record_transaction(order2, fill2, pos2, pnl2, (j2,))

    assert len(store.list_orders()) == 2


# =============================================================================
# 12. Scanner Adapter Fail-Closed on Storage Corruption
# =============================================================================


def test_scanner_adapter_fails_closed_safely_on_corrupted_store(tmp_path: Path) -> None:
    """The production scanner paper adapter must fail closed safely on corrupted store."""
    from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results

    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    # Inject corrupted line
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write("CORRUPT_NOT_JSON\n")

    scanner_row = {
        "symbol": "BTC/USDT",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 50_000.0,
        "stop_loss": 48_000.0,
        "predicted_target": 55_000.0,
        "rsi": 45.0,
        "macd": 1.2,
        "timestamp": "2026-10-24T00:00:00Z",
    }

    # Must fail closed: return () without raising unhandled exception or mutating store
    results = auto_paper_trade_scanner_results([scanner_row], enabled=True, store=store)
    assert results == ()
    assert _count_lines(store.orders_path) == 1  # Only the corrupted line exists
    assert not store.fills_path.exists() or _count_lines(store.fills_path) == 0
