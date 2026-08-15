"""PMEX Batch 2 deterministic scanner and proxy-simulation contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from backtesting.contracts.report import BacktestReport
from models.common import PlatformModel, UTCDateTime


class PMEXScanStatus(StrEnum):
    """Per-symbol PMEX scanner status."""

    OK = "ok"
    INSUFFICIENT_DATA = "insufficient_data"
    EMPTY_HISTORY = "empty_history"
    PROVIDER_ERROR = "provider_error"


class PMEXTechnicalSignal(PlatformModel):
    """Deterministic PMEX scanner output row."""

    symbol: str = Field(min_length=1)
    underlying: str = Field(min_length=1)
    provider_symbol: str = Field(min_length=1)
    market_id: str = Field(min_length=1, default="commodity:pmex")
    status: PMEXScanStatus
    data_status: str = Field(min_length=1)
    provider_status: str = Field(min_length=1)
    signal: str = Field(min_length=1)
    confidence: str = Field(min_length=1)
    score: float | None = None
    latest_price: float | None = Field(default=None, gt=0)
    ema20: float | None = None
    ema50: float | None = None
    rsi: float | None = None
    macd: float | None = None
    macd_signal: float | None = None
    macd_histogram: float | None = None
    macd_state: str | None = None
    atr14: float | None = None
    volume_sma20: float | None = None
    volume_ratio: float | None = None
    volatility_pct: float | None = None
    volatility_status: str = Field(min_length=1)
    stop_distance_pct: float | None = None
    proxy_contract_status: str = Field(min_length=1)
    contract_metadata_status: str = Field(min_length=1)
    metadata_coverage: str = Field(min_length=1)
    contract_month: str = Field(min_length=1, default="unavailable")
    expiry_date: str = Field(min_length=1, default="unavailable")
    lot_size: str = Field(min_length=1, default="unavailable")
    tick_size: str = Field(min_length=1, default="unavailable")
    reasoning: str = Field(min_length=1)
    evidence_summary: str = Field(min_length=1)
    invalidation: str = Field(min_length=1)
    signal_source: str = Field(min_length=1, default="pmex_technical_scanner")
    llm_used: bool = False
    llm_status: str = Field(min_length=1, default="not_requested")
    timestamp: UTCDateTime | None = None


class PMEXProxySimulationResult(PlatformModel):
    """Shared wrapper around PMEX proxy-data backtest results."""

    symbol: str = Field(min_length=1)
    provider_symbol: str = Field(min_length=1)
    label: str = Field(min_length=1, default="Proxy-data simulation")
    metadata_coverage: str = Field(min_length=1)
    report: BacktestReport
