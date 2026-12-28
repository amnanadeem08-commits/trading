"""Regression tests for position lifecycle and PnL integrity (TASK-PAPER-010).

Covers:
- open_for_symbol latest entry status checks (in-memory and file-store).
- Prevention of repeated closes on already closed positions.
- Prevention of phantom fills / double-counted PnL on repeated SELL signals.
- Multi-cycle BUY -> SELL -> BUY -> SELL sequence.
- Durable store restart recovery accounting invariants.
- Defensive rejection when apply_close is called on an already CLOSED position.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path  # noqa: TC003

import pytest

from models.common import utc_now
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperOrchestrationError,
    PaperOrderSide,
    PaperPortfolioManager,
    PositionLedger,
    PositionStatus,
    auto_paper_trade_scanner_results,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from paper_trading.contracts.ledger import PositionLedgerEntry


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    yield
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()


def _make_position(
    position_id: str,
    symbol: str,
    status: PositionStatus,
    side: PaperOrderSide = PaperOrderSide.BUY,
    price: float = 50_000.0,
) -> PositionLedgerEntry:
    ts = utc_now()
    return PositionLedgerEntry(
        position_id=position_id,
        symbol=symbol,
        market="crypto:binance",
        side=side,
        quantity=1.0,
        entry_price=price,
        fill_price=price,
        status=status,
        opened_at=ts,
        closed_at=ts if status == PositionStatus.CLOSED else None,
        fill_id=f"fill-{position_id}",
        trade_id=f"trade-{position_id}",
    )


def test_position_ledger_open_for_symbol_latest_record() -> None:
    ledger = PositionLedger()

    # 1. No entries
    assert ledger.open_for_symbol("BTCUSDT") is None

    # 2. Open entry added
    pos1 = _make_position("pos-1", "BTCUSDT", PositionStatus.OPEN)
    ledger.append(pos1)
    assert ledger.open_for_symbol("BTCUSDT") == pos1

    # 3. Closed entry added for same symbol
    pos1_closed = _make_position("pos-1", "BTCUSDT", PositionStatus.CLOSED)
    ledger.append(pos1_closed)
    assert ledger.open_for_symbol("BTCUSDT") is None, "Must return None when latest entry is CLOSED"

    # 4. Another symbol opened
    pos2 = _make_position("pos-2", "ETHUSDT", PositionStatus.OPEN)
    ledger.append(pos2)
    assert ledger.open_for_symbol("BTCUSDT") is None
    assert ledger.open_for_symbol("ETHUSDT") == pos2

    # 5. Genuinely new open entry for first symbol
    pos3 = _make_position("pos-3", "BTCUSDT", PositionStatus.OPEN)
    ledger.append(pos3)
    assert ledger.open_for_symbol("BTCUSDT") == pos3


def test_file_store_open_for_symbol_latest_record(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)

    # 1. No entries
    assert store.open_for_symbol("BTCUSDT") is None

    # 2. Open entry
    pos1 = _make_position("pos-1", "BTCUSDT", PositionStatus.OPEN)
    store.record_position(pos1)
    assert store.open_for_symbol("BTCUSDT") == pos1

    # 3. Closed entry
    pos1_closed = _make_position("pos-1", "BTCUSDT", PositionStatus.CLOSED)
    store.record_position(pos1_closed)
    assert store.open_for_symbol("BTCUSDT") is None, "Must return None when latest entry is CLOSED"

    # 4. New open entry for same symbol
    pos2 = _make_position("pos-2", "BTCUSDT", PositionStatus.OPEN)
    store.record_position(pos2)
    assert store.open_for_symbol("BTCUSDT") == pos2


def test_portfolio_manager_apply_close_defensive_guard() -> None:
    config = FillConfig()
    mgr = PaperPortfolioManager(config=config)
    closed_pos = _make_position("pos-already-closed", "BTCUSDT", PositionStatus.CLOSED)

    with pytest.raises(PaperOrchestrationError, match="Cannot close position"):
        mgr.apply_close(
            closed_pos,
            trade_id="trade-1",
            fill_id="fill-1",
            fill_price=55_000.0,
            commission=10.0,
            slippage=20.0,
            timestamp=utc_now(),
        )


def test_buy_sell_sell_regression_prevents_duplicate_close(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)

    # Step 1: BUY
    sig_buy = {
        "symbol": "BTCUSDT",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 50_000.0,
        "timestamp": datetime(2026, 10, 24, 0, 0, tzinfo=UTC),
        "market": "crypto:binance",
    }
    buy_res = auto_paper_trade_scanner_results([sig_buy], enabled=True, store=store, quantity=1.0)
    assert len(buy_res) == 1
    assert buy_res[0].position_entry.status == PositionStatus.OPEN
    assert store.open_for_symbol("BTCUSDT") is not None

    # Step 2: SELL (closes position)
    sig_sell1 = {
        "symbol": "BTCUSDT",
        "signal": "SELL",
        "confidence": "high",
        "current_price": 55_000.0,
        "timestamp": datetime(2026, 10, 24, 1, 0, tzinfo=UTC),
        "market": "crypto:binance",
    }
    sell_res1 = auto_paper_trade_scanner_results(
        [sig_sell1], enabled=True, store=store, quantity=1.0
    )
    assert len(sell_res1) == 1
    assert sell_res1[0].position_entry.status == PositionStatus.CLOSED
    assert store.open_for_symbol("BTCUSDT") is None

    pnl_first = sell_res1[0].pnl_entry.realized_pnl
    assert pnl_first > 4000.0
    orders_after_first_sell = len(store.list_orders())
    fills_after_first_sell = len(store.list_fills())
    positions_after_first_sell = len(store.list_positions())

    # Step 3: Repeated SELL (no open position exists)
    sig_sell2 = {
        "symbol": "BTCUSDT",
        "signal": "SELL",
        "confidence": "high",
        "current_price": 60_000.0,
        "timestamp": datetime(2026, 10, 24, 2, 0, tzinfo=UTC),
        "market": "crypto:binance",
    }
    sell_res2 = auto_paper_trade_scanner_results(
        [sig_sell2], enabled=True, store=store, quantity=1.0
    )
    # Must skip without executing or mutating positions
    assert sell_res2 == ()
    assert store.open_for_symbol("BTCUSDT") is None
    assert len(store.list_orders()) == orders_after_first_sell
    assert len(store.list_fills()) == fills_after_first_sell
    assert len(store.list_positions()) == positions_after_first_sell
    assert store.latest_pnl().realized_pnl == pnl_first, "Realized PnL must not be double counted"


def test_multi_cycle_buy_sell_buy_sell(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)

    # Cycle 1: Buy @ 100, Sell @ 110
    row_b1 = {
        "symbol": "SOLUSDT",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 100.0,
        "timestamp": datetime(2026, 10, 24, 0, 0, tzinfo=UTC),
        "market": "crypto:binance",
    }
    row_s1 = {
        "symbol": "SOLUSDT",
        "signal": "SELL",
        "confidence": "high",
        "current_price": 110.0,
        "timestamp": datetime(2026, 10, 24, 1, 0, tzinfo=UTC),
        "market": "crypto:binance",
    }
    res_b1 = auto_paper_trade_scanner_results([row_b1], enabled=True, store=store, quantity=10.0)
    assert len(res_b1) == 1
    assert store.open_for_symbol("SOLUSDT") is not None

    res_s1 = auto_paper_trade_scanner_results([row_s1], enabled=True, store=store, quantity=10.0)
    assert len(res_s1) == 1
    assert res_s1[0].position_entry.status == PositionStatus.CLOSED
    assert store.open_for_symbol("SOLUSDT") is None
    pnl_c1 = res_s1[0].pnl_entry.realized_pnl
    assert pnl_c1 > 0.0

    # Cycle 2: Buy @ 105, Sell @ 115
    row_b2 = {
        "symbol": "SOLUSDT",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 105.0,
        "timestamp": datetime(2026, 10, 24, 2, 0, tzinfo=UTC),
        "market": "crypto:binance",
    }
    row_s2 = {
        "symbol": "SOLUSDT",
        "signal": "SELL",
        "confidence": "high",
        "current_price": 115.0,
        "timestamp": datetime(2026, 10, 24, 3, 0, tzinfo=UTC),
        "market": "crypto:binance",
    }
    res_b2 = auto_paper_trade_scanner_results([row_b2], enabled=True, store=store, quantity=10.0)
    assert len(res_b2) == 1
    assert store.open_for_symbol("SOLUSDT") is not None

    res_s2 = auto_paper_trade_scanner_results([row_s2], enabled=True, store=store, quantity=10.0)
    assert len(res_s2) == 1
    assert res_s2[0].position_entry.status == PositionStatus.CLOSED
    assert store.open_for_symbol("SOLUSDT") is None
    pnl_c2 = res_s2[0].pnl_entry.realized_pnl
    assert pnl_c2 > 0.0

    # Restart recovery verification
    store_reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert store_reloaded.open_for_symbol("SOLUSDT") is None
    assert len(store_reloaded.list_orders()) == 4
    assert len(store_reloaded.list_fills()) == 4
    assert len(store_reloaded.list_positions()) == 4
    assert len(store_reloaded.open_positions()) == 0

    portfolio = store_reloaded.compute_portfolio_state(FillConfig(initial_cash=100_000.0))
    assert len(portfolio.closed_positions) == 2
    assert len(portfolio.open_positions) == 0
    assert portfolio.cash > 100_000.0
