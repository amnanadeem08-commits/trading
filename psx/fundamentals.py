"""Deterministic PSX fundamental and dividend analysis for Batch 3."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from statistics import pstdev

import pandas as pd

from connectors.psx_fundamentals import (
    PSXFundamentalProviderError,
    PSXFundamentalProviderResult,
    PSXFundamentalsProvider,
    load_psx_fundamentals_settings,
)
from models.psx_fundamentals import (
    PSXCoverageLevel,
    PSXDividendMetrics,
    PSXDividendRecord,
    PSXFundamentalAnalysis,
    PSXFundamentalClassification,
    PSXFundamentalQualityAssessment,
    PSXPayoutRatio,
    PSXPayoutRatioStatus,
)

_BANKING_KEYWORDS = ("bank", "banks", "financial services")


def is_banking_sector(sector: str | None) -> bool:
    if not sector:
        return False
    lowered = sector.strip().lower()
    return any(keyword in lowered for keyword in _BANKING_KEYWORDS)


def compute_dividend_metrics(
    symbol: str,
    history: Sequence[PSXDividendRecord],
    *,
    latest_price: float | None,
    trailing_eps: float | None,
) -> PSXDividendMetrics:
    settings = load_psx_fundamentals_settings()
    if not history:
        payout = PSXPayoutRatio(
            ratio=None,
            status=PSXPayoutRatioStatus.NO_DIVIDEND,
            reason="No cash dividend history available.",
        )
        return PSXDividendMetrics(
            symbol=symbol,
            payout_ratio=payout,
            history_available=False,
        )

    ordered = sorted(history, key=lambda item: item.ex_date)
    latest_date = ordered[-1].ex_date
    annual_totals: dict[int, float] = {}
    annual_counts: dict[int, int] = {}
    for record in ordered:
        year = record.ex_date.year
        annual_totals[year] = annual_totals.get(year, 0.0) + record.cash_dividend_per_share
        annual_counts[year] = annual_counts.get(year, 0) + 1

    years = sorted(annual_totals)
    latest_year = years[-1]
    latest_annual = annual_totals[latest_year]
    trailing_cutoff = latest_date - timedelta(days=365)
    ttm_dividend = sum(
        record.cash_dividend_per_share
        for record in ordered
        if record.ex_date >= trailing_cutoff
    )
    dividend_paying_years = len([year for year, total in annual_totals.items() if total > 0])

    consecutive = 0
    expected_year = latest_year
    for year in reversed(years):
        if year != expected_year or annual_totals[year] <= 0:
            break
        consecutive += 1
        expected_year -= 1

    years_with_cuts: list[int] = []
    years_with_no_dividend: list[int] = []
    prior_total: float | None = None
    if years:
        for year in range(years[0], years[-1] + 1):
            total = annual_totals.get(year, 0.0)
            if total <= 0:
                years_with_no_dividend.append(year)
            if prior_total is not None and total < prior_total:
                years_with_cuts.append(year)
            prior_total = total

    dividend_growth_rate = None
    if len(years) >= 2:
        previous_year_total = annual_totals[years[-2]]
        if previous_year_total > 0:
            dividend_growth_rate = (latest_annual - previous_year_total) / previous_year_total

    dividend_cagr = None
    if len(years) >= settings.dividend_cagr_min_years:
        start_year = years[0]
        start_total = annual_totals[start_year]
        periods = latest_year - start_year
        if periods > 0 and start_total > 0 and latest_annual > 0:
            dividend_cagr = (latest_annual / start_total) ** (1 / periods) - 1

    positive_totals = [total for total in annual_totals.values() if total > 0]
    dividend_volatility = None
    if len(positive_totals) >= 2:
        mean_total = sum(positive_totals) / len(positive_totals)
        if mean_total > 0:
            dividend_volatility = pstdev(positive_totals) / mean_total

    current_dividend_yield = None
    if latest_price not in (None, 0.0):
        current_dividend_yield = ttm_dividend / latest_price

    payout_ratio = compute_payout_ratio(
        annual_dividend=ttm_dividend,
        trailing_eps=trailing_eps,
        latest_dividend_date=latest_date,
    )
    payout_consistency_score = score_dividend_consistency(
        annual_totals=annual_totals,
        consecutive_years=consecutive,
        volatility=dividend_volatility,
        cut_years=years_with_cuts,
    )

    return PSXDividendMetrics(
        symbol=symbol,
        latest_annual_dividend_per_share=latest_annual,
        trailing_twelve_month_dividend_per_share=ttm_dividend,
        current_dividend_yield=current_dividend_yield,
        payments_per_year=annual_counts.get(latest_year),
        dividend_paying_years=dividend_paying_years,
        consecutive_dividend_paying_years=consecutive,
        dividend_growth_rate=dividend_growth_rate,
        dividend_cagr=dividend_cagr,
        payout_consistency_score=payout_consistency_score,
        years_with_dividend_cuts=tuple(years_with_cuts),
        years_with_no_dividend=tuple(years_with_no_dividend),
        dividend_volatility=dividend_volatility,
        history_available=True,
        payout_ratio=payout_ratio,
    )


def compute_payout_ratio(
    *,
    annual_dividend: float | None,
    trailing_eps: float | None,
    latest_dividend_date: datetime | None,
) -> PSXPayoutRatio:
    settings = load_psx_fundamentals_settings()
    if annual_dividend in (None, 0.0):
        return PSXPayoutRatio(
            ratio=None,
            status=PSXPayoutRatioStatus.NO_DIVIDEND,
            reason="No trailing dividend available for payout analysis.",
        )
    if latest_dividend_date is None or latest_dividend_date < datetime.now(UTC) - timedelta(days=settings.stale_dividend_days):
        return PSXPayoutRatio(
            ratio=None,
            status=PSXPayoutRatioStatus.STALE_DIVIDEND_HISTORY,
            reason="Dividend history is too stale for a defensible payout ratio.",
        )
    if trailing_eps is None:
        return PSXPayoutRatio(
            ratio=None,
            status=PSXPayoutRatioStatus.MISSING_EPS,
            reason="Trailing EPS is unavailable.",
        )
    if trailing_eps == 0:
        return PSXPayoutRatio(
            ratio=None,
            status=PSXPayoutRatioStatus.ZERO_EPS,
            reason="Trailing EPS is zero.",
        )
    if trailing_eps < 0:
        return PSXPayoutRatio(
            ratio=None,
            status=PSXPayoutRatioStatus.NEGATIVE_EPS,
            reason="Trailing EPS is negative.",
        )
    return PSXPayoutRatio(
        ratio=annual_dividend / trailing_eps,
        status=PSXPayoutRatioStatus.AVAILABLE,
        reason="Computed from trailing 12-month dividend per share and trailing EPS.",
    )


def score_dividend_consistency(
    *,
    annual_totals: dict[int, float],
    consecutive_years: int,
    volatility: float | None,
    cut_years: Sequence[int],
) -> float:
    if not annual_totals:
        return 0.0
    positive_years = len([value for value in annual_totals.values() if value > 0])
    score = 35.0
    score += min(positive_years * 4.0, 20.0)
    score += min(consecutive_years * 5.0, 25.0)
    score -= min(len(cut_years) * 10.0, 25.0)
    if volatility is not None:
        if volatility <= 0.15:
            score += 20.0
        elif volatility <= 0.35:
            score += 10.0
        elif volatility <= 0.6:
            score += 2.0
        else:
            score -= 10.0
    return max(0.0, min(100.0, round(score, 2)))


def assess_fundamental_quality(provider_result: PSXFundamentalProviderResult) -> PSXFundamentalQualityAssessment:
    settings = load_psx_fundamentals_settings()
    snapshot = provider_result.snapshot
    dividend_metrics = compute_dividend_metrics(
        snapshot.symbol,
        provider_result.dividend_history,
        latest_price=snapshot.latest_price,
        trailing_eps=snapshot.trailing_eps,
    )

    banking = is_banking_sector(snapshot.sector)
    component_scores: dict[str, float | None] = {
        "profitability": score_profitability(snapshot),
        "growth": score_growth(snapshot),
        "balance_sheet": score_balance_sheet(snapshot, banking=banking),
        "valuation": score_valuation(snapshot),
        "dividend": score_dividend_component(dividend_metrics),
    }
    usable_scores = [score for score in component_scores.values() if score is not None]
    overall_score = round(sum(usable_scores) / len(usable_scores), 2) if usable_scores else None

    expected_fields = [
        "latest_price",
        "market_cap",
        "trailing_eps",
        "trailing_pe",
        "book_value_per_share",
        "price_to_book",
        "return_on_equity",
        "return_on_assets",
        "profit_margin",
        "operating_margin",
        "revenue",
        "revenue_growth",
        "net_income",
        "earnings_growth",
        "free_cash_flow",
        "shares_outstanding",
        "current_dividend_yield",
        "trailing_twelve_month_dividend_per_share",
    ]
    if not banking:
        expected_fields.extend(["debt_to_equity", "current_ratio"])

    available: dict[str, object] = {
        "latest_price": snapshot.latest_price,
        "market_cap": snapshot.market_cap,
        "trailing_eps": snapshot.trailing_eps,
        "trailing_pe": snapshot.trailing_pe,
        "book_value_per_share": snapshot.book_value_per_share,
        "price_to_book": snapshot.price_to_book,
        "return_on_equity": snapshot.return_on_equity,
        "return_on_assets": snapshot.return_on_assets,
        "profit_margin": snapshot.profit_margin,
        "operating_margin": snapshot.operating_margin,
        "revenue": snapshot.revenue,
        "revenue_growth": snapshot.revenue_growth,
        "net_income": snapshot.net_income,
        "earnings_growth": snapshot.earnings_growth,
        "debt_to_equity": snapshot.debt_to_equity,
        "current_ratio": snapshot.current_ratio,
        "free_cash_flow": snapshot.free_cash_flow,
        "shares_outstanding": snapshot.shares_outstanding,
        "current_dividend_yield": dividend_metrics.current_dividend_yield,
        "trailing_twelve_month_dividend_per_share": dividend_metrics.trailing_twelve_month_dividend_per_share,
    }
    present_count = sum(1 for field in expected_fields if available.get(field) is not None)
    coverage_percent = round((present_count / len(expected_fields)) * 100, 2) if expected_fields else 0.0
    if coverage_percent >= settings.coverage_high_threshold:
        coverage_level = PSXCoverageLevel.HIGH
    elif coverage_percent >= settings.coverage_medium_threshold:
        coverage_level = PSXCoverageLevel.MEDIUM
    else:
        coverage_level = PSXCoverageLevel.LOW

    evidence: list[str] = []
    if snapshot.return_on_equity is not None:
        evidence.append(f"ROE {snapshot.return_on_equity:.2%}")
    if snapshot.earnings_growth is not None:
        evidence.append(f"earnings growth {snapshot.earnings_growth:.2%}")
    if dividend_metrics.current_dividend_yield is not None:
        evidence.append(f"dividend yield {dividend_metrics.current_dividend_yield:.2%}")
    if dividend_metrics.payout_ratio.status == PSXPayoutRatioStatus.AVAILABLE and dividend_metrics.payout_ratio.ratio is not None:
        evidence.append(f"payout ratio {dividend_metrics.payout_ratio.ratio:.2%}")

    sector_cautions: list[str] = []
    if banking:
        sector_cautions.append("Debt-to-equity and current ratio are not scored for banking/financial sectors.")

    missing_fields = tuple(field for field in expected_fields if available.get(field) is None)
    reason_bits = []
    if overall_score is not None:
        reason_bits.append(f"overall score {overall_score:.1f}/100")
    reason_bits.append(f"coverage {coverage_percent:.0f}% ({coverage_level.value})")
    if evidence:
        reason_bits.append(", ".join(evidence[:3]))
    if sector_cautions:
        reason_bits.append(sector_cautions[0])

    if overall_score is None or coverage_percent < 25.0:
        classification = PSXFundamentalClassification.INSUFFICIENT_DATA
    elif overall_score >= settings.strong_score_threshold and coverage_percent >= settings.coverage_medium_threshold:
        classification = PSXFundamentalClassification.STRONG
    elif overall_score >= settings.acceptable_score_threshold and coverage_percent >= settings.coverage_medium_threshold:
        classification = PSXFundamentalClassification.ACCEPTABLE
    elif overall_score >= settings.mixed_score_threshold:
        classification = PSXFundamentalClassification.MIXED
    else:
        classification = PSXFundamentalClassification.WEAK

    return PSXFundamentalQualityAssessment(
        symbol=snapshot.symbol,
        classification=classification,
        overall_score=overall_score,
        coverage_level=coverage_level,
        coverage_percent=coverage_percent,
        component_scores=component_scores,
        evidence=tuple(evidence),
        missing_fields=missing_fields,
        sector_cautions=tuple(sector_cautions),
        reason_summary="; ".join(reason_bits) if reason_bits else "Insufficient evidence.",
    )


def score_profitability(snapshot) -> float | None:
    scores = []
    if snapshot.return_on_equity is not None:
        value = snapshot.return_on_equity
        if value >= 0.18:
            scores.append(95.0)
        elif value >= 0.12:
            scores.append(80.0)
        elif value >= 0.08:
            scores.append(65.0)
        elif value > 0:
            scores.append(45.0)
        else:
            scores.append(15.0)
    if snapshot.return_on_assets is not None:
        value = snapshot.return_on_assets
        if value >= 0.03:
            scores.append(90.0)
        elif value >= 0.015:
            scores.append(70.0)
        elif value > 0:
            scores.append(50.0)
        else:
            scores.append(20.0)
    for metric in (snapshot.profit_margin, snapshot.operating_margin):
        if metric is None:
            continue
        if metric >= 0.2:
            scores.append(90.0)
        elif metric >= 0.1:
            scores.append(75.0)
        elif metric > 0:
            scores.append(55.0)
        else:
            scores.append(20.0)
    return round(sum(scores) / len(scores), 2) if scores else None


def score_growth(snapshot) -> float | None:
    scores = []
    for metric in (snapshot.revenue_growth, snapshot.earnings_growth):
        if metric is None:
            continue
        if metric >= 0.15:
            scores.append(90.0)
        elif metric >= 0.05:
            scores.append(75.0)
        elif metric >= 0:
            scores.append(60.0)
        elif metric >= -0.05:
            scores.append(40.0)
        else:
            scores.append(15.0)
    return round(sum(scores) / len(scores), 2) if scores else None


def score_balance_sheet(snapshot, *, banking: bool) -> float | None:
    if banking:
        return None
    scores = []
    if snapshot.debt_to_equity is not None:
        value = snapshot.debt_to_equity
        if value <= 0.5:
            scores.append(90.0)
        elif value <= 1.0:
            scores.append(75.0)
        elif value <= 2.0:
            scores.append(55.0)
        else:
            scores.append(20.0)
    if snapshot.current_ratio is not None:
        value = snapshot.current_ratio
        if value >= 1.5:
            scores.append(90.0)
        elif value >= 1.0:
            scores.append(70.0)
        elif value >= 0.8:
            scores.append(45.0)
        else:
            scores.append(20.0)
    if snapshot.free_cash_flow is not None:
        scores.append(80.0 if snapshot.free_cash_flow > 0 else 25.0)
    return round(sum(scores) / len(scores), 2) if scores else None


def score_valuation(snapshot) -> float | None:
    scores = []
    if snapshot.trailing_pe is not None and snapshot.trailing_pe > 0:
        pe = snapshot.trailing_pe
        if pe <= 10:
            scores.append(85.0)
        elif pe <= 15:
            scores.append(75.0)
        elif pe <= 20:
            scores.append(60.0)
        else:
            scores.append(40.0)
    if snapshot.price_to_book is not None and snapshot.price_to_book > 0:
        pb = snapshot.price_to_book
        if pb <= 1.5:
            scores.append(85.0)
        elif pb <= 2.5:
            scores.append(70.0)
        elif pb <= 4:
            scores.append(55.0)
        else:
            scores.append(35.0)
    return round(sum(scores) / len(scores), 2) if scores else None


def score_dividend_component(metrics: PSXDividendMetrics) -> float | None:
    if not metrics.history_available:
        return None
    scores = []
    if metrics.current_dividend_yield is not None:
        value = metrics.current_dividend_yield
        if value >= 0.08:
            scores.append(85.0)
        elif value >= 0.04:
            scores.append(75.0)
        elif value > 0:
            scores.append(60.0)
    if metrics.payout_consistency_score is not None:
        scores.append(metrics.payout_consistency_score)
    if metrics.payout_ratio.status == PSXPayoutRatioStatus.AVAILABLE and metrics.payout_ratio.ratio is not None:
        ratio = metrics.payout_ratio.ratio
        if ratio <= 0.6:
            scores.append(85.0)
        elif ratio <= 0.85:
            scores.append(70.0)
        elif ratio <= 1.0:
            scores.append(55.0)
        else:
            scores.append(25.0)
    return round(sum(scores) / len(scores), 2) if scores else None


def analyze_psx_fundamentals(
    symbol: str,
    *,
    provider: PSXFundamentalsProvider | None = None,
) -> PSXFundamentalAnalysis:
    data_provider = provider or PSXFundamentalsProvider()
    provider_result = data_provider.fetch_company_data(symbol)
    dividend_metrics = compute_dividend_metrics(
        provider_result.snapshot.symbol,
        provider_result.dividend_history,
        latest_price=provider_result.snapshot.latest_price,
        trailing_eps=provider_result.snapshot.trailing_eps,
    )
    quality = assess_fundamental_quality(provider_result)
    return PSXFundamentalAnalysis(
        symbol=provider_result.snapshot.symbol,
        snapshot=provider_result.snapshot,
        annual_statements=provider_result.annual_statements,
        dividend_history=provider_result.dividend_history,
        dividend_metrics=dividend_metrics,
        quality=quality,
        provider_status=provider_result.provider_status,
        provider_errors=provider_result.provider_errors,
    )


def scan_psx_fundamentals(
    *,
    symbols: Sequence[str] | None = None,
    provider: PSXFundamentalsProvider | None = None,
) -> pd.DataFrame:
    data_provider = provider or PSXFundamentalsProvider()
    universe = tuple(symbols) if symbols is not None else tuple(
        instrument.symbol for instrument in data_provider._history_provider.load_universe().instruments
    )
    rows: list[dict[str, object]] = []
    for symbol in universe:
        try:
            analysis = analyze_psx_fundamentals(symbol, provider=data_provider)
            rows.append(analysis_to_row(analysis))
        except PSXFundamentalProviderError as error:
            rows.append(
                {
                    "symbol": str(symbol).strip().upper(),
                    "provider_status": "provider_error",
                    "company_name": None,
                    "sector": None,
                    "latest_price": None,
                    "coverage": "low",
                    "coverage_percent": 0.0,
                    "fundamental_classification": PSXFundamentalClassification.INSUFFICIENT_DATA.value,
                    "fundamental_score": None,
                    "dividend_history_available": False,
                    "dividend_yield": None,
                    "payout_ratio": None,
                    "payout_ratio_status": PSXPayoutRatioStatus.UNAVAILABLE.value,
                    "reason_summary": str(error),
                    "provider_errors": (str(error),),
                }
            )
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    return frame.sort_values(["fundamental_classification", "symbol"], ascending=[True, True]).reset_index(drop=True)


def analysis_to_row(analysis: PSXFundamentalAnalysis) -> dict[str, object]:
    snapshot = analysis.snapshot
    metrics = analysis.dividend_metrics
    quality = analysis.quality
    return {
        "symbol": analysis.symbol,
        "provider_status": analysis.provider_status,
        "company_name": snapshot.company_name if snapshot else None,
        "sector": snapshot.sector if snapshot else None,
        "latest_price": snapshot.latest_price if snapshot else None,
        "market_cap": snapshot.market_cap if snapshot else None,
        "trailing_eps": snapshot.trailing_eps if snapshot else None,
        "forward_eps": snapshot.forward_eps if snapshot else None,
        "trailing_pe": snapshot.trailing_pe if snapshot else None,
        "forward_pe": snapshot.forward_pe if snapshot else None,
        "book_value_per_share": snapshot.book_value_per_share if snapshot else None,
        "price_to_book": snapshot.price_to_book if snapshot else None,
        "return_on_equity": snapshot.return_on_equity if snapshot else None,
        "return_on_assets": snapshot.return_on_assets if snapshot else None,
        "revenue_growth": snapshot.revenue_growth if snapshot else None,
        "earnings_growth": snapshot.earnings_growth if snapshot else None,
        "free_cash_flow": snapshot.free_cash_flow if snapshot else None,
        "coverage": quality.coverage_level.value,
        "coverage_percent": quality.coverage_percent,
        "fundamental_classification": quality.classification.value,
        "fundamental_score": quality.overall_score,
        "dividend_history_available": metrics.history_available,
        "ttm_dividend_per_share": metrics.trailing_twelve_month_dividend_per_share,
        "dividend_yield": metrics.current_dividend_yield,
        "dividend_consistency_score": metrics.payout_consistency_score,
        "payout_ratio": metrics.payout_ratio.ratio,
        "payout_ratio_status": metrics.payout_ratio.status.value,
        "payout_ratio_reason": metrics.payout_ratio.reason,
        "reason_summary": quality.reason_summary,
        "provider_errors": analysis.provider_errors,
    }
