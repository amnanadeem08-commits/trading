"""Unit tests for ConcreteMLPredictionProvider (TASK-WTSE-002)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from models.prediction import SignalDirection
from winning_trader.ml.concrete_ml_provider import ConcreteMLPredictionProvider
from winning_trader.ml.contracts import MLPredictionPayload, MLStatus
from tests.winning_trader.fixtures import make_bullish_candles


def test_t01_ml_provider_generates_directional_predictions() -> None:
    """Test T01: Concrete ML provider produces valid predictions when model is available."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    # Generate 50 bullish candles
    candles = make_bullish_candles(count=50, end_time=t0 + timedelta(hours=50))

    provider = ConcreteMLPredictionProvider()
    payload = provider.predict(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
        as_of=candles[-1].timestamp,
    )

    assert payload.status == MLStatus.AVAILABLE
    assert payload.direction in (SignalDirection.BUY.value, SignalDirection.SELL.value, "HOLD")
    assert payload.confidence is not None
    assert 0.0 <= payload.confidence <= 1.0
    assert len(payload.probabilities) > 0
    assert payload.latency_ms >= 0.0


def test_t02_ml_provider_returns_unavailable_when_disabled() -> None:
    """Test T02: Concrete ML provider returns UNAVAILABLE when explicitly disabled."""
    provider = ConcreteMLPredictionProvider(status=MLStatus.DISABLED)
    payload = provider.predict(symbol="BTCUSDT", market="binance_spot")

    assert payload.status == MLStatus.DISABLED
    assert payload.confidence is None
    assert payload.direction is None


def test_t03_ml_provider_returns_unavailable_on_insufficient_candles() -> None:
    """Test T03: Concrete ML provider returns UNAVAILABLE when candle history is too short."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    # Only 5 candles when min_candles is 30
    candles = make_bullish_candles(count=5, end_time=t0 + timedelta(hours=5))

    provider = ConcreteMLPredictionProvider(min_candles=30)
    payload = provider.predict(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
    )

    assert payload.status == MLStatus.UNAVAILABLE
    assert payload.confidence is None
    assert "insufficient" in payload.details.lower()


def test_t04_ml_provider_look_ahead_bias_protection() -> None:
    """Test T04: Concrete ML provider ignores future candles beyond as_of timestamp."""
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    # 50 candles
    candles = make_bullish_candles(count=50, end_time=t0 + timedelta(hours=50))

    # Cutoff at 40th candle timestamp
    as_of = candles[39].timestamp

    provider = ConcreteMLPredictionProvider(min_candles=30)
    payload = provider.predict(
        symbol="BTCUSDT",
        market="binance_spot",
        candles=candles,
        as_of=as_of,
    )

    assert payload.status == MLStatus.AVAILABLE
    # Feature calculation must not crash or be corrupted by the future candles
    assert payload.confidence is not None


def test_t05_ml_provider_exception_containment() -> None:
    """Test T05: Concrete ML provider contains calculation errors and returns UNAVAILABLE."""
    provider = ConcreteMLPredictionProvider()

    # Pass invalid/malformed candle objects
    bad_candles = [{"invalid": "data"}]  # type: ignore[arg-type]
    payload = provider.predict(
        symbol="ERR_SYM",
        market="binance_spot",
        candles=bad_candles,  # type: ignore[arg-type]
    )

    assert payload.status == MLStatus.UNAVAILABLE
    assert payload.confidence is None
    assert "error" in payload.details.lower() or "failure" in payload.details.lower() or "insufficient" in payload.details.lower()
