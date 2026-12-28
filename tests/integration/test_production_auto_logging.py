"""Focused integration tests for production scanner auto-logging wire-up (TASK-VALIDATION-004)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest

import api.runtime as runtime
import main
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.file_store import FilePredictionValidationStore
from scripts.evaluate_predictions import evaluate_stored_predictions
from signal_engine.adapters.scanner_auto_logger import auto_log_scanner_results

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def temp_validation_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, FilePredictionValidationStore]:
    """Provide an isolated temporary validation store and configure the env var."""
    storage_dir = tmp_path / "validation_data"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PREDICTION_VALIDATION_STORAGE_DIR", str(storage_dir))
    store = FilePredictionValidationStore(base_dir=storage_dir)
    return storage_dir, store


def _sample_crypto_row(
    *,
    symbol: str = "BTC/USDT",
    signal: str = "BUY",
    confidence: str = "high",
    price: float = 65000.0,
    timestamp: str = "2026-03-15T12:00:00Z",
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "signal": signal,
        "confidence": confidence,
        "current_price": price,
        "rsi": 32.5,
        "macd": 12.0,
        "macd_histogram": 5.4,
        "macd_signal": 6.6,
        "invalidation": "RSI cross back through 50 or MACD histogram flip.",
        "stop_loss": price * 0.95,
        "take_profit": price * 1.10,
        "reasoning": f"Bullish momentum setup on {symbol}.",
        "fomo_fear_note": "Crowd sentiment neutral.",
        "provider": "technical_rules",
        "model": "rsi_macd_fallback_v2",
        "timestamp": timestamp,
    }


def _sample_psx_row(
    *,
    symbol: str = "ENGRO.KA",
    signal: str = "SELL",
    confidence: str = "medium",
    price: float = 285.5,
    timestamp: str = "2026-03-15T12:00:00Z",
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "market_id": "psx",
        "signal": signal,
        "confidence": confidence,
        "latest_price": price,
        "rsi": 68.2,
        "ema20": 290.0,
        "ema50": 295.0,
        "macd": -1.5,
        "macd_histogram": -0.8,
        "invalidation": "Close above EMA20 or bullish MACD crossover.",
        "stop_loss_price": price * 1.05,
        "target_price": price * 0.90,
        "reasoning": f"Bearish trend continuation on {symbol}.",
        "timestamp": timestamp,
    }


def _sample_pmex_row(
    *,
    symbol: str = "GOLD",
    signal: str = "BUY",
    confidence: str = "high",
    price: float = 2650.0,
    timestamp: str = "2026-03-15T12:00:00Z",
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "market_id": "pmex",
        "signal": signal,
        "confidence": confidence,
        "latest_price": price,
        "rsi": 31.0,
        "ema20": 2640.0,
        "ema50": 2620.0,
        "macd": 5.2,
        "macd_histogram": 2.1,
        "invalidation": "Close below EMA20 support.",
        "stop_loss_price": price * 0.96,
        "target_price": price * 1.08,
        "reasoning": f"Commodity breakout setup for {symbol}.",
        "timestamp": timestamp,
    }


# ---------------------------------------------------------------------------
# Auto-Logger Unit & Contract Tests
# ---------------------------------------------------------------------------


def test_auto_log_persists_crypto_psx_pmex_records(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
) -> None:
    storage_dir, store = temp_validation_store
    rows = [
        _sample_crypto_row(symbol="BTC/USDT", signal="BUY"),
        _sample_psx_row(symbol="OGDC.KA", signal="SELL"),
        _sample_pmex_row(symbol="CRUDE", signal="BUY"),
    ]

    persisted = auto_log_scanner_results(rows, store=store)

    # 3 directional signals * 3 horizons (1h, 4h, 24h) = 9 PredictionRecords
    assert len(persisted) == 9
    assert all(isinstance(p, PredictionRecord) for p in persisted)

    # Verify store content
    stored_preds = store.list_predictions()
    assert len(stored_preds) == 9

    symbols_in_store = {p.symbol_id for p in stored_preds}
    assert symbols_in_store == {"BTC/USDT", "OGDC.KA", "CRUDE"}

    # Verify predictions.jsonl is written to disk
    jsonl_path = storage_dir / "predictions.jsonl"
    assert jsonl_path.exists()
    lines = [
        line.strip()
        for line in jsonl_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 9


def test_auto_log_accepts_pandas_dataframe(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
) -> None:
    _, store = temp_validation_store
    df = pd.DataFrame([
        _sample_crypto_row(symbol="ETH/USDT", signal="BUY"),
        _sample_crypto_row(symbol="SOL/USDT", signal="SELL"),
    ])

    persisted = auto_log_scanner_results(df, store=store)
    assert len(persisted) == 6

    # Verify original DataFrame was not mutated
    assert len(df) == 2
    assert "ETH/USDT" in df["symbol"].values


def test_auto_log_deduplication_on_repeated_scans(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
) -> None:
    storage_dir, store = temp_validation_store
    row = _sample_crypto_row(
        symbol="BTC/USDT",
        signal="BUY",
        timestamp="2026-03-15T12:00:00Z",
    )

    # First scan
    first_run = auto_log_scanner_results([row], store=store)
    assert len(first_run) == 3

    jsonl_path = storage_dir / "predictions.jsonl"
    lines_first = [
        line for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(lines_first) == 3

    # Second scan with exact same underlying signal (e.g. repeated scan on same bar)
    second_run = auto_log_scanner_results([row], store=store)
    assert len(second_run) == 3

    # Predictions in file must NOT be duplicated
    lines_second = [
        line for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(lines_second) == 3
    assert len(store.list_predictions()) == 3


def test_auto_log_new_signal_with_new_timestamp_is_recorded(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
) -> None:
    storage_dir, store = temp_validation_store

    row_bar1 = _sample_crypto_row(
        symbol="BTC/USDT",
        signal="BUY",
        timestamp="2026-03-15T12:00:00Z",
    )
    row_bar2 = _sample_crypto_row(
        symbol="BTC/USDT",
        signal="BUY",
        timestamp="2026-03-15T13:00:00Z",  # New bar 1h later
    )

    auto_log_scanner_results([row_bar1], store=store)
    assert len(store.list_predictions()) == 3

    auto_log_scanner_results([row_bar2], store=store)
    assert len(store.list_predictions()) == 6

    jsonl_path = storage_dir / "predictions.jsonl"
    lines = [line for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 6


def test_auto_log_bypasses_hold_and_status_signals(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
) -> None:
    _, store = temp_validation_store
    rows = [
        _sample_crypto_row(symbol="BTC/USDT", signal="HOLD"),
        {
            "symbol": "ENGRO.KA",
            "signal": "n/a",
            "confidence": "n/a",
            "status": "insufficient_history",
        },
    ]

    persisted = auto_log_scanner_results(rows, store=store)
    assert persisted == ()
    assert len(store.list_predictions()) == 0


def test_auto_log_handles_unmappable_rows_gracefully(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, store = temp_validation_store
    corrupt_rows = [
        {},  # Empty row
        {"symbol": "XRP/USDT"},  # Missing signal and price
        {
            "symbol": "LTC/USDT",
            "signal": "BUY",
            "confidence": "high",
            "current_price": -50.0,
        },  # Negative price
        _sample_crypto_row(symbol="VALID/USDT", signal="BUY"),  # 1 Valid row
    ]

    persisted = auto_log_scanner_results(corrupt_rows, store=store)
    # Only the valid row should be persisted
    assert len(persisted) == 3
    assert {p.symbol_id for p in persisted} == {"VALID/USDT"}

    # Confirm warnings were logged for invalid rows
    assert any("unmappable" in record.message.lower() for record in caplog.records)


def test_auto_log_never_reports_persisted_if_store_write_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_store = MagicMock()
    mock_store.record_prediction.side_effect = OSError("Disk write failed: Read-only file system")

    row = _sample_crypto_row(symbol="BTC/USDT", signal="BUY")
    persisted = auto_log_scanner_results([row], store=mock_store)

    # Must return empty tuple, never claiming success
    assert persisted == ()
    assert any("failed to record pred" in record.message.lower() for record in caplog.records)


# ---------------------------------------------------------------------------
# Production Entry Point Wiring Tests: main.py
# ---------------------------------------------------------------------------


def test_main_scan_market_crypto_auto_logs_and_preserves_output(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir, _store = temp_validation_store
    symbols = ["BTC/USDT", "ETH/USDT"]

    # Mock candle history
    candle_ts = datetime(2026, 3, 15, 14, 0, 0, tzinfo=UTC)
    mock_history = pd.DataFrame(
        {
            "timestamp": [candle_ts - timedelta(hours=i) for i in reversed(range(35))],
            "open": [65000.0] * 35,
            "high": [65500.0] * 35,
            "low": [64500.0] * 35,
            "close": [65200.0] * 35,
            "volume": [100.0] * 35,
        }
    )

    def fake_get_symbols_and_fetcher(market: str, *, symbols_override=None):
        def fetch(sym: str) -> pd.DataFrame:
            return mock_history.copy()

        return symbols, fetch, 0.0

    def fake_analyze(
        symbol: str,
        technicals: dict,
        sentiment_note: str,
        market_name: str = "crypto",
    ):
        return {
            "symbol": symbol,
            "signal": "BUY",
            "confidence": "high",
            "reasoning": f"Bullish test signal for {symbol}.",
            "fomo_fear_note": "Neutral sentiment.",
            "invalidation": "Close below 64000.0.",
        }

    monkeypatch.setattr(main, "get_symbols_and_fetcher", fake_get_symbols_and_fetcher)
    monkeypatch.setattr(main, "get_market_context", lambda _market: "neutral context")
    monkeypatch.setattr(main, "analyze", fake_analyze)
    monkeypatch.setattr(main.time, "sleep", lambda _s: None)

    # Execute production scan_market
    df_result = main.scan_market("crypto", symbols=symbols)

    # Verify legacy DataFrame output structure
    assert isinstance(df_result, pd.DataFrame)
    assert len(df_result) == 2
    assert list(df_result["symbol"]) == symbols
    assert list(df_result["signal"]) == ["BUY", "BUY"]

    # Verify auto-logged predictions reached store on disk
    fresh_store = FilePredictionValidationStore(base_dir=storage_dir)
    stored = fresh_store.list_predictions()
    assert len(stored) == 6  # 2 symbols * 3 horizons
    assert {p.symbol_id for p in stored} == {"BTC/USDT", "ETH/USDT"}
    assert all(p.predicted_direction.value == "BUY" for p in stored)
    assert all(p.reference_price == 65200.0 for p in stored)

    # Verify Excel workbook saving compatibility
    workbook_results = {"crypto": df_result}
    excel_path = main.save_results(
        workbook_results,
        "crypto",
        generator="integration_test",
        source="test_production_auto_logging.py",
        output_dir=storage_dir / "excel_out",
    )
    assert Path(excel_path).exists()


def test_main_scan_market_psx_and_pmex_auto_logging(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir, _store = temp_validation_store

    mock_psx_df = pd.DataFrame([_sample_psx_row(symbol="LUCK.KA", signal="BUY", price=450.0)])
    mock_pmex_df = pd.DataFrame([_sample_pmex_row(symbol="SILVER", signal="SELL", price=32.5)])

    monkeypatch.setattr(main, "scan_psx_market", lambda **_kwargs: mock_psx_df)
    monkeypatch.setattr(main, "scan_pmex_market", lambda **_kwargs: mock_pmex_df)
    monkeypatch.setattr(
        main,
        "get_symbols_and_fetcher",
        lambda *args, **kwargs: (["SILVER"], None, 0.0),
    )

    # Run PSX scan
    psx_res = main.scan_market("psx")
    assert len(psx_res) == 1
    store_after_psx = FilePredictionValidationStore(base_dir=storage_dir)
    assert len(store_after_psx.list_predictions()) == 3
    assert {p.symbol_id for p in store_after_psx.list_predictions()} == {"LUCK.KA"}

    # Run PMEX scan
    pmex_res = main.scan_market("pmex")
    assert len(pmex_res) == 1
    store_after_pmex = FilePredictionValidationStore(base_dir=storage_dir)
    assert len(store_after_pmex.list_predictions()) == 6
    assert {p.symbol_id for p in store_after_pmex.list_predictions()} == {"LUCK.KA", "SILVER"}


# ---------------------------------------------------------------------------
# Production Entry Point Wiring Tests: api/runtime.py
# ---------------------------------------------------------------------------


def test_api_runtime_scan_payloads_auto_log_and_preserve_schemas(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir, _store = temp_validation_store

    # 1. PSX Scanner in API
    mock_psx_df = pd.DataFrame([_sample_psx_row(symbol="FFC.KA", signal="BUY", price=120.0)])
    monkeypatch.setattr(runtime, "scan_psx_market", lambda **_kwargs: mock_psx_df)

    psx_payload = runtime._compute_psx_scanner_payload()
    assert "generatedAt" in psx_payload
    assert "results" in psx_payload
    assert len(psx_payload["results"]) == 1
    assert psx_payload["results"][0]["symbol"] == "FFC.KA"

    # Confirm auto-logged in store
    store_after_psx = FilePredictionValidationStore(base_dir=storage_dir)
    assert len(store_after_psx.list_predictions()) == 3
    assert {p.symbol_id for p in store_after_psx.list_predictions()} == {"FFC.KA"}

    # 2. PMEX Scanner in API
    mock_pmex_df = pd.DataFrame([_sample_pmex_row(symbol="COPPER", signal="BUY", price=4.25)])
    monkeypatch.setattr(runtime, "scan_pmex_market", lambda **_kwargs: mock_pmex_df)

    pmex_payload = runtime._compute_pmex_scanner_payload()
    assert "generatedAt" in pmex_payload
    assert "results" in pmex_payload
    assert len(pmex_payload["results"]) == 1
    assert pmex_payload["results"][0]["symbol"] == "COPPER"

    # Confirm auto-logged in store
    store_after_pmex = FilePredictionValidationStore(base_dir=storage_dir)
    assert len(store_after_pmex.list_predictions()) == 6
    assert {p.symbol_id for p in store_after_pmex.list_predictions()} == {"FFC.KA", "COPPER"}


# ---------------------------------------------------------------------------
# CLI Evaluation Compatibility with Auto-Logged Predictions
# ---------------------------------------------------------------------------


def test_cli_evaluates_auto_logged_predictions(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
) -> None:
    storage_dir, store = temp_validation_store

    # Auto-log a prediction due in the past
    past_ts = "2026-03-01T10:00:00Z"
    row = _sample_crypto_row(
        symbol="BTC/USDT",
        signal="BUY",
        price=60000.0,
        timestamp=past_ts,
    )
    auto_log_scanner_results([row], store=store)
    assert len(store.list_predictions()) == 3

    # Run on-demand evaluation CLI runner in offline mode
    eval_as_of = datetime(2026, 3, 2, 12, 0, 0, tzinfo=UTC)
    result = evaluate_stored_predictions(
        storage_dir=storage_dir,
        as_of=eval_as_of,
        offline=True,
    )

    assert result.total_predictions == 3
    assert result.due_predictions == 3
    assert result.evaluated_count == 3
    # In offline mode without mock candles, status is INSUFFICIENT_DATA
    assert len(result.outcomes) == 3

    # Verify outcomes were durably persisted to outcomes.jsonl
    outcomes_file = storage_dir / "outcomes.jsonl"
    assert outcomes_file.exists()
    outcome_lines = [
        line for line in outcomes_file.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(outcome_lines) == 3


def test_auto_log_edge_cases_and_error_containment(
    temp_validation_store: tuple[Path, FilePredictionValidationStore],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, store = temp_validation_store

    # 1. records is None
    assert auto_log_scanner_results(None, store=store) == ()

    # 2. empty DataFrame
    assert auto_log_scanner_results(pd.DataFrame(), store=store) == ()

    # 3. empty sequence
    assert auto_log_scanner_results([], store=store) == ()

    # 4. unsupported container
    assert auto_log_scanner_results(99999, store=store) == ()

    # 5. non-mapping items inside sequence
    assert auto_log_scanner_results(["not_a_mapping", 123], store=store) == ()

    # 6. DataFrame whose to_dict raises
    broken_df = pd.DataFrame([{"symbol": "XRP/USDT"}])
    monkeypatch.setattr(broken_df, "to_dict", MagicMock(side_effect=RuntimeError("DF failure")))
    assert auto_log_scanner_results(broken_df, store=store) == ()

    # 7. Store initialization failure
    monkeypatch.setattr(
        "signal_engine.adapters.scanner_auto_logger.FilePredictionValidationStore",
        MagicMock(side_effect=PermissionError("Cannot open store")),
    )
    row = _sample_crypto_row(symbol="BTC/USDT", signal="BUY")
    assert auto_log_scanner_results([row], store=None) == ()

    # 8. Unexpected exception in map_scanner_dict
    monkeypatch.undo()
    monkeypatch.setattr(
        "signal_engine.adapters.scanner_auto_logger.map_scanner_dict",
        MagicMock(side_effect=RuntimeError("Unexpected mapping crash")),
    )
    assert auto_log_scanner_results([row], store=store) == ()

    # 9. Unexpected exception in bridge_signal_to_predictions
    monkeypatch.undo()
    monkeypatch.setattr(
        "signal_engine.adapters.scanner_auto_logger.bridge_signal_to_predictions",
        MagicMock(side_effect=RuntimeError("Unexpected bridging crash")),
    )
    assert auto_log_scanner_results([row], store=store) == ()
