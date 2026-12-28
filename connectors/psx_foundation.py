"""PSX market-data foundation for universe and historical candle access."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time
from functools import lru_cache
import hashlib
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from pydantic import Field

from config.loader import load_yaml_config
from connectors.exceptions import ConnectionError, NormalizationError, RateLimitError
from connectors.normalizer import normalize_bar
from data.cache import DatasetCache, InMemoryDatasetCache
from historical.storage.repository import Repository
from historical.storage.repository_record import RepositoryRecord
from market_data.integration.historical_bridge import records_from_repository
from models.common import ConfigurationError, PlatformModel
from models.market import AssetClass, MarketMetadata, NormalizedBar, Symbol
from models.psx import PSXInstrument

PSX_MARKET_ID = "equity:psx"
PSX_EXCHANGE = "PSX"
PSX_CURRENCY = "PKR"
PSX_PROVIDER = "yahoo_finance"
PSX_PROVIDER_SUFFIX = ".KA"
PSX_TIMEZONE = "Asia/Karachi"
PSX_SESSION_HOURS = "Mon-Fri 09:30-15:30 Asia/Karachi"
PSX_SESSION_OPEN_TIME = time(9, 30, 0)
PSX_SESSION_CLOSE_TIME = time(15, 30, 0)
PSX_DEFAULT_TIMEFRAME = "1d"
PSX_DEFAULT_PERIOD = "max"
PSX_HISTORY_FIELDS = ("timestamp", "open", "high", "low", "close", "volume")


class PSXFoundationSettings(PlatformModel):
    """Static PSX data-foundation settings loaded from YAML."""

    market_id: str = PSX_MARKET_ID
    exchange: str = PSX_EXCHANGE
    provider: str = PSX_PROVIDER
    provider_suffix: str = PSX_PROVIDER_SUFFIX
    timezone: str = PSX_TIMEZONE
    default_timeframe: str = PSX_DEFAULT_TIMEFRAME
    default_period: str = PSX_DEFAULT_PERIOD
    cache_enabled: bool = True
    cache_max_entries: int = Field(ge=1, default=256)
    repository_enabled: bool = True
    symbol_source: str = "signal_universe"
    sample_symbols: tuple[str, ...] = Field(default_factory=tuple)


class PSXUniverseIssue(PlatformModel):
    """Non-fatal issue discovered while building the PSX universe."""

    raw_symbol: str = Field(min_length=1)
    normalized_symbol: str | None = None
    reason: str = Field(min_length=1)


class PSXUniverseResult(PlatformModel):
    """Universe load result with safe issues instead of hard crashes."""

    instruments: tuple[PSXInstrument, ...] = Field(default_factory=tuple)
    issues: tuple[PSXUniverseIssue, ...] = Field(default_factory=tuple)


class PSXHistoricalDataResult(PlatformModel):
    """Normalized PSX historical result ready for later scanner modules."""

    instrument: PSXInstrument
    timeframe: str = Field(min_length=1)
    bars: tuple[NormalizedBar, ...] = Field(default_factory=tuple)
    dataset_id: str = Field(min_length=1)
    provider: str = Field(min_length=1, default=PSX_PROVIDER)
    from_cache: bool = False

    @property
    def market_metadata(self) -> MarketMetadata:
        return MarketMetadata(
            symbol_id=self.instrument.symbol_id,
            market_id=self.instrument.market_id,
            asset_class=AssetClass.EQUITY,
            timezone=PSX_TIMEZONE,
            session_hours=PSX_SESSION_HOURS,
            tick_size=0.01,
            lot_size=1.0,
            min_order_size=1.0,
            supports_sentiment=False,
            candle_intervals=(self.timeframe,),
        )


class PSXFoundationError(ConnectionError):
    """Base typed error for PSX data-foundation failures."""

    def __init__(self, message: str) -> None:
        super().__init__(message, market_id=PSX_MARKET_ID)


class PSXSymbolNotFoundError(PSXFoundationError):
    """Raised when the provider has no such PSX symbol."""


class PSXEmptyHistoryError(PSXFoundationError):
    """Raised when the provider returns no historical rows for a symbol."""


class PSXTemporaryFailureError(PSXFoundationError):
    """Raised for transient upstream failures such as timeouts."""


class PSXMalformedResponseError(NormalizationError):
    """Raised when provider OHLCV cannot be normalized safely."""

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message, market_id=PSX_MARKET_ID, field=field)


@lru_cache(maxsize=1)
def load_psx_foundation_settings() -> PSXFoundationSettings:
    """Load PSX foundation settings from config/psx.yaml."""
    payload = load_yaml_config("psx.yaml").get("psx", {})
    if not isinstance(payload, dict):
        raise ConfigurationError("psx.yaml must define a psx mapping")
    normalized = dict(payload)
    if "sample_symbols" in normalized and isinstance(normalized["sample_symbols"], list):
        normalized["sample_symbols"] = tuple(str(item) for item in normalized["sample_symbols"])
    return PSXFoundationSettings.model_validate(normalized)


def clear_psx_foundation_settings_cache() -> None:
    """Test helper to clear cached PSX settings."""
    load_psx_foundation_settings.cache_clear()


def normalize_psx_symbol(raw: str) -> str:
    """Normalize raw PSX symbols to a canonical exchange ticker, e.g. MEBL."""
    symbol = (raw or "").strip().upper()
    if not symbol:
        raise ConfigurationError("PSX symbol entries must be non-empty")
    if symbol.endswith(PSX_PROVIDER_SUFFIX):
        symbol = symbol[: -len(PSX_PROVIDER_SUFFIX)]
    if not symbol.replace("-", "").isalnum():
        raise ConfigurationError(f"Invalid PSX symbol: {raw!r}")
    return symbol


def psx_symbol_id(symbol: str) -> str:
    """Return the internal canonical symbol identifier for a PSX ticker."""
    return f"PSX:{normalize_psx_symbol(symbol)}"


def psx_provider_symbol(symbol: str, *, suffix: str | None = None) -> str:
    """Return the provider-specific Yahoo Finance ticker for a PSX symbol."""
    resolved_suffix = suffix or load_psx_foundation_settings().provider_suffix
    return f"{normalize_psx_symbol(symbol)}{resolved_suffix}"


def _cache_key(
    *,
    market_id: str,
    symbol_id: str,
    timeframe: str,
    start: date | None,
    end: date | None,
    limit: int | None,
) -> str:
    parts = (
        market_id,
        symbol_id,
        timeframe,
        start.isoformat() if start else "",
        end.isoformat() if end else "",
        str(limit or ""),
    )
    return "|".join(parts)


def _dataset_id(
    *,
    instrument: PSXInstrument,
    timeframe: str,
    start: date | None,
    end: date | None,
    limit: int | None,
) -> str:
    token = hashlib.sha1(
        _cache_key(
            market_id=instrument.market_id,
            symbol_id=instrument.symbol_id,
            timeframe=timeframe,
            start=start,
            end=end,
            limit=limit,
        ).encode("utf-8")
    ).hexdigest()[:12]
    return f"psx:{instrument.symbol_id}:{timeframe}:{token}"


def _raw_psx_universe_entries() -> list[str]:
    universe = load_yaml_config("signal_universe.yaml").get("signal_universe", {})
    if not isinstance(universe, dict):
        raise ConfigurationError("signal_universe.yaml must define a signal_universe mapping")
    raw = universe.get("psx_symbols", [])
    if not isinstance(raw, list):
        raise ConfigurationError("signal_universe.psx_symbols must be a list")
    return [str(item) for item in raw]


def _localize_provider_timestamp(value: object, *, timezone_name: str) -> datetime:
    """Convert provider timestamps into UTC using PSX market local time as the boundary."""
    parsed = pd.Timestamp(value)
    if parsed.tzinfo is None:
        localized = parsed.to_pydatetime().replace(tzinfo=ZoneInfo(timezone_name))
    else:
        localized = parsed.to_pydatetime().astimezone(ZoneInfo(timezone_name))
    return localized.astimezone(UTC)


class PSXSymbolUniverseProvider:
    """Isolated PSX universe source with canonical/provider symbol separation."""

    def __init__(self, *, settings: PSXFoundationSettings | None = None) -> None:
        self._settings = settings or load_psx_foundation_settings()

    def load(self, raw_symbols: Iterable[str] | None = None) -> PSXUniverseResult:
        source = list(raw_symbols) if raw_symbols is not None else _raw_psx_universe_entries()
        seen: set[str] = set()
        instruments: list[PSXInstrument] = []
        issues: list[PSXUniverseIssue] = []
        for raw_symbol in source:
            if not str(raw_symbol).strip():
                issues.append(PSXUniverseIssue(raw_symbol="<blank>", reason="blank_symbol"))
                continue
            try:
                canonical = normalize_psx_symbol(str(raw_symbol))
            except ConfigurationError:
                issues.append(
                    PSXUniverseIssue(
                        raw_symbol=str(raw_symbol),
                        reason="invalid_symbol",
                    )
                )
                continue
            if canonical in seen:
                issues.append(
                    PSXUniverseIssue(
                        raw_symbol=str(raw_symbol),
                        normalized_symbol=canonical,
                        reason="duplicate_symbol",
                    )
                )
                continue
            seen.add(canonical)
            instruments.append(
                PSXInstrument(
                    symbol=canonical,
                    symbol_id=psx_symbol_id(canonical),
                    provider_symbol=psx_provider_symbol(canonical, suffix=self._settings.provider_suffix),
                    market_id=self._settings.market_id,
                    exchange=self._settings.exchange,
                    security_type="equity",
                    currency=PSX_CURRENCY,
                    is_active=True,
                    market_identifier=canonical,
                )
            )
        return PSXUniverseResult(instruments=tuple(instruments), issues=tuple(issues))


class PSXHistoricalDataProvider:
    """Read-only PSX OHLCV provider with cache and repository integration."""

    def __init__(
        self,
        *,
        settings: PSXFoundationSettings | None = None,
        universe_provider: PSXSymbolUniverseProvider | None = None,
        cache: DatasetCache | None = None,
        repository: Repository | None = None,
        download: Callable[..., pd.DataFrame] | None = None,
    ) -> None:
        self._settings = settings or load_psx_foundation_settings()
        self._universe_provider = universe_provider or PSXSymbolUniverseProvider(settings=self._settings)
        self._cache = cache or InMemoryDatasetCache(max_entries=self._settings.cache_max_entries)
        self._repository = repository or Repository()
        self._download = download or yf.download

    @property
    def repository(self) -> Repository:
        return self._repository

    def load_universe(self, raw_symbols: Iterable[str] | None = None) -> PSXUniverseResult:
        return self._universe_provider.load(raw_symbols)

    def build_instrument(self, symbol: str) -> PSXInstrument:
        canonical = normalize_psx_symbol(symbol)
        return PSXInstrument(
            symbol=canonical,
            symbol_id=psx_symbol_id(canonical),
            provider_symbol=psx_provider_symbol(canonical, suffix=self._settings.provider_suffix),
            market_id=self._settings.market_id,
            exchange=self._settings.exchange,
            security_type="equity",
            currency=PSX_CURRENCY,
            is_active=True,
            market_identifier=canonical,
        )

    def fetch_daily_history(
        self,
        symbol: str | PSXInstrument,
        *,
        start: date | None = None,
        end: date | None = None,
        limit: int | None = None,
        timeframe: str | None = None,
    ) -> PSXHistoricalDataResult:
        instrument = symbol if isinstance(symbol, PSXInstrument) else self.build_instrument(symbol)
        resolved_timeframe = timeframe or self._settings.default_timeframe
        key = _cache_key(
            market_id=instrument.market_id,
            symbol_id=instrument.symbol_id,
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
        if self._settings.cache_enabled:
            cached = self._cache.get(key)
            if cached is not None:
                bars = tuple(NormalizedBar.model_validate(item) for item in cached)
                return PSXHistoricalDataResult(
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
            raise PSXTemporaryFailureError(
                f"PSX provider timed out for {instrument.provider_symbol}."
            ) from error
        except Exception as error:
            message = str(error).lower()
            if "rate limit" in message or "429" in message:
                raise RateLimitError(
                    f"PSX provider rate limited for {instrument.provider_symbol}: {error}",
                    market_id=instrument.market_id,
                ) from error
            raise PSXTemporaryFailureError(
                f"PSX provider request failed for {instrument.provider_symbol}: {error}"
            ) from error

        bars = self._normalize_history(
            instrument=instrument,
            dataframe=dataframe,
            timeframe=resolved_timeframe,
            limit=limit,
        )
        payload = tuple(bar.model_dump() for bar in bars)
        if self._settings.cache_enabled:
            self._cache.set(key, payload)
        if self._settings.repository_enabled:
            self._persist(dataset_id=dataset_id, instrument=instrument, bars=bars, timeframe=resolved_timeframe)
        return PSXHistoricalDataResult(
            instrument=instrument,
            timeframe=resolved_timeframe,
            bars=bars,
            dataset_id=dataset_id,
            provider=self._settings.provider,
            from_cache=False,
        )

    def load_market_records(self, result: PSXHistoricalDataResult):
        """Load stored PSX candles through the shared market-data bridge."""
        return records_from_repository(
            self._repository,
            dataset_id=result.dataset_id,
            symbol_id=result.instrument.symbol_id,
        )

    def _persist(
        self,
        *,
        dataset_id: str,
        instrument: PSXInstrument,
        bars: tuple[NormalizedBar, ...],
        timeframe: str,
    ) -> None:
        if not self._repository.exists(dataset_id):
            self._repository.create_dataset(
                dataset_id=dataset_id,
                version="1.0.0",
                name=f"PSX {instrument.symbol} {timeframe}",
                source=self._settings.provider,
                tags=(instrument.market_id, timeframe, instrument.symbol),
                fields=PSX_HISTORY_FIELDS,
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
        instrument: PSXInstrument,
        dataframe: pd.DataFrame,
        timeframe: str,
        limit: int | None,
    ) -> tuple[NormalizedBar, ...]:
        if dataframe is None or dataframe.empty:
            raise PSXEmptyHistoryError(f"No PSX historical data returned for {instrument.symbol}.")
        frame = dataframe.copy()
        if isinstance(frame.columns, pd.MultiIndex):
            frame.columns = frame.columns.get_level_values(0)
        frame = frame.reset_index()
        date_column = "Date" if "Date" in frame.columns else "Datetime" if "Datetime" in frame.columns else None
        if date_column is None:
            raise PSXMalformedResponseError(
                f"PSX provider payload missing Date/Datetime column for {instrument.symbol}.",
                field="timestamp",
            )
        rename_map = {
            date_column: "timestamp",
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
        }
        frame = frame.rename(columns=rename_map)
        for price_field in ("open", "high", "low", "close"):
            if price_field not in frame.columns:
                raise PSXMalformedResponseError(
                    f"PSX provider payload missing {price_field} for {instrument.symbol}.",
                    field=price_field,
                )
        if "volume" not in frame.columns:
            frame["volume"] = 0.0
        frame["timestamp"] = frame["timestamp"].apply(
            lambda value: _localize_provider_timestamp(value, timezone_name=self._settings.timezone)
        )
        for numeric_field in ("open", "high", "low", "close", "volume"):
            frame[numeric_field] = pd.to_numeric(frame[numeric_field], errors="coerce")
        if frame[["open", "high", "low", "close"]].isnull().any().any():
            raise PSXMalformedResponseError(
                f"PSX provider returned non-numeric OHLC values for {instrument.symbol}.",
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
            raise PSXEmptyHistoryError(f"No usable PSX candles returned for {instrument.symbol}.")
        return tuple(bars)


def load_psx_symbols(raw_symbols: Iterable[str] | None = None) -> PSXUniverseResult:
    """Convenience loader for the PSX symbol universe."""
    return PSXSymbolUniverseProvider().load(raw_symbols)


def fetch_psx_daily_history(
    symbol: str,
    *,
    start: date | None = None,
    end: date | None = None,
    limit: int | None = None,
    provider: PSXHistoricalDataProvider | None = None,
) -> PSXHistoricalDataResult:
    """Convenience read-only entrypoint for daily PSX historical candles."""
    return (provider or PSXHistoricalDataProvider()).fetch_daily_history(
        symbol,
        start=start,
        end=end,
        limit=limit,
    )


class PSXMarketSessionResult(PlatformModel):
    """Structured diagnostic result of PSX market session validation."""

    is_open: bool
    market_id: str
    reason: str
    local_time: datetime | None = None
    session_open: str = "09:30"
    session_close: str = "15:30"
    timezone: str = PSX_TIMEZONE
    message: str = Field(default="")

    @property
    def blocks_execution(self) -> bool:
        """True when execution is forbidden outside market hours."""
        return not self.is_open


def validate_psx_session(
    timestamp: datetime | None,
    *,
    market_id: str = PSX_MARKET_ID,
    inclusive_close: bool = False,
) -> PSXMarketSessionResult:
    """Validate whether timestamp falls within permitted PSX trading session."""
    if timestamp is None:
        return PSXMarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="missing_timestamp",
            message="PSX session rejected: missing timestamp (fail closed)",
        )

    if not isinstance(timestamp, datetime):
        return PSXMarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="invalid_timestamp",
            message=f"PSX session rejected: timestamp must be a datetime, got {type(timestamp).__name__}",
        )

    if timestamp.tzinfo is None or timestamp.tzinfo.utcoffset(timestamp) is None:
        return PSXMarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="naive_timestamp_rejected",
            message="PSX session rejected: naive timestamp without timezone is not permitted (fail closed)",
        )

    local_dt = timestamp.astimezone(ZoneInfo(PSX_TIMEZONE))
    weekday = local_dt.weekday()

    if weekday == 5:
        return PSXMarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="weekend:saturday",
            local_time=local_dt,
            message=f"PSX session closed on Saturday ({local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')})",
        )
    if weekday == 6:
        return PSXMarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="weekend:sunday",
            local_time=local_dt,
            message=f"PSX session closed on Sunday ({local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')})",
        )

    local_time = local_dt.time()
    if local_time < PSX_SESSION_OPEN_TIME:
        return PSXMarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="outside_session_hours:before_open",
            local_time=local_dt,
            message=f"PSX session closed: {local_time.strftime('%H:%M:%S')} is before session open (09:30:00 PKT)",
        )

    is_closed = (
        local_time > PSX_SESSION_CLOSE_TIME
        if inclusive_close
        else local_time >= PSX_SESSION_CLOSE_TIME
    )
    if is_closed:
        return PSXMarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="outside_session_hours:at_or_after_close",
            local_time=local_dt,
            message=f"PSX session closed: {local_time.strftime('%H:%M:%S')} is at or after session close (15:30:00 PKT)",
        )

    return PSXMarketSessionResult(
        is_open=True,
        market_id=market_id,
        reason="psx_session_open",
        local_time=local_dt,
        message=f"PSX session open ({local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')})",
    )
