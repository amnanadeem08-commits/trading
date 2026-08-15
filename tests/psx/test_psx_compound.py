from __future__ import annotations

from datetime import UTC, datetime

import pytest

from models.psx_compound import (
    PSXCompoundRequest,
    PSXCompoundScenarioName,
    PSXContributionTiming,
    PSXShareMode,
)
from models.psx_fundamentals import (
    PSXCoverageLevel,
    PSXDividendMetrics,
    PSXDividendRecord,
    PSXFundamentalAnalysis,
    PSXFundamentalClassification,
    PSXFundamentalQualityAssessment,
    PSXFundamentalSnapshot,
    PSXPayoutRatio,
    PSXPayoutRatioStatus,
)
from psx.compound import (
    PSXCompoundContext,
    PSXCompoundValidationError,
    analyze_psx_compound_bundle,
    build_custom_assumptions,
    compare_reinvestment_effect,
    project_psx_compound,
    suggest_psx_compound_scenarios,
)


def _context(
    *,
    symbol: str = 'MEBL',
    price: float = 100.0,
    dividend: float = 5.0,
    price_cagr: float | None = 0.06,
    dividend_cagr: float | None = 0.03,
    classification: PSXFundamentalClassification = PSXFundamentalClassification.ACCEPTABLE,
    coverage_level: PSXCoverageLevel = PSXCoverageLevel.HIGH,
    coverage_percent: float = 70.0,
    consistency: float | None = 80.0,
    payout_status: PSXPayoutRatioStatus = PSXPayoutRatioStatus.AVAILABLE,
    sector: str | None = 'Financial Services',
    earnings_growth: float | None = 0.10,
) -> PSXCompoundContext:
    snapshot = PSXFundamentalSnapshot(
        symbol=symbol,
        provider_symbol=f'{symbol}.KA',
        company_name=f'{symbol} Company',
        sector=sector,
        latest_price=price,
        market_cap=1000.0,
        trailing_eps=10.0,
        forward_eps=11.0,
        trailing_pe=10.0,
        forward_pe=9.5,
        book_value_per_share=60.0,
        price_to_book=1.5,
        return_on_equity=0.18,
        return_on_assets=0.02,
        profit_margin=0.15,
        operating_margin=0.17,
        revenue=1000.0,
        revenue_growth=0.08,
        net_income=100.0,
        earnings_growth=earnings_growth,
        debt_to_equity=0.8,
        current_ratio=1.3,
        free_cash_flow=120.0,
        shares_outstanding=100.0,
        provider='test',
        last_updated=datetime(2026, 8, 14, tzinfo=UTC),
    )
    payout = PSXPayoutRatio(ratio=0.5 if payout_status == PSXPayoutRatioStatus.AVAILABLE else None, status=payout_status, reason='test')
    dividend_metrics = PSXDividendMetrics(
        symbol=symbol,
        latest_annual_dividend_per_share=dividend,
        trailing_twelve_month_dividend_per_share=dividend,
        current_dividend_yield=dividend / price if price else None,
        payments_per_year=2,
        dividend_paying_years=5,
        consecutive_dividend_paying_years=5,
        dividend_growth_rate=0.02,
        dividend_cagr=dividend_cagr,
        payout_consistency_score=consistency,
        years_with_dividend_cuts=(),
        years_with_no_dividend=(),
        dividend_volatility=0.1,
        history_available=dividend > 0,
        payout_ratio=payout,
    )
    quality = PSXFundamentalQualityAssessment(
        symbol=symbol,
        classification=classification,
        overall_score=72.0,
        coverage_level=coverage_level,
        coverage_percent=coverage_percent,
        component_scores={'profitability': 75.0},
        evidence=('test evidence',),
        missing_fields=(),
        sector_cautions=(),
        reason_summary='test reason',
    )
    history = (
        PSXDividendRecord(symbol=symbol, ex_date=datetime(2025, 9, 1, tzinfo=UTC), cash_dividend_per_share=dividend / 2, source='test'),
        PSXDividendRecord(symbol=symbol, ex_date=datetime(2026, 3, 1, tzinfo=UTC), cash_dividend_per_share=dividend / 2, source='test'),
    ) if dividend > 0 else ()
    analysis = PSXFundamentalAnalysis(
        symbol=symbol,
        snapshot=snapshot,
        annual_statements=(),
        dividend_history=history,
        dividend_metrics=dividend_metrics,
        quality=quality,
        provider_status='ok',
        provider_errors=(),
    )
    from models.psx_compound import PSXCompoundObservedData
    observed = PSXCompoundObservedData(
        symbol=symbol,
        company_name=snapshot.company_name,
        starting_share_price=price,
        current_ttm_dividend_per_share=dividend,
        current_dividend_yield=dividend / price if price else None,
        historical_price_cagr=price_cagr,
        historical_dividend_cagr=dividend_cagr,
        historical_price_years=5.0 if price_cagr is not None else None,
        fundamental_classification=classification,
        coverage_level=coverage_level,
        coverage_percent=coverage_percent,
        dividend_consistency_score=consistency,
        payout_ratio_status=payout_status,
        latest_observed_at=datetime(2026, 8, 14, tzinfo=UTC),
    )
    return PSXCompoundContext(fundamental_analysis=analysis, observed_data=observed)


def test_zero_growth_zero_dividend_keeps_value_flat_without_reinvestment() -> None:
    context = _context(dividend=0.0)
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=5, reinvest_dividends=False, price_growth_rate=0.0, dividend_growth_rate=0.0, share_mode=PSXShareMode.FRACTIONAL)
    result = project_psx_compound(request, context=context, assumptions=build_custom_assumptions(request))

    assert result.ending_shares == 1000.0
    assert result.total_portfolio_value == 100000.0
    assert result.total_dividends_received == 0.0


def test_price_growth_only_increases_value() -> None:
    context = _context(dividend=0.0)
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=5, reinvest_dividends=False, price_growth_rate=0.10, dividend_growth_rate=0.0, share_mode=PSXShareMode.FRACTIONAL)
    result = project_psx_compound(request, context=context, assumptions=build_custom_assumptions(request))

    assert result.ending_share_price > context.observed_data.starting_share_price
    assert result.total_portfolio_value > 100000.0


def test_dividend_only_with_reinvestment_increases_shares() -> None:
    context = _context(price_cagr=0.0, dividend_cagr=0.0)
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=5, reinvest_dividends=True, price_growth_rate=0.0, dividend_growth_rate=0.0, share_mode=PSXShareMode.FRACTIONAL)
    result = project_psx_compound(request, context=context, assumptions=build_custom_assumptions(request))

    assert result.ending_shares > result.starting_shares
    assert result.total_dividends_reinvested > 0.0


def test_whole_share_mode_preserves_residual_cash_and_fractional_mode_does_not() -> None:
    context = _context(price=333.0, dividend=0.0)
    whole_request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=1000.0, horizon_years=1, reinvest_dividends=False, price_growth_rate=0.0, dividend_growth_rate=0.0, share_mode=PSXShareMode.WHOLE)
    frac_request = whole_request.model_copy(update={'share_mode': PSXShareMode.FRACTIONAL})

    whole_result = project_psx_compound(whole_request, context=context, assumptions=build_custom_assumptions(whole_request))
    frac_result = project_psx_compound(frac_request, context=context, assumptions=build_custom_assumptions(frac_request))

    assert whole_result.starting_shares == 3.0
    assert whole_result.accumulated_cash > 0.0
    assert frac_result.accumulated_cash == 0.0
    assert frac_result.starting_shares > whole_result.starting_shares


def test_annual_additional_contribution_increases_total_contributed_capital() -> None:
    context = _context(dividend=0.0)
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=3, reinvest_dividends=False, price_growth_rate=0.0, dividend_growth_rate=0.0, annual_additional_investment_pkr=10000.0, contribution_timing=PSXContributionTiming.END_OF_YEAR, share_mode=PSXShareMode.FRACTIONAL)
    result = project_psx_compound(request, context=context, assumptions=build_custom_assumptions(request))

    assert result.additional_contributions == 30000.0
    assert result.total_contributed_capital == 130000.0


def test_scenario_policy_returns_conservative_base_and_optimistic_with_caps() -> None:
    context = _context(price_cagr=0.50, dividend_cagr=0.40, classification=PSXFundamentalClassification.STRONG, consistency=90.0)
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=10)
    scenarios = suggest_psx_compound_scenarios(context, request)
    by_name = {item.scenario_name: item for item in scenarios}

    assert by_name[PSXCompoundScenarioName.CONSERVATIVE].price_growth_rate <= by_name[PSXCompoundScenarioName.BASE].price_growth_rate
    assert by_name[PSXCompoundScenarioName.BASE].price_growth_rate <= by_name[PSXCompoundScenarioName.OPTIMISTIC].price_growth_rate
    assert by_name[PSXCompoundScenarioName.OPTIMISTIC].price_growth_rate <= 0.16
    assert by_name[PSXCompoundScenarioName.OPTIMISTIC].dividend_growth_rate <= 0.12
    assert by_name[PSXCompoundScenarioName.OPTIMISTIC].caps_or_floors_applied


def test_invalid_inputs_are_rejected() -> None:
    context = _context()
    bad_request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=5, price_growth_rate=2.0, dividend_growth_rate=0.0)
    with pytest.raises(PSXCompoundValidationError):
        build_custom_assumptions(bad_request)

    from models.psx_compound import PSXCompoundObservedData

    with pytest.raises(Exception):
        PSXCompoundObservedData.model_validate({
            **context.observed_data.model_dump(mode='python'),
            'starting_share_price': 0.0,
        })


def test_dividend_cuts_and_zero_dividend_do_not_break_simulation() -> None:
    zero_context = _context(dividend=0.0, dividend_cagr=None, consistency=None, payout_status=PSXPayoutRatioStatus.NO_DIVIDEND)
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=5, reinvest_dividends=True, price_growth_rate=0.05, dividend_growth_rate=-0.50, share_mode=PSXShareMode.FRACTIONAL)
    result = project_psx_compound(request, context=zero_context, assumptions=build_custom_assumptions(request))

    assert result.total_dividends_received == 0.0
    assert result.total_portfolio_value > 0.0


def test_yearly_rows_reconcile_with_final_totals() -> None:
    context = _context()
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=4, reinvest_dividends=True, price_growth_rate=0.06, dividend_growth_rate=0.03, share_mode=PSXShareMode.FRACTIONAL)
    result = project_psx_compound(request, context=context, assumptions=build_custom_assumptions(request))

    final_row = result.yearly_schedule[-1]
    assert final_row.ending_shares == result.ending_shares
    assert final_row.total_portfolio_value == result.total_portfolio_value
    assert final_row.ending_market_value + final_row.residual_cash == final_row.total_portfolio_value


def test_reinvestment_comparison_and_bundle_for_mocked_mebl() -> None:
    context = _context(symbol='MEBL', classification=PSXFundamentalClassification.ACCEPTABLE)
    request = PSXCompoundRequest(symbol='MEBL', initial_investment_pkr=100000.0, horizon_years=10, reinvest_dividends=True)
    bundle = analyze_psx_compound_bundle(request, context=context, technical_signal='BUY')
    comparison = compare_reinvestment_effect(request, context=context, assumptions=bundle.scenario_results[1].assumptions)

    assert len(bundle.scenario_results) == 3
    assert {item.assumptions.scenario_name for item in bundle.scenario_results} == {
        PSXCompoundScenarioName.CONSERVATIVE,
        PSXCompoundScenarioName.BASE,
        PSXCompoundScenarioName.OPTIMISTIC,
    }
    assert comparison.reinvested_total_value >= comparison.cash_dividend_total_value
    assert bundle.technical_signal == 'BUY'


def test_cross_market_safety_no_binance_or_broker_usage_needed() -> None:
    context = _context(symbol='HBL')
    request = PSXCompoundRequest(symbol='HBL', initial_investment_pkr=100000.0, horizon_years=5)
    bundle = analyze_psx_compound_bundle(request, context=context)

    assert bundle.symbol == 'HBL'
    assert bundle.historical_simulation_available is False
