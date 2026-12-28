"""Explicit Financial NLP provider stub for TASK-WTSE-001."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from models.common import PlatformModel


class NLPStatus(StrEnum):
    """Status of the financial NLP/sentiment analysis provider."""

    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    DISABLED = "DISABLED"
    NO_NEWS = "NO_NEWS"


class NLPSentimentPayload(PlatformModel):
    """Payload representing NLP sentiment outcome or unavailability."""

    status: NLPStatus = NLPStatus.UNAVAILABLE
    provider_name: str = "stub_nlp_provider"
    sentiment_score: float | None = None
    sentiment_label: str | None = None
    confidence: float | None = None
    headlines_analyzed: int = 0
    details: str = "Production Financial NLP / FinBERT wire-up is deferred to TASK-WTSE-002"
    latency_ms: float = 0.0


class NLPProviderStub:
    """Safe fail-closed stub that returns UNAVAILABLE without fabricating sentiment."""

    def __init__(self, *, status: NLPStatus = NLPStatus.UNAVAILABLE) -> None:
        self._status = status

    def analyze_sentiment(self, **_kwargs: Any) -> NLPSentimentPayload:
        """Return safe unavailable sentiment payload; never fabricate sentiment scores."""
        return NLPSentimentPayload(
            status=self._status,
            provider_name="stub_nlp_provider",
            sentiment_score=None,
            sentiment_label=None,
            headlines_analyzed=0,
            details="Production Financial NLP / FinBERT wire-up is deferred to TASK-WTSE-002",
        )
