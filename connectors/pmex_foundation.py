"""Contract-aware PMEX proxy foundation for normalized historical data."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from functools import lru_cache
import hashlib

import pandas as pd
import yfinance as yf
from pydantic import Field

from config.loader import load_yaml_config
from connectors.base import LiveSubscription, MarketConnector
from connectors.capabilities import ConnectorCapabilities, RateLimitInformation
from connectors.exceptions import ConnectionError, NormalizationError, RateLimitError
from connectors.health import ConnectorHealthStatus, HealthCheckResult
from connectors.market_registry import get_connector_registry
from connectors.metadata import ConnectorMetadata
from connectors.normalizer import normalize_bar
from data.cache import DatasetCache, InMemoryDatasetCache
from historical.storage.repository import Repository
from historical.storage.repository_record import RepositoryRecord
from market_data.integration.historical_bridge import records_from_repository, register_from_repository
from market_data.registry.market_catalog import MarketCatalogEntry
from market_data.registry.market_registry import MarketDataRegistry, get_market_data_registry
from models.common import ConfigurationError, PlatformModel, VersionInfo
from models.market import MarketMetadata, NormalizedBar, NormalizedTicker, Symbol, SymbolFilter
from models.order import NormalizedOrder, OrderRequest
from models.pmex import PMEXInstrument, PMEXInstrumentType, PMEXMetadataCoverage
from models.position import NormalizedAccount, NormalizedPosition

PMEX_MARKET_ID = "commodity:pmex"
PMEX_EXCHANGE = "PMEX"
PMEX_PROVIDER = "yahoo_finance"
PMEX_PROVIDER_MARKET = "Yahoo"
PMEX_TARGET_MARKET = "PMEX"
PMEX_DEFAULT_TIMEFRAME = "1d"
PMEX_DEFAULT_PERIOD = "6mo"
PMEX_HISTORY_FIELDS = ("timestamp", "open", "high", "low", "close", "volume")

_PROXY_DEFINITIONS: dict[str, dict[str, str]] = {
    "GOLD": {
        "display_name": "Gold",
        "underlying_commodity": "Gold",
        "category": "metals",
        "provider_symbol": "GC=F",
        "currency_unit": "USD per troy ounce",
    },
    "SILVER": {
        "display_name": "Silver",
        "underlying_commodity": "Silver",
        "category": "metals",
        "provider_symbol": "SI=F",
        "currency_unit": "USD per troy ounce",
    },
    "CRUDE_OIL": {
        "display_name": "Crude Oil",
        "underlying_commodity": "Crude Oil",
        "category": "energy",
        "provider_symbol": "CL=F",
        "currency_unit": "USD per barrel",
    },
    "BRENT": {
        "display_name": "Brent Crude",
        "underlying_commodity": "Brent Crude",
        "category": "energy",
        "provider_symbol": "BZ=F",
        "currency_unit": "USD per barrel",
    },
    "NATURAL_GAS": {
        "display_name": "Natural Gas",
        "underlying_commodity": "Natural Gas",
        "category": "energy",
        "provider_symbol": "NG=F",
        "currency_unit": "USD per MMBtu",
    },
    "COPPER": {
        "display_name": "Copper",
        "underlying_commodity": "Copper",
        "category": "metals",
        "provider_symbol": "HG=F",
        "currency_unit": "USD per pound",
    },
    "COTTON": {
        "display_name": "Cotton",
        "underlying_commodity": "Cotton",
        "category": "agriculture",
        "provider_symbol": "CT=F",
        "currency_unit": "USD per pound",
    },
}


class PMEXFoundationSettings(PlatformModel):
    market_id: str = PMEX_MARKET_ID
    exchange: str = PMEX_EXCHANGE
    provider: str = PMEX_PROVIDER
    provider_market: str = PMEX_PROVIDER_MARKET
    target_market: str = PMEX_TARGET_MARKET
    default_timeframe: str = PMEX_DEFAULT_TIMEFRAME
    default_period: str = PMEX_DEFAULT_PERIOD
    cache_enabled: bool = True
    cache_max_entries: int = Field(ge=1, default=128)
    repository_enabled: bool = True
    symbol_source: str = "signal_universe"


class PMEXUniverseIssue(PlatformModel):
    raw_symbol: str = Field(min_length=1)
    normalized_symbol: str | None = None
    reason: str = Field(min_length=1)


class PMEXUniverseResult(PlatformModel):
    instruments: tuple[PMEXInstrument, ...] = Field(default_factory=tuple)
    issues: tuple[PMEXUniverseIssue, ...] = Field(default_factory=tuple)


class PMEXHistoricalDataResult(PlatformModel):
    instrument: PMEXInstrument
    timeframe: str = Field(min_length=1)
    bars: tuple[NormalizedBar, ...] = Field(default_factory=tuple)
    dataset_id: str = Field(min_length=1)
    provider: str = Field(min_length=1, default=PMEX_PROVIDER)
    from_cache: bool = False
    provider_errors: tuple[str, ...] = Field(default_factory=tuple)


class PMEXFoundationError(ConnectionError):
    def __init__(self, message: str) -> None:
        super().__init__(message, market_id=PMEX_MARKET_ID)


class PMEXEmptyHistoryError(PMEXFoundationError):
    pass


class PMEXTemporaryFailureError(PMEXFoundationError):
    pass


class PMEXMalformedResponseError(NormalizationError):
    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message, market_id=PMEX_MARKET_ID, field=field)


@lru_cache(maxsize=1)
def load_pmex_foundation_settings() -> PMEXFoundationSettings:
    payload = load_yaml_config("pmex.yaml").get("pmex", {})
    if not isinstance(payload, dict):
        raise ConfigurationError("pmex.yaml must define a pmex mapping")
    return PMEXFoundationSettings.model_validate(payload)


def clear_pmex_foundation_settings_cache() -> None:
    load_pmex_foundation_settings.cache_clear()


def normalize_pmex_instrument(raw: str) -> str:
    symbol = (raw or "").strip().upper().replace(" ", "_").replace("-", "_")
    if not symbol:
        raise ConfigurationError("PMEX instrument entries must be non-empty")
    return symbol


def pmex_symbol_id(symbol: str) -> str:
    return f"PMEX:{normalize_pmex_instrument(symbol)}"


def _raw_pmex_universe_entries() -> list[str]:
    universe = load_yaml_config("signal_universe.yaml").get("signal_universe", {})
    if not isinstance(universe, dict):
        raise ConfigurationError("signal_universe.yaml must define a signal_universe mapping")
    raw = universe.get("pmex_instruments", [])
    if not isinstance(raw, list):
        raise ConfigurationError("signal_universe.pmex_instruments must be a list")
    return [str(item) for item in raw]


def _cache_key(
    *,
    market_id: str,
    canonical_symbol: str,
    provider_symbol: str,
    timeframe: str,
    start: date | None,
    end: date | None,
    limit: int | None,
) -> str:
    return "|".join(
        (
            market_id,
            canonical_symbol,
            provider_symbol,
            timeframe,
            start.isoformat() if start else "",
            end.isoformat() if end else "",
            str(limit or ""),
        )
    )


def _dataset_id(
    *,
    instrument: PMEXInstrument,
    timeframe: str,
    start: date | None,
    end: date | None,
    limit: int | None,
) -> str:
    token = hashlib.sha1(
        _cache_key(
            market_id=instrument.market_id,
            canonical_symbol=instrument.canonical_symbol,
            provider_symbol=instrument.provider_symbol,
            timeframe=timeframe,
            start=start,
            end=end,
            limit=limit,
        ).encode("utf-8")
    ).hexdigest()[:12]
    return f"pmex:{instrument.symbol_id}:{instrument.provider_symbol}:{timeframe}:{token}"


def _to_utc_timestamp(value: object) -> datetime:
    parsed = pd.Timestamp(value)
    if parsed.tzinfo is None:
        return parsed.to_pydatetime().replace(tzinfo=UTC)
    return parsed.to_pydatetime().astimezone(UTC)


class PMEXUniverseProvider:
    def __init__(self, *, settings: PMEXFoundationSettings | None = None) -> None:
        self._settings = settings or load_pmex_foundation_settings()

    def load(self, raw_symbols: Iterable[str] | None = None) -> PMEXUniverseResult:
        source = list(raw_symbols) if raw_symbols is not None else _raw_pmex_universe_entries()
        seen: set[str] = set()
        instruments: list[PMEXInstrument] = []
        issues: list[PMEXUniverseIssue] = []
        for raw_symbol in source:
            if not str(raw_symbol).strip():
                issues.append(PMEXUniverseIssue(raw_symbol="<blank>", reason="blank_symbol"))
                continue
            try:
                canonical = normalize_pmex_instrument(str(raw_symbol))
            except ConfigurationError:
                issues.append(PMEXUniverseIssue(raw_symbol=str(raw_symbol), reason="invalid_symbol"))
                continue
            if canonical in seen:
                issues.append(PMEXUniverseIssue(raw_symbol=str(raw_symbol), normalized_symbol=canonical, reason="duplicate_symbol"))
                continue
            mapping = _PROXY_DEFINITIONS.get(canonical)
            if mapping is None:
                issues.append(PMEXUniverseIssue(raw_symbol=str(raw_symbol), normalized_symbol=canonical, reason="unsupported_mapping"))
                continue
            seen.add(canonical)
            instruments.append(
                PMEXInstrument(
                    canonical_symbol=canonical,
                    symbol_id=pmex_symbol_id(canonical),
                    market_id=self._settings.market_id,
                    display_name=mapping["display_name"],
                    underlying_commodity=mapping["underlying_commodity"],
                    category=mapping["category"],
                    provider_symbol=mapping["provider_symbol"],
                    instrument_type=PMEXInstrumentType.PROXY,
                    contract_specific=False,
                    provider_market=self._settings.provider_market,
                    target_market=self._settings.target_market,
                    contract_month=None,
                    expiry_date=None,
                    is_active=True,
                    lot_size=None,
                    tick_size=None,
                    currency_unit=mapping.get("currency_unit"),
                    provider=self._settings.provider,
                    metadata_coverage=PMEXMetadataCoverage.PROXY_ONLY,
                    metadata_status="Yahoo continuous futures proxy only; PMEX contract month and venue metadata unavailable.",
                )
            )
        return PMEXUniverseResult(instruments=tuple(instruments), issues=tuple(issues))


class PMEXHistoricalDataProvider:
    def __init__(
        self,
        *,
        settings: PMEXFoundationSettings | None = None,
        universe_provider: PMEXUniverseProvider | None = None,
        cache: DatasetCache | None = None,
        repository: Repository | None = None,
        download: Callable[..., pd.DataFrame] | None = None,
    ) -> None:
        self._settings = settings or load_pmex_foundation_settings()
        self._universe_provider = universe_provider or PMEXUniverseProvider(settings=self._settings)
        self._cache = cache or InMemoryDatasetCache(max_entries=self._settings.cache_max_entries)
        self._repository = repository or Repository()
        self._download = download or yf.download

    @property
    def repository(self) -> Repository:
        return self._repository

    def load_universe(self, raw_symbols: Iterable[str] | None = None) -> PMEXUniverseResult:
        return self._universe_provider.load(raw_symbols)

    def build_instrument(self, symbol: str) -> PMEXInstrument:
        result = self.load_universe([symbol])
        if result.instruments:
            return result.instruments[0]
        issue = result.issues[0].reason if result.issues else "unsupported_mapping"
        raise ConfigurationError(f"PMEX instrument is unavailable: {symbol!r} ({issue})")

    def fetch_daily_history(
        self,
        symbol: str | PMEXInstrument,
        *,
        start: date | None = None,
        end: date | None = None,
        limit: int | None = None,
        timeframe: str | None = None,
    ) -> PMEXHistoricalDataResult:
        instrument = symbol if isinstance(symbol, PMEXInstrument) else self.build_instrument(symbol)
        resolved_timeframe = timeframe or self._settings.default_timeframe
        key = _cache_key(
            market_id=instrument.market_id,
            canonical_symbol=instrument.canonical_symbol,
            provider_symbol=instrument.provider_symbol,
            timeframe=resolved_timeframe,
            start=start,
            end=end,
            limit=limit,
        )
        dataset_id = _dataset_id(
            instrument=instrument,
            timeframe=resolved_timeframe,
            start=start,
            end=end,
            limit=limit,
        )
        cached = self._cache.get(key) if self._settings.cache_enabled else None
        if cached is not None:
            bars = tuple(NormalizedBar.model_validate(item) for item in cached)
            return PMEXHistoricalDataResult(
                instrument=instrument,
                timeframe=resolved_timeframe,
                bars=bars,
                dataset_id=dataset_id,
                provider=self._settings.provider,
                from_cache=True,
            )

        params: dict[str, object] = {
            "interval": resolved_timeframe,
            "progress": False,
            "auto_adjust": False,
        }
        if start or end:
            if start is not None:
                params["start"] = start.isoformat()
            if end is not None:
                params["end"] = end.isoformat()
        else:
            params["period"] = self._settings.default_period

        try:
            dataframe = self._download(instrument.provider_symbol, **params)
        except TimeoutError as error:
            raise PMEXTemporaryFailureError(f"PMEX proxy provider timed out for {instrument.provider_symbol}.") from error
        except Exception as error:
            message = str(error).lower()
            if "rate limit" in message or "429" in message:
                raise RateLimitError(
                    f"PMEX proxy provider rate limited for {instrument.provider_symbol}: {error}",
                    market_id=instrument.market_id,
                ) from error
            raise PMEXTemporaryFailureError(
                f"PMEX proxy provider request failed for {instrument.provider_symbol}: {error}"
            ) from error

        bars = self._normalize_history(
            instrument=instrument,
            dataframe=dataframe,
            timeframe=resolved_timeframe,
            limit=limit,
        )
        payload = tuple(bar.model_dump(mode="python") for bar in bars)
        if self._settings.cache_enabled:
            self._cache.set(key, payload)
        if self._settings.repository_enabled:
            self._persist(dataset_id=dataset_id, instrument=instrument, bars=bars, timeframe=resolved_timeframe)
        return PMEXHistoricalDataResult(
            instrument=instrument,
            timeframe=resolved_timeframe,
            bars=bars,
            dataset_id=dataset_id,
            provider=self._settings.provider,
            from_cache=False,
        )

    def load_market_records(self, result: PMEXHistoricalDataResult):
        return records_from_repository(
            self._repository,
            dataset_id=result.dataset_id,
            symbol_id=result.instrument.symbol_id,
        )

    def register_market_dataset(
        self,
        result: PMEXHistoricalDataResult,
        *,
        registry: MarketDataRegistry | None = None,
    ) -> MarketCatalogEntry:
        return register_from_repository(
            self._repository,
            registry or get_market_data_registry(),
            dataset_id=result.dataset_id,
            symbol_id=result.instrument.symbol_id,
            name=f"PMEX {result.instrument.canonical_symbol} {result.timeframe}",
        )

    def _persist(
        self,
        *,
        dataset_id: str,
        instrument: PMEXInstrument,
        bars: tuple[NormalizedBar, ...],
        timeframe: str,
    ) -> None:
        if not self._repository.exists(dataset_id):
            self._repository.create_dataset(
                dataset_id=dataset_id,
                version="1.0.0",
                name=f"PMEX {instrument.canonical_symbol} {timeframe}",
                source=self._settings.provider,
                tags=(instrument.market_id, instrument.provider_symbol, timeframe, instrument.canonical_symbol),
                fields=PMEX_HISTORY_FIELDS,
            )
        for index, bar in enumerate(bars):
            record = RepositoryRecord(
                record_id=f"{dataset_id}:{index}",
                dataset_id=dataset_id,
                version="1.0.0",
                timestamp=bar.timestamp,
                sequence=index,
                payload={
                    "timestamp": bar.timestamp.isoformat(),
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "volume": bar.volume,
                },
            )
            self._repository.store(record)

    def _normalize_history(
        self,
        *,
        instrument: PMEXInstrument,
        dataframe: pd.DataFrame,
        timeframe: str,
        limit: int | None,
    ) -> tuple[NormalizedBar, ...]:
        if dataframe is None or dataframe.empty:
            raise PMEXEmptyHistoryError(f"No PMEX proxy history returned for {instrument.canonical_symbol}.")
        frame = dataframe.copy()
        if isinstance(frame.columns, pd.MultiIndex):
            frame.columns = frame.columns.get_level_values(0)
        frame = frame.reset_index()
        date_column = "Date" if "Date" in frame.columns else "Datetime" if "Datetime" in frame.columns else None
        if date_column is None:
            raise PMEXMalformedResponseError(
                f"PMEX proxy payload missing Date/Datetime for {instrument.canonical_symbol}.",
                field="timestamp",
            )
        frame = frame.rename(
            columns={
                date_column: "timestamp",
                "Open": "open",
                "High": "high",
                "Low": "low",
                "Close": "close",
                "Volume": "volume",
            }
        )
        for price_field in ("open", "high", "low", "close"):
            if price_field not in frame.columns:
                raise PMEXMalformedResponseError(
                    f"PMEX proxy payload missing {price_field} for {instrument.canonical_symbol}.",
                    field=price_field,
                )
        if "volume" not in frame.columns:
            frame["volume"] = 0.0
        frame["timestamp"] = frame["timestamp"].apply(_to_utc_timestamp)
        for numeric_field in ("open", "high", "low", "close", "volume"):
            frame[numeric_field] = pd.to_numeric(frame[numeric_field], errors="coerce")
        if frame[["open", "high", "low", "close"]].isnull().any().any():
            raise PMEXMalformedResponseError(
                f"PMEX proxy returned non-numeric OHLC values for {instrument.canonical_symbol}.",
                field="ohlc",
            )
        frame["volume"] = frame["volume"].fillna(0.0)
        frame["high"] = frame[["high", "open", "close"]].max(axis=1)
        frame["low"] = frame[["low", "open", "close"]].min(axis=1)
        frame = frame.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last")
        if limit is not None and limit > 0:
            frame = frame.tail(limit)
        bars: list[NormalizedBar] = []
        for row in frame.itertuples(index=False):
            bars.append(
                normalize_bar(
                    timestamp=row.timestamp,
                    open_price=float(row.open),
                    high=float(row.high),
                    low=float(row.low),
                    close=float(row.close),
                    volume=float(row.volume),
                    symbol_id=instrument.symbol_id,
                    market_id=instrument.market_id,
                    timeframe=timeframe,
                )
            )
        if not bars:
            raise PMEXEmptyHistoryError(f"No usable PMEX proxy candles returned for {instrument.canonical_symbol}.")
        return tuple(bars)


class _NoopSubscription(LiveSubscription):
    @property
    def market_id(self) -> str:
        return PMEX_MARKET_ID

    def unsubscribe(self) -> None:
        return None


class PMEXMarketConnector(MarketConnector):
    def __init__(self, *, provider: PMEXHistoricalDataProvider | None = None) -> None:
        self._provider = provider or PMEXHistoricalDataProvider()
        self._connected = False

    @property
    def market_id(self) -> str:
        return PMEX_MARKET_ID

    def metadata(self) -> ConnectorMetadata:
        return ConnectorMetadata(
            connector_name="pmex_yahoo_proxy",
            connector_version=VersionInfo(version_id="1.0.0", description="Read-only PMEX proxy connector"),
            provider=PMEX_PROVIDER,
            api_version="legacy-proxy-v1",
            supported_assets=("futures", "commodity"),
        )

    def capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            supported_markets=(PMEX_MARKET_ID,),
            supported_timeframes=(PMEX_DEFAULT_TIMEFRAME,),
            websocket_support=False,
            historical_support=True,
            pagination_support=False,
            order_support=False,
            precision_support=False,
            rate_limit_information=RateLimitInformation(notes="Yahoo proxy-backed read-only historical connector"),
        )

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def health_check(self) -> HealthCheckResult:
        return HealthCheckResult(
            market_id=self.market_id,
            status=ConnectorHealthStatus.CONNECTED if self._connected else ConnectorHealthStatus.DISCONNECTED,
            message="PMEX proxy connector ready" if self._connected else "PMEX proxy connector disconnected",
            details={"provider": PMEX_PROVIDER, "mode": "proxy_only"},
        )

    def fetch_symbols(self, filters: SymbolFilter | None = None) -> tuple[Symbol, ...]:
        instruments = self._provider.load_universe().instruments
        symbols = tuple(
            Symbol(
                symbol_id=item.symbol_id,
                market_id=item.market_id,
                display_name=item.display_name,
                asset_class=item.asset_class,
                base_asset=item.underlying_commodity,
                quote_asset=item.currency_unit,
                is_active=item.is_active,
            )
            for item in instruments
        )
        if filters is None:
            return symbols
        filtered = [item for item in symbols if filters.asset_class is None or item.asset_class == filters.asset_class]
        if filters.is_active is not None:
            filtered = [item for item in filtered if item.is_active == filters.is_active]
        if filters.limit is not None:
            filtered = filtered[: filters.limit]
        return tuple(filtered)

    def fetch_historical_data(self, symbol_id: str, timeframe: str, limit: int) -> tuple[NormalizedBar, ...]:
        canonical = symbol_id.split(":", 1)[1] if ":" in symbol_id else symbol_id
        return self._provider.fetch_daily_history(canonical, timeframe=timeframe, limit=limit).bars

    def fetch_live_data(self, symbol_id: str) -> NormalizedTicker:
        self._raise_unsupported("fetch_live_data")

    def subscribe_live(self, symbols: tuple[str, ...], callback) -> LiveSubscription:
        self._raise_unsupported("subscribe_live")

    def market_metadata(self, symbol_id: str) -> MarketMetadata:
        self._raise_unsupported("market_metadata")

    def place_order(self, order: OrderRequest) -> NormalizedOrder:
        self._raise_unsupported("place_order")

    def cancel_order(self, order_id: str) -> NormalizedOrder:
        self._raise_unsupported("cancel_order")

    def get_positions(self) -> tuple[NormalizedPosition, ...]:
        self._raise_unsupported("get_positions")

    def get_account(self) -> NormalizedAccount:
        self._raise_unsupported("get_account")


def register_pmex_connector() -> None:
    get_connector_registry().register(PMEX_MARKET_ID, PMEXMarketConnector)


def load_pmex_instruments(raw_symbols: Iterable[str] | None = None) -> PMEXUniverseResult:
    return PMEXUniverseProvider().load(raw_symbols)


def get_pmex_instruments() -> list[str]:
    return [item.canonical_symbol for item in load_pmex_instruments().instruments]


def fetch_pmex_daily_history(
    symbol: str,
    *,
    start: date | None = None,
    end: date | None = None,
    limit: int | None = None,
    provider: PMEXHistoricalDataProvider | None = None,
) -> PMEXHistoricalDataResult:
    return (provider or PMEXHistoricalDataProvider()).fetch_daily_history(
        symbol,
        start=start,
        end=end,
        limit=limit,
    )
