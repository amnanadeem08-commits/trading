"""Stateful feature preprocessing pipelines preventing cross-fold distribution leakage."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import numpy as np

from ml.exceptions import (
    ConstantFeatureColumnError,
    FeaturePreprocessingError,
    InvalidFitPartitionError,
    MissingFeatureColumnError,
    MissingFeatureValueError,
    NonFiniteFeatureError,
    UnexpectedFeatureColumnError,
    UnfittedPipelineError,
)
from ml.features.feature_metadata import FeatureMetadata
from ml.features.feature_pipeline import FeaturePipeline
from ml.features.feature_set import FeatureSet
from ml.features.preprocessing_contracts import (
    FeatureColumnStats,
    FittedScalerState,
    PreprocessingConfig,
)
from ml.validation.contracts import TimeSample, WalkForwardFold


def _extract_dict(item: Any) -> dict[str, Any]:
    """Extract a dictionary representation from TimeSample, dict, or object."""
    if isinstance(item, TimeSample):
        d = dict(item.metadata)
        d["timestamp"] = item.timestamp
        d["sample_id"] = item.sample_id
        d["index"] = item.index
        return d
    if isinstance(item, dict):
        return dict(item)
    if hasattr(item, "model_dump"):
        return dict(item.model_dump())
    if hasattr(item, "__dict__"):
        return dict(item.__dict__)
    msg = f"Cannot extract dictionary from record of type {type(item).__name__}"
    raise FeaturePreprocessingError(msg)


def _compute_deterministic_hash(records: Sequence[dict[str, Any]], cols: Sequence[str]) -> str:
    """Compute deterministic SHA256 hash of training data values for provenance."""
    hasher = hashlib.sha256()
    for rec in records:
        row_vals = [str(rec.get(c, "")) for c in cols]
        hasher.update(",".join(row_vals).encode("utf-8"))
    return hasher.hexdigest()[:16]


class StatefulFeaturePipeline(FeaturePipeline):
    """Base class for stateful feature preprocessors fitted strictly on training data."""

    def __init__(
        self,
        *,
        feature_set_id: str,
        name: str,
        version: str,
        source_dataset_id: str,
        config: PreprocessingConfig | None = None,
    ) -> None:
        self._feature_set_id = feature_set_id
        self._name = name
        self._version = version
        self._source_dataset_id = source_dataset_id
        self._config = config or PreprocessingConfig()
        self._state: FittedScalerState | None = None

    @property
    def config(self) -> PreprocessingConfig:
        """Return the pipeline preprocessing configuration."""
        return self._config

    @property
    def is_fitted(self) -> bool:
        """Return True if the pipeline has been fitted on training data."""
        return self._state is not None

    @property
    def state(self) -> FittedScalerState:
        """Return the fitted scaler parameters, raising if unfitted."""
        if self._state is None:
            raise UnfittedPipelineError(
                f"Feature pipeline '{self._feature_set_id}' is not fitted. "
                f"Call fit(train_records) before accessing fitted state."
            )
        return self._state

    def feature_set_id(self) -> str:
        return self._feature_set_id

    def metadata(self) -> FeatureMetadata:
        attrs = {
            "scaler_type": self._config.scaler_type,
            "is_fitted": str(self.is_fitted),
        }
        if self._state is not None:
            attrs["train_record_count"] = str(self._state.train_record_count)
            attrs["train_hash"] = self._state.train_hash
        return FeatureMetadata(
            feature_set_id=self._feature_set_id,
            name=self._name,
            version=self._version,
            source_dataset_id=self._source_dataset_id,
            field_count=len(self._state.feature_names) if self._state is not None else 0,
            attributes=attrs,
        )

    def clone(self) -> StatefulFeaturePipeline:
        """Create a fresh, unfitted copy of this pipeline configuration."""
        return self.__class__(
            feature_set_id=self._feature_set_id,
            name=self._name,
            version=self._version,
            source_dataset_id=self._source_dataset_id,
            config=self._config.model_copy(deep=True),
        )

    def fit(
        self,
        records: Sequence[dict[str, Any] | TimeSample | Any],
        *,
        partition_type: str = "train",
    ) -> StatefulFeaturePipeline:
        """Fit preprocessing parameters strictly on the training partition.

        Raises InvalidFitPartitionError if called on validation or test partitions.
        """
        partition_clean = partition_type.strip().lower()
        if partition_clean in {"val", "validation", "test", "holdout"}:
            msg = (
                f"Cannot fit feature pipeline on partition '{partition_type}'. "
                f"Fitting on validation or test data violates strict look-ahead separation "
                f"and causes data leakage."
            )
            raise InvalidFitPartitionError(msg)

        if not records:
            msg = f"Cannot fit pipeline '{self._feature_set_id}' on empty record sequence"
            raise FeaturePreprocessingError(msg)

        dict_records = [_extract_dict(r) for r in records]

        # 1. Determine feature columns
        if self._config.feature_columns is not None:
            cols = list(self._config.feature_columns)
        else:
            first_rec = dict_records[0]
            discovered: list[str] = []
            for k, v in first_rec.items():
                if k not in self._config.ignore_columns and isinstance(v, (int, float)):
                    discovered.append(k)
            cols = discovered

        if not cols:
            msg = f"No numeric feature columns found to fit in pipeline '{self._feature_set_id}'"
            raise FeaturePreprocessingError(msg)

        # 2. Compute statistics per column strictly on training records
        column_stats: dict[str, FeatureColumnStats] = {}

        for col in cols:
            raw_vals: list[float] = []
            for idx, rec in enumerate(dict_records):
                if col not in rec or rec[col] is None:
                    continue
                val = rec[col]
                try:
                    fval = float(val)
                except (ValueError, TypeError) as err:
                    msg = (
                        f"Non-numeric value '{val}' in feature column '{col}' at record index {idx}"
                    )
                    raise FeaturePreprocessingError(msg) from err

                if not math.isfinite(fval):
                    if self._config.non_finite_strategy == "raise":
                        msg = (
                            f"Non-finite value '{fval}' in training column '{col}' "
                            f"at record index {idx}"
                        )
                        raise NonFiniteFeatureError(msg)
                    # Non-finites are skipped for computing initial mean/std
                    continue
                raw_vals.append(fval)

            if not raw_vals:
                msg = f"Feature column '{col}' contains no finite values in training records"
                raise FeaturePreprocessingError(msg)

            arr = np.array(raw_vals, dtype=np.float64)
            count = len(arr)
            mean_val = float(np.mean(arr))
            std_val = float(np.std(arr, ddof=0))
            min_val = float(np.min(arr))
            max_val = float(np.max(arr))
            median_val = float(np.median(arr))
            q25_val = float(np.percentile(arr, 25))
            q75_val = float(np.percentile(arr, 75))
            iqr_val = float(max(0.0, q75_val - q25_val))
            is_constant = bool(max_val == min_val or std_val == 0.0)

            if is_constant and self._config.constant_column_policy == "raise":
                msg = (
                    f"Feature column '{col}' has zero variance (constant value {mean_val}) "
                    f"in training data"
                )
                raise ConstantFeatureColumnError(msg)

            column_stats[col] = FeatureColumnStats(
                name=col,
                count=count,
                mean=mean_val,
                std=std_val,
                min_value=min_val,
                max_value=max_val,
                median=median_val,
                q25=q25_val,
                q75=q75_val,
                iqr=iqr_val,
                is_constant=is_constant,
            )

        train_hash = _compute_deterministic_hash(dict_records, cols)

        self._state = FittedScalerState(
            feature_set_id=self._feature_set_id,
            feature_names=tuple(cols),
            columns=column_stats,
            fitted_at=datetime.now(UTC),
            train_record_count=len(dict_records),
            train_hash=train_hash,
            metadata={"partition_type": partition_type},
        )
        return self

    def transform(
        self,
        records: tuple[dict[str, Any], ...] | Sequence[dict[str, Any] | TimeSample | Any],
    ) -> FeatureSet:
        """Apply learned scaling and transformation parameters to input records.

        Raises UnfittedPipelineError if transform is invoked before fit.
        """
        if self._state is None:
            raise UnfittedPipelineError(
                f"Pipeline '{self._feature_set_id}' is not fitted. "
                f"Call fit(train_records) before calling transform()."
            )

        state = self._state
        dict_records = [_extract_dict(r) for r in records]
        transformed_records: list[dict[str, Any]] = []

        for idx, rec in enumerate(dict_records):
            out_rec: dict[str, Any] = {}

            # 1. Preserve ignored/metadata columns
            for k in self._config.ignore_columns:
                if k in rec:
                    out_rec[k] = rec[k]

            # 2. Check for unexpected columns
            for k in rec:
                if k not in state.columns and k not in self._config.ignore_columns:
                    if self._config.unexpected_column_policy == "raise":
                        msg = (
                            f"Unexpected feature column '{k}' encountered at record index {idx} "
                            f"not present in fitted training columns {state.feature_names}"
                        )
                        raise UnexpectedFeatureColumnError(msg)
                    if self._config.unexpected_column_policy == "pass_through":
                        out_rec[k] = rec[k]
                    # If 'drop', ignored

            # 3. Transform expected feature columns in strict order
            for col in state.feature_names:
                stats = state.columns[col]

                # Check missing column
                if col not in rec or rec[col] is None:
                    if self._config.missing_column_policy == "raise":
                        msg = (
                            f"Feature column '{col}' is missing at record index {idx}. "
                            f"Policy requires all fitted columns to be present."
                        )
                        raise MissingFeatureColumnError(msg)
                    raw_val = None
                else:
                    raw_val = rec[col]

                # Handle missing value imputation
                if raw_val is None:
                    if self._config.impute_strategy == "raise":
                        msg = f"Missing value encountered for feature '{col}' at record index {idx}"
                        raise MissingFeatureValueError(msg)
                    if self._config.impute_strategy == "mean":
                        fval = stats.mean
                    elif self._config.impute_strategy == "median":
                        fval = stats.median
                    elif self._config.impute_strategy == "zero":
                        fval = 0.0
                    elif self._config.impute_strategy == "constant":
                        fval = self._config.impute_constant
                    else:
                        fval = stats.mean
                else:
                    try:
                        fval = float(raw_val)
                    except (ValueError, TypeError) as err:
                        msg = (
                            f"Cannot convert value '{raw_val}' in column '{col}' to float "
                            f"at record index {idx}"
                        )
                        raise FeaturePreprocessingError(msg) from err

                    # Handle non-finite values (inf, nan)
                    if not math.isfinite(fval):
                        if self._config.non_finite_strategy == "raise":
                            msg = (
                                f"Non-finite value '{fval}' in column '{col}' at record index {idx}"
                            )
                            raise NonFiniteFeatureError(msg)
                        if self._config.non_finite_strategy == "impute":
                            fval = stats.median
                        elif self._config.non_finite_strategy == "clip":
                            if math.isnan(fval):
                                fval = stats.median
                            elif fval > stats.max_value:
                                fval = stats.max_value
                            elif fval < stats.min_value:
                                fval = stats.min_value

                # Apply scaling algorithm using training statistics
                if self._config.scaler_type == "none":
                    scaled_val = fval
                elif stats.is_constant:
                    if self._config.constant_column_policy == "zero":
                        scaled_val = 0.0
                    elif self._config.constant_column_policy == "pass_through":
                        scaled_val = fval
                    else:
                        scaled_val = 0.0
                elif self._config.scaler_type == "standard":
                    scaled_val = (fval - stats.mean) / stats.std if stats.std > 0.0 else 0.0
                elif self._config.scaler_type == "minmax":
                    low, high = self._config.minmax_range
                    range_diff = stats.max_value - stats.min_value
                    if range_diff > 0.0:
                        norm = (fval - stats.min_value) / range_diff
                        scaled_val = low + norm * (high - low)
                    else:
                        scaled_val = low
                elif self._config.scaler_type == "robust":
                    divisor = stats.iqr if stats.iqr > 0.0 else 1.0
                    scaled_val = (fval - stats.median) / divisor
                else:
                    scaled_val = fval

                out_rec[col] = float(scaled_val)

            transformed_records.append(out_rec)

        return FeatureSet(
            feature_set_id=self._feature_set_id,
            metadata=self.metadata().model_copy(update={"field_count": len(state.feature_names)}),
            records=tuple(transformed_records),
        )


class StandardScalerPipeline(StatefulFeaturePipeline):
    """Z-score standard scaler pipeline ((x - mean) / std)."""

    def __init__(
        self,
        *,
        feature_set_id: str = "standard-scaled-features",
        name: str = "Standard Scaler",
        version: str = "1.0.0",
        source_dataset_id: str = "raw-records",
        config: PreprocessingConfig | None = None,
    ) -> None:
        cfg = config or PreprocessingConfig(scaler_type="standard")
        super().__init__(
            feature_set_id=feature_set_id,
            name=name,
            version=version,
            source_dataset_id=source_dataset_id,
            config=cfg,
        )


class MinMaxScalerPipeline(StatefulFeaturePipeline):
    """Min-Max scaler pipeline into a bounded target range [min, max]."""

    def __init__(
        self,
        *,
        feature_set_id: str = "minmax-scaled-features",
        name: str = "MinMax Scaler",
        version: str = "1.0.0",
        source_dataset_id: str = "raw-records",
        minmax_range: tuple[float, float] = (0.0, 1.0),
        config: PreprocessingConfig | None = None,
    ) -> None:
        cfg = config or PreprocessingConfig(scaler_type="minmax", minmax_range=minmax_range)
        super().__init__(
            feature_set_id=feature_set_id,
            name=name,
            version=version,
            source_dataset_id=source_dataset_id,
            config=cfg,
        )


class RobustScalerPipeline(StatefulFeaturePipeline):
    """Robust scaler pipeline using median and Interquartile Range (IQR)."""

    def __init__(
        self,
        *,
        feature_set_id: str = "robust-scaled-features",
        name: str = "Robust Scaler",
        version: str = "1.0.0",
        source_dataset_id: str = "raw-records",
        config: PreprocessingConfig | None = None,
    ) -> None:
        cfg = config or PreprocessingConfig(scaler_type="robust")
        super().__init__(
            feature_set_id=feature_set_id,
            name=name,
            version=version,
            source_dataset_id=source_dataset_id,
            config=cfg,
        )


def fit_fold_pipeline(
    pipeline: StatefulFeaturePipeline,
    fold: WalkForwardFold,
    dataset: Sequence[Any],
) -> StatefulFeaturePipeline:
    """Create an isolated pipeline instance and fit strictly on fold.train_indices."""
    cloned = pipeline.clone()
    train_records = [dataset[i] for i in fold.train_indices]
    cloned.fit(train_records, partition_type="train")
    return cloned


def transform_fold(
    fitted_pipeline: StatefulFeaturePipeline,
    fold: WalkForwardFold,
    dataset: Sequence[Any],
) -> tuple[FeatureSet, FeatureSet, FeatureSet | None]:
    """Transform train, validation, and optional test records using pre-fitted fold pipeline."""
    if not fitted_pipeline.is_fitted:
        raise UnfittedPipelineError("Pipeline passed to transform_fold must already be fitted")

    train_records = [dataset[i] for i in fold.train_indices]
    val_records = [dataset[i] for i in fold.val_indices]

    train_set = fitted_pipeline.transform(train_records)
    val_set = fitted_pipeline.transform(val_records)

    test_set: FeatureSet | None = None
    if fold.test_indices is not None and len(fold.test_indices) > 0:
        test_records = [dataset[i] for i in fold.test_indices]
        test_set = fitted_pipeline.transform(test_records)

    return train_set, val_set, test_set
