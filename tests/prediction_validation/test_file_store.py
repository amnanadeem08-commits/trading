"""Durable append-only FilePredictionValidationStore tests (TASK-VALIDATION-003 Phase 1)."""

from __future__ import annotations

import concurrent.futures
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from models.prediction import SignalDirection
from prediction_validation import (
    FilePredictionValidationStore,
    PredictionImmutableError,
    PredictionNotFoundError,
    PredictionValidationService,
    PredictionValidationStorageLockError,
    ValidationOutcomeRecord,
    ValidationStatus,
)
from prediction_validation.engine.file_store import StorageProcessLock
from tests.prediction_validation.fixtures import make_candles, make_prediction

if TYPE_CHECKING:
    from pathlib import Path


def _make_outcome(
    prediction_id: str,
    *,
    status: ValidationStatus = ValidationStatus.VALIDATED,
    actual_price: float = 105.0,
    actual_move_pct: float = 5.0,
    is_directionally_correct: bool = True,
    validation_id: str | None = None,
) -> ValidationOutcomeRecord:
    return ValidationOutcomeRecord(
        validation_id=validation_id or f"pvout-{prediction_id}",
        prediction_id=prediction_id,
        status=status,
        actual_price=actual_price,
        actual_move_pct=actual_move_pct,
        is_directionally_correct=is_directionally_correct,
        validated_at=datetime(2026, 1, 2, tzinfo=UTC),
    )


@pytest.mark.unit
def test_persistence_across_restart(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    pred1 = make_prediction(prediction_id="p-1", reference_price=100.0)
    pred2 = make_prediction(prediction_id="p-2", reference_price=200.0)
    store.record_prediction(pred1)
    store.record_prediction(pred2)

    out1 = _make_outcome("p-1", actual_price=105.0)
    store.record_outcome(out1)

    assert len(store.list_predictions()) == 2
    assert len(store.list_outcomes()) == 1

    # Simulate restart by creating a new store instance pointing to the same path
    restarted_store = FilePredictionValidationStore(tmp_path)

    assert len(restarted_store.list_predictions()) == 2
    assert len(restarted_store.list_outcomes()) == 1
    assert restarted_store.get_prediction("p-1") == pred1
    assert restarted_store.get_prediction("p-2") == pred2
    assert restarted_store.get_outcome("p-1") == out1
    assert restarted_store.get_outcome("p-2") is None


@pytest.mark.unit
def test_idempotency_of_duplicate_records(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    pred = make_prediction(prediction_id="p-idemp", reference_price=100.0)
    first_p = store.record_prediction(pred)
    second_p = store.record_prediction(pred)
    assert first_p is second_p

    out = _make_outcome("p-idemp")
    first_o = store.record_outcome(out)
    second_o = store.record_outcome(out)
    assert first_o is second_o

    # Verify JSONL files only contain 1 line each
    pred_text = store.predictions_path.read_text(encoding="utf-8")
    out_text = store.outcomes_path.read_text(encoding="utf-8")
    pred_lines = [line for line in pred_text.splitlines() if line.strip()]
    out_lines = [line for line in out_text.splitlines() if line.strip()]
    assert len(pred_lines) == 1
    assert len(out_lines) == 1


@pytest.mark.unit
def test_terminal_outcome_immutability_across_restart(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    pred = make_prediction(prediction_id="p-immut", reference_price=100.0)
    store.record_prediction(pred)
    terminal_out = _make_outcome("p-immut", actual_price=106.0)
    store.record_outcome(terminal_out)

    # Simulate restart
    restarted_store = FilePredictionValidationStore(tmp_path)
    assert restarted_store.get_outcome("p-immut") == terminal_out

    # Re-recording same outcome is idempotent
    assert restarted_store.record_outcome(terminal_out) == terminal_out

    # Attempting to record conflicting outcome raises PredictionImmutableError
    conflicting_out = _make_outcome("p-immut", actual_price=90.0, is_directionally_correct=False)
    with pytest.raises(PredictionImmutableError):
        restarted_store.record_outcome(conflicting_out)

    # Stored outcome remains untouched
    assert restarted_store.get_outcome("p-immut") == terminal_out


@pytest.mark.unit
def test_prediction_immutability_across_restart(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    pred = make_prediction(prediction_id="p-pred-immut", confidence=0.8)
    store.record_prediction(pred)

    # Simulate restart
    restarted_store = FilePredictionValidationStore(tmp_path)
    assert restarted_store.get_prediction("p-pred-immut") == pred

    # Recording same prediction is idempotent
    assert restarted_store.record_prediction(pred) == pred

    # Recording conflicting prediction raises PredictionImmutableError
    conflicting = pred.model_copy(update={"confidence": 0.5})
    with pytest.raises(PredictionImmutableError):
        restarted_store.record_prediction(conflicting)


@pytest.mark.unit
def test_malformed_trailing_record_recovery_without_data_loss(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    pred1 = make_prediction(prediction_id="p-valid-1")
    pred2 = make_prediction(prediction_id="p-valid-2")
    store.record_prediction(pred1)
    store.record_prediction(pred2)

    # Simulate crash mid-write leaving truncated bytes without trailing newline
    with store.predictions_path.open("a", encoding="utf-8") as f:
        f.write('{"prediction_id": "p-corrupt", "symbol_id": "BTC/US')

    # Restart store
    restarted_store = FilePredictionValidationStore(tmp_path)

    # Valid preceding records are 100% preserved
    assert len(restarted_store.list_predictions()) == 2
    assert restarted_store.get_prediction("p-valid-1") == pred1
    assert restarted_store.get_prediction("p-valid-2") == pred2

    # Malformed record is safely recorded in corrupted_records
    assert len(restarted_store.corrupted_records) == 1
    corrupt_info = restarted_store.corrupted_records[0]
    assert corrupt_info.file_path == restarted_store.predictions_path
    assert corrupt_info.line_number == 3
    assert '{"prediction_id": "p-corrupt"' in corrupt_info.raw_content
    assert corrupt_info.error_message != ""

    # Subsequent append safely writes on its own line despite previous truncated line
    pred3 = make_prediction(prediction_id="p-valid-3")
    restarted_store.record_prediction(pred3)

    assert len(restarted_store.list_predictions()) == 3
    assert restarted_store.get_prediction("p-valid-3") == pred3

    # Clean second restart validates all 3 valid records still persist
    third_store = FilePredictionValidationStore(tmp_path)
    assert len(third_store.list_predictions()) == 3
    assert third_store.get_prediction("p-valid-3") == pred3


@pytest.mark.unit
def test_corrupted_interior_record_reported_safely(tmp_path: Path) -> None:
    pred_path = tmp_path / "predictions.jsonl"
    pred1 = make_prediction(prediction_id="p-first")
    pred2 = make_prediction(prediction_id="p-second")

    pred_path.write_text(
        f"{pred1.model_dump_json()}\n"
        '{"corrupted": json line missing fields}\n'
        f"{pred2.model_dump_json()}\n",
        encoding="utf-8",
    )

    store = FilePredictionValidationStore(tmp_path)
    assert len(store.list_predictions()) == 2
    assert store.get_prediction("p-first") == pred1
    assert store.get_prediction("p-second") == pred2

    assert len(store.corrupted_records) == 1
    assert store.corrupted_records[0].line_number == 2


@pytest.mark.unit
def test_corrupted_outcome_record_reported_safely(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    pred = make_prediction(prediction_id="p-out-corrupt")
    store.record_prediction(pred)

    with store.outcomes_path.open("a", encoding="utf-8") as f:
        f.write('{"validation_id": "pvout-broken", "not_valid": true}\n')

    restarted = FilePredictionValidationStore(tmp_path)
    assert len(restarted.corrupted_records) == 1
    assert restarted.corrupted_records[0].file_path == restarted.outcomes_path


@pytest.mark.unit
def test_conflicting_outcome_on_replay_raises(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    pred = make_prediction(prediction_id="p-replay-conflict")
    store.record_prediction(pred)
    out1 = _make_outcome("p-replay-conflict", actual_price=100.0)
    out2 = _make_outcome("p-replay-conflict", actual_price=120.0)

    with store.outcomes_path.open("a", encoding="utf-8") as f:
        f.write(out1.model_dump_json() + "\n")
        f.write(out2.model_dump_json() + "\n")

    with pytest.raises(PredictionImmutableError):
        FilePredictionValidationStore(tmp_path)


@pytest.mark.unit
def test_conflicting_prediction_on_replay_raises(tmp_path: Path) -> None:
    pred1 = make_prediction(prediction_id="p-dup-conflict", confidence=0.7)
    pred2 = pred1.model_copy(update={"confidence": 0.9})
    pred_path = tmp_path / "predictions.jsonl"
    pred_path.write_text(
        f"{pred1.model_dump_json()}\n{pred2.model_dump_json()}\n",
        encoding="utf-8",
    )

    with pytest.raises(PredictionImmutableError):
        FilePredictionValidationStore(tmp_path)


@pytest.mark.unit
def test_capacity_limit_enforced_in_file_store(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path, max_predictions=2)
    p1 = make_prediction(prediction_id="cap-1")
    p2 = make_prediction(prediction_id="cap-2")
    p3 = make_prediction(prediction_id="cap-3")
    store.record_prediction(p1)
    store.record_prediction(p2)

    with pytest.raises(ValueError, match="capacity"):
        store.record_prediction(p3)


@pytest.mark.unit
def test_capacity_exceeded_on_replay_raises(tmp_path: Path) -> None:
    pred_path = tmp_path / "predictions.jsonl"
    p1 = make_prediction(prediction_id="cap-rep-1")
    p2 = make_prediction(prediction_id="cap-rep-2")
    p3 = make_prediction(prediction_id="cap-rep-3")
    pred_path.write_text(
        f"{p1.model_dump_json()}\n{p2.model_dump_json()}\n{p3.model_dump_json()}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="capacity"):
        FilePredictionValidationStore(tmp_path, max_predictions=2)


@pytest.mark.unit
def test_missing_prediction_for_outcome_raises(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)
    outcome = _make_outcome("unknown-pred")
    with pytest.raises(PredictionNotFoundError):
        store.record_outcome(outcome)


@pytest.mark.unit
def test_missing_prediction_on_replay_raises(tmp_path: Path) -> None:
    out_path = tmp_path / "outcomes.jsonl"
    outcome = _make_outcome("orphan-pred")
    out_path.write_text(outcome.model_dump_json() + "\n", encoding="utf-8")

    with pytest.raises(PredictionNotFoundError):
        FilePredictionValidationStore(tmp_path)


@pytest.mark.unit
def test_cross_process_lock_timeout(tmp_path: Path) -> None:
    lock_path = tmp_path / ".store.lock"
    # Acquire lock externally
    external_lock = StorageProcessLock(lock_path)
    external_lock.acquire()

    try:
        # Initializing store with a very short timeout should fail safely
        with pytest.raises(PredictionValidationStorageLockError, match="timeout"):
            FilePredictionValidationStore(tmp_path, lock_timeout=0.1)
    finally:
        external_lock.release()


@pytest.mark.unit
def test_integration_with_prediction_validation_service(tmp_path: Path) -> None:
    file_store = FilePredictionValidationStore(tmp_path)
    service = PredictionValidationService(store=file_store)

    pred = make_prediction(
        prediction_id="serv-1",
        direction=SignalDirection.BUY,
        reference_price=100.0,
        predicted_at=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        horizon_bars=1,
    )
    service.record_prediction(pred)

    candles = make_candles([100.0, 107.0], start=pred.predicted_at)
    outcome = service.evaluate_prediction(pred.prediction_id, candles, as_of=pred.validation_due_at)
    assert outcome.status == ValidationStatus.VALIDATED
    assert outcome.is_directionally_correct is True

    # Re-instantiate service with fresh FilePredictionValidationStore from same disk folder
    restarted_service = PredictionValidationService(store=FilePredictionValidationStore(tmp_path))
    assert len(restarted_service.store.list_predictions()) == 1
    assert len(restarted_service.store.list_outcomes()) == 1

    summary = restarted_service.summarize(candles, as_of=pred.validation_due_at)
    assert summary.total_predictions == 1
    assert summary.validated == 1
    assert summary.correct == 1
    assert summary.directional_accuracy == pytest.approx(1.0)


@pytest.mark.unit
def test_multi_threaded_concurrency(tmp_path: Path) -> None:
    store = FilePredictionValidationStore(tmp_path)

    def _record_worker(idx: int) -> None:
        p = make_prediction(prediction_id=f"thread-{idx}", reference_price=float(100 + idx))
        store.record_prediction(p)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(_record_worker, i) for i in range(50)]
        concurrent.futures.wait(futures)
        for f in futures:
            f.result()

    assert len(store.list_predictions()) == 50

    restarted = FilePredictionValidationStore(tmp_path)
    assert len(restarted.list_predictions()) == 50
