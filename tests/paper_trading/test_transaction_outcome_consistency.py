"""Fault-injection tests for transaction outcomes and orchestrator consistency (M3-P3)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import Any
from unittest.mock import patch

import pytest

from config.settings import get_settings
from models.common import utc_now
from models.decision import DecisionState
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.contracts.fill import FillConfig
from paper_trading.exceptions import PaperTransactionError, TransactionOutcome
from paper_trading.fill.executor import SimulatedFillExecutor
from paper_trading.journal import reset_paper_journal_store
from paper_trading.journal.service import set_default_paper_journal_service
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.registry.paper_registry import PaperSessionRegistry, reset_paper_registry
from paper_trading.storage.file_store import FilePaperTradingStore
from tests.winning_trader.test_wtse_paper_trading import _make_wtse_decision
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeStatus,
    auto_paper_trade_wtse_decision,
    auto_paper_trade_wtse_decisions,
)

INITIAL_CASH = 100_000.0


@pytest.fixture(autouse=True)
def _clean_process_state():
    reset_paper_registry()
    reset_paper_journal_store()
    set_default_paper_journal_service(None)
    yield
    reset_paper_registry()
    reset_paper_journal_store()
    set_default_paper_journal_service(None)


def _store(tmp_path: Path) -> FilePaperTradingStore:
    return FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")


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


def _sell_decision(
    decision_id: str = "dec-sell-1", symbol: str = "BTC/USDT", price: float = 51_000.0
):
    return _make_wtse_decision(
        decision_id=decision_id,
        symbol=symbol,
        market="crypto:binance",
        decision_state=DecisionState.SELL,
        entry_reference=price,
        position_size=0.1,
        timestamp=datetime(2026, 6, 1, 14, 0, tzinfo=UTC),
    )


class _FsyncFailProxy:
    """File proxy that fails on fileno(), simulating a commit-marker fsync failure."""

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
        raise OSError("simulated commit confirmation failure")


@contextmanager
def _store_fault(target: str, *, occurrence: int = 1, mode: str = "open"):
    """Inject a failure on the Nth append open of a specific store file."""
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


class _UnknownBeforeWriteStore(FilePaperTradingStore):
    """Raises UNKNOWN without writing; reconciliation must classify NOT_COMMITTED."""

    def record_transaction(self, *args: Any, **kwargs: Any):
        raise PaperTransactionError(
            "simulated unknown outcome before write",
            outcome=TransactionOutcome.UNKNOWN,
        )


class _UnknownAfterCommitStore(FilePaperTradingStore):
    """Commits durably then raises UNKNOWN; reconciliation must classify COMMITTED."""

    def record_transaction(self, *args: Any, **kwargs: Any):
        super().record_transaction(*args, **kwargs)
        raise PaperTransactionError(
            "simulated unknown outcome after commit",
            outcome=TransactionOutcome.UNKNOWN,
        )


def _assert_store_empty(store: FilePaperTradingStore) -> None:
    assert store.list_orders() == ()
    assert store.list_fills() == ()
    assert store.list_positions() == ()
    assert store.list_pnl_entries() == ()
    assert store.list_journal_entries() == ()
    assert store.verify_integrity().is_clean


def _assert_manager_matches_store(manager: Any, tmp_path: Path) -> None:
    reloaded = _store(tmp_path)
    state = reloaded.compute_portfolio_state(FillConfig(initial_cash=INITIAL_CASH))
    assert manager.cash == pytest.approx(state.cash)
    assert {p.position_id for p in manager.open_positions()} == {
        p.position_id for p in state.open_positions
    }
    assert {p.position_id for p in manager.closed_positions()} == {
        p.position_id for p in state.closed_positions
    }
    assert reloaded.verify_integrity().is_clean


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
@pytest.mark.parametrize("fail_mode", ["open", "fsync"])
def test_commit_marker_failure_keeps_committed_state(
    tmp_path: Path, adapter: str, fail_mode: str
) -> None:
    store = _store(tmp_path)
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    row = _buy_row()
    decision = _buy_decision(decision_id=f"dec-commit-{fail_mode}")

    with _store_fault("transactions.jsonl", occurrence=2, mode=fail_mode):
        if adapter == "scanner":
            results = auto_paper_trade_scanner_results(
                [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
            )
            assert len(results) == 1
        else:
            result = auto_paper_trade_wtse_decision(
                decision, store=store, orchestrator=orch, enabled=True
            )
            assert result.status == WTSEPaperTradeStatus.FILLED
            assert result.executed is True

    # Adapter must not roll back manager state that recovery classifies as committed.
    assert len(manager.open_positions()) == 1
    assert orch.registry.size == 1
    assert len(orch._journal.list_entries()) == 1

    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    _assert_manager_matches_store(manager, tmp_path)


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_partial_entity_write_failure_rolls_back_and_retries(
    tmp_path: Path, adapter: str
) -> None:
    store = _store(tmp_path)
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    before_cash = manager.cash
    row = _buy_row()
    decision = _buy_decision(decision_id="dec-partial-retry")

    with _store_fault("positions.jsonl", occurrence=1, mode="open"):
        if adapter == "scanner":
            results = auto_paper_trade_scanner_results(
                [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
            )
            assert results == ()
        else:
            result = auto_paper_trade_wtse_decision(
                decision, store=store, orchestrator=orch, enabled=True
            )
            assert result.status == WTSEPaperTradeStatus.ERROR

    assert manager.cash == pytest.approx(before_cash)
    assert manager.position_ledger.entries() == ()
    assert manager.pnl_ledger.entries() == ()
    assert orch.registry.size == 0
    assert orch._journal.list_entries() == ()
    _assert_store_empty(_store(tmp_path))
    _assert_manager_matches_store(manager, tmp_path)

    # Retry the same transaction with the same orchestrator instance.
    if adapter == "scanner":
        results = auto_paper_trade_scanner_results(
            [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )
        assert len(results) == 1
    else:
        result = auto_paper_trade_wtse_decision(
            decision, store=store, orchestrator=orch, enabled=True
        )
        assert result.status == WTSEPaperTradeStatus.FILLED

    assert len(manager.open_positions()) == 1
    assert orch.registry.size == 1
    assert len(orch._journal.list_entries()) == 1
    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    _assert_manager_matches_store(manager, tmp_path)

    # Legitimate duplicate protection remains intact after the retry.
    if adapter == "scanner":
        again = auto_paper_trade_scanner_results(
            [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )
        assert again == ()
    else:
        again = auto_paper_trade_wtse_decision(
            decision, store=store, orchestrator=orch, enabled=True
        )
        assert again.status == WTSEPaperTradeStatus.SKIPPED_DUPLICATE
    assert orch.registry.size == 1
    assert len(_store(tmp_path).list_orders()) == 1


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_close_commit_marker_failure_keeps_committed_close(
    tmp_path: Path, adapter: str
) -> None:
    store = _store(tmp_path)
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager

    if adapter == "scanner":
        opened = auto_paper_trade_scanner_results(
            [_buy_row()], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )
        assert len(opened) == 1
        with _store_fault("transactions.jsonl", occurrence=2, mode="open"):
            closed = auto_paper_trade_scanner_results(
                [_sell_row()],
                default_market_id="crypto:binance",
                store=store,
                orchestrator=orch,
                enabled=True,
            )
        assert len(closed) == 1
    else:
        buy = _buy_decision(decision_id="dec-open-close-commit")
        sell = _sell_decision(decision_id="dec-close-commit")
        opened = auto_paper_trade_wtse_decision(
            buy, store=store, orchestrator=orch, enabled=True
        )
        assert opened.status == WTSEPaperTradeStatus.FILLED
        with _store_fault("transactions.jsonl", occurrence=2, mode="open"):
            closed = auto_paper_trade_wtse_decision(
                sell, store=store, orchestrator=orch, enabled=True
            )
        assert closed.status == WTSEPaperTradeStatus.FILLED

    assert manager.open_positions() == ()
    assert len(manager.closed_positions()) == 1
    assert orch.registry.size == 2
    assert len(orch._journal.list_entries()) == 2

    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 2
    assert len(reloaded.list_fills()) == 2
    assert len(reloaded.list_positions()) == 2
    assert len(reloaded.list_pnl_entries()) == 2
    assert len(reloaded.list_journal_entries()) == 2
    _assert_manager_matches_store(manager, tmp_path)


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_close_partial_failure_rolls_back_and_preserves_open_session(
    tmp_path: Path, adapter: str
) -> None:
    store = _store(tmp_path)
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    sell_row = _sell_row()
    sell_decision = _sell_decision(decision_id="dec-close-partial")
    symbol = "BTC/USDT" if adapter == "wtse" else "BTCUSDT"

    if adapter == "scanner":
        opened = auto_paper_trade_scanner_results(
            [_buy_row()], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )
        assert len(opened) == 1
        with _store_fault("pnl.jsonl", occurrence=1, mode="open"):
            failed = auto_paper_trade_scanner_results(
                [sell_row],
                default_market_id="crypto:binance",
                store=store,
                orchestrator=orch,
                enabled=True,
            )
        assert failed == ()
    else:
        buy = _buy_decision(decision_id="dec-open-close-partial")
        opened = auto_paper_trade_wtse_decision(
            buy, store=store, orchestrator=orch, enabled=True
        )
        assert opened.status == WTSEPaperTradeStatus.FILLED
        with _store_fault("pnl.jsonl", occurrence=1, mode="open"):
            failed = auto_paper_trade_wtse_decision(
                sell_decision, store=store, orchestrator=orch, enabled=True
            )
        assert failed.status == WTSEPaperTradeStatus.ERROR

    # Failed close rolled back; original open session and journal entry remain.
    assert len(manager.open_positions()) == 1
    assert manager.closed_positions() == ()
    assert orch.registry.size == 1
    assert len(orch._journal.list_entries()) == 1

    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert reloaded.open_for_symbol(symbol) is not None
    _assert_manager_matches_store(manager, tmp_path)

    # Retry the close with the same orchestrator instance.
    if adapter == "scanner":
        retried = auto_paper_trade_scanner_results(
            [sell_row],
            default_market_id="crypto:binance",
            store=store,
            orchestrator=orch,
            enabled=True,
        )
        assert len(retried) == 1
    else:
        retried = auto_paper_trade_wtse_decision(
            sell_decision, store=store, orchestrator=orch, enabled=True
        )
        assert retried.status == WTSEPaperTradeStatus.FILLED

    assert manager.open_positions() == ()
    assert len(manager.closed_positions()) == 1
    assert orch.registry.size == 2
    assert len(orch._journal.list_entries()) == 2
    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 2
    assert len(reloaded.list_fills()) == 2
    assert len(reloaded.list_positions()) == 2
    assert len(reloaded.list_pnl_entries()) == 2
    assert len(reloaded.list_journal_entries()) == 2
    assert reloaded.open_for_symbol(symbol) is None
    _assert_manager_matches_store(manager, tmp_path)


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_one_success_then_one_failure_in_same_batch(tmp_path: Path, adapter: str) -> None:
    store = _store(tmp_path)
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager

    if adapter == "scanner":
        btc_row = _buy_row("BTCUSDT", 50_000.0)
        eth_row = _buy_row("ETHUSDT", 3_000.0)
        with _store_fault("positions.jsonl", occurrence=2, mode="open"):
            results = auto_paper_trade_scanner_results(
                [btc_row, eth_row],
                default_market_id="crypto:binance",
                store=store,
                orchestrator=orch,
                enabled=True,
            )
        assert len(results) == 1
        assert results[0].symbol_id == "BTCUSDT"
    else:
        btc_dec = _buy_decision("dec-batch-btc", "BTC/USDT", 50_000.0)
        eth_dec = _buy_decision("dec-batch-eth", "ETH/USDT", 3_000.0)
        with _store_fault("positions.jsonl", occurrence=2, mode="open"):
            results = auto_paper_trade_wtse_decisions(
                [btc_dec, eth_dec], store=store, orchestrator=orch, enabled=True
            )
        assert [r.status for r in results] == [
            WTSEPaperTradeStatus.FILLED,
            WTSEPaperTradeStatus.ERROR,
        ]

    assert len(manager.open_positions()) == 1
    assert orch.registry.size == 1
    assert len(orch._journal.list_entries()) == 1
    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    _assert_manager_matches_store(manager, tmp_path)

    # Retry only the failed trade with the same orchestrator instance.
    if adapter == "scanner":
        retried = auto_paper_trade_scanner_results(
            [eth_row],
            default_market_id="crypto:binance",
            store=store,
            orchestrator=orch,
            enabled=True,
        )
        assert len(retried) == 1
    else:
        retried = auto_paper_trade_wtse_decision(
            eth_dec, store=store, orchestrator=orch, enabled=True
        )
        assert retried.status == WTSEPaperTradeStatus.FILLED

    assert len(manager.open_positions()) == 2
    assert orch.registry.size == 2
    assert len(orch._journal.list_entries()) == 2
    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 2
    assert len(reloaded.list_fills()) == 2
    assert len(reloaded.list_positions()) == 2
    assert len(reloaded.list_pnl_entries()) == 2
    assert len(reloaded.list_journal_entries()) == 2
    _assert_manager_matches_store(manager, tmp_path)


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_unknown_outcome_reconciles_to_not_committed(tmp_path: Path, adapter: str) -> None:
    store = _UnknownBeforeWriteStore(
        base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT"
    )
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    before_cash = manager.cash
    row = _buy_row()
    decision = _buy_decision(decision_id="dec-unknown-not-committed")

    if adapter == "scanner":
        results = auto_paper_trade_scanner_results(
            [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )
        assert results == ()
    else:
        result = auto_paper_trade_wtse_decision(
            decision, store=store, orchestrator=orch, enabled=True
        )
        assert result.status == WTSEPaperTradeStatus.ERROR

    assert manager.cash == pytest.approx(before_cash)
    assert manager.position_ledger.entries() == ()
    assert manager.pnl_ledger.entries() == ()
    assert orch.registry.size == 0
    assert orch._journal.list_entries() == ()
    _assert_store_empty(_store(tmp_path))
    _assert_manager_matches_store(manager, tmp_path)


@pytest.mark.parametrize("adapter", ["scanner", "wtse"])
def test_unknown_outcome_reconciles_to_committed(tmp_path: Path, adapter: str) -> None:
    store = _UnknownAfterCommitStore(
        base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT"
    )
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager
    row = _buy_row()
    decision = _buy_decision(decision_id="dec-unknown-committed")

    if adapter == "scanner":
        results = auto_paper_trade_scanner_results(
            [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )
        assert len(results) == 1
    else:
        result = auto_paper_trade_wtse_decision(
            decision, store=store, orchestrator=orch, enabled=True
        )
        assert result.status == WTSEPaperTradeStatus.FILLED

    assert len(manager.open_positions()) == 1
    assert orch.registry.size == 1
    assert len(orch._journal.list_entries()) == 1
    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    _assert_manager_matches_store(manager, tmp_path)


def test_concurrent_scanner_open_and_close_consistent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    orch = _orchestrator()
    manager = orch.fill_executor.portfolio_manager

    btc_buy = _buy_row("BTCUSDT", 50_000.0)
    eth_buy = _buy_row("ETHUSDT", 3_000.0)
    barrier = Barrier(2)

    def run_batch(row: dict[str, Any]) -> tuple[Any, ...]:
        barrier.wait()
        return auto_paper_trade_scanner_results(
            [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(run_batch, btc_buy)
        f2 = executor.submit(run_batch, eth_buy)
        assert len(f1.result()) == 1
        assert len(f2.result()) == 1

    assert len(manager.open_positions()) == 2
    reloaded = _store(tmp_path)
    assert len(reloaded.list_positions()) == 2
    _assert_manager_matches_store(manager, tmp_path)

    btc_sell = _sell_row("BTCUSDT", 51_000.0)
    sol_buy = _buy_row("SOLUSDT", 150.0)
    barrier2 = Barrier(2)

    def run_close_and_open(row: dict[str, Any]) -> tuple[Any, ...]:
        barrier2.wait()
        return auto_paper_trade_scanner_results(
            [row], default_market_id="crypto:binance", store=store, orchestrator=orch, enabled=True
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        f3 = executor.submit(run_close_and_open, btc_sell)
        f4 = executor.submit(run_close_and_open, sol_buy)
        assert len(f3.result()) == 1
        assert len(f4.result()) == 1

    assert len(manager.open_positions()) == 2
    assert len(manager.closed_positions()) == 1
    reloaded = _store(tmp_path)
    assert len(reloaded.list_orders()) == 4
    assert len(reloaded.list_fills()) == 4
    assert len(reloaded.list_positions()) == 4
    assert len(reloaded.list_pnl_entries()) == 4
    assert len(reloaded.list_journal_entries()) == 4
    assert reloaded.open_for_symbol("BTCUSDT") is None
    _assert_manager_matches_store(manager, tmp_path)
