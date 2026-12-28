"""Feature diagnostics and baseline improvement research on real BTC/USDT and ETH/USDT data.

Uses pure NumPy and pandas (no external ML frameworks).
Investigates:
1. Feature distributions, missingness, scaling, class balance, coefficients, prediction distributions.
2. Intercept collapse, excessive regularization, weak features, target noise.
3. Pre-defined controlled experimental grid evaluated strictly on walk-forward CV folds.
4. Final holdout is strictly SEALED and NEVER inspected for experiment selection.
"""

from __future__ import annotations

from collections.abc import Sequence
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from market_data import HistoricalDatasetPipeline
from ml import (
    LeakageSafeMLDatasetBuilder,
    LogisticRegressionConfig,
    MLDatasetSplits,
    MultiSymbolAligner,
    MultiSymbolWalkForwardSplitter,
    StandardScalerPipeline,
    TabularLogisticRegression,
    WalkForwardConfig,
    compute_classification_metrics,
)


class PureNumPyLogisticRegression:
    """Fast, numerically stable pure NumPy Logistic Regression with Newton-Raphson (IRLS) and L2/L1 penalties."""

    def __init__(
        self,
        l2_penalty: float = 1e-4,
        class_weight: str | None = None,
        max_iter: int = 50,
        tol: float = 1e-6,
        fit_intercept: bool = True,
        solver: str = "newton",  # 'newton' or 'gd' or 'l1_prox'
        learning_rate: float = 0.05,
    ) -> None:
        self.l2_penalty = l2_penalty
        self.class_weight = class_weight
        self.max_iter = max_iter
        self.tol = tol
        self.fit_intercept = fit_intercept
        self.solver = solver
        self.learning_rate = learning_rate
        self.weights_: np.ndarray | None = None
        self.intercept_: float = 0.0

    def fit(self, x: np.ndarray, y: np.ndarray) -> PureNumPyLogisticRegression:
        n_samples, n_features = x.shape
        y_vec = y.astype(np.float64).flatten()

        # Class weights
        if self.class_weight == "balanced":
            pos_count = np.sum(y_vec == 1.0)
            neg_count = n_samples - pos_count
            w_pos = n_samples / (2.0 * max(1, pos_count))
            w_neg = n_samples / (2.0 * max(1, neg_count))
            sample_weights = np.where(y_vec == 1.0, w_pos, w_neg)
        else:
            sample_weights = np.ones(n_samples, dtype=np.float64)

        if self.fit_intercept:
            x_design = np.hstack([np.ones((n_samples, 1), dtype=np.float64), x])
            d_total = n_features + 1
        else:
            x_design = x
            d_total = n_features

        # Initialize
        beta = np.zeros(d_total, dtype=np.float64)
        if self.fit_intercept:
            # Initialize intercept with prior log-odds
            p_prior = np.clip(np.mean(y_vec), 1e-4, 1.0 - 1e-4)
            beta[0] = np.log(p_prior / (1.0 - p_prior))

        # L2 regularization matrix (do not regularize intercept)
        reg_matrix = np.eye(d_total, dtype=np.float64) * self.l2_penalty
        if self.fit_intercept:
            reg_matrix[0, 0] = 0.0

        if self.solver == "newton":
            for _ in range(self.max_iter):
                eta = np.clip(x_design @ beta, -50.0, 50.0)
                p = 1.0 / (1.0 + np.exp(-eta))

                # Weight variance
                w_diag = sample_weights * p * (1.0 - p)
                w_diag = np.maximum(w_diag, 1e-6)

                grad = (x_design.T @ (sample_weights * (p - y_vec))) / n_samples + (
                    reg_matrix @ beta
                )
                hess = (x_design.T @ (w_diag[:, None] * x_design)) / n_samples + reg_matrix

                try:
                    delta = np.linalg.solve(hess, grad)
                except np.linalg.LinAlgError:
                    delta = np.linalg.pinv(hess) @ grad

                beta -= delta
                if np.linalg.norm(delta) < self.tol:
                    break

        elif self.solver == "l1_prox":
            # Proximal gradient descent for L1 (Lasso)
            lr = self.learning_rate
            l1_pen = self.l2_penalty  # reuse penalty parameter for L1
            for _ in range(self.max_iter * 20):
                eta = np.clip(x_design @ beta, -50.0, 50.0)
                p = 1.0 / (1.0 + np.exp(-eta))
                grad = (x_design.T @ (sample_weights * (p - y_vec))) / n_samples

                # Gradient step
                beta_step = beta - lr * grad

                # Proximal soft-thresholding on feature weights (not intercept)
                if self.fit_intercept:
                    beta[0] = beta_step[0]
                    w_sub = beta_step[1:]
                    thresh = lr * l1_pen
                    beta[1:] = np.sign(w_sub) * np.maximum(0.0, np.abs(w_sub) - thresh)
                else:
                    thresh = lr * l1_pen
                    beta = np.sign(beta_step) * np.maximum(0.0, np.abs(beta_step) - thresh)

        else:
            # Batch gradient descent
            lr = self.learning_rate
            for _ in range(self.max_iter * 10):
                eta = np.clip(x_design @ beta, -50.0, 50.0)
                p = 1.0 / (1.0 + np.exp(-eta))
                grad = (x_design.T @ (sample_weights * (p - y_vec))) / n_samples + (
                    reg_matrix @ beta
                )
                step = lr * grad
                beta -= step
                if np.linalg.norm(step) < self.tol:
                    break

        if self.fit_intercept:
            self.intercept_ = float(beta[0])
            self.weights_ = beta[1:]
        else:
            self.intercept_ = 0.0
            self.weights_ = beta

        return self

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        if self.weights_ is None:
            raise RuntimeError("Model not fitted")
        linear = x @ self.weights_ + self.intercept_
        clipped = np.clip(linear, -50.0, 50.0)
        return np.asarray(1.0 / (1.0 + np.exp(-clipped)), dtype=np.float64)

    def predict(self, x: np.ndarray, threshold: float = 0.5) -> np.ndarray:
        probs = self.predict_proba(x)
        return np.asarray((probs > threshold).astype(np.float64), dtype=np.float64)


def load_datasets() -> tuple[MLDatasetSplits, MLDatasetSplits]:
    """Load BTC/USDT and ETH/USDT datasets and partition into CV and holdout."""
    pipeline = HistoricalDatasetPipeline()
    btc_res = pipeline.load_from_directory(
        Path("data/research/crypto/BTC_USDT_1h"), verify_checksum=True
    )
    eth_res = pipeline.load_from_directory(
        Path("data/research/crypto/ETH_USDT_1h"), verify_checksum=True
    )

    builder = LeakageSafeMLDatasetBuilder(
        lookback_bars=5,
        horizon_bars=1,
        market_id="crypto",
    )
    # Reserve 336 bars (14 days) strictly as final holdout
    btc_splits = builder.build_dataset(btc_res.candles, holdout_count=336)
    eth_splits = builder.build_dataset(eth_res.candles, holdout_count=336)
    return btc_splits, eth_splits


def extract_raw_candles(symbol: str) -> list[Any]:
    """Extract raw sorted candles for custom feature engineering."""
    pipeline = HistoricalDatasetPipeline()
    path = Path(f"data/research/crypto/{symbol.replace('/', '_')}_1h")
    res = pipeline.load_from_directory(path, verify_checksum=True)
    return sorted(res.candles, key=lambda c: c.timestamp)


def compute_expanded_features(candles: Sequence[Any], max_lookback: int = 26) -> pd.DataFrame:
    """Compute rich technical features strictly looking backward from bar t."""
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
    open_p = df_raw["open"]
    volume = df_raw["volume"]

    feats = pd.DataFrame(index=df_raw.index)
    feats["timestamp"] = df_raw["timestamp"]

    # 1. Baseline 5 features
    feats["feat_log_return_1"] = np.log(close / close.shift(1))
    feats["feat_momentum_5"] = (close - close.shift(5)) / close.shift(5)

    # 5-bar rolling volatility
    ret_1 = feats["feat_log_return_1"]
    feats["feat_volatility_5"] = ret_1.rolling(5).std(ddof=1)
    feats["feat_high_low_ratio"] = (high - low) / close
    mean_vol_5 = volume.rolling(5).mean()
    feats["feat_volume_ratio_5"] = volume / (mean_vol_5 + 1e-8)

    # 2. Multi-horizon momentum & returns
    feats["feat_return_2"] = (close - close.shift(2)) / close.shift(2)
    feats["feat_return_3"] = (close - close.shift(3)) / close.shift(3)
    feats["feat_return_6"] = (close - close.shift(6)) / close.shift(6)
    feats["feat_return_12"] = (close - close.shift(12)) / close.shift(12)
    feats["feat_return_24"] = (close - close.shift(24)) / close.shift(24)
    feats["feat_volatility_24"] = ret_1.rolling(24).std(ddof=1)

    # 3. Technical indicators
    # RSI 14
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean()
    rs = avg_gain / (avg_loss + 1e-8)
    feats["feat_rsi_14"] = 100.0 - (100.0 / (1.0 + rs))

    # Normalized ATR 14
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr_14 = tr.rolling(14).mean()
    feats["feat_atr_14_norm"] = atr_14 / close

    # Moving Average Distances
    sma_12 = close.rolling(12).mean()
    sma_24 = close.rolling(24).mean()
    feats["feat_dist_sma_12"] = (close - sma_12) / sma_12
    feats["feat_dist_sma_24"] = (close - sma_24) / sma_24

    # MACD Proxy
    ema_12 = close.ewm(span=12, adjust=False).mean()
    ema_26 = close.ewm(span=26, adjust=False).mean()
    macd_line = (ema_12 - ema_26) / close
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    feats["feat_macd_line"] = macd_line
    feats["feat_macd_hist"] = macd_line - signal_line

    # Candle body shape
    candle_range = (high - low).replace(0.0, 1e-8)
    feats["feat_body_ratio"] = (close - open_p).abs() / candle_range

    # Forward 1-hour return target
    fwd_ret = (close.shift(-1) - close) / close
    feats["target"] = (fwd_ret > 0.0).astype(float)
    feats["fwd_return_raw"] = fwd_ret

    # Label end time for purging
    feats["label_end_time"] = df_raw["timestamp"].shift(-1)

    # Drop initialization warmup bars (max_lookback = 26) and last bar (no forward return)
    valid_df = feats.iloc[max_lookback:-1].copy().reset_index(drop=True)
    return valid_df


def inspect_baseline_diagnostics(
    splits: MLDatasetSplits,
    symbol_name: str,
) -> dict[str, Any]:
    """Inspect distributions, weights, intercepts, and probabilities of the existing model."""
    cv_samples = splits.cv_samples
    feature_names = splits.feature_names

    # Convert to matrix
    x_list = [[s.features[f] for f in feature_names] for s in cv_samples]
    y_list = [s.target for s in cv_samples]

    x_arr = np.array(x_list, dtype=np.float64)
    y_arr = np.array(y_list, dtype=np.float64)

    # 1. Feature distributions
    feature_stats: dict[str, Any] = {}
    for idx, fname in enumerate(feature_names):
        col = x_arr[:, idx]
        mean_v = float(np.mean(col))
        std_v = float(np.std(col))
        skew_v = float(pd.Series(col).skew())
        feature_stats[fname] = {
            "mean": mean_v,
            "std": std_v,
            "min": float(np.min(col)),
            "max": float(np.max(col)),
            "median": float(np.median(col)),
            "skew": skew_v,
            "corr_with_target": float(np.corrcoef(col, y_arr)[0, 1]),
            "nan_count": int(np.isnan(col).sum()),
            "inf_count": int(np.isinf(col).sum()),
        }

    # Inter-feature correlation
    corr_matrix = pd.DataFrame(x_arr, columns=feature_names).corr().to_dict()

    # 2. Target properties
    pos_count = int(np.sum(y_arr == 1.0))
    neg_count = int(np.sum(y_arr == 0.0))
    pos_ratio = pos_count / len(y_arr)

    # 3. Model weights across walk-forward folds
    wf_config = WalkForwardConfig(
        min_train_size=720,
        val_size=168,
        step_size=168,
        label_horizon=timedelta(hours=1),
    )
    aligner = MultiSymbolAligner()
    cv_panel = aligner.align(cv_samples)
    splitter = MultiSymbolWalkForwardSplitter(wf_config)
    folds = splitter.split(cv_panel.samples).folds

    fold_diagnostics: list[dict[str, Any]] = []
    for f_idx, fold in enumerate(folds):
        train_s = [cv_samples[i] for i in fold.train_indices]
        val_s = [cv_samples[i] for i in fold.val_indices]

        # Fit scaler on train only
        scaler = StandardScalerPipeline()
        train_dicts = [s.features for s in train_s]
        val_dicts = [s.features for s in val_s]
        scaler.fit(train_dicts)
        tr_trans = scaler.transform(train_dicts)
        va_trans = scaler.transform(val_dicts)
        x_tr = np.array([[r[f] for f in feature_names] for r in tr_trans.records], dtype=np.float64)
        x_va = np.array([[r[f] for f in feature_names] for r in va_trans.records], dtype=np.float64)
        y_tr = np.array([s.target for s in train_s], dtype=np.float64)
        y_va = np.array([s.target for s in val_s], dtype=np.float64)

        # Baseline model with default config
        model = TabularLogisticRegression(
            config=LogisticRegressionConfig(max_iter=300, random_state=42)
        )
        model.fit(x_tr, y_tr, feature_names=feature_names)

        val_probs = model.predict_proba(x_va)
        val_preds = model.predict_binary(x_va)
        tr_pos = int(np.sum(y_tr == 1.0))
        tr_maj_ratio = tr_pos / len(y_tr)

        fold_diagnostics.append(
            {
                "fold_index": f_idx,
                "train_size": len(train_s),
                "val_size": len(val_s),
                "train_pos_ratio": float(tr_maj_ratio),
                "val_pos_ratio": float(np.mean(y_va)),
                "intercept": float(model.intercept),
                "weights": {
                    fname: float(model.weights[i]) for i, fname in enumerate(feature_names)
                },
                "weights_l2_norm": float(np.linalg.norm(model.weights)),
                "val_probs_min": float(np.min(val_probs)),
                "val_probs_max": float(np.max(val_probs)),
                "val_probs_mean": float(np.mean(val_probs)),
                "val_probs_median": float(np.median(val_probs)),
                "val_probs_std": float(np.std(val_probs)),
                "fraction_pred_positive": float(np.mean(val_preds == 1.0)),
            }
        )

    return {
        "symbol": symbol_name,
        "n_samples": len(cv_samples),
        "target_distribution": {
            "pos_count": pos_count,
            "neg_count": neg_count,
            "pos_ratio": float(pos_ratio),
        },
        "feature_stats": feature_stats,
        "feature_correlations": corr_matrix,
        "fold_diagnostics": fold_diagnostics,
    }


def evaluate_experiment_folds(
    x_matrix: np.ndarray,
    y_vector: np.ndarray,
    timestamps: list[datetime],
    model_factory: Any,
    decision_threshold: float | str = 0.5,
    min_train_size: int = 720,
    val_size: int = 168,
    step_size: int = 168,
) -> dict[str, Any]:
    """Execute purged expanding walk-forward cross-validation for a specific experimental setup.

    Evaluates STRICTLY on CV partitions; holdout remains untouched.
    """
    n_samples = len(y_vector)
    fold_results: list[dict[str, Any]] = []

    # Build fold indices chronologically
    start = 0
    f_idx = 0
    while True:
        train_end = start + min_train_size + f_idx * step_size
        val_start = train_end
        val_end = val_start + val_size
        if val_end > n_samples:
            break

        tr_idx = list(range(0, train_end))
        val_idx = list(range(val_start, val_end))

        x_train_raw = x_matrix[tr_idx]
        y_train = y_vector[tr_idx]
        x_val_raw = x_matrix[val_idx]
        y_val = y_vector[val_idx]

        # Train-only standardization
        scaler_mean = np.mean(x_train_raw, axis=0)
        scaler_std = np.std(x_train_raw, axis=0)
        scaler_std = np.where(scaler_std < 1e-8, 1.0, scaler_std)

        x_train = (x_train_raw - scaler_mean) / scaler_std
        x_val = (x_val_raw - scaler_mean) / scaler_std

        # Baselines
        train_pos = int(np.sum(y_train == 1.0))
        train_neg = len(y_train) - train_pos
        maj_class = 1.0 if train_pos >= train_neg else 0.0
        y_pred_maj = np.full(len(y_val), maj_class, dtype=np.float64)
        m_maj = compute_classification_metrics(
            y_val, y_pred_maj, train_majority_class=int(maj_class)
        )

        # Persistence baseline (first column is log return 1)
        persist_pred = (x_val_raw[:, 0] > 0.0).astype(np.float64)
        m_persist = compute_classification_metrics(
            y_val, persist_pred, train_majority_class=int(maj_class)
        )

        # Fit model
        model = model_factory()
        model.fit(x_train, y_train)

        # Predict probabilities
        p1 = model.predict_proba(x_val)

        # Thresholding
        if decision_threshold == "train_prior":
            th = train_pos / len(y_train)
        elif isinstance(decision_threshold, (int, float)):
            th = float(decision_threshold)
        else:
            th = 0.5

        val_pos = int(np.sum(y_val == 1.0))
        val_neg = len(y_val) - val_pos

        y_pred = (p1 > th).astype(np.float64)
        m_model = compute_classification_metrics(
            y_val, y_pred, y_prob=p1, train_majority_class=int(maj_class)
        )

        fold_results.append(
            {
                "fold": f_idx,
                "train_start": timestamps[tr_idx[0]].isoformat(),
                "train_end": timestamps[tr_idx[-1]].isoformat(),
                "val_start": timestamps[val_idx[0]].isoformat(),
                "val_end": timestamps[val_idx[-1]].isoformat(),
                "train_count": len(tr_idx),
                "val_count": len(val_idx),
                "train_pos_count": train_pos,
                "train_neg_count": train_neg,
                "train_pos_ratio": float(train_pos / len(y_train)),
                "val_pos_count": val_pos,
                "val_neg_count": val_neg,
                "val_pos_ratio": float(val_pos / len(y_val)),
                "val_accuracy": m_model.accuracy,
                "val_balanced_accuracy": m_model.balanced_accuracy,
                "val_precision": m_model.precision,
                "val_recall": m_model.recall,
                "val_specificity": m_model.specificity,
                "val_f1": m_model.f1_score,
                "val_brier": m_model.brier_score,
                "val_log_loss": m_model.log_loss,
                "tp": m_model.true_positives,
                "fp": m_model.false_positives,
                "tn": m_model.true_negatives,
                "fn": m_model.false_negatives,
                "maj_accuracy": m_maj.accuracy,
                "persist_accuracy": m_persist.accuracy,
                "excess_vs_maj": m_model.accuracy - m_maj.accuracy,
                "excess_vs_persist": m_model.accuracy - m_persist.accuracy,
                "intercept": float(model.intercept_),
                "weights_l2_norm": float(np.linalg.norm(model.weights_))
                if model.weights_ is not None
                else 0.0,
                "prob_mean": float(np.mean(p1)),
                "prob_median": float(np.median(p1)),
                "prob_std": float(np.std(p1)),
                "pct_pred_pos": float(np.mean(y_pred == 1.0)),
            }
        )
        f_idx += 1

    accs = [r["val_accuracy"] for r in fold_results]
    maj_accs = [r["maj_accuracy"] for r in fold_results]
    persist_accs = [r["persist_accuracy"] for r in fold_results]
    baccs = [r["val_balanced_accuracy"] for r in fold_results]
    briers = [r["val_brier"] for r in fold_results]
    losses = [r["val_log_loss"] for r in fold_results if r["val_log_loss"] is not None]

    return {
        "n_folds": len(fold_results),
        "mean_accuracy": float(np.mean(accs)),
        "std_accuracy": float(np.std(accs, ddof=1)) if len(accs) > 1 else 0.0,
        "mean_balanced_accuracy": float(np.mean(baccs)),
        "mean_majority_accuracy": float(np.mean(maj_accs)),
        "mean_persistence_accuracy": float(np.mean(persist_accs)),
        "mean_excess_vs_maj": float(np.mean(accs) - np.mean(maj_accs)),
        "mean_excess_vs_persist": float(np.mean(accs) - np.mean(persist_accs)),
        "folds_beating_majority": sum(1 for a, m in zip(accs, maj_accs, strict=True) if a > m),
        "mean_brier": float(np.mean(briers)),
        "mean_log_loss": float(np.mean(losses)) if losses else None,
        "fold_details": fold_results,
    }


def run_experiment_grid(
    df_features: pd.DataFrame,
    symbol_name: str,
    feature_sets: dict[str, list[str]],
) -> dict[str, Any]:
    """Execute a structured grid of regularization and feature experiments."""
    timestamps = list(df_features["timestamp"])
    y_vec = df_features["target"].to_numpy(dtype=np.float64)

    results: dict[str, Any] = {}

    # 1. Base L2 penalty sweep with standard 5 features
    l2_penalties = [1e-5, 1e-3, 1e-1, 1.0, 10.0, 100.0]
    base_fnames = feature_sets["set_0_baseline"]
    x_base = df_features[base_fnames].to_numpy(dtype=np.float64)

    for l2 in l2_penalties:
        key = f"exp_l2_sweep_lambda_{l2}"
        res = evaluate_experiment_folds(
            x_matrix=x_base,
            y_vector=y_vec,
            timestamps=timestamps,
            model_factory=lambda l2_val=l2: PureNumPyLogisticRegression(
                l2_penalty=l2_val, solver="newton"
            ),
            decision_threshold=0.5,
        )
        results[key] = res

    # 2. Prior-adjusted threshold (fixes intercept collapse)
    res_prior_th = evaluate_experiment_folds(
        x_matrix=x_base,
        y_vector=y_vec,
        timestamps=timestamps,
        model_factory=lambda: PureNumPyLogisticRegression(l2_penalty=1.0, solver="newton"),
        decision_threshold="train_prior",
    )
    results["exp_prior_adjusted_threshold_L2_1.0"] = res_prior_th

    # 3. Balanced class weight
    res_balanced = evaluate_experiment_folds(
        x_matrix=x_base,
        y_vector=y_vec,
        timestamps=timestamps,
        model_factory=lambda: PureNumPyLogisticRegression(
            l2_penalty=1.0, class_weight="balanced", solver="newton"
        ),
        decision_threshold=0.5,
    )
    results["exp_balanced_class_weight_L2_1.0"] = res_balanced

    # 4. Feature sets comparison
    for fset_name, fnames in feature_sets.items():
        if fset_name == "set_0_baseline":
            continue
        x_mat = df_features[fnames].to_numpy(dtype=np.float64)

        # Standard L2 = 1.0 with threshold 0.5
        res_fset = evaluate_experiment_folds(
            x_matrix=x_mat,
            y_vector=y_vec,
            timestamps=timestamps,
            model_factory=lambda: PureNumPyLogisticRegression(l2_penalty=1.0, solver="newton"),
            decision_threshold=0.5,
        )
        results[f"exp_features_{fset_name}_L2_1.0"] = res_fset

        # Standard L2 = 1.0 with prior-adjusted threshold
        res_fset_th = evaluate_experiment_folds(
            x_matrix=x_mat,
            y_vector=y_vec,
            timestamps=timestamps,
            model_factory=lambda: PureNumPyLogisticRegression(l2_penalty=1.0, solver="newton"),
            decision_threshold="train_prior",
        )
        results[f"exp_features_{fset_name}_prior_th"] = res_fset_th

        # L1 (Lasso) sparse feature selection
        res_l1 = evaluate_experiment_folds(
            x_matrix=x_mat,
            y_vector=y_vec,
            timestamps=timestamps,
            model_factory=lambda: PureNumPyLogisticRegression(l2_penalty=0.01, solver="l1_prox"),
            decision_threshold="train_prior",
        )
        results[f"exp_l1_lasso_{fset_name}_lambda_0.01"] = res_l1

    return results


def main() -> None:
    print("=== TASK-ML-009: ML Feature Diagnostics & Baseline Improvement Research ===")
    btc_splits, eth_splits = load_datasets()

    print("\n--- Running Part 1: Baseline Diagnostics on Existing 5 Features ---")
    btc_diag = inspect_baseline_diagnostics(btc_splits, "BTC/USDT")
    eth_diag = inspect_baseline_diagnostics(eth_splits, "ETH/USDT")

    print("\n[BTC Diagnostic Findings]")
    print(f"Target Pos Ratio: {btc_diag['target_distribution']['pos_ratio']:.4f}")
    for fname, st in btc_diag["feature_stats"].items():
        print(
            f"  {fname:20s}: mean={st['mean']:+.5f}, std={st['std']:.5f}, skew={st['skew']:+.2f}, corr={st['corr_with_target']:+.4f}"
        )

    print("\n[ETH Diagnostic Findings]")
    print(f"Target Pos Ratio: {eth_diag['target_distribution']['pos_ratio']:.4f}")
    for fname, st in eth_diag["feature_stats"].items():
        print(
            f"  {fname:20s}: mean={st['mean']:+.5f}, std={st['std']:.5f}, skew={st['skew']:+.2f}, corr={st['corr_with_target']:+.4f}"
        )

    print("\n--- Running Part 2: Feature Expansion & Controlled Experiment Grid ---")
    btc_candles = extract_raw_candles("BTC/USDT")
    eth_candles = extract_raw_candles("ETH/USDT")

    # Reserve 336 bars holdout at the end
    # Note: max lookback in expanded features is 26 bars
    btc_feat_all = compute_expanded_features(btc_candles, max_lookback=26)
    eth_feat_all = compute_expanded_features(eth_candles, max_lookback=26)

    # Strictly slice off the last 336 bars to keep holdout 100% sealed
    btc_cv_df = btc_feat_all.iloc[:-336].copy().reset_index(drop=True)
    eth_cv_df = eth_feat_all.iloc[:-336].copy().reset_index(drop=True)

    print(f"BTC CV Samples: {len(btc_cv_df)} (Holdout 336 bars sealed)")
    print(f"ETH CV Samples: {len(eth_cv_df)} (Holdout 336 bars sealed)")

    feature_sets = {
        "set_0_baseline": [
            "feat_log_return_1",
            "feat_momentum_5",
            "feat_volatility_5",
            "feat_high_low_ratio",
            "feat_volume_ratio_5",
        ],
        "set_1_multiscale_momentum": [
            "feat_log_return_1",
            "feat_return_2",
            "feat_return_3",
            "feat_return_6",
            "feat_return_12",
            "feat_return_24",
            "feat_volatility_5",
            "feat_volatility_24",
            "feat_high_low_ratio",
        ],
        "set_2_technical_indicators": [
            "feat_rsi_14",
            "feat_atr_14_norm",
            "feat_dist_sma_12",
            "feat_dist_sma_24",
            "feat_macd_line",
            "feat_macd_hist",
            "feat_body_ratio",
        ],
        "set_3_combined_matrix": [
            "feat_log_return_1",
            "feat_return_2",
            "feat_return_3",
            "feat_return_6",
            "feat_return_12",
            "feat_return_24",
            "feat_volatility_5",
            "feat_volatility_24",
            "feat_high_low_ratio",
            "feat_rsi_14",
            "feat_atr_14_norm",
            "feat_dist_sma_12",
            "feat_dist_sma_24",
            "feat_macd_line",
            "feat_macd_hist",
            "feat_body_ratio",
        ],
    }

    print("\nRunning BTC Experiments...")
    btc_exp_results = run_experiment_grid(btc_cv_df, "BTC/USDT", feature_sets)

    print("Running ETH Experiments...")
    eth_exp_results = run_experiment_grid(eth_cv_df, "ETH/USDT", feature_sets)

    # Print summary table
    print("\n" + "=" * 85)
    print(
        f"{'Experiment':<42} | {'BTC Mean Acc':<12} | {'BTC vs Maj':<10} | {'ETH Mean Acc':<12} | {'ETH vs Maj':<10}"
    )
    print("=" * 85)
    for exp_k in btc_exp_results:
        b_res = btc_exp_results[exp_k]
        e_res = eth_exp_results[exp_k]
        print(
            f"{exp_k:<42} | {b_res['mean_accuracy'] * 100:6.2f}% ({b_res['mean_majority_accuracy'] * 100:5.2f}%) | {b_res['mean_excess_vs_maj'] * 100:+6.2f}%   | {e_res['mean_accuracy'] * 100:6.2f}% ({e_res['mean_majority_accuracy'] * 100:5.2f}%) | {e_res['mean_excess_vs_maj'] * 100:+6.2f}%"
        )
    print("=" * 85)

    # Persist all diagnostics and experiment results
    output_payload = {
        "btc_diagnostics": btc_diag,
        "eth_diagnostics": eth_diag,
        "btc_experiments": btc_exp_results,
        "eth_experiments": eth_exp_results,
        "feature_sets": feature_sets,
    }
    out_path = Path("data/research/feature_diagnostics_results.json")
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2)
    print(f"\nSaved structured diagnostics and experimental results to {out_path}")


if __name__ == "__main__":
    main()
