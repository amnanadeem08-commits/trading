"""Bridge between Signal Engine and Prediction Outcome Validation.

Maps ExplainableSignals to deterministic PredictionRecords and provides an
EventBus listener for auto-logging predictions upon acceptance.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from events.event_bus import EventBus
from events.event_types import DomainEvent, EventType
from models.decision import DecisionState
from models.events import PredictionCreatedEvent
from models.prediction import SignalDirection
from prediction_validation.contracts.prediction import PredictionRecord

if TYPE_CHECKING:
    from models.signal import ExplainableSignal
    from prediction_validation.engine.service import PredictionValidationService
    from signal_engine.registry.signal_registry import SignalRegistry

_TIMEFRAME_TO_TIMEDELTA: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "3m": timedelta(minutes=3),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "2h": timedelta(hours=2),
    "4h": timedelta(hours=4),
    "6h": timedelta(hours=6),
    "8h": timedelta(hours=8),
    "12h": timedelta(hours=12),
    "1d": timedelta(days=1),
    "1w": timedelta(weeks=1),
}


@dataclass(frozen=True)
class HorizonConfig:
    """Evaluation horizon specification with label tag and wall-clock duration."""

    tag: str
    duration: timedelta


DEFAULT_VALIDATION_HORIZONS: tuple[HorizonConfig, ...] = (
    HorizonConfig(tag="1h", duration=timedelta(hours=1)),
    HorizonConfig(tag="4h", duration=timedelta(hours=4)),
    HorizonConfig(tag="24h", duration=timedelta(hours=24)),
)


def parse_timeframe_to_timedelta(timeframe: str) -> timedelta | None:
    """Parse standardized timeframe string to timedelta duration, or None if unsupported."""
    return _TIMEFRAME_TO_TIMEDELTA.get(timeframe.strip().lower())


def extract_reference_price(signal: ExplainableSignal) -> float | None:
    """Extract a positive reference price from signal indicator values or context.

    Returns None if no positive price is found.
    """
    candidates = (
        "reference_price",
        "price",
        "close",
        "last",
        "current_price",
        "entry_price",
        "open",
    )
    for key in candidates:
        val = signal.indicator_values.get(key)
        if val is not None:
            try:
                price = float(val)
                if price > 0.0:
                    return price
            except (ValueError, TypeError):
                continue
    return None


def extract_target_price(signal: ExplainableSignal) -> float | None:
    """Extract take-profit target price if explicitly present in indicator values.

    Never extracts from signal.invalidation, which represents stop-loss levels.
    """
    candidates = (
        "predicted_target",
        "target_price",
        "take_profit",
        "tp",
        "target",
    )
    for key in candidates:
        val = signal.indicator_values.get(key)
        if val is not None:
            try:
                price = float(val)
                if price > 0.0:
                    return price
            except (ValueError, TypeError):
                continue
    return None


def extract_expected_move_pct(signal: ExplainableSignal) -> float | None:
    """Extract expected price movement percentage if present."""
    candidates = (
        "expected_move_pct",
        "expected_move",
        "target_move_pct",
    )
    for key in candidates:
        val = signal.indicator_values.get(key)
        if val is not None:
            try:
                return float(val)
            except (ValueError, TypeError):
                continue
    return None


def bridge_signal_to_predictions(
    signal: ExplainableSignal,
    *,
    timeframe: str = "1h",
    reference_price: float | None = None,
    horizons: Sequence[HorizonConfig] = DEFAULT_VALIDATION_HORIZONS,
) -> tuple[PredictionRecord, ...]:
    """Deterministically map an ExplainableSignal to multi-horizon PredictionRecords.

    Bypasses non-directional signals (HOLD), unparseable timeframes, or missing
    reference prices cleanly without throwing exceptions.
    """
    if signal.decision == DecisionState.BUY:
        direction = SignalDirection.BUY
    elif signal.decision == DecisionState.SELL:
        direction = SignalDirection.SELL
    else:
        # HOLD signals are not directional predictions per PredictionRecord validator
        return ()

    bar_interval = parse_timeframe_to_timedelta(timeframe)
    if bar_interval is None or bar_interval.total_seconds() <= 0:
        return ()

    ref_price = reference_price if reference_price is not None else extract_reference_price(signal)
    if ref_price is None or ref_price <= 0.0:
        return ()

    model_ref = (
        signal.provenance.strategy_version
        if signal.provenance and signal.provenance.strategy_version
        else signal.decision_source.value
    )
    target_price = extract_target_price(signal)
    expected_move = extract_expected_move_pct(signal)

    predictions: list[PredictionRecord] = []
    for horizon in horizons:
        horizon_seconds = horizon.duration.total_seconds()
        bar_seconds = bar_interval.total_seconds()
        bars = max(1, round(horizon_seconds / bar_seconds))
        validation_due_at = signal.created_at + (bar_interval * bars)

        prediction_id = f"pred_{signal.signal_id}_{horizon.tag}"
        pred = PredictionRecord(
            prediction_id=prediction_id,
            signal_id=signal.signal_id,
            symbol_id=signal.symbol_id,
            market_id=signal.market_id,
            timeframe=timeframe,
            predicted_at=signal.created_at,
            prediction_horizon_bars=bars,
            validation_due_at=validation_due_at,
            predicted_direction=direction,
            predicted_target=target_price,
            expected_move_pct=expected_move,
            confidence=signal.confidence,
            model_reference=model_ref,
            reference_price=ref_price,
            recorded_at=signal.created_at,
        )
        predictions.append(pred)

    return tuple(predictions)


class PredictionValidationListener:
    """Listens for PredictionCreatedEvent on EventBus and auto-logs predictions."""

    def __init__(
        self,
        *,
        validation_service: PredictionValidationService,
        registry: SignalRegistry,
        event_bus: EventBus,
        default_timeframe: str = "1h",
        horizons: Sequence[HorizonConfig] = DEFAULT_VALIDATION_HORIZONS,
    ) -> None:
        self._validation_service = validation_service
        self._registry = registry
        self._event_bus = event_bus
        self._default_timeframe = default_timeframe
        self._horizons = tuple(horizons)
        self._subscription_id: str | None = None

    @property
    def is_listening(self) -> bool:
        """Return True if currently subscribed to the event bus."""
        return self._subscription_id is not None

    def start(self) -> None:
        """Subscribe to EventType.PREDICTION_CREATED on the event bus."""
        if self._subscription_id is None:
            self._subscription_id = self._event_bus.subscribe(
                EventType.PREDICTION_CREATED,
                self.handle_event,
            )

    def stop(self) -> None:
        """Unsubscribe from the event bus."""
        if self._subscription_id is not None:
            self._event_bus.unsubscribe(self._subscription_id)
            self._subscription_id = None

    def handle_event(self, event: DomainEvent) -> tuple[PredictionRecord, ...]:
        """Process event, retrieve signal from registry, bridge, and record in store."""
        if not isinstance(event, PredictionCreatedEvent):
            return ()

        try:
            record = self._registry.get(event.signal_id)
            signal = record.signal
        except Exception:
            return ()

        predictions = bridge_signal_to_predictions(
            signal,
            timeframe=self._default_timeframe,
            horizons=self._horizons,
        )
        recorded: list[PredictionRecord] = []
        for pred in predictions:
            recorded_record = self._validation_service.record_prediction(pred)
            recorded.append(recorded_record)
        return tuple(recorded)
