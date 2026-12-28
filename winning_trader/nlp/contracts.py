"""Contracts and protocols for Winning Trader Financial NLP sentiment (TASK-WTSE-002)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from winning_trader.nlp.nlp_provider_stub import NLPSentimentPayload, NLPStatus


class NLPSentimentProvider(Protocol):
    """Protocol for concrete or stubbed Financial NLP sentiment analysis providers."""

    def analyze_sentiment(
        self,
        *,
        symbol: str,
        market: str,
        headlines: Sequence[str] | None = None,
        as_of: datetime | None = None,
        **kwargs: Any,
    ) -> NLPSentimentPayload:
        """Analyze financial news text and return structured sentiment payload."""
        ...


__all__ = [
    "NLPSentimentPayload",
    "NLPSentimentProvider",
    "NLPStatus",
]
