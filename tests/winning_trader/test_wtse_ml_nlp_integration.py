"""Integration tests for WTSE ML & NLP Wire-Up (TASK-WTSE-002)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
import pytest

from models.decision import DecisionState
from models.prediction import SignalDirection
from prediction_validation import (
    BatchValidationOrchestrator,
    FilePredictionValidationStore,
    ValidationScorecardGenerator,
)
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.ml.concrete_ml_provider import ConcreteMLPredictionProvider
from winning_trader.ml.contracts import MLPredictionPayload, MLStatus
from winning_trader.nlp.concrete_nlp_provider import ConcreteNLPSentimentProvider
from winning_trader.nlp.contracts import NLPSentimentPayload, NLPStatus
from winning_trader.ranking.ranker import StrategyRanker
from tests.winning_trader.fixtures import (
    make_bullish_candles,
    make_sample_strategy,
)


def test_t09_ranker_boosts_candidate_when_ml_agrees() -> None:
    """Test T09: StrategyRanker increases composite score when ML direction agrees with strategy."""
    ranker = StrategyRanker()

    ml_agree = MLPredictionPayload(
        status=MLStatus.AVAILABLE,
        direction=SignalDirection.BUY.value,
        confidence=0.90,
    )
    ml_neutral = MLPredictionPayload(
        status=MLStatus.AVAILABLE,
        direction="HOLD",
        confidence=0.50,
    )

    score_agree, comps_agree, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        strategy_outcome="BUY",
        ml_payload=ml_agree,
    )

    score_neutral, comps_neutral, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        strategy_outcome="BUY",
        ml_payload=ml_neutral,
    )

    assert score_agree > score_neutral
    assert comps_agree.get("ml_confirmation", 0.0) > comps_neutral.get("ml_confirmation", 0.0)


def test_t10_ranker_dampens_candidate_when_ml_contradicts() -> None:
    """Test T10: StrategyRanker penalizes candidate score when ML contradicts strategy direction."""
    ranker = StrategyRanker()

    ml_oppose = MLPredictionPayload(
        status=MLStatus.AVAILABLE,
        direction=SignalDirection.SELL.value,
        confidence=0.95,
    )

    score_base, _, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        strategy_outcome="BUY",
    )

    score_opposed, comps_opposed, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        strategy_outcome="BUY",
        ml_payload=ml_oppose,
    )

    assert score_opposed < score_base
    assert comps_opposed.get("ml_confirmation", 1.0) == 0.0


def test_t11_ranker_boosts_candidate_when_nlp_confirms() -> None:
    """Test T11: StrategyRanker increases score when news sentiment is strongly bullish."""
    ranker = StrategyRanker()

    nlp_bullish = NLPSentimentPayload(
        status=NLPStatus.AVAILABLE,
        sentiment_score=0.80,
        sentiment_label="BULLISH",
    )

    score_base, _, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        strategy_outcome="BUY",
    )

    score_confirmed, comps_confirmed, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        strategy_outcome="BUY",
        nlp_payload=nlp_bullish,
    )

    assert score_confirmed > score_base
    assert comps_confirmed.get("nlp_confirmation", 0.0) > 0.5


def test_t12_ranker_graceful_fallback_when_ml_unavailable() -> None:
    """Test T12: StrategyRanker renormalizes weights to rule-based factors when ML is UNAVAILABLE."""
    ranker = StrategyRanker()

    ml_unavail = MLPredictionPayload(status=MLStatus.UNAVAILABLE)

    # Base without ML kwargs
    score_pure_rule, comps_pure, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
    )

    # Score with UNAVAILABLE ML payload
    score_fallback, comps_fallback, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        ml_payload=ml_unavail,
    )

    # Must be exactly identical: zero artificial penalty for missing model!
    assert score_fallback == pytest.approx(score_pure_rule)


def test_t13_ranker_graceful_fallback_when_nlp_no_news() -> None:
    """Test T13: StrategyRanker renormalizes weights to rule-based factors when NLP has NO_NEWS."""
    ranker = StrategyRanker()

    nlp_no_news = NLPSentimentPayload(status=NLPStatus.NO_NEWS)

    score_pure_rule, _, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
    )

    score_fallback, _, _ = ranker.score_candidate(
        regime_compatible=True,
        reward_to_risk=2.0,
        signal_confidence=0.80,
        risk_approved=True,
        nlp_payload=nlp_no_news,
    )

    assert score_fallback == pytest.approx(score_pure_rule)


def test_t14_wtse_orchestrator_end_to_end_with_concrete_providers(tmp_path: Path) -> None:
    """Test T14: WinningTraderEngine end-to-end analysis with active ML & NLP providers."""
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=50, symbol="BTCUSDT", market="binance_spot", end_time=t0 + timedelta(hours=50))

    ml_provider = ConcreteMLPredictionProvider(min_candles=30)
    nlp_provider = ConcreteNLPSentimentProvider()

    store_dir = tmp_path / "wtse_e2e_store"
    pv_store = FilePredictionValidationStore(base_dir=store_dir)

    strat1 = make_sample_strategy(name="Trend 1", market="binance_spot")
    strat2 = make_sample_strategy(name="Trend 2", market="binance_spot")

    engine = WinningTraderEngine(
        ml_provider=ml_provider,
        nlp_provider=nlp_provider,
        prediction_store=pv_store,
        strategies=[strat1, strat2],
    )

    headlines = [
        "Company announces positive earnings outlook and dividend hike",
        "Bullish momentum continues with record volume surge",
    ]

    decision = engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        headlines=headlines,
        available_capital=100_000.0,
    )

    assert decision.decision_state == DecisionState.BUY
    assert decision.ml_status == MLStatus.AVAILABLE
    assert decision.nlp_status == NLPStatus.AVAILABLE
    assert decision.confidence > 0.0
    assert "ml_prediction" in decision.metadata
    assert "nlp_sentiment" in decision.metadata

    # Prediction must be recorded in prediction_validation store (1h, 4h, 24h horizons)
    stored_preds = pv_store.list_predictions()
    assert len(stored_preds) == 3
    assert all(p.symbol_id == "BTCUSDT" for p in stored_preds)


def test_t15_decision_evaluated_via_batch_orchestrator(tmp_path: Path) -> None:
    """Test T15: WTSE decision evaluated via BatchValidationOrchestrator and scorecard emitted."""
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=50, symbol="BTCUSDT", market="binance_spot", end_time=t0 + timedelta(hours=50))
    predicted_at = candles[-1].timestamp
    t1 = predicted_at + timedelta(hours=25)

    store_dir = tmp_path / "wtse_batch_eval_store"
    pv_store = FilePredictionValidationStore(base_dir=store_dir)

    engine = WinningTraderEngine(
        ml_provider=ConcreteMLPredictionProvider(min_candles=30),
        nlp_provider=ConcreteNLPSentimentProvider(),
        prediction_store=pv_store,
        strategies=[make_sample_strategy(name="Trend 1", market="binance_spot")],
    )

    # 1. Analyze and record decision at t0
    decision = engine.analyze(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
        timeframe="1h",
        as_of=predicted_at,
        available_capital=100_000.0,
    )
    assert decision.decision_state == DecisionState.BUY

    # 2. Realized future candles spanning through t1 (prediction horizon is 24h)
    future_candles = make_bullish_candles(count=75, symbol="BTCUSDT", market="binance_spot", end_time=t1)

    orchestrator = BatchValidationOrchestrator(
        store=pv_store,
        candle_provider=lambda s, m, st, et: future_candles,
    )

    # 3. Batch evaluation at t1 (when predictions across horizons are due)
    result = orchestrator.run_batch(as_of=t1)
    assert result.evaluated_count == 3
    assert len(result.outcomes) == 3
    assert all(o.is_directionally_correct is True for o in result.outcomes)

    # 4. Scorecard generation
    scorecard = ValidationScorecardGenerator.generate(
        pv_store.list_predictions(),
        pv_store.list_outcomes(),
    )
    assert scorecard.overall_accuracy == 1.0
    assert "binance_spot" in scorecard.by_market
