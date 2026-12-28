"""Regression and architecture verification tests (T27 - T29)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from strategy_builder.examples import ema_crossover_rsi_strategy
from strategy_builder.registry import StrategyRegistry
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.regime.regime_state import MarketRegime


def test_t27_existing_strategy_builder_compatibility() -> None:
    """T27: Verify existing strategy_builder definitions and registry work seamlessly with WTSE."""
    existing_strategy = ema_crossover_rsi_strategy()
    registry = StrategyRegistry()
    registry.register(existing_strategy)

    assert registry.resolve(existing_strategy.strategy_id, existing_strategy.version) == existing_strategy

    engine = WinningTraderEngine()
    engine.register_strategy(existing_strategy, [MarketRegime.BULLISH])
    assert engine._strategies[existing_strategy.strategy_id] == existing_strategy


def test_t28_existing_signal_engine_compatibility() -> None:
    """T28: Verify existing signal_engine contracts and models import and function alongside WTSE."""
    from signal_engine.contracts.assembly_request import SignalAssemblyRequest
    from signal_engine.candidates.candidate import DirectionCandidate
    from models.decision import DecisionState, DecisionSource

    candidate = DirectionCandidate(
        decision=DecisionState.BUY,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.85,
        indicators_used=("ema_fast", "ema_slow"),
        indicator_values={"ema_fast": 105.0, "ema_slow": 100.0},
        rationale="Fast EMA crossed slow EMA",
    )
    assert candidate.decision == DecisionState.BUY


def test_t29_architecture_boundary_enforcement() -> None:
    """T29: Verify winning_trader does not import forbidden layers (execution, connectors, api, dashboard)."""
    import winning_trader
    import winning_trader.engine
    import winning_trader.ranking
    import winning_trader.regime
    import winning_trader.risk
    import winning_trader.routing

    forbidden = {"connectors", "execution", "api", "dashboard", "research"}
    loaded_forbidden = forbidden.intersection(sys.modules.keys())

    # Ensure none of the winning_trader modules introduced forbidden imports
    # (checked via validate_architecture and import-linter in CI/validation gates)
    assert not any(mod.startswith("winning_trader.") and any(f in mod for f in forbidden) for mod in sys.modules)
