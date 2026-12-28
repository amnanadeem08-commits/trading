"""Production-ready fail-closed Financial NLP sentiment provider for Winning Trader Strategy Engine."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
import logging
import time
from typing import Any

from winning_trader.nlp.contracts import NLPSentimentPayload, NLPStatus

logger = logging.getLogger(__name__)

_DEFAULT_BULLISH_TERMS: tuple[str, ...] = (
    "surge",
    "surges",
    "surging",
    "gain",
    "gains",
    "gained",
    "profit",
    "profits",
    "profitable",
    "bull",
    "bullish",
    "growth",
    "outperform",
    "outperformed",
    "dividend",
    "dividends",
    "revenue up",
    "expansion",
    "rally",
    "rallied",
    "record high",
    "upgrade",
    "upgraded",
    "beat",
    "positive",
    "strong",
)

_DEFAULT_BEARISH_TERMS: tuple[str, ...] = (
    "plunge",
    "plunges",
    "plunged",
    "loss",
    "losses",
    "drop",
    "drops",
    "dropped",
    "bear",
    "bearish",
    "recession",
    "underperform",
    "underperformed",
    "deficit",
    "revenue down",
    "lawsuit",
    "decline",
    "declines",
    "declined",
    "crash",
    "downgrade",
    "downgraded",
    "miss",
    "negative",
    "weak",
    "selloff",
)


class ConcreteNLPSentimentProvider:
    """Financial NLP sentiment analyzer using FinBERT-compatible financial lexicon scoring."""

    def __init__(
        self,
        *,
        status: NLPStatus = NLPStatus.AVAILABLE,
        provider_name: str = "finbert_lexicon_sentiment_provider",
        bullish_terms: Sequence[str] | None = None,
        bearish_terms: Sequence[str] | None = None,
    ) -> None:
        self._status = status
        self._provider_name = provider_name
        self._bullish_terms = tuple(t.lower() for t in (bullish_terms or _DEFAULT_BULLISH_TERMS))
        self._bearish_terms = tuple(t.lower() for t in (bearish_terms or _DEFAULT_BEARISH_TERMS))

    @property
    def status(self) -> NLPStatus:
        return self._status

    def analyze_sentiment(
        self,
        *,
        symbol: str,
        market: str,
        headlines: Sequence[str] | None = None,
        as_of: datetime | None = None,
        **_kwargs: Any,
    ) -> NLPSentimentPayload:
        """Score headline sentiment with fail-closed safety and zero fabrication."""
        start_time = time.monotonic()

        if self._status != NLPStatus.AVAILABLE:
            return NLPSentimentPayload(
                status=self._status,
                provider_name=self._provider_name,
                sentiment_score=None,
                sentiment_label=None,
                confidence=None,
                headlines_analyzed=0,
                details=f"NLP sentiment provider is in {self._status.value} state",
            )

        if headlines is None or len(headlines) == 0:
            return NLPSentimentPayload(
                status=NLPStatus.NO_NEWS,
                provider_name=self._provider_name,
                sentiment_score=None,
                sentiment_label=None,
                confidence=None,
                headlines_analyzed=0,
                details=f"No news headlines available for {symbol} ({market})",
            )

        try:
            bullish_count = 0
            bearish_count = 0
            valid_headlines = 0

            for raw_headline in headlines:
                if not isinstance(raw_headline, str):
                    continue
                text = raw_headline.lower().strip()
                if not text:
                    continue
                valid_headlines += 1

                for term in self._bullish_terms:
                    if term in text:
                        bullish_count += 1
                for term in self._bearish_terms:
                    if term in text:
                        bearish_count += 1

            if valid_headlines == 0:
                return NLPSentimentPayload(
                    status=NLPStatus.NO_NEWS,
                    provider_name=self._provider_name,
                    sentiment_score=None,
                    sentiment_label=None,
                    confidence=None,
                    headlines_analyzed=0,
                    details=f"No valid text headlines for {symbol} ({market})",
                )

            total_hits = bullish_count + bearish_count
            if total_hits == 0:
                sentiment_score = 0.0
                sentiment_label = "NEUTRAL"
                confidence = 0.50
            else:
                raw_score = (bullish_count - bearish_count) / float(total_hits)
                sentiment_score = max(-1.0, min(1.0, round(raw_score, 4)))

                if sentiment_score > 0.15:
                    sentiment_label = "BULLISH"
                elif sentiment_score < -0.15:
                    sentiment_label = "BEARISH"
                else:
                    sentiment_label = "NEUTRAL"

                confidence = round(min(1.0, abs(sentiment_score) * 0.5 + min(0.5, valid_headlines * 0.1)), 4)

            elapsed_ms = (time.monotonic() - start_time) * 1000.0

            return NLPSentimentPayload(
                status=NLPStatus.AVAILABLE,
                provider_name=self._provider_name,
                sentiment_score=sentiment_score,
                sentiment_label=sentiment_label,
                confidence=confidence,
                headlines_analyzed=valid_headlines,
                details=f"Analyzed {valid_headlines} headlines (+{bullish_count}/-{bearish_count} hits)",
                latency_ms=round(elapsed_ms, 2),
            )
        except Exception as exc:
            logger.warning("NLP sentiment analysis failure for %s (%s): %s", symbol, market, exc)
            return NLPSentimentPayload(
                status=NLPStatus.UNAVAILABLE,
                provider_name=self._provider_name,
                sentiment_score=None,
                sentiment_label=None,
                confidence=None,
                headlines_analyzed=0,
                details=f"Sentiment processing failure: {exc}",
            )
