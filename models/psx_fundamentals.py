"""PSX Batch 3 fundamental, dividend, and quality contracts."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import Field

from models.common import PlatformModel, UTCDateTime


class PSXCoverageLevel(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class PSXFundamentalClassification(StrEnum):
    STRONG = "Strong fundamentals"
    ACCEPTABLE = "Acceptable fundamentals"
    MIXED = "Mixed"
    WEAK = "Weak"
    INSUFFICIENT_DATA = "Insufficient data"


class PSXPayoutRatioStatus(StrEnum):
    AVAILABLE = "available"
    NO_DIVIDEND = "no_dividend"
    MISSING_EPS = "missing_eps"
    ZERO_EPS = "zero_eps"
    NEGATIVE_EPS = "negative_eps"
    STALE_DIVIDEND_HISTORY = "stale_dividend_history"
    UNAVAILABLE = "unavailable"


class PSXFundamentalSnapshot(PlatformModel):
    symbol: str = Field(min_length=1)
    exchange: str = Field(min_length=1, default="PSX")
    provider_symbol: str = Field(min_length=1)
    market_id: str = Field(min_length=1, default="equity:psx")
    company_name: str | None = None
    sector: str | None = None
    currency: str = Field(min_length=1, default="PKR")
    latest_price: float | None = Field(default=None, gt=0)
    market_cap: float | None = Field(default=None, ge=0)
    trailing_eps: float | None = None
    forward_eps: float | None = None
    trailing_pe: float | None = None
    forward_pe: float | None = None
    book_value_per_share: float | None = None
    price_to_book: float | None = None
    return_on_equity: float | None = None
    return_on_assets: float | None = None
    profit_margin: float | None = None
    operating_margin: float | None = None
    revenue: float | None = None
    revenue_growth: float | None = None
    net_income: float | None = None
    earnings_growth: float | None = None
    debt_to_equity: float | None = None
    current_ratio: float | None = None
    free_cash_flow: float | None = None
    shares_outstanding: float | None = Field(default=None, ge=0)
    provider: str = Field(min_length=1)
    last_updated: UTCDateTime


class PSXStatementSnapshot(PlatformModel):
    symbol: str = Field(min_length=1)
    period_end: date
    revenue: float | None = None
    gross_profit: float | None = None
    operating_profit: float | None = None
    net_income: float | None = None
    eps: float | None = None
    assets: float | None = None
    liabilities: float | None = None
    equity: float | None = None
    operating_cash_flow: float | None = None
    free_cash_flow: float | None = None
    source: str = Field(min_length=1)


class PSXDividendRecord(PlatformModel):
    symbol: str = Field(min_length=1)
    exchange: str = Field(min_length=1, default="PSX")
    ex_date: UTCDateTime
    cash_dividend_per_share: float = Field(ge=0)
    currency: str = Field(min_length=1, default="PKR")
    source: str = Field(min_length=1)


class PSXPayoutRatio(PlatformModel):
    ratio: float | None = None
    status: PSXPayoutRatioStatus
    reason: str = Field(min_length=1)


class PSXDividendMetrics(PlatformModel):
    symbol: str = Field(min_length=1)
    latest_annual_dividend_per_share: float | None = Field(default=None, ge=0)
    trailing_twelve_month_dividend_per_share: float | None = Field(default=None, ge=0)
    current_dividend_yield: float | None = Field(default=None, ge=0)
    payments_per_year: int | None = Field(default=None, ge=0)
    dividend_paying_years: int = Field(ge=0, default=0)
    consecutive_dividend_paying_years: int | None = Field(default=None, ge=0)
    dividend_growth_rate: float | None = None
    dividend_cagr: float | None = None
    payout_consistency_score: float | None = Field(default=None, ge=0, le=100)
    years_with_dividend_cuts: tuple[int, ...] = Field(default_factory=tuple)
    years_with_no_dividend: tuple[int, ...] = Field(default_factory=tuple)
    dividend_volatility: float | None = Field(default=None, ge=0)
    history_available: bool = False
    payout_ratio: PSXPayoutRatio


class PSXFundamentalQualityAssessment(PlatformModel):
    symbol: str = Field(min_length=1)
    classification: PSXFundamentalClassification
    overall_score: float | None = Field(default=None, ge=0, le=100)
    coverage_level: PSXCoverageLevel
    coverage_percent: float = Field(ge=0, le=100)
    component_scores: dict[str, float | None] = Field(default_factory=dict)
    evidence: tuple[str, ...] = Field(default_factory=tuple)
    missing_fields: tuple[str, ...] = Field(default_factory=tuple)
    sector_cautions: tuple[str, ...] = Field(default_factory=tuple)
    reason_summary: str = Field(min_length=1)


class PSXFundamentalAnalysis(PlatformModel):
    symbol: str = Field(min_length=1)
    snapshot: PSXFundamentalSnapshot | None = None
    annual_statements: tuple[PSXStatementSnapshot, ...] = Field(default_factory=tuple)
    dividend_history: tuple[PSXDividendRecord, ...] = Field(default_factory=tuple)
    dividend_metrics: PSXDividendMetrics
    quality: PSXFundamentalQualityAssessment
    provider_status: str = Field(min_length=1)
    provider_errors: tuple[str, ...] = Field(default_factory=tuple)
