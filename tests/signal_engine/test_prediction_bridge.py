"""Focused unit tests for prediction bridge and event bus listener."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from events import EventBus, reset_event_bus
from models.decision import DecisionState
from models.prediction import SignalDirection
from models.signal import ExplainableSignal, InvalidationRule
from prediction_validation.engine.service import PredictionValidationService
from prediction_validation.engine.store import PredictionValidationStore
from signal_engine import (
    PredictionValidationListener,
    SignalAssembler,
    SignalLifecycleService,
    SignalRegistry,
    bridge_signal_to_predictions,
)
from tests.signal_helpers import make_assembly_request


@pytest.fixture(autouse=True)
def _reset_bus() -> None:
    reset_event_bus()
    yield
    reset_event_bus()


def _build_signal(
    *,
    signal_id: str = "sig-bridge-1",
    decision: DecisionState = DecisionState.BUY,
    reference_price: float | None = 100.0,
    confidence: float = 0.8,
    extra_indicators: dict[str, object] | None = None,
    created_at: datetime | None = None,
    stop_loss_price: float | None = 90.0,
) -> ExplainableSignal:
    indicators: dict[str, object] = {"rsi_14": 62.0}
    if reference_price is not None:
        indicators["close"] = reference_price
    if extra_indicators:
        indicators.update(extra_indicators)

    invalidation = InvalidationRule(
        condition="Break of structure",
        price_level=stop_loss_price,
    )

    req = make_assembly_request(
        signal_id=signal_id,
        decision=decision,
        confidence=confidence,
        indicator_values=indicators,
        invalidation=invalidation,
    )
    signal = SignalAssembler().assemble(req)
    if created_at is not None:
        signal = signal.model_copy(update={"created_at": created_at})
    return signal


@pytest.mark.unit
def test_bridge_maps_directional_signals_across_default_horizons() -> None:
    base_time = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    signal = _build_signal(
        signal_id="sig-buy-001",
        decision=DecisionState.BUY,
        reference_price=105.5,
        confidence=0.85,
        created_at=base_time,
    )

    preds = bridge_signal_to_predictions(signal, timeframe="1h")
    assert len(preds) == 3

    p1, p4, p24 = preds
    assert p1.prediction_id == "pred_sig-buy-001_1h"
    assert p1.signal_id == "sig-buy-001"
    assert p1.symbol_id == "BTC/USDT"
    assert p1.market_id == "crypto:binance"
    assert p1.timeframe == "1h"
    assert p1.predicted_direction == SignalDirection.BUY
    assert p1.reference_price == 105.5
    assert p1.confidence == 0.85
    assert p1.prediction_horizon_bars == 1
    assert p1.validation_due_at == base_time + timedelta(hours=1)
    assert p1.recorded_at == base_time

    assert p4.prediction_id == "pred_sig-buy-001_4h"
    assert p4.prediction_horizon_bars == 4
    assert p4.validation_due_at == base_time + timedelta(hours=4)

    assert p24.prediction_id == "pred_sig-buy-001_24h"
    assert p24.prediction_horizon_bars == 24
    assert p24.validation_due_at == base_time + timedelta(hours=24)


@pytest.mark.unit
def test_bridge_calculates_bars_for_sub_hourly_timeframe() -> None:
    base_time = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    signal = _build_signal(
        signal_id="sig-15m",
        decision=DecisionState.SELL,
        reference_price=200.0,
        confidence=0.7,
        created_at=base_time,
    )

    preds = bridge_signal_to_predictions(signal, timeframe="15m")
    assert len(preds) == 3

    p1, p4, p24 = preds
    # 1h = 4 x 15m bars
    assert p1.prediction_horizon_bars == 4
    assert p1.validation_due_at == base_time + timedelta(hours=1)

    # 4h = 16 x 15m bars
    assert p4.prediction_horizon_bars == 16
    assert p4.validation_due_at == base_time + timedelta(hours=4)

    # 24h = 96 x 15m bars
    assert p24.prediction_horizon_bars == 96
    assert p24.validation_due_at == base_time + timedelta(hours=24)


@pytest.mark.unit
def test_bridge_bypasses_hold_decision_cleanly() -> None:
    signal = _build_signal(
        signal_id="sig-hold",
        decision=DecisionState.HOLD,
        reference_price=100.0,
    )
    preds = bridge_signal_to_predictions(signal, timeframe="1h")
    assert preds == ()


@pytest.mark.unit
def test_bridge_skips_when_reference_price_missing_or_invalid() -> None:
    # Missing reference price
    signal_no_price = _build_signal(
        signal_id="sig-no-price",
        decision=DecisionState.BUY,
        reference_price=None,
    )
    assert bridge_signal_to_predictions(signal_no_price, timeframe="1h") == ()

    # Non-positive reference price
    signal_zero_price = _build_signal(
        signal_id="sig-zero-price",
        decision=DecisionState.BUY,
        reference_price=0.0,
    )
    assert bridge_signal_to_predictions(signal_zero_price, timeframe="1h") == ()

    signal_neg_price = _build_signal(
        signal_id="sig-neg-price",
        decision=DecisionState.BUY,
        reference_price=-10.0,
    )
    assert bridge_signal_to_predictions(signal_neg_price, timeframe="1h") == ()


@pytest.mark.unit
def test_bridge_skips_when_timeframe_unsupported() -> None:
    signal = _build_signal(
        signal_id="sig-bad-tf",
        decision=DecisionState.BUY,
        reference_price=100.0,
    )
    assert bridge_signal_to_predictions(signal, timeframe="unknown_tf") == ()
    assert bridge_signal_to_predictions(signal, timeframe="") == ()


@pytest.mark.unit
def test_bridge_never_maps_stop_loss_to_predicted_target() -> None:
    # invalidation has stop loss at 90.0, but no take-profit target in indicator values
    signal_with_stop = _build_signal(
        signal_id="sig-stop-only",
        decision=DecisionState.BUY,
        reference_price=100.0,
        stop_loss_price=90.0,
    )
    preds = bridge_signal_to_predictions(signal_with_stop, timeframe="1h")
    assert len(preds) == 3
    for p in preds:
        assert p.predicted_target is None

    # explicit take-profit in indicator values should be mapped
    signal_with_target = _build_signal(
        signal_id="sig-target",
        decision=DecisionState.BUY,
        reference_price=100.0,
        stop_loss_price=90.0,
        extra_indicators={"target_price": 120.0, "expected_move_pct": 20.0},
    )
    preds_target = bridge_signal_to_predictions(signal_with_target, timeframe="1h")
    assert len(preds_target) == 3
    for p in preds_target:
        assert p.predicted_target == 120.0
        assert p.expected_move_pct == 20.0


@pytest.mark.unit
def test_bridge_idempotency_same_signal_yields_identical_records() -> None:
    base_time = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
    signal = _build_signal(
        signal_id="sig-idem",
        decision=DecisionState.BUY,
        reference_price=100.0,
        created_at=base_time,
    )

    preds1 = bridge_signal_to_predictions(signal, timeframe="1h")
    preds2 = bridge_signal_to_predictions(signal, timeframe="1h")

    assert preds1 == preds2
    assert preds1[0].prediction_id == preds2[0].prediction_id
    assert preds1[0].recorded_at == preds2[0].recorded_at

    # Record into store twice without error
    store = PredictionValidationStore()
    stored1 = store.record_prediction(preds1[0])
    stored2 = store.record_prediction(preds2[0])
    assert stored1 == stored2
    assert len(store.list_predictions()) == 1


@pytest.mark.unit
def test_listener_subscribes_and_records_from_lifecycle_service() -> None:
    bus = EventBus()
    registry = SignalRegistry()
    service = SignalLifecycleService(registry=registry, event_bus=bus)
    validation_service = PredictionValidationService()

    listener = PredictionValidationListener(
        validation_service=validation_service,
        registry=registry,
        event_bus=bus,
        default_timeframe="1h",
    )
    assert not listener.is_listening
    listener.start()
    assert listener.is_listening

    # Register directional signal via lifecycle service
    signal = _build_signal(
        signal_id="sig-live-001",
        decision=DecisionState.BUY,
        reference_price=150.0,
        confidence=0.9,
    )
    record = service.register_signal(signal)
    assert record.signal_id == "sig-live-001"

    # Verify predictions were auto-recorded into validation store
    stored_preds = validation_service.store.list_predictions()
    assert len(stored_preds) == 3
    pred_ids = {p.prediction_id for p in stored_preds}
    assert pred_ids == {
        "pred_sig-live-001_1h",
        "pred_sig-live-001_4h",
        "pred_sig-live-001_24h",
    }

    # Stop listener and verify no further processing
    listener.stop()
    assert not listener.is_listening
