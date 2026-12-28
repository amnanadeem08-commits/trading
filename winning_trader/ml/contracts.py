"""Contracts and protocols for Winning Trader ML inference (TASK-WTSE-002)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from market_data.models.candle import Candle
from winning_trader.ml.ml_provider_stub import MLPredictionPayload, MLStatus


class MLPredictionProvider(Protocol):
    """Protocol for concrete or stubbed ML prediction inference providers."""

    def predict(
        self,
        *,
        symbol: str,
        market: str,
        candles: Sequence[Candle] | None = None,
        as_of: datetime | None = None,
        **kwargs: Any,
    ) -> MLPredictionPayload:
        """Run inference and return a structured ML prediction payload."""
        ...


__all__ = [
    "MLPredictionPayload",
    "MLPredictionProvider",
    "MLStatus",
]
