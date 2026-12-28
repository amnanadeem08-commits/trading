"""Unit tests for BatchValidationOrchestrator (TASK-VALIDATION-005)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from models.prediction import SignalDirection
from prediction_validation import (
    FilePredictionValidationStore,
    PredictionValidationConfig,
    PredictionValidationService,
    ValidationStatus,
)
from prediction_validation.engine.batch_orchestrator import (
    BatchValidationOrchestrator,
    BatchValidationRunResult,
)
from tests.prediction_validation.fixtures import make_candles, make_prediction


@pytest.fixture
def temp_store(tmp_path: Path) -> FilePredictionValidationStore:
    return FilePredictionValidationStore(base_dir=tmp_path / "pv_store")


def test_discover_due_predictions_skips_future(temp_store: FilePredictionValidationStore) -> None:
    """Test V01: Orchestrator identifies due predictions and skips pending future predictions."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)

    # pred_due: due at t1 (1h horizon)
    pred_due = make_prediction(
        prediction_id="pred-due",
        predicted_at=t0,
        horizon_bars=1,
    )
    # pred_future: due at t2 (2h horizon)
    pred_future = make_prediction(
        prediction_id="pred-future",
        predicted_at=t0,
        horizon_bars=2,
    )

    temp_store.record_prediction(pred_due)
    temp_store.record_prediction(pred_future)

    orchestrator = BatchValidationOrchestrator(store=temp_store)

    # At t1: pred_due is due (validation_due_at <= t1), pred_future is not due
    due = orchestrator.discover_due_predictions(as_of=t1)
    assert len(due) == 1
    assert due[0].prediction_id == "pred-due"

    # At t2: both are due
    due_all = orchestrator.discover_due_predictions(as_of=t2)
    assert len(due_all) == 2


def test_bullish_target_hit(temp_store: FilePredictionValidationStore) -> None:
    """Test V02: Realized outcome correctly computed for bullish target hit."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    pred = make_prediction(
        prediction_id="pred-bull",
        predicted_at=t0,
        horizon_bars=1,
        direction=SignalDirection.BUY,
        reference_price=100.0,
        predicted_target=105.0,
    )
    temp_store.record_prediction(pred)

    # Candles: at t0 price 100, at t1 price 106 (target 105 hit)
    candles = make_candles([100.0, 106.0], start=t0)

    def mock_candles(symbol: str, market: str, start: datetime, end: datetime):
        return candles

    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=mock_candles,
    )

    result = orchestrator.run_batch(as_of=t1)
    assert result.due_predictions == 1
    assert result.evaluated_count == 1
    assert result.newly_evaluated_count == 1
    assert len(result.outcomes) == 1

    outcome = result.outcomes[0]
    assert outcome.prediction_id == "pred-bull"
    assert outcome.status == ValidationStatus.VALIDATED
    assert outcome.is_directionally_correct is True
    assert outcome.actual_price == 106.0


def test_bearish_outcome_evaluation(temp_store: FilePredictionValidationStore) -> None:
    """Test V03: Realized outcome correctly computed for bearish / stop loss move."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    # BUY prediction that dropped (stop hit / incorrect)
    pred = make_prediction(
        prediction_id="pred-drop",
        predicted_at=t0,
        horizon_bars=1,
        direction=SignalDirection.BUY,
        reference_price=100.0,
        predicted_target=105.0,
    )
    temp_store.record_prediction(pred)

    candles = make_candles([100.0, 95.0], start=t0)

    def mock_candles(symbol: str, market: str, start: datetime, end: datetime):
        return candles

    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=mock_candles,
    )

    result = orchestrator.run_batch(as_of=t1)
    outcome = result.outcomes[0]
    assert outcome.status == ValidationStatus.VALIDATED
    assert outcome.is_directionally_correct is False
    assert outcome.actual_price == 95.0


def test_expired_when_horizon_elapsed_without_candles(
    temp_store: FilePredictionValidationStore,
) -> None:
    """Test V04: Realized outcome marked expired when max wait window passes without candles."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    config = PredictionValidationConfig(max_wait_after_due=timedelta(hours=2))
    t_expired = t1 + timedelta(hours=3)  # beyond max_wait_after_due

    pred = make_prediction(
        prediction_id="pred-expire",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(pred)

    # Return empty candles
    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=lambda s, m, st, et: (),
        config=config,
    )

    result = orchestrator.run_batch(as_of=t_expired)
    assert len(result.outcomes) == 1
    assert result.outcomes[0].status == ValidationStatus.EXPIRED


def test_insufficient_data_flagged_without_exception(
    temp_store: FilePredictionValidationStore,
) -> None:
    """Test V05: Insufficient data flagged when within wait window but candles missing."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    config = PredictionValidationConfig(max_wait_after_due=timedelta(hours=6))
    t_eval = t1 + timedelta(minutes=30)  # within wait window

    pred = make_prediction(
        prediction_id="pred-nodata",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(pred)

    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=lambda s, m, st, et: (),
        config=config,
    )

    result = orchestrator.run_batch(as_of=t_eval)
    assert len(result.outcomes) == 1
    assert result.outcomes[0].status == ValidationStatus.INSUFFICIENT_DATA


def test_idempotency_zero_duplicate_outcomes(temp_store: FilePredictionValidationStore) -> None:
    """Test V06: Repeated batch runs are strictly idempotent with 0 duplicate outcomes."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    pred = make_prediction(
        prediction_id="pred-idem",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(pred)

    candles = make_candles([100.0, 105.0], start=t0)

    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=lambda s, m, st, et: candles,
    )

    # First run
    r1 = orchestrator.run_batch(as_of=t1)
    assert r1.newly_evaluated_count == 1
    assert len(temp_store.list_outcomes()) == 1

    # Second run immediately after
    r2 = orchestrator.run_batch(as_of=t1)
    assert r2.newly_evaluated_count == 0
    assert r2.skipped_count == 1
    # Still exactly 1 outcome in storage!
    assert len(temp_store.list_outcomes()) == 1


def test_look_ahead_bias_protection(temp_store: FilePredictionValidationStore) -> None:
    """Test V07: Evaluation uses only candles up to as_of timestamp."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)

    pred = make_prediction(
        prediction_id="pred-lookahead",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(pred)

    # Candles include a future candle at t2 with price 200.0
    candles = make_candles([100.0, 105.0, 200.0], start=t0)

    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=lambda s, m, st, et: candles,
    )

    # Evaluated at t1 -> the candle at t2 must NOT be seen or used as outcome!
    result = orchestrator.run_batch(as_of=t1)
    outcome = result.outcomes[0]
    assert outcome.actual_price == 105.0


def test_safe_error_containment(temp_store: FilePredictionValidationStore) -> None:
    """Test V08: Safe error containment when candle provider raises for one symbol."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    pred1 = make_prediction(
        prediction_id="pred-ok",
        predicted_at=t0,
        horizon_bars=1,
    )
    pred2 = make_prediction(
        prediction_id="pred-bad",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(pred1)
    temp_store.record_prediction(pred2)

    candles = make_candles([100.0, 105.0], start=t0)

    def failing_provider(symbol: str, market: str, start: datetime, end: datetime):
        if "pred-bad" in symbol or symbol == "FAIL_SYM":
            raise RuntimeError("Network connector timeout")
        return candles

    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=failing_provider,
    )

    # Modify pred2 symbol to trigger exception
    pred_bad = make_prediction(
        prediction_id="pred-err-sym",
        symbol_id="FAIL_SYM",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(pred_bad)

    result = orchestrator.run_batch(as_of=t1)
    # The error was contained, other predictions evaluated, errors recorded
    assert len(result.errors) > 0
    assert any("Network connector timeout" in err for err in result.errors)
    assert result.evaluated_count >= 1


def test_dry_run_mode(temp_store: FilePredictionValidationStore) -> None:
    """Test dry_run mode computes outcomes without persisting them to store."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    pred = make_prediction(
        prediction_id="pred-dry",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(pred)

    candles = make_candles([100.0, 105.0], start=t0)

    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=lambda s, m, st, et: candles,
    )

    result = orchestrator.run_batch(as_of=t1, dry_run=True)
    assert result.dry_run is True
    assert result.evaluated_count == 1
    assert len(result.outcomes) == 1
    # Crucial: store has 0 outcomes recorded!
    assert len(temp_store.list_outcomes()) == 0


def test_market_filter(temp_store: FilePredictionValidationStore) -> None:
    """Test filtering by market_id during batch discovery."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    p_crypto = make_prediction(
        prediction_id="p-crypto",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        predicted_at=t0,
        horizon_bars=1,
    )
    p_psx = make_prediction(
        prediction_id="p-psx",
        symbol_id="LUCK.KA",
        market_id="psx:stocks",
        predicted_at=t0,
        horizon_bars=1,
    )
    temp_store.record_prediction(p_crypto)
    temp_store.record_prediction(p_psx)

    orchestrator = BatchValidationOrchestrator(store=temp_store)

    crypto_due = orchestrator.discover_due_predictions(as_of=t1, market_filter="crypto")
    assert len(crypto_due) == 1
    assert crypto_due[0].prediction_id == "p-crypto"

    psx_due = orchestrator.discover_due_predictions(as_of=t1, market_filter="psx")
    assert len(psx_due) == 1
    assert psx_due[0].prediction_id == "p-psx"


def test_max_evaluations_cap(temp_store: FilePredictionValidationStore) -> None:
    """Test max_evaluations parameter limits the batch execution size."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)

    for i in range(5):
        temp_store.record_prediction(
            make_prediction(
                prediction_id=f"pred-batch-{i}",
                predicted_at=t0,
                horizon_bars=1,
            )
        )

    candles = make_candles([100.0, 105.0], start=t0)
    orchestrator = BatchValidationOrchestrator(
        store=temp_store,
        candle_provider=lambda s, m, st, et: candles,
    )

    result = orchestrator.run_batch(as_of=t1, max_evaluations=2)
    assert result.evaluated_count == 2
    assert len(result.outcomes) == 2
