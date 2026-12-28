"""End-to-end integration tests for durable prediction validation workflow.

Verifies:
1. End-to-end scanner result mapping -> prediction bridge -> durable file store
2. File store restart recovery of predictions and terminal outcomes
3. Callable evaluation runner (evaluate_stored_predictions) evaluating against adapter
4. Terminal outcome immutability across repeated evaluation runs
5. Look-ahead safety masking
6. Dry-run and market-filtering behavior
7. Corrupted line recovery during the durable validation lifecycle
8. CLI main entry point with formatted text and JSON output modes
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pandas as pd
import pytest

from market_data.adapters.connector_candle_adapter import ConnectorCandleAdapter
from models.decision import DecisionState
from models.prediction import SignalDirection
from prediction_validation import (
    FilePredictionValidationStore,
    ValidationStatus,
)
from scripts.evaluate_predictions import (
    evaluate_stored_predictions,
)
from scripts.evaluate_predictions import (
    main as cli_main,
)
from signal_engine.adapters.scanner_signal_mapper import map_scanner_dict
from signal_engine.validation.prediction_bridge import (
    HorizonConfig,
    bridge_signal_to_predictions,
)

if TYPE_CHECKING:
    from pathlib import Path


def _make_sample_crypto_scanner_row(predicted_at: datetime) -> dict:
    return {
        "symbol": "BTC/USDT",
        "market": "crypto:binance",
        "signal": "BUY",
        "confidence": "high",
        "price": 100.0,
        "predicted_target": 105.0,
        "invalidation": 95.0,
        "rsi": 55.0,
        "macd_histogram": 1.25,
        "timestamp": predicted_at.isoformat(),
        "reasoning": "Bullish momentum breakout",
    }


def _make_sample_psx_scanner_row(predicted_at: datetime) -> dict:
    return {
        "symbol": "MEBL.KA",
        "market": "psx",
        "signal": "SELL",
        "confidence": "high",
        "price": 95.0,
        "predicted_target": 88.0,
        "invalidation": 105.0,
        "rsi": 75.0,
        "macd_histogram": -0.85,
        "timestamp": predicted_at.isoformat(),
        "reasoning": "Overbought reversal setup",
    }


def _make_sample_pmex_scanner_row(predicted_at: datetime) -> dict:
    return {
        "symbol": "GOLD",
        "market": "pmex",
        "signal": "HOLD",
        "confidence": "n/a",
        "price": 2000.0,
        "rsi": 50.0,
        "timestamp": predicted_at.isoformat(),
        "reasoning": "Neutral consolidation",
    }


SINGLE_1H_HORIZON = (HorizonConfig(tag="1h", duration=timedelta(hours=1)),)


def _bridge_1h(sig) -> tuple:
    return bridge_signal_to_predictions(sig, timeframe="1h", horizons=SINGLE_1H_HORIZON)


@pytest.mark.integration
def test_end_to_end_scanner_to_durable_validation_cycle(tmp_path: Path) -> None:
    """Full workflow: scanner rows -> mapper -> bridge -> store -> restart -> evaluation."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)

    # 1. Map legacy scanner rows to ExplainableSignal
    crypto_row = _make_sample_crypto_scanner_row(t0)
    psx_row = _make_sample_psx_scanner_row(t0)
    pmex_row = _make_sample_pmex_scanner_row(t0)

    sig_crypto = map_scanner_dict(crypto_row)
    sig_psx = map_scanner_dict(psx_row)
    sig_pmex = map_scanner_dict(pmex_row)

    assert sig_crypto.decision == DecisionState.BUY
    assert sig_psx.decision == DecisionState.SELL
    assert sig_pmex.decision == DecisionState.HOLD

    # 2. Bridge signals to PredictionRecords
    preds_crypto = _bridge_1h(sig_crypto)
    preds_psx = _bridge_1h(sig_psx)
    preds_pmex = _bridge_1h(sig_pmex)

    assert len(preds_crypto) == 1
    assert len(preds_psx) == 1
    assert len(preds_pmex) == 0  # HOLD does not generate directional predictions

    pred_crypto = preds_crypto[0]
    pred_psx = preds_psx[0]

    assert pred_crypto.predicted_direction == SignalDirection.BUY
    assert pred_crypto.predicted_target == 105.0
    assert pred_psx.predicted_direction == SignalDirection.SELL
    assert pred_psx.predicted_target == 88.0

    # 3. Store predictions into FilePredictionValidationStore
    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred_crypto)
    store.record_prediction(pred_psx)

    assert store.predictions_path.exists()
    assert len(store.list_predictions()) == 2

    # 4. Simulate process restart by reloading from disk in a fresh store instance
    restart_store = FilePredictionValidationStore(base_dir=tmp_path)
    assert len(restart_store.list_predictions()) == 2
    restored_crypto = restart_store.get_prediction(pred_crypto.prediction_id)
    assert restored_crypto is not None
    assert restored_crypto.symbol_id == "BTC/USDT"

    # 5. Build market candle DataFrames and ConnectorCandleAdapter
    # BTC moves: 100.0 at t0 -> 106.0 at t0+1h (BUY target hit)
    crypto_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 100.0,
            "high": 101.0,
            "low": 99.5,
            "close": 100.0,
            "volume": 1000.0,
        },
        {
            "timestamp": t0 + timedelta(hours=1),
            "open": 100.5,
            "high": 107.0,
            "low": 100.0,
            "close": 106.0,
            "volume": 1500.0,
        },
    ])
    # PSX moves: 95.0 at t0 -> 87.0 at t0+1h (SELL target hit)
    psx_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 95.0,
            "high": 96.0,
            "low": 94.0,
            "close": 95.0,
            "volume": 500.0,
        },
        {
            "timestamp": t0 + timedelta(hours=1),
            "open": 94.0,
            "high": 95.0,
            "low": 86.5,
            "close": 87.0,
            "volume": 800.0,
        },
    ])

    adapter = ConnectorCandleAdapter()
    adapter.register_fetcher("crypto:binance", lambda sym, **kwargs: crypto_df)
    adapter.register_fetcher("psx", lambda sym, **kwargs: psx_df)

    # 6. Execute evaluation on-demand at t0 + 1h
    eval_as_of = t0 + timedelta(hours=1)
    run_result = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=eval_as_of,
        candle_provider=adapter,
    )

    assert run_result.dry_run is False
    assert run_result.due_predictions == 2
    assert run_result.evaluated_count == 2
    assert run_result.newly_evaluated_count == 2
    assert run_result.skipped_count == 0
    assert len(run_result.outcomes) == 2

    # Verify outcomes are directionally correct
    for outcome in run_result.outcomes:
        assert outcome.status == ValidationStatus.VALIDATED
        assert outcome.is_directionally_correct is True

    assert run_result.summary is not None
    assert run_result.summary.validated == 2
    assert run_result.summary.correct == 2
    assert run_result.summary.directional_accuracy == 1.0

    # Verify outcomes.jsonl was persisted
    assert store.outcomes_path.exists()
    with store.outcomes_path.open(encoding="utf-8") as f:
        outcome_lines = [json.loads(line) for line in f if line.strip()]
    assert len(outcome_lines) == 2


@pytest.mark.integration
def test_terminal_outcome_immutability_and_restart(tmp_path: Path) -> None:
    """Verify that simulated restart preserves outcomes and subsequent runs do not re-evaluate."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    crypto_row = _make_sample_crypto_scanner_row(t0)
    sig_crypto = map_scanner_dict(crypto_row)
    pred_crypto = _bridge_1h(sig_crypto)[0]

    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred_crypto)

    crypto_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 100.0,
            "high": 101.0,
            "low": 99.5,
            "close": 100.0,
            "volume": 1000.0,
        },
        {
            "timestamp": t0 + timedelta(hours=1),
            "open": 100.5,
            "high": 107.0,
            "low": 100.0,
            "close": 106.0,
            "volume": 1500.0,
        },
    ])
    adapter = ConnectorCandleAdapter()
    adapter.register_fetcher("crypto:binance", lambda sym, **kwargs: crypto_df)

    # First evaluation run
    res1 = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=1),
        candle_provider=adapter,
    )
    assert res1.newly_evaluated_count == 1
    assert res1.skipped_count == 0

    with store.outcomes_path.open(encoding="utf-8") as f:
        initial_lines = [line.strip() for line in f if line.strip()]
    assert len(initial_lines) == 1

    # Simulate process restart
    restart_store = FilePredictionValidationStore(base_dir=tmp_path)
    assert len(restart_store.list_outcomes()) == 1
    saved_outcome = restart_store.get_outcome(pred_crypto.prediction_id)
    assert saved_outcome is not None
    assert saved_outcome.status == ValidationStatus.VALIDATED

    # Second evaluation run with pending_only=True (default):
    # Already-validated predictions are not due, so 0 evaluated, 0 newly evaluated.
    res2 = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=2),
        candle_provider=adapter,
        pending_only=True,
    )
    assert res2.due_predictions == 0
    assert res2.newly_evaluated_count == 0
    assert res2.evaluated_count == 0

    # Third evaluation run with pending_only=False:
    # Prediction is due by time, but skipped from re-evaluation because it is already terminal.
    res3 = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=2),
        candle_provider=adapter,
        pending_only=False,
    )
    assert res3.due_predictions == 1
    assert res3.newly_evaluated_count == 0
    assert res3.skipped_count == 1
    assert len(res3.outcomes) == 1
    assert res3.outcomes[0].validation_id == saved_outcome.validation_id

    # Verify outcomes.jsonl was NOT appended to again
    with store.outcomes_path.open(encoding="utf-8") as f:
        subsequent_lines = [line.strip() for line in f if line.strip()]
    assert len(subsequent_lines) == 1


@pytest.mark.integration
def test_look_ahead_safety_enforcement(tmp_path: Path) -> None:
    """Verify that candles occurring after the as_of cutoff are strictly masked."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    crypto_row = _make_sample_crypto_scanner_row(t0)
    sig_crypto = map_scanner_dict(crypto_row)
    pred_crypto = _bridge_1h(sig_crypto)[0]

    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred_crypto)

    # Market data with a future candle that would have reversed or hit stop loss
    cutoff_time = t0 + timedelta(hours=1)
    future_time = t0 + timedelta(hours=5)

    crypto_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 100.0,
            "high": 101.0,
            "low": 99.5,
            "close": 100.0,
            "volume": 1000.0,
        },
        {
            "timestamp": cutoff_time,
            "open": 100.5,
            "high": 107.0,
            "low": 100.0,
            "close": 106.0,
            "volume": 1500.0,
        },
        {
            "timestamp": future_time,
            "open": 106.0,
            "high": 106.0,
            "low": 80.0,
            "close": 82.0,
            "volume": 5000.0,
        },
    ])
    adapter = ConnectorCandleAdapter()
    adapter.register_fetcher("crypto:binance", lambda sym, **kwargs: crypto_df)

    res = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=cutoff_time,
        candle_provider=adapter,
    )

    assert res.evaluated_count == 1
    outcome = res.outcomes[0]
    # The evaluation as of cutoff_time should see close=106.0, NOT the future close=82.0
    assert outcome.actual_price == 106.0
    assert outcome.is_directionally_correct is True


@pytest.mark.integration
def test_dry_run_mode(tmp_path: Path) -> None:
    """Verify dry-run mode computes due predictions without persisting outcomes to disk."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    crypto_row = _make_sample_crypto_scanner_row(t0)
    pred = _bridge_1h(map_scanner_dict(crypto_row))[0]

    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred)

    adapter = ConnectorCandleAdapter()
    adapter.register_fetcher("crypto:binance", lambda sym, **kwargs: pd.DataFrame())

    res = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=2),
        candle_provider=adapter,
        dry_run=True,
    )

    assert res.dry_run is True
    assert res.due_predictions == 1
    assert res.evaluated_count == 0
    assert res.newly_evaluated_count == 0
    assert not store.outcomes_path.exists()


@pytest.mark.integration
def test_market_filtering(tmp_path: Path) -> None:
    """Verify evaluating with a market_filter evaluates only matching predictions."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    pred_crypto = _bridge_1h(
        map_scanner_dict(_make_sample_crypto_scanner_row(t0)),
    )[0]
    pred_psx = _bridge_1h(
        map_scanner_dict(_make_sample_psx_scanner_row(t0)),
    )[0]

    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred_crypto)
    store.record_prediction(pred_psx)

    crypto_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 100.0,
            "high": 101.0,
            "low": 99.5,
            "close": 100.0,
            "volume": 100.0,
        },
        {
            "timestamp": t0 + timedelta(hours=1),
            "open": 100.0,
            "high": 106.0,
            "low": 100.0,
            "close": 106.0,
            "volume": 100.0,
        },
    ])
    adapter = ConnectorCandleAdapter()
    adapter.register_fetcher("crypto:binance", lambda sym, **kwargs: crypto_df)

    # Filter to only crypto
    res = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=1),
        market_filter="crypto",
        candle_provider=adapter,
    )

    assert res.due_predictions == 1
    assert res.evaluated_count == 1
    assert res.outcomes[0].prediction_id == pred_crypto.prediction_id

    # PSX prediction remains un-evaluated
    assert store.get_outcome(pred_psx.prediction_id) is None


@pytest.mark.integration
def test_corrupt_line_handling_in_durable_loop(tmp_path: Path) -> None:
    """Verify that corrupt lines in predictions.jsonl are gracefully skipped during evaluation."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    pred = _bridge_1h(
        map_scanner_dict(_make_sample_crypto_scanner_row(t0)),
    )[0]

    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred)

    # Append a corrupted trailing line
    with store.predictions_path.open("a", encoding="utf-8") as f:
        f.write('{"prediction_id": "corrupt-json", "symbol_id": "BTC/USDT", TRUNCATED...\n')

    crypto_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 100.0,
            "high": 101.0,
            "low": 99.5,
            "close": 100.0,
            "volume": 100.0,
        },
        {
            "timestamp": t0 + timedelta(hours=1),
            "open": 100.0,
            "high": 106.0,
            "low": 100.0,
            "close": 106.0,
            "volume": 100.0,
        },
    ])
    adapter = ConnectorCandleAdapter()
    adapter.register_fetcher("crypto:binance", lambda sym, **kwargs: crypto_df)

    res = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=1),
        candle_provider=adapter,
    )

    # Valid prediction is still evaluated successfully
    assert res.evaluated_count == 1
    assert res.outcomes[0].prediction_id == pred.prediction_id
    assert res.outcomes[0].status == ValidationStatus.VALIDATED


@pytest.mark.integration
def test_cli_main_runner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify CLI runner executing via main() with standard formatting, verbose, and JSON."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    pred = _bridge_1h(
        map_scanner_dict(_make_sample_crypto_scanner_row(t0)),
    )[0]
    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred)

    # 1. Standard text output
    code = cli_main(["--storage-dir", str(tmp_path), "--dry-run", "--offline"])
    assert code == 0
    captured = capsys.readouterr()
    assert "PREDICTION EVALUATION REPORT" in captured.out
    assert "Dry run:             True" in captured.out
    assert "Due predictions:" in captured.out

    # 2. JSON output mode
    code_json = cli_main([
        "--storage-dir",
        str(tmp_path),
        "--as-of",
        (t0 + timedelta(hours=2)).isoformat(),
        "--dry-run",
        "--offline",
        "--json",
    ])
    assert code_json == 0
    captured_json = capsys.readouterr()
    payload = json.loads(captured_json.out)
    assert payload["dry_run"] is True
    assert payload["total_predictions"] == 1
    assert payload["due_predictions"] == 1

    # 3. Invalid arguments handling
    code_err = cli_main(["--as-of", "not-a-valid-date"])
    assert code_err == 1
    captured_err = capsys.readouterr()
    assert "Error: Invalid --as-of timestamp" in captured_err.err

    # 4. Verbose text output with offline evaluation
    code_verb = cli_main([
        "--storage-dir",
        str(tmp_path),
        "--as-of",
        (t0 + timedelta(hours=2)).isoformat(),
        "--offline",
        "-v",
    ])
    assert code_verb == 0
    captured_verb = capsys.readouterr()
    assert "PREDICTION EVALUATION REPORT" in captured_verb.out
    assert "Outcomes Detail:" in captured_verb.out


@pytest.mark.integration
def test_not_due_predictions_remain_pending(tmp_path: Path) -> None:
    """Verify predictions whose horizon has not matured are not evaluated."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    pred = _bridge_1h(
        map_scanner_dict(_make_sample_crypto_scanner_row(t0)),
    )[0]
    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred)

    # Evaluate at t0 + 30 minutes (before 1h horizon due_at)
    res = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(minutes=30),
        offline=True,
    )
    assert res.due_predictions == 0
    assert res.evaluated_count == 0
    assert store.get_outcome(pred.prediction_id) is None


@pytest.mark.integration
def test_insufficient_data_when_candles_missing(tmp_path: Path) -> None:
    """Verify that when candle data is missing, INSUFFICIENT_DATA is assigned."""
    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    pred = _bridge_1h(
        map_scanner_dict(_make_sample_crypto_scanner_row(t0)),
    )[0]
    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred)

    # Evaluate past due_at in offline mode (no candles provided)
    res = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=2),
        offline=True,
    )
    assert res.due_predictions == 1
    assert res.evaluated_count == 1
    assert len(res.outcomes) == 1
    outcome = res.outcomes[0]
    assert outcome.status == ValidationStatus.INSUFFICIENT_DATA
    assert outcome.actual_price is None


@pytest.mark.integration
def test_build_default_candle_adapter_fetchers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify build_default_candle_adapter wires crypto, PSX, and PMEX fetchers with fallbacks."""
    from scripts.evaluate_predictions import build_default_candle_adapter

    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    adapter = build_default_candle_adapter()

    # 1. Test successful crypto fetcher
    sample_crypto_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 100.0,
            "high": 105.0,
            "low": 99.0,
            "close": 104.0,
            "volume": 10.0,
        }
    ])
    monkeypatch.setattr(
        "connectors.binance_connector.fetch_ohlcv_df",
        lambda *args, **kwargs: sample_crypto_df,
    )
    candles = adapter.fetch_candles("BTC/USDT", "crypto:binance", start_time=t0, end_time=t0)
    assert len(candles) == 1
    assert candles[0].close == 104.0

    # 2. Test failing crypto fetcher returns empty frame
    monkeypatch.setattr(
        "connectors.binance_connector.fetch_ohlcv_df",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("CCXT network error")),
    )
    candles_empty = adapter.fetch_candles("BTC/USDT", "crypto:binance", start_time=t0, end_time=t0)
    assert len(candles_empty) == 0

    # 3. Test successful PSX fetcher
    sample_psx_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 50.0,
            "high": 52.0,
            "low": 49.0,
            "close": 51.0,
            "volume": 100.0,
        }
    ])
    monkeypatch.setattr(
        "connectors.psx_connector.fetch_psx_ohlcv_df",
        lambda *args, **kwargs: sample_psx_df,
    )
    psx_candles = adapter.fetch_candles("MEBL.KA", "psx", start_time=t0, end_time=t0)
    assert len(psx_candles) == 1
    assert psx_candles[0].close == 51.0

    # 4. Test failing PSX fetcher returns empty frame
    monkeypatch.setattr(
        "connectors.psx_connector.fetch_psx_ohlcv_df",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("YFinance rate limited")),
    )
    psx_empty = adapter.fetch_candles("MEBL.KA", "psx", start_time=t0, end_time=t0)
    assert len(psx_empty) == 0

    # 5. Test successful PMEX fetcher
    sample_pmex_df = pd.DataFrame([
        {
            "timestamp": t0,
            "open": 2000.0,
            "high": 2010.0,
            "low": 1990.0,
            "close": 2005.0,
            "volume": 5.0,
        }
    ])
    monkeypatch.setattr(
        "connectors.pmex_connector.fetch_pmex_ohlcv_df",
        lambda *args, **kwargs: sample_pmex_df,
    )
    pmex_candles = adapter.fetch_candles("GOLD", "pmex", start_time=t0, end_time=t0)
    assert len(pmex_candles) == 1
    assert pmex_candles[0].close == 2005.0

    # 6. Test failing PMEX fetcher returns empty frame
    monkeypatch.setattr(
        "connectors.pmex_connector.fetch_pmex_ohlcv_df",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("PMEX data error")),
    )
    pmex_empty = adapter.fetch_candles("GOLD", "pmex", start_time=t0, end_time=t0)
    assert len(pmex_empty) == 0


@pytest.mark.integration
def test_evaluation_loop_candle_adapter_error_handling(tmp_path: Path) -> None:
    """Verify that CandleAdapterError raised by candle_provider is handled gracefully."""
    from market_data.exceptions import CandleAdapterError

    t0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    pred = _bridge_1h(
        map_scanner_dict(_make_sample_crypto_scanner_row(t0)),
    )[0]
    store = FilePredictionValidationStore(base_dir=tmp_path)
    store.record_prediction(pred)

    def _failing_provider(symbol: str, market: str, start: datetime, end: datetime):
        raise CandleAdapterError("Simulated adapter failure")

    res = evaluate_stored_predictions(
        storage_dir=tmp_path,
        as_of=t0 + timedelta(hours=2),
        candle_provider=_failing_provider,
    )
    assert res.evaluated_count == 1
    assert res.outcomes[0].status == ValidationStatus.INSUFFICIENT_DATA


@pytest.mark.integration
def test_cli_main_exception_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify cli_main catches unexpected exceptions and returns exit code 1."""
    def _raise_error(*args, **kwargs):
        raise RuntimeError("Disk I/O failure during evaluation")

    monkeypatch.setattr(
        "scripts.evaluate_predictions.evaluate_stored_predictions",
        _raise_error,
    )

    code = cli_main(["--storage-dir", str(tmp_path)])
    assert code == 1
    captured = capsys.readouterr()
    assert "Error during prediction evaluation: Disk I/O failure" in captured.err
