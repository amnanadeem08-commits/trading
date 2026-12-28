# TASK-ML-005 — Out-of-Sample Evaluation & Model Readiness Audit Report

**Task ID:** `TASK-ML-005`  
**Phase:** `phase_paper` / `phase_2_ml`  
**Mode:** Evaluation & Readiness Audit (Read-Only Audit with Scoped Defect Fix)  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete  
**Repository:** `D:\trading`  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & ML Validation Scaffolding

## Goal
Perform an exhaustive out-of-sample evaluation and readiness audit of the existing `TabularLogisticRegression` baseline, purged walk-forward cross-validation splitter, and multi-symbol temporal alignment engine to determine whether reported classification metrics generalize to unseen data and assess readiness for financial backtesting.

## Scope
- Inspect existing implementations in [`ml/models/tabular_baseline.py`](../../../ml/models/tabular_baseline.py), [`ml/evaluation/classification_evaluator.py`](../../../ml/evaluation/classification_evaluator.py), [`ml/training/walk_forward_trainer.py`](../../../ml/training/walk_forward_trainer.py), [`ml/validation/walk_forward.py`](../../../ml/validation/walk_forward.py), [`ml/validation/multi_symbol.py`](../../../ml/validation/multi_symbol.py), [`ml/features/stateful_pipeline.py`](../../../ml/features/stateful_pipeline.py), [`backtesting/engine/runner.py`](../../../backtesting/engine/runner.py), [`backtesting/engine/signal_evaluator.py`](../../../backtesting/engine/signal_evaluator.py), and `prediction_validation/`.
- Verify the 10 core integrity dimensions of time-series ML evaluation: chronological ordering, holdout isolation, label purging, preprocessing isolation, symbol/market separation, class distribution reporting, training-only majority baseline, out-of-sample metric calculation, probability calibration, and market session semantics.
- Conduct reproducible empirical out-of-sample experiments evaluating single-symbol walk-forward folds with isolated final holdout, multi-symbol contemporaneous panel slicing, class imbalance regimes (balanced, bull-biased, bear-biased), and probability calibration curve / Expected Calibration Error (ECE) analysis.
- Audit data availability across the repository, distinguishing real historical records from synthetic evaluation series.
- Perform a gap analysis between ML classification outputs and the existing backtesting engine (`backtesting/`).
- Fix demonstrated evaluation defects within scope (falsy `0.0` target evaluation in `MultiSymbolAligner`).
- Run full test and regression suites (`tests/ml/`, `tests/prediction_validation/`, `tests/backtesting/test_backtest_hardening.py`), linting (`ruff`), and TIOS governance validation.

## Out of Scope
- Enabling live or paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`); PMEX connector remains bypassed.
- Executing operational orders, submitting broker requests, or routing signals to trade execution.
- Inventing fabricated historical market performance or claiming financial profitability without real historical price data.
- Connecting ML predictions directly to broker order execution.
- Staging, committing, resetting, or stashing Git changes.

## Dependencies
- `TASK-ML-001` (Purged Walk-Forward Time-Series Splitter)
- `TASK-ML-002` (Stateful Feature Preprocessing & Leakage Prevention)
- `TASK-ML-003` (Leakage-Safe Tabular ML Baseline)
- `TASK-ML-004` (Multi-Symbol Temporal Alignment)
- [`ml/models/tabular_baseline.py`](../../../ml/models/tabular_baseline.py)
- [`ml/training/walk_forward_trainer.py`](../../../ml/training/walk_forward_trainer.py)
- [`ml/validation/multi_symbol.py`](../../../ml/validation/multi_symbol.py)
- [`backtesting/engine/runner.py`](../../../backtesting/engine/runner.py)

## Architecture Impact
- **Evaluation Defect Remediation:** Corrected boolean coercion of numerical targets in [`ml/validation/multi_symbol.py`](../../../ml/validation/multi_symbol.py) where `target=0.0` was dropped to `None`.
- **Audit Findings Established:** Documented four structural findings regarding missing historical datasets, lack of an ML-to-backtest adapter, probability calibration distortions under L2 regularization, and holdout timestamp validation.
- **Strict Decoupling Reaffirmed:** Enforced the architectural boundary separating statistical classification metrics from financial profitability and risk-adjusted returns.

## Implementation Notes
- Formatted strictly to 100-character line limits compliant with `ruff`.
- Fully typed with Python 3.14+ type annotations passing `mypy` without errors.
- Built exclusively on existing environment dependencies (`numpy`, `pydantic`).

## Files Expected
- `development/02_PHASES/phase_paper/TASK-ML-005-OUT-OF-SAMPLE-READINESS-REPORT.md` (This report)
- `ml/validation/multi_symbol.py` (Defect fix)
- `tests/ml/test_multi_symbol_alignment.py` (Added regression test for zero-target preservation)

## Tests Required
- Run `tests/ml/test_multi_symbol_alignment.py` (13 unit tests).
- Run full `tests/ml/` test suite (76 unit tests).
- Run prediction validation regression suite (`tests/prediction_validation/`: 29 tests).
- Run backtesting hardening regression tests (`tests/backtesting/test_backtest_hardening.py`: 10 tests).

## Validation Gates
- All 115 target unit and regression tests pass with 0 failures and 0 errors.
- `ruff check ml tests/ml` passes with 0 linting errors.
- `ruff format --check ml tests/ml` passes with 0 formatting discrepancies.
- `mypy` passes on all modified ML modules and tests with 0 type errors.
- `python scripts/sync_tios_status.py` executes cleanly.
- `python scripts/validate_tios.py` executes with 0 warnings and 0 errors.
- `git status --short` confirms all pre-existing user work is preserved.

## Acceptance Criteria
- Full 10-dimension audit of evaluation integrity completed with specific code references.
- Exact evaluation methodology and data provenance documented.
- Per-fold and aggregate metrics reported (accuracy, balanced accuracy, precision, recall, F1, confusion matrix, majority baseline).
- Holdout isolation evidence captured and verified.
- Real historical data availability honestly audited and separated from synthetic series.
- Gap analysis between ML outputs and backtesting engine documented with missing prerequisites.
- Changed files scoped strictly to demonstrated evaluation defects with passing tests.
- Clear, evidence-based readiness verdict delivered.

## Status
Complete

## Completion Notes
`TASK-ML-005` completed an audit of the baseline tabular ML architecture and its walk-forward evaluation pipeline. The evaluation integrity audit confirmed that temporal ordering, dynamic label purging, training-only scaler fitting, and out-of-sample fold evaluation operate with zero data leakage. An evaluation defect in `MultiSymbolAligner` dropping `0.0` target labels was identified and resolved with an accompanying regression test. Empirical evaluation across 4 experiments demonstrated that while the model achieves out-of-sample predictive power on stationary synthetic data, fold-to-fold performance exhibits high variance ($\sigma = 19.08\%$) and raw accuracy degrades to trivial majority voting under regime bias. Real historical market candles and an ML backtesting bridge are currently absent in the repository, leading to a verdict of `INSUFFICIENT EVIDENCE — MORE DATA OR VALIDATION REQUIRED`.

---

# SECTION 1 — Executive Summary & Audit Readiness Verdict

The objective of `TASK-ML-005` was to determine whether the baseline tabular logistic regression model ([`ml/models/tabular_baseline.py`](../../../ml/models/tabular_baseline.py)), trained via purged walk-forward cross-validation ([`ml/training/walk_forward_trainer.py`](../../../ml/training/walk_forward_trainer.py)), genuinely generalizes to unseen data, and whether the system is ready for controlled financial backtesting.

### Audit Summary Table

| Audit Dimension | Status | Key Evidence / Code Reference |
| :--- | :---: | :--- |
| **1. Chronological Partitioning** | **VERIFIED** | `min_train_size`, `val_size`, `step_size` strictly chronological in [`ml/validation/walk_forward.py`](../../../ml/validation/walk_forward.py) and [`ml/validation/multi_symbol.py`](../../../ml/validation/multi_symbol.py). |
| **2. Final Holdout Isolation** | **VERIFIED (With Caveat)** | Holdout data is never fitted; transformed via frozen pipeline in [`ml/training/walk_forward_trainer.py`](../../../ml/training/walk_forward_trainer.py#L301-L323). Holdout timestamp validation against CV data is missing. |
| **3. Label Horizon Purging** | **VERIFIED** | Dynamic per-sample purging enforced (`label_end_time >= val_start`). Clean training sets never overlap validation windows. |
| **4. Preprocessing Fit Isolation** | **VERIFIED** | `pipeline.fit()` called strictly on `train_records` per fold. Non-train partitions raise `InvalidFitPartitionError`. |
| **5. Symbol & Market Separation** | **VERIFIED** | Identifiers (`symbol`, `symbol_id`, `market_id`) excluded from numerical scaling; per-symbol indices tracked in folds. |
| **6. Class Distribution Reporting** | **VERIFIED** | `FoldClassificationMetrics` explicitly records `train_class_counts` and `val_class_counts`. Single-class training raises fail-closed. |
| **7. Training-Only Majority Baseline** | **VERIFIED** | Majority class determined strictly from `y_train` in [`ml/models/tabular_baseline.py`](../../../ml/models/tabular_baseline.py#L191-L194) and evaluated on validation. |
| **8. Out-of-Sample Metric Calculation** | **VERIFIED** | Validation predictions generated exclusively on unseen validation partitions. |
| **9. Probability Calibration** | **PARTIAL / DISTORTED** | Brier score reported; Expected Calibration Error (ECE) is 9.60%. Probabilities in middle ranges ($0.30 - 0.60$) exhibit overconfidence. |
| **10. Market Session Semantics** | **VERIFIED** | Crypto 24/7 separated from PSX (Mon-Fri 09:30-15:30 PKT). Missing bars preserved without forward-filling. |
| **11. Historical Market Data** | **ABSENT** | Repository contains 0 historical candle files (`.csv`, `.parquet`, `.sqlite`). Only 12 sample predictions exist in `predictions.jsonl`. |
| **12. Financial Backtest Bridge** | **MISSING** | `backtesting/` evaluates rule-based signals on candles; no adapter exists to convert ML probabilities into `ExplainableSignal` or backtest trades. |

### Official Verdict

```
================================================================================
FINAL VERDICT: INSUFFICIENT EVIDENCE — MORE DATA OR VALIDATION REQUIRED
================================================================================
```

**Justification:**  
The statistical and temporal machinery of the ML pipeline (`PurgedWalkForwardSplitter`, `MultiSymbolWalkForwardSplitter`, `StatefulFeaturePipeline`, `TabularLogisticRegression`, `WalkForwardTrainer`) operates with zero data leakage and satisfies all temporal integrity constraints. However, **zero historical market candle datasets exist in the repository**, and **no bridge exists between ML model outputs and the backtesting engine**. Declaring the system "Ready for Backtest" would be false because neither the input market data nor the execution evaluation bridge currently exists.

---

# SECTION 2 — Audit Findings & Evaluation Integrity

### Finding F-01: Boolean Coercion Dropping Zero-Target Labels in `MultiSymbolAligner` (RESOLVED)
- **Severity:** Moderate (Evaluation Bug)
- **Component:** [`ml/validation/multi_symbol.py`](../../../ml/validation/multi_symbol.py#L371)
- **Description:** In `MultiSymbolAligner.align()`, target extraction for dictionary inputs was implemented as:
  ```python
  raw_target = item.get("target") or item.get("label")
  ```
  In Python, `0.0` evaluates as falsy. Consequently, when a sample had `target = 0.0`, `0.0 or None` evaluated to `None`. This caused all negative/downward directional labels (`0.0`) to be stripped, producing `target=None` and causing `WalkForwardTrainer` to fail with `InvalidLabelError: Fold 0: record 1 missing target 'target'`.
- **Resolution:** Replaced falsy boolean short-circuit with explicit `None` checks:
  ```python
  raw_target = item.get("target")
  if raw_target is None:
      raw_target = item.get("label")
  target = float(raw_target) if raw_target is not None else None
  ```
- **Verification:** Added `test_multi_symbol_aligner_dict_input_zero_target_preserved` in [`tests/ml/test_multi_symbol_alignment.py`](../../../tests/ml/test_multi_symbol_alignment.py). Test passes.

### Finding F-02: Missing Holdout Timestamp Chronology Validation in `WalkForwardTrainer`
- **Severity:** Low (Architectural Guard Omission)
- **Component:** [`ml/training/walk_forward_trainer.py`](../../../ml/training/walk_forward_trainer.py#L301-L323)
- **Description:** When `holdout_data` is passed to `trainer.train_and_evaluate(data, holdout_data=holdout_data)`, the trainer transforms and predicts on `holdout_data` using the final fold's pipeline and model. However, it does not explicitly verify that $\min(\mathcal{T}_{\text{holdout}}) > \max(\mathcal{T}_{\text{data}})$. If an evaluation script accidentally passes holdout data that overlaps with or precedes the cross-validation dataset, the evaluation would proceed without raising an error.
- **Recommendation:** Add an explicit chronology assertion verifying that holdout timestamps strictly follow the cross-validation dataset.

### Finding F-03: Probability Calibration Distortion from L2 Regularization & Class Priors
- **Severity:** Moderate (Statistical Modeling Limitation)
- **Component:** [`ml/models/tabular_baseline.py`](../../../ml/models/tabular_baseline.py) & [`ml/evaluation/classification_evaluator.py`](../../../ml/evaluation/classification_evaluator.py)
- **Description:** `TabularLogisticRegression` applies L2 regularization ($\lambda = 10^{-4}$ by default), which shrinks weight parameters toward zero and pulls output sigmoid probabilities toward $0.50$. In empirical testing (Experiment 4), the Expected Calibration Error (ECE) was **9.60%**. Predictions in the range $[0.20, 0.40]$ had an actual positive realization rate of only $10.0\%$, and predictions in $[0.40, 0.60]$ had an actual rate of $35.29\%$.
- **Impact:** Raw probabilities from `predict_proba()` cannot be treated as true probabilities of positive return and cannot be used directly for Kelly criterion or position sizing without post-hoc calibration (e.g. isotonic regression or Platt scaling).

### Finding F-04: Absence of Historical Candle Data and ML-to-Backtest Bridge
- **Severity:** High (Capability Blocker for Financial Backtesting)
- **Component:** `market_data/`, `data/`, `backtesting/`
- **Description:** The repository contains zero historical candle datasets. `data/validation/predictions.jsonl` contains 12 isolated prediction records without outcomes. Furthermore, [`backtesting/engine/runner.py`](../../../backtesting/engine/runner.py) accepts only `BacktestRequest` containing `Candle` objects and evaluates rule-based strategies (`RSIMACDRule`). No adapter exists to translate ML out-of-fold predictions into backtest trading decisions.

---

# SECTION 3 — Evaluation Methodology & Data Provenance

To evaluate the baseline model honestly without fabricating market performance, four reproducible empirical experiments were conducted using deterministic seeds:

```mermaid
flowchart TD
    subgraph Provenance ["Data Provenance & Setup"]
        Exp1["Exp 1: Single-Symbol AR Series<br/>(120 hourly bars, N=100 CV, N=20 Holdout)"]
        Exp2["Exp 2: Multi-Symbol Panel<br/>(BTC/USDT + ETH/USDT, 60 timestamps, N=120)"]
        Exp3["Exp 3: Regime Imbalance Tests<br/>(Balanced 29%, Bull 71%, Bear 10%)"]
        Exp4["Exp 4: Calibration Analysis<br/>(200 samples, 5-bin ECE decomposition)"]
    end

    subgraph Engines ["Tested Engines"]
        Splitter["PurgedWalkForwardSplitter / MultiSymbolSplitter"]
        Pipeline["StandardScalerPipeline (Train-Only Fit)"]
        Model["TabularLogisticRegression (L2 Ridge, Seed 42)"]
        Evaluator["compute_classification_metrics()"]
    end

    Exp1 --> Splitter
    Exp2 --> Splitter
    Exp3 --> Splitter
    Exp4 --> Pipeline

    Splitter --> Pipeline --> Model --> Evaluator
```

### Data Generation Parameters:
- **Synthetic AR Generation:** Feature momentum $M_t = 0.65 M_{t-1} + \epsilon_t$, volatility $V_t = 0.8 V_{t-1} + |\eta_t|$, and oscillator $O_t = \sin(t/5) + \xi_t$.
- **Target Label:** Binary forward return direction $y_t = \mathbb{I}(0.7 M_t - 0.3 V_t + 0.4 O_t + \beta + \nu_t > 0)$.
- **Time Representation:** Timezone-aware UTC datetimes with 1-hour step intervals.
- **Label Horizon:** Explicit $t_i + 1\text{h}$ with strict purging at validation boundaries.

---

# SECTION 4 — Out-of-Sample Empirical Results & Baseline Comparisons

### 4.1 Experiment 1: Single-Symbol Walk-Forward CV + Final Isolated Holdout
- **Dataset:** 120 hourly observations of BTC/USDT (CV samples: 0–99; Final Holdout: 100–119).
- **Configuration:** `min_train_size=35`, `val_size=15`, `step_size=15`, `n_folds=4`, `purge_overlap_strict=True`.

#### Per-Fold Empirical Results

| Metric | Fold 0 | Fold 1 | Fold 2 | Fold 3 | CV Mean | CV Std ($\sigma$) | Final Holdout |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Train Samples** | 34 | 49 | 64 | 79 | — | — | 79 (Fold 3 model) |
| **Val Samples** | 15 | 15 | 15 | 15 | 15.0 | 0.0 | **20** |
| **Purged Overlaps** | 1 | 1 | 1 | 1 | 1.0 | 0.0 | 0 |
| **Train Classes (0 / 1)** | 14 / 20 | 24 / 25 | 30 / 34 | 37 / 42 | — | — | 37 / 42 |
| **Val Classes (0 / 1)** | 10 / 5 | 5 / 10 | 8 / 7 | 6 / 9 | — | — | 11 / 9 |
| **Accuracy** | 0.4000 | 0.7333 | 0.9333 | 0.6667 | **0.6833** | **0.1908** | **0.6500** |
| **Balanced Accuracy** | 0.4000 | 0.6500 | 0.9286 | 0.6389 | **0.6544** | 0.1856 | **0.6515** |
| **Precision** | 0.2500 | 0.7500 | 1.0000 | 0.7000 | **0.6750** | 0.2681 | **0.6000** |
| **Recall (Sensitivity)** | 0.4000 | 0.9000 | 0.8571 | 0.7778 | **0.7337** | 0.1994 | **0.6667** |
| **Specificity** | 0.4000 | 0.4000 | 1.0000 | 0.5000 | **0.5750** | 0.2500 | **0.6364** |
| **F1 Score** | 0.3077 | 0.8182 | 0.9231 | 0.7368 | **0.6964** | 0.2361 | **0.6316** |
| **Majority Baseline Acc** | 0.3333 | 0.6667 | 0.4667 | 0.6000 | **0.5167** | 0.1258 | **0.4500** |
| **Majority Baseline F1** | 0.5000 | 0.8000 | 0.6364 | 0.7500 | **0.6716** | 0.1130 | **0.6207** |
| **Brier Score** | 0.3034 | 0.1979 | 0.1199 | 0.1672 | **0.1971** | 0.0673 | **0.2212** |
| **Log Loss** | 0.8346 | 0.6147 | 0.3909 | 0.4906 | **0.5827** | 0.1633 | **0.6333** |

#### Cumulative Cross-Validation Confusion Matrix
- **True Positives (TP):** 24
- **False Positives (FP):** 12
- **True Negatives (TN):** 17
- **False Negatives (FN):** 7
- **Pooled Out-of-Sample Accuracy:** $41 / 60 = 68.33\%$

#### Final Holdout Confusion Matrix (N = 20)
- **True Positives (TP):** 6
- **False Positives (FP):** 4
- **True Negatives (TN):** 7
- **False Negatives (FN):** 3
- **Holdout Accuracy:** $13 / 20 = 65.00\%$ (vs. Majority Baseline $45.00\%$)

#### Key Empirical Observations:
1. **Generalization Demonstrated:** On stationary AR data, the model out-performed the training majority baseline on 3 out of 4 CV folds and on the isolated holdout set ($65.0\%$ vs $45.0\%$).
2. **High Fold-to-Fold Volatility:** Fold accuracy swung from a low of $40.0\%$ (Fold 0) to a high of $93.3\%$ (Fold 2), resulting in a wide standard deviation ($\sigma = 19.08\%$). In Fold 0, the validation period suffered an abrupt regime reversal (validation had 10 zeros and 5 ones, whereas training was predominantly positive), demonstrating vulnerability to regime shifts.

---

### 4.2 Experiment 2: Multi-Symbol Panel Walk-Forward Evaluation
- **Dataset:** BTC/USDT and ETH/USDT observed across 60 contemporaneous timestamps (120 total samples).
- **Configuration:** `min_train_size=25` timestamps, `val_size=10` timestamps, `step_size=10` timestamps, `n_folds=3`.

| Fold Index | Overall Accuracy | Overall Balanced Acc | BTC/USDT Val Count | BTC Positive Fraction | ETH/USDT Val Count | ETH Positive Fraction |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fold 0** | 0.8000 | 0.7143 | 10 | 0.3000 | 10 | 0.3000 |
| **Fold 1** | 0.4000 | 0.4286 | 10 | 0.2000 | 10 | 0.4000 |
| **Fold 2** | **1.0000** | **0.5000** | 10 | **0.0000** | 10 | **0.0000** |
| **Aggregate** | **0.7333** ($\sigma = 0.2494$) | **0.5476** | 30 | 0.1667 | 30 | 0.2333 |

#### Critical Finding on Fold 2 Slicing:
In Fold 2, both BTC and ETH experienced zero positive labels in the validation window (`pos_fraction = 0.0`). The model predicted all zeros, achieving **100% raw accuracy**. However, the **balanced accuracy was exactly 50.0%** and **F1 was 0.0**. This empirical result underscores that raw accuracy in multi-symbol panels is misleading when entire validation slices lack directional balance.

---

### 4.3 Experiment 3: Class Imbalance & Trend Bias Assessment
Evaluated model performance across 3 distinct macroeconomic trend regimes (N=100 per regime):

| Regime Scenario | Overall Positive Ratio | Model Accuracy | Majority Baseline Acc | Balanced Accuracy | F1 Score | Beats Majority Baseline? |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Balanced Regime** ($\beta = 0.0$) | 29.0% | **77.78%** | 73.33% | 0.6667 | 0.4382 | **YES (+4.45%)** |
| **Strong Bull Bias** ($\beta = +0.8$) | 71.0% | **75.56%** | 57.78% | 0.7222 | 0.8177 | **YES (+17.78%)** |
| **Strong Bear Bias** ($\beta = -0.8$) | 10.0% | **91.11%** | 91.11% | **0.5000** | **0.0000** | **NO (Tied 0.00%)** |

#### Critical Finding on Trend Regimes:
In the bear-biased regime where only 10% of forward returns were positive, the majority baseline achieved 91.11% accuracy simply by predicting zero on every bar. The model matched this 91.11% accuracy, but achieved **0.0 F1 score and 50.0% balanced accuracy**. The model learned to predict zero universally, demonstrating zero discriminatory power.

---

### 4.4 Experiment 4: Probability Calibration & Reliability Analysis
Evaluated out-of-sample probability calibration on 80 validation samples using 5 equal probability bins:

```mermaid
xychart-beta
    title "Reliability Diagram: Predicted Probability vs Actual Positive Fraction"
    x-axis ["0.1074 (Bin 1)", "0.2963 (Bin 2)", "0.4813 (Bin 3)", "0.7068 (Bin 4)", "0.8728 (Bin 5)"]
    y-axis "Actual Positive Rate" 0.0 --> 1.0
    bar [0.1304, 0.1000, 0.3529, 0.7778, 0.9091]
    line [0.1074, 0.2963, 0.4813, 0.7068, 0.8728]
```

#### Calibration Table (5 Probability Bins)

| Bin Interval | Sample Count | Mean Pred Prob ($\bar{p}$) | Actual Positive Fraction ($\bar{y}$) | Absolute Calibration Error $|\bar{p} - \bar{y}|$ |
| :---: | :---: | :---: | :---: | :---: |
| **$[0.0, 0.2]$** | 23 | 0.1074 | 0.1304 | 0.0231 (Well-calibrated) |
| **$[0.2, 0.4]$** | 20 | 0.2963 | 0.1000 | **0.1963 (Overconfident)** |
| **$[0.4, 0.6]$** | 17 | 0.4813 | 0.3529 | **0.1284 (Overconfident)** |
| **$[0.6, 0.8]$** | 9 | 0.7068 | 0.7778 | 0.0710 (Moderate error) |
| **$[0.8, 1.0]$** | 11 | 0.8728 | 0.9091 | 0.0363 (Well-calibrated) |

- **Brier Score:** 0.1456
- **Expected Calibration Error (ECE):** **9.60%**
- **Interpretation:** While extreme tail predictions ($<0.20$ and $>0.80$) are well-calibrated (error $<3.6\%$), predictions in the uncertain region ($0.20 - 0.60$) suffer from substantial overconfidence ($12.8\% - 19.6\%$).

---

# SECTION 5 — Holdout Isolation & Leakage Prevention Verification

Verification of the 5 anti-leakage invariants:

1. **Chronological Partition Disjointness:** Verified via `PurgedWalkForwardSplitter.validate_fold_leakage()`:
   $$\max(\mathcal{T}_{\text{train}}) < \min(\mathcal{T}_{\text{val}}) < \min(\mathcal{T}_{\text{holdout}})$$
2. **Dynamic Label Purging:** For every fold, candidate training samples where $t_i + H_i > T_{\text{val\_start}}$ are purged. In Experiment 1, exactly 1 overlapping observation was purged per fold.
3. **Preprocessing Isolation:** In [`tests/ml/test_multi_symbol_alignment.py`](../../../tests/ml/test_multi_symbol_alignment.py) (`test_future_data_leakage_validation_outlier_isolation`), injecting extreme outliers ($10^9$) into validation partitions verified that fitted feature means, standard deviations, and provenance hashes of the training pipeline remained bit-for-bit invariant.
4. **Model Parameter Isolation:** Model weights are initialized and fitted strictly from `x_train, y_train` on each fold; no parameter updates or weight warm-starts cross fold boundaries.
5. **No Final Holdout Contamination:** In `WalkForwardTrainer.train_and_evaluate()`, `holdout_data` is only touched after all CV folds have completed.

---

# SECTION 6 — Financial-Evaluation Readiness & Missing Prerequisites

> [!CAUTION]
> **Directional classification accuracy does NOT equal trading profitability.**

A detailed gap analysis between the existing ML prediction architecture and the backtesting engine ([`backtesting/engine/runner.py`](../../../backtesting/engine/runner.py)) revealed 5 missing prerequisites:

```mermaid
flowchart LR
    subgraph ML_Stack ["Current ML Layer (Phase 2)"]
        Pred["ML Output: P(y=1|x) & Direction {BUY, SELL}"]
    end

    subgraph Missing_Bridge ["MISSING PREREQUISITES"]
        B1["1. ML-to-Signal Bridge Adapter"]
        B2["2. Price Targets & Stop Loss Calculator"]
        B3["3. Probability Sizing / Risk Allocator"]
        B4["4. Real Historical Candle Dataset"]
    end

    subgraph Backtest_Engine ["Current Backtesting Layer (Phase 1)"]
        Req["BacktestRequest (Candles + Evaluator)"]
        Exec["Runner: Cash, Slippage, Fees, Fills"]
        Pnl["Metrics: Equity, Drawdown, Sharpe"]
    end

    Pred -.-> B1
    B1 -.-> B2
    B2 -.-> B3
    B4 -.-> Req
    B3 -.-> Req
    Req --> Exec --> Pnl
```

### Missing Prerequisites Breakdown:

1. **Missing ML Signal Evaluator Adapter:**
   - [`backtesting/engine/signal_evaluator.py`](../../../backtesting/engine/signal_evaluator.py) evaluates `RSIMACDRule` or accepts a custom callable `strategy_evaluator(candles, market_id, bar_index, strategy_version, config_hash) -> ExplainableSignal | None`.
   - No adapter exists to invoke `model.predict_proba()` or `model.predict()` from within the candle-driven backtesting loop.
2. **Missing Price Targets and Invalidation Rules:**
   - Backtest execution requires an [`ExplainableSignal`](../../../models/signal.py) carrying `target_price`, `invalidation_price`, and risk bindings to evaluate stop-loss fills and take-profit exits.
   - `TabularLogisticRegression` outputs only binary directional labels ($0$ or $1$) and scalar probabilities; it does not calculate price targets or ATR-based stop levels.
3. **Missing Probability-to-Position Sizing Bridge:**
   - The backtester sizes positions using fixed fractional capital or quantity caps. No mechanism maps continuous model probabilities $P(y=1)$ into position sizing.
4. **Missing Historical Market Candles:**
   - Zero historical candles exist in `data/` or `market_data/`. Without candles, `BacktestRequest` cannot be constructed.
5. **Import Boundary Restrictions:**
   - Per `ARCHITECTURE_RULES.md` and `pyproject.toml`, `ml` is strictly forbidden from importing `backtesting` or `execution`. Any integration bridge must reside in a higher layer (e.g. `backtesting/adapters/` or a dedicated strategy evaluator).

---

# SECTION 7 — Changed Files & Regression Testing Evidence

### 1. Changed Files
- **[`ml/validation/multi_symbol.py`](../../../ml/validation/multi_symbol.py):** Fixed falsy `0.0` target evaluation in dictionary input parsing (lines 329–331 and lines 373–375).
- **[`tests/ml/test_multi_symbol_alignment.py`](../../../tests/ml/test_multi_symbol_alignment.py):** Added unit test `test_multi_symbol_aligner_dict_input_zero_target_preserved`.

### 2. Test Execution Evidence
Commands executed using `.venv\Scripts\python.exe` (Python 3.14.7):

- **New Regression Test:**
  `pytest tests/ml/test_multi_symbol_alignment.py -v`
  **Result:** 13 passed in 2.92s.
- **Full ML Suite:**
  `pytest tests/ml -v`
  **Result:** 76 passed in 2.65s.
- **Combined ML + Prediction Validation + Backtesting Hardening:**
  `pytest tests/ml tests/prediction_validation tests/backtesting/test_backtest_hardening.py -v`
  **Result:** **115 passed in 8.77s (0 failures, 0 errors)**.

### 3. Static Analysis
- `ruff check ml tests/ml`: Passed with 0 errors.
- `ruff format --check ml tests/ml`: Passed (50 files checked, 0 changes needed).
- `mypy ml/validation/multi_symbol.py ml/training/walk_forward_trainer.py tests/ml/test_multi_symbol_alignment.py --follow-imports=silent`: Passed (0 issues found).

---

# SECTION 8 — Static Code Analysis, Coverage & Governance Sync

- **Safety Flags:**
  - `LIVE_TRADING_ENABLED = False` (Confirmed in [`config/settings.py`](../../../config/settings.py)).
  - `PAPER_TRADING_ENABLED = False` (Confirmed in [`config/settings.py`](../../../config/settings.py)).
  - PMEX connector remains bypassed.
- **Git Preservation:**
  - Zero pre-existing modified or untracked files were deleted, reset, stashed, or committed.
- **TIOS Governance:**
  - `python scripts/sync_tios_status.py`: Executed cleanly.
  - `python scripts/validate_tios.py`: Confirmed 0 errors and 0 warnings.

---

# SECTION 9 — Remaining Blockers & Next Steps

### Blockers Before a Controlled Research Backtest Can Be Authorized:
1. **Blocker 1 (Data):** Ingestion of authenticated, verified historical candle data (OHLCV) covering targeted PSX and Crypto Spot symbols across at least 1,000 bars.
2. **Blocker 2 (Feature Engineering):** Pipeline to compute technical indicators (RSI, MACD, ATR, volume profile) point-in-time from historical candles without look-ahead bias.
3. **Blocker 3 (ML Signal Evaluator Bridge):** Implementation of an adapter conforming to `strategy_evaluator` callable signature in `backtesting/engine/signal_evaluator.py`, allowing the backtest runner to generate trading orders from ML model predictions.
4. **Blocker 4 (Calibration & Risk Sizing):** Implementation of probability thresholding (e.g. only trade if $P(y=1) > 0.65$) and stop-loss / take-profit calculation from candle volatility (ATR).

---

# SECTION 10 — Final Readiness Verdict

```
================================================================================
FINAL VERDICT: INSUFFICIENT EVIDENCE — MORE DATA OR VALIDATION REQUIRED
================================================================================
```

The mathematical architecture, temporal splitting, and leakage controls of the ML framework are thoroughly validated and sound. However, because no historical market datasets exist in the repository and no ML-to-backtest evaluation adapter has been implemented, there is insufficient evidence to evaluate market generalization or financial profitability. Controlled research backtesting must remain gated until historical market data and the signal bridge are delivered in subsequent tasks.
