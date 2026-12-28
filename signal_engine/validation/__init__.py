"""Validation package exports."""

from __future__ import annotations

from signal_engine.exceptions import SignalValidationError
from signal_engine.validation.evaluation_runner import CandleProvider, PredictionEvaluationRunner
from signal_engine.validation.prediction_bridge import (
    DEFAULT_VALIDATION_HORIZONS,
    HorizonConfig,
    PredictionValidationListener,
    bridge_signal_to_predictions,
    extract_expected_move_pct,
    extract_reference_price,
    extract_target_price,
    parse_timeframe_to_timedelta,
)
from signal_engine.validation.validation_result import SignalValidationResult
from signal_engine.validation.validator import SignalValidator

__all__ = [
    "DEFAULT_VALIDATION_HORIZONS",
    "CandleProvider",
    "HorizonConfig",
    "PredictionEvaluationRunner",
    "PredictionValidationListener",
    "SignalValidationError",
    "SignalValidationResult",
    "SignalValidator",
    "bridge_signal_to_predictions",
    "extract_expected_move_pct",
    "extract_reference_price",
    "extract_target_price",
    "parse_timeframe_to_timedelta",
]
