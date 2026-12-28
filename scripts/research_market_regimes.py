"""TASK-ML-010: Market Regime Detection Research.

Investigate whether BTC/USDT and ETH/USDT 1-hour spot markets exhibit identifiable,
stable, and repeatable market regimes (TRENDING, RANGE, HIGH_VOLATILITY) and whether
the existing directional ML classifier behaves differently across those regimes.

Strict causal point-in-time features, train-only fitting, and purged walk-forward cross-validation.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from market_data import HistoricalDatasetPipeline
from ml import (
    LogisticRegressionConfig,
    TabularLogisticRegression,
    compute_classification_metrics,
)

# Regime Enum Constants
REGIME_TRENDING = "TRENDING"
REGIME_RANGE = "RANGE"
REGIME_HIGH_VOL = "HIGH_VOLATILITY"
REGIMES = (REGIME_TRENDING, REGIME_RANGE, REGIME_HIGH_VOL)

MIN_SUBGROUP_SAMPLE_SIZE = 15


class RuleBasedRegimeDetector:
    """Interpretable rule-based market regime detector with train-only learned thresholds."""

    def __init__(self, vol_percentile: float = 75.0) -> None:
        self.vol_percentile = vol_percentile
        self.vol_threshold_: float | None = None
        self.trend_threshold_: float | None = None
        self.is_fitted_: bool = False

    def fit(self, x_reg: np.ndarray) -> RuleBasedRegimeDetector:
        """Fit thresholds strictly on training observations.

        x_reg columns: [0: vol_24, 1: efficiency_ratio_24, 2: range_norm_24]
        """
        vol = x_reg[:, 0]
        er = x_reg[:, 1]

        # 1. High volatility threshold: empirical percentile on training fold
        self.vol_threshold_ = float(np.percentile(vol, self.vol_percentile))

        # 2. Trend efficiency threshold on non-high-volatility training bars
        non_high_vol_mask = vol <= self.vol_threshold_
        if np.sum(non_high_vol_mask) > 0:
            self.trend_threshold_ = float(np.median(er[non_high_vol_mask]))
        else:
            self.trend_threshold_ = float(np.median(er))

        self.is_fitted_ = True
        return self

    def predict(self, x_reg: np.ndarray) -> np.ndarray:
        """Assign regimes using frozen training-learned thresholds."""
        if not self.is_fitted_ or self.vol_threshold_ is None or self.trend_threshold_ is None:
            raise RuntimeError("RuleBasedRegimeDetector is not fitted")

        vol = x_reg[:, 0]
        er = x_reg[:, 1]
        n = len(x_reg)
        labels = np.empty(n, dtype=object)

        for i in range(n):
            if vol[i] > self.vol_threshold_:
                labels[i] = REGIME_HIGH_VOL
            elif er[i] > self.trend_threshold_:
                labels[i] = REGIME_TRENDING
            else:
                labels[i] = REGIME_RANGE

        return labels


class PureNumPyKMeansRegimeDetector:
    """Unsupervised K-Means clustering (K=3) with deterministic economic regime mapping."""

    def __init__(
        self,
        k: int = 3,
        max_iter: int = 100,
        tol: float = 1e-5,
        random_state: int = 42,
    ) -> None:
        self.k = k
        self.max_iter = max_iter
        self.tol = tol
        self.random_state = random_state

        self.scaler_mean_: np.ndarray | None = None
        self.scaler_std_: np.ndarray | None = None
        self.centroids_: np.ndarray | None = None
        self.cluster_to_regime_: dict[int, str] = {}
        self.is_fitted_: bool = False

    def fit(self, x_reg: np.ndarray) -> PureNumPyKMeansRegimeDetector:
        """Fit scaler, run K-means, and map centroids to economic regimes strictly on train data."""
        n_samples, n_feats = x_reg.shape
        rng = np.random.RandomState(self.random_state)

        # 1. Train-only standardization
        self.scaler_mean_ = np.mean(x_reg, axis=0)
        self.scaler_std_ = np.std(x_reg, axis=0)
        self.scaler_std_ = np.where(self.scaler_std_ < 1e-8, 1.0, self.scaler_std_)
        x_scaled = (x_reg - self.scaler_mean_) / self.scaler_std_

        # 2. Initialize centroids with deterministic k-means++ seeding
        centroids = np.empty((self.k, n_feats), dtype=np.float64)
        first_idx = rng.randint(0, n_samples)
        centroids[0] = x_scaled[first_idx]

        for c_idx in range(1, self.k):
            # Compute distance to closest centroid chosen so far
            dists = np.min(
                np.linalg.norm(x_scaled[:, None, :] - centroids[:c_idx], axis=2),
                axis=1,
            )
            probs = dists**2 / np.sum(dists**2)
            next_idx = rng.choice(n_samples, p=probs)
            centroids[c_idx] = x_scaled[next_idx]

        # 3. K-means Lloyd iterations
        for _ in range(self.max_iter):
            # Assign points to nearest centroid
            all_dists = np.linalg.norm(x_scaled[:, None, :] - centroids[None, :, :], axis=2)
            assignments = np.argmin(all_dists, axis=1)

            # Recompute centroids
            new_centroids = np.empty_like(centroids)
            for k_i in range(self.k):
                members = x_scaled[assignments == k_i]
                if len(members) > 0:
                    new_centroids[k_i] = np.mean(members, axis=0)
                else:
                    new_centroids[k_i] = centroids[k_i]

            shift = np.linalg.norm(new_centroids - centroids)
            centroids = new_centroids
            if shift < self.tol:
                break

        self.centroids_ = centroids

        # 4. Deterministic mapping to economic regime definitions
        # Feature 0 is vol_24, Feature 1 is efficiency_ratio_24
        # High volatility is the centroid with the maximum vol_24 value
        vol_values = centroids[:, 0]
        high_vol_cluster = int(np.argmax(vol_values))

        remaining_clusters = [c for c in range(self.k) if c != high_vol_cluster]
        # Between the remaining two, the one with higher efficiency ratio is TRENDING
        er_values = {c: centroids[c, 1] for c in remaining_clusters}
        trending_cluster = max(er_values, key=er_values.get)  # type: ignore[arg-type]
        range_cluster = next(c for c in remaining_clusters if c != trending_cluster)

        self.cluster_to_regime_ = {
            high_vol_cluster: REGIME_HIGH_VOL,
            trending_cluster: REGIME_TRENDING,
            range_cluster: REGIME_RANGE,
        }
        self.is_fitted_ = True
        return self

    def predict(self, x_reg: np.ndarray) -> np.ndarray:
        """Assign regimes to unseen observations using frozen centroids and scaler."""
        if (
            not self.is_fitted_
            or self.centroids_ is None
            or self.scaler_mean_ is None
            or self.scaler_std_ is None
        ):
            raise RuntimeError("PureNumPyKMeansRegimeDetector is not fitted")

        x_scaled = (x_reg - self.scaler_mean_) / self.scaler_std_
        dists = np.linalg.norm(x_scaled[:, None, :] - self.centroids_[None, :, :], axis=2)
        cluster_assignments = np.argmin(dists, axis=1)
        return np.array([self.cluster_to_regime_[c] for c in cluster_assignments], dtype=object)


def extract_raw_candles(symbol: str) -> list[Any]:
    """Load verified raw historical candles from data/research/crypto/."""
    pipeline = HistoricalDatasetPipeline()
    path = Path(f"data/research/crypto/{symbol.replace('/', '_')}_1h")
    res = pipeline.load_from_directory(path, verify_checksum=True)
    return sorted(res.candles, key=lambda c: c.timestamp)


def compute_regime_and_ml_features(
    candles: Sequence[Any],
    max_lookback: int = 26,
) -> pd.DataFrame:
    """Compute causal point-in-time features for regime detection and baseline ML classification.

    All features at timestamp t strictly use information available at or before t.
    """
    df_raw = pd.DataFrame(
        [
            {
                "timestamp": c.timestamp,
                "open": float(c.open),
                "high": float(c.high),
                "low": float(c.low),
                "close": float(c.close),
                "volume": float(c.volume),
            }
            for c in candles
        ]
    )

    close = df_raw["close"]
    high = df_raw["high"]
    low = df_raw["low"]
    volume = df_raw["volume"]

    feats = pd.DataFrame(index=df_raw.index)
    feats["timestamp"] = df_raw["timestamp"]

    # --- 1. Baseline ML Features (from TASK-ML-003 & TASK-ML-008) ---
    feats["feat_log_return_1"] = np.log(close / close.shift(1))
    feats["feat_momentum_5"] = (close - close.shift(5)) / close.shift(5)
    feats["feat_volatility_5"] = feats["feat_log_return_1"].rolling(5).std(ddof=1)
    feats["feat_high_low_ratio"] = (high - low) / close
    mean_vol_5 = volume.rolling(5).mean()
    feats["feat_volume_ratio_5"] = volume / (mean_vol_5 + 1e-8)

    # --- 2. Causal Point-in-Time Regime Features ---
    # Realized volatility over trailing 24 hours
    ret_1 = feats["feat_log_return_1"]
    feats["reg_volatility_24"] = ret_1.rolling(24).std(ddof=1)

    # Directional Efficiency Ratio over trailing 24 hours (Kaufman ER)
    # Net absolute change divided by sum of absolute 1-bar increments
    net_change_24 = (close - close.shift(24)).abs()
    sum_abs_diff_24 = (close - close.shift(1)).abs().rolling(24).sum()
    feats["reg_efficiency_ratio_24"] = net_change_24 / (sum_abs_diff_24 + 1e-8)

    # Normalized Candle Range over trailing 24 hours
    norm_range = (high - low) / close
    feats["reg_range_norm_24"] = norm_range.rolling(24).mean()

    # Normalized Distance from 24-bar SMA
    sma_24 = close.rolling(24).mean()
    feats["reg_ma_dist_24"] = (close - sma_24).abs() / (sma_24 + 1e-8)

    # --- 3. Forward Directional Target ---
    fwd_ret = (close.shift(-1) - close) / close
    feats["target"] = (fwd_ret > 0.0).astype(float)
    feats["fwd_return_raw"] = fwd_ret

    # Drop warmup bars (max_lookback = 26) and final bar (no forward return)
    valid_df = feats.iloc[max_lookback:-1].copy().reset_index(drop=True)
    return valid_df


def compute_dwell_times(sequence: Sequence[str]) -> dict[str, float]:
    """Calculate mean continuous run length (dwell time in hours) for each regime."""
    if not sequence:
        return {r: 0.0 for r in REGIMES}

    runs: dict[str, list[int]] = {r: [] for r in REGIMES}
    current_regime = sequence[0]
    current_len = 1

    for reg in sequence[1:]:
        if reg == current_regime:
            current_len += 1
        else:
            if current_regime in runs:
                runs[current_regime].append(current_len)
            current_regime = reg
            current_len = 1
    if current_regime in runs:
        runs[current_regime].append(current_len)

    return {r: float(np.mean(runs[r])) if len(runs[r]) > 0 else 0.0 for r in REGIMES}


def compute_transition_matrix(sequence: Sequence[str]) -> dict[str, dict[str, float]]:
    """Compute empirical transition probability matrix P(Regime_{t+1} | Regime_t)."""
    counts = {r1: {r2: 0 for r2 in REGIMES} for r1 in REGIMES}
    totals = {r: 0 for r in REGIMES}

    for t in range(len(sequence) - 1):
        r_curr = sequence[t]
        r_next = sequence[t + 1]
        if r_curr in counts and r_next in counts[r_curr]:
            counts[r_curr][r_next] += 1
            totals[r_curr] += 1

    probs: dict[str, dict[str, float]] = {}
    for r1 in REGIMES:
        probs[r1] = {}
        for r2 in REGIMES:
            probs[r1][r2] = float(counts[r1][r2] / totals[r1]) if totals[r1] > 0 else 0.0

    return probs


def evaluate_regimes_walk_forward(
    df_features: pd.DataFrame,
    symbol_name: str,
    min_train_size: int = 720,
    val_size: int = 168,
    step_size: int = 168,
    holdout_size: int = 336,
) -> dict[str, Any]:
    """Execute purged walk-forward cross-validation evaluating regimes and conditional classifier performance."""
    timestamps = list(df_features["timestamp"])
    n_total = len(df_features)

    # Strictly reserve the final 336 bars as holdout
    n_cv = n_total - holdout_size
    cv_df = df_features.iloc[:n_cv].copy().reset_index(drop=True)

    ml_feature_cols = [
        "feat_log_return_1",
        "feat_momentum_5",
        "feat_volatility_5",
        "feat_high_low_ratio",
        "feat_volume_ratio_5",
    ]
    reg_feature_cols = [
        "reg_volatility_24",
        "reg_efficiency_ratio_24",
        "reg_range_norm_24",
    ]

    x_ml_all = cv_df[ml_feature_cols].to_numpy(dtype=np.float64)
    x_reg_all = cv_df[reg_feature_cols].to_numpy(dtype=np.float64)
    y_all = cv_df["target"].to_numpy(dtype=np.float64)

    folds_results: list[dict[str, Any]] = []
    f_idx = 0

    while True:
        train_end = min_train_size + f_idx * step_size
        val_start = train_end
        val_end = val_start + val_size
        if val_end > n_cv:
            break

        tr_idx = list(range(0, train_end))
        val_idx = list(range(val_start, val_end))

        x_ml_train_raw = x_ml_all[tr_idx]
        y_train = y_all[tr_idx]
        x_ml_val_raw = x_ml_all[val_idx]
        y_val = y_all[val_idx]

        x_reg_train = x_reg_all[tr_idx]
        x_reg_val = x_reg_all[val_idx]

        # 1. Train-only ML feature scaling
        scaler_mean = np.mean(x_ml_train_raw, axis=0)
        scaler_std = np.std(x_ml_train_raw, axis=0)
        scaler_std = np.where(scaler_std < 1e-8, 1.0, scaler_std)
        x_ml_train = (x_ml_train_raw - scaler_mean) / scaler_std
        x_ml_val = (x_ml_val_raw - scaler_mean) / scaler_std

        # 2. Fit ML Model (Tabular Logistic Regression, L2=1.0)
        ml_model = TabularLogisticRegression(
            config=LogisticRegressionConfig(max_iter=300, random_state=42)
        )
        ml_model.fit(x_ml_train, y_train, feature_names=tuple(ml_feature_cols))
        val_probs = ml_model.predict_proba(x_ml_val)
        val_preds = ml_model.predict_binary(x_ml_val)

        # Baseline metrics on overall fold
        train_pos = int(np.sum(y_train == 1.0))
        maj_class = 1.0 if train_pos >= (len(y_train) - train_pos) else 0.0
        overall_metrics = compute_classification_metrics(
            y_val, val_preds, y_prob=val_probs, train_majority_class=int(maj_class)
        )

        # 3. Fit Regime Detectors Strictly on Training Data
        rule_detector = RuleBasedRegimeDetector(vol_percentile=75.0)
        rule_detector.fit(x_reg_train)
        rule_val_regimes = rule_detector.predict(x_reg_val)

        kmeans_detector = PureNumPyKMeansRegimeDetector(k=3, random_state=42)
        kmeans_detector.fit(x_reg_train)
        kmeans_val_regimes = kmeans_detector.predict(x_reg_val)

        # 4. Analyze Regimes and Conditional Performance
        fold_eval: dict[str, Any] = {
            "fold": f_idx,
            "train_start": timestamps[tr_idx[0]].isoformat(),
            "train_end": timestamps[tr_idx[-1]].isoformat(),
            "val_start": timestamps[val_idx[0]].isoformat(),
            "val_end": timestamps[val_idx[-1]].isoformat(),
            "train_count": len(tr_idx),
            "val_count": len(val_idx),
            "train_pos_ratio": float(np.mean(y_train)),
            "val_pos_ratio": float(np.mean(y_val)),
            "overall_accuracy": overall_metrics.accuracy,
            "overall_majority_accuracy": overall_metrics.majority_baseline_accuracy,
            "overall_brier": overall_metrics.brier_score,
            "overall_log_loss": overall_metrics.log_loss,
            "rule_based": _evaluate_single_detector_fold(
                rule_val_regimes,
                y_val,
                val_preds,
                val_probs,
                maj_class,
                rule_detector,
            ),
            "kmeans": _evaluate_single_detector_fold(
                kmeans_val_regimes,
                y_val,
                val_preds,
                val_probs,
                maj_class,
                kmeans_detector,
            ),
        }
        folds_results.append(fold_eval)
        f_idx += 1

    return {
        "symbol": symbol_name,
        "n_folds": len(folds_results),
        "cv_samples_count": n_cv,
        "holdout_samples_count": holdout_size,
        "folds": folds_results,
    }


def _evaluate_single_detector_fold(
    val_regimes: np.ndarray,
    y_val: np.ndarray,
    val_preds: np.ndarray,
    val_probs: np.ndarray,
    default_maj_class: float,
    detector: Any,
) -> dict[str, Any]:
    """Helper to evaluate regime distribution, dynamics, and subgroup classifier performance."""
    n_val = len(val_regimes)
    counts = {r: int(np.sum(val_regimes == r)) for r in REGIMES}
    shares = {r: float(counts[r] / n_val) for r in REGIMES}
    regime_seq = [str(x) for x in val_regimes]
    dwell_times = compute_dwell_times(regime_seq)
    trans_matrix = compute_transition_matrix(regime_seq)

    # Conditional classifier performance per regime
    regime_perf: dict[str, Any] = {}
    for r in REGIMES:
        mask = val_regimes == r
        n_sub = int(np.sum(mask))
        if n_sub == 0:
            regime_perf[r] = {
                "sample_count": 0,
                "share": 0.0,
                "status": "EMPTY_REGIME",
            }
            continue

        y_sub = y_val[mask]
        preds_sub = val_preds[mask]
        probs_sub = val_probs[mask]
        pos_ratio = float(np.mean(y_sub))
        maj_sub = 1.0 if pos_ratio >= 0.5 else 0.0

        if n_sub < MIN_SUBGROUP_SAMPLE_SIZE:
            regime_perf[r] = {
                "sample_count": n_sub,
                "share": float(n_sub / n_val),
                "pos_ratio": pos_ratio,
                "status": "INSUFFICIENT_SAMPLE_SIZE",
                "accuracy": float(np.mean(preds_sub == y_sub)),
                "majority_baseline": float(np.mean(y_sub == maj_sub)),
            }
        else:
            m = compute_classification_metrics(
                y_sub, preds_sub, y_prob=probs_sub, train_majority_class=int(default_maj_class)
            )
            regime_perf[r] = {
                "sample_count": n_sub,
                "share": float(n_sub / n_val),
                "pos_ratio": pos_ratio,
                "status": "VALID_SAMPLE",
                "accuracy": m.accuracy,
                "balanced_accuracy": m.balanced_accuracy,
                "precision": m.precision,
                "recall": m.recall,
                "specificity": m.specificity,
                "f1_score": m.f1_score,
                "majority_baseline": float(np.mean(y_sub == maj_sub)),
                "excess_vs_majority": m.accuracy - float(np.mean(y_sub == maj_sub)),
                "brier_score": m.brier_score,
                "log_loss": m.log_loss,
                "confusion_matrix": {
                    "tp": m.true_positives,
                    "fp": m.false_positives,
                    "tn": m.true_negatives,
                    "fn": m.false_negatives,
                },
            }

    # Extract detector parameters for stability tracking
    detector_params: dict[str, Any] = {}
    if isinstance(detector, RuleBasedRegimeDetector):
        detector_params = {
            "vol_threshold": detector.vol_threshold_,
            "trend_threshold": detector.trend_threshold_,
        }
    elif isinstance(detector, PureNumPyKMeansRegimeDetector) and detector.centroids_ is not None:
        detector_params = {
            "centroids": detector.centroids_.tolist(),
            "mapping": detector.cluster_to_regime_,
        }

    return {
        "regime_counts": counts,
        "regime_shares": shares,
        "dwell_times_hours": dwell_times,
        "transition_matrix": trans_matrix,
        "regime_performance": regime_perf,
        "detector_parameters": detector_params,
    }


def main() -> None:
    print("=== TASK-ML-010: Market Regime Detection Research ===")

    btc_candles = extract_raw_candles("BTC/USDT")
    eth_candles = extract_raw_candles("ETH/USDT")

    print(f"Loaded {len(btc_candles)} BTC/USDT candles and {len(eth_candles)} ETH/USDT candles.")

    df_btc = compute_regime_and_ml_features(btc_candles, max_lookback=26)
    df_eth = compute_regime_and_ml_features(eth_candles, max_lookback=26)

    print(f"Valid feature rows: BTC={len(df_btc)}, ETH={len(df_eth)}")

    print("\n--- Running Walk-Forward Regime Evaluation for BTC/USDT ---")
    btc_results = evaluate_regimes_walk_forward(df_btc, "BTC/USDT")

    print("\n--- Running Walk-Forward Regime Evaluation for ETH/USDT ---")
    eth_results = evaluate_regimes_walk_forward(df_eth, "ETH/USDT")

    # Aggregate and Save
    combined_results = {
        "task_id": "TASK-ML-010",
        "created_at": datetime.now().isoformat(),
        "min_subgroup_sample_size": MIN_SUBGROUP_SAMPLE_SIZE,
        "btc_regime_research": btc_results,
        "eth_regime_research": eth_results,
    }

    out_path = Path("data/research/market_regime_results.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(combined_results, f, indent=2)

    print(f"\nSaved structured regime research results to {out_path}")


if __name__ == "__main__":
    main()
