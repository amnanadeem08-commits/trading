"""Contracts and metadata for stateful feature preprocessing."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import Field

from models.common import PlatformModel


class FeatureColumnStats(PlatformModel):
    """Fitted descriptive statistics for a single feature column."""

    name: str = Field(min_length=1, description="Feature column name")
    count: int = Field(ge=0, description="Number of finite observations in training partition")
    mean: float = Field(description="Sample mean of the feature")
    std: float = Field(ge=0.0, description="Sample standard deviation (population std)")
    min_value: float = Field(description="Minimum observed value in training partition")
    max_value: float = Field(description="Maximum observed value in training partition")
    median: float = Field(description="Median observed value")
    q25: float = Field(description="25th percentile value")
    q75: float = Field(description="75th percentile value")
    iqr: float = Field(ge=0.0, description="Interquartile range (q75 - q25)")
    is_constant: bool = Field(description="True if column has zero variance (max == min)")


class FittedScalerState(PlatformModel):
    """Immutable state snapshot of all parameters learned strictly from training data."""

    feature_set_id: str = Field(min_length=1, description="Identifier of the feature set")
    feature_names: tuple[str, ...] = Field(description="Ordered list of feature column names")
    columns: dict[str, FeatureColumnStats] = Field(description="Mapping of column name to stats")
    fitted_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="Timestamp when fitting occurred",
    )
    train_record_count: int = Field(ge=0, description="Total training samples fitted")
    train_hash: str = Field(description="Deterministic hash of training inputs for provenance")
    metadata: dict[str, str] = Field(default_factory=dict, description="Custom metadata")


class PreprocessingConfig(PlatformModel):
    """Configuration for stateful feature preprocessing, scaling, and imputation."""

    scaler_type: Literal["standard", "minmax", "robust", "none"] = Field(
        default="standard",
        description="Scaling algorithm: standard (z-score), minmax, robust (median/IQR), or none",
    )
    impute_strategy: Literal["mean", "median", "zero", "constant", "raise"] = Field(
        default="mean",
        description="Strategy for handling missing feature values",
    )
    impute_constant: float = Field(
        default=0.0,
        description="Constant value to use when impute_strategy='constant'",
    )
    non_finite_strategy: Literal["clip", "impute", "raise"] = Field(
        default="clip",
        description="Strategy for handling non-finite values (inf, -inf, nan)",
    )
    constant_column_policy: Literal["zero", "pass_through", "raise"] = Field(
        default="zero",
        description="Policy when a feature column has zero variance (std == 0)",
    )
    unexpected_column_policy: Literal["drop", "raise", "pass_through"] = Field(
        default="drop",
        description="Policy when unexpected feature columns appear in validation/test data",
    )
    missing_column_policy: Literal["impute", "raise"] = Field(
        default="impute",
        description="Policy when a feature column present in training is missing in transform data",
    )
    feature_columns: tuple[str, ...] | None = Field(
        default=None,
        description="Explicit ordered list of feature columns (derived from training if None)",
    )
    ignore_columns: tuple[str, ...] = Field(
        default=(
            "timestamp",
            "sample_id",
            "index",
            "id",
            "date",
            "time",
            "target",
            "label",
            "symbol",
            "symbol_id",
            "market_id",
        ),
        description="Columns preserved without transformation as metadata/identifiers",
    )
    minmax_range: tuple[float, float] = Field(
        default=(0.0, 1.0),
        description="Target range (min, max) for MinMaxScaler",
    )
