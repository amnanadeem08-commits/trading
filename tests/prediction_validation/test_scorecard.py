"""Unit tests for ValidationScorecardGenerator (TASK-VALIDATION-005)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest

from models.prediction import SignalDirection
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus
from prediction_validation.reporting.scorecard import (
    HorizonScorecard,
    MarketScorecard,
    SourceScorecard,
    ValidationScorecard,
    ValidationScorecardGenerator,
)
from tests.prediction_validation.fixtures import make_prediction


def _make_outcome(
    prediction_id: str,
    *,
    status: ValidationStatus = ValidationStatus.VALIDATED,
    is_correct: bool | None = True,
    actual_price: float | None = 105.0,
    actual_move_pct: float | None = 5.0,
    prediction_error_pct: float | None = 0.5,
) -> ValidationOutcomeRecord:
    return ValidationOutcomeRecord(
        validation_id=f"val-{prediction_id}",
        prediction_id=prediction_id,
        status=status,
        actual_price=actual_price,
        actual_move_pct=actual_move_pct,
        is_directionally_correct=is_correct,
        prediction_error_pct=prediction_error_pct,
        validated_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
    )


def test_scorecard_aggregation_metrics() -> None:
    """Test V09: Scorecard correctly computes accuracy, Brier score, MAPE, and win rate."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)

    # 4 predictions: 3 correct, 1 incorrect
    # Confidences: 0.8, 0.9, 0.7, 0.6
    p1 = make_prediction(prediction_id="p1", confidence=0.8, predicted_at=t0)
    p2 = make_prediction(prediction_id="p2", confidence=0.9, predicted_at=t0)
    p3 = make_prediction(prediction_id="p3", confidence=0.7, predicted_at=t0)
    p4 = make_prediction(prediction_id="p4", confidence=0.6, predicted_at=t0)

    # Outcomes: p1 correct (y=1), p2 correct (y=1), p3 correct (y=1), p4 incorrect (y=0)
    # Brier terms:
    # p1: (0.8 - 1)^2 = 0.04
    # p2: (0.9 - 1)^2 = 0.01
    # p3: (0.7 - 1)^2 = 0.09
    # p4: (0.6 - 0)^2 = 0.36
    # Mean Brier = (0.04 + 0.01 + 0.09 + 0.36) / 4 = 0.50 / 4 = 0.125
    o1 = _make_outcome("p1", is_correct=True, prediction_error_pct=1.0)
    o2 = _make_outcome("p2", is_correct=True, prediction_error_pct=2.0)
    o3 = _make_outcome("p3", is_correct=True, prediction_error_pct=1.5)
    o4 = _make_outcome("p4", is_correct=False, prediction_error_pct=3.5)

    preds = (p1, p2, p3, p4)
    outcomes = (o1, o2, o3, o4)

    scorecard = ValidationScorecardGenerator.generate(preds, outcomes)

    assert scorecard.total_predictions == 4
    assert scorecard.validated_count == 4
    assert scorecard.correct_count == 3
    assert scorecard.incorrect_count == 1
    assert scorecard.overall_accuracy == pytest.approx(0.75)
    assert scorecard.overall_win_rate_pct == pytest.approx(75.0)
    assert scorecard.overall_brier_score == pytest.approx(0.125)
    # MAPE: (1.0 + 2.0 + 1.5 + 3.5) / 4 = 8.0 / 4 = 2.0
    assert scorecard.overall_mape == pytest.approx(2.0)
    assert scorecard.win_loss_ratio == pytest.approx(3.0)


def test_scorecard_breakdown_by_market_horizon_source() -> None:
    """Test V10: Scorecard segments metrics by market, horizon, and model source."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)

    # Market 1: crypto:binance, horizon: 1h, source: strategy_wtse_trend
    p_crypto = make_prediction(
        prediction_id="p-c",
        market_id="crypto:binance",
        timeframe="1h",
        model_reference="strategy_wtse_trend",
        confidence=0.8,
        predicted_at=t0,
    )
    o_crypto = _make_outcome("p-c", is_correct=True)

    # Market 2: psx:stocks, horizon: 1d, source: statistical
    p_psx = make_prediction(
        prediction_id="p-p",
        market_id="psx:stocks",
        timeframe="1d",
        model_reference="statistical",
        confidence=0.6,
        predicted_at=t0,
    )
    o_psx = _make_outcome("p-p", is_correct=False)

    # Market 3: pmex:commodities, horizon: 4h, source: strategy_wtse_mean_reversion
    p_pmex = make_prediction(
        prediction_id="p-m",
        market_id="pmex:commodities",
        timeframe="4h",
        model_reference="strategy_wtse_mean_reversion",
        confidence=0.75,
        predicted_at=t0,
    )
    o_pmex = _make_outcome("p-m", is_correct=True)

    scorecard = ValidationScorecardGenerator.generate(
        (p_crypto, p_psx, p_pmex),
        (o_crypto, o_psx, o_pmex),
    )

    # Market breakdown
    assert "crypto:binance" in scorecard.by_market
    assert scorecard.by_market["crypto:binance"].accuracy == 1.0
    assert "psx:stocks" in scorecard.by_market
    assert scorecard.by_market["psx:stocks"].accuracy == 0.0
    assert "pmex:commodities" in scorecard.by_market
    assert scorecard.by_market["pmex:commodities"].accuracy == 1.0

    # Horizon breakdown
    assert "1h" in scorecard.by_horizon
    assert scorecard.by_horizon["1h"].total_predictions == 1
    assert "1d" in scorecard.by_horizon
    assert scorecard.by_horizon["1d"].accuracy == 0.0
    assert "4h" in scorecard.by_horizon
    assert scorecard.by_horizon["4h"].accuracy == 1.0

    # Source breakdown
    assert "strategy_wtse_trend" in scorecard.by_source
    assert scorecard.by_source["strategy_wtse_trend"].accuracy == 1.0
    assert "statistical" in scorecard.by_source
    assert scorecard.by_source["statistical"].accuracy == 0.0
    assert "strategy_wtse_mean_reversion" in scorecard.by_source
    assert scorecard.by_source["strategy_wtse_mean_reversion"].accuracy == 1.0


def test_serialization_and_markdown_export(tmp_path: Path) -> None:
    """Test V11: Markdown and JSON serialization and persistence to disk."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)

    p1 = make_prediction(prediction_id="p1", predicted_at=t0)
    o1 = _make_outcome("p1", is_correct=True)

    scorecard = ValidationScorecardGenerator.generate((p1,), (o1,))

    # JSON output
    data_dict = scorecard.to_dict()
    assert "overall_accuracy" in data_dict
    assert data_dict["total_predictions"] == 1

    json_str = scorecard.to_json()
    parsed = json.loads(json_str)
    assert parsed["validated_count"] == 1

    # Markdown output
    md_str = scorecard.to_markdown()
    assert "# Validation Performance & Calibration Scorecard" in md_str
    assert "## Overall Performance" in md_str
    assert "## Performance by Market" in md_str
    assert "## Performance by Horizon" in md_str
    assert "## Performance by Signal Source" in md_str

    # Save to disk
    json_path = tmp_path / "scorecard.json"
    md_path = tmp_path / "scorecard.md"
    scorecard.save(json_path=json_path, markdown_path=md_path)

    assert json_path.exists()
    assert md_path.exists()
    assert len(json_path.read_text(encoding="utf-8")) > 50
    assert len(md_path.read_text(encoding="utf-8")) > 50


def test_edge_cases_empty_and_undecided() -> None:
    """Test edge cases: empty data and only pending/expired outcomes."""
    # 1. Empty
    empty_card = ValidationScorecardGenerator.generate((), ())
    assert empty_card.total_predictions == 0
    assert empty_card.overall_accuracy is None
    assert empty_card.overall_brier_score is None

    # 2. Only expired / insufficient data (no decided outcomes)
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    p = make_prediction(prediction_id="p-exp", predicted_at=t0)
    o = _make_outcome("p-exp", status=ValidationStatus.EXPIRED, is_correct=None)
    card_exp = ValidationScorecardGenerator.generate((p,), (o,))
    assert card_exp.total_predictions == 1
    assert card_exp.expired_count == 1
    assert card_exp.correct_count == 0
    assert card_exp.overall_accuracy is None
    assert card_exp.win_loss_ratio is None
