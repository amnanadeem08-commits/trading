"""Deterministic prediction outcome validation foundation (V1.3).

Disclaimer: validation metrics measure historical prediction accuracy for research
and learning only. They are **not** financial advice and do not guarantee future
performance.
"""

from __future__ import annotations

from prediction_validation.contracts import (
    ConfidenceCalibrationBucket,
    PredictionRecord,
    PredictionValidationConfig,
    PredictionValidationSummary,
    ValidationOutcomeRecord,
    ValidationStatus,
)
from prediction_validation.engine import (
    BatchValidationOrchestrator,
    BatchValidationRunResult,
    CandleProvider,
    CorruptedRecordInfo,
    FilePredictionValidationStore,
    PredictionValidationService,
    PredictionValidationStore,
    StorageProcessLock,
    compute_prediction_validation_summary,
    evaluate_prediction_outcome,
)
from prediction_validation.exceptions import (
    LookAheadValidationError,
    PredictionImmutableError,
    PredictionNotFoundError,
    PredictionValidationError,
    PredictionValidationStorageLockError,
)
from prediction_validation.reporting import (
    HorizonScorecard,
    MarketScorecard,
    SourceScorecard,
    ValidationScorecard,
    ValidationScorecardGenerator,
)

__all__ = [
    "BatchValidationOrchestrator",
    "BatchValidationRunResult",
    "CandleProvider",
    "ConfidenceCalibrationBucket",
    "CorruptedRecordInfo",
    "FilePredictionValidationStore",
    "HorizonScorecard",
    "LookAheadValidationError",
    "MarketScorecard",
    "PredictionImmutableError",
    "PredictionNotFoundError",
    "PredictionRecord",
    "PredictionValidationConfig",
    "PredictionValidationError",
    "PredictionValidationService",
    "PredictionValidationStorageLockError",
    "PredictionValidationStore",
    "PredictionValidationSummary",
    "SourceScorecard",
    "StorageProcessLock",
    "ValidationOutcomeRecord",
    "ValidationScorecard",
    "ValidationScorecardGenerator",
    "ValidationStatus",
    "compute_prediction_validation_summary",
    "evaluate_prediction_outcome",
]
