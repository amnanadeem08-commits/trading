"""Unit tests for PredictionEvaluationRunner in signal_engine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from market_data.models.candle import Candle
from models.prediction import SignalDirection
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus
from prediction_validation.contracts.prediction import PredictionRecord
from signal_engine.validation.evaluation_runner import PredictionEvaluationRunner


def _make_prediction(pred_id: str, due_at: datetime) -> PredictionRecord:
    t_pred = due_at - timedelta(hours=1)
    return PredictionRecord(
        prediction_id=pred_id,
        signal_id=f"sig-{pred_id}",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        predicted_at=t_pred,
        prediction_horizon_bars=1,
        validation_due_at=due_at,
        predicted_direction=SignalDirection.BUY,
        predicted_target=105.0,
        expected_move_pct=5.0,
        confidence=0.8,
        model_reference="test_model",
        reference_price=100.0,
    )


def test_evaluation_runner_get_due_predictions() -> None:
    t1 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)

    p1 = _make_prediction("p1", t1)
    p2 = _make_prediction("p2", t2)

    mock_service = MagicMock()
    mock_service.store.list_predictions.return_value = (p1, p2)
    mock_service.store.get_outcome.return_value = None

    runner = PredictionEvaluationRunner(
        validation_service=mock_service,
        candle_provider=lambda s, m, st, et: (),
    )

    assert runner.validation_service is mock_service

    # As of 13:00, only p1 is due
    due_13 = runner.get_due_predictions(as_of=datetime(2026, 1, 1, 13, 0, tzinfo=UTC))
    assert len(due_13) == 1
    assert due_13[0].prediction_id == "p1"

    # If outcome already exists and is non-pending, excluded when pending_only=True
    mock_service.store.get_outcome.side_effect = lambda pid: (
        ValidationOutcomeRecord(
            validation_id="out-1",
            prediction_id="p1",
            status=ValidationStatus.VALIDATED,
            actual_price=105.0,
            actual_move_pct=5.0,
            is_directionally_correct=True,
            move_error=0.0,
            prediction_error_pct=0.0,
            validated_at=t1,
        )
        if pid == "p1"
        else None
    )

    due_pending = runner.get_due_predictions(
        as_of=datetime(2026, 1, 1, 15, 0, tzinfo=UTC),
        pending_only=True,
    )
    assert len(due_pending) == 1
    assert due_pending[0].prediction_id == "p2"


def test_evaluation_runner_evaluates_due_with_lookahead_filtering() -> None:
    t_due = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    p1 = _make_prediction("p1", t_due)

    mock_service = MagicMock()
    mock_service.store.list_predictions.return_value = (p1,)
    mock_service.store.get_outcome.return_value = None

    # Return candles including one lookahead candle after t_due
    c_due = Candle(
        record_id="c1",
        dataset_id="d1",
        symbol_id="BTC/USDT",
        timestamp=t_due,
        close=105.0,
    )
    c_future = Candle(
        record_id="c2",
        dataset_id="d1",
        symbol_id="BTC/USDT",
        timestamp=t_due + timedelta(hours=1),
        close=110.0,
    )

    mock_candle_provider = MagicMock(return_value=(c_due, c_future))

    runner = PredictionEvaluationRunner(
        validation_service=mock_service,
        candle_provider=mock_candle_provider,
    )

    mock_service.evaluate_prediction.return_value = ValidationOutcomeRecord(
        validation_id="out-1",
        prediction_id="p1",
        status=ValidationStatus.VALIDATED,
        actual_price=105.0,
        actual_move_pct=5.0,
        is_directionally_correct=True,
        move_error=0.0,
        prediction_error_pct=0.0,
        validated_at=t_due,
    )

    outcomes = runner.evaluate_due_predictions(as_of=t_due)
    assert len(outcomes) == 1

    # Verify candle_provider called with correct args
    mock_candle_provider.assert_called_once_with(
        "BTC/USDT",
        "crypto:binance",
        p1.predicted_at,
        t_due,
    )

    # Verify evaluate_prediction called with ONLY safe candles (c_due, NOT c_future)
    call_args = mock_service.evaluate_prediction.call_args
    passed_candles = call_args[0][1]
    assert len(passed_candles) == 1
    assert passed_candles[0] == c_due
