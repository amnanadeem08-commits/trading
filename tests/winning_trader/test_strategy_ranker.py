"""Unit tests for StrategyRanker (T09 - T11)."""

from __future__ import annotations

from pathlib import Path

import pytest

from winning_trader.ranking.ranker import StrategyRanker


@pytest.fixture
def ranker() -> StrategyRanker:
    return StrategyRanker(
        min_score_threshold=0.50,
        weights={
            "regime_compatibility": 0.30,
            "reward_to_risk": 0.25,
            "signal_confidence": 0.25,
            "risk_assessment": 0.20,
        },
    )


def test_t09_ranker_orders_by_composite_score(ranker: StrategyRanker) -> None:
    """T09: Ranker orders multiple candidates in descending order of composite score."""
    candidates = [
        {
            "strategy_id": "strat_low",
            "strategy_name": "Low Quality Strategy",
            "regime_compatible": True,
            "reward_to_risk": 1.2,
            "signal_confidence": 0.4,
            "risk_approved": True,
            "risk_score": 0.5,
        },
        {
            "strategy_id": "strat_high",
            "strategy_name": "High Quality Strategy",
            "regime_compatible": True,
            "reward_to_risk": 3.0,
            "signal_confidence": 0.9,
            "risk_approved": True,
            "risk_score": 1.0,
        },
        {
            "strategy_id": "strat_med",
            "strategy_name": "Medium Strategy",
            "regime_compatible": True,
            "reward_to_risk": 2.0,
            "signal_confidence": 0.65,
            "risk_approved": True,
            "risk_score": 0.8,
        },
    ]

    ranked = ranker.rank(candidates)
    assert len(ranked) == 3
    assert ranked[0].strategy_id == "strat_high"
    assert ranked[0].rank == 1
    assert ranked[1].strategy_id == "strat_med"
    assert ranked[1].rank == 2
    assert ranked[2].strategy_id == "strat_low"
    assert ranked[2].rank == 3
    assert ranked[0].composite_score > ranked[1].composite_score > ranked[2].composite_score


def test_t10_ranker_rejects_below_minimum_threshold(ranker: StrategyRanker) -> None:
    """T10: Ranker rejects strategies scoring below the configured threshold."""
    candidates = [
        {
            "strategy_id": "strat_fail_regime",
            "strategy_name": "Regime Mismatched",
            "regime_compatible": False,
            "reward_to_risk": 3.0,
            "signal_confidence": 0.9,
            "risk_approved": True,
        },
        {
            "strategy_id": "strat_fail_risk",
            "strategy_name": "Risk Rejected",
            "regime_compatible": True,
            "reward_to_risk": 1.0,
            "signal_confidence": 0.9,
            "risk_approved": False,
        },
    ]

    ranked = ranker.rank(candidates)
    for s in ranked:
        assert not s.is_approved
        assert s.rejection_reason is not None


def test_t11_ranker_weight_config_from_yaml(tmp_path: Path) -> None:
    """T11: Verify ranker weights and threshold are read from YAML configuration without hardcoding."""
    yaml_content = """
ranking:
  min_score_threshold: 0.65
  weights:
    regime_compatibility: 0.40
    reward_to_risk: 0.20
    signal_confidence: 0.20
    risk_assessment: 0.20
"""
    cfg_file = tmp_path / "custom_ranker.yaml"
    cfg_file.write_text(yaml_content, encoding="utf-8")

    custom_ranker = StrategyRanker(config_path=cfg_file)
    assert custom_ranker.min_score_threshold == 0.65
    assert custom_ranker.weights["regime_compatibility"] == pytest.approx(0.40)
    assert custom_ranker.weights["reward_to_risk"] == pytest.approx(0.20)
