"""PSX fundamental and dividend provider backed by Yahoo Finance."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from functools import lru_cache
import json
from typing import Any

import pandas as pd
import yfinance as yf
from pydantic import Field

from config.loader import load_yaml_config
from connectors.exceptions import ConnectionError, RateLimitError
from connectors.psx_foundation import (
    PSX_MARKET_ID,
    PSX_PROVIDER,
    PSX_EXCHANGE,
    PSX_CURRENCY,
    PSXHistoricalDataProvider,
)
from data.cache import DatasetCache, InMemoryDatasetCache
from models.common import ConfigurationError, PlatformModel, utc_now
from models.psx import PSXInstrument
from models.psx_fundamentals import (
    PSXDividendRecord,
    PSXFundamentalSnapshot,
    PSXStatementSnapshot,
)


class PSXFundamentalsSettings(PlatformModel):
    provider: str = PSX_PROVIDER
    cache_enabled: bool = True
    cache_max_entries: int = Field(ge=1, default=128)
    annual_statement_limit: int = Field(ge=1, le=10, default=5)
    dividend_cagr_min_years: int = Field(ge=2, default=3)
    coverage_high_threshold: float = Field(ge=0, le=100, default=70.0)
    coverage_medium_threshold: float = Field(ge=0, le=100, default=45.0)
    strong_score_threshold: float = Field(ge=0, le=100, default=75.0)
    acceptable_score_threshold: float = Field(ge=0, le=100, default=60.0)
    mixed_score_threshold: float = Field(ge=0, le=100, default=40.0)
    stale_dividend_days: int = Field(ge=30, default=550)


class PSXFundamentalProviderResult(PlatformModel):
    instrument: PSXInstrument
    snapshot: PSXFundamentalSnapshot
    annual_statements: tuple[PSXStatementSnapshot, ...] = Field(default_factory=tuple)
    dividend_history: tuple[PSXDividendRecord, ...] = Field(default_factory=tuple)
    provider_status: str = Field(min_length=1)
    provider_errors: tuple[str, ...] = Field(default_factory=tuple)
    from_cache: bool = False


class PSXFundamentalProviderError(ConnectionError):
    def __init__(self, message: str) -> None:
        super().__init__(message, market_id=PSX_MARKET_ID)


@lru_cache(maxsize=1)
def load_psx_fundamentals_settings() -> PSXFundamentalsSettings:
    payload = load_yaml_config("psx_fundamentals.yaml").get("psx_fundamentals", {})
    if not isinstance(payload, dict):
        raise ConfigurationError("psx_fundamentals.yaml must define a psx_fundamentals mapping")
    return PSXFundamentalsSettings.model_validate(payload)


def clear_psx_fundamentals_settings_cache() -> None:
    load_psx_fundamentals_settings.cache_clear()


class PSXFundamentalsProvider:
    """Read-only provider for PSX company fundamentals and cash dividends."""

    def __init__(
        self,
        *,
        settings: PSXFundamentalsSettings | None = None,
        cache: DatasetCache | None = None,
        ticker_factory: Callable[[str], Any] | None = None,
        history_provider: PSXHistoricalDataProvider | None = None,
    ) -> None:
        self._settings = settings or load_psx_fundamentals_settings()
        self._cache = cache or InMemoryDatasetCache(max_entries=self._settings.cache_max_entries)
        self._ticker_factory = ticker_factory or yf.Ticker
        self._history_provider = history_provider or PSXHistoricalDataProvider()

    def build_instrument(self, symbol: str) -> PSXInstrument:
        return self._history_provider.build_instrument(symbol)

    def fetch_company_data(self, symbol: str | PSXInstrument) -> PSXFundamentalProviderResult:
        instrument = symbol if isinstance(symbol, PSXInstrument) else self.build_instrument(symbol)
        cache_key = f"{instrument.market_id}|{instrument.symbol_id}|fundamental_bundle|{self._settings.provider}"
        if self._settings.cache_enabled:
            cached = self._cache.get(cache_key)
            if cached:
                # Cached records are stored in JSON-safe form, so restore them
                # through Pydantic's JSON parser to recover strict tuple/datetime fields.
                return PSXFundamentalProviderResult.model_validate_json(
                    json.dumps(cached[0])
                ).model_copy(update={"from_cache": True})

        try:
            ticker = self._ticker_factory(instrument.provider_symbol)
        except Exception as error:
            raise PSXFundamentalProviderError(
                f"Failed to initialize provider ticker for {instrument.provider_symbol}: {error}"
            ) from error

        provider_errors: list[str] = []
        info = self._read_mapping(ticker, "info", provider_errors)
        fast_info = self._read_mapping(ticker, "fast_info", provider_errors)
        income_stmt = self._read_frame(ticker, "income_stmt", provider_errors)
        if income_stmt.empty:
            income_stmt = self._read_frame(ticker, "financials", provider_errors)
        balance_sheet = self._read_frame(ticker, "balance_sheet", provider_errors)
        cashflow = self._read_frame(ticker, "cashflow", provider_errors)
        dividends = self._read_series(ticker, "dividends", provider_errors)

        annual_statements = self._build_statement_snapshots(
            instrument.symbol,
            income_stmt,
            balance_sheet,
            cashflow,
        )
        dividend_history = self._normalize_dividends(instrument, dividends)
        snapshot = self._build_snapshot(
            instrument,
            info=info,
            fast_info=fast_info,
            annual_statements=annual_statements,
        )
        history_price = self._latest_price_from_history(instrument, provider_errors)
        if history_price is not None:
            snapshot = snapshot.model_copy(update={"latest_price": history_price})

        if snapshot.latest_price is None and annual_statements == () and dividend_history == ():
            provider_status = "unavailable"
            provider_errors.append("Provider returned no usable fundamentals, statements, or dividends.")
        elif provider_errors:
            provider_status = "partial"
        else:
            provider_status = "ok"

        result = PSXFundamentalProviderResult(
            instrument=instrument,
            snapshot=snapshot,
            annual_statements=annual_statements,
            dividend_history=dividend_history,
            provider_status=provider_status,
            provider_errors=tuple(provider_errors),
            from_cache=False,
        )
        if self._settings.cache_enabled:
            self._cache.set(cache_key, (result.model_dump(mode="json"),))
        return result

    def _read_mapping(self, ticker: Any, attr: str, provider_errors: list[str]) -> dict[str, Any]:
        try:
            value = getattr(ticker, attr)
        except Exception as error:
            provider_errors.append(f"{attr} unavailable: {error}")
            return {}
        if value is None:
            return {}
        try:
            if isinstance(value, Mapping):
                return dict(value)
            return dict(value)
        except Exception as error:
            provider_errors.append(f"{attr} malformed: {error}")
            return {}

    def _read_frame(self, ticker: Any, attr: str, provider_errors: list[str]) -> pd.DataFrame:
        try:
            value = getattr(ticker, attr)
        except Exception as error:
            provider_errors.append(f"{attr} unavailable: {error}")
            return pd.DataFrame()
        if value is None:
            return pd.DataFrame()
        if not isinstance(value, pd.DataFrame):
            provider_errors.append(f"{attr} malformed: expected DataFrame")
            return pd.DataFrame()
        return value.copy()

    def _read_series(self, ticker: Any, attr: str, provider_errors: list[str]) -> pd.Series:
        try:
            value = getattr(ticker, attr)
        except Exception as error:
            provider_errors.append(f"{attr} unavailable: {error}")
            return pd.Series(dtype=float)
        if value is None:
            return pd.Series(dtype=float)
        if not isinstance(value, pd.Series):
            provider_errors.append(f"{attr} malformed: expected Series")
            return pd.Series(dtype=float)
        return value.copy()

    def _latest_price_from_history(
        self,
        instrument: PSXInstrument,
        provider_errors: list[str],
    ) -> float | None:
        try:
            history = self._history_provider.fetch_daily_history(instrument, limit=1)
        except Exception as error:
            provider_errors.append(f"history latest price unavailable: {error}")
            return None
        if not history.bars:
            provider_errors.append("history latest price unavailable: no bars returned")
            return None
        return float(history.bars[-1].close)

    def _build_snapshot(
        self,
        instrument: PSXInstrument,
        *,
        info: dict[str, Any],
        fast_info: dict[str, Any],
        annual_statements: tuple[PSXStatementSnapshot, ...],
    ) -> PSXFundamentalSnapshot:
        latest_statement = annual_statements[0] if annual_statements else None
        previous_statement = annual_statements[1] if len(annual_statements) > 1 else None

        latest_price = self._first_float(
            fast_info.get("lastPrice"),
            info.get("currentPrice"),
            info.get("regularMarketPrice"),
            fast_info.get("previousClose"),
        )
        trailing_eps = self._first_float(info.get("epsTrailingTwelveMonths"), info.get("trailingEps"))
        forward_eps = self._first_float(info.get("epsForward"), info.get("forwardEps"))
        book_value = self._coerce_float(info.get("bookValue"))
        trailing_pe = self._coerce_float(info.get("trailingPE"))
        if trailing_pe is None and latest_price is not None and trailing_eps not in (None, 0.0):
            trailing_pe = latest_price / trailing_eps
        forward_pe = self._coerce_float(info.get("forwardPE"))
        if forward_pe is None and latest_price is not None and forward_eps not in (None, 0.0):
            forward_pe = latest_price / forward_eps
        price_to_book = self._coerce_float(info.get("priceToBook"))
        if price_to_book is None and latest_price is not None and book_value not in (None, 0.0):
            price_to_book = latest_price / book_value

        revenue = self._first_float(info.get("totalRevenue"), latest_statement.revenue if latest_statement else None)
        net_income = self._first_float(info.get("netIncomeToCommon"), latest_statement.net_income if latest_statement else None)
        revenue_growth = self._coerce_float(info.get("revenueGrowth"))
        if revenue_growth is None and latest_statement and previous_statement:
            revenue_growth = self._growth(latest_statement.revenue, previous_statement.revenue)
        earnings_growth = self._coerce_float(info.get("earningsGrowth"))
        if earnings_growth is None and latest_statement and previous_statement:
            earnings_growth = self._growth(latest_statement.net_income, previous_statement.net_income)

        current_ratio = self._coerce_float(info.get("currentRatio"))
        if current_ratio is None and latest_statement and latest_statement.liabilities not in (None, 0.0):
            current_ratio = None

        free_cash_flow = self._first_float(info.get("freeCashflow"), latest_statement.free_cash_flow if latest_statement else None)
        shares_outstanding = self._first_float(
            info.get("impliedSharesOutstanding"),
            info.get("sharesOutstanding"),
            fast_info.get("shares"),
        )

        return PSXFundamentalSnapshot(
            symbol=instrument.symbol,
            exchange=instrument.exchange,
            provider_symbol=instrument.provider_symbol,
            market_id=instrument.market_id,
            company_name=self._first_str(info.get("longName"), info.get("shortName"), instrument.company_name, instrument.symbol),
            sector=self._first_str(info.get("sector"), instrument.sector),
            currency=self._first_str(info.get("financialCurrency"), info.get("currency"), fast_info.get("currency"), instrument.currency, PSX_CURRENCY),
            latest_price=latest_price,
            market_cap=self._first_float(info.get("marketCap"), fast_info.get("marketCap")),
            trailing_eps=trailing_eps,
            forward_eps=forward_eps,
            trailing_pe=trailing_pe,
            forward_pe=forward_pe,
            book_value_per_share=book_value,
            price_to_book=price_to_book,
            return_on_equity=self._coerce_float(info.get("returnOnEquity")),
            return_on_assets=self._coerce_float(info.get("returnOnAssets")),
            profit_margin=self._coerce_float(info.get("profitMargins")),
            operating_margin=self._coerce_float(info.get("operatingMargins")),
            revenue=revenue,
            revenue_growth=revenue_growth,
            net_income=net_income,
            earnings_growth=earnings_growth,
            debt_to_equity=self._coerce_float(info.get("debtToEquity")),
            current_ratio=current_ratio,
            free_cash_flow=free_cash_flow,
            shares_outstanding=shares_outstanding,
            provider=self._settings.provider,
            last_updated=utc_now(),
        )

    def _build_statement_snapshots(
        self,
        symbol: str,
        income_stmt: pd.DataFrame,
        balance_sheet: pd.DataFrame,
        cashflow: pd.DataFrame,
    ) -> tuple[PSXStatementSnapshot, ...]:
        columns: list[Any] = []
        for frame in (income_stmt, balance_sheet, cashflow):
            if frame.empty:
                continue
            for column in frame.columns:
                if column not in columns:
                    columns.append(column)
        snapshots: list[PSXStatementSnapshot] = []
        for column in columns[: self._settings.annual_statement_limit]:
            period_end = pd.Timestamp(column).date()
            eps = self._statement_value(income_stmt, ["Diluted EPS", "Basic EPS", "Reported EPS"], column)
            equity = self._statement_value(
                balance_sheet,
                ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"],
                column,
            )
            snapshots.append(
                PSXStatementSnapshot(
                    symbol=symbol,
                    period_end=period_end,
                    revenue=self._statement_value(income_stmt, ["Total Revenue", "Operating Revenue"], column),
                    gross_profit=self._statement_value(income_stmt, ["Gross Profit"], column),
                    operating_profit=self._statement_value(income_stmt, ["Operating Income", "Operating Revenue"], column),
                    net_income=self._statement_value(income_stmt, ["Net Income", "Net Income Common Stockholders"], column),
                    eps=eps,
                    assets=self._statement_value(balance_sheet, ["Total Assets"], column),
                    liabilities=self._statement_value(
                        balance_sheet,
                        ["Total Liabilities Net Minority Interest", "Total Debt", "Total Non Current Liabilities Net Minority Interest"],
                        column,
                    ),
                    equity=equity,
                    operating_cash_flow=self._statement_value(cashflow, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"], column),
                    free_cash_flow=self._statement_value(cashflow, ["Free Cash Flow"], column),
                    source=self._settings.provider,
                )
            )
        return tuple(snapshots)

    def _normalize_dividends(
        self,
        instrument: PSXInstrument,
        dividends: pd.Series,
    ) -> tuple[PSXDividendRecord, ...]:
        if dividends.empty:
            return ()
        frame = dividends.rename("cash_dividend_per_share").reset_index()
        frame.columns = ["ex_date", "cash_dividend_per_share"]
        frame["cash_dividend_per_share"] = pd.to_numeric(frame["cash_dividend_per_share"], errors="coerce")
        frame = frame.dropna(subset=["cash_dividend_per_share"])
        frame = frame[frame["cash_dividend_per_share"] > 0]
        if frame.empty:
            return ()
        frame["ex_date"] = pd.to_datetime(frame["ex_date"], utc=True, errors="coerce")
        frame = frame.dropna(subset=["ex_date"])
        frame["ex_date"] = frame["ex_date"].dt.tz_convert(UTC)
        frame = (
            frame.groupby("ex_date", as_index=False)["cash_dividend_per_share"]
            .sum()
            .sort_values("ex_date")
        )
        return tuple(
            PSXDividendRecord(
                symbol=instrument.symbol,
                exchange=instrument.exchange,
                ex_date=row.ex_date.to_pydatetime(),
                cash_dividend_per_share=float(row.cash_dividend_per_share),
                currency=instrument.currency,
                source=self._settings.provider,
            )
            for row in frame.itertuples(index=False)
        )

    def _statement_value(self, frame: pd.DataFrame, labels: list[str], column: Any) -> float | None:
        if frame.empty or column not in frame.columns:
            return None
        for label in labels:
            if label in frame.index:
                return self._coerce_float(frame.at[label, column])
        return None

    def _first_float(self, *values: Any) -> float | None:
        for value in values:
            coerced = self._coerce_float(value)
            if coerced is not None:
                return coerced
        return None

    def _first_str(self, *values: Any) -> str | None:
        for value in values:
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
        return None

    def _coerce_float(self, value: Any) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return None
        if pd.isna(numeric):
            return None
        return numeric

    def _growth(self, latest: float | None, previous: float | None) -> float | None:
        if latest is None or previous in (None, 0.0):
            return None
        return (latest - previous) / abs(previous)
