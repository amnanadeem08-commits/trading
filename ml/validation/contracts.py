"""Walk-forward cross-validation contracts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from ml.exceptions import InvalidSplitConfigError
from models.common import PlatformModel


class TimeSample(PlatformModel):
    """Normalized observation sample metadata for temporal splitting."""

    index: int = Field(ge=0, description="Original 0-based sequence index in dataset")
    timestamp: datetime = Field(description="Observation/feature availability timestamp")
    label_end_time: datetime | None = Field(
        default=None,
        description="Timestamp when label outcome is realized",
    )
    symbol_id: str | None = Field(default=None, description="Optional symbol identifier")
    market_id: str | None = Field(default=None, description="Optional market identifier")
    sample_id: str | None = Field(default=None, description="Optional unique sample identifier")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Arbitrary custom metadata")

    @field_validator("timestamp")
    @classmethod
    def ensure_timestamp_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @field_validator("label_end_time")
    @classmethod
    def ensure_label_end_time_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class WalkForwardFold(PlatformModel):
    """Single walk-forward split partition with explicit boundaries and sample indices."""

    fold_index: int = Field(ge=0, description="0-based index of this fold")
    train_indices: tuple[int, ...] = Field(description="Sample indices assigned to training")
    val_indices: tuple[int, ...] = Field(description="Sample indices assigned to validation")
    test_indices: tuple[int, ...] | None = Field(
        default=None,
        description="Optional sample indices assigned to fold-level test",
    )
    purged_indices: tuple[int, ...] = Field(
        default_factory=tuple,
        description="Sample indices purged from training due to label overlap with validation",
    )
    embargoed_indices: tuple[int, ...] = Field(
        default_factory=tuple,
        description="Sample indices excluded due to post-validation embargo",
    )

    # Boundary timestamps
    train_start: datetime | None = Field(
        default=None,
        description="Timestamp of the earliest training sample",
    )
    train_end: datetime | None = Field(
        default=None,
        description="Timestamp of the latest training sample (after purging)",
    )
    val_start: datetime = Field(description="Timestamp of the earliest validation sample")
    val_end: datetime = Field(description="Timestamp of the latest validation sample")
    test_start: datetime | None = Field(
        default=None,
        description="Timestamp of the earliest test sample (if fold test configured)",
    )
    test_end: datetime | None = Field(
        default=None,
        description="Timestamp of the latest test sample (if fold test configured)",
    )

    # Aligned sample identifiers
    train_sample_ids: tuple[str, ...] = Field(default_factory=tuple)
    val_sample_ids: tuple[str, ...] = Field(default_factory=tuple)
    test_sample_ids: tuple[str, ...] = Field(default_factory=tuple)
    purged_sample_ids: tuple[str, ...] = Field(default_factory=tuple)
    embargoed_sample_ids: tuple[str, ...] = Field(default_factory=tuple)

    # Per-symbol index mappings for multi-symbol cross-validation
    train_indices_by_symbol: dict[str, tuple[int, ...]] = Field(default_factory=dict)
    val_indices_by_symbol: dict[str, tuple[int, ...]] = Field(default_factory=dict)

    @property
    def train_size(self) -> int:
        """Return the number of clean training samples."""
        return len(self.train_indices)

    @property
    def val_size(self) -> int:
        """Return the number of validation samples."""
        return len(self.val_indices)

    @property
    def test_size(self) -> int:
        """Return the number of fold-level test samples."""
        return len(self.test_indices) if self.test_indices is not None else 0

    @property
    def purged_size(self) -> int:
        """Return the number of purged training samples."""
        return len(self.purged_indices)

    @property
    def embargoed_size(self) -> int:
        """Return the number of embargoed samples."""
        return len(self.embargoed_indices)


class WalkForwardConfig(PlatformModel):
    """Configuration for purged walk-forward cross-validation."""

    min_train_size: int = Field(ge=1, description="Minimum number of training samples required")
    val_size: int = Field(ge=1, description="Number of samples per validation window")
    n_folds: int | None = Field(default=None, ge=1, description="Number of folds to generate")
    step_size: int | None = Field(
        default=None,
        ge=1,
        description="Stride between fold validation starts (defaults to val_size)",
    )
    max_train_size: int | None = Field(
        default=None,
        ge=1,
        description="Maximum training window size (enables rolling-window if set)",
    )
    max_train_duration: timedelta | None = Field(
        default=None,
        description="Maximum training time duration for rolling-window training",
    )
    mode: Literal["expanding", "rolling"] = Field(
        default="expanding",
        description=(
            "Splitting mode: 'expanding' keeps all historical data; 'rolling' limits train size"
        ),
    )
    test_size: int | None = Field(
        default=None,
        ge=1,
        description="Optional fold-level test size immediately following validation",
    )
    final_test_size: int | None = Field(
        default=None,
        ge=1,
        description="Optional global holdout test size reserved at end of dataset",
    )
    label_horizon: timedelta | None = Field(
        default=None,
        description="Default label horizon duration if sample lacks explicit label_end_time",
    )
    embargo: timedelta | None = Field(
        default=None,
        description="Embargo duration applied after validation before test or subsequent samples",
    )
    duplicate_timestamp_policy: Literal["raise", "allow", "drop_duplicates"] = Field(
        default="raise",
        description="Policy for handling identical timestamps in dataset",
    )
    purge_overlap_strict: bool = Field(
        default=False,
        description=(
            "If True, purge when label_end_time >= val_start; "
            "if False, purge when label_end_time > val_start"
        ),
    )
    enforce_min_train_after_purge: bool = Field(
        default=True,
        description=(
            "If True, raise InsufficientDataError if training samples after purging "
            "drop below min_train_size"
        ),
    )
    anchor: Literal["start", "end"] = Field(
        default="start",
        description=(
            "When n_folds is set: 'start' progresses forward from min_train_size; "
            "'end' anchors the final fold at end of data"
        ),
    )

    @field_validator("label_horizon", "embargo", "max_train_duration")
    @classmethod
    def ensure_positive_duration(cls, value: timedelta | None) -> timedelta | None:
        if value is not None and value.total_seconds() <= 0:
            msg = "Duration must be strictly positive"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def validate_config_invariants(self) -> WalkForwardConfig:
        if self.max_train_size is not None and self.max_train_size < self.min_train_size:
            msg = (
                f"max_train_size ({self.max_train_size}) cannot be less than "
                f"min_train_size ({self.min_train_size})"
            )
            raise InvalidSplitConfigError(msg)
        return self


class SplitResult(PlatformModel):
    """Aggregate result from walk-forward cross-validation splitting."""

    folds: tuple[WalkForwardFold, ...]
    config: WalkForwardConfig
    total_samples: int = Field(ge=0, description="Total number of input samples")
    final_test_indices: tuple[int, ...] | None = Field(
        default=None,
        description="Global out-of-sample holdout test indices (if configured)",
    )
    final_test_sample_ids: tuple[str, ...] = Field(default_factory=tuple)
    final_test_start: datetime | None = None
    final_test_end: datetime | None = None

    @property
    def n_folds(self) -> int:
        """Return the number of folds generated."""
        return len(self.folds)
