"""Unit tests for ML and NLP stub providers (T17 - T18)."""

from __future__ import annotations

from winning_trader.ml.ml_provider_stub import MLProviderStub, MLStatus
from winning_trader.nlp.nlp_provider_stub import NLPProviderStub, NLPStatus


def test_t17_ml_stub_returns_unavailable_without_fabrication() -> None:
    """T17: Verify ML stub returns UNAVAILABLE status without fabricating confidence scores."""
    stub = MLProviderStub()
    payload = stub.predict(symbol="BTCUSDT", market="binance_spot")

    assert payload.status == MLStatus.UNAVAILABLE
    assert payload.confidence is None
    assert payload.direction is None
    assert payload.probabilities == {}
    assert "deferred" in payload.details.lower()


def test_t18_nlp_stub_returns_unavailable_without_fabrication() -> None:
    """T18: Verify Financial NLP stub returns UNAVAILABLE status without fabricating sentiment."""
    stub = NLPProviderStub()
    payload = stub.analyze_sentiment(symbol="OGDC", market="psx")

    assert payload.status == NLPStatus.UNAVAILABLE
    assert payload.sentiment_score is None
    assert payload.sentiment_label is None
    assert payload.headlines_analyzed == 0
    assert "deferred" in payload.details.lower()
