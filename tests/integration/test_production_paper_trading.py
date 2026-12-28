"""Integration tests for production paper trading wire-up (TASK-PAPER-008)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

import api.runtime as runtime
import main
from config.settings import reset_settings
from paper_trading import (
    FilePaperTradingStore,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)


@pytest.fixture(autouse=True)
def _clean_paper_environment(monkeypatch: pytest.MonkeyPatch) -> None:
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


@pytest.fixture
def temp_paper_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, FilePaperTradingStore]:
    """Provide an isolated temporary paper trading store configured via env var."""
    storage_dir = tmp_path / "paper_data"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PAPER_TRADING_STORAGE_DIR", str(storage_dir))
    store = FilePaperTradingStore(base_dir=storage_dir)
    return storage_dir, store


def _mock_crypto_history(close_price: float = 65200.0) -> pd.DataFrame:
    candle_ts = datetime(2026, 3, 15, 14, 0, 0, tzinfo=UTC)
    return pd.DataFrame(
        {
            "timestamp": [candle_ts - timedelta(hours=i) for i in reversed(range(35))],
            "open": [close_price] * 35,
            "high": [close_price * 1.005] * 35,
            "low": [close_price * 0.995] * 35,
            "close": [close_price] * 35,
            "volume": [100.0] * 35,
        }
    )


# ---------------------------------------------------------------------------
# Test 1: Disabled by default
# ---------------------------------------------------------------------------


def test_main_scan_market_paper_trading_disabled_by_default(
    temp_paper_store: tuple[Path, FilePaperTradingStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _storage_dir, store = temp_paper_store
    symbols = ["BTC/USDT"]

    def fake_fetcher(sym: str) -> pd.DataFrame:
        p = 3500.0 if "ETH" in sym else 65200.0
        return _mock_crypto_history(p)

    monkeypatch.setattr(
        main,
        "get_symbols_and_fetcher",
        lambda _m, symbols_override=None: (symbols, fake_fetcher, 0.0),
    )
    monkeypatch.setattr(main, "get_market_context", lambda _market: "neutral context")
    monkeypatch.setattr(
        main,
        "analyze",
        lambda sym, _t, _s, market_name="crypto": {
            "symbol": sym,
            "signal": "BUY",
            "confidence": "high",
            "reasoning": "Bullish test",
            "invalidation": "Stop below 64000",
        },
    )
    monkeypatch.setattr(main.time, "sleep", lambda _s: None)

    # Ensure flag is disabled
    monkeypatch.delenv("PAPER_TRADING_ENABLED", raising=False)

    df_result = main.scan_market("crypto", symbols=symbols)
    assert isinstance(df_result, pd.DataFrame)
    assert len(df_result) == 1

    store.reload()
    assert len(store.list_orders()) == 0
    assert len(store.list_fills()) == 0


# ---------------------------------------------------------------------------
# Test 2: Crypto scan wire-up when enabled
# ---------------------------------------------------------------------------


def test_main_scan_market_crypto_executes_paper_trades_when_enabled(
    temp_paper_store: tuple[Path, FilePaperTradingStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir, store = temp_paper_store
    symbols = ["BTC/USDT", "ETH/USDT"]

    def fake_fetcher(sym: str) -> pd.DataFrame:
        p = 3500.0 if "ETH" in sym else 65200.0
        return _mock_crypto_history(p)

    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    monkeypatch.setattr(
        main,
        "get_symbols_and_fetcher",
        lambda _m, symbols_override=None: (symbols, fake_fetcher, 0.0),
    )
    monkeypatch.setattr(main, "get_market_context", lambda _market: "neutral context")
    monkeypatch.setattr(
        main,
        "analyze",
        lambda sym, _t, _s, market_name="crypto": {
            "symbol": sym,
            "signal": "BUY",
            "confidence": "high",
            "reasoning": f"Bullish test for {sym}",
            "invalidation": "Stop below 64000",
        },
    )
    monkeypatch.setattr(main.time, "sleep", lambda _s: None)

    df_result = main.scan_market("crypto", symbols=symbols)

    assert isinstance(df_result, pd.DataFrame)
    assert len(df_result) == 2
    assert "signal" in df_result.columns

    # Verify orders, fills, positions, pnl, and journals were durably persisted in market-isolated directory
    crypto_store = FilePaperTradingStore(base_dir=storage_dir / "crypto", market_id="crypto:binance")
    assert len(crypto_store.list_orders()) == 2
    assert len(crypto_store.list_fills()) == 2
    assert len(crypto_store.open_positions()) == 2
    assert len(crypto_store.list_pnl_entries()) == 2
    assert len(crypto_store.list_journal_entries()) == 2

    orders_path = storage_dir / "crypto" / "orders.jsonl"
    fills_path = storage_dir / "crypto" / "fills.jsonl"
    assert orders_path.exists()
    assert fills_path.exists()

    # Verify Excel workbook generation compatibility
    output_dir = storage_dir / "excel_output"
    workbook_path = main.save_results({"crypto": df_result}, "crypto", output_dir=output_dir)
    assert workbook_path is not None
    assert Path(workbook_path).exists()


# ---------------------------------------------------------------------------
# Test 3: Deduplication across repeated scans
# ---------------------------------------------------------------------------


def test_main_scan_market_deduplicates_repeated_scans(
    temp_paper_store: tuple[Path, FilePaperTradingStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _storage_dir, store = temp_paper_store
    symbols = ["BTC/USDT"]

    def fake_fetcher(_sym: str) -> pd.DataFrame:
        return _mock_crypto_history()

    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    monkeypatch.setattr(
        main,
        "get_symbols_and_fetcher",
        lambda _m, symbols_override=None: (symbols, fake_fetcher, 0.0),
    )
    monkeypatch.setattr(main, "get_market_context", lambda _market: "neutral context")
    monkeypatch.setattr(
        main,
        "analyze",
        lambda sym, _t, _s, market_name="crypto": {
            "symbol": sym,
            "signal": "BUY",
            "confidence": "high",
            "reasoning": "Bullish test",
            "invalidation": "Stop below 64000",
        },
    )
    monkeypatch.setattr(main.time, "sleep", lambda _s: None)

    # First run
    main.scan_market("crypto", symbols=symbols)
    crypto_store = FilePaperTradingStore(base_dir=_storage_dir / "crypto", market_id="crypto:binance")
    assert len(crypto_store.list_orders()) == 1
    assert len(crypto_store.list_fills()) == 1

    # Second run with exact same candle history
    main.scan_market("crypto", symbols=symbols)
    crypto_store.reload()
    # Deduplication must prevent duplicate orders and fills
    assert len(crypto_store.list_orders()) == 1
    assert len(crypto_store.list_fills()) == 1


# ---------------------------------------------------------------------------
# Test 4: PSX scan wire-up in api/runtime.py
# ---------------------------------------------------------------------------


def test_api_psx_scanner_paper_trading(
    temp_paper_store: tuple[Path, FilePaperTradingStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _storage_dir, store = temp_paper_store
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")

    psx_frame = pd.DataFrame(
        [
            {
                "symbol": "OGDC.KA",
                "signal": "BUY",
                "confidence": "high",
                "latest_price": 145.5,
                "current_price": 145.5,
                "rsi": 42.0,
                "invalidation": "Close below 140",
                "stop_loss_price": 140.0,
                "target_price": 160.0,
                "reasoning": "PSX momentum breakout",
                "timestamp": "2026-03-16T06:00:00Z",
                "market_id": "psx",
            }
        ]
    )

    monkeypatch.setattr(runtime, "scan_psx_market", lambda **_kwargs: psx_frame)

    payload = runtime._compute_psx_scanner_payload(symbols=["OGDC"])
    assert "generatedAt" in payload
    assert "results" in payload
    assert len(payload["results"]) == 1
    assert payload["results"][0]["symbol"] == "OGDC.KA"

    # PSX execution is blocked by the Binance Spot-only scope; zero trades recorded
    psx_store = FilePaperTradingStore(base_dir=_storage_dir / "psx", market_id="psx")
    assert len(psx_store.list_orders()) == 0
    assert len(psx_store.list_fills()) == 0
    assert len(psx_store.list_positions()) == 0


# ---------------------------------------------------------------------------
# Test 5: PMEX scan wire-up in api/runtime.py
# ---------------------------------------------------------------------------


def test_api_pmex_scanner_paper_trading(
    temp_paper_store: tuple[Path, FilePaperTradingStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _storage_dir, store = temp_paper_store
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")

    pmex_frame = pd.DataFrame(
        [
            {
                "symbol": "CRUDEOIL",
                "signal": "BUY",
                "confidence": "high",
                "latest_price": 72.5,
                "current_price": 72.5,
                "rsi": 38.0,
                "invalidation": "Close below 70",
                "stop_loss_price": 70.0,
                "target_price": 78.0,
                "reasoning": "PMEX oil technical support",
                "timestamp": "2026-03-16T06:00:00Z",
                "market_id": "pmex",
            }
        ]
    )

    monkeypatch.setattr(runtime, "scan_pmex_market", lambda **_kwargs: pmex_frame)

    payload = runtime._compute_pmex_scanner_payload(symbols=["CRUDEOIL"])
    assert "generatedAt" in payload
    assert "results" in payload
    assert len(payload["results"]) == 1
    assert payload["results"][0]["symbol"] == "CRUDEOIL"

    # Verify PMEX is unsupported and disabled for paper trading — zero trades recorded
    pmex_dir = _storage_dir / "pmex"
    if pmex_dir.exists():
        pmex_store = FilePaperTradingStore(base_dir=pmex_dir, market_id="pmex")
        assert len(pmex_store.list_orders()) == 0
        assert len(pmex_store.list_fills()) == 0
    store.reload()
    assert len(store.list_orders()) == 0


# ---------------------------------------------------------------------------
# Test 6: Fail-safe error isolation
# ---------------------------------------------------------------------------


def test_main_scan_market_fail_safe_on_paper_trading_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    symbols = ["BTC/USDT"]

    def fake_fetcher(_sym: str) -> pd.DataFrame:
        return _mock_crypto_history()

    monkeypatch.setattr(
        main,
        "get_symbols_and_fetcher",
        lambda _m, symbols_override=None: (symbols, fake_fetcher, 0.0),
    )
    monkeypatch.setattr(main, "get_market_context", lambda _market: "neutral context")
    monkeypatch.setattr(
        main,
        "analyze",
        lambda sym, _t, _s, market_name="crypto": {
            "symbol": sym,
            "signal": "BUY",
            "confidence": "high",
            "reasoning": "Bullish test",
            "invalidation": "Stop below 64000",
        },
    )
    monkeypatch.setattr(main.time, "sleep", lambda _s: None)

    # Force auto_paper_trade_scanner_results to raise an unexpected Exception
    def exploding_paper_trading(*_args, **_kwargs):
        raise RuntimeError("Simulated catastrophic paper trading crash")

    monkeypatch.setattr(main, "auto_paper_trade_scanner_results", exploding_paper_trading)

    # scan_market must NOT crash or raise exception
    df_result = main.scan_market("crypto", symbols=symbols)
    assert isinstance(df_result, pd.DataFrame)
    assert len(df_result) == 1
