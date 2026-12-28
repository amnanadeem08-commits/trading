"""End-to-end integration tests for Batch Validation Automation (TASK-VALIDATION-005)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys

import pytest

from models.prediction import SignalDirection
from prediction_validation import (
    FilePredictionValidationStore,
    ValidationStatus,
)
from prediction_validation.engine.batch_orchestrator import (
    BatchValidationOrchestrator,
)
from prediction_validation.reporting.scorecard import (
    ValidationScorecardGenerator,
)
from tests.prediction_validation.fixtures import make_candles, make_prediction


def test_multi_market_batch_execution(tmp_path: Path) -> None:
    """Test V12: Batch orchestrator evaluates predictions across Crypto, PSX, and PMEX."""
    store_dir = tmp_path / "multi_market_store"
    store = FilePredictionValidationStore(base_dir=store_dir)

    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    # 1. Crypto prediction
    p_crypto = make_prediction(
        prediction_id="p-crypto-1",
        symbol_id="BTC/USDT",
        market_id="binance_spot",
        timeframe="1h",
        predicted_at=t0,
        horizon_bars=1,
        reference_price=50000.0,
        predicted_target=52000.0,
        direction=SignalDirection.BUY,
    )
    # 2. PSX prediction
    p_psx = make_prediction(
        prediction_id="p-psx-1",
        symbol_id="ENGRO.KA",
        market_id="psx",
        timeframe="1h",
        predicted_at=t0,
        horizon_bars=1,
        reference_price=300.0,
        predicted_target=320.0,
        direction=SignalDirection.BUY,
    )
    # 3. PMEX prediction
    p_pmex = make_prediction(
        prediction_id="p-pmex-1",
        symbol_id="GOLD",
        market_id="pmex",
        timeframe="1h",
        predicted_at=t0,
        horizon_bars=1,
        reference_price=2000.0,
        predicted_target=1950.0,
        direction=SignalDirection.SELL,
    )

    store.record_prediction(p_crypto)
    store.record_prediction(p_psx)
    store.record_prediction(p_pmex)

    # Multi-market candle provider
    def multi_market_candle_provider(symbol: str, market: str, start: datetime, end: datetime):
        if "BTC" in symbol:
            return make_candles([50000.0, 52500.0], symbol_id=symbol, dataset_id=market, start=start)
        elif "ENGRO" in symbol:
            return make_candles([300.0, 315.0], symbol_id=symbol, dataset_id=market, start=start)
        elif "GOLD" in symbol:
            return make_candles([2000.0, 1940.0], symbol_id=symbol, dataset_id=market, start=start)
        return ()

    orchestrator = BatchValidationOrchestrator(
        store=store,
        candle_provider=multi_market_candle_provider,
    )

    result = orchestrator.run_batch(as_of=t1)
    assert result.total_predictions == 3
    assert result.due_predictions == 3
    assert result.evaluated_count == 3
    assert result.newly_evaluated_count == 3

    # All three must have outcomes
    outcomes = store.list_outcomes()
    assert len(outcomes) == 3
    outcomes_by_id = {o.prediction_id: o for o in outcomes}

    assert outcomes_by_id["p-crypto-1"].status == ValidationStatus.VALIDATED
    assert outcomes_by_id["p-crypto-1"].is_directionally_correct is True

    assert outcomes_by_id["p-psx-1"].status == ValidationStatus.VALIDATED
    assert outcomes_by_id["p-psx-1"].is_directionally_correct is True

    assert outcomes_by_id["p-pmex-1"].status == ValidationStatus.VALIDATED
    assert outcomes_by_id["p-pmex-1"].is_directionally_correct is True

    # Generate scorecard from store
    scorecard = ValidationScorecardGenerator.generate(
        store.list_predictions(),
        store.list_outcomes(),
    )
    assert scorecard.overall_accuracy == 1.0
    assert "binance_spot" in scorecard.by_market
    assert "psx" in scorecard.by_market
    assert "pmex" in scorecard.by_market


def test_wtse_prediction_e2e_pipeline(tmp_path: Path) -> None:
    """Test V13: WTSE decision recorded -> batch validation -> scorecard generated."""
    store_dir = tmp_path / "wtse_validation_store"
    store = FilePredictionValidationStore(base_dir=store_dir)

    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    # Simulate WTSE engine recording a prediction record
    wtse_pred = make_prediction(
        prediction_id="pred-wtse-trend-001",
        symbol_id="SOL/USDT",
        market_id="binance_spot",
        timeframe="1h",
        predicted_at=t0,
        horizon_bars=1,
        reference_price=100.0,
        predicted_target=110.0,
        direction=SignalDirection.BUY,
        confidence=0.85,
        model_reference="strategy_wtse_breakout",
    )
    store.record_prediction(wtse_pred)

    candles = make_candles([100.0, 112.0], symbol_id="SOL/USDT", start=t0)
    orchestrator = BatchValidationOrchestrator(
        store=store,
        candle_provider=lambda s, m, st, et: candles,
    )

    batch_res = orchestrator.run_batch(as_of=t1)
    assert batch_res.evaluated_count == 1

    scorecard = ValidationScorecardGenerator.generate(
        store.list_predictions(),
        store.list_outcomes(),
    )
    assert scorecard.total_predictions == 1
    assert "strategy_wtse_breakout" in scorecard.by_source
    assert scorecard.by_source["strategy_wtse_breakout"].accuracy == 1.0
    assert scorecard.by_source["strategy_wtse_breakout"].brier_score is not None


def test_cross_process_file_locking(tmp_path: Path) -> None:
    """Test V14: Cross-process file lock prevents concurrent modification during batch run."""
    store_dir = tmp_path / "lock_store"
    store = FilePredictionValidationStore(base_dir=store_dir)

    # Acquire lock externally
    with store.lock(timeout_seconds=5.0):
        # A second orchestrator attempting to acquire the lock should fail or wait
        orchestrator = BatchValidationOrchestrator(store=store)
        from prediction_validation.exceptions import PredictionValidationStorageLockError

        with pytest.raises(PredictionValidationStorageLockError):
            # Attempt to run batch with very short timeout on locked store
            orchestrator.run_batch(lock_timeout_seconds=0.1)


def test_cli_runner_script_execution(tmp_path: Path) -> None:
    """Test V15: Execution of scripts/run_batch_validation.py as a subprocess CLI."""
    store_dir = tmp_path / "cli_store"
    store = FilePredictionValidationStore(base_dir=store_dir)

    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    p1 = make_prediction(
        prediction_id="p-cli-1",
        predicted_at=t0,
        horizon_bars=1,
    )
    store.record_prediction(p1)

    scorecard_json = tmp_path / "scorecard_latest.json"
    scorecard_md = tmp_path / "scorecard_latest.md"

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "run_batch_validation.py"

    cmd = [
        sys.executable,
        str(script_path),
        "--storage-dir",
        str(store_dir),
        "--as-of",
        t1.isoformat(),
        "--offline",
        "--output-scorecard",
        str(scorecard_json),
        "--output-markdown",
        str(scorecard_md),
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"Script failed with stderr: {result.stderr}"
    assert "Batch validation completed" in result.stdout
    assert scorecard_json.exists()
    assert scorecard_md.exists()
