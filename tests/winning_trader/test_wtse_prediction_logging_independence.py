"""Unit and integration tests for WTSE decoupled prediction logging (TASK-WTSE-012).

Tests T-PRED-01 through T-PRED-07:
- T-PRED-01: Execution disabled (--execute-paper-trades=False) but forecast valid -> predictions recorded.
- T-PRED-02: Risk-rejected execution but forecast valid -> predictions recorded.
- T-PRED-03: WAIT and UNCERTAIN produce zero fabricated directional predictions.
- T-PRED-04: HOLD decision produces zero directional predictions.
- T-PRED-05: Deterministic multi-horizon IDs (1h, 4h, 24h) with correct validation due timestamps.
- T-PRED-06: Store idempotency & duplicate prevention on durable store.
- T-PRED-07: Calibrated probability mapping strictly from forecast provider; uncalibrated scores rejected.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
import pytest

from models.decision import DecisionState
from models.prediction import SignalDirection
from paper_trading import PaperMarketSessionClosedError, reset_paper_registry
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.file_store import FilePredictionValidationStore
from signal_engine.validation.prediction_bridge import DEFAULT_VALIDATION_HORIZONS
from tests.winning_trader.fixtures import make_bullish_candles
from winning_trader.contracts.decision import WTSEDecision
from winning_trader.ml.ml_provider_stub import MLStatus
from winning_trader.regime.regime_state import MarketRegime
from winning_trader.reporting.prediction_logging import (
    PredictionLoggingResult,
    extract_calibrated_probability,
    log_wtse_directional_predictions,
)
from scripts.run_wtse_forward_paper_trading import run_forward_campaign_batch


@pytest.fixture(autouse=True)
def _isolate_registry_state() -> None:
    reset_paper_registry()
    yield
    reset_paper_registry()


class _MockForecastEngine:
    """Mock WTSE engine that deterministically returns a predefined WTSEDecision."""

    def __init__(self, decision: WTSEDecision) -> None:
        self.decision = decision

    def analyze(self, **kwargs) -> WTSEDecision:
        return self.decision


def _make_sample_decision(
    *,
    decision_id: str = "wtse-test001",
    symbol: str = "BTC/USDT",
    market: str = "binance_spot",
    timestamp: datetime | None = None,
    decision_state: DecisionState = DecisionState.BUY,
    regime: MarketRegime = MarketRegime.BULLISH,
    entry_reference: float | None = 68000.0,
    take_profit_reference: float | None = 72000.0,
    stop_loss_reference: float | None = 66000.0,
    composite_score: float = 0.825,
    ml_status: str = "AVAILABLE",
    buy_prob: float = 0.784,
    sell_prob: float = 0.120,
    hold_prob: float = 0.096,
    model_name: str = "wtse_baseline_ml_model",
    model_version: str = "1.0.0",
) -> WTSEDecision:
    dt = timestamp if timestamp is not None else datetime(2026, 11, 10, 10, 0, 0, tzinfo=UTC)
    probs = {"BUY": buy_prob, "SELL": sell_prob, "HOLD": hold_prob} if ml_status == "AVAILABLE" else {}
    return WTSEDecision(
        decision_id=decision_id,
        symbol=symbol,
        market=market,
        timestamp=dt,
        regime=regime,
        strategy_id="strat-alpha-1",
        strategy_name="Sample Bullish Breakout",
        decision_state=decision_state,
        entry_reference=entry_reference,
        stop_loss_reference=stop_loss_reference,
        take_profit_reference=take_profit_reference,
        reward_to_risk=2.0,
        position_size=1.0,
        confidence=composite_score,  # Multi-factor composite score (NOT a probability)
        risk_verdict="approved",
        rejection_reasons=(),
        ml_status=MLStatus(ml_status),
        explanation="Sample test decision",
        data_quality_ok=True,
        metadata={
            "ml_prediction": {
                "status": ml_status,
                "model_name": model_name,
                "model_version": model_version,
                "direction": "BUY" if decision_state == DecisionState.BUY else "SELL",
                "confidence": buy_prob if decision_state == DecisionState.BUY else sell_prob,
                "probabilities": probs,
            }
        },
    )


def test_t_pred_01_execution_disabled_but_forecast_valid(tmp_path: Path) -> None:
    """T-PRED-01: Predictions recorded when paper execution is disabled (dry run)."""
    store = FilePredictionValidationStore(base_dir=tmp_path / "preds")
    dec = _make_sample_decision(
        decision_id="wtse-tpred01",
        decision_state=DecisionState.BUY,
        buy_prob=0.815,
        composite_score=0.92,
    )

    result = log_wtse_directional_predictions(dec, store=store)

    assert result.logged is True
    assert result.reason == "LOGGED_DIRECTIONAL"
    assert len(result.prediction_ids) == 3
    assert result.calibrated_probability == 0.815
    assert result.calibrated_probability != dec.confidence  # Proves ranker score was NOT used

    # Verify records in store
    stored = store.list_predictions()
    assert len(stored) == 3
    for p in stored:
        assert p.signal_id == "wtse-tpred01"
        assert p.predicted_direction == SignalDirection.BUY
        assert p.confidence == 0.815
        assert p.reference_price == 68000.0


def test_t_pred_02_risk_rejected_execution_preserves_prediction(tmp_path: Path) -> None:
    """T-PRED-02: Predictions recorded even when paper trading is risk-rejected."""
    store = FilePredictionValidationStore(base_dir=tmp_path / "preds")
    dec = _make_sample_decision(
        decision_id="wtse-tpred02",
        decision_state=DecisionState.BUY,
        buy_prob=0.742,
    )
    # Mark decision as risk rejected
    dec_rejected = dec.model_copy(
        update={
            "risk_verdict": "rejected",
            "rejection_reasons": ("Max portfolio risk exceeded",),
        }
    )

    result = log_wtse_directional_predictions(dec_rejected, store=store)

    assert result.logged is True
    assert result.reason == "LOGGED_DIRECTIONAL"
    assert len(result.prediction_ids) == 3
    assert result.calibrated_probability == 0.742

    stored = store.list_predictions()
    assert len(stored) == 3
    assert all(p.confidence == 0.742 for p in stored)


def test_t_pred_03_wait_and_uncertain_produce_zero_predictions(tmp_path: Path) -> None:
    """T-PRED-03: Strict non-fabrication for WAIT decisions and UNCERTAIN regimes."""
    store = FilePredictionValidationStore(base_dir=tmp_path / "preds")

    # Case A: WAIT decision in SIDEWAYS regime
    dec_wait = _make_sample_decision(
        decision_id="wtse-tpred03-wait",
        decision_state=DecisionState.WAIT,
        regime=MarketRegime.SIDEWAYS,
    )
    res_a = log_wtse_directional_predictions(dec_wait, store=store)
    assert res_a.logged is False
    assert res_a.reason == "SKIPPED_UNCERTAIN_OR_WAIT"
    assert len(res_a.prediction_ids) == 0

    # Case B: BUY decision in UNCERTAIN regime
    dec_unc = _make_sample_decision(
        decision_id="wtse-tpred03-unc",
        decision_state=DecisionState.BUY,
        regime=MarketRegime.UNCERTAIN,
    )
    res_b = log_wtse_directional_predictions(dec_unc, store=store)
    assert res_b.logged is False
    assert res_b.reason == "SKIPPED_UNCERTAIN_OR_WAIT"

    # Store must remain completely empty
    assert len(store.list_predictions()) == 0


def test_t_pred_04_hold_decision_produces_zero_predictions(tmp_path: Path) -> None:
    """T-PRED-04: Non-directional HOLD decisions are never logged as BUY or SELL."""
    store = FilePredictionValidationStore(base_dir=tmp_path / "preds")
    dec_hold = _make_sample_decision(
        decision_id="wtse-tpred04-hold",
        decision_state=DecisionState.HOLD,
        regime=MarketRegime.SIDEWAYS,
        composite_score=0.663,  # Identical to Batch #001 BTC scenario
    )

    res = log_wtse_directional_predictions(dec_hold, store=store)

    assert res.logged is False
    assert res.reason == "SKIPPED_NON_DIRECTIONAL_HOLD"
    assert len(res.prediction_ids) == 0
    assert len(store.list_predictions()) == 0


def test_t_pred_05_deterministic_multi_horizon_ids_and_due_dates(tmp_path: Path) -> None:
    """T-PRED-05: Multi-horizon IDs (1h, 4h, 24h) are deterministic and due dates match duration."""
    store = FilePredictionValidationStore(base_dir=tmp_path / "preds")
    ts = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)
    dec = _make_sample_decision(
        decision_id="wtse-tpred05",
        timestamp=ts,
        decision_state=DecisionState.BUY,
        buy_prob=0.765,
    )

    res = log_wtse_directional_predictions(dec, store=store, timeframe="1h")

    assert res.logged is True
    expected_ids = (
        "pred_wtse_wtse-tpred05_1h",
        "pred_wtse_wtse-tpred05_4h",
        "pred_wtse_wtse-tpred05_24h",
    )
    assert res.prediction_ids == expected_ids

    records = {p.prediction_id: p for p in store.list_predictions()}
    assert set(records.keys()) == set(expected_ids)

    # 1h horizon
    p1 = records["pred_wtse_wtse-tpred05_1h"]
    assert p1.prediction_horizon_bars == 1
    assert p1.validation_due_at == ts + timedelta(hours=1)

    # 4h horizon
    p4 = records["pred_wtse_wtse-tpred05_4h"]
    assert p4.prediction_horizon_bars == 4
    assert p4.validation_due_at == ts + timedelta(hours=4)

    # 24h horizon
    p24 = records["pred_wtse_wtse-tpred05_24h"]
    assert p24.prediction_horizon_bars == 24
    assert p24.validation_due_at == ts + timedelta(hours=24)


def test_t_pred_06_store_idempotency_and_duplicate_prevention(tmp_path: Path) -> None:
    """T-PRED-06: Repeated logging calls on the same decision are idempotent."""
    store_dir = tmp_path / "preds"
    store = FilePredictionValidationStore(base_dir=store_dir)
    dec = _make_sample_decision(
        decision_id="wtse-tpred06",
        decision_state=DecisionState.BUY,
        buy_prob=0.820,
    )

    # First call
    res1 = log_wtse_directional_predictions(dec, store=store)
    assert res1.logged is True
    assert len(res1.prediction_ids) == 3

    pred_file = store_dir / "predictions.jsonl"
    lines_run1 = [line.strip() for line in pred_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines_run1) == 3

    # Second call (idempotent replay)
    res2 = log_wtse_directional_predictions(dec, store=store)
    assert res2.logged is True
    assert res2.prediction_ids == res1.prediction_ids

    lines_run2 = [line.strip() for line in pred_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines_run2) == 3  # Zero duplicate lines appended


def test_t_pred_07_calibrated_probability_mapping_and_uncalibrated_rejection(tmp_path: Path) -> None:
    """T-PRED-07: Uses actual probabilities; cleanly rejects uncalibrated/unavailable models."""
    store = FilePredictionValidationStore(base_dir=tmp_path / "preds")

    # Case A: Valid SELL directional probability
    dec_sell = _make_sample_decision(
        decision_id="wtse-tpred07-sell",
        decision_state=DecisionState.SELL,
        sell_prob=0.835,
        composite_score=0.612,
    )
    prob, prov = extract_calibrated_probability(dec_sell)
    assert prob == 0.835
    assert prov == "wtse_baseline_ml_model:1.0.0:SELL"

    res_sell = log_wtse_directional_predictions(dec_sell, store=store)
    assert res_sell.logged is True
    assert res_sell.calibrated_probability == 0.835
    assert res_sell.calibrated_probability != dec_sell.confidence

    # Case B: ML model status is UNAVAILABLE (e.g. MLProviderStub)
    dec_unavail = _make_sample_decision(
        decision_id="wtse-tpred07-unavail",
        decision_state=DecisionState.BUY,
        ml_status="UNAVAILABLE",
        composite_score=0.75,
    )
    prob_un, prov_un = extract_calibrated_probability(dec_unavail)
    assert prob_un is None
    assert prov_un == "ml_status_UNAVAILABLE"

    res_unavail = log_wtse_directional_predictions(dec_unavail, store=store)
    assert res_unavail.logged is False
    assert "REJECTED_UNVERIFIED_PROBABILITY" in res_unavail.reason


def test_campaign_batch_runner_independent_prediction_logging(tmp_path: Path) -> None:
    """Integration: run_forward_campaign_batch records predictions even when execute_paper_trades=False."""
    from tests.winning_trader.fixtures import make_bullish_candles

    # Build 70 ascending hourly candles to guarantee regime detection and valid indicator history
    candles = make_bullish_candles(count=70, symbol="BTC/USDT", market="binance_spot")

    p_store_dir = tmp_path / "paper"
    v_store_dir = tmp_path / "preds"

    report = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        execute_paper_trades=False,  # Dry run!
        auto_log_predictions=True,
        paper_store=FilePaperTradingStore(base_dir=p_store_dir),
        validation_store=FilePredictionValidationStore(base_dir=v_store_dir),
        candles_by_symbol={"BTC/USDT": candles},
    )

    assert report.total_evaluated == 1
    assert report.execute_paper_trades is False
    outcome = report.outcomes[0]
    assert outcome.paper_executed is False
    assert outcome.paper_status == "DRY_RUN_ONLY"

    # Verify that prediction was independently logged if directional, or correctly skipped if HOLD/WAIT
    v_store = FilePredictionValidationStore(base_dir=v_store_dir)
    stored = v_store.list_predictions()

    if outcome.decision_state in {"BUY", "SELL"}:
        assert outcome.predictions_logged is True
        assert len(outcome.prediction_ids) == 3
        assert len(stored) == 3
    else:
        assert outcome.predictions_logged is False
        assert len(outcome.prediction_ids) == 0
        assert len(stored) == 0


def test_t_pred_scenario_c_campaign_runner_paper_session_closed_error_preserves_prediction(tmp_path: Path) -> None:
    """Scenario C: Campaign batch runner logs predictions when execution raises PaperMarketSessionClosedError.

    Verifies:
    1. Supplies a valid BUY forecast with verified ML probability provenance.
    2. auto_log_predictions=True and execute_paper_trades=True.
    3. Paper execution raises PaperMarketSessionClosedError.
    4. Prediction was persisted before the execution failure occurred.
    5. Correct direction, probability, provenance, and 1h/4h/24h horizons.
    6. Repeated execution does not duplicate records (idempotent).
    """
    p_store_dir = tmp_path / "paper_err"
    v_store_dir = tmp_path / "preds_err"
    p_store = FilePaperTradingStore(base_dir=p_store_dir)
    v_store = FilePredictionValidationStore(base_dir=v_store_dir)

    eval_time = datetime(2026, 11, 10, 10, 0, 0, tzinfo=UTC)
    symbol = "BTC/USDT"
    candles = make_bullish_candles(count=70, symbol=symbol, market="binance_spot", end_time=eval_time)

    dec = _make_sample_decision(
        decision_id="wtse-scen-c-err-01",
        symbol=symbol,
        market="binance_spot",
        timestamp=eval_time,
        decision_state=DecisionState.BUY,
        buy_prob=0.842,
        composite_score=0.910,
        model_name="wtse_baseline_ml_model",
        model_version="1.0.0",
        entry_reference=68000.0,
        take_profit_reference=72000.0,
        stop_loss_reference=66000.0,
    )
    mock_engine = _MockForecastEngine(dec)

    # 1 & 2 & 3: Run campaign batch with execute_paper_trades=True, triggering PaperMarketSessionClosedError
    with patch.object(
        PaperTradingOrchestrator,
        "execute_simulated_fill",
        side_effect=PaperMarketSessionClosedError(
            "Controlled session closed error for test",
            market_id="binance_spot",
            reason="simulated_closure",
            timestamp=eval_time,
        ),
    ):
        report = run_forward_campaign_batch(
            market="binance_spot",
            symbols=[symbol],
            execute_paper_trades=True,
            auto_log_predictions=True,
            paper_store=p_store,
            validation_store=v_store,
            candles_by_symbol={symbol: candles},
            engine=mock_engine,
        )

    # Assert execution failed cleanly with SKIPPED_MARKET_CLOSED
    assert report.total_evaluated == 1
    assert report.execute_paper_trades is True
    outcome = report.outcomes[0]
    assert outcome.paper_executed is False
    assert outcome.paper_status == "SKIPPED_MARKET_CLOSED"
    assert "Controlled session closed error for test" in outcome.reasons[0]

    # Assert valid directional prediction was persisted before execution failure
    assert outcome.predictions_logged is True
    assert len(outcome.prediction_ids) == 3

    stored = v_store.list_predictions()
    assert len(stored) == 3

    # Assert correct direction, probability, provenance, and 1h/4h/24h horizons
    horizons_map = {p.prediction_horizon_bars: p for p in stored}
    assert set(horizons_map.keys()) == {1, 4, 24}

    expected_provenance = "strategy_strat-alpha-1:wtse_baseline_ml_model:1.0.0:BUY"
    for bars, pred in horizons_map.items():
        assert pred.signal_id == "wtse-scen-c-err-01"
        assert pred.symbol_id == symbol
        assert pred.market_id == "binance_spot"
        assert pred.predicted_direction == SignalDirection.BUY
        assert pred.confidence == 0.842  # ML calibrated probability, NOT composite score (0.910)
        assert pred.model_reference == expected_provenance
        assert pred.reference_price == 68000.0
        assert pred.predicted_at == eval_time
        assert pred.validation_due_at == eval_time + timedelta(hours=bars)

    # Assert store idempotency on replay: zero duplicate records
    with patch.object(
        PaperTradingOrchestrator,
        "execute_simulated_fill",
        side_effect=PaperMarketSessionClosedError(
            "Controlled session closed error for test",
            market_id="binance_spot",
            reason="simulated_closure",
            timestamp=eval_time,
        ),
    ):
        report_replay = run_forward_campaign_batch(
            market="binance_spot",
            symbols=[symbol],
            execute_paper_trades=True,
            auto_log_predictions=True,
            paper_store=p_store,
            validation_store=v_store,
            candles_by_symbol={symbol: candles},
            engine=mock_engine,
        )

    stored_after_replay = v_store.list_predictions()
    assert len(stored_after_replay) == 3
    assert report_replay.outcomes[0].prediction_ids == outcome.prediction_ids


def test_t_pred_scenario_c_campaign_runner_psx_market_closed_rejection_preserves_prediction(
    tmp_path: Path,
) -> None:
    """Scenario C: Campaign batch runner logs predictions when PSX session gate rejects execution.

    Verifies:
    1. Supplies a valid BUY forecast for PSX symbol (SYS.KA) outside market session hours.
    2. auto_log_predictions=True and execute_paper_trades=True.
    3. Session validator rejects paper trading with SKIPPED_MARKET_CLOSED.
    4. Prediction was persisted in the validation store before the session rejection occurred.
    5. Multi-horizon prediction records contain correct direction, probability, and provenance.
    6. Repeated batch execution does not create duplicate records.
    """
    p_store_dir = tmp_path / "paper_psx"
    v_store_dir = tmp_path / "preds_psx"
    p_store = FilePaperTradingStore(base_dir=p_store_dir)
    v_store = FilePredictionValidationStore(base_dir=v_store_dir)

    # Sunday 12:00 UTC is completely outside PSX trading hours
    eval_time = datetime(2026, 11, 8, 12, 0, 0, tzinfo=UTC)
    symbol = "SYS.KA"
    candles = make_bullish_candles(count=70, symbol=symbol, market="psx", end_time=eval_time)

    dec = _make_sample_decision(
        decision_id="wtse-scen-c-psx-01",
        symbol=symbol,
        market="psx",
        timestamp=eval_time,
        decision_state=DecisionState.BUY,
        buy_prob=0.812,
        composite_score=0.880,
        model_name="wtse_baseline_ml_model",
        model_version="1.0.0",
        entry_reference=550.0,
        take_profit_reference=600.0,
        stop_loss_reference=525.0,
    )
    mock_engine = _MockForecastEngine(dec)

    report = run_forward_campaign_batch(
        market="psx",
        symbols=[symbol],
        execute_paper_trades=True,
        auto_log_predictions=True,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={symbol: candles},
        engine=mock_engine,
    )

    # 1. Execution rejected cleanly by session gate
    assert report.total_evaluated == 1
    assert report.execute_paper_trades is True
    outcome = report.outcomes[0]
    assert outcome.paper_executed is False
    assert outcome.paper_status == "SKIPPED_MARKET_CLOSED"
    assert any("closed" in str(r).lower() or "outside" in str(r).lower() for r in outcome.reasons)

    # 2. Prediction was persisted before the execution rejection
    assert outcome.predictions_logged is True
    assert len(outcome.prediction_ids) == 3

    stored = v_store.list_predictions()
    assert len(stored) == 3
    horizons_map = {p.prediction_horizon_bars: p for p in stored}
    assert set(horizons_map.keys()) == {1, 4, 24}

    expected_provenance = "strategy_strat-alpha-1:wtse_baseline_ml_model:1.0.0:BUY"
    for bars, pred in horizons_map.items():
        assert pred.signal_id == "wtse-scen-c-psx-01"
        assert pred.symbol_id == symbol
        assert pred.market_id == "psx"
        assert pred.predicted_direction == SignalDirection.BUY
        assert pred.confidence == 0.812  # Calibrated probability, not composite score
        assert pred.model_reference == expected_provenance
        assert pred.reference_price == 550.0
        assert pred.predicted_at == eval_time
        assert pred.validation_due_at == eval_time + timedelta(hours=bars)

    # 3. Store idempotency on repeated run
    report_replay = run_forward_campaign_batch(
        market="psx",
        symbols=[symbol],
        execute_paper_trades=True,
        auto_log_predictions=True,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={symbol: candles},
        engine=mock_engine,
    )
    stored_after_replay = v_store.list_predictions()
    assert len(stored_after_replay) == 3
    assert report_replay.outcomes[0].prediction_ids == outcome.prediction_ids
