"""Regime-to-strategy router and filter."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from strategy_builder.contracts import StrategyDefinition
from winning_trader.regime.regime_state import MarketRegime


class RegimeRouter:
    """Filters registered strategies by market regime suitability."""

    def __init__(
        self,
        *,
        default_mappings: dict[str, tuple[MarketRegime, ...]] | None = None,
    ) -> None:
        self._registry: dict[str, set[MarketRegime]] = {}
        if default_mappings:
            for strat_key, regimes in default_mappings.items():
                self.register_suitability(strat_key, regimes)

    def register_suitability(
        self,
        strategy_identifier: str,
        regimes: Sequence[MarketRegime | str],
    ) -> None:
        """Register suitable regimes for a strategy ID or name."""
        key = strategy_identifier.strip().casefold()
        parsed: set[MarketRegime] = set()
        for r in regimes:
            if isinstance(r, MarketRegime):
                parsed.add(r)
            else:
                try:
                    parsed.add(MarketRegime(r.strip().upper()))
                except ValueError:
                    continue
        self._registry[key] = parsed

    def get_suitable_regimes(self, strategy: StrategyDefinition) -> set[MarketRegime]:
        """Resolve suitable regimes for a strategy from tags, attributes, or registry."""
        suitable: set[MarketRegime] = set()

        # 1. Check direct attribute if present
        attr = getattr(strategy, "regime_suitability", None)
        if attr and isinstance(attr, (list, tuple, set)):
            for r in attr:
                if isinstance(r, MarketRegime):
                    suitable.add(r)
                elif isinstance(r, str):
                    try:
                        suitable.add(MarketRegime(r.strip().upper()))
                    except ValueError:
                        pass

        # 2. Check tags (e.g. "regime:bullish", "regime:breakout")
        for tag in strategy.tags:
            tag_cf = tag.casefold()
            if tag_cf.startswith("regime:"):
                regime_str = tag.split(":", 1)[1].strip().upper()
                try:
                    suitable.add(MarketRegime(regime_str))
                except ValueError:
                    pass

        # 3. Check internal registry by strategy_id and name
        strat_id_key = strategy.strategy_id.casefold()
        name_key = strategy.name.casefold()

        if strat_id_key in self._registry:
            suitable.update(self._registry[strat_id_key])
        if name_key in self._registry:
            suitable.update(self._registry[name_key])

        return suitable

    def is_suitable(self, strategy: StrategyDefinition, regime: MarketRegime) -> bool:
        """Check if a strategy is eligible for the detected regime."""
        # In UNCERTAIN regimes, only strategies explicitly tagged UNCERTAIN or 'all' are eligible
        suitable = self.get_suitable_regimes(strategy)
        if not suitable:
            # If no regime is specified, strategy is not assigned to any specific regime (fail-safe)
            return False
        return regime in suitable

    def filter_eligible(
        self,
        strategies: Sequence[StrategyDefinition],
        regime: MarketRegime,
    ) -> tuple[StrategyDefinition, ...]:
        """Return only strategies eligible for the specified regime."""
        eligible = [s for s in strategies if self.is_suitable(s, regime)]
        return tuple(eligible)
