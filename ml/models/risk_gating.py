"""TASK-ML-014: Volatility-Based Risk Gating Framework.

Classifies point-in-time volatility forecasts into market risk regimes:
- LOW_VOLATILITY: calm conditions (predicted volatility < 25th percentile)
- NORMAL_VOLATILITY: baseline regime (25th to 75th percentile)
- HIGH_VOLATILITY: elevated uncertainty (75th to 90th percentile)
- EXTREME_VOLATILITY: dangerous tail volatility (>= 90th percentile)

Thresholds are fitted strictly on training data and frozen before out-of-sample evaluation.
Strictly research-only; zero trading execution or live broker integration.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from ml.exceptions import (
    FeatureDimensionMismatchError,
    InsufficientSamplesError,
    ModelNotFittedError,
)


class RiskCategory(StrEnum):
    """Discrete market volatility risk regime categories."""

    LOW_VOLATILITY = "LOW_VOLATILITY"
    NORMAL_VOLATILITY = "NORMAL_VOLATILITY"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    EXTREME_VOLATILITY = "EXTREME_VOLATILITY"


@dataclass(frozen=True)
class RiskGateThresholds:
    """Frozen training-fitted volatility risk thresholds."""

    q_low: float  # 25th percentile
    q_high: float  # 75th percentile
    q_extreme: float  # 90th percentile


@dataclass(frozen=True)
class RiskGateEvaluationResult:
    """Out-of-sample performance metrics for volatility risk classification."""

    confusion_matrix: list[list[int]]  # 4x4 matrix [true_cat][pred_cat]
    category_labels: list[str]
    occupancy_pct: dict[str, float]
    # Elevated risk (HIGH or EXTREME) metrics
    elevated_precision: float
    elevated_recall: float
    elevated_fpr: float
    elevated_fnr: float
    # Extreme risk only metrics
    extreme_precision: float
    extreme_recall: float
    extreme_fpr: float
    extreme_fnr: float
    # Transition detection delay in bars
    mean_detection_delay_bars: float


class VolatilityRiskGate:
    """Point-in-time volatility risk gate classifier."""

    def __init__(
        self,
        low_percentile: float = 25.0,
        high_percentile: float = 75.0,
        extreme_percentile: float = 90.0,
    ) -> None:
        if not (0.0 < low_percentile < high_percentile < extreme_percentile < 100.0):
            raise ValueError(
                f"Percentiles must satisfy 0 < low < high < extreme < 100, got: "
                f"{low_percentile}, {high_percentile}, {extreme_percentile}"
            )
        self.low_percentile = low_percentile
        self.high_percentile = high_percentile
        self.extreme_percentile = extreme_percentile

        self.thresholds_: RiskGateThresholds | None = None
        self.is_fitted_: bool = False

    def fit(self, y_train: np.ndarray) -> VolatilityRiskGate:
        """Derive risk classification thresholds strictly from training volatility observations."""
        if len(y_train) < 20:
            raise InsufficientSamplesError(
                f"Need at least 20 samples to fit risk gate thresholds, got {len(y_train)}"
            )

        q_low = float(np.percentile(y_train, self.low_percentile))
        q_high = float(np.percentile(y_train, self.high_percentile))
        q_extreme = float(np.percentile(y_train, self.extreme_percentile))

        self.thresholds_ = RiskGateThresholds(
            q_low=q_low,
            q_high=q_high,
            q_extreme=q_extreme,
        )
        self.is_fitted_ = True
        return self

    def classify_point(self, vol_value: float) -> RiskCategory:
        """Assign risk category to a single point volatility forecast using frozen thresholds."""
        if not self.is_fitted_ or self.thresholds_ is None:
            raise ModelNotFittedError("VolatilityRiskGate is not fitted.")

        if vol_value < self.thresholds_.q_low:
            return RiskCategory.LOW_VOLATILITY
        if vol_value < self.thresholds_.q_high:
            return RiskCategory.NORMAL_VOLATILITY
        if vol_value < self.thresholds_.q_extreme:
            return RiskCategory.HIGH_VOLATILITY
        return RiskCategory.EXTREME_VOLATILITY

    def classify(self, vol_array: np.ndarray) -> list[RiskCategory]:
        """Classify an array of volatility forecasts into risk categories."""
        if not self.is_fitted_ or self.thresholds_ is None:
            raise ModelNotFittedError("VolatilityRiskGate is not fitted.")

        return [self.classify_point(float(v)) for v in vol_array]

    def evaluate(
        self,
        y_true: np.ndarray,
        y_pred: np.ndarray,
    ) -> RiskGateEvaluationResult:
        """Evaluate out-of-sample risk classification accuracy against actual future volatility."""
        if not self.is_fitted_ or self.thresholds_ is None:
            raise ModelNotFittedError("VolatilityRiskGate is not fitted.")

        if len(y_true) != len(y_pred):
            raise FeatureDimensionMismatchError(
                f"Length mismatch between true ({len(y_true)}) and predicted ({len(y_pred)})"
            )

        n = len(y_true)
        if n == 0:
            raise InsufficientSamplesError("Cannot evaluate on empty arrays.")

        cats = [
            RiskCategory.LOW_VOLATILITY,
            RiskCategory.NORMAL_VOLATILITY,
            RiskCategory.HIGH_VOLATILITY,
            RiskCategory.EXTREME_VOLATILITY,
        ]
        cat_to_idx = {c: i for i, c in enumerate(cats)}
        cat_labels = [c.value for c in cats]

        pred_cats = self.classify(y_pred)
        true_cats = self.classify(y_true)

        # 4x4 Confusion Matrix: cm[true_idx][pred_idx]
        cm = [[0 for _ in range(4)] for _ in range(4)]
        for t_c, p_c in zip(true_cats, pred_cats, strict=True):
            cm[cat_to_idx[t_c]][cat_to_idx[p_c]] += 1

        # Occupancy
        occupancy = {c.value: float(pred_cats.count(c)) / float(n) * 100.0 for c in cats}

        # Elevated risk (HIGH or EXTREME) binary evaluation
        elevated_set = {RiskCategory.HIGH_VOLATILITY, RiskCategory.EXTREME_VOLATILITY}
        is_elevated_true = np.array([c in elevated_set for c in true_cats])
        is_elevated_pred = np.array([c in elevated_set for c in pred_cats])

        tp_elev = int(np.sum(is_elevated_true & is_elevated_pred))
        fp_elev = int(np.sum((~is_elevated_true) & is_elevated_pred))
        fn_elev = int(np.sum(is_elevated_true & (~is_elevated_pred)))
        tn_elev = int(np.sum((~is_elevated_true) & (~is_elevated_pred)))

        elev_prec = float(tp_elev / (tp_elev + fp_elev)) if (tp_elev + fp_elev) > 0 else 0.0
        elev_rec = float(tp_elev / (tp_elev + fn_elev)) if (tp_elev + fn_elev) > 0 else 0.0
        elev_fpr = float(fp_elev / (fp_elev + tn_elev)) if (fp_elev + tn_elev) > 0 else 0.0
        elev_fnr = float(fn_elev / (fn_elev + tp_elev)) if (fn_elev + tp_elev) > 0 else 0.0

        # Extreme risk only binary evaluation
        is_extreme_true = np.array([c == RiskCategory.EXTREME_VOLATILITY for c in true_cats])
        is_extreme_pred = np.array([c == RiskCategory.EXTREME_VOLATILITY for c in pred_cats])

        tp_ext = int(np.sum(is_extreme_true & is_extreme_pred))
        fp_ext = int(np.sum((~is_extreme_true) & is_extreme_pred))
        fn_ext = int(np.sum(is_extreme_true & (~is_extreme_pred)))
        tn_ext = int(np.sum((~is_extreme_true) & (~is_extreme_pred)))

        ext_prec = float(tp_ext / (tp_ext + fp_ext)) if (tp_ext + fp_ext) > 0 else 0.0
        ext_rec = float(tp_ext / (tp_ext + fn_ext)) if (tp_ext + fn_ext) > 0 else 0.0
        ext_fpr = float(fp_ext / (fp_ext + tn_ext)) if (fp_ext + tn_ext) > 0 else 0.0
        ext_fnr = float(fn_ext / (fn_ext + tp_ext)) if (fn_ext + tp_ext) > 0 else 0.0

        # Measure detection delay during transitions into elevated volatility
        delays: list[int] = []
        in_transition = False
        t_start = 0

        for t in range(n):
            if is_elevated_true[t] and not in_transition:
                in_transition = True
                t_start = t
                # Search forward for first prediction of elevated
                detected = False
                for search_idx in range(t_start, min(n, t_start + 24)):
                    if is_elevated_pred[search_idx]:
                        delays.append(search_idx - t_start)
                        detected = True
                        break
                if not detected:
                    delays.append(24)  # Capped penalty
            elif not is_elevated_true[t]:
                in_transition = False

        mean_delay = float(np.mean(delays)) if delays else 0.0

        return RiskGateEvaluationResult(
            confusion_matrix=cm,
            category_labels=cat_labels,
            occupancy_pct=occupancy,
            elevated_precision=elev_prec,
            elevated_recall=elev_rec,
            elevated_fpr=elev_fpr,
            elevated_fnr=elev_fnr,
            extreme_precision=ext_prec,
            extreme_recall=ext_rec,
            extreme_fpr=ext_fpr,
            extreme_fnr=ext_fnr,
            mean_detection_delay_bars=mean_delay,
        )
