"""Integration tests for Signal Engine to Prediction Outcome Validation loop.

Verifies:
- End-to-end signal lifecycle emission -> listener bridge -> prediction store
- Evaluation runner evaluating due predictions against realized market candles
- Look-ahead safety masking
- Missing data (INSUFFICIENT_DATA / EXPIRED) handling
- Idempotency and terminal outcome immutability
- Full validation summary integration
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from events import EventBus, reset_event_bus
from market_data.models.candle import Candle
from models.decision import DecisionState
from models.signal import ExplainableSignal, InvalidationRule
from prediction_validation import PredictionValidationService
from prediction_validation.contracts.config import PredictionValidationConfig
from prediction_validation.contracts.outcome import ValidationStatus
from signal_engine import (
    PredictionEvaluationRunner,
    PredictionValidationListener,
    SignalAssembler,
    SignalLifecycleService,
    SignalRegistry,
)
from tests.signal_helpers import make_assembly_request


@pytest.fixture(autouse=True)
def _reset_bus() -> None:
    reset_event_bus()
    yield
    reset_event_bus()


def _make_signal(
    *,
    signal_id: str,
    decision: DecisionState,
    symbol_id: str = "BTC/USDT",
    market_id: str = "crypto:binance",
    reference_price: float = 100.0,
    confidence: float = 0.8,
    created_at: datetime,
) -> ExplainableSignal:
    req = make_assembly_request(
        signal_id=signal_id,
        symbol_id=symbol_id,
        market_id=market_id,
        decision=decision,
        confidence=confidence,
        indicator_values={"close": reference_price, "rsi_14": 55.0},
        invalidation=InvalidationRule(condition="Stop loss", price_level=90.0),
    )
    sig = SignalAssembler().assemble(req)
    return sig.model_copy(update={"created_at": created_at})


def _make_candle(
    *,
    index: int,
    symbol_id: str,
    dataset_id: str,
    timestamp: datetime,
    close: float,
) -> Candle:
    return Candle(
        record_id=f"c-{symbol_id}-{index}",
        dataset_id=dataset_id,
        symbol_id=symbol_id,
        timestamp=timestamp,
        open=close,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=100.0,
        sequence=index,
    )


@pytest.mark.integration
def test_end_to_end_signal_lifecycle_to_validated_outcomes() -> None:
    bus = EventBus()
    registry = SignalRegistry()
    lifecycle = SignalLifecycleService(registry=registry, event_bus=bus)
    validation_service = PredictionValidationService()

    listener = PredictionValidationListener(
        validation_service=validation_service,
        registry=registry,
        event_bus=bus,
        default_timeframe="1h",
    )
    listener.start()

    start_time = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    # 1. Register BUY signal at ref_price 100.0
    buy_signal = _make_signal(
        signal_id="sig-buy-loop",
        decision=DecisionState.BUY,
        reference_price=100.0,
        created_at=start_time,
    )
    lifecycle.register_signal(buy_signal)

    # 2. Register SELL signal at ref_price 200.0
    sell_signal = _make_signal(
        signal_id="sig-sell-loop",
        decision=DecisionState.SELL,
        reference_price=200.0,
        created_at=start_time,
    )
    lifecycle.register_signal(sell_signal)

    # Verify predictions in store: 3 horizons per signal = 6 total
    predictions = validation_service.store.list_predictions()
    assert len(predictions) == 6

    # 3. Setup CandleProvider returning hourly candles
    # BTC/USDT price moves to 105.0 at 11:00 (BUY is correct)
    # and 195.0 for SELL (SELL is correct)
    candles_db: dict[str, list[Candle]] = {
        "BTC/USDT": [
            _make_candle(
                index=0,
                symbol_id="BTC/USDT",
                dataset_id="crypto:binance",
                timestamp=start_time,
                close=100.0,
            ),
            _make_candle(
                index=1,
                symbol_id="BTC/USDT",
                dataset_id="crypto:binance",
                timestamp=start_time + timedelta(hours=1),
                close=105.0,  # > 100 -> BUY correct
            ),
            _make_candle(
                index=2,
                symbol_id="BTC/USDT",
                dataset_id="crypto:binance",
                timestamp=start_time + timedelta(hours=4),
                close=110.0,
            ),
        ]
    }

    def mock_candle_provider(
        symbol_id: str,
        market_id: str,
        start: datetime,
        end: datetime,
    ) -> list[Candle]:
        return candles_db.get(symbol_id, [])

    runner = PredictionEvaluationRunner(
        validation_service=validation_service,
        candle_provider=mock_candle_provider,
    )

    # 4. Check as_of before due time: nothing evaluated
    premature_as_of = start_time + timedelta(minutes=30)
    due_premature = runner.get_due_predictions(as_of=premature_as_of)
    assert len(due_premature) == 0

    # 5. Check as_of at 1h due time (11:00)
    as_of_1h = start_time + timedelta(hours=1)
    due_1h = runner.get_due_predictions(as_of=as_of_1h)
    # The two 1h predictions are due
    assert len(due_1h) == 2
    due_ids = {p.prediction_id for p in due_1h}
    assert due_ids == {"pred_sig-buy-loop_1h", "pred_sig-sell-loop_1h"}

    outcomes_1h = runner.evaluate_due_predictions(as_of=as_of_1h)
    assert len(outcomes_1h) == 2

    # Find the buy outcome
    buy_outcome = next(o for o in outcomes_1h if o.prediction_id == "pred_sig-buy-loop_1h")
    assert buy_outcome.status == ValidationStatus.VALIDATED
    assert buy_outcome.actual_price == 105.0
    assert buy_outcome.is_directionally_correct is True

    # Find the sell outcome (actual price is 105.0, ref is 200.0 -> 105 < 200 -> SELL correct!)
    sell_outcome = next(o for o in outcomes_1h if o.prediction_id == "pred_sig-sell-loop_1h")
    assert sell_outcome.status == ValidationStatus.VALIDATED
    assert sell_outcome.actual_price == 105.0
    assert sell_outcome.is_directionally_correct is True

    # Outcomes are recorded in store
    assert len(validation_service.store.list_outcomes()) == 2


@pytest.mark.integration
def test_evaluation_runner_look_ahead_safety_masks_future_candles() -> None:
    validation_service = PredictionValidationService()
    start_time = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    # Directly record 1h prediction due at 11:00
    signal = _make_signal(
        signal_id="sig-lookahead",
        decision=DecisionState.BUY,
        reference_price=100.0,
        created_at=start_time,
    )
    from signal_engine import bridge_signal_to_predictions

    preds = bridge_signal_to_predictions(signal, timeframe="1h")
    p1 = preds[0]  # 1h due at 11:00
    validation_service.record_prediction(p1)

    eval_as_of = start_time + timedelta(hours=1)  # 11:00

    # Provider inadvertently returns candles past eval_as_of (e.g. 12:00, 13:00)
    future_candles = [
        _make_candle(
            index=1,
            symbol_id="BTC/USDT",
            dataset_id="crypto:binance",
            timestamp=eval_as_of,
            close=102.0,
        ),
        _make_candle(
            index=2,
            symbol_id="BTC/USDT",
            dataset_id="crypto:binance",
            timestamp=eval_as_of + timedelta(hours=1),  # 12:00 (future!)
            close=108.0,
        ),
    ]

    def raw_provider(symbol: str, market: str, s: datetime, e: datetime) -> list[Candle]:
        return future_candles

    runner = PredictionEvaluationRunner(
        validation_service=validation_service,
        candle_provider=raw_provider,
    )

    # Runner filters out the 12:00 candle before calling evaluator,
    # preventing LookAheadValidationError and resolving properly against 11:00 candle
    outcomes = runner.evaluate_due_predictions(as_of=eval_as_of)
    assert len(outcomes) == 1
    assert outcomes[0].status == ValidationStatus.VALIDATED
    assert outcomes[0].actual_price == 102.0


@pytest.mark.integration
def test_evaluation_runner_insufficient_data_and_expired() -> None:
    config = PredictionValidationConfig(max_wait_after_due=timedelta(hours=5))
    validation_service = PredictionValidationService(config=config)
    start_time = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    signal = _make_signal(
        signal_id="sig-missing",
        decision=DecisionState.BUY,
        reference_price=100.0,
        created_at=start_time,
    )
    from signal_engine import bridge_signal_to_predictions

    p1 = bridge_signal_to_predictions(signal, timeframe="1h")[0]  # due 11:00
    validation_service.record_prediction(p1)

    # Provider has no candles
    def empty_provider(sym: str, mkt: str, s: datetime, e: datetime) -> list[Candle]:
        return []

    runner = PredictionEvaluationRunner(
        validation_service=validation_service,
        candle_provider=empty_provider,
    )

    # Case A: at 12:00 (1h after due, < 5h max wait) -> INSUFFICIENT_DATA
    as_of_gap = start_time + timedelta(hours=2)
    outcomes_gap = runner.evaluate_due_predictions(as_of=as_of_gap)
    assert len(outcomes_gap) == 1
    assert outcomes_gap[0].status == ValidationStatus.INSUFFICIENT_DATA

    # Re-evaluating does not fail and returns existing terminal outcome
    outcomes_re = runner.evaluate_due_predictions(as_of=as_of_gap)
    assert len(outcomes_re) == 1
    assert outcomes_re[0].status == ValidationStatus.INSUFFICIENT_DATA

    # Case B: New prediction tested after max_wait_after_due (due 11:00, as_of 17:00) -> EXPIRED
    signal_exp = _make_signal(
        signal_id="sig-exp",
        decision=DecisionState.BUY,
        reference_price=100.0,
        created_at=start_time,
    )
    p_exp = bridge_signal_to_predictions(signal_exp, timeframe="1h")[0]
    validation_service.record_prediction(p_exp)

    as_of_expired = start_time + timedelta(hours=1) + timedelta(hours=6)  # 17:00
    outcomes_exp = runner.evaluate_due_predictions(as_of=as_of_expired)
    exp_record = next(o for o in outcomes_exp if o.prediction_id == p_exp.prediction_id)
    assert exp_record.status == ValidationStatus.EXPIRED


@pytest.mark.integration
def test_evaluation_runner_terminal_outcomes_are_strictly_immutable() -> None:
    validation_service = PredictionValidationService()
    start_time = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    signal = _make_signal(
        signal_id="sig-immutable",
        decision=DecisionState.BUY,
        reference_price=100.0,
        created_at=start_time,
    )
    from signal_engine import bridge_signal_to_predictions

    p1 = bridge_signal_to_predictions(signal, timeframe="1h")[0]
    validation_service.record_prediction(p1)

    due_time = start_time + timedelta(hours=1)
    candles = [
        _make_candle(
            index=1,
            symbol_id="BTC/USDT",
            dataset_id="crypto:binance",
            timestamp=due_time,
            close=105.0,
        )
    ]

    def provider(s: str, m: str, st: datetime, en: datetime) -> list[Candle]:
        return candles

    runner = PredictionEvaluationRunner(
        validation_service=validation_service,
        candle_provider=provider,
    )

    # First evaluation: validated at 105.0
    first_run = runner.evaluate_due_predictions(as_of=due_time)
    assert first_run[0].status == ValidationStatus.VALIDATED
    assert first_run[0].actual_price == 105.0

    # Mutate candles to 50.0 (bearish) and rerun: must NOT overwrite original terminal outcome
    candles[0] = _make_candle(
        index=1,
        symbol_id="BTC/USDT",
        dataset_id="crypto:binance",
        timestamp=due_time,
        close=50.0,
    )
    second_run = runner.evaluate_due_predictions(as_of=due_time + timedelta(hours=1))
    assert len(second_run) == 1
    assert second_run[0].status == ValidationStatus.VALIDATED
    assert second_run[0].actual_price == 105.0  # Kept unchanged!
