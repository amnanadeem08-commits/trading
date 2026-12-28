"""Market regime contracts and state definitions."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from models.common import PlatformModel, UTCDateTime, utc_now


class MarketRegime(StrEnum):
    """Supported market regime states."""

    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    SIDEWAYS = "SIDEWAYS"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    BREAKOUT = "BREAKOUT"
    UNCERTAIN = "UNCERTAIN"


class RegimeAssessment(PlatformModel):
    """Result of market regime detection."""

    regime: MarketRegime
    confidence: float = Field(ge=0.0, le=1.0)
    features: dict[str, float | str | int | bool] = Field(default_factory=dict)
    details: str = Field(min_length=1)
    timestamp: UTCDateTime = Field(default_factory=utc_now)
