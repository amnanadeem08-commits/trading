"""Read-only candle adapter converting connector DataFrames to Candle models."""

from __future__ import annotations

import inspect
import math
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd  # type: ignore[import-untyped]

from market_data.exceptions import CandleAdapterError, MarketNormalizationError
from market_data.models.candle import Candle

DataFrameFetcher = Callable[..., pd.DataFrame]

_COLUMN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "timestamp": ("timestamp", "datetime", "date", "time", "ts"),
    "open": ("open", "o", "open_price"),
    "high": ("high", "h", "high_price"),
    "low": ("low", "l", "low_price"),
    "close": ("close", "c", "close_price", "price", "val", "value", "last", "adj close"),
    "volume": ("volume", "vol", "v", "qty", "quantity"),
}


def normalize_timestamp_to_utc(value: Any) -> datetime:
    """Convert any timestamp representation into a strictly timezone-aware UTC datetime.

    Handles:
    - datetime objects (naive assumed UTC, aware converted to UTC)
    - pandas Timestamp objects
    - date objects
    - integer and float epochs (in seconds or milliseconds)
    - ISO 8601 strings
    """
    if value is None or value is pd.NaT:
        raise MarketNormalizationError("Timestamp value cannot be None or NaT")

    # Catch pd.isna for scalar values like NaT or float nan
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise MarketNormalizationError(f"Invalid numeric timestamp: {value}")

    try:
        if pd.isna(value):
            raise MarketNormalizationError("Timestamp value cannot be null or NaT")
    except (ValueError, TypeError):
        pass

    if isinstance(value, pd.Timestamp):
        dt = value.to_pydatetime()
        res_dt: datetime = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        return res_dt

    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)

    if isinstance(value, (int, float)):
        # Detect milliseconds vs seconds
        sec = value / 1000.0 if abs(value) >= 1e11 else float(value)
        return datetime.fromtimestamp(sec, tz=UTC)

    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise MarketNormalizationError("Empty timestamp string")
        try:
            dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
            return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        except ValueError:
            try:
                parsed = pd.to_datetime(cleaned, utc=True)
                if pd.isna(parsed):
                    raise MarketNormalizationError(f"Failed to parse timestamp string: {value}")
                parsed_dt: datetime = parsed.to_pydatetime()
                return parsed_dt
            except Exception as exc:
                msg = f"Unsupported timestamp string '{value}': {exc}"
                raise MarketNormalizationError(msg) from exc

    msg = f"Unsupported timestamp type {type(value).__name__}: {value!r}"
    raise MarketNormalizationError(msg)


def _find_column(columns: Sequence[str], synonyms: tuple[str, ...]) -> str | None:
    """Find a column in columns matching any of the synonyms (case-insensitive)."""
    norm_map = {c.strip().lower(): c for c in columns}
    for synonym in synonyms:
        if synonym.lower() in norm_map:
            return norm_map[synonym.lower()]
    return None


def dataframe_to_candles(
    df: pd.DataFrame | None,
    *,
    symbol_id: str,
    dataset_id: str | None = None,
    sequence_start: int = 0,
) -> tuple[Candle, ...]:
    """Convert an OHLCV DataFrame into an ordered, timezone-aware tuple of Candle records.

    Features:
    - Empty or None DataFrames safely return ()
    - Case-insensitive column resolution
    - Automatic DatetimeIndex flattening if timestamp is index-based
    - Strict UTC timestamp normalization
    - Drops invalid/NaN/NaT rows
    - Ensures non-negative volume
    - High/low bounds integrity
    - Chronological sorting ascending
    - Timestamp deduplication (retaining latest entry)
    - Monotonic sequence assignment starting from sequence_start
    - Deterministic record_id generation
    """
    if not symbol_id or not symbol_id.strip():
        raise CandleAdapterError("symbol_id must not be empty")

    if sequence_start < 0:
        raise CandleAdapterError("sequence_start must be >= 0")

    if df is None or df.empty:
        return ()

    actual_symbol_id = symbol_id.strip()
    actual_dataset_id = dataset_id.strip() if dataset_id and dataset_id.strip() else "market_data"

    # Copy frame to avoid mutating caller data
    work_df = df.copy()

    # Flatten multi-index columns if present
    if isinstance(work_df.columns, pd.MultiIndex):
        work_df.columns = work_df.columns.get_level_values(0)

    # If index is DatetimeIndex or has timestamp-like name and timestamp not in columns
    col_names = [str(c) for c in work_df.columns]
    ts_col = _find_column(col_names, _COLUMN_SYNONYMS["timestamp"])
    if ts_col is None and (
        isinstance(work_df.index, pd.DatetimeIndex)
        or (work_df.index.name and str(work_df.index.name).lower() in _COLUMN_SYNONYMS["timestamp"])
    ):
        work_df = work_df.reset_index()
        col_names = [str(c) for c in work_df.columns]
        ts_col = _find_column(col_names, _COLUMN_SYNONYMS["timestamp"])

    if ts_col is None:
        raise CandleAdapterError("DataFrame is missing required timestamp column")

    close_col = _find_column(col_names, _COLUMN_SYNONYMS["close"])
    if close_col is None:
        raise CandleAdapterError("DataFrame is missing required close price column")

    open_col = _find_column(col_names, _COLUMN_SYNONYMS["open"])
    high_col = _find_column(col_names, _COLUMN_SYNONYMS["high"])
    low_col = _find_column(col_names, _COLUMN_SYNONYMS["low"])
    volume_col = _find_column(col_names, _COLUMN_SYNONYMS["volume"])

    records: list[dict[str, Any]] = []
    for _, row in work_df.iterrows():
        raw_ts = row[ts_col]
        if raw_ts is None or pd.isna(raw_ts):
            continue

        raw_close = row[close_col]
        if raw_close is None or pd.isna(raw_close):
            continue

        try:
            close_val = float(raw_close)
            if math.isnan(close_val) or math.isinf(close_val):
                continue
        except (ValueError, TypeError):
            continue

        try:
            ts_utc = normalize_timestamp_to_utc(raw_ts)
        except MarketNormalizationError:
            continue

        # Open
        if open_col is not None and not pd.isna(row[open_col]):
            try:
                open_val = float(row[open_col])
                if math.isnan(open_val) or math.isinf(open_val):
                    open_val = close_val
            except (ValueError, TypeError):
                open_val = close_val
        else:
            open_val = close_val

        # High
        if high_col is not None and not pd.isna(row[high_col]):
            try:
                high_val = float(row[high_col])
                if math.isnan(high_val) or math.isinf(high_val):
                    high_val = max(open_val, close_val)
            except (ValueError, TypeError):
                high_val = max(open_val, close_val)
        else:
            high_val = max(open_val, close_val)

        # Low
        if low_col is not None and not pd.isna(row[low_col]):
            try:
                low_val = float(row[low_col])
                if math.isnan(low_val) or math.isinf(low_val):
                    low_val = min(open_val, close_val)
            except (ValueError, TypeError):
                low_val = min(open_val, close_val)
        else:
            low_val = min(open_val, close_val)

        # Ensure high >= low and bounds cover open & close
        final_high = max(high_val, low_val, open_val, close_val)
        final_low = min(high_val, low_val, open_val, close_val)

        # Volume
        if volume_col is not None and not pd.isna(row[volume_col]):
            try:
                vol_num = float(row[volume_col])
                is_invalid = math.isnan(vol_num) or math.isinf(vol_num)
                volume_val = max(0.0, vol_num) if not is_invalid else 0.0
            except (ValueError, TypeError):
                volume_val = 0.0
        else:
            volume_val = 0.0

        records.append(
            {
                "timestamp": ts_utc,
                "open": open_val,
                "high": final_high,
                "low": final_low,
                "close": close_val,
                "volume": volume_val,
            }
        )

    if not records:
        return ()

    # Sort ascending chronologically
    records.sort(key=lambda r: r["timestamp"])

    # Deduplicate timestamps, keeping the latest entry for each distinct timestamp
    deduped: list[dict[str, Any]] = []
    for rec in records:
        if deduped and deduped[-1]["timestamp"] == rec["timestamp"]:
            deduped[-1] = rec
        else:
            deduped.append(rec)

    candles: list[Candle] = []
    for idx, item in enumerate(deduped):
        seq = sequence_start + idx
        ts = item["timestamp"]
        record_id = f"{actual_dataset_id}:{actual_symbol_id}:{ts.strftime('%Y%m%dT%H%M%SZ')}:{seq}"
        candles.append(
            Candle(
                record_id=record_id,
                dataset_id=actual_dataset_id,
                symbol_id=actual_symbol_id,
                timestamp=ts,
                open=item["open"],
                high=item["high"],
                low=item["low"],
                close=item["close"],
                volume=item["volume"],
                sequence=seq,
            )
        )

    return tuple(candles)


def filter_candles_window(
    candles: Sequence[Candle],
    *,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    as_of: datetime | None = None,
) -> tuple[Candle, ...]:
    """Filter candles chronologically within an optional start_time, end_time, and as_of cutoff.

    Ensures look-ahead safety: all returned candles have timestamp <= min(end_time, as_of).
    """
    cutoff = None
    if end_time is not None and as_of is not None:
        cutoff = min(normalize_timestamp_to_utc(end_time), normalize_timestamp_to_utc(as_of))
    elif end_time is not None:
        cutoff = normalize_timestamp_to_utc(end_time)
    elif as_of is not None:
        cutoff = normalize_timestamp_to_utc(as_of)

    start_cutoff = normalize_timestamp_to_utc(start_time) if start_time is not None else None

    filtered: list[Candle] = []
    for candle in candles:
        ts = normalize_timestamp_to_utc(candle.timestamp)
        if start_cutoff is not None and ts < start_cutoff:
            continue
        if cutoff is not None and ts > cutoff:
            continue
        filtered.append(candle)

    return tuple(filtered)


class ConnectorCandleAdapter:
    """Read-only candle adapter converting connector DataFrames to Candle models.

    Satisfies the CandleProvider callable protocol:
    `(symbol_id: str, market_id: str, start_time: datetime, end_time: datetime) -> Sequence[Candle]`
    """

    def __init__(
        self,
        fetchers: Mapping[str, DataFrameFetcher] | None = None,
        default_dataset_id: str | None = None,
    ) -> None:
        self._fetchers: dict[str, DataFrameFetcher] = {}
        if fetchers:
            for market_id, fetcher in fetchers.items():
                self.register_fetcher(market_id, fetcher)
        self._default_dataset_id = default_dataset_id

    def register_fetcher(self, market_id: str, fetcher: DataFrameFetcher) -> None:
        """Register a DataFrame fetcher for a market identifier."""
        if not market_id or not market_id.strip():
            raise CandleAdapterError("market_id cannot be empty")
        self._fetchers[market_id.strip().lower()] = fetcher

    def has_fetcher(self, market_id: str) -> bool:
        """Return True if a fetcher is registered for market_id."""
        return market_id.strip().lower() in self._fetchers

    def _invoke_fetcher(
        self,
        fetcher: DataFrameFetcher,
        symbol_id: str,
        start_time: datetime | None,
        end_time: datetime | None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """Safely invoke fetcher with appropriate parameter mapping."""
        sig = inspect.signature(fetcher)
        params = sig.parameters
        accepts_var_keyword = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

        call_args: list[Any] = []
        call_kwargs: dict[str, Any] = dict(kwargs)

        param_names = list(params.keys())
        if param_names:
            first = param_names[0]
            if first in ("exchange", "client", "conn"):
                if "exchange" in call_kwargs:
                    call_args.append(call_kwargs.pop("exchange"))
                elif "client" in call_kwargs:
                    call_args.append(call_kwargs.pop("client"))
                if len(param_names) > 1:
                    call_args.append(symbol_id)
            else:
                call_args.append(symbol_id)

        if "start_time" in params:
            call_kwargs["start_time"] = start_time
        elif "start" in params:
            call_kwargs["start"] = start_time

        if "end_time" in params:
            call_kwargs["end_time"] = end_time
        elif "end" in params:
            call_kwargs["end"] = end_time

        if not accepts_var_keyword:
            call_kwargs = {k: v for k, v in call_kwargs.items() if k in params}

        return fetcher(*call_args, **call_kwargs)

    def fetch_candles(
        self,
        symbol_id: str,
        market_id: str,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        *,
        as_of: datetime | None = None,
        dataset_id: str | None = None,
        **kwargs: Any,
    ) -> tuple[Candle, ...]:
        """Fetch and convert market candles for a symbol between start_time and end_time."""
        key = market_id.strip().lower()
        if key not in self._fetchers:
            raise CandleAdapterError(f"No candle fetcher registered for market '{market_id}'")

        fetcher = self._fetchers[key]
        df = self._invoke_fetcher(fetcher, symbol_id, start_time, end_time, **kwargs)

        resolved_dataset_id = dataset_id or self._default_dataset_id or f"{key}_ohlcv"
        candles = dataframe_to_candles(df, symbol_id=symbol_id, dataset_id=resolved_dataset_id)
        return filter_candles_window(candles, start_time=start_time, end_time=end_time, as_of=as_of)

    def __call__(
        self,
        symbol_id: str,
        market_id: str,
        start_time: datetime,
        end_time: datetime,
    ) -> tuple[Candle, ...]:
        """Satisfy the CandleProvider contract."""
        return self.fetch_candles(
            symbol_id=symbol_id,
            market_id=market_id,
            start_time=start_time,
            end_time=end_time,
            as_of=end_time,
        )

    @staticmethod
    def from_binance_dataframe(
        df: pd.DataFrame | None,
        symbol_id: str,
        *,
        dataset_id: str = "binance_ohlcv",
    ) -> tuple[Candle, ...]:
        """Convenience converter for Binance OHLCV DataFrames."""
        return dataframe_to_candles(df, symbol_id=symbol_id, dataset_id=dataset_id)

    @staticmethod
    def from_psx_dataframe(
        df: pd.DataFrame | None,
        symbol_id: str,
        *,
        dataset_id: str = "psx_ohlcv",
    ) -> tuple[Candle, ...]:
        """Convenience converter for PSX OHLCV DataFrames."""
        return dataframe_to_candles(df, symbol_id=symbol_id, dataset_id=dataset_id)

    @staticmethod
    def from_pmex_dataframe(
        df: pd.DataFrame | None,
        symbol_id: str,
        *,
        dataset_id: str = "pmex_ohlcv",
    ) -> tuple[Candle, ...]:
        """Convenience converter for PMEX OHLCV DataFrames."""
        return dataframe_to_candles(df, symbol_id=symbol_id, dataset_id=dataset_id)
