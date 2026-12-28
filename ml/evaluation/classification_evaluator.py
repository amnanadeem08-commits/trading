"""Classification evaluation metrics for tabular ML models."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from ml.exceptions import EvaluationError, InvalidLabelError


@dataclass(frozen=True)
class ClassificationMetrics:
    """Comprehensive classification metrics for binary directional models."""

    sample_count: int
    accuracy: float
    balanced_accuracy: float
    precision: float
    recall: float
    specificity: float
    f1_score: float
    true_positives: int
    false_positives: int
    true_negatives: int
    false_negatives: int
    majority_class: int
    majority_baseline_accuracy: float
    majority_baseline_f1: float
    brier_score: float
    log_loss: float

    def to_dict(self) -> dict[str, float]:
        """Convert scalar metric values to float dictionary."""
        return {
            "sample_count": float(self.sample_count),
            "accuracy": self.accuracy,
            "balanced_accuracy": self.balanced_accuracy,
            "precision": self.precision,
            "recall": self.recall,
            "specificity": self.specificity,
            "f1_score": self.f1_score,
            "true_positives": float(self.true_positives),
            "false_positives": float(self.false_positives),
            "true_negatives": float(self.true_negatives),
            "false_negatives": float(self.false_negatives),
            "majority_baseline_accuracy": self.majority_baseline_accuracy,
            "majority_baseline_f1": self.majority_baseline_f1,
            "brier_score": self.brier_score,
            "log_loss": self.log_loss,
        }


@dataclass(frozen=True)
class FoldClassificationMetrics:
    """Evaluation summary for a single walk-forward cross-validation fold."""

    fold_index: int
    train_count: int
    val_count: int
    purged_count: int
    train_class_counts: dict[str, int]
    val_class_counts: dict[str, int]
    metrics: ClassificationMetrics
    preprocessing_fingerprint: str
    feature_names: tuple[str, ...]
    weights_summary: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class WalkForwardModelEvaluation:
    """Aggregated evaluation across all walk-forward folds."""

    model_id: str
    model_version: str
    target_column: str
    folds: tuple[FoldClassificationMetrics, ...]
    mean_accuracy: float
    std_accuracy: float
    mean_balanced_accuracy: float
    mean_f1: float
    mean_precision: float
    mean_recall: float
    mean_majority_baseline_accuracy: float
    cumulative_confusion_matrix: dict[str, int]
    holdout_metrics: ClassificationMetrics | None = None
    metadata: dict[str, str] = field(default_factory=dict)


def compute_classification_metrics(
    y_true: Sequence[int | float | bool] | np.ndarray,
    y_pred: Sequence[int | float | bool] | np.ndarray,
    y_prob: Sequence[float] | np.ndarray | None = None,
    *,
    train_majority_class: int | None = None,
) -> ClassificationMetrics:
    """Compute exhaustive binary classification metrics against true labels.

    Args:
        y_true: Ground truth binary targets (0 or 1).
        y_pred: Predicted discrete binary targets (0 or 1).
        y_prob: Predicted continuous probabilities P(y=1), optional.
        train_majority_class: Majority class from the training set for baseline comparison.

    Raises:
        InvalidLabelError: If labels contain non-binary or non-finite values.
        EvaluationError: If sequence lengths do not match or sequences are empty.
    """
    yt = np.asarray(y_true, dtype=np.float64).flatten()
    yp = np.asarray(y_pred, dtype=np.float64).flatten()

    if len(yt) != len(yp):
        msg = f"Length mismatch: y_true ({len(yt)}) != y_pred ({len(yp)})"
        raise EvaluationError(msg)

    if len(yt) == 0:
        raise EvaluationError("Cannot compute classification metrics on 0 samples")

    # Validate binary labels
    for idx, v in enumerate(yt):
        if not math.isfinite(v) or v not in (0.0, 1.0):
            msg = f"Invalid true label '{v}' at index {idx}; expected 0 or 1"
            raise InvalidLabelError(msg)

    for idx, v in enumerate(yp):
        if not math.isfinite(v) or v not in (0.0, 1.0):
            msg = f"Invalid predicted label '{v}' at index {idx}; expected 0 or 1"
            raise InvalidLabelError(msg)

    yt_int = yt.astype(np.int64)
    yp_int = yp.astype(np.int64)

    # Probabilities
    if y_prob is not None:
        ypr = np.asarray(y_prob, dtype=np.float64).flatten()
        if len(ypr) != len(yt):
            msg = f"Length mismatch: y_prob ({len(ypr)}) != y_true ({len(yt)})"
            raise EvaluationError(msg)
        ypr = np.clip(ypr, 0.0, 1.0)
    else:
        ypr = yp.copy()

    # Confusion Matrix
    tp = int(np.sum((yt_int == 1) & (yp_int == 1)))
    fp = int(np.sum((yt_int == 0) & (yp_int == 1)))
    tn = int(np.sum((yt_int == 0) & (yp_int == 0)))
    fn = int(np.sum((yt_int == 1) & (yp_int == 0)))

    n = len(yt)
    accuracy = float((tp + tn) / n)

    # Sensitivity / Recall & Specificity
    pos_count = tp + fn
    neg_count = tn + fp
    recall = float(tp / pos_count) if pos_count > 0 else 0.0
    specificity = float(tn / neg_count) if neg_count > 0 else 0.0
    balanced_acc = 0.5 * (recall + specificity)

    # Precision & F1
    pred_pos = tp + fp
    precision = float(tp / pred_pos) if pred_pos > 0 else 0.0
    if precision + recall > 0.0:
        f1 = float(2.0 * (precision * recall) / (precision + recall))
    else:
        f1 = 0.0

    # Majority Baseline
    if train_majority_class is not None:
        maj_c = 1 if train_majority_class >= 1 else 0
    else:
        c1 = int(np.sum(yt_int == 1))
        c0 = n - c1
        maj_c = 1 if c1 >= c0 else 0

    maj_pred = np.full(n, maj_c, dtype=np.int64)
    maj_tp = int(np.sum((yt_int == 1) & (maj_pred == 1)))
    maj_tn = int(np.sum((yt_int == 0) & (maj_pred == 0)))
    maj_fp = int(np.sum((yt_int == 0) & (maj_pred == 1)))
    maj_fn = int(np.sum((yt_int == 1) & (maj_pred == 0)))
    maj_acc = float((maj_tp + maj_tn) / n)

    maj_prec = float(maj_tp / (maj_tp + maj_fp)) if (maj_tp + maj_fp) > 0 else 0.0
    maj_rec = float(maj_tp / (maj_tp + maj_fn)) if (maj_tp + maj_fn) > 0 else 0.0
    if maj_prec + maj_rec > 0.0:
        maj_f1 = float(2.0 * (maj_prec * maj_rec) / (maj_prec + maj_rec))
    else:
        maj_f1 = 0.0

    # Calibration & Probability Loss
    brier = float(np.mean((ypr - yt) ** 2))
    eps = 1e-15
    ypr_clipped = np.clip(ypr, eps, 1.0 - eps)
    log_loss = float(-np.mean(yt * np.log(ypr_clipped) + (1.0 - yt) * np.log(1.0 - ypr_clipped)))

    return ClassificationMetrics(
        sample_count=n,
        accuracy=accuracy,
        balanced_accuracy=balanced_acc,
        precision=precision,
        recall=recall,
        specificity=specificity,
        f1_score=f1,
        true_positives=tp,
        false_positives=fp,
        true_negatives=tn,
        false_negatives=fn,
        majority_class=maj_c,
        majority_baseline_accuracy=maj_acc,
        majority_baseline_f1=maj_f1,
        brier_score=brier,
        log_loss=log_loss,
    )
