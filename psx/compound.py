"""PSX Batch 4 compound investment analyzer."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
import math

import pandas as pd
from pydantic import Field

from config.loader import load_yaml_config
from connectors.psx_foundation import PSXHistoricalDataProvider
from models.common import ConfigurationError, PlatformError, PlatformModel
from models.psx_compound import (
    PSXCompoundAssumptions,
    PSXCompoundComparisonRow,
    PSXCompoundObservedData,
    PSXCompoundRequest,
    PSXCompoundScenarioBundle,
    PSXCompoundScenarioName,
    PSXCompoundScenarioResult,
    PSXCompoundYearRow,
    PSXContributionTiming,
    PSXReinvestmentComparison,
    PSXShareMode,
)
from models.psx_fundamentals import (
    PSXCoverageLevel,
    PSXFundamentalAnalysis,
    PSXFundamentalClassification,
    PSXPayoutRatioStatus,
)
from psx.fundamentals import analyze_psx_fundamentals


class PSXCompoundSettings(PlatformModel):
    default_horizons: tuple[int, ...] = Field(default_factory=lambda: (5, 10, 15))
    default_share_mode: PSXShareMode = PSXShareMode.WHOLE
    default_reinvest_dividends: bool = True
    default_contribution_timing: PSXContributionTiming = PSXContributionTiming.END_OF_YEAR
    historical_price_years: int = Field(ge=1, default=5)
    historical_price_min_years: int = Field(ge=1, default=2)
    neutral_price_growth_rate: float = 0.06
    neutral_dividend_growth_rate: float = 0.02
    scenario_price_spread: float = Field(ge=0, default=0.03)
    scenario_dividend_spread: float = Field(ge=0, default=0.02)
    derived_price_growth_min: float = -0.10
    derived_dividend_growth_min: float = -0.25
    derived_price_growth_caps: dict[str, float] = Field(default_factory=dict)
    derived_dividend_growth_caps: dict[str, float] = Field(default_factory=dict)
    manual_price_growth_min: float = -0.50
    manual_price_growth_max: float = 0.40
    manual_dividend_growth_min: float = -0.80
    manual_dividend_growth_max: float = 0.25
    strong_quality_bonus: float = 0.01
    weak_quality_penalty: float = 0.03
    low_coverage_dampening: float = 0.50
    optimistic_dividend_consistency_bonus_threshold: float = 70.0
    optimistic_dividend_consistency_bonus: float = 0.01
    dividend_cut_penalty: float = 0.01
    default_dividend_tax_rate: float | None = Field(default=None, ge=0, le=1)
    default_transaction_cost_rate: float | None = Field(default=None, ge=0, le=1)


class PSXCompoundValidationError(PlatformError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="psx_compound_validation_error")


@dataclass(frozen=True)
class PSXCompoundContext:
    fundamental_analysis: PSXFundamentalAnalysis
    observed_data: PSXCompoundObservedData


@lru_cache(maxsize=1)
def load_psx_compound_settings() -> PSXCompoundSettings:
    payload = load_yaml_config("psx_compound.yaml").get("psx_compound", {})
    if not isinstance(payload, dict):
        raise ConfigurationError("psx_compound.yaml must define a psx_compound mapping")
    normalized = dict(payload)
    if "default_horizons" in normalized and isinstance(normalized["default_horizons"], list):
        normalized["default_horizons"] = tuple(int(item) for item in normalized["default_horizons"])
    if "default_share_mode" in normalized:
        normalized["default_share_mode"] = PSXShareMode(str(normalized["default_share_mode"]))
    if "default_contribution_timing" in normalized:
        normalized["default_contribution_timing"] = PSXContributionTiming(str(normalized["default_contribution_timing"]))
    return PSXCompoundSettings.model_validate(normalized)


def clear_psx_compound_settings_cache() -> None:
    load_psx_compound_settings.cache_clear()


def build_psx_compound_context(
    symbol: str,
    *,
    fundamental_analysis: PSXFundamentalAnalysis | None = None,
    history_provider: PSXHistoricalDataProvider | None = None,
) -> PSXCompoundContext:
    analysis = fundamental_analysis or analyze_psx_fundamentals(symbol)
    if analysis.snapshot is None or analysis.snapshot.latest_price is None or analysis.snapshot.latest_price <= 0:
        raise PSXCompoundValidationError(f"No valid starting share price is available for {symbol}.")

    historical_price_cagr = None
    historical_price_years = None
    latest_observed_at = analysis.snapshot.last_updated
    if history_provider is not None:
        try:
            settings = load_psx_compound_settings()
            result = history_provider.fetch_daily_history(
                symbol,
                start=(datetime.now(UTC) - timedelta(days=settings.historical_price_years * 365)).date(),
            )
            bars = result.bars
            if len(bars) >= 2:
                start_bar = bars[0]
                end_bar = bars[-1]
                years = max((end_bar.timestamp - start_bar.timestamp).days / 365.25, 0)
                if years >= settings.historical_price_min_years and start_bar.close > 0 and end_bar.close > 0:
                    historical_price_years = years
                    historical_price_cagr = (end_bar.close / start_bar.close) ** (1 / years) - 1
                    latest_observed_at = end_bar.timestamp
        except Exception:
            historical_price_cagr = None
            historical_price_years = None

    observed_data = PSXCompoundObservedData(
        symbol=analysis.symbol,
        company_name=analysis.snapshot.company_name,
        starting_share_price=analysis.snapshot.latest_price,
        current_ttm_dividend_per_share=analysis.dividend_metrics.trailing_twelve_month_dividend_per_share or 0.0,
        current_dividend_yield=analysis.dividend_metrics.current_dividend_yield,
        historical_price_cagr=historical_price_cagr,
        historical_dividend_cagr=analysis.dividend_metrics.dividend_cagr,
        historical_price_years=historical_price_years,
        fundamental_classification=analysis.quality.classification,
        coverage_level=analysis.quality.coverage_level,
        coverage_percent=analysis.quality.coverage_percent,
        dividend_consistency_score=analysis.dividend_metrics.payout_consistency_score,
        payout_ratio_status=analysis.dividend_metrics.payout_ratio.status,
        latest_observed_at=latest_observed_at,
    )
    return PSXCompoundContext(fundamental_analysis=analysis, observed_data=observed_data)


def suggest_psx_compound_scenarios(
    context: PSXCompoundContext,
    request: PSXCompoundRequest,
) -> tuple[PSXCompoundAssumptions, ...]:
    settings = load_psx_compound_settings()
    observed = context.observed_data
    base_price = observed.historical_price_cagr if observed.historical_price_cagr is not None else settings.neutral_price_growth_rate
    base_dividend = observed.historical_dividend_cagr if observed.historical_dividend_cagr is not None else (
        context.fundamental_analysis.dividend_metrics.dividend_growth_rate
        if context.fundamental_analysis.dividend_metrics.dividend_growth_rate is not None
        else settings.neutral_dividend_growth_rate
    )

    rationale_bits = []
    if observed.historical_price_cagr is not None:
        rationale_bits.append(f"historical price CAGR observed at {observed.historical_price_cagr:.2%}")
    else:
        rationale_bits.append(f"historical price CAGR unavailable; neutral price growth {settings.neutral_price_growth_rate:.2%} used")
    if observed.historical_dividend_cagr is not None:
        rationale_bits.append(f"historical dividend CAGR observed at {observed.historical_dividend_cagr:.2%}")
    else:
        rationale_bits.append(f"historical dividend CAGR unavailable; neutral dividend growth {settings.neutral_dividend_growth_rate:.2%} used")

    if observed.fundamental_classification == PSXFundamentalClassification.STRONG:
        base_price += settings.strong_quality_bonus
        base_dividend += settings.strong_quality_bonus / 2
        rationale_bits.append("strong fundamentals modestly support base assumptions")
    elif observed.fundamental_classification == PSXFundamentalClassification.WEAK:
        base_price -= settings.weak_quality_penalty
        base_dividend -= settings.weak_quality_penalty / 2
        rationale_bits.append("weak fundamentals reduce base assumptions")

    if observed.coverage_level == PSXCoverageLevel.LOW:
        base_price = settings.neutral_price_growth_rate + (base_price - settings.neutral_price_growth_rate) * settings.low_coverage_dampening
        base_dividend = settings.neutral_dividend_growth_rate + (base_dividend - settings.neutral_dividend_growth_rate) * settings.low_coverage_dampening
        rationale_bits.append("low data coverage dampens historical signals toward neutral")

    dividend_metrics = context.fundamental_analysis.dividend_metrics
    if dividend_metrics.years_with_dividend_cuts:
        base_dividend -= settings.dividend_cut_penalty
        rationale_bits.append("historical dividend cuts reduce dividend-growth assumptions")

    conservative = _derive_assumptions(
        request,
        scenario_name=PSXCompoundScenarioName.CONSERVATIVE,
        price_rate=base_price - settings.scenario_price_spread,
        dividend_rate=base_dividend - settings.scenario_dividend_spread,
        rationale=rationale_bits + ["conservative spread applied"],
    )
    base = _derive_assumptions(
        request,
        scenario_name=PSXCompoundScenarioName.BASE,
        price_rate=base_price,
        dividend_rate=base_dividend,
        rationale=rationale_bits + ["base scenario anchored to observed and neutral evidence"],
    )
    optimistic_dividend = base_dividend + settings.scenario_dividend_spread
    if (observed.dividend_consistency_score or 0) >= settings.optimistic_dividend_consistency_bonus_threshold:
        optimistic_dividend += settings.optimistic_dividend_consistency_bonus
    optimistic = _derive_assumptions(
        request,
        scenario_name=PSXCompoundScenarioName.OPTIMISTIC,
        price_rate=base_price + settings.scenario_price_spread,
        dividend_rate=optimistic_dividend,
        rationale=rationale_bits + ["optimistic spread applied within configured caps"],
    )
    return (conservative, base, optimistic)


def _derive_assumptions(
    request: PSXCompoundRequest,
    *,
    scenario_name: PSXCompoundScenarioName,
    price_rate: float,
    dividend_rate: float,
    rationale: Sequence[str],
) -> PSXCompoundAssumptions:
    settings = load_psx_compound_settings()
    caps_applied: list[str] = []
    price_cap = settings.derived_price_growth_caps[scenario_name.name.lower()]
    dividend_cap = settings.derived_dividend_growth_caps[scenario_name.name.lower()]
    bounded_price = _cap_rate(price_rate, settings.derived_price_growth_min, price_cap, caps_applied, "price growth")
    bounded_dividend = _cap_rate(dividend_rate, settings.derived_dividend_growth_min, dividend_cap, caps_applied, "dividend growth")
    return PSXCompoundAssumptions(
        scenario_name=scenario_name,
        price_growth_rate=bounded_price,
        dividend_growth_rate=bounded_dividend,
        reinvest_dividends=request.reinvest_dividends,
        annual_additional_investment_pkr=request.annual_additional_investment_pkr,
        contribution_timing=request.contribution_timing,
        dividend_tax_rate=_resolve_optional_rate(request.dividend_tax_rate, settings.default_dividend_tax_rate),
        transaction_cost_rate=_resolve_optional_rate(request.transaction_cost_rate, settings.default_transaction_cost_rate),
        share_mode=request.share_mode,
        rationale=tuple(rationale),
        caps_or_floors_applied=tuple(caps_applied),
    )


def build_custom_assumptions(request: PSXCompoundRequest) -> PSXCompoundAssumptions:
    settings = load_psx_compound_settings()
    if request.price_growth_rate is None or request.dividend_growth_rate is None:
        raise PSXCompoundValidationError("Custom projections require explicit price and dividend growth assumptions.")
    _validate_manual_rate(
        request.price_growth_rate,
        minimum=settings.manual_price_growth_min,
        maximum=settings.manual_price_growth_max,
        label="price growth",
    )
    _validate_manual_rate(
        request.dividend_growth_rate,
        minimum=settings.manual_dividend_growth_min,
        maximum=settings.manual_dividend_growth_max,
        label="dividend growth",
    )
    return PSXCompoundAssumptions(
        scenario_name=request.scenario_name or PSXCompoundScenarioName.CUSTOM,
        price_growth_rate=request.price_growth_rate,
        dividend_growth_rate=request.dividend_growth_rate,
        reinvest_dividends=request.reinvest_dividends,
        annual_additional_investment_pkr=request.annual_additional_investment_pkr,
        contribution_timing=request.contribution_timing,
        dividend_tax_rate=_resolve_optional_rate(request.dividend_tax_rate, settings.default_dividend_tax_rate),
        transaction_cost_rate=_resolve_optional_rate(request.transaction_cost_rate, settings.default_transaction_cost_rate),
        share_mode=request.share_mode,
        rationale=("custom user assumptions supplied explicitly",),
        caps_or_floors_applied=(),
    )


def project_psx_compound(
    request: PSXCompoundRequest,
    *,
    context: PSXCompoundContext,
    assumptions: PSXCompoundAssumptions,
) -> PSXCompoundScenarioResult:
    _validate_request_against_context(request, context.observed_data)
    starting_price = context.observed_data.starting_share_price
    annual_dividend = context.observed_data.current_ttm_dividend_per_share
    transaction_cost_rate = assumptions.transaction_cost_rate
    dividend_tax_rate = assumptions.dividend_tax_rate

    starting_shares, starting_residual = _purchase_with_budget(
        request.initial_investment_pkr,
        starting_price,
        assumptions.share_mode,
        transaction_cost_rate,
    )
    shares = starting_shares
    contribution_cash_balance = starting_residual
    dividend_cash_balance = 0.0
    price = starting_price
    yearly_rows: list[PSXCompoundYearRow] = []
    total_dividends_received = 0.0
    total_dividends_reinvested = 0.0
    total_additional_contributions = 0.0

    for year_number in range(1, request.horizon_years + 1):
        beginning_shares = shares
        beginning_price = price
        shares_purchased_from_contribution = 0.0
        shares_purchased_from_reinvestment = 0.0
        contribution_amount = request.annual_additional_investment_pkr
        if assumptions.contribution_timing == PSXContributionTiming.START_OF_YEAR and contribution_amount > 0:
            purchased, leftover = _purchase_with_budget(
                contribution_amount,
                beginning_price,
                assumptions.share_mode,
                transaction_cost_rate,
            )
            shares += purchased
            shares_purchased_from_contribution = purchased
            contribution_cash_balance += leftover
            total_additional_contributions += contribution_amount

        net_dividend_cash = shares * max(annual_dividend, 0.0) * (1 - dividend_tax_rate)
        dividend_cash_balance += net_dividend_cash
        total_dividends_received += net_dividend_cash

        ending_price = max(0.01, beginning_price * (1 + assumptions.price_growth_rate))
        dividend_reinvestment_amount = 0.0
        if assumptions.reinvest_dividends and dividend_cash_balance > 0:
            purchased, leftover = _purchase_with_budget(
                dividend_cash_balance,
                ending_price,
                assumptions.share_mode,
                transaction_cost_rate,
            )
            shares += purchased
            shares_purchased_from_reinvestment = purchased
            dividend_reinvestment_amount = dividend_cash_balance - leftover
            dividend_cash_balance = leftover
            total_dividends_reinvested += dividend_reinvestment_amount

        if assumptions.contribution_timing == PSXContributionTiming.END_OF_YEAR and contribution_amount > 0:
            purchased, leftover = _purchase_with_budget(
                contribution_amount,
                ending_price,
                assumptions.share_mode,
                transaction_cost_rate,
            )
            shares += purchased
            shares_purchased_from_contribution = purchased
            contribution_cash_balance += leftover
            total_additional_contributions += contribution_amount

        ending_market_value = shares * ending_price
        residual_cash = contribution_cash_balance + dividend_cash_balance
        total_portfolio_value = ending_market_value + residual_cash
        yearly_rows.append(
            PSXCompoundYearRow(
                year_number=year_number,
                beginning_shares=round(beginning_shares, 8),
                beginning_share_price=round(beginning_price, 6),
                annual_dividend_per_share=round(max(annual_dividend, 0.0), 6),
                dividend_cash_received=round(net_dividend_cash, 6),
                dividend_reinvestment_amount=round(dividend_reinvestment_amount, 6),
                additional_contribution=round(contribution_amount, 6),
                shares_purchased_from_reinvestment=round(shares_purchased_from_reinvestment, 8),
                shares_purchased_from_contribution=round(shares_purchased_from_contribution, 8),
                ending_shares=round(shares, 8),
                ending_share_price=round(ending_price, 6),
                ending_market_value=round(ending_market_value, 6),
                residual_cash=round(residual_cash, 6),
                total_portfolio_value=round(total_portfolio_value, 6),
            )
        )
        price = ending_price
        annual_dividend = max(0.0, annual_dividend * (1 + assumptions.dividend_growth_rate))

    total_contributed = request.initial_investment_pkr + total_additional_contributions
    ending_equity_value = shares * price
    accumulated_cash = contribution_cash_balance + dividend_cash_balance
    total_portfolio_value = ending_equity_value + accumulated_cash
    absolute_gain = total_portfolio_value - total_contributed
    projected_annualized_return = _annualized_return(total_portfolio_value, total_contributed, request.horizon_years)
    return PSXCompoundScenarioResult(
        symbol=request.symbol,
        observed_data=context.observed_data,
        assumptions=assumptions,
        yearly_schedule=tuple(yearly_rows),
        initial_investment_pkr=request.initial_investment_pkr,
        horizon_years=request.horizon_years,
        starting_shares=round(starting_shares, 8),
        starting_residual_cash=round(starting_residual, 6),
        ending_share_price=round(price, 6),
        ending_shares=round(shares, 8),
        ending_equity_value=round(ending_equity_value, 6),
        accumulated_cash=round(accumulated_cash, 6),
        total_portfolio_value=round(total_portfolio_value, 6),
        total_dividends_received=round(total_dividends_received, 6),
        total_dividends_reinvested=round(total_dividends_reinvested, 6),
        additional_contributions=round(total_additional_contributions, 6),
        total_contributed_capital=round(total_contributed, 6),
        absolute_gain=round(absolute_gain, 6),
        projected_annualized_return=projected_annualized_return,
        income_generated=round(total_dividends_received, 6),
    )


def analyze_psx_compound_bundle(
    request: PSXCompoundRequest,
    *,
    context: PSXCompoundContext,
    technical_signal: str | None = None,
) -> PSXCompoundScenarioBundle:
    scenarios = suggest_psx_compound_scenarios(context, request)
    results = tuple(project_psx_compound(request, context=context, assumptions=assumption) for assumption in scenarios)
    comparisons = tuple(
        compare_reinvestment_effect(request, context=context, assumptions=result.assumptions)
        for result in results
    )
    return PSXCompoundScenarioBundle(
        symbol=request.symbol,
        observed_data=context.observed_data,
        technical_signal=technical_signal,
        scenario_results=results,
        reinvestment_comparisons=comparisons,
        historical_simulation_available=False,
        historical_simulation_note="Historical compounding backtest is deferred; current Batch 4 covers scenario-based future projections only.",
    )


def compare_reinvestment_effect(
    request: PSXCompoundRequest,
    *,
    context: PSXCompoundContext,
    assumptions: PSXCompoundAssumptions,
) -> PSXReinvestmentComparison:
    reinvested = project_psx_compound(request, context=context, assumptions=assumptions)
    no_reinvest_assumptions = assumptions.model_copy(update={"reinvest_dividends": False})
    cash_version = project_psx_compound(request, context=context, assumptions=no_reinvest_assumptions)
    return PSXReinvestmentComparison(
        scenario_name=assumptions.scenario_name,
        reinvested_total_value=reinvested.total_portfolio_value,
        cash_dividend_total_value=cash_version.total_portfolio_value,
        reinvestment_value_difference=round(reinvested.total_portfolio_value - cash_version.total_portfolio_value, 6),
        reinvested_ending_shares=reinvested.ending_shares,
        cash_dividend_ending_shares=cash_version.ending_shares,
    )


def compare_psx_compound_outlooks(
    symbols: Sequence[str],
    *,
    initial_investment_pkr: float,
    share_mode: PSXShareMode | None = None,
    reinvest_dividends: bool | None = None,
    history_provider: PSXHistoricalDataProvider | None = None,
) -> pd.DataFrame:
    settings = load_psx_compound_settings()
    rows: list[dict[str, object]] = []
    for symbol in symbols:
        context = build_psx_compound_context(symbol, history_provider=history_provider)
        request = PSXCompoundRequest(
            symbol=symbol,
            initial_investment_pkr=initial_investment_pkr,
            horizon_years=max(settings.default_horizons),
            reinvest_dividends=settings.default_reinvest_dividends if reinvest_dividends is None else reinvest_dividends,
            share_mode=settings.default_share_mode if share_mode is None else share_mode,
            contribution_timing=settings.default_contribution_timing,
        )
        base_assumptions = next(item for item in suggest_psx_compound_scenarios(context, request) if item.scenario_name == PSXCompoundScenarioName.BASE)
        scenarios_by_horizon = {}
        for horizon in settings.default_horizons:
            horizon_request = request.model_copy(update={"horizon_years": horizon})
            scenarios_by_horizon[horizon] = project_psx_compound(horizon_request, context=context, assumptions=base_assumptions)
        rows.append(
            PSXCompoundComparisonRow(
                symbol=symbol,
                company_name=context.observed_data.company_name,
                scenario_name=PSXCompoundScenarioName.BASE,
                starting_yield=context.observed_data.current_dividend_yield,
                dividend_consistency_score=context.observed_data.dividend_consistency_score,
                coverage_level=context.observed_data.coverage_level,
                coverage_percent=context.observed_data.coverage_percent,
                fundamental_classification=context.observed_data.fundamental_classification,
                value_5y=scenarios_by_horizon.get(5).total_portfolio_value if 5 in scenarios_by_horizon else None,
                value_10y=scenarios_by_horizon.get(10).total_portfolio_value if 10 in scenarios_by_horizon else None,
                value_15y=scenarios_by_horizon.get(15).total_portfolio_value if 15 in scenarios_by_horizon else None,
                projected_annualized_return_5y=scenarios_by_horizon.get(5).projected_annualized_return if 5 in scenarios_by_horizon else None,
                projected_annualized_return_10y=scenarios_by_horizon.get(10).projected_annualized_return if 10 in scenarios_by_horizon else None,
                projected_annualized_return_15y=scenarios_by_horizon.get(15).projected_annualized_return if 15 in scenarios_by_horizon else None,
                dividends_generated_5y=scenarios_by_horizon.get(5).total_dividends_received if 5 in scenarios_by_horizon else None,
                dividends_generated_10y=scenarios_by_horizon.get(10).total_dividends_received if 10 in scenarios_by_horizon else None,
                dividends_generated_15y=scenarios_by_horizon.get(15).total_dividends_received if 15 in scenarios_by_horizon else None,
                ending_shares_5y=scenarios_by_horizon.get(5).ending_shares if 5 in scenarios_by_horizon else None,
                ending_shares_10y=scenarios_by_horizon.get(10).ending_shares if 10 in scenarios_by_horizon else None,
                ending_shares_15y=scenarios_by_horizon.get(15).ending_shares if 15 in scenarios_by_horizon else None,
                price_growth_rate=base_assumptions.price_growth_rate,
                dividend_growth_rate=base_assumptions.dividend_growth_rate,
                assumption_rationale=base_assumptions.rationale,
            ).model_dump(mode="json")
        )
    return pd.DataFrame(rows)


def _purchase_with_budget(
    budget: float,
    price: float,
    share_mode: PSXShareMode,
    transaction_cost_rate: float,
) -> tuple[float, float]:
    if budget <= 0:
        return 0.0, 0.0
    if price <= 0:
        raise PSXCompoundValidationError("Starting share price must be positive.")
    unit_cost = price * (1 + transaction_cost_rate)
    if unit_cost <= 0 or not math.isfinite(unit_cost):
        raise PSXCompoundValidationError("Invalid transaction cost configuration.")
    if share_mode == PSXShareMode.FRACTIONAL:
        shares = budget / unit_cost
        residual = 0.0
    else:
        shares = math.floor(budget / unit_cost)
        residual = budget - shares * unit_cost
    if shares < 0 or residual < 0 or not math.isfinite(shares) or not math.isfinite(residual):
        raise PSXCompoundValidationError("Simulation produced invalid purchase results.")
    return float(shares), float(residual)


def _validate_request_against_context(request: PSXCompoundRequest, observed: PSXCompoundObservedData) -> None:
    if observed.starting_share_price <= 0:
        raise PSXCompoundValidationError("Starting share price must be positive.")
    if request.horizon_years <= 0:
        raise PSXCompoundValidationError("Projection horizon must be positive.")
    if request.initial_investment_pkr <= 0:
        raise PSXCompoundValidationError("Initial investment must be positive.")


def _validate_manual_rate(rate: float, *, minimum: float, maximum: float, label: str) -> None:
    if rate < minimum or rate > maximum:
        raise PSXCompoundValidationError(
            f"Manual {label} assumption {rate:.2%} is outside configured bounds {minimum:.2%} to {maximum:.2%}."
        )


def _cap_rate(rate: float, minimum: float, maximum: float, caps_applied: list[str], label: str) -> float:
    bounded = rate
    if bounded < minimum:
        bounded = minimum
        caps_applied.append(f"{label} floored at {minimum:.2%}")
    if bounded > maximum:
        bounded = maximum
        caps_applied.append(f"{label} capped at {maximum:.2%}")
    return bounded


def _resolve_optional_rate(value: float | None, fallback: float | None) -> float:
    resolved = fallback if value is None else value
    return 0.0 if resolved is None else float(resolved)


def _annualized_return(final_value: float, total_contributed: float, years: int) -> float | None:
    if final_value <= 0 or total_contributed <= 0 or years <= 0:
        return None
    return round((final_value / total_contributed) ** (1 / years) - 1, 6)
