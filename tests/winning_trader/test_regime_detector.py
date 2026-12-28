"""Unit tests for RegimeDetector (T01 - T06)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.winning_trader.fixtures import (
    make_bearish_candles,
    make_breakout_candles,
    make_bullish_candles,
    make_high_volatility_candles,
    make_sideways_candles,
)
from winning_trader.regime.detector import RegimeDetector
from winning_trader.regime.regime_state import MarketRegime


@pytest.fixture
def detector() -> RegimeDetector:
    return RegimeDetector(min_candles=50, stale_threshold_hours=48.0)


def test_t01_bullish_regime_detection(detector: RegimeDetector) -> None:
    """T01: Detect bullish regime with rising prices and EMA fast > slow."""
    candles = make_bullish_candles(count=70)
    result = detector.detect(candles)
    assert result.regime == MarketRegime.BULLISH
    assert result.confidence > 0.5
    assert "Bullish trend" in result.details
    assert result.features["ema_fast"] > result.features["ema_slow"]


def test_t02_bearish_regime_detection(detector: RegimeDetector) -> None:
    """T02: Detect bearish regime with falling prices and EMA fast < slow."""
    candles = make_bearish_candles(count=70)
    result = detector.detect(candles)
    assert result.regime == MarketRegime.BEARISH
    assert result.confidence > 0.5
    assert "Bearish trend" in result.details
    assert result.features["ema_fast"] < result.features["ema_slow"]


def test_t03_sideways_regime_detection(detector: RegimeDetector) -> None:
    """T03: Detect sideways regime with low ADX and rangebound RSI."""
    candles = make_sideways_candles(count=70, center_price=100.0)
    result = detector.detect(candles)
    assert result.regime == MarketRegime.SIDEWAYS
    assert result.confidence > 0.5
    assert "Sideways" in result.details


def test_t04_high_volatility_detection(detector: RegimeDetector) -> None:
    """T04: Detect high volatility regime when ATR/price exceeds threshold."""
    candles = make_high_volatility_candles(count=70)
    result = detector.detect(candles)
    assert result.regime == MarketRegime.HIGH_VOLATILITY
    assert result.confidence > 0.5
    assert "High volatility" in result.details


def test_t05_insufficient_data_handling(detector: RegimeDetector) -> None:
    """T05: Return UNCERTAIN with confidence 0.0 when candle count is insufficient."""
    candles = make_bullish_candles(count=20)  # less than 50
    result = detector.detect(candles)
    assert result.regime == MarketRegime.UNCERTAIN
    assert result.confidence == 0.0
    assert "Insufficient candle history" in result.details


def test_t06_stale_data_handling(detector: RegimeDetector) -> None:
    """T06: Return UNCERTAIN when market data is older than stale threshold."""
    old_time = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=70, end_time=old_time)
    as_of = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)

    result = detector.detect(candles, as_of=as_of)
    assert result.regime == MarketRegime.UNCERTAIN
    assert result.confidence == 0.0
    assert "stale" in result.details.lower()


def test_breakout_regime_detection(detector: RegimeDetector) -> None:
    """Detect breakout regime when price breaches range extremes on high volume."""
    candles = make_breakout_candles(count=70)
    result = detector.detect(candles)
    assert result.regime in {MarketRegime.BREAKOUT, MarketRegime.BULLISH}
    assert result.confidence > 0.5
