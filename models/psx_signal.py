"""PSX Batch 2 scanner contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from models.common import PlatformModel, UTCDateTime


class PSXScanStatus(StrEnum):
    """Per-symbol scanner status for PSX Batch 2."""

    OK = "ok"
    INSUFFICIENT_DATA = "insufficient_data"
    EMPTY_HISTORY = "empty_history"
    PROVIDER_ERROR = "provider_error"


class PSXTechnicalSignal(PlatformModel):
    """Deterministic PSX scanner output row."""

    symbol: str = Field(min_length=1)
    exchange: str = Field(min_length=1, default="PSX")
    provider_symbol: str = Field(min_length=1)
    market_id: str = Field(min_length=1, default="equity:psx")
    status: PSXScanStatus
    latest_price: float | None = Field(default=None, gt=0)
    signal: str = Field(min_length=1)
    confidence: str = Field(min_length=1)
    score: float | None = None
    rsi: float | None = None
    ema20: float | None = None
    ema50: float | None = None
    macd: float | None = None
    macd_signal: float | None = None
    macd_histogram: float | None = None
    macd_state: str | None = None
    atr14: float | None = None
    volume_sma20: float | None = None
    volume_ratio: float | None = None
    reasoning: str = Field(min_length=1)
    evidence_summary: str = Field(min_length=1)
    invalidation: str = Field(min_length=1)
    provider_status: str = Field(min_length=1)
    signal_source: str = Field(min_length=1, default="psx_technical_scanner")
    llm_used: bool = False
    llm_status: str = Field(min_length=1, default="not_requested")
    timestamp: UTCDateTime | None = None
