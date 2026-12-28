"""Downloader for genuine historical Crypto Spot OHLCV candles from Binance public endpoints."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import requests

from market_data.adapters.historical_dataset_pipeline import parse_timeframe_delta
from market_data.exceptions import CandleValidationError, IncompleteDatasetError
from market_data.models.candle import Candle


class HistoricalBinanceDownloader:
    """Acquires bounded, authentic historical Crypto Spot OHLCV market candles.

    Guarantees:
    1. Uses public endpoints only (no API keys, secrets, or trading permissions needed).
    2. Excludes unclosed / currently forming candle from historical research sets.
    3. Handles pagination, deduplication, and retries with exponential backoff.
    4. Enforces coverage verification: verifies actual fetched bars span the requested interval.
    5. Preserves raw download payloads for auditing and provenance tracking.
    """

    PUBLIC_REST_URL = "https://api.binance.com/api/v3/klines"

    def __init__(
        self,
        *,
        exchange: Any = None,
        request_limit: int = 1000,
        max_retries: int = 3,
        backoff_seconds: float = 0.5,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._exchange = exchange
        self._request_limit = min(1000, max(1, request_limit))
        self._max_retries = max(1, max_retries)
        self._backoff = max(0.1, backoff_seconds)
        self._timeout = timeout_seconds

    def fetch_candles_range(
        self,
        symbol: str,
        *,
        timeframe: str = "1h",
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        days: int = 90,
    ) -> tuple[tuple[Candle, ...], dict[str, Any]]:
        """Fetch historical candles spanning the requested time range.

        Args:
            symbol: Clean pair (e.g. 'BTC/USDT' or 'ETH/USDT').
            timeframe: Standard timeframe string (e.g. '1h').
            start_time: Explicit start datetime (UTC).
            end_time: Explicit end datetime (UTC). If omitted, defaults to latest complete candle.
            days: Lookback window in days if start_time is omitted (default: 90).

        Returns:
            A tuple of (tuple of validated Candle objects, raw download metadata dictionary).
        """
        clean_symbol = symbol.strip().upper()
        clean_tf = timeframe.strip().lower()
        delta = parse_timeframe_delta(clean_tf)

        now_utc = datetime.now(UTC)

        # 1. Resolve end_time: strictly exclude incomplete/ongoing candle
        current_candle_start = now_utc.replace(microsecond=0)
        if clean_tf == "1h":
            current_candle_start = current_candle_start.replace(minute=0, second=0)
        elif clean_tf in ("1m", "5m", "15m", "30m"):
            minutes = int(delta.total_seconds() / 60)
            cur_min = current_candle_start.minute
            floored_min = (cur_min // minutes) * minutes
            current_candle_start = current_candle_start.replace(minute=floored_min, second=0)
        elif clean_tf == "1d":
            current_candle_start = current_candle_start.replace(hour=0, minute=0, second=0)

        # Latest complete closed candle
        latest_complete_ts = current_candle_start - delta

        if end_time is not None:
            resolved_end = end_time if end_time.tzinfo is not None else end_time.replace(tzinfo=UTC)
            resolved_end = resolved_end.astimezone(UTC)
            if resolved_end > latest_complete_ts:
                # Cap to latest complete
                resolved_end = latest_complete_ts
        else:
            resolved_end = latest_complete_ts

        # 2. Resolve start_time
        if start_time is not None:
            resolved_start = (
                start_time if start_time.tzinfo is not None else start_time.replace(tzinfo=UTC)
            )
            resolved_start = resolved_start.astimezone(UTC)
        else:
            if clean_tf == "1h":
                expected_bars = days * 24
            else:
                expected_bars = int((days * 86400) / delta.total_seconds())
            duration_secs = (expected_bars - 1) * delta.total_seconds()
            resolved_start = resolved_end - timedelta(seconds=duration_secs)

        if resolved_start >= resolved_end:
            msg = f"start_time ({resolved_start}) must be before end_time ({resolved_end})"
            raise CandleValidationError(msg)

        start_ms = int(resolved_start.timestamp() * 1000)
        end_ms = int(resolved_end.timestamp() * 1000)

        # 3. Pagination execution
        raw_rows: list[list[Any]] = []
        current_since_ms = start_ms

        while True:
            batch = self._fetch_batch_with_retry(
                clean_symbol,
                clean_tf,
                since_ms=current_since_ms,
                end_ms=end_ms,
            )
            if not batch:
                break

            for row in batch:
                row_ts = int(row[0])
                if start_ms <= row_ts <= end_ms:
                    raw_rows.append(row)

            last_row_ts = int(batch[-1][0])
            if last_row_ts >= end_ms or len(batch) < self._request_limit:
                break

            current_since_ms = last_row_ts + int(delta.total_seconds() * 1000)
            time.sleep(self._backoff)

        # 4. Deduplicate and sort
        seen: set[int] = set()
        deduped_raw: list[list[Any]] = []
        for r in raw_rows:
            ts_ms = int(r[0])
            if ts_ms not in seen:
                seen.add(ts_ms)
                deduped_raw.append(r)
        deduped_raw.sort(key=lambda x: int(x[0]))

        if not deduped_raw:
            msg = (
                f"No candles acquired for {clean_symbol} across "
                f"[{resolved_start.isoformat()} to {resolved_end.isoformat()}]"
            )
            raise IncompleteDatasetError(msg)

        # 5. Coverage check
        first_candle_ts = datetime.fromtimestamp(int(deduped_raw[0][0]) / 1000.0, tz=UTC)
        last_candle_ts = datetime.fromtimestamp(int(deduped_raw[-1][0]) / 1000.0, tz=UTC)

        if first_candle_ts > resolved_start:
            msg = (
                f"Acquired candles for {clean_symbol} do not cover requested start: "
                f"requested={resolved_start.isoformat()}, "
                f"actual_first={first_candle_ts.isoformat()}"
            )
            raise IncompleteDatasetError(msg)

        if last_candle_ts < resolved_end:
            msg = (
                f"Acquired candles for {clean_symbol} do not cover requested end: "
                f"requested={resolved_end.isoformat()}, "
                f"actual_last={last_candle_ts.isoformat()}"
            )
            raise IncompleteDatasetError(msg)

        # 6. Convert to canonical Candle models
        dataset_id = f"crypto:{clean_symbol}:{clean_tf}"
        candles: list[Candle] = []
        for idx, row in enumerate(deduped_raw):
            c_ts = datetime.fromtimestamp(int(row[0]) / 1000.0, tz=UTC)
            open_p = float(row[1])
            high_p = float(row[2])
            low_p = float(row[3])
            close_p = float(row[4])
            vol_p = float(row[5])

            rec_id = f"{dataset_id}:{c_ts.strftime('%Y%m%dT%H%M%SZ')}"
            candle = Candle(
                record_id=rec_id,
                dataset_id=dataset_id,
                symbol_id=clean_symbol,
                timestamp=c_ts,
                open=open_p,
                high=high_p,
                low=low_p,
                close=close_p,
                volume=vol_p,
                sequence=idx,
            )
            candles.append(candle)

        raw_payload: dict[str, Any] = {
            "symbol": clean_symbol,
            "market": "crypto",
            "timeframe": clean_tf,
            "requested_start": resolved_start.isoformat(),
            "requested_end": resolved_end.isoformat(),
            "actual_start": first_candle_ts.isoformat(),
            "actual_end": last_candle_ts.isoformat(),
            "record_count": len(candles),
            "download_timestamp_utc": now_utc.isoformat(),
            "source_provider": "binance_public_spot",
            "raw_klines": deduped_raw,
        }

        return tuple(candles), raw_payload

    def _fetch_batch_with_retry(
        self,
        symbol: str,
        timeframe: str,
        *,
        since_ms: int,
        end_ms: int,
    ) -> list[list[Any]]:
        """Fetch a single paginated batch with retries and exponential backoff."""
        pair_nodash = symbol.replace("/", "").replace("-", "")

        for attempt in range(1, self._max_retries + 1):
            try:
                # If custom exchange is provided (e.g. mock or ccxt instance)
                if self._exchange is not None:
                    res = self._exchange.fetch_ohlcv(
                        symbol,
                        timeframe=timeframe,
                        since=since_ms,
                        limit=self._request_limit,
                    )
                    return list(res)

                # Direct public REST fallback
                params: dict[str, Any] = {
                    "symbol": pair_nodash,
                    "interval": timeframe,
                    "startTime": since_ms,
                    "endTime": end_ms + 3599999,
                    "limit": self._request_limit,
                }
                resp = requests.get(
                    self.PUBLIC_REST_URL,
                    params=params,
                    timeout=self._timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, list):
                    return data
                msg = f"Unexpected response format from Binance API: {data}"
                raise CandleValidationError(msg)
            except Exception as exc:
                if attempt == self._max_retries:
                    msg = (
                        f"Failed to fetch {symbol} klines from Binance after "
                        f"{self._max_retries} attempts: {exc}"
                    )
                    raise IncompleteDatasetError(msg) from exc
                time.sleep(self._backoff * (2 ** (attempt - 1)))

        return []

    @staticmethod
    def save_raw_payload(payload: dict[str, Any], file_path: Path | str) -> Path:
        """Atomically persist raw acquisition payload to disk."""
        target = Path(file_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        tmp.replace(target)
        return target
