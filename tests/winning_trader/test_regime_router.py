"""Unit tests for RegimeRouter (T07 - T08)."""

from __future__ import annotations

import pytest

from tests.winning_trader.fixtures import make_sample_strategy
from winning_trader.regime.regime_state import MarketRegime
from winning_trader.routing.regime_router import RegimeRouter


@pytest.fixture
def router() -> RegimeRouter:
    return RegimeRouter()


def test_t07_regime_router_filters_eligible(router: RegimeRouter) -> None:
    """T07: Filter registered strategies to only those suitable for current regime."""
    strat_bull = make_sample_strategy(name="Bullish Momentum", regime_tags=("regime:BULLISH",))
    strat_range = make_sample_strategy(name="Range Mean Reversion", regime_tags=("regime:SIDEWAYS",))
    strat_multi = make_sample_strategy(name="Multi Regime", regime_tags=("regime:BULLISH", "regime:BREAKOUT"))

    eligible_bull = router.filter_eligible([strat_bull, strat_range, strat_multi], MarketRegime.BULLISH)
    eligible_ids = [s.strategy_id for s in eligible_bull]

    assert strat_bull.strategy_id in eligible_ids
    assert strat_multi.strategy_id in eligible_ids
    assert strat_range.strategy_id not in eligible_ids

    eligible_side = router.filter_eligible([strat_bull, strat_range, strat_multi], MarketRegime.SIDEWAYS)
    assert len(eligible_side) == 1
    assert eligible_side[0].strategy_id == strat_range.strategy_id


def test_t08_regime_router_empty_when_no_eligible(router: RegimeRouter) -> None:
    """T08: Return empty sequence when no strategies are suitable for the regime."""
    strat_bull = make_sample_strategy(name="Bullish Strategy", regime_tags=("regime:BULLISH",))

    # Test in BEARISH regime where only bullish strategy exists
    eligible = router.filter_eligible([strat_bull], MarketRegime.BEARISH)
    assert len(eligible) == 0

    # In UNCERTAIN regime
    eligible_uncertain = router.filter_eligible([strat_bull], MarketRegime.UNCERTAIN)
    assert len(eligible_uncertain) == 0


def test_router_external_registry_registration(router: RegimeRouter) -> None:
    """Verify router can register suitable regimes by strategy_id externally."""
    strat = make_sample_strategy(name="Untagged Strategy", regime_tags=())
    assert not router.is_suitable(strat, MarketRegime.BREAKOUT)

    router.register_suitability(strat.strategy_id, [MarketRegime.BREAKOUT])
    assert router.is_suitable(strat, MarketRegime.BREAKOUT)
    assert not router.is_suitable(strat, MarketRegime.BEARISH)
