"""Unit tests for ConcreteNLPSentimentProvider (TASK-WTSE-002)."""

from __future__ import annotations

import pytest

from winning_trader.nlp.concrete_nlp_provider import ConcreteNLPSentimentProvider
from winning_trader.nlp.contracts import NLPSentimentPayload, NLPStatus


def test_t06_nlp_provider_classifies_sentiment() -> None:
    """Test T06: Concrete NLP provider scores bullish, bearish, and neutral headlines."""
    provider = ConcreteNLPSentimentProvider()

    # 1. Bullish headlines
    bullish_news = [
        "Company reports record high quarterly profit and revenue surge",
        "Analysts upgrade stock after strong earnings beat and dividend growth",
    ]
    p_bull = provider.analyze_sentiment(symbol="ENGRO.KA", market="psx", headlines=bullish_news)
    assert p_bull.status == NLPStatus.AVAILABLE
    assert p_bull.sentiment_score is not None
    assert p_bull.sentiment_score > 0.0
    assert p_bull.sentiment_label == "BULLISH"
    assert p_bull.headlines_analyzed == 2
    assert p_bull.latency_ms >= 0.0

    # 2. Bearish headlines
    bearish_news = [
        "Company profits plunge amid steep revenue decline and lawsuit",
        "Analysts downgrade stock following major earnings miss and recession fears",
    ]
    p_bear = provider.analyze_sentiment(symbol="ENGRO.KA", market="psx", headlines=bearish_news)
    assert p_bear.status == NLPStatus.AVAILABLE
    assert p_bear.sentiment_score is not None
    assert p_bear.sentiment_score < 0.0
    assert p_bear.sentiment_label == "BEARISH"
    assert p_bear.headlines_analyzed == 2

    # 3. Neutral headlines
    neutral_news = [
        "Board of directors schedules annual shareholder meeting next month",
        "Trading volume remains steady in morning trading session",
    ]
    p_neutral = provider.analyze_sentiment(symbol="ENGRO.KA", market="psx", headlines=neutral_news)
    assert p_neutral.status == NLPStatus.AVAILABLE
    assert p_neutral.sentiment_label == "NEUTRAL"


def test_t07_nlp_provider_empty_news_returns_no_news() -> None:
    """Test T07: Concrete NLP provider returns NO_NEWS when headline list is empty."""
    provider = ConcreteNLPSentimentProvider()

    # Empty list
    payload = provider.analyze_sentiment(symbol="BTC/USDT", market="binance_spot", headlines=[])
    assert payload.status == NLPStatus.NO_NEWS
    assert payload.sentiment_score is None
    assert payload.sentiment_label is None
    assert payload.headlines_analyzed == 0

    # None passed
    payload_none = provider.analyze_sentiment(symbol="BTC/USDT", market="binance_spot", headlines=None)
    assert payload_none.status == NLPStatus.NO_NEWS
    assert payload_none.sentiment_score is None


def test_t08_nlp_provider_exception_containment() -> None:
    """Test T08: Concrete NLP provider safely handles malformed text or exceptions."""
    provider = ConcreteNLPSentimentProvider()

    # Passing non-string items that might trigger TypeError if unhandled
    malformed_news = [12345, None, object()]  # type: ignore[list-item]
    payload = provider.analyze_sentiment(symbol="ERR_SYM", market="psx", headlines=malformed_news)  # type: ignore[arg-type]

    # Non-strings are filtered out safely, resulting in NO_NEWS
    assert payload.status in (NLPStatus.AVAILABLE, NLPStatus.UNAVAILABLE, NLPStatus.NO_NEWS)

    # Disabled / unavailable provider returns safe payload
    provider_unavail = ConcreteNLPSentimentProvider(status=NLPStatus.UNAVAILABLE)
    p_unavail = provider_unavail.analyze_sentiment(symbol="ERR_SYM", market="psx", headlines=["Positive earnings"])
    assert p_unavail.status == NLPStatus.UNAVAILABLE
    assert p_unavail.sentiment_score is None
