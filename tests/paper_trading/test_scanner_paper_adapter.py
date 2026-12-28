"""Tests for auto_paper_trade_scanner_results adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from config.settings import reset_settings
from models.risk import RiskVerdictStatus
from paper_trading import (
    PaperFillResult,
    PaperSessionStatus,
    build_paper_risk_verdict,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from paper_trading.adapters.scanner_paper_adapter import (
    auto_paper_trade_scanner_results,
    is_paper_trading_enabled,
)
from paper_trading.contracts.ledger import PositionStatus
from paper_trading.storage.file_store import FilePaperTradingStore

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _clean_paper_state() -> None:
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    reset_settings()
    yield
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    reset_settings()


def _valid_buy_row(
    symbol: str = "BTCUSDT", price: float = 60_000.0, ts: str = "2026-10-24T00:00:00Z"
) -> dict:
    return {
        "symbol": symbol,
        "signal": "BUY",
        "confidence": "high",
        "current_price": price,
        "stop_loss": price * 0.95,
        "predicted_target": price * 1.10,
        "rsi": 45.0,
        "macd": 1.2,
        "timestamp": ts,
        "market": "crypto:binance",
    }


def _valid_sell_row(
    symbol: str = "BTCUSDT", price: float = 62_000.0, ts: str = "2026-10-24T01:00:00Z"
) -> dict:
    return {
        "symbol": symbol,
        "signal": "SELL",
        "confidence": "high",
        "current_price": price,
        "stop_loss": price * 1.05,
        "predicted_target": price * 0.90,
        "rsi": 75.0,
        "macd": -1.2,
        "timestamp": ts,
        "market": "crypto:binance",
    }


def test_paper_trading_disabled_by_default(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    rows = [_valid_buy_row()]

    # By default enabled=None and feature flag is False
    assert not is_paper_trading_enabled()
    results = auto_paper_trade_scanner_results(rows, store=store)
    assert results == ()
    assert len(store.list_orders()) == 0
    assert len(store.list_fills()) == 0


def test_paper_trading_enabled_via_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    assert is_paper_trading_enabled()

    store = FilePaperTradingStore(base_dir=tmp_path)
    rows = [_valid_buy_row()]
    results = auto_paper_trade_scanner_results(rows, store=store)

    assert len(results) == 1
    fill = results[0]
    assert isinstance(fill, PaperFillResult)
    assert fill.status == PaperSessionStatus.FILLED
    assert fill.symbol_id == "BTCUSDT"

    # Persisted into durable store
    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1
    assert len(store.list_positions()) == 1
    assert len(store.list_pnl_entries()) == 1
    assert len(store.list_journal_entries()) == 1


def test_is_paper_trading_enabled_falsy_env_values(monkeypatch: pytest.MonkeyPatch) -> None:
    for val in ("0", "false", "no", "off"):
        monkeypatch.setenv("PAPER_TRADING_ENABLED", val)
        assert not is_paper_trading_enabled()


def test_bypasses_non_directional_hold_and_empty_inputs(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    assert auto_paper_trade_scanner_results(None, enabled=True, store=store) == ()
    assert auto_paper_trade_scanner_results([], enabled=True, store=store) == ()
    assert auto_paper_trade_scanner_results(pd.DataFrame(), enabled=True, store=store) == ()

    hold_row = {
        "symbol": "BTCUSDT",
        "signal": "HOLD",
        "confidence": "low",
        "current_price": 60_000.0,
        "rsi": 50.0,
        "market": "crypto:binance",
    }
    results = auto_paper_trade_scanner_results([hold_row], enabled=True, store=store)
    assert results == ()
    assert len(store.list_orders()) == 0


def test_unsupported_records_container_type(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    # Integer instead of Sequence or DataFrame
    assert auto_paper_trade_scanner_results(12345, enabled=True, store=store) == ()


def test_dataframe_to_dict_exception_handled(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    mock_df = MagicMock()
    mock_df.empty = False
    mock_df.to_dict.side_effect = RuntimeError("Broken DataFrame conversion")
    assert auto_paper_trade_scanner_results(mock_df, enabled=True, store=store) == ()


def test_store_initialization_failure_handled() -> None:
    patch_target = "paper_trading.adapters.scanner_paper_adapter.FilePaperTradingStore"
    with patch(patch_target, side_effect=OSError("Access denied")):
        row = _valid_buy_row()
        assert auto_paper_trade_scanner_results([row], enabled=True) == ()


def test_rejects_invalid_price_and_missing_market(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)

    # Missing price
    bad_price_row = {
        "symbol": "BTCUSDT",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 0.0,
        "rsi": 40.0,
        "market": "crypto:binance",
    }
    assert auto_paper_trade_scanner_results([bad_price_row], enabled=True, store=store) == ()

    # Missing market and cannot infer
    bad_market_row = {
        "symbol": "XYZ",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 100.0,
        "rsi": 40.0,
    }
    assert auto_paper_trade_scanner_results([bad_market_row], enabled=True, store=store) == ()
    assert len(store.list_orders()) == 0


def test_deterministic_deduplication(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    row = _valid_buy_row(symbol="ETHUSDT", price=3000.0, ts="2026-10-24T00:00:00Z")

    # First scan produces 1 paper trade
    results1 = auto_paper_trade_scanner_results([row], enabled=True, store=store)
    assert len(results1) == 1
    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1

    # Second scan with identical row produces 0 new trades (deduplicated)
    results2 = auto_paper_trade_scanner_results([row], enabled=True, store=store)
    assert len(results2) == 0
    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1

    # New timestamp while the long is open is rejected as a duplicate open.
    new_row = _valid_buy_row(symbol="ETHUSDT", price=3050.0, ts="2026-10-24T01:00:00Z")
    duplicate_results = auto_paper_trade_scanner_results([new_row], enabled=True, store=store)
    assert duplicate_results == ()
    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1

    # Full close, then a new timestamp opens one new trade.
    sell_row = _valid_sell_row(symbol="ETHUSDT", price=3050.0, ts="2026-10-24T01:00:00Z")
    close_results = auto_paper_trade_scanner_results([sell_row], enabled=True, store=store)
    assert len(close_results) == 1
    reopen_row = _valid_buy_row(symbol="ETHUSDT", price=3060.0, ts="2026-10-24T02:00:00Z")
    results3 = auto_paper_trade_scanner_results([reopen_row], enabled=True, store=store)
    assert len(results3) == 1
    assert len(store.list_orders()) == 3
    assert len(store.list_fills()) == 3


def test_position_lifecycle_open_then_close(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    buy_row = _valid_buy_row(symbol="SOLUSDT", price=100.0, ts="2026-10-24T00:00:00Z")
    sell_row = _valid_sell_row(symbol="SOLUSDT", price=110.0, ts="2026-10-24T01:00:00Z")

    # 1. Buy opens position
    buy_res = auto_paper_trade_scanner_results([buy_row], enabled=True, store=store)
    assert len(buy_res) == 1
    assert buy_res[0].position_entry.status == PositionStatus.OPEN
    assert store.open_for_symbol("SOLUSDT") is not None

    # 2. Sell closes position and realizes profit
    sell_res = auto_paper_trade_scanner_results([sell_row], enabled=True, store=store)
    assert len(sell_res) == 1
    assert sell_res[0].position_entry.status == PositionStatus.CLOSED
    assert store.list_positions()[-1].status == PositionStatus.CLOSED

    # Verify PnL realization
    pnl = sell_res[0].pnl_entry
    # profit = (110 - 100) * 1.0 - commission
    assert pnl.realized_pnl > 0.0


def test_risk_gate_rejection_fail_closed(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    row = _valid_buy_row()

    # Pre-build a REJECTED risk verdict
    from signal_engine.adapters.scanner_signal_mapper import map_scanner_dict

    signal = map_scanner_dict(row, default_market_id="crypto:binance")
    rejected_verdict = build_paper_risk_verdict(
        signal,
        status=RiskVerdictStatus.REJECTED,
        rejection_reason="Excessive market volatility",
    )

    results = auto_paper_trade_scanner_results(
        [row],
        enabled=True,
        store=store,
        verdict=rejected_verdict,
    )
    assert len(results) == 0
    assert len(store.list_fills()) == 0


def test_fail_safe_isolation_on_store_error(tmp_path: Path) -> None:
    # Mock store whose record_order raises OSError
    mock_store = MagicMock(spec=FilePaperTradingStore)
    mock_store.has_order_for_signal.return_value = False
    mock_store.record_order.side_effect = OSError("Disk write failed simulated")

    row = _valid_buy_row()
    # Must not raise exception to the caller
    results = auto_paper_trade_scanner_results([row], enabled=True, store=mock_store)
    assert results == ()


def test_supports_dataframe_input_and_quantity_override(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    df = pd.DataFrame([_valid_buy_row("ADAUSDT", price=0.50)])
    results = auto_paper_trade_scanner_results(df, enabled=True, store=store, quantity=5.0)

    assert len(results) == 1
    assert results[0].symbol_id == "ADAUSDT"
    assert results[0].fill.quantity == pytest.approx(5.0)
    # Original DataFrame is untouched
    assert len(df) == 1
    assert "signal" in df.columns
