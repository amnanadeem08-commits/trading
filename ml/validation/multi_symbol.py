"""Multi-symbol temporal alignment and cross-validation splitting."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, time, timedelta
from typing import Any, overload
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator

from ml.exceptions import (
    DuplicateSymbolTimestampError,
    InsufficientDataError,
    InvalidTimestampError,
    LabelHorizonError,
    MalformedSampleError,
    MarketCalendarMismatchError,
)
from ml.validation.contracts import (
    SplitResult,
    TimeSample,
    WalkForwardConfig,
    WalkForwardFold,
)
from models.common import PlatformModel

KARACHI_TZ = ZoneInfo("Asia/Karachi")
PSX_SESSION_OPEN = time(9, 30, 0)
PSX_SESSION_CLOSE = time(15, 30, 0)

_DEFAULT_METADATA_IGNORE = {
    "symbol",
    "symbol_id",
    "market_id",
    "timestamp",
    "label_end_time",
    "sample_id",
    "index",
    "target",
    "label",
}


def _ensure_utc(dt: datetime) -> datetime:
    """Ensure datetime is timezone-aware in UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def validate_market_session(
    timestamp: datetime,
    market_id: str,
    *,
    raise_on_error: bool = False,
) -> bool:
    """Validate whether timestamp falls within valid operating market hours.

    - Crypto: 24/7/365 continuous trading (always open).
    - PSX: Monday to Friday, 09:30 to 15:30 Asia/Karachi (weekends closed).
    - Generic/other: Assumed open.
    """
    mkt = market_id.strip().lower()
    if mkt in {"crypto", "crypto_spot", "binance", "generic"}:
        return True

    if mkt in {"psx", "psx_equity", "equity:psx"}:
        ts_utc = _ensure_utc(timestamp)
        ts_local = ts_utc.astimezone(KARACHI_TZ)

        # Mon=0 .. Sun=6
        if ts_local.weekday() >= 5:
            if raise_on_error:
                msg = (
                    f"PSX market is closed on weekends "
                    f"(got {ts_local.strftime('%A')} at {ts_local.isoformat()})"
                )
                raise MarketCalendarMismatchError(msg)
            return False

        t = ts_local.time()
        is_open = bool(PSX_SESSION_OPEN <= t < PSX_SESSION_CLOSE)
        if not is_open and raise_on_error:
            msg = (
                f"Timestamp {ts_local.strftime('%H:%M:%S')} is outside "
                f"PSX session hours (09:30 - 15:30 PKT)"
            )
            raise MarketCalendarMismatchError(msg)
        return is_open

    return True


class MultiSymbolSample(PlatformModel):
    """Explicit observation contract for multi-symbol panel datasets."""

    symbol_id: str = Field(min_length=1, description="Unique symbol/ticker identifier")
    timestamp: datetime = Field(description="Observation availability timestamp in UTC")
    label_end_time: datetime | None = Field(
        default=None,
        description="Timestamp when label outcome is realized",
    )
    market_id: str = Field(
        default="crypto",
        min_length=1,
        description="Market identifier (e.g. crypto, psx)",
    )
    sample_id: str | None = Field(
        default=None,
        description="Unique sample identifier (derived if None)",
    )
    index: int = Field(default=0, ge=0, description="Global dataset sequence index")
    features: dict[str, float] = Field(
        default_factory=dict,
        description="Numeric feature payload",
    )
    target: float | None = Field(
        default=None,
        description="Optional target label for supervised learning",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Arbitrary custom metadata",
    )

    @field_validator("timestamp")
    @classmethod
    def ensure_timestamp_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @field_validator("label_end_time")
    @classmethod
    def ensure_label_end_time_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return _ensure_utc(value)

    def to_record(self) -> dict[str, Any]:
        """Convert sample into flat dictionary representation for pipeline transforms."""
        sid = self.sample_id or f"{self.symbol_id}_{self.timestamp.isoformat()}"
        d: dict[str, Any] = {
            "sample_id": sid,
            "symbol_id": self.symbol_id,
            "symbol": self.symbol_id,
            "market_id": self.market_id,
            "timestamp": self.timestamp,
            "index": self.index,
        }
        if self.label_end_time is not None:
            d["label_end_time"] = self.label_end_time
        if self.target is not None:
            d["target"] = self.target

        # Add features and metadata without overwriting keys
        for k, v in self.features.items():
            if k not in d:
                d[k] = v
        for k, v in self.metadata.items():
            if k not in d:
                d[k] = v
        return d

    def to_time_sample(self) -> TimeSample:
        """Convert to standard TimeSample contract."""
        sid = self.sample_id or f"{self.symbol_id}_{self.timestamp.isoformat()}"
        meta = dict(self.metadata)
        meta.update(self.features)
        meta["symbol_id"] = self.symbol_id
        meta["market_id"] = self.market_id
        if self.target is not None:
            meta["target"] = self.target

        return TimeSample(
            index=self.index,
            timestamp=self.timestamp,
            label_end_time=self.label_end_time,
            symbol_id=self.symbol_id,
            market_id=self.market_id,
            sample_id=sid,
            metadata=meta,
        )


class MultiSymbolDataset(Sequence[MultiSymbolSample]):
    """Immutable aligned multi-symbol panel dataset."""

    def __init__(
        self,
        samples: Sequence[MultiSymbolSample],
        *,
        symbols: Sequence[str],
        markets: Sequence[str],
        unique_timestamps: Sequence[datetime],
    ) -> None:
        self._samples: tuple[MultiSymbolSample, ...] = tuple(samples)
        self._symbols = tuple(sorted(set(symbols)))
        self._markets = tuple(sorted(set(markets)))
        self._unique_timestamps = tuple(unique_timestamps)

        # Build fast index caches
        counts: dict[str, int] = {}
        for s in self._samples:
            sym = s.symbol_id
            counts[sym] = counts.get(sym, 0) + 1
        self._symbol_counts = counts

    def __len__(self) -> int:
        return len(self._samples)

    def __iter__(self) -> Iterator[MultiSymbolSample]:
        return iter(self._samples)

    @overload
    def __getitem__(self, index: int) -> MultiSymbolSample: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[MultiSymbolSample]: ...

    def __getitem__(self, index: int | slice) -> MultiSymbolSample | Sequence[MultiSymbolSample]:
        return self._samples[index]

    @property
    def total_samples(self) -> int:
        """Total number of observations across all symbols."""
        return len(self._samples)

    @property
    def symbols(self) -> tuple[str, ...]:
        """Unique symbols present in dataset."""
        return self._symbols

    @property
    def markets(self) -> tuple[str, ...]:
        """Unique market identifiers present in dataset."""
        return self._markets

    @property
    def unique_timestamps(self) -> tuple[datetime, ...]:
        """Chronologically sorted unique observation timestamps."""
        return self._unique_timestamps

    @property
    def symbol_counts(self) -> dict[str, int]:
        """Observation counts per symbol."""
        return dict(self._symbol_counts)

    @property
    def samples(self) -> tuple[MultiSymbolSample, ...]:
        """Aligned sequence of observations."""
        return self._samples

    def to_records(self) -> list[dict[str, Any]]:
        """Return flat dictionary records for tabular ML training."""
        return [s.to_record() for s in self._samples]

    def to_time_samples(self) -> list[TimeSample]:
        """Return sequence of normalized TimeSample instances."""
        return [s.to_time_sample() for s in self._samples]


class MultiSymbolAligner:
    """Validates and temporally aligns observations across multiple symbols."""

    def __init__(
        self,
        *,
        default_market_id: str = "crypto",
        default_horizon: timedelta | None = None,
        validate_market_hours: bool = False,
    ) -> None:
        self._default_market_id = default_market_id
        self._default_horizon = default_horizon
        self._validate_market_hours = validate_market_hours

    def align(
        self,
        data: Mapping[str, Sequence[Any]] | Sequence[Any],
    ) -> MultiSymbolDataset:
        """Align observations into a deterministic, chronological multi-symbol dataset.

        Rules:
        1. No future data or synthetic observations are generated.
        2. Unique identity is composite key (symbol_id, timestamp).
        3. Duplicate (symbol_id, timestamp) raises DuplicateSymbolTimestampError.
        4. Staggered timestamps and missing bars are preserved as-is.
        5. Sorting is strictly: primary timestamp ascending, secondary symbol_id ascending.
        """
        raw_items: list[Any] = []
        if isinstance(data, Mapping):
            for sym, series in data.items():
                for item in series:
                    raw_items.append((sym, item))
        else:
            for item in data:
                raw_items.append((None, item))

        if not raw_items:
            raise InsufficientDataError("Cannot align empty multi-symbol dataset")

        normalized_samples: list[MultiSymbolSample] = []
        seen_keys: set[tuple[str, datetime]] = set()
        symbols_found: set[str] = set()
        markets_found: set[str] = set()

        for idx, (sym_hint, item) in enumerate(raw_items):
            # 1. Parse symbol, market, timestamp, label_end_time, features, target
            if isinstance(item, MultiSymbolSample):
                sym = item.symbol_id
                mkt = item.market_id
                ts = item.timestamp
                le = item.label_end_time
                feats = dict(item.features)
                target = item.target
                meta = dict(item.metadata)
            elif isinstance(item, TimeSample):
                sym = str(
                    sym_hint
                    or item.symbol_id
                    or item.metadata.get("symbol_id")
                    or item.metadata.get("symbol")
                    or ""
                )
                mkt = item.market_id or str(
                    item.metadata.get("market_id") or self._default_market_id
                )
                ts = item.timestamp
                le = item.label_end_time
                raw_tgt = item.metadata.get("target")
                if raw_tgt is None:
                    raw_tgt = item.metadata.get("label")
                target = float(raw_tgt) if raw_tgt is not None else None
                feats = {
                    k: float(v)
                    for k, v in item.metadata.items()
                    if k not in _DEFAULT_METADATA_IGNORE and isinstance(v, (int, float))
                }
                meta = {
                    k: v
                    for k, v in item.metadata.items()
                    if k not in feats and k not in _DEFAULT_METADATA_IGNORE
                }
            elif isinstance(item, dict):
                sym = str(sym_hint or item.get("symbol_id") or item.get("symbol") or "")
                mkt = str(item.get("market_id") or self._default_market_id)
                raw_ts = item.get("timestamp") or item.get("date") or item.get("time")
                if raw_ts is None:
                    msg = f"Item at index {idx} missing timestamp"
                    raise MalformedSampleError(msg)
                if not isinstance(raw_ts, datetime):
                    msg = (
                        f"Item at index {idx} timestamp must be datetime, "
                        f"got {type(raw_ts).__name__}"
                    )
                    raise InvalidTimestampError(msg)
                ts = raw_ts

                raw_le = item.get("label_end_time") or item.get("validation_due_at")
                if raw_le is not None:
                    if not isinstance(raw_le, datetime):
                        msg = f"Item at index {idx} label_end_time must be datetime"
                        raise LabelHorizonError(msg)
                    le = raw_le
                elif self._default_horizon is not None:
                    le = _ensure_utc(ts) + self._default_horizon
                else:
                    msg = (
                        f"Item at index {idx} (symbol '{sym}', timestamp {ts.isoformat()}) "
                        f"has no explicit label_end_time and no default_horizon configured."
                    )
                    raise LabelHorizonError(msg)

                raw_target = item.get("target")
                if raw_target is None:
                    raw_target = item.get("label")
                target = float(raw_target) if raw_target is not None else None
                feats = {
                    k: float(v)
                    for k, v in item.items()
                    if k not in _DEFAULT_METADATA_IGNORE and isinstance(v, (int, float))
                }
                meta = {
                    k: v
                    for k, v in item.items()
                    if k not in feats and k not in _DEFAULT_METADATA_IGNORE
                }
            else:
                msg = f"Item at index {idx} has unsupported type {type(item).__name__}"
                raise MalformedSampleError(msg)

            sym_clean = sym.strip().upper()
            if not sym_clean:
                msg = f"Item at index {idx} lacks required symbol_id"
                raise MalformedSampleError(msg)

            ts_utc = _ensure_utc(ts)
            le_utc = _ensure_utc(le) if le is not None else None

            if le_utc is not None and le_utc < ts_utc:
                msg = (
                    f"Sample at index {idx} for symbol '{sym_clean}' has label_end_time "
                    f"({le_utc.isoformat()}) strictly before timestamp ({ts_utc.isoformat()})"
                )
                raise LabelHorizonError(msg)

            # 2. Market operating hours validation
            if self._validate_market_hours and not validate_market_session(ts_utc, mkt):
                msg = (
                    f"Sample timestamp {ts_utc.isoformat()} for symbol '{sym_clean}' "
                    f"falls outside active market session for market '{mkt}'"
                )
                raise MarketCalendarMismatchError(msg)

            # 3. Duplicate composite key check
            composite_key = (sym_clean, ts_utc)
            if composite_key in seen_keys:
                msg = (
                    f"Duplicate observation detected for symbol '{sym_clean}' "
                    f"at timestamp {ts_utc.isoformat()}"
                )
                raise DuplicateSymbolTimestampError(msg)

            seen_keys.add(composite_key)
            symbols_found.add(sym_clean)
            markets_found.add(mkt)

            normalized_samples.append(
                MultiSymbolSample(
                    symbol_id=sym_clean,
                    market_id=mkt,
                    timestamp=ts_utc,
                    label_end_time=le_utc,
                    features=feats,
                    target=target,
                    metadata=meta,
                )
            )

        # 4. Deterministic chronological sort: (timestamp ASC, symbol_id ASC)
        normalized_samples.sort(key=lambda s: (s.timestamp, s.symbol_id))

        # 5. Assign clean global sequence indices
        aligned: list[MultiSymbolSample] = []
        unique_ts: list[datetime] = []
        last_ts: datetime | None = None

        for global_idx, s in enumerate(normalized_samples):
            if last_ts is None or s.timestamp != last_ts:
                unique_ts.append(s.timestamp)
                last_ts = s.timestamp

            s_copy = s.model_copy(update={"index": global_idx})
            aligned.append(s_copy)

        return MultiSymbolDataset(
            samples=aligned,
            symbols=tuple(sorted(symbols_found)),
            markets=tuple(sorted(markets_found)),
            unique_timestamps=tuple(unique_ts),
        )


class MultiSymbolWalkForwardSplitter:
    """Generates leakage-safe walk-forward cross-validation folds across multi-symbol panels."""

    def __init__(self, config: WalkForwardConfig) -> None:
        self._config = config

    def split(
        self,
        dataset: MultiSymbolDataset | Sequence[MultiSymbolSample | TimeSample | dict[str, Any]],
    ) -> SplitResult:
        """Split a multi-symbol dataset into purged, chronological walk-forward folds.

        Guarantees:
        1. Bounded by timestamps: all observations at timestamp T are kept in the same partition.
        2. Dynamic label horizon purging per observation: s.label_end_time > val_start.
        3. Post-validation embargo enforced across all symbols.
        4. Per-symbol partition mappings recorded in fold.train_indices_by_symbol.
        """
        if isinstance(dataset, MultiSymbolDataset):
            ds = dataset
        else:
            aligner = MultiSymbolAligner()
            ds = aligner.align(dataset)

        unique_ts = ds.unique_timestamps
        n_unique = len(unique_ts)

        if n_unique == 0:
            raise InsufficientDataError("Cannot split dataset with 0 unique timestamps")

        step_ts_size = self._config.step_size or self._config.val_size
        eval_ts_size = self._config.val_size + (self._config.test_size or 0)
        min_needed = self._config.min_train_size + eval_ts_size

        if n_unique < min_needed:
            msg = (
                f"Insufficient unique timestamps for multi-symbol cross-validation: "
                f"need at least {min_needed} timestamps "
                f"(min_train_size={self._config.min_train_size} + eval_size={eval_ts_size}), "
                f"but only {n_unique} unique timestamps available."
            )
            raise InsufficientDataError(msg)

        # Determine validation start timestamp indices
        val_start_ts_indices: list[int] = []
        if self._config.n_folds is not None:
            req_folds = self._config.n_folds
            if self._config.anchor == "start":
                for k in range(req_folds):
                    val_start_ts_indices.append(self._config.min_train_size + k * step_ts_size)
            else:
                last_start = n_unique - eval_ts_size
                first_start = last_start - (req_folds - 1) * step_ts_size
                for k in range(req_folds):
                    val_start_ts_indices.append(first_start + k * step_ts_size)
        else:
            cur = self._config.min_train_size
            while cur + eval_ts_size <= n_unique:
                val_start_ts_indices.append(cur)
                cur += step_ts_size

        if not val_start_ts_indices:
            raise InsufficientDataError("Cannot generate any valid folds with specified config")

        folds: list[WalkForwardFold] = []
        samples = ds.samples
        strict_purge = self._config.purge_overlap_strict

        for fold_idx, val_ts_idx in enumerate(val_start_ts_indices):
            val_start_time = unique_ts[val_ts_idx]
            val_end_ts_idx = min(n_unique - 1, val_ts_idx + self._config.val_size - 1)
            val_end_time = unique_ts[val_end_ts_idx]

            # Candidate training window timestamps
            if self._config.mode == "rolling" or self._config.max_train_size is not None:
                limit = self._config.max_train_size or self._config.min_train_size
                train_start_ts_idx = max(0, val_ts_idx - limit)
            else:
                train_start_ts_idx = 0
            train_start_time = unique_ts[train_start_ts_idx]

            # Slicing samples
            clean_train_indices: list[int] = []
            purged_indices: list[int] = []
            val_indices: list[int] = []
            embargoed_indices: list[int] = []

            train_by_sym: dict[str, list[int]] = {}
            val_by_sym: dict[str, list[int]] = {}

            # Embargo boundary
            embargo_end_time: datetime | None = None
            if self._config.embargo is not None:
                embargo_end_time = val_end_time + self._config.embargo

            for idx, s in enumerate(samples):
                ts = s.timestamp
                if hasattr(s, "symbol_id") and s.symbol_id:
                    sym = s.symbol_id
                elif hasattr(s, "metadata"):
                    sym = str(s.metadata.get("symbol_id", "unknown"))
                elif isinstance(s, dict):
                    sym = str(s.get("symbol_id") or s.get("symbol") or "unknown")
                else:
                    sym = "unknown"

                # 1. Candidate training partition
                if train_start_time <= ts < val_start_time:
                    # Evaluate dynamic label horizon purging
                    le = s.label_end_time
                    if le is not None:
                        if strict_purge:
                            is_overlapping = le >= val_start_time
                        else:
                            is_overlapping = le > val_start_time
                    else:
                        is_overlapping = False

                    if is_overlapping:
                        purged_indices.append(idx)
                    else:
                        clean_train_indices.append(idx)
                        train_by_sym.setdefault(sym, []).append(idx)

                # 2. Validation partition
                elif val_start_time <= ts <= val_end_time:
                    val_indices.append(idx)
                    val_by_sym.setdefault(sym, []).append(idx)

                # 3. Embargo partition
                elif embargo_end_time is not None and val_end_time < ts < embargo_end_time:
                    embargoed_indices.append(idx)

            if (
                self._config.enforce_min_train_after_purge
                and len(clean_train_indices) < self._config.min_train_size
            ):
                msg = (
                    f"Fold {fold_idx}: Clean training samples ({len(clean_train_indices)}) "
                    f"dropped below min_train_size ({self._config.min_train_size}) after purging."
                )
                raise InsufficientDataError(msg)

            train_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in clean_train_indices
            )
            val_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in val_indices
            )
            purged_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in purged_indices
            )
            embargoed_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in embargoed_indices
            )

            train_end_time = (
                samples[clean_train_indices[-1]].timestamp if clean_train_indices else None
            )

            fold = WalkForwardFold(
                fold_index=fold_idx,
                train_indices=tuple(clean_train_indices),
                val_indices=tuple(val_indices),
                purged_indices=tuple(purged_indices),
                embargoed_indices=tuple(embargoed_indices),
                train_start=train_start_time,
                train_end=train_end_time,
                val_start=val_start_time,
                val_end=val_end_time,
                train_sample_ids=train_sample_ids,
                val_sample_ids=val_sample_ids,
                purged_sample_ids=purged_sample_ids,
                embargoed_sample_ids=embargoed_sample_ids,
                train_indices_by_symbol={k: tuple(v) for k, v in train_by_sym.items()},
                val_indices_by_symbol={k: tuple(v) for k, v in val_by_sym.items()},
            )
            folds.append(fold)

        return SplitResult(
            folds=tuple(folds),
            config=self._config,
            total_samples=len(samples),
        )
