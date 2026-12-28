"""Evaluate Tabular Logistic Regression baseline on real historical BTC/USDT and ETH/USDT datasets."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Any

import numpy as np

from market_data import HistoricalDatasetPipeline
from ml import (
    LeakageSafeMLDatasetBuilder,
    LogisticRegressionConfig,
    MLDatasetSplits,
    MultiSymbolAligner,
    MultiSymbolWalkForwardSplitter,
    WalkForwardConfig,
    WalkForwardTrainer,
    compute_classification_metrics,
)


def evaluate_single_series(
    splits: MLDatasetSplits,
    wf_config: WalkForwardConfig,
    symbol_name: str,
) -> dict[str, Any]:
    """Execute purged walk-forward cross-validation on a single symbol's real market dataset."""
    aligner = MultiSymbolAligner()
    cv_panel = aligner.align(splits.cv_samples)

    splitter = MultiSymbolWalkForwardSplitter(wf_config)
    split_res = splitter.split(cv_panel.samples)

    trainer = WalkForwardTrainer(
        split_config=wf_config,
        model_config=LogisticRegressionConfig(max_iter=300, random_state=42),
    )

    model_eval = trainer.train_and_evaluate(
        cv_panel,
        holdout_data=splits.holdout_samples,
    )

    # Now let's calculate detailed fold-by-fold metrics including Persistence baseline
    fold_details: list[dict[str, Any]] = []

    for f_idx, fold in enumerate(split_res.folds):
        train_samples = [cv_panel.samples[i] for i in fold.train_indices]
        val_samples = [cv_panel.samples[i] for i in fold.val_indices]

        y_train = np.array([s.target for s in train_samples], dtype=np.float64)
        y_val = np.array([s.target for s in val_samples], dtype=np.float64)

        # 1. Majority class from train
        train_pos = int(np.sum(y_train == 1.0))
        train_neg = len(y_train) - train_pos
        train_maj = 1 if train_pos >= train_neg else 0

        # Majority predictions
        y_pred_maj = np.full(len(y_val), train_maj, dtype=np.float64)
        metrics_maj = compute_classification_metrics(
            y_val, y_pred_maj, train_majority_class=train_maj
        )

        # 2. Persistence / momentum baseline: predict direction of prior 1-hour return
        # feat_log_return_1 > 0 -> 1.0, else 0.0
        y_pred_persist = np.array(
            [1.0 if s.features.get("feat_log_return_1", 0.0) > 0.0 else 0.0 for s in val_samples],
            dtype=np.float64,
        )
        metrics_persist = compute_classification_metrics(
            y_val, y_pred_persist, train_majority_class=train_maj
        )

        # 3. Model metrics from model_eval
        model_fold = model_eval.folds[f_idx]
        metrics_model = model_fold.metrics

        fold_details.append(
            {
                "fold_index": f_idx,
                "train_start": fold.train_start.isoformat() if fold.train_start else "",
                "train_end": fold.train_end.isoformat() if fold.train_end else "",
                "val_start": fold.val_start.isoformat(),
                "val_end": fold.val_end.isoformat(),
                "train_count": len(train_samples),
                "val_count": len(val_samples),
                "purged_count": len(fold.purged_indices),
                "train_class_counts": {"neg": train_neg, "pos": train_pos},
                "val_class_counts": {
                    "neg": int(np.sum(y_val == 0.0)),
                    "pos": int(np.sum(y_val == 1.0)),
                },
                "majority_baseline": {
                    "majority_class": train_maj,
                    "accuracy": metrics_maj.accuracy,
                    "balanced_accuracy": metrics_maj.balanced_accuracy,
                    "f1_score": metrics_maj.f1_score,
                    "brier_score": metrics_maj.brier_score,
                    "confusion_matrix": {
                        "tp": metrics_maj.true_positives,
                        "fp": metrics_maj.false_positives,
                        "tn": metrics_maj.true_negatives,
                        "fn": metrics_maj.false_negatives,
                    },
                },
                "persistence_baseline": {
                    "accuracy": metrics_persist.accuracy,
                    "balanced_accuracy": metrics_persist.balanced_accuracy,
                    "f1_score": metrics_persist.f1_score,
                    "precision": metrics_persist.precision,
                    "recall": metrics_persist.recall,
                    "brier_score": metrics_persist.brier_score,
                    "confusion_matrix": {
                        "tp": metrics_persist.true_positives,
                        "fp": metrics_persist.false_positives,
                        "tn": metrics_persist.true_negatives,
                        "fn": metrics_persist.false_negatives,
                    },
                },
                "logistic_regression": {
                    "accuracy": metrics_model.accuracy,
                    "balanced_accuracy": metrics_model.balanced_accuracy,
                    "f1_score": metrics_model.f1_score,
                    "precision": metrics_model.precision,
                    "recall": metrics_model.recall,
                    "specificity": metrics_model.specificity,
                    "brier_score": metrics_model.brier_score,
                    "log_loss": metrics_model.log_loss,
                    "confusion_matrix": {
                        "tp": metrics_model.true_positives,
                        "fp": metrics_model.false_positives,
                        "tn": metrics_model.true_negatives,
                        "fn": metrics_model.false_negatives,
                    },
                },
                "model_vs_majority_diff": metrics_model.accuracy - metrics_maj.accuracy,
                "model_vs_persistence_diff": metrics_model.accuracy - metrics_persist.accuracy,
            }
        )

    # Holdout evaluation details
    holdout_summary: dict[str, Any] = {}
    if splits.holdout_samples:
        h_val_samples = splits.holdout_samples
        y_h = np.array([s.target for s in h_val_samples], dtype=np.float64)

        # Overall CV majority class
        all_cv_y = np.array([s.target for s in splits.cv_samples], dtype=np.float64)
        cv_pos = int(np.sum(all_cv_y == 1.0))
        cv_neg = len(all_cv_y) - cv_pos
        cv_maj = 1 if cv_pos >= cv_neg else 0

        # Majority holdout
        y_h_maj = np.full(len(y_h), cv_maj, dtype=np.float64)
        h_metrics_maj = compute_classification_metrics(y_h, y_h_maj, train_majority_class=cv_maj)

        # Persistence holdout
        y_h_persist = np.array(
            [1.0 if s.features.get("feat_log_return_1", 0.0) > 0.0 else 0.0 for s in h_val_samples],
            dtype=np.float64,
        )
        h_metrics_persist = compute_classification_metrics(
            y_h, y_h_persist, train_majority_class=cv_maj
        )

        # Model holdout from model_eval
        h_metrics_model = model_eval.holdout_metrics

        holdout_summary = {
            "holdout_count": len(h_val_samples),
            "holdout_start": min(s.timestamp for s in h_val_samples).isoformat(),
            "holdout_end": max(s.timestamp for s in h_val_samples).isoformat(),
            "class_counts": {
                "neg": int(np.sum(y_h == 0.0)),
                "pos": int(np.sum(y_h == 1.0)),
            },
            "majority_baseline": h_metrics_maj.to_dict(),
            "persistence_baseline": h_metrics_persist.to_dict(),
            "logistic_regression": h_metrics_model.to_dict() if h_metrics_model else {},
            "model_vs_majority_diff": (
                (h_metrics_model.accuracy - h_metrics_maj.accuracy) if h_metrics_model else 0.0
            ),
            "model_vs_persistence_diff": (
                (h_metrics_model.accuracy - h_metrics_persist.accuracy) if h_metrics_model else 0.0
            ),
        }

    # Aggregate fold statistics
    model_accs = [f["logistic_regression"]["accuracy"] for f in fold_details]
    maj_accs = [f["majority_baseline"]["accuracy"] for f in fold_details]
    persist_accs = [f["persistence_baseline"]["accuracy"] for f in fold_details]
    baccs = [f["logistic_regression"]["balanced_accuracy"] for f in fold_details]
    f1s = [f["logistic_regression"]["f1_score"] for f in fold_details]

    aggregate_summary = {
        "symbol": symbol_name,
        "n_folds": len(fold_details),
        "mean_accuracy": float(np.mean(model_accs)),
        "std_accuracy": float(np.std(model_accs, ddof=1)) if len(model_accs) > 1 else 0.0,
        "min_accuracy": float(np.min(model_accs)),
        "max_accuracy": float(np.max(model_accs)),
        "mean_majority_accuracy": float(np.mean(maj_accs)),
        "mean_persistence_accuracy": float(np.mean(persist_accs)),
        "mean_balanced_accuracy": float(np.mean(baccs)),
        "std_balanced_accuracy": float(np.std(baccs, ddof=1)) if len(baccs) > 1 else 0.0,
        "mean_f1": float(np.mean(f1s)),
        "mean_excess_vs_majority": float(np.mean(model_accs) - np.mean(maj_accs)),
        "mean_excess_vs_persistence": float(np.mean(model_accs) - np.mean(persist_accs)),
        "folds_beating_majority": sum(
            1 for m, b in zip(model_accs, maj_accs, strict=True) if m > b
        ),
        "folds_beating_persistence": sum(
            1 for m, p in zip(model_accs, persist_accs, strict=True) if m > p
        ),
    }

    return {
        "symbol": symbol_name,
        "aggregate": aggregate_summary,
        "folds": fold_details,
        "holdout": holdout_summary,
    }


def run_full_evaluation() -> dict[str, Any]:
    """Execute complete real-market walk-forward evaluation across BTC, ETH, and Pooled Panel."""
    pipeline = HistoricalDatasetPipeline()
    research_dir = Path("data/research/crypto")

    btc_dir = research_dir / "BTC_USDT_1h"
    eth_dir = research_dir / "ETH_USDT_1h"

    print("=== TASK-ML-008: Real-Market Walk-Forward Model Evaluation ===")
    print(f"Executed at: {datetime.now(UTC).isoformat()}\n")

    # 1. Verify datasets
    print("Loading and verifying research datasets from disk...")
    btc_res = pipeline.load_from_directory(btc_dir, verify_checksum=True)
    eth_res = pipeline.load_from_directory(eth_dir, verify_checksum=True)
    print(
        f"BTC/USDT: {btc_res.manifest.record_count} candles, Checksum: {btc_res.manifest.checksum[:16]}... OK"
    )
    print(
        f"ETH/USDT: {eth_res.manifest.record_count} candles, Checksum: {eth_res.manifest.checksum[:16]}... OK\n"
    )

    # 2. Build point-in-time ML datasets
    # 2160 candles total. Holdout = 336 candles (14 full days).
    # CV = 1818 samples.
    # min_train_size = 720 (30 days), val_size = 168 (7 days / 1 week), step_size = 168 (1 week)
    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=1, market_id="crypto")
    btc_splits = builder.build_dataset(
        btc_res.candles,
        symbol_id="BTC/USDT",
        holdout_count=336,
    )
    eth_splits = builder.build_dataset(
        eth_res.candles,
        symbol_id="ETH/USDT",
        holdout_count=336,
    )

    wf_config = WalkForwardConfig(
        min_train_size=720,
        val_size=168,
        step_size=168,
        label_horizon=timedelta(hours=1),
        mode="expanding",
    )

    # 3. Evaluate BTC/USDT
    print("--- Evaluating BTC/USDT (Separate) ---")
    btc_eval = evaluate_single_series(btc_splits, wf_config, "BTC/USDT")
    print(f"BTC Folds: {btc_eval['aggregate']['n_folds']}")
    print(
        f"  Model Mean Acc:     {btc_eval['aggregate']['mean_accuracy']:.4f} (std: {btc_eval['aggregate']['std_accuracy']:.4f})"
    )
    print(f"  Majority Mean Acc:  {btc_eval['aggregate']['mean_majority_accuracy']:.4f}")
    print(f"  Persist Mean Acc:   {btc_eval['aggregate']['mean_persistence_accuracy']:.4f}")
    print(f"  Balanced Mean Acc:  {btc_eval['aggregate']['mean_balanced_accuracy']:.4f}")
    print(f"  Excess vs Majority: {btc_eval['aggregate']['mean_excess_vs_majority']:+.4f}")
    print(
        f"  Folds Beating Maj:  {btc_eval['aggregate']['folds_beating_majority']}/{btc_eval['aggregate']['n_folds']}"
    )
    print(
        f"  Holdout Acc (Model vs Maj): {btc_eval['holdout']['logistic_regression'].get('accuracy', 0.0):.4f} vs {btc_eval['holdout']['majority_baseline'].get('accuracy', 0.0):.4f}\n"
    )

    # 4. Evaluate ETH/USDT
    print("--- Evaluating ETH/USDT (Separate) ---")
    eth_eval = evaluate_single_series(eth_splits, wf_config, "ETH/USDT")
    print(f"ETH Folds: {eth_eval['aggregate']['n_folds']}")
    print(
        f"  Model Mean Acc:     {eth_eval['aggregate']['mean_accuracy']:.4f} (std: {eth_eval['aggregate']['std_accuracy']:.4f})"
    )
    print(f"  Majority Mean Acc:  {eth_eval['aggregate']['mean_majority_accuracy']:.4f}")
    print(f"  Persist Mean Acc:   {eth_eval['aggregate']['mean_persistence_accuracy']:.4f}")
    print(f"  Balanced Mean Acc:  {eth_eval['aggregate']['mean_balanced_accuracy']:.4f}")
    print(f"  Excess vs Majority: {eth_eval['aggregate']['mean_excess_vs_majority']:+.4f}")
    print(
        f"  Folds Beating Maj:  {eth_eval['aggregate']['folds_beating_majority']}/{eth_eval['aggregate']['n_folds']}"
    )
    print(
        f"  Holdout Acc (Model vs Maj): {eth_eval['holdout']['logistic_regression'].get('accuracy', 0.0):.4f} vs {eth_eval['holdout']['majority_baseline'].get('accuracy', 0.0):.4f}\n"
    )

    # 5. Evaluate Pooled Panel (BTC + ETH contemporaneous)
    print("--- Evaluating Pooled Panel (BTC/USDT + ETH/USDT Contemporaneous) ---")
    aligner = MultiSymbolAligner()
    pooled_cv_samples = list(btc_splits.cv_samples) + list(eth_splits.cv_samples)
    pooled_holdout_samples = list(btc_splits.holdout_samples) + list(eth_splits.holdout_samples)
    pooled_cv_panel = aligner.align(pooled_cv_samples)

    pooled_splits = MLDatasetSplits(
        cv_samples=tuple(pooled_cv_panel.samples),
        holdout_samples=tuple(pooled_holdout_samples),
        feature_names=btc_splits.feature_names,
        symbol_id="POOLED_CRYPTO",
        market_id="crypto",
        lookback_bars=5,
        horizon_bars=1,
        total_candles=btc_res.manifest.record_count + eth_res.manifest.record_count,
    )
    # With 2 symbols, val_size = 168 hours * 2 = 336 samples; min_train = 720 * 2 = 1440 samples
    pooled_wf_config = WalkForwardConfig(
        min_train_size=1440,
        val_size=336,
        step_size=336,
        label_horizon=timedelta(hours=1),
        mode="expanding",
    )
    pooled_eval = evaluate_single_series(pooled_splits, pooled_wf_config, "POOLED_CRYPTO")
    print(f"Pooled Folds: {pooled_eval['aggregate']['n_folds']}")
    print(
        f"  Model Mean Acc:     {pooled_eval['aggregate']['mean_accuracy']:.4f} (std: {pooled_eval['aggregate']['std_accuracy']:.4f})"
    )
    print(f"  Majority Mean Acc:  {pooled_eval['aggregate']['mean_majority_accuracy']:.4f}")
    print(f"  Persist Mean Acc:   {pooled_eval['aggregate']['mean_persistence_accuracy']:.4f}")
    print(f"  Balanced Mean Acc:  {pooled_eval['aggregate']['mean_balanced_accuracy']:.4f}")
    print(f"  Excess vs Majority: {pooled_eval['aggregate']['mean_excess_vs_majority']:+.4f}")
    print(
        f"  Folds Beating Maj:  {pooled_eval['aggregate']['folds_beating_majority']}/{pooled_eval['aggregate']['n_folds']}"
    )
    print(
        f"  Holdout Acc (Model vs Maj): {pooled_eval['holdout']['logistic_regression'].get('accuracy', 0.0):.4f} vs {pooled_eval['holdout']['majority_baseline'].get('accuracy', 0.0):.4f}\n"
    )

    return {
        "btc": btc_eval,
        "eth": eth_eval,
        "pooled": pooled_eval,
        "experiment_config": {
            "lookback_bars": 5,
            "horizon_bars": 1,
            "cv_samples_per_symbol": len(btc_splits.cv_samples),
            "holdout_samples_per_symbol": len(btc_splits.holdout_samples),
            "total_candles_per_symbol": 2160,
            "wf_min_train_size": 720,
            "wf_val_size": 168,
            "wf_step_size": 168,
        },
    }


if __name__ == "__main__":
    results = run_full_evaluation()
    out_file = Path("data/research/evaluation_results.json")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with out_file.open("w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"Detailed results saved to {out_file}")
