from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from connectors.psx_foundation import PSXHistoricalDataProvider
from connectors.psx_fundamentals import PSXFundamentalProviderResult, PSXFundamentalsProvider
from data.cache import InMemoryDatasetCache
from historical.storage.repository import Repository
from models.psx_fundamentals import (
    PSXCoverageLevel,
    PSXDividendRecord,
    PSXFundamentalClassification,
    PSXFundamentalSnapshot,
    PSXPayoutRatioStatus,
)
from psx.fundamentals import (
    analysis_to_row,
    analyze_psx_fundamentals,
    assess_fundamental_quality,
    compute_dividend_metrics,
    compute_payout_ratio,
    is_banking_sector,
    scan_psx_fundamentals,
)


class StubTicker:
    def __init__(self, *, info=None, fast_info=None, income_stmt=None, balance_sheet=None, cashflow=None, dividends=None):
        self.info = info or {}
        self.fast_info = fast_info or {}
        self.income_stmt = income_stmt if income_stmt is not None else pd.DataFrame()
        self.financials = self.income_stmt
        self.balance_sheet = balance_sheet if balance_sheet is not None else pd.DataFrame()
        self.cashflow = cashflow if cashflow is not None else pd.DataFrame()
        self.dividends = dividends if dividends is not None else pd.Series(dtype=float)


class StubHistoryProvider:
    def __init__(self, *, close: float | None = None, error: Exception | None = None):
        self._close = close
        self._error = error
        self._provider = PSXHistoricalDataProvider()

    def build_instrument(self, symbol: str):
        return self._provider.build_instrument(symbol)

    def fetch_daily_history(self, symbol, *args, **kwargs):
        if self._error is not None:
            raise self._error
        if self._close is None:
            return type('HistoryResult', (), {'bars': ()})()
        bar = type('Bar', (), {'close': self._close})()
        return type('HistoryResult', (), {'bars': (bar,)})()


def _statement_frame(rows: dict[str, list[float | None]]) -> pd.DataFrame:
    return pd.DataFrame(
        rows,
        index=[pd.Timestamp('2025-12-31'), pd.Timestamp('2024-12-31')],
    ).T


def _provider(
    ticker: StubTicker,
    calls: list[str] | None = None,
    *,
    history_close: float | None = None,
    history_error: Exception | None = None,
) -> PSXFundamentalsProvider:
    def factory(symbol: str):
        if calls is not None:
            calls.append(symbol)
        return ticker

    return PSXFundamentalsProvider(
        ticker_factory=factory,
        history_provider=StubHistoryProvider(close=history_close, error=history_error),
    )


def test_full_payload_normalizes_correctly() -> None:
    income = _statement_frame(
        {
            'Total Revenue': [1200.0, 1000.0],
            'Net Income': [240.0, 180.0],
            'Operating Income': [300.0, 250.0],
            'Gross Profit': [500.0, 420.0],
            'Diluted EPS': [12.0, 10.0],
        }
    )
    balance = _statement_frame(
        {
            'Total Assets': [5000.0, 4500.0],
            'Total Liabilities Net Minority Interest': [2000.0, 1900.0],
            'Stockholders Equity': [3000.0, 2600.0],
        }
    )
    cashflow = _statement_frame(
        {
            'Operating Cash Flow': [320.0, 280.0],
            'Free Cash Flow': [250.0, 210.0],
        }
    )
    dividends = pd.Series(
        [3.0, 2.5, 2.0],
        index=pd.to_datetime(['2026-03-01', '2025-09-01', '2025-03-01'], utc=True),
    )
    ticker = StubTicker(
        info={
            'longName': 'Meezan Bank Limited',
            'sector': 'Financial Services',
            'financialCurrency': 'PKR',
            'marketCap': 1000000.0,
            'epsTrailingTwelveMonths': 12.0,
            'epsForward': 13.0,
            'trailingPE': 10.0,
            'forwardPE': 9.0,
            'bookValue': 80.0,
            'priceToBook': 1.5,
            'returnOnEquity': 0.22,
            'returnOnAssets': 0.025,
            'profitMargins': 0.21,
            'operatingMargins': 0.27,
            'revenueGrowth': 0.15,
            'earningsGrowth': 0.18,
            'freeCashflow': 250.0,
            'sharesOutstanding': 100000.0,
        },
        fast_info={'lastPrice': 120.0, 'marketCap': 1000000.0, 'currency': 'PKR', 'shares': 100000.0},
        income_stmt=income,
        balance_sheet=balance,
        cashflow=cashflow,
        dividends=dividends,
    )

    result = _provider(ticker, history_close=121.5).fetch_company_data('MEBL')

    assert result.snapshot.company_name == 'Meezan Bank Limited'
    assert result.snapshot.latest_price == 121.5
    assert result.snapshot.revenue == 1200.0
    assert result.snapshot.net_income == 240.0
    assert len(result.annual_statements) == 2
    assert len(result.dividend_history) == 3
    assert result.provider_status == 'ok'


def test_partial_payload_remains_usable_and_missing_values_are_explicit() -> None:
    ticker = StubTicker(
        info={'longName': 'Lucky Cement', 'sector': 'Basic Materials', 'bookValue': 'bad'},
        fast_info={'lastPrice': 50.0},
        dividends=pd.Series(dtype=float),
    )

    result = _provider(ticker, history_close=51.25).fetch_company_data('LUCK')

    assert result.snapshot.company_name == 'Lucky Cement'
    assert result.snapshot.latest_price == 51.25
    assert result.snapshot.book_value_per_share is None
    assert result.snapshot.trailing_eps is None
    assert result.provider_status == 'ok'


def test_cash_dividend_history_normalizes_and_deduplicates() -> None:
    dividends = pd.Series(
        [1.0, 1.0, 2.0],
        index=pd.to_datetime(['2026-03-01', '2026-03-01', '2025-09-01'], utc=True),
    )
    ticker = StubTicker(fast_info={'lastPrice': 100.0}, dividends=dividends)
    result = _provider(ticker).fetch_company_data('FFC')

    assert len(result.dividend_history) == 2
    assert result.dividend_history[0].cash_dividend_per_share == 2.0


def test_history_price_fallback_preserves_quote_price_when_history_unavailable() -> None:
    ticker = StubTicker(fast_info={'lastPrice': 88.0})

    result = _provider(ticker, history_error=RuntimeError('history offline')).fetch_company_data('FFC')

    assert result.snapshot.latest_price == 88.0
    assert any('history latest price unavailable' in error for error in result.provider_errors)


def test_cached_provider_result_round_trips_datetime_and_tuple_fields() -> None:
    calls: list[str] = []
    income = _statement_frame(
        {
            'Total Revenue': [1200.0, 1000.0],
            'Net Income': [240.0, 180.0],
        }
    )
    dividends = pd.Series(
        [3.0, 2.5],
        index=pd.to_datetime(['2026-03-01', '2025-09-01'], utc=True),
    )
    ticker = StubTicker(
        info={'longName': 'Meezan Bank Limited', 'sector': 'Financial Services'},
        fast_info={'lastPrice': 120.0},
        income_stmt=income,
        dividends=dividends,
    )

    provider = PSXFundamentalsProvider(
        cache=InMemoryDatasetCache(max_entries=4),
        ticker_factory=lambda symbol: calls.append(symbol) or ticker,
        history_provider=StubHistoryProvider(close=121.5),
    )

    first = provider.fetch_company_data('MEBL')
    second = provider.fetch_company_data('MEBL')

    assert calls == ['MEBL.KA']
    assert first.from_cache is False
    assert second.from_cache is True
    assert isinstance(second.snapshot.last_updated, datetime)
    assert isinstance(second.annual_statements, tuple)
    assert isinstance(second.dividend_history, tuple)
    assert isinstance(second.provider_errors, tuple)
    assert second.snapshot.last_updated.tzinfo == UTC



def test_annual_ttm_dividend_yield_and_payout_metrics_are_calculated_correctly() -> None:
    history = (
        PSXDividendRecord(symbol='MEBL', ex_date=datetime(2025, 2, 28, tzinfo=UTC), cash_dividend_per_share=2.0, source='test'),
        PSXDividendRecord(symbol='MEBL', ex_date=datetime(2025, 9, 1, tzinfo=UTC), cash_dividend_per_share=2.0, source='test'),
        PSXDividendRecord(symbol='MEBL', ex_date=datetime(2026, 3, 1, tzinfo=UTC), cash_dividend_per_share=3.0, source='test'),
    )

    metrics = compute_dividend_metrics('MEBL', history, latest_price=100.0, trailing_eps=10.0)

    assert metrics.latest_annual_dividend_per_share == 3.0
    assert metrics.trailing_twelve_month_dividend_per_share == 5.0
    assert metrics.current_dividend_yield == 0.05
    assert metrics.payout_ratio.status == PSXPayoutRatioStatus.AVAILABLE
    assert metrics.payout_ratio.ratio == 0.5


def test_payout_ratio_handles_zero_negative_missing_and_insufficient_cases() -> None:
    recent = datetime(2026, 3, 1, tzinfo=UTC)

    assert compute_payout_ratio(annual_dividend=5.0, trailing_eps=0.0, latest_dividend_date=recent).status == PSXPayoutRatioStatus.ZERO_EPS
    assert compute_payout_ratio(annual_dividend=5.0, trailing_eps=-1.0, latest_dividend_date=recent).status == PSXPayoutRatioStatus.NEGATIVE_EPS
    assert compute_payout_ratio(annual_dividend=5.0, trailing_eps=None, latest_dividend_date=recent).status == PSXPayoutRatioStatus.MISSING_EPS
    assert compute_payout_ratio(annual_dividend=None, trailing_eps=5.0, latest_dividend_date=recent).status == PSXPayoutRatioStatus.NO_DIVIDEND
    assert compute_payout_ratio(annual_dividend=5.0, trailing_eps=5.0, latest_dividend_date=datetime(2024, 1, 1, tzinfo=UTC)).status == PSXPayoutRatioStatus.STALE_DIVIDEND_HISTORY


def _provider_result(snapshot: PSXFundamentalSnapshot, dividends: tuple[PSXDividendRecord, ...] = ()) -> PSXFundamentalProviderResult:
    return PSXFundamentalProviderResult(
        instrument=PSXFundamentalsProvider().build_instrument(snapshot.symbol),
        snapshot=snapshot,
        dividend_history=dividends,
        provider_status='ok',
    )


def test_quality_engine_returns_strong_weak_mixed_and_incomplete_deterministically() -> None:
    recent_dividends = (
        PSXDividendRecord(symbol='MEBL', ex_date=datetime(2025, 9, 1, tzinfo=UTC), cash_dividend_per_share=2.0, source='test'),
        PSXDividendRecord(symbol='MEBL', ex_date=datetime(2026, 3, 1, tzinfo=UTC), cash_dividend_per_share=3.0, source='test'),
    )
    strong = PSXFundamentalSnapshot(
        symbol='MEBL', provider_symbol='MEBL.KA', latest_price=100.0, market_cap=1000.0,
        trailing_eps=10.0, trailing_pe=10.0, book_value_per_share=80.0, price_to_book=1.2,
        return_on_equity=0.22, return_on_assets=0.025, profit_margin=0.21, operating_margin=0.25,
        revenue=1000.0, revenue_growth=0.15, net_income=200.0, earnings_growth=0.18,
        debt_to_equity=0.4, current_ratio=1.6, free_cash_flow=100.0, shares_outstanding=100.0,
        provider='test', last_updated=datetime(2026, 8, 14, tzinfo=UTC),
    )
    weak = strong.model_copy(update={
        'symbol': 'WEAK', 'provider_symbol': 'WEAK.KA', 'return_on_equity': -0.05, 'return_on_assets': -0.01,
        'profit_margin': -0.02, 'operating_margin': -0.01, 'revenue_growth': -0.2, 'earnings_growth': -0.3,
        'debt_to_equity': 3.5, 'current_ratio': 0.5, 'trailing_pe': 35.0, 'price_to_book': 5.0,
        'free_cash_flow': -10.0,
    })
    mixed = strong.model_copy(update={
        'symbol': 'MIX', 'provider_symbol': 'MIX.KA', 'return_on_equity': 0.1, 'return_on_assets': 0.01,
        'profit_margin': 0.07, 'operating_margin': 0.08, 'revenue_growth': 0.02, 'earnings_growth': -0.02,
        'debt_to_equity': 1.2, 'current_ratio': 1.0, 'trailing_pe': 18.0, 'price_to_book': 2.8,
    })
    sparse = PSXFundamentalSnapshot(
        symbol='SPARSE', provider_symbol='SPARSE.KA', latest_price=None, market_cap=None, trailing_eps=None,
        trailing_pe=None, book_value_per_share=None, price_to_book=None, return_on_equity=None, return_on_assets=None,
        profit_margin=None, operating_margin=None, revenue=None, revenue_growth=None, net_income=None,
        earnings_growth=None, debt_to_equity=None, current_ratio=None, free_cash_flow=None, shares_outstanding=None,
        provider='test', last_updated=datetime(2026, 8, 14, tzinfo=UTC),
    )

    strong_quality = assess_fundamental_quality(_provider_result(strong, recent_dividends))
    weak_quality = assess_fundamental_quality(_provider_result(weak))
    mixed_quality = assess_fundamental_quality(_provider_result(mixed))
    sparse_quality = assess_fundamental_quality(_provider_result(sparse))

    assert strong_quality.classification == PSXFundamentalClassification.STRONG
    assert weak_quality.classification == PSXFundamentalClassification.WEAK
    assert mixed_quality.classification == PSXFundamentalClassification.MIXED
    assert sparse_quality.classification == PSXFundamentalClassification.INSUFFICIENT_DATA


def test_complete_payload_gets_higher_coverage_than_sparse_payload() -> None:
    complete = PSXFundamentalSnapshot(
        symbol='COMP', provider_symbol='COMP.KA', latest_price=100.0, market_cap=100.0, trailing_eps=5.0,
        trailing_pe=10.0, book_value_per_share=50.0, price_to_book=2.0, return_on_equity=0.18,
        return_on_assets=0.02, profit_margin=0.15, operating_margin=0.16, revenue=500.0,
        revenue_growth=0.1, net_income=80.0, earnings_growth=0.12, debt_to_equity=0.7, current_ratio=1.4,
        free_cash_flow=25.0, shares_outstanding=10.0, provider='test', last_updated=datetime(2026, 8, 14, tzinfo=UTC),
    )
    sparse = complete.model_copy(update={
        'symbol': 'SPARSE', 'provider_symbol': 'SPARSE.KA', 'market_cap': None, 'trailing_eps': None,
        'trailing_pe': None, 'book_value_per_share': None, 'price_to_book': None, 'return_on_equity': None,
        'return_on_assets': None, 'profit_margin': None, 'operating_margin': None, 'revenue': None,
        'revenue_growth': None, 'net_income': None, 'earnings_growth': None, 'debt_to_equity': None,
        'current_ratio': None, 'free_cash_flow': None, 'shares_outstanding': None,
    })

    complete_quality = assess_fundamental_quality(_provider_result(complete))
    sparse_quality = assess_fundamental_quality(_provider_result(sparse))

    assert complete_quality.coverage_percent > sparse_quality.coverage_percent
    assert complete_quality.coverage_level in {PSXCoverageLevel.HIGH, PSXCoverageLevel.MEDIUM}
    assert sparse_quality.coverage_level == PSXCoverageLevel.LOW


def test_banking_sector_is_not_penalized_by_industrial_debt_rule() -> None:
    bank = PSXFundamentalSnapshot(
        symbol='HBL', provider_symbol='HBL.KA', sector='Financial Services', latest_price=100.0, market_cap=100.0,
        trailing_eps=8.0, trailing_pe=9.0, book_value_per_share=70.0, price_to_book=1.4, return_on_equity=0.2,
        return_on_assets=0.02, profit_margin=0.2, operating_margin=0.22, revenue=500.0, revenue_growth=0.1,
        net_income=100.0, earnings_growth=0.1, debt_to_equity=8.0, current_ratio=0.2, free_cash_flow=80.0,
        shares_outstanding=10.0, provider='test', last_updated=datetime(2026, 8, 14, tzinfo=UTC),
    )

    quality = assess_fundamental_quality(_provider_result(bank))

    assert is_banking_sector(bank.sector) is True
    assert quality.component_scores['balance_sheet'] is None
    assert quality.sector_cautions


def test_psx_fundamentals_use_psx_provider_and_not_binance() -> None:
    calls: list[str] = []
    ticker = StubTicker(fast_info={'lastPrice': 120.0})
    provider = _provider(ticker, calls)
    result = provider.fetch_company_data('MEBL')

    assert calls == ['MEBL.KA']
    assert result.instrument.symbol_id == 'PSX:MEBL'


def test_mocked_mebl_data_flows_provider_to_dividend_metrics_and_quality_result() -> None:
    dividends = pd.Series(
        [2.0, 3.0],
        index=pd.to_datetime(['2025-09-01', '2026-03-01'], utc=True),
    )
    ticker = StubTicker(
        info={
            'longName': 'Meezan Bank Limited',
            'sector': 'Financial Services',
            'epsTrailingTwelveMonths': 10.0,
            'trailingPE': 11.0,
            'bookValue': 75.0,
            'priceToBook': 1.6,
            'returnOnEquity': 0.2,
            'profitMargins': 0.19,
            'revenueGrowth': 0.12,
            'earningsGrowth': 0.14,
        },
        fast_info={'lastPrice': 110.0},
        dividends=dividends,
    )
    provider = _provider(ticker)

    analysis = analyze_psx_fundamentals('MEBL', provider=provider)
    row = analysis_to_row(analysis)

    assert analysis.snapshot is not None
    assert analysis.dividend_metrics.history_available is True
    assert analysis.quality.classification in {
        PSXFundamentalClassification.STRONG,
        PSXFundamentalClassification.ACCEPTABLE,
        PSXFundamentalClassification.MIXED,
    }
    assert row['symbol'] == 'MEBL'
    assert row['dividend_history_available'] is True


def test_scan_psx_fundamentals_returns_rows_for_multiple_symbols() -> None:
    ticker = StubTicker(fast_info={'lastPrice': 90.0})
    provider = _provider(ticker)

    frame = scan_psx_fundamentals(symbols=['MEBL', 'HBL'], provider=provider)

    assert set(frame['symbol']) == {'MEBL', 'HBL'}
    assert 'fundamental_classification' in frame.columns
