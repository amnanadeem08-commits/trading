"""Purged walk-forward cross-validation splitter for financial time series."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from market_data.models.candle import Candle
from ml.validation.contracts import (
    SplitResult,
    TimeSample,
    WalkForwardConfig,
    WalkForwardFold,
)
from ml.validation.exceptions import (
    DataLeakageError,
    DuplicateTimestampError,
    InsufficientDataError,
    InvalidSplitConfigError,
    InvalidTimestampError,
    LabelHorizonError,
    NonChronologicalDataError,
)


def _ensure_utc(dt: datetime) -> datetime:
    """Ensure datetime is timezone-aware in UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def normalize_samples(
    data: Sequence[TimeSample | Candle | dict[str, Any] | datetime],
    *,
    config: WalkForwardConfig | None = None,
) -> tuple[TimeSample, ...]:
    """Normalize input items into a strictly validated sequence of TimeSample instances.

    Enforces:
    - Timezone-aware UTC timestamps
    - Explicit label end times (derived from sample or config.label_horizon)
    - Strictly positive label horizons (label_end_time >= timestamp)
    - Chronological timestamp ordering
    - Duplicate timestamp policy enforcement ('raise', 'allow', 'drop_duplicates')
    """
    if not data:
        return ()

    default_horizon = config.label_horizon if config is not None else None
    dup_policy = config.duplicate_timestamp_policy if config is not None else "raise"

    normalized: list[TimeSample] = []
    seen_timestamps: set[datetime] = set()

    for idx, item in enumerate(data):
        # 1. Extract raw timestamp and label_end_time
        if isinstance(item, TimeSample):
            ts = item.timestamp
            label_end = item.label_end_time
            sample_id = item.sample_id or f"sample_{idx}"
            meta = item.metadata
        elif isinstance(item, Candle):
            ts = item.timestamp
            label_end = None
            sample_id = f"{item.symbol_id}_{item.timestamp.isoformat()}"
            meta = {"open": item.open, "high": item.high, "low": item.low, "close": item.close}
        elif isinstance(item, dict):
            raw_ts = item.get("timestamp") or item.get("time") or item.get("date")
            if raw_ts is None:
                msg = f"Sample at index {idx} dictionary is missing 'timestamp' key"
                raise InvalidTimestampError(msg)
            if not isinstance(raw_ts, datetime):
                msg = (
                    f"Sample at index {idx} 'timestamp' must be a datetime, "
                    f"got {type(raw_ts).__name__}"
                )
                raise InvalidTimestampError(msg)
            ts = raw_ts
            raw_label_end = item.get("label_end_time") or item.get("validation_due_at")
            if raw_label_end is not None:
                if not isinstance(raw_label_end, datetime):
                    msg = f"Sample at index {idx} 'label_end_time' must be a datetime"
                    raise LabelHorizonError(msg)
                label_end = raw_label_end
            else:
                raw_horizon = item.get("horizon") or item.get("label_horizon")
                if isinstance(raw_horizon, timedelta):
                    label_end = ts + raw_horizon
                elif isinstance(raw_horizon, (int, float)):
                    label_end = ts + timedelta(seconds=float(raw_horizon))
                else:
                    label_end = None
            sample_id = str(item.get("sample_id") or item.get("id") or f"sample_{idx}")
            meta = {k: v for k, v in item.items() if k not in {"timestamp", "label_end_time"}}
        elif isinstance(item, datetime):
            ts = item
            label_end = None
            sample_id = f"sample_{idx}"
            meta = {}
        else:
            msg = f"Unsupported sample type at index {idx}: {type(item).__name__}"
            raise InvalidTimestampError(msg)

        # 2. Convert to UTC
        try:
            ts_utc = _ensure_utc(ts)
        except Exception as error:
            msg = f"Invalid timestamp at index {idx}: {error}"
            raise InvalidTimestampError(msg) from error

        # 3. Resolve label end time
        if label_end is not None:
            label_end_utc = _ensure_utc(label_end)
        elif default_horizon is not None:
            label_end_utc = ts_utc + default_horizon
        else:
            msg = (
                f"Sample at index {idx} (timestamp={ts_utc.isoformat()}) has no explicit "
                f"label_end_time and no config.label_horizon was specified. "
                f"Never silently assume a label horizon."
            )
            raise LabelHorizonError(msg)

        # 4. Check label horizon validity
        if label_end_utc < ts_utc:
            msg = (
                f"Sample at index {idx} has label_end_time ({label_end_utc.isoformat()}) "
                f"strictly before observation timestamp ({ts_utc.isoformat()})"
            )
            raise LabelHorizonError(msg)

        # 5. Chronological order & duplicate checking
        if normalized:
            prev_ts = normalized[-1].timestamp
            if ts_utc < prev_ts:
                msg = (
                    f"Non-chronological timestamp at index {idx}: "
                    f"{ts_utc.isoformat()} precedes previous timestamp {prev_ts.isoformat()}"
                )
                raise NonChronologicalDataError(msg)

            if ts_utc == prev_ts:
                if dup_policy == "raise":
                    msg = f"Duplicate timestamp detected at index {idx}: {ts_utc.isoformat()}"
                    raise DuplicateTimestampError(msg)
                if dup_policy == "drop_duplicates":
                    continue
                # If dup_policy == "allow", proceed to append

        seen_timestamps.add(ts_utc)
        normalized.append(
            TimeSample(
                index=idx,
                timestamp=ts_utc,
                label_end_time=label_end_utc,
                sample_id=sample_id,
                metadata=meta,
            )
        )

    return tuple(normalized)


def validate_fold_leakage(
    fold: WalkForwardFold,
    samples: Sequence[TimeSample],
    config: WalkForwardConfig | None = None,
) -> None:
    """Verify zero information or label leakage in a generated fold partition.

    Raises DataLeakageError if:
    - Train and validation partitions intersect.
    - Train and fold-test partitions intersect.
    - Validation and fold-test partitions intersect.
    - Any training sample observation occurs after validation start.
    - Any training sample label end overlaps into the validation window.
    - Any fold-test sample observation occurs before post-validation embargo expires.
    - Partition indices are misaligned with input sample count.
    """
    strict_purge = config.purge_overlap_strict if config is not None else False
    embargo = config.embargo if config is not None else None

    train_set = set(fold.train_indices)
    val_set = set(fold.val_indices)
    purged_set = set(fold.purged_indices)
    embargoed_set = set(fold.embargoed_indices)
    test_set = set(fold.test_indices) if fold.test_indices is not None else set()

    # 1. Disjointness checks
    if train_set & val_set:
        msg = f"Fold {fold.fold_index}: Train and Val sets overlap: {train_set & val_set}"
        raise DataLeakageError(msg)

    if train_set & purged_set:
        msg = f"Fold {fold.fold_index}: Train and Purged sets overlap: {train_set & purged_set}"
        raise DataLeakageError(msg)

    if train_set & test_set:
        msg = f"Fold {fold.fold_index}: Train and Test sets overlap: {train_set & test_set}"
        raise DataLeakageError(msg)

    if val_set & test_set:
        msg = f"Fold {fold.fold_index}: Val and Test sets overlap: {val_set & test_set}"
        raise DataLeakageError(msg)

    if test_set & embargoed_set:
        msg = f"Fold {fold.fold_index}: Test and Embargoed sets overlap: {test_set & embargoed_set}"
        raise DataLeakageError(msg)

    # 2. Chronological & Purge Boundary Validation
    sample_lookup = {s.index: s for s in samples}

    for idx in fold.train_indices:
        sample = sample_lookup.get(idx)
        if sample is None:
            msg = f"Fold {fold.fold_index}: Training index {idx} not in sample sequence"
            raise DataLeakageError(msg)

        # Observation must be strictly before validation start
        if sample.timestamp >= fold.val_start:
            msg = (
                f"Fold {fold.fold_index}: Training sample {idx} timestamp "
                f"({sample.timestamp.isoformat()}) >= val_start ({fold.val_start.isoformat()})"
            )
            raise DataLeakageError(msg)

        # Label outcome must not overlap validation window
        if sample.label_end_time is not None:
            if strict_purge:
                has_leak = sample.label_end_time >= fold.val_start
            else:
                has_leak = sample.label_end_time > fold.val_start

            if has_leak:
                msg = (
                    f"Fold {fold.fold_index}: Training sample {idx} label_end_time "
                    f"({sample.label_end_time.isoformat()}) overlaps val_start "
                    f"({fold.val_start.isoformat()}). Sample must be purged."
                )
                raise DataLeakageError(msg)

    # 3. Validation window bounds
    for idx in fold.val_indices:
        sample = sample_lookup.get(idx)
        if sample is None:
            msg = f"Fold {fold.fold_index}: Validation index {idx} not in sample sequence"
            raise DataLeakageError(msg)
        if sample.timestamp < fold.val_start or sample.timestamp > fold.val_end:
            msg = (
                f"Fold {fold.fold_index}: Validation sample {idx} timestamp "
                f"({sample.timestamp.isoformat()}) out of bounds [{fold.val_start}, {fold.val_end}]"
            )
            raise DataLeakageError(msg)

    # 4. Post-Validation Embargo Enforcement
    if fold.test_indices is not None and embargo is not None:
        embargo_cutoff = fold.val_end + embargo
        for idx in fold.test_indices:
            sample = sample_lookup.get(idx)
            if sample is None:
                msg = f"Fold {fold.fold_index}: Test index {idx} not in sample sequence"
                raise DataLeakageError(msg)
            if sample.timestamp < embargo_cutoff:
                msg = (
                    f"Fold {fold.fold_index}: Test sample {idx} timestamp "
                    f"({sample.timestamp.isoformat()}) occurs before post-val embargo cutoff "
                    f"({embargo_cutoff.isoformat()})"
                )
                raise DataLeakageError(msg)


class PurgedWalkForwardSplitter:
    """Deterministic, leakage-safe walk-forward cross-validation splitter."""

    def __init__(self, config: WalkForwardConfig) -> None:
        self._config = config
        self._validate_config(config)

    @property
    def config(self) -> WalkForwardConfig:
        """Return the splitter configuration."""
        return self._config

    @staticmethod
    def _validate_config(config: WalkForwardConfig) -> None:
        """Validate split configuration invariants."""
        if config.min_train_size < 1:
            msg = f"min_train_size must be >= 1, got {config.min_train_size}"
            raise InvalidSplitConfigError(msg)

        if config.val_size < 1:
            msg = f"val_size must be >= 1, got {config.val_size}"
            raise InvalidSplitConfigError(msg)

        if config.max_train_size is not None and config.max_train_size < config.min_train_size:
            msg = (
                f"max_train_size ({config.max_train_size}) cannot be less than "
                f"min_train_size ({config.min_train_size})"
            )
            raise InvalidSplitConfigError(msg)

        if config.step_size is not None and config.step_size < 1:
            msg = f"step_size must be >= 1, got {config.step_size}"
            raise InvalidSplitConfigError(msg)

        if config.n_folds is not None and config.n_folds < 1:
            msg = f"n_folds must be >= 1, got {config.n_folds}"
            raise InvalidSplitConfigError(msg)

        if config.test_size is not None and config.test_size < 1:
            msg = f"test_size must be >= 1, got {config.test_size}"
            raise InvalidSplitConfigError(msg)

        if config.final_test_size is not None and config.final_test_size < 1:
            msg = f"final_test_size must be >= 1, got {config.final_test_size}"
            raise InvalidSplitConfigError(msg)

    def split(
        self,
        data: Sequence[TimeSample | Candle | dict[str, Any] | datetime],
    ) -> SplitResult:
        """Generate deterministic, purged walk-forward cross-validation folds."""
        samples = normalize_samples(data, config=self._config)
        total_n = len(samples)

        if total_n == 0:
            msg = "Cannot split empty dataset: provided 0 samples"
            raise InsufficientDataError(msg)

        step_size = (
            self._config.step_size if self._config.step_size is not None else self._config.val_size
        )
        eval_size = self._config.val_size + (self._config.test_size or 0)

        # 1. Handle global final holdout test set
        if self._config.final_test_size is not None:
            if self._config.final_test_size >= total_n:
                msg = (
                    f"final_test_size ({self._config.final_test_size}) must be strictly less "
                    f"than total samples ({total_n})"
                )
                raise InsufficientDataError(msg)
            final_test_start_idx = total_n - self._config.final_test_size
            ft_indices: tuple[int, ...] = tuple(range(final_test_start_idx, total_n))
            final_test_indices: tuple[int, ...] | None = ft_indices
            final_test_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in ft_indices
            )
            final_test_start = samples[ft_indices[0]].timestamp
            final_test_end = samples[ft_indices[-1]].timestamp
            n_cv = final_test_start_idx
        else:
            final_test_indices = None
            final_test_sample_ids = ()
            final_test_start = None
            final_test_end = None
            n_cv = total_n

        # 2. Check minimum samples for at least 1 fold
        min_needed = self._config.min_train_size + eval_size
        if n_cv < min_needed:
            msg = (
                f"Insufficient samples for cross-validation: need at least {min_needed} "
                f"(min_train_size={self._config.min_train_size} + eval_size={eval_size}), "
                f"but only {n_cv} are available for CV (total {total_n})"
            )
            raise InsufficientDataError(msg)

        # 3. Determine fold validation start indices
        val_starts: list[int] = []
        if self._config.n_folds is not None:
            req_folds = self._config.n_folds
            if self._config.anchor == "start":
                last_eval_end = (
                    self._config.min_train_size + (req_folds - 1) * step_size + eval_size
                )
                if last_eval_end > n_cv:
                    msg = (
                        f"Cannot generate {req_folds} folds: requires at least {last_eval_end} "
                        f"samples, but only {n_cv} are available"
                    )
                    raise InsufficientDataError(msg)
                for k in range(req_folds):
                    val_starts.append(self._config.min_train_size + k * step_size)
            elif self._config.anchor == "end":
                val_start_last = n_cv - eval_size
                val_start_first = val_start_last - (req_folds - 1) * step_size
                if val_start_first < self._config.min_train_size:
                    msg = (
                        f"Cannot generate {req_folds} folds anchored to end: fold 0 validation "
                        f"would start at index {val_start_first}, leaving fewer than "
                        f"min_train_size={self._config.min_train_size} samples"
                    )
                    raise InsufficientDataError(msg)
                for k in range(req_folds):
                    val_starts.append(val_start_first + k * step_size)
        else:
            # Generate all possible folds forward from min_train_size
            current = self._config.min_train_size
            while current + eval_size <= n_cv:
                val_starts.append(current)
                current += step_size

            if not val_starts:
                msg = f"Cannot generate any valid folds with n_cv={n_cv} and eval_size={eval_size}"
                raise InsufficientDataError(msg)

        # 4. Construct each fold
        folds: list[WalkForwardFold] = []
        strict_purge = self._config.purge_overlap_strict

        for fold_idx, val_start_idx in enumerate(val_starts):
            val_end_idx = val_start_idx + self._config.val_size
            val_indices = tuple(range(val_start_idx, val_end_idx))
            val_start_time = samples[val_start_idx].timestamp
            val_end_time = samples[val_end_idx - 1].timestamp
            val_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in val_indices
            )

            # Determine candidate training range
            if self._config.mode == "rolling" or self._config.max_train_size is not None:
                train_limit = self._config.max_train_size or self._config.min_train_size
                train_start_idx = max(0, val_start_idx - train_limit)
            else:
                train_start_idx = 0

            candidate_train_indices = list(range(train_start_idx, val_start_idx))

            # Apply max_train_duration if specified
            if self._config.max_train_duration is not None:
                duration_cutoff = val_start_time - self._config.max_train_duration
                candidate_train_indices = [
                    i for i in candidate_train_indices if samples[i].timestamp >= duration_cutoff
                ]

            # Execute Purging
            clean_train_indices: list[int] = []
            purged_indices: list[int] = []

            for i in candidate_train_indices:
                sample = samples[i]
                label_end = sample.label_end_time
                if label_end is not None:
                    if strict_purge:
                        is_overlapping = label_end >= val_start_time
                    else:
                        is_overlapping = label_end > val_start_time
                else:
                    is_overlapping = False

                if is_overlapping:
                    purged_indices.append(i)
                else:
                    clean_train_indices.append(i)

            # Enforce minimum training size after purging
            if (
                self._config.enforce_min_train_after_purge
                and len(clean_train_indices) < self._config.min_train_size
            ):
                msg = (
                    f"Fold {fold_idx}: Training sample count dropped to {len(clean_train_indices)} "
                    f"after purging {len(purged_indices)} overlapping samples, which is below "
                    f"min_train_size={self._config.min_train_size}. Consider increasing training "
                    f"window or setting enforce_min_train_after_purge=False."
                )
                raise InsufficientDataError(msg)

            train_indices = tuple(clean_train_indices)
            train_start_time = samples[train_indices[0]].timestamp if train_indices else None
            train_end_time = samples[train_indices[-1]].timestamp if train_indices else None
            train_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in train_indices
            )
            purged_sample_ids = tuple(
                samples[i].sample_id or str(samples[i].index) for i in purged_indices
            )

            # Fold-level Test & Embargo
            if self._config.test_size is not None:
                if self._config.embargo is not None:
                    embargo_cutoff = val_end_time + self._config.embargo
                    embargoed_list = [
                        i for i in range(val_end_idx, n_cv) if samples[i].timestamp < embargo_cutoff
                    ]
                    test_candidates = [
                        i
                        for i in range(val_end_idx, n_cv)
                        if samples[i].timestamp >= embargo_cutoff
                    ]
                    if len(test_candidates) < self._config.test_size:
                        msg = (
                            f"Fold {fold_idx}: Cannot satisfy test_size={self._config.test_size} "
                            f"after post-val embargo duration ({self._config.embargo}): "
                            f"only {len(test_candidates)} samples remain"
                        )
                        raise InsufficientDataError(msg)
                    t_indices: tuple[int, ...] = tuple(test_candidates[: self._config.test_size])
                    embargoed_indices = tuple(embargoed_list)
                else:
                    t_indices = tuple(range(val_end_idx, val_end_idx + self._config.test_size))
                    embargoed_indices = ()

                test_indices = t_indices
                test_start_time = samples[t_indices[0]].timestamp
                test_end_time = samples[t_indices[-1]].timestamp
                test_sample_ids = tuple(
                    samples[i].sample_id or str(samples[i].index) for i in t_indices
                )
                embargoed_sample_ids = tuple(
                    samples[i].sample_id or str(samples[i].index) for i in embargoed_indices
                )
            else:
                test_indices = None
                embargoed_indices = ()
                test_start_time = None
                test_end_time = None
                test_sample_ids = ()
                embargoed_sample_ids = ()

            # Build fold contract
            fold = WalkForwardFold(
                fold_index=fold_idx,
                train_indices=train_indices,
                val_indices=val_indices,
                test_indices=test_indices,
                purged_indices=tuple(purged_indices),
                embargoed_indices=embargoed_indices,
                train_start=train_start_time,
                train_end=train_end_time,
                val_start=val_start_time,
                val_end=val_end_time,
                test_start=test_start_time,
                test_end=test_end_time,
                train_sample_ids=train_sample_ids,
                val_sample_ids=val_sample_ids,
                test_sample_ids=test_sample_ids,
                purged_sample_ids=purged_sample_ids,
                embargoed_sample_ids=embargoed_sample_ids,
            )

            # Audit fold for mathematical leakage invariance
            validate_fold_leakage(fold, samples, config=self._config)
            folds.append(fold)

        # 5. Check global holdout embargo
        if final_test_indices is not None and self._config.embargo is not None and folds:
            last_fold = folds[-1]
            last_fold_end = last_fold.test_end or last_fold.val_end
            embargo_cutoff = last_fold_end + self._config.embargo
            if final_test_start is not None and final_test_start < embargo_cutoff:
                msg = (
                    f"Final holdout test partition starts at {final_test_start.isoformat()}, "
                    f"which falls inside the post-validation embargo period ending at "
                    f"{embargo_cutoff.isoformat()}"
                )
                raise DataLeakageError(msg)

        return SplitResult(
            folds=tuple(folds),
            config=self._config,
            total_samples=total_n,
            final_test_indices=final_test_indices,
            final_test_sample_ids=final_test_sample_ids,
            final_test_start=final_test_start,
            final_test_end=final_test_end,
        )

    def split_indices(
        self,
        timestamps: Sequence[datetime],
        label_end_times: Sequence[datetime] | None = None,
    ) -> SplitResult:
        """Convenience method to split directly from timestamp sequences."""
        if label_end_times is not None and len(timestamps) != len(label_end_times):
            msg = (
                f"timestamps length ({len(timestamps)}) != "
                f"label_end_times length ({len(label_end_times)})"
            )
            raise InvalidSplitConfigError(msg)

        samples: list[TimeSample] = []
        for idx, ts in enumerate(timestamps):
            le = label_end_times[idx] if label_end_times is not None else None
            samples.append(
                TimeSample(
                    index=idx,
                    timestamp=ts,
                    label_end_time=le,
                    sample_id=f"idx_{idx}",
                )
            )

        return self.split(samples)
