"""PSX Batch 4 compound investment analyzer contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, field_validator

from models.common import PlatformModel, UTCDateTime
from models.psx_fundamentals import (
    PSXCoverageLevel,
    PSXFundamentalClassification,
    PSXPayoutRatioStatus,
)


class PSXShareMode(StrEnum):
    WHOLE = "whole"
    FRACTIONAL = "fractional"


class PSXContributionTiming(StrEnum):
    START_OF_YEAR = "start_of_year"
    END_OF_YEAR = "end_of_year"


class PSXCompoundScenarioName(StrEnum):
    CONSERVATIVE = "Conservative"
    BASE = "Base"
    OPTIMISTIC = "Optimistic"
    CUSTOM = "Custom"


class PSXCompoundRequest(PlatformModel):
    symbol: str = Field(min_length=1)
    initial_investment_pkr: float = Field(gt=0)
    horizon_years: int = Field(ge=1, le=50)
    reinvest_dividends: bool = True
    price_growth_rate: float | None = None
    dividend_growth_rate: float | None = None
    annual_additional_investment_pkr: float = Field(default=0.0, ge=0)
    contribution_timing: PSXContributionTiming = PSXContributionTiming.END_OF_YEAR
    dividend_tax_rate: float | None = Field(default=None, ge=0, le=1)
    transaction_cost_rate: float | None = Field(default=None, ge=0, le=1)
    share_mode: PSXShareMode = PSXShareMode.WHOLE
    scenario_name: PSXCompoundScenarioName | None = None

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("price_growth_rate", "dividend_growth_rate")
    @classmethod
    def reject_non_finite_rates(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("Growth assumptions must be finite.")
        return value


class PSXCompoundObservedData(PlatformModel):
    symbol: str = Field(min_length=1)
    company_name: str | None = None
    starting_share_price: float = Field(gt=0)
    current_ttm_dividend_per_share: float = Field(ge=0, default=0)
    current_dividend_yield: float | None = Field(default=None, ge=0)
    historical_price_cagr: float | None = None
    historical_dividend_cagr: float | None = None
    historical_price_years: float | None = Field(default=None, ge=0)
    fundamental_classification: PSXFundamentalClassification
    coverage_level: PSXCoverageLevel
    coverage_percent: float = Field(ge=0, le=100)
    dividend_consistency_score: float | None = Field(default=None, ge=0, le=100)
    payout_ratio_status: PSXPayoutRatioStatus
    latest_observed_at: UTCDateTime | None = None


class PSXCompoundAssumptions(PlatformModel):
    scenario_name: PSXCompoundScenarioName
    price_growth_rate: float
    dividend_growth_rate: float
    reinvest_dividends: bool
    annual_additional_investment_pkr: float = Field(ge=0)
    contribution_timing: PSXContributionTiming
    dividend_tax_rate: float = Field(ge=0, le=1, default=0)
    transaction_cost_rate: float = Field(ge=0, le=1, default=0)
    share_mode: PSXShareMode
    rationale: tuple[str, ...] = Field(default_factory=tuple)
    caps_or_floors_applied: tuple[str, ...] = Field(default_factory=tuple)


class PSXCompoundYearRow(PlatformModel):
    year_number: int = Field(ge=1)
    beginning_shares: float = Field(ge=0)
    beginning_share_price: float = Field(gt=0)
    annual_dividend_per_share: float = Field(ge=0)
    dividend_cash_received: float = Field(ge=0)
    dividend_reinvestment_amount: float = Field(ge=0)
    additional_contribution: float = Field(ge=0)
    shares_purchased_from_reinvestment: float = Field(ge=0)
    shares_purchased_from_contribution: float = Field(ge=0)
    ending_shares: float = Field(ge=0)
    ending_share_price: float = Field(gt=0)
    ending_market_value: float = Field(ge=0)
    residual_cash: float = Field(ge=0)
    total_portfolio_value: float = Field(ge=0)


class PSXCompoundScenarioResult(PlatformModel):
    symbol: str = Field(min_length=1)
    observed_data: PSXCompoundObservedData
    assumptions: PSXCompoundAssumptions
    yearly_schedule: tuple[PSXCompoundYearRow, ...] = Field(default_factory=tuple)
    initial_investment_pkr: float = Field(gt=0)
    horizon_years: int = Field(ge=1)
    starting_shares: float = Field(ge=0)
    starting_residual_cash: float = Field(ge=0)
    ending_share_price: float = Field(gt=0)
    ending_shares: float = Field(ge=0)
    ending_equity_value: float = Field(ge=0)
    accumulated_cash: float = Field(ge=0)
    total_portfolio_value: float = Field(ge=0)
    total_dividends_received: float = Field(ge=0)
    total_dividends_reinvested: float = Field(ge=0)
    additional_contributions: float = Field(ge=0)
    total_contributed_capital: float = Field(gt=0)
    absolute_gain: float
    projected_annualized_return: float | None = None
    income_generated: float = Field(ge=0)


class PSXReinvestmentComparison(PlatformModel):
    scenario_name: PSXCompoundScenarioName
    reinvested_total_value: float = Field(ge=0)
    cash_dividend_total_value: float = Field(ge=0)
    reinvestment_value_difference: float
    reinvested_ending_shares: float = Field(ge=0)
    cash_dividend_ending_shares: float = Field(ge=0)


class PSXCompoundScenarioBundle(PlatformModel):
    symbol: str = Field(min_length=1)
    observed_data: PSXCompoundObservedData
    technical_signal: str | None = None
    scenario_results: tuple[PSXCompoundScenarioResult, ...] = Field(default_factory=tuple)
    reinvestment_comparisons: tuple[PSXReinvestmentComparison, ...] = Field(default_factory=tuple)
    historical_simulation_available: bool = False
    historical_simulation_note: str = Field(min_length=1)


class PSXCompoundComparisonRow(PlatformModel):
    symbol: str = Field(min_length=1)
    company_name: str | None = None
    scenario_name: PSXCompoundScenarioName
    starting_yield: float | None = Field(default=None, ge=0)
    dividend_consistency_score: float | None = Field(default=None, ge=0, le=100)
    coverage_level: PSXCoverageLevel
    coverage_percent: float = Field(ge=0, le=100)
    fundamental_classification: PSXFundamentalClassification
    value_5y: float | None = Field(default=None, ge=0)
    value_10y: float | None = Field(default=None, ge=0)
    value_15y: float | None = Field(default=None, ge=0)
    projected_annualized_return_5y: float | None = None
    projected_annualized_return_10y: float | None = None
    projected_annualized_return_15y: float | None = None
    dividends_generated_5y: float | None = Field(default=None, ge=0)
    dividends_generated_10y: float | None = Field(default=None, ge=0)
    dividends_generated_15y: float | None = Field(default=None, ge=0)
    ending_shares_5y: float | None = Field(default=None, ge=0)
    ending_shares_10y: float | None = Field(default=None, ge=0)
    ending_shares_15y: float | None = Field(default=None, ge=0)
    price_growth_rate: float
    dividend_growth_rate: float
    assumption_rationale: tuple[str, ...] = Field(default_factory=tuple)
