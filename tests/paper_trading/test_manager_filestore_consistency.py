"""Fault-injection tests for PaperPortfolioManager/FilePaperTradingStore consistency."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from config.settings import get_settings
from models.common import utc_now
from models.decision import DecisionState
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.contracts.fill import FillConfig
from paper_trading.exceptions import PaperStorageError
from paper_trading.fill.executor import SimulatedFillExecutor
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.storage.file_store import FilePaperTradingStore
from tests.winning_trader.test_wtse_paper_trading import _make_wtse_decision
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeStatus,
    auto_paper_trade_wtse_decision,
)

if TYPE_CHECKING:
    from pathlib import Path


def _store(tmp_path: Path) -> FilePaperTradingStore:
    return FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")


class FailingStore(FilePaperTradingStore):
    def record_transaction(self, *args, **kwargs):
        raise PaperStorageError("boom")


def _failing_store(tmp_path: Path) -> FilePaperTradingStore:
    return FailingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")


def _orchestrator() -> PaperTradingOrchestrator:
    return PaperTradingOrchestrator(
        settings=get_settings(),
        fill_executor=SimulatedFillExecutor(config=FillConfig(initial_cash=100_000.0)),
    )


def test_open_store_failure_rolls_back_live_manager_state(tmp_path: Path) -> None:
    orchestrator = _orchestrator()
    manager = orchestrator.fill_executor.portfolio_manager

    rows = [
        {
            "symbol": "BTCUSDT",
            "market": "crypto:binance",
            "signal": "buy",
            "price": 50_000.0,
            "confidence": 0.9,
            "timestamp": utc_now(),
        }
    ]

    before_cash = manager.cash
    before_positions = len(manager.position_ledger.entries())
    before_pnl = len(manager.pnl_ledger.entries())

    result = auto_paper_trade_scanner_results(
        rows,
        default_market_id="crypto:binance",
        store=_failing_store(tmp_path),
        orchestrator=orchestrator,
        enabled=True,
    )

    assert result == ()
    assert manager.cash == before_cash
    assert len(manager.position_ledger.entries()) == before_positions
    assert len(manager.pnl_ledger.entries()) == before_pnl
    assert manager.get_market_price("BTCUSDT")[0] == 50_000.0

    reloaded = _store(tmp_path)
    assert reloaded.list_positions() == ()
    assert reloaded.list_orders() == ()
    assert reloaded.list_fills() == ()
    assert reloaded.list_pnl_entries() == ()
    assert reloaded.verify_integrity().is_clean


def test_close_store_failure_rolls_back_live_manager_state(tmp_path: Path) -> None:
    store = _store(tmp_path)
    orchestrator = _orchestrator()
    manager = orchestrator.fill_executor.portfolio_manager

    buy_rows = [
        {
            "symbol": "ETHUSDT",
            "market": "crypto:binance",
            "signal": "buy",
            "price": 50_000.0,
            "confidence": 0.9,
            "timestamp": utc_now(),
        }
    ]
    assert auto_paper_trade_scanner_results(
        buy_rows,
        default_market_id="crypto:binance",
        store=store,
        orchestrator=orchestrator,
        enabled=True,
    )

    before_cash = manager.cash
    before_open = len(manager.open_positions())
    before_closed = len(manager.closed_positions())
    before_positions = len(manager.position_ledger.entries())
    before_pnl = len(manager.pnl_ledger.entries())

    sell_rows = [
        {
            "symbol": "ETHUSDT",
            "market": "crypto:binance",
            "signal": "sell",
            "price": 51_000.0,
            "confidence": 0.9,
            "timestamp": utc_now(),
        }
    ]

    result = auto_paper_trade_scanner_results(
        sell_rows,
        default_market_id="crypto:binance",
        store=_failing_store(tmp_path),
        orchestrator=orchestrator,
        enabled=True,
    )

    assert result == ()
    assert manager.cash == before_cash
    assert len(manager.open_positions()) == before_open
    assert len(manager.closed_positions()) == before_closed
    assert len(manager.position_ledger.entries()) == before_positions
    assert len(manager.pnl_ledger.entries()) == before_pnl
    assert manager.get_market_price("ETHUSDT")[0] == 51_000.0

    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert reloaded.open_for_symbol("ETHUSDT") is not None
    assert reloaded.verify_integrity().is_clean


def test_wtse_open_store_failure_rolls_back_live_manager_state(tmp_path: Path) -> None:
    orchestrator = _orchestrator()
    manager = orchestrator.fill_executor.portfolio_manager
    before_cash = manager.cash
    decision = _make_wtse_decision(
        decision_id="dec-wtse-fail-open",
        symbol="BTC/USDT",
        entry_reference=50_000.0,
        position_size=0.1,
    )

    result = auto_paper_trade_wtse_decision(
        decision,
        store=_failing_store(tmp_path),
        orchestrator=orchestrator,
        enabled=True,
    )

    assert result.status == WTSEPaperTradeStatus.ERROR
    assert manager.cash == before_cash
    assert manager.position_ledger.entries() == ()
    assert manager.pnl_ledger.entries() == ()

    reloaded = _store(tmp_path)
    assert reloaded.list_orders() == ()
    assert reloaded.list_fills() == ()
    assert reloaded.list_positions() == ()
    assert reloaded.list_pnl_entries() == ()
    assert reloaded.verify_integrity().is_clean


def test_wtse_close_store_failure_rolls_back_live_manager_state(tmp_path: Path) -> None:
    orchestrator = _orchestrator()
    manager = orchestrator.fill_executor.portfolio_manager
    buy = _make_wtse_decision(
        decision_id="dec-wtse-buy",
        symbol="ETH/USDT",
        entry_reference=3_000.0,
        position_size=1.0,
        timestamp=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    opened = auto_paper_trade_wtse_decision(
        buy,
        store=_store(tmp_path),
        orchestrator=orchestrator,
        enabled=True,
    )
    assert opened.status == WTSEPaperTradeStatus.FILLED

    before_cash = manager.cash
    before_positions = len(manager.position_ledger.entries())
    before_pnl = len(manager.pnl_ledger.entries())
    sell = _make_wtse_decision(
        decision_id="dec-wtse-fail-close",
        symbol="ETH/USDT",
        market="crypto:binance",
        decision_state=DecisionState.SELL,
        entry_reference=3_500.0,
        position_size=1.0,
        timestamp=datetime(2026, 6, 1, 14, 0, tzinfo=UTC),
    )

    result = auto_paper_trade_wtse_decision(
        sell,
        store=_failing_store(tmp_path),
        orchestrator=orchestrator,
        enabled=True,
    )

    assert result.status == WTSEPaperTradeStatus.ERROR
    assert manager.cash == before_cash
    assert len(manager.open_positions()) == 1
    assert manager.closed_positions() == ()
    assert len(manager.position_ledger.entries()) == before_positions
    assert len(manager.pnl_ledger.entries()) == before_pnl

    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert reloaded.open_for_symbol("ETH/USDT") is not None
    assert reloaded.verify_integrity().is_clean
