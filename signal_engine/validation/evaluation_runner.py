"""Explicitly callable evaluation runner for due predictions against realized market data."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from market_data.models.candle import Candle
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus

if TYPE_CHECKING:
    from prediction_validation.contracts.prediction import PredictionRecord
    from prediction_validation.engine.service import PredictionValidationService

CandleProvider = Callable[[str, str, datetime, datetime], Sequence[Candle]]


class PredictionEvaluationRunner:
    """Explicitly callable runner that evaluates due predictions against realized market data."""

    def __init__(
        self,
        *,
        validation_service: PredictionValidationService,
        candle_provider: CandleProvider,
    ) -> None:
        self._validation_service = validation_service
        self._candle_provider = candle_provider

    @property
    def validation_service(self) -> PredictionValidationService:
        return self._validation_service

    def get_due_predictions(
        self,
        *,
        as_of: datetime,
        pending_only: bool = True,
    ) -> tuple[PredictionRecord, ...]:
        """Return all predictions that are due at or before as_of.

        If pending_only is True, excludes predictions that already have a terminal outcome.
        """
        all_preds = self._validation_service.store.list_predictions()
        due: list[PredictionRecord] = []
        for pred in all_preds:
            if pending_only:
                outcome = self._validation_service.store.get_outcome(pred.prediction_id)
                if outcome is not None and outcome.status != ValidationStatus.PENDING:
                    continue
            if as_of >= pred.validation_due_at:
                due.append(pred)
        return tuple(due)

    def evaluate_due_predictions(
        self,
        *,
        as_of: datetime | None = None,
        pending_only: bool = False,
    ) -> tuple[ValidationOutcomeRecord, ...]:
        """Evaluate due predictions as of the specified timestamp.

        Ensures candles with timestamp > as_of are filtered to prevent LookAheadValidationError.
        Never overwrites existing terminal outcomes. If a prediction is already validated,
        its existing terminal outcome is returned without re-evaluation.
        """
        eval_as_of = as_of if as_of is not None else datetime.now(UTC)
        due_predictions = self.get_due_predictions(as_of=eval_as_of, pending_only=pending_only)

        outcomes: list[ValidationOutcomeRecord] = []
        for pred in due_predictions:
            # Re-check existing outcome to ensure strict terminal immutability
            existing = self._validation_service.store.get_outcome(pred.prediction_id)
            if existing is not None and existing.status != ValidationStatus.PENDING:
                outcomes.append(existing)
                continue

            # Fetch candles from provider
            raw_candles = self._candle_provider(
                pred.symbol_id,
                pred.market_id,
                pred.predicted_at,
                eval_as_of,
            )

            # Filter for look-ahead safety: only candles at or before as_of
            safe_candles = [c for c in raw_candles if c.timestamp <= eval_as_of]

            outcome = self._validation_service.evaluate_prediction(
                pred.prediction_id,
                safe_candles,
                as_of=eval_as_of,
            )
            outcomes.append(outcome)

        return tuple(outcomes)
