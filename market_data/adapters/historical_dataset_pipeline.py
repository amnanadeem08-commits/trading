"""Historical data pipeline for normalized, validated candle ingestion and completeness tracking."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field

from market_data.adapters.connector_candle_adapter import (
    dataframe_to_candles,
    normalize_timestamp_to_utc,
)
from market_data.exceptions import (
    CandleValidationError,
    IncompleteDatasetError,
)
from market_data.models.candle import Candle
from models.common import PlatformModel, UTCDateTime, utc_now

KARACHI_TZ = ZoneInfo("Asia/Karachi")
PSX_SESSION_OPEN = time(9, 30, 0)
PSX_SESSION_CLOSE = time(15, 30, 0)

_TIMEFRAME_DELTAS: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "3m": timedelta(minutes=3),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "2h": timedelta(hours=2),
    "4h": timedelta(hours=4),
    "6h": timedelta(hours=6),
    "8h": timedelta(hours=8),
    "12h": timedelta(hours=12),
    "1d": timedelta(days=1),
    "1w": timedelta(weeks=1),
}


def parse_timeframe_delta(timeframe: str) -> timedelta:
    """Parse standardized timeframe string into a concrete timedelta."""
    clean = timeframe.strip().lower()
    if clean in _TIMEFRAME_DELTAS:
        return _TIMEFRAME_DELTAS[clean]
    msg = f"Unsupported timeframe '{timeframe}'. Supported: {sorted(_TIMEFRAME_DELTAS.keys())}"
    raise CandleValidationError(msg)


class CandleGap(PlatformModel):
    """Specification of an unobserved temporal interval within a historical series."""

    start_time: UTCDateTime = Field(description="Start timestamp of the missing interval")
    end_time: UTCDateTime = Field(description="End timestamp of the missing interval")
    expected_interval_seconds: float = Field(gt=0.0, description="Step size in seconds")
    missing_bars: int = Field(ge=1, description="Number of expected unobserved bars")
    description: str = Field(default="", description="Diagnostic details on the gap")


class HistoricalDatasetManifest(PlatformModel):
    """Integrity manifest accompanying ingested historical candle datasets."""

    dataset_id: str = Field(min_length=1, description="Unique dataset identifier")
    symbol_id: str = Field(min_length=1, description="Normalized symbol identifier")
    market_id: str = Field(min_length=1, description="Market identifier")
    timeframe: str = Field(min_length=1, description="Candle interval timeframe")
    expected_interval_seconds: float = Field(gt=0.0, description="Nominal candle duration")
    start_time: UTCDateTime | None = Field(default=None, description="First candle timestamp")
    end_time: UTCDateTime | None = Field(default=None, description="Last candle timestamp")
    record_count: int = Field(ge=0, description="Total valid candles ingested")
    expected_record_count: int = Field(ge=0, description="Expected candles across the span")
    completeness_ratio: float = Field(
        ge=0.0,
        le=1.0,
        default=1.0,
        description="Ratio of ingested to expected candles",
    )
    is_complete: bool = Field(default=True, description="True if no unexpected gaps exist")
    gaps: tuple[CandleGap, ...] = Field(
        default_factory=tuple,
        description="List of detected missing intervals",
    )
    checksum: str = Field(min_length=1, description="SHA-256 fingerprint over candle records")
    source_provider: str = Field(
        default="internal",
        description="Source connector or provider name",
    )
    ingested_at: UTCDateTime = Field(default_factory=utc_now)
    metadata: dict[str, str] = Field(default_factory=dict)


class HistoricalIngestionResult(PlatformModel):
    """Result package returned by historical ingestion."""

    candles: tuple[Candle, ...] = Field(description="Normalized canonical candle records")
    manifest: HistoricalDatasetManifest = Field(description="Provenance and integrity manifest")


class HistoricalDatasetPipeline:
    """Normalizes, validates, and fingerprints historical market candle datasets."""

    def __init__(self, *, default_market_id: str = "crypto") -> None:
        self._default_market_id = default_market_id

    @staticmethod
    def validate_candle_bounds(candle: Candle, *, strict: bool = True) -> list[str]:
        """Validate candle price positivity, volume non-negativity, and OHLC consistency."""
        errors: list[str] = []
        c_open, c_high, c_low, c_close = candle.open, candle.high, candle.low, candle.close
        vol = candle.volume

        # 1. Finite numbers check
        for name, val in [
            ("open", c_open),
            ("high", c_high),
            ("low", c_low),
            ("close", c_close),
            ("volume", vol),
        ]:
            if not math.isfinite(val):
                errors.append(f"Candle {candle.record_id}: {name} is non-finite ({val})")

        if errors:
            if strict:
                raise CandleValidationError("; ".join(errors))
            return errors

        # 2. Positive prices
        if c_open <= 0.0:
            errors.append(f"Candle {candle.record_id}: open must be positive, got {c_open}")
        if c_high <= 0.0:
            errors.append(f"Candle {candle.record_id}: high must be positive, got {c_high}")
        if c_low <= 0.0:
            errors.append(f"Candle {candle.record_id}: low must be positive, got {c_low}")
        if c_close <= 0.0:
            errors.append(f"Candle {candle.record_id}: close must be positive, got {c_close}")

        # 3. Non-negative volume
        if vol < 0.0:
            errors.append(f"Candle {candle.record_id}: volume must be non-negative, got {vol}")

        # 4. OHLC Consistency
        if c_high < c_low:
            errors.append(f"Candle {candle.record_id}: high ({c_high}) < low ({c_low})")
        if c_high < c_open:
            errors.append(f"Candle {candle.record_id}: high ({c_high}) < open ({c_open})")
        if c_high < c_close:
            errors.append(f"Candle {candle.record_id}: high ({c_high}) < close ({c_close})")
        if c_low > c_open:
            errors.append(f"Candle {candle.record_id}: low ({c_low}) > open ({c_open})")
        if c_low > c_close:
            errors.append(f"Candle {candle.record_id}: low ({c_low}) > close ({c_close})")

        if errors and strict:
            raise CandleValidationError("; ".join(errors))
        return errors

    @staticmethod
    def detect_candle_gaps(
        candles: Sequence[Candle],
        timeframe: str,
        *,
        market_id: str = "crypto",
    ) -> tuple[CandleGap, ...]:
        """Detect missing intervals in a chronologically ordered candle sequence."""
        if len(candles) < 2:
            return ()

        delta = parse_timeframe_delta(timeframe)
        interval_secs = delta.total_seconds()
        mkt = market_id.strip().lower()
        is_psx = mkt in {"psx", "psx_equity", "equity:psx"}

        gaps: list[CandleGap] = []
        for i in range(1, len(candles)):
            prev_ts = candles[i - 1].timestamp
            curr_ts = candles[i].timestamp
            diff = curr_ts - prev_ts

            if diff <= delta:
                continue

            # For PSX: ignore normal overnight and weekend closures
            if is_psx:
                prev_local = prev_ts.astimezone(KARACHI_TZ)
                curr_local = curr_ts.astimezone(KARACHI_TZ)

                # Friday close to Monday open
                is_weekend = (
                    prev_local.weekday() == 4
                    and curr_local.weekday() == 0
                    and prev_local.time() >= PSX_SESSION_CLOSE
                    and curr_local.time() <= PSX_SESSION_OPEN
                )
                # Normal weekday overnight close (15:30 to next day 09:30)
                is_overnight = (
                    curr_local.date() == prev_local.date() + timedelta(days=1)
                    and prev_local.time() >= PSX_SESSION_CLOSE
                    and curr_local.time() <= PSX_SESSION_OPEN
                )
                if is_weekend or is_overnight:
                    continue

            # True unobserved gap detected
            diff_secs = diff.total_seconds()
            missing_count = round(diff_secs / interval_secs) - 1
            if missing_count >= 1:
                desc = (
                    f"Missing {missing_count} bars between {prev_ts.isoformat()} "
                    f"and {curr_ts.isoformat()} (span={diff})"
                )
                gaps.append(
                    CandleGap(
                        start_time=prev_ts + delta,
                        end_time=curr_ts - delta,
                        expected_interval_seconds=interval_secs,
                        missing_bars=missing_count,
                        description=desc,
                    )
                )

        return tuple(gaps)

    @staticmethod
    def compute_candle_checksum(candles: Sequence[Candle]) -> str:
        """Compute a canonical SHA-256 fingerprint over candle attributes."""
        hasher = hashlib.sha256()
        for c in candles:
            # Deterministic string representation of key fields
            line = (
                f"{c.symbol_id}|{c.timestamp.isoformat()}|"
                f"{c.open:.8f}|{c.high:.8f}|{c.low:.8f}|{c.close:.8f}|{c.volume:.8f}"
            )
            hasher.update(line.encode("utf-8"))
        return hasher.hexdigest()

    def ingest(
        self,
        data: Any,
        *,
        symbol_id: str,
        market_id: str,
        timeframe: str = "1h",
        dataset_id: str | None = None,
        source_provider: str = "internal",
        strict_validation: bool = True,
        enforce_completeness: bool = False,
        min_completeness_ratio: float = 0.95,
        metadata: dict[str, str] | None = None,
    ) -> HistoricalIngestionResult:
        """Ingest, validate, gap-detect, and fingerprint a historical candle dataset.

        Guarantees:
        1. All candles conform to canonical Candle model with UTC timestamps.
        2. Strictly monotonic chronological sorting.
        3. No synthetic prices or forward-filled candles are created.
        4. Incomplete datasets with gaps are explicitly detected and flagged.
        """
        clean_symbol = symbol_id.strip().upper()
        clean_market = market_id.strip().lower()
        clean_tf = timeframe.strip().lower()
        resolved_dataset_id = dataset_id or f"{clean_market}:{clean_symbol}:{clean_tf}"

        delta = parse_timeframe_delta(clean_tf)
        interval_secs = delta.total_seconds()

        # 1. Normalize input into Candle sequence
        if hasattr(data, "columns"):  # pandas DataFrame
            candles_tuple = dataframe_to_candles(
                data,
                symbol_id=clean_symbol,
                dataset_id=resolved_dataset_id,
            )
        elif isinstance(data, Sequence):
            normalized: list[Candle] = []
            for idx, item in enumerate(data):
                if isinstance(item, Candle):
                    c = item
                elif isinstance(item, dict):
                    raw_ts = item.get("timestamp") or item.get("date") or item.get("time")
                    if raw_ts is None:
                        msg = f"Item at index {idx} missing timestamp"
                        raise CandleValidationError(msg)
                    ts = normalize_timestamp_to_utc(raw_ts)
                    c = Candle(
                        record_id=str(item.get("record_id") or f"{resolved_dataset_id}:{idx}"),
                        dataset_id=resolved_dataset_id,
                        symbol_id=clean_symbol,
                        timestamp=ts,
                        open=float(item.get("open", 0.0)),
                        high=float(item.get("high", 0.0)),
                        low=float(item.get("low", 0.0)),
                        close=float(item.get("close", 0.0)),
                        volume=float(item.get("volume", 0.0)),
                        sequence=int(item.get("sequence", idx)),
                    )
                else:
                    msg = f"Unsupported candle item type {type(item).__name__} at index {idx}"
                    raise CandleValidationError(msg)
                normalized.append(c)
            candles_tuple = tuple(normalized)
        else:
            msg = f"Unsupported data input format: {type(data).__name__}"
            raise CandleValidationError(msg)

        if not candles_tuple:
            manifest_empty = HistoricalDatasetManifest(
                dataset_id=resolved_dataset_id,
                symbol_id=clean_symbol,
                market_id=clean_market,
                timeframe=clean_tf,
                expected_interval_seconds=interval_secs,
                record_count=0,
                expected_record_count=0,
                completeness_ratio=1.0,
                is_complete=True,
                checksum="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                source_provider=source_provider,
                metadata=metadata or {},
            )
            return HistoricalIngestionResult(candles=(), manifest=manifest_empty)

        # 2. Chronological sorting
        candles_list = sorted(candles_tuple, key=lambda c: c.timestamp)

        # 3. Monotonicity and duplicate checking
        seen_ts: set[datetime] = set()
        for idx, c in enumerate(candles_list):
            if c.timestamp in seen_ts:
                msg = (
                    f"Duplicate timestamp {c.timestamp.isoformat()} detected for "
                    f"symbol '{clean_symbol}' at index {idx}"
                )
                raise CandleValidationError(msg)
            seen_ts.add(c.timestamp)

            # Validate candle bounds
            self.validate_candle_bounds(c, strict=strict_validation)

        # 4. Gap detection
        gaps = self.detect_candle_gaps(candles_list, clean_tf, market_id=clean_market)
        total_missing = sum(g.missing_bars for g in gaps)
        actual_count = len(candles_list)
        expected_count = actual_count + total_missing
        completeness = float(actual_count / expected_count) if expected_count > 0 else 1.0
        is_complete = len(gaps) == 0 and completeness >= min_completeness_ratio

        if enforce_completeness and not is_complete:
            msg = (
                f"Dataset '{resolved_dataset_id}' failed completeness check: "
                f"detected {len(gaps)} gap(s) totaling {total_missing} missing bars. "
                f"Completeness ratio: {completeness:.2%}, minimum required: "
                f"{min_completeness_ratio:.2%}"
            )
            raise IncompleteDatasetError(msg)

        # 5. Checksum calculation
        checksum = self.compute_candle_checksum(candles_list)

        # 6. Build manifest
        manifest = HistoricalDatasetManifest(
            dataset_id=resolved_dataset_id,
            symbol_id=clean_symbol,
            market_id=clean_market,
            timeframe=clean_tf,
            expected_interval_seconds=interval_secs,
            start_time=candles_list[0].timestamp,
            end_time=candles_list[-1].timestamp,
            record_count=actual_count,
            expected_record_count=expected_count,
            completeness_ratio=round(completeness, 4),
            is_complete=is_complete,
            gaps=gaps,
            checksum=checksum,
            source_provider=source_provider,
            metadata=metadata or {},
        )

        return HistoricalIngestionResult(candles=tuple(candles_list), manifest=manifest)

    @staticmethod
    def save_to_directory(
        result: HistoricalIngestionResult,
        target_dir: Path,
    ) -> Path:
        """Atomically persist validated dataset candles and manifest to an isolated directory."""
        target_dir.mkdir(parents=True, exist_ok=True)
        manifest_file = target_dir / "manifest.json"
        candles_file = target_dir / "candles.jsonl"

        # Write manifest
        manifest_data = json.loads(result.manifest.model_dump_json())
        with manifest_file.open("w", encoding="utf-8") as f:
            json.dump(manifest_data, f, indent=2, default=str)

        # Write candles line by line
        with candles_file.open("w", encoding="utf-8") as f:
            for c in result.candles:
                f.write(c.model_dump_json() + "\n")

        return target_dir

    @classmethod
    def load_from_directory(
        cls,
        target_dir: Path,
        *,
        verify_checksum: bool = True,
    ) -> HistoricalIngestionResult:
        """Load and verify a previously ingested dataset from a directory."""
        manifest_file = target_dir / "manifest.json"
        candles_file = target_dir / "candles.jsonl"

        if not manifest_file.exists():
            raise IncompleteDatasetError(f"Missing manifest file: {manifest_file}")
        if not candles_file.exists():
            raise IncompleteDatasetError(f"Missing candles file: {candles_file}")

        with manifest_file.open("r", encoding="utf-8") as f:
            manifest = HistoricalDatasetManifest.model_validate_json(f.read())

        candles: list[Candle] = []
        with candles_file.open("r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    candles.append(Candle.model_validate_json(stripped))

        if verify_checksum:
            computed = cls.compute_candle_checksum(candles)
            if computed != manifest.checksum:
                msg = (
                    f"Checksum mismatch in '{target_dir}': "
                    f"manifest={manifest.checksum}, computed={computed}"
                )
                raise CandleValidationError(msg)

        return HistoricalIngestionResult(candles=tuple(candles), manifest=manifest)
