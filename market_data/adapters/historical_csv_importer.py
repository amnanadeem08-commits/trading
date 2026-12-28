"""Importer for manual or offline historical CSV market candle datasets."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from pathlib import Path

from market_data.adapters.connector_candle_adapter import normalize_timestamp_to_utc
from market_data.exceptions import CandleValidationError
from market_data.models.candle import Candle


class HistoricalCSVImporter:
    """Parses and validates historical market candle CSV files.

    Supports:
    1. Standard OHLCV CSVs with headers (timestamp, open, high, low, close, volume).
    2. Binance Vision public archive CSVs (headerless or with header):
       open_time, open, high, low, close, volume, close_time, ...
    """

    STANDARD_HEADERS: tuple[str, ...] = ("timestamp", "open", "high", "low", "close", "volume")
    BINANCE_VISION_HEADERS: tuple[str, ...] = (
        "open_time",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "close_time",
    )

    def import_from_csv(
        self,
        source: str | Path | io.StringIO,
        *,
        symbol_id: str,
        market_id: str = "crypto",
        timeframe: str = "1h",
        dataset_id: str | None = None,
        has_header: bool | None = None,
    ) -> tuple[Candle, ...]:
        """Parse CSV file or StringIO buffer into validated canonical Candle objects."""
        clean_symbol = symbol_id.strip().upper()
        clean_market = market_id.strip().lower()
        clean_tf = timeframe.strip().lower()
        resolved_dataset_id = dataset_id or f"{clean_market}:{clean_symbol}:{clean_tf}"

        if isinstance(source, (str, Path)):
            p = Path(source)
            if not p.exists():
                msg = f"CSV source file not found: {source}"
                raise FileNotFoundError(msg)
            with p.open("r", encoding="utf-8") as f:
                content = f.read()
        elif isinstance(source, io.StringIO):
            content = source.getvalue()
        else:
            msg = f"Unsupported CSV source type: {type(source).__name__}"
            raise CandleValidationError(msg)

        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if not lines:
            msg = "CSV source is empty"
            raise CandleValidationError(msg)

        # Detect headers
        reader = csv.reader(lines)
        first_row = next(reader, None)
        if first_row is None:
            msg = "CSV source contains no data rows"
            raise CandleValidationError(msg)

        first_row_lower = [c.strip().lower() for c in first_row]

        # Determine if first row is header
        is_standard_header = any(
            h in first_row_lower for h in ("timestamp", "time", "date", "datetime")
        )
        is_binance_header = "open_time" in first_row_lower
        detected_header = (
            has_header if has_header is not None else (is_standard_header or is_binance_header)
        )

        rows: list[list[str]] = []
        header_map: dict[str, int] = {}

        if detected_header:
            for idx, col in enumerate(first_row_lower):
                header_map[col] = idx
            rows = list(reader)
        else:
            # Headerless CSV (default to 6-col standard or 12-col Binance Vision)
            if len(first_row) >= 6:
                rows = [first_row, *list(reader)]
                # If first column is timestamp epoch (10 or 13 digits)
                header_map = {
                    "open_time": 0,
                    "open": 1,
                    "high": 2,
                    "low": 3,
                    "close": 4,
                    "volume": 5,
                }
            else:
                msg = f"Headerless CSV has fewer than 6 columns: {first_row}"
                raise CandleValidationError(msg)

        if not rows:
            msg = "CSV contains headers but 0 data rows"
            raise CandleValidationError(msg)

        candles: list[Candle] = []
        seen_timestamps: set[datetime] = set()

        def _get_col_idx(*names: str) -> int | None:
            for name in names:
                if name in header_map:
                    return header_map[name]
            return None

        ts_idx = _get_col_idx("timestamp", "time", "date", "open_time")
        open_idx = _get_col_idx("open")
        high_idx = _get_col_idx("high")
        low_idx = _get_col_idx("low")
        close_idx = _get_col_idx("close")
        volume_idx = _get_col_idx("volume", "vol")

        if (
            ts_idx is None
            or open_idx is None
            or high_idx is None
            or low_idx is None
            or close_idx is None
            or volume_idx is None
        ):
            msg = (
                f"CSV missing required OHLCV columns. Found headers: {list(header_map.keys())}. "
                f"Required: timestamp/open_time, open, high, low, close, volume"
            )
            raise CandleValidationError(msg)

        for line_idx, row in enumerate(rows, start=2 if detected_header else 1):
            if not row or len(row) <= max(
                ts_idx, open_idx, high_idx, low_idx, close_idx, volume_idx
            ):
                msg = (
                    f"Malformed row at line {line_idx}: expected at least 6 columns, got {len(row)}"
                )
                raise CandleValidationError(msg)

            raw_ts = row[ts_idx].strip()
            raw_open = row[open_idx].strip()
            raw_high = row[high_idx].strip()
            raw_low = row[low_idx].strip()
            raw_close = row[close_idx].strip()
            raw_vol = row[volume_idx].strip()

            # Parse timestamp
            try:
                # If milliseconds epoch
                if raw_ts.isdigit():
                    val = int(raw_ts)
                    sec = val / 1000.0 if val >= 1e11 else float(val)
                    ts = datetime.fromtimestamp(sec, tz=UTC)
                else:
                    ts = normalize_timestamp_to_utc(raw_ts)
            except Exception as exc:
                msg = f"Invalid timestamp at line {line_idx} ('{raw_ts}'): {exc}"
                raise CandleValidationError(msg) from exc

            # Deduplication check
            if ts in seen_timestamps:
                msg = f"Duplicate timestamp '{ts.isoformat()}' detected at line {line_idx}"
                raise CandleValidationError(msg)
            seen_timestamps.add(ts)

            # Parse numeric OHLCV
            try:
                open_p = float(raw_open)
                high_p = float(raw_high)
                low_p = float(raw_low)
                close_p = float(raw_close)
                vol_p = float(raw_vol)
            except ValueError as exc:
                msg = f"Non-numeric price or volume at line {line_idx}: {exc}"
                raise CandleValidationError(msg) from exc

            # Bounds verification
            if open_p <= 0 or high_p <= 0 or low_p <= 0 or close_p <= 0:
                msg = (
                    f"Non-positive price at line {line_idx}: "
                    f"open={open_p}, high={high_p}, low={low_p}, close={close_p}"
                )
                raise CandleValidationError(msg)
            if vol_p < 0:
                msg = f"Negative volume at line {line_idx}: volume={vol_p}"
                raise CandleValidationError(msg)
            if high_p < low_p or high_p < open_p or high_p < close_p:
                msg = (
                    f"Inconsistent high price at line {line_idx}: "
                    f"high={high_p}, open={open_p}, low={low_p}, close={close_p}"
                )
                raise CandleValidationError(msg)
            if low_p > open_p or low_p > close_p:
                msg = (
                    f"Inconsistent low price at line {line_idx}: "
                    f"low={low_p}, open={open_p}, high={high_p}, close={close_p}"
                )
                raise CandleValidationError(msg)

            rec_id = f"{resolved_dataset_id}:{ts.strftime('%Y%m%dT%H%M%SZ')}"
            candle = Candle(
                record_id=rec_id,
                dataset_id=resolved_dataset_id,
                symbol_id=clean_symbol,
                timestamp=ts,
                open=open_p,
                high=high_p,
                low=low_p,
                close=close_p,
                volume=vol_p,
                sequence=len(candles),
            )
            candles.append(candle)

        # Sort chronologically
        candles.sort(key=lambda c: c.timestamp)
        return tuple(candles)
