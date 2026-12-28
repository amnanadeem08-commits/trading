"""Deterministic batch validation orchestrator for durable predictions (TASK-VALIDATION-005)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
import logging
from pathlib import Path
import time
from typing import Any

from market_data.models.candle import Candle
from models.common import PlatformModel, UTCDateTime, utc_now
from prediction_validation.contracts.config import PredictionValidationConfig
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.evaluator import evaluate_prediction_outcome
from prediction_validation.engine.file_store import FilePredictionValidationStore
from prediction_validation.engine.service import PredictionValidationService
from prediction_validation.engine.store import PredictionValidationStore

logger = logging.getLogger(__name__)

CandleProvider = Callable[[str, str, datetime, datetime], Sequence[Candle]]


def _default_empty_candle_provider(
    symbol_id: str,
    market_id: str,
    start_time: datetime,
    end_time: datetime,
) -> Sequence[Candle]:
    return ()


class BatchValidationRunResult(PlatformModel):
    """Structured report returned by BatchValidationOrchestrator.run_batch."""

    as_of: UTCDateTime
    storage_dir: str | None = None
    total_predictions: int = 0
    due_predictions: int = 0
    evaluated_count: int = 0
    newly_evaluated_count: int = 0
    skipped_count: int = 0
    dry_run: bool = False
    duration_seconds: float = 0.0
    outcomes: tuple[ValidationOutcomeRecord, ...] = ()
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Convert result into a JSON-serializable dictionary."""
        return {
            "as_of": self.as_of.isoformat(),
            "storage_dir": self.storage_dir,
            "total_predictions": self.total_predictions,
            "due_predictions": self.due_predictions,
            "evaluated_count": self.evaluated_count,
            "newly_evaluated_count": self.newly_evaluated_count,
            "skipped_count": self.skipped_count,
            "dry_run": self.dry_run,
            "duration_seconds": round(self.duration_seconds, 4),
            "errors": list(self.errors),
            "outcomes": [
                {
                    "validation_id": o.validation_id,
                    "prediction_id": o.prediction_id,
                    "status": o.status.value,
                    "is_directionally_correct": o.is_directionally_correct,
                    "actual_price": o.actual_price,
                    "actual_move_pct": o.actual_move_pct,
                    "prediction_error_pct": o.prediction_error_pct,
                    "validated_at": o.validated_at.isoformat() if o.validated_at else None,
                }
                for o in self.outcomes
            ],
        }


class BatchValidationOrchestrator:
    """Discovers and evaluates due predictions across markets in batch without human intervention."""

    def __init__(
        self,
        *,
        store: PredictionValidationStore | None = None,
        service: PredictionValidationService | None = None,
        candle_provider: CandleProvider | None = None,
        config: PredictionValidationConfig | None = None,
    ) -> None:
        self._config = config or PredictionValidationConfig()
        if service is not None:
            self._service = service
            self._store = service.store
        else:
            self._store = store or PredictionValidationStore()
            self._service = PredictionValidationService(store=self._store, config=self._config)

        self._candle_provider: CandleProvider = (
            candle_provider if candle_provider is not None else _default_empty_candle_provider
        )

    @property
    def store(self) -> PredictionValidationStore:
        return self._store

    @property
    def service(self) -> PredictionValidationService:
        return self._service

    @property
    def candle_provider(self) -> CandleProvider:
        return self._candle_provider

    @property
    def config(self) -> PredictionValidationConfig:
        return self._config

    def discover_due_predictions(
        self,
        *,
        as_of: datetime,
        pending_only: bool = True,
        market_filter: str | None = None,
    ) -> tuple[PredictionRecord, ...]:
        """Discover predictions that are due for validation at or before as_of.

        Args:
            as_of: Evaluation cutoff timestamp.
            pending_only: If True, excludes predictions that already have terminal outcomes.
            market_filter: Optional case-insensitive market filter substring.
        """
        all_preds = self._store.list_predictions()
        due: list[PredictionRecord] = []
        norm_filter = market_filter.strip().lower() if market_filter else None

        for pred in all_preds:
            if as_of < pred.validation_due_at:
                continue

            if norm_filter and norm_filter not in pred.market_id.lower():
                continue

            if pending_only:
                existing = self._store.get_outcome(pred.prediction_id)
                if existing is not None and existing.status != ValidationStatus.PENDING:
                    continue

            due.append(pred)

        return tuple(due)

    def run_batch(
        self,
        *,
        as_of: datetime | None = None,
        pending_only: bool = True,
        market_filter: str | None = None,
        dry_run: bool = False,
        max_evaluations: int | None = None,
        lock_timeout_seconds: float = 10.0,
    ) -> BatchValidationRunResult:
        """Run batch evaluation over all due predictions.

        Acquires storage file lock if available, processes due predictions, isolates
        errors on a per-symbol basis, ensures strict look-ahead protection, and records
        terminal outcomes idempotently.
        """
        start_time = time.monotonic()
        eval_as_of = as_of if as_of is not None else utc_now()
        if eval_as_of.tzinfo is None:
            eval_as_of = eval_as_of.replace(tzinfo=UTC)

        storage_dir_str: str | None = None
        lock_cm: Any = nullcontext()
        if isinstance(self._store, FilePredictionValidationStore):
            storage_dir_str = str(self._store.base_dir)
            lock_cm = self._store.lock(timeout_seconds=lock_timeout_seconds)

        with lock_cm:
            all_predictions = self._store.list_predictions()
            total_predictions = len(all_predictions)

            due_predictions = self.discover_due_predictions(
                as_of=eval_as_of,
                pending_only=False,
                market_filter=market_filter,
            )
            due_count = len(due_predictions)

            if max_evaluations is not None and max_evaluations > 0:
                target_predictions = due_predictions[:max_evaluations]
            else:
                target_predictions = due_predictions

            outcomes: list[ValidationOutcomeRecord] = []
            errors: list[str] = []
            newly_evaluated = 0
            skipped = 0

            for pred in target_predictions:
                # Concurrency double check: check if already has terminal outcome
                existing = self._store.get_outcome(pred.prediction_id)
                if existing is not None and existing.status != ValidationStatus.PENDING:
                    outcomes.append(existing)
                    skipped += 1
                    if pending_only:
                        continue

                # Fetch candles with per-symbol failure isolation
                try:
                    raw_candles = self._candle_provider(
                        pred.symbol_id,
                        pred.market_id,
                        pred.predicted_at,
                        eval_as_of,
                    )
                except Exception as exc:
                    err_msg = (
                        f"Candle fetch failure for prediction {pred.prediction_id} "
                        f"({pred.symbol_id} on {pred.market_id}): {exc}"
                    )
                    logger.warning(err_msg)
                    errors.append(err_msg)
                    continue

                # Enforce strict look-ahead bias protection: never feed future candles past eval_as_of
                safe_candles = [c for c in raw_candles if c.timestamp <= eval_as_of]

                # Evaluate outcome
                try:
                    if dry_run:
                        outcome = evaluate_prediction_outcome(
                            pred,
                            safe_candles,
                            as_of=eval_as_of,
                            config=self._config,
                        )
                    else:
                        outcome = self._service.evaluate_prediction(
                            pred.prediction_id,
                            safe_candles,
                            as_of=eval_as_of,
                        )

                    outcomes.append(outcome)
                    if outcome.status != ValidationStatus.PENDING:
                        newly_evaluated += 1
                except Exception as exc:
                    err_msg = (
                        f"Evaluation failure for prediction {pred.prediction_id} "
                        f"({pred.symbol_id}): {exc}"
                    )
                    logger.warning(err_msg)
                    errors.append(err_msg)

            duration = time.monotonic() - start_time

            return BatchValidationRunResult(
                as_of=eval_as_of,
                storage_dir=storage_dir_str,
                total_predictions=total_predictions,
                due_predictions=due_count,
                evaluated_count=len(outcomes),
                newly_evaluated_count=newly_evaluated,
                skipped_count=skipped,
                dry_run=dry_run,
                duration_seconds=duration,
                outcomes=tuple(outcomes),
                errors=tuple(errors),
            )
