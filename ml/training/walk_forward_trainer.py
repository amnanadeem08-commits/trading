"""Leakage-safe walk-forward model training and cross-validation orchestrator."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from ml.evaluation.classification_evaluator import (
    ClassificationMetrics,
    FoldClassificationMetrics,
    WalkForwardModelEvaluation,
    compute_classification_metrics,
)
from ml.exceptions import (
    InsufficientSamplesError,
    InvalidLabelError,
    SingleClassDataError,
)
from ml.features.preprocessing_contracts import PreprocessingConfig
from ml.features.stateful_pipeline import (
    StandardScalerPipeline,
    StatefulFeaturePipeline,
)
from ml.models.tabular_baseline import (
    LogisticRegressionConfig,
    TabularLogisticRegression,
)
from ml.validation.contracts import SplitResult, TimeSample, WalkForwardConfig
from ml.validation.walk_forward import PurgedWalkForwardSplitter


def _extract_record(sample: Any) -> dict[str, Any]:
    """Convert TimeSample, Candle, or record mapping into a python dictionary."""
    if hasattr(sample, "to_record"):
        return dict(sample.to_record())
    if isinstance(sample, TimeSample):
        d = dict(sample.metadata)
        d["timestamp"] = sample.timestamp
        d["sample_id"] = sample.sample_id
        if sample.symbol_id:
            d["symbol_id"] = sample.symbol_id
            d["symbol"] = sample.symbol_id
        if sample.market_id:
            d["market_id"] = sample.market_id
        if sample.label_end_time is not None:
            d["label_end_time"] = sample.label_end_time
        return d
    if hasattr(sample, "model_dump"):
        return dict(sample.model_dump())
    if isinstance(sample, dict):
        return dict(sample)
    raise TypeError(f"Unsupported sample record type: {type(sample).__name__}")


class WalkForwardTrainer:
    """Orchestrates purged, leakage-safe walk-forward cross-validation for tabular ML models."""

    def __init__(
        self,
        *,
        split_config: WalkForwardConfig,
        preprocessing_config: PreprocessingConfig | None = None,
        model_config: LogisticRegressionConfig | None = None,
        pipeline_factory: Callable[..., StatefulFeaturePipeline] | None = None,
        model_factory: Callable[..., TabularLogisticRegression] | None = None,
        target_column: str = "target",
    ) -> None:
        self._split_config = split_config
        self._preprocessing_config = preprocessing_config or PreprocessingConfig(
            scaler_type="standard"
        )
        self._model_config = model_config or LogisticRegressionConfig()
        self._pipeline_factory = pipeline_factory or (
            lambda: StandardScalerPipeline(config=self._preprocessing_config)
        )
        self._model_factory = model_factory or (
            lambda: TabularLogisticRegression(config=self._model_config)
        )
        self._target_column = target_column

    def train_and_evaluate(
        self,
        data: Sequence[TimeSample | dict[str, Any] | Any],
        *,
        holdout_data: Sequence[TimeSample | dict[str, Any] | Any] | None = None,
    ) -> WalkForwardModelEvaluation:
        """Execute purged walk-forward cross-validation.

        Guarantees:
        1. For every fold, the feature pipeline is fitted ONLY on training indices.
        2. Validation data is transformed using the fitted training pipeline without leakage.
        3. Overlapping prediction horizons are purged per TASK-ML-001.
        4. Models are fitted exclusively on training data.
        5. Holdout data is completely isolated from all fold fitting operations.
        """
        if hasattr(data, "to_records") and hasattr(data, "unique_timestamps"):
            dict_records = data.to_records()
            from ml.validation.multi_symbol import MultiSymbolWalkForwardSplitter

            ms_splitter = MultiSymbolWalkForwardSplitter(self._split_config)
            split_result: SplitResult = ms_splitter.split(data)
        else:
            raw_records = [_extract_record(s) for s in data]
            if not raw_records:
                raise InsufficientSamplesError("Input dataset contains 0 records")

            symbols = {
                str(r.get("symbol_id") or r.get("symbol"))
                for r in raw_records
                if (r.get("symbol_id") or r.get("symbol"))
            }
            if len(symbols) > 1:
                from ml.validation.multi_symbol import (
                    MultiSymbolAligner,
                    MultiSymbolWalkForwardSplitter,
                )

                aligner = MultiSymbolAligner()
                aligned_ds = aligner.align(raw_records)
                dict_records = aligned_ds.to_records()
                ms_splitter = MultiSymbolWalkForwardSplitter(self._split_config)
                split_result = ms_splitter.split(aligned_ds)
            else:
                dict_records = raw_records
                splitter = PurgedWalkForwardSplitter(self._split_config)
                split_result = splitter.split(dict_records)

        fold_metrics_list: list[FoldClassificationMetrics] = []
        last_pipeline: StatefulFeaturePipeline | None = None
        last_model: TabularLogisticRegression | None = None

        cum_tp = 0
        cum_fp = 0
        cum_tn = 0
        cum_fn = 0

        # 2. Iterate each cross-validation fold
        for fold in split_result.folds:
            train_idx = list(fold.train_indices)
            val_idx = list(fold.val_indices)

            train_records = [dict_records[i] for i in train_idx]
            val_records = [dict_records[i] for i in val_idx]

            # Validate minimum sample count
            if len(train_records) < 2:
                msg = (
                    f"Fold {fold.fold_index}: insufficient training samples ({len(train_records)})"
                )
                raise InsufficientSamplesError(msg)
            if len(val_records) < 1:
                msg = (
                    f"Fold {fold.fold_index}: insufficient validation samples ({len(val_records)})"
                )
                raise InsufficientSamplesError(msg)

            # Validate target labels and check single-class data in training fold
            y_train_list: list[float] = []
            for idx, r in enumerate(train_records):
                if self._target_column not in r or r[self._target_column] is None:
                    msg = (
                        f"Fold {fold.fold_index}: record {idx} missing "
                        f"target '{self._target_column}'"
                    )
                    raise InvalidLabelError(msg)
                try:
                    target_train_val = float(r[self._target_column])
                except (ValueError, TypeError) as err:
                    msg = f"Fold {fold.fold_index}: invalid target value at record {idx}"
                    raise InvalidLabelError(msg) from err
                if not math.isfinite(target_train_val) or target_train_val not in (0.0, 1.0):
                    msg = (
                        f"Fold {fold.fold_index}: target '{target_train_val}' "
                        f"is not binary (0 or 1)"
                    )
                    raise InvalidLabelError(msg)
                y_train_list.append(target_train_val)

            y_train = np.array(y_train_list, dtype=np.float64)
            unique_train_classes = np.unique(y_train)
            if len(unique_train_classes) < 2:
                msg = (
                    f"Fold {fold.fold_index}: training partition contains only class "
                    f"{unique_train_classes.tolist()}. Binary classification requires 2 classes."
                )
                raise SingleClassDataError(msg)

            # Extract validation labels
            y_val_list: list[float] = []
            for idx, r in enumerate(val_records):
                if self._target_column not in r or r[self._target_column] is None:
                    msg = (
                        f"Fold {fold.fold_index}: val record {idx} missing "
                        f"target '{self._target_column}'"
                    )
                    raise InvalidLabelError(msg)
                try:
                    yv = float(r[self._target_column])
                except (ValueError, TypeError) as err:
                    msg = f"Fold {fold.fold_index}: invalid val target value at record {idx}"
                    raise InvalidLabelError(msg) from err
                if not math.isfinite(yv) or yv not in (0.0, 1.0):
                    msg = f"Fold {fold.fold_index}: val target '{yv}' is not binary"
                    raise InvalidLabelError(msg)
                y_val_list.append(yv)

            y_val_arr = np.array(y_val_list, dtype=np.float64)

            # 3. Fit preprocessing strictly on train records
            pipeline = self._pipeline_factory()
            pipeline.fit(train_records, partition_type="train")

            # 4. Transform train and val partitions using the fitted training pipeline
            train_fs = pipeline.transform(train_records)
            val_fs = pipeline.transform(val_records)

            feature_names = pipeline.state.feature_names

            # 5. Build feature matrices x_train and x_val
            x_train = np.array(
                [[float(rec[col]) for col in feature_names] for rec in train_fs.records],
                dtype=np.float64,
            )
            x_val = np.array(
                [[float(rec[col]) for col in feature_names] for rec in val_fs.records],
                dtype=np.float64,
            )

            # 6. Fit fresh model on this fold's scaled training data
            model = self._model_factory()
            model.fit(x_train, y_train, feature_names=feature_names)

            # 7. Predict on validation data
            val_probs = model.predict_proba(x_val)
            val_preds = model.predict_binary(x_val)

            # 8. Compute classification metrics
            cls_metrics = compute_classification_metrics(
                y_true=y_val_arr,
                y_pred=val_preds,
                y_prob=val_probs,
                train_majority_class=model.train_majority_class,
            )

            cum_tp += cls_metrics.true_positives
            cum_fp += cls_metrics.false_positives
            cum_tn += cls_metrics.true_negatives
            cum_fn += cls_metrics.false_negatives

            train_pos = int(np.sum(y_train == 1.0))
            val_pos = int(np.sum(y_val_arr == 1.0))

            weights_summary: dict[str, float] = {
                name: float(w) for name, w in zip(feature_names, model.weights, strict=False)
            }
            weights_summary["__intercept__"] = model.intercept

            fold_summary = FoldClassificationMetrics(
                fold_index=fold.fold_index,
                train_count=len(train_records),
                val_count=len(val_records),
                purged_count=len(fold.purged_indices),
                train_class_counts={"0": len(train_records) - train_pos, "1": train_pos},
                val_class_counts={"0": len(val_records) - val_pos, "1": val_pos},
                metrics=cls_metrics,
                preprocessing_fingerprint=pipeline.state.train_hash,
                feature_names=feature_names,
                weights_summary=weights_summary,
            )
            fold_metrics_list.append(fold_summary)
            last_pipeline = pipeline
            last_model = model

        # 9. Aggregate metrics across folds
        accuracies = [f.metrics.accuracy for f in fold_metrics_list]
        balanced_accs = [f.metrics.balanced_accuracy for f in fold_metrics_list]
        f1s = [f.metrics.f1_score for f in fold_metrics_list]
        precisions = [f.metrics.precision for f in fold_metrics_list]
        recalls = [f.metrics.recall for f in fold_metrics_list]
        maj_accs = [f.metrics.majority_baseline_accuracy for f in fold_metrics_list]

        mean_acc = float(np.mean(accuracies))
        std_acc = float(np.std(accuracies, ddof=0))
        mean_bal_acc = float(np.mean(balanced_accs))
        mean_f1 = float(np.mean(f1s))
        mean_prec = float(np.mean(precisions))
        mean_rec = float(np.mean(recalls))
        mean_maj_acc = float(np.mean(maj_accs))

        cum_cm = {
            "true_positives": cum_tp,
            "false_positives": cum_fp,
            "true_negatives": cum_tn,
            "false_negatives": cum_fn,
        }

        # 10. Optional Isolated Final Holdout Evaluation
        holdout_metrics: ClassificationMetrics | None = None
        if holdout_data and last_pipeline is not None and last_model is not None:
            holdout_records = [_extract_record(s) for s in holdout_data]
            y_holdout = np.array(
                [float(r[self._target_column]) for r in holdout_records], dtype=np.float64
            )
            holdout_fs = last_pipeline.transform(holdout_records)
            x_holdout = np.array(
                [
                    [float(rec[col]) for col in last_model.feature_names]
                    for rec in holdout_fs.records
                ],
                dtype=np.float64,
            )
            h_probs = last_model.predict_proba(x_holdout)
            h_preds = last_model.predict_binary(x_holdout)
            holdout_metrics = compute_classification_metrics(
                y_true=y_holdout,
                y_pred=h_preds,
                y_prob=h_probs,
                train_majority_class=last_model.train_majority_class,
            )

        model_ref = last_model.model_id() if last_model else "tabular-logistic-baseline"
        model_ver = last_model.version() if last_model else "1.0.0"

        return WalkForwardModelEvaluation(
            model_id=model_ref,
            model_version=model_ver,
            target_column=self._target_column,
            folds=tuple(fold_metrics_list),
            mean_accuracy=mean_acc,
            std_accuracy=std_acc,
            mean_balanced_accuracy=mean_bal_acc,
            mean_f1=mean_f1,
            mean_precision=mean_prec,
            mean_recall=mean_rec,
            mean_majority_baseline_accuracy=mean_maj_acc,
            cumulative_confusion_matrix=cum_cm,
            holdout_metrics=holdout_metrics,
            metadata={
                "folds_count": str(len(fold_metrics_list)),
                "total_samples": str(len(dict_records)),
            },
        )
