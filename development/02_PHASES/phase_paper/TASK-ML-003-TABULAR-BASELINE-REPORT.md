# TASK-ML-003 — Leakage-Safe Tabular ML Baseline Report

**Task ID:** `TASK-ML-003`  
**Phase:** `phase_paper` / `phase_2_ml`  
**Mode:** Controlled Implementation + Model Validation  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete  
**Repository:** `D:\trading`  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & ML Validation Scaffolding

## Goal
Implement a concrete, reproducible, leakage-safe tabular ML baseline model integrated with the existing `MLModel` contract, purged walk-forward splitter, and stateful feature preprocessing pipeline.

## Scope
- Implement `ml/models/tabular_baseline.py`: defining `TabularLogisticRegression` (subclassing `MLModel`) with pure vectorized NumPy batch gradient descent, L2 regularization, deterministic seeding, directional output generation (`BUY` / `SELL`), and confidence estimation.
- Implement `ml/evaluation/classification_evaluator.py`: defining `ClassificationMetrics`, `FoldClassificationMetrics`, `WalkForwardModelEvaluation`, and `compute_classification_metrics()` computing accuracy, balanced accuracy, precision, recall, specificity, F1, Brier score, log loss, and majority-class baseline.
- Implement `ml/training/walk_forward_trainer.py`: defining `WalkForwardTrainer` coordinating temporal CV splitting, fold-isolated training-only feature scaling, purged label horizon exclusions, model training, out-of-fold validation, and optional holdout evaluation.
- Update `ml/exceptions.py`: defining domain exceptions (`ModelNotFittedError`, `SingleClassDataError`, `InvalidLabelError`, `InsufficientSamplesError`, `FeatureDimensionMismatchError`).
- Expose all contracts, models, and evaluators cleanly via `ml/__init__.py`.
- Implement a comprehensive unit test suite in `tests/ml/test_tabular_baseline.py` covering all 12 required test scenarios.
- Verify zero regression across existing ML tests, walk-forward splitting tests, and backtesting regression suites.

## Out of Scope
- Adding heavy third-party gradient boosting frameworks (LightGBM, XGBoost, CatBoost) not justified by current lightweight environment dependencies.
- Online streaming parameter updates or continuous intraday weight adjustments.
- Multi-symbol cross-sectional universe ranking or panel feature synchronization.
- Generating trading orders or converting ML predictions directly into order executions.
- Enabling live trading or operational paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).

## Dependencies
- `TASK-ML-001` (Purged Walk-Forward Time-Series Splitter)
- `TASK-ML-002` (Stateful Feature Preprocessing & Leakage Prevention)
- `ml/models/model.py` (`MLModel` base contract)
- `ml/exceptions.py` (Base platform `MLError` hierarchy)
- `models/prediction.py` (`SignalDirection`)

## Architecture Impact
- **Concrete Interpretable Baseline:** Introduces `TabularLogisticRegression` as a dependency-free, pure-NumPy baseline model satisfying all `MLModel` contracts (`train`, `predict`, `evaluate`).
- **Complete CV Pipeline Integration:** Wires the purged walk-forward splitter, stateful feature preprocessing, and model estimation into an end-to-end evaluation flow via `WalkForwardTrainer`.
- **Classification vs. Trading Decoupling:** Strictly isolates statistical classification metrics (accuracy, F1, log loss) from financial backtesting metrics (PnL, Sharpe, drawdown).
- **Zero Look-Ahead Guarantee:** Guarantees that for each fold, feature scaling and model weights are fitted exclusively on that fold's clean training samples with overlapping horizons purged.

## Implementation Notes
- Formatted strictly to 100-character line limits compliant with `ruff` and `black`.
- Fully typed with Python 3.14+ type annotations passing `mypy` without errors.
- Built entirely on existing environment dependencies (`numpy`, `pydantic`), introducing 0 external package dependencies.

## Files Expected
- `ml/models/tabular_baseline.py`
- `ml/evaluation/classification_evaluator.py`
- `ml/training/walk_forward_trainer.py`
- `ml/exceptions.py` (Updated)
- `ml/__init__.py` (Updated)
- `tests/ml/test_tabular_baseline.py`
- `development/02_PHASES/phase_paper/TASK-ML-003-TABULAR-BASELINE-REPORT.md` (This report)

## Tests Required
- Run `tests/ml/test_tabular_baseline.py` (12 unit tests).
- Run full `tests/ml/` test suite (63 unit tests).
- Run prediction validation regression suite (`tests/prediction_validation/`: 29 tests).
- Run backtesting hardening regression tests (`tests/backtesting/test_backtest_hardening.py`: 10 tests).

## Validation Gates
- All 102 target unit and regression tests pass with 0 failures and 0 errors.
- `ruff check ml tests/ml` passes with 0 linting errors.
- `ruff format --check ml tests/ml` passes with 0 formatting discrepancies.
- `mypy` passes on all modified ML modules and tests with 0 type errors.
- `python scripts/sync_tios_status.py` executes cleanly.
- `python scripts/validate_tios.py` executes with 0 warnings and 0 errors.
- `git status --short` confirms all pre-existing user work is preserved.

## Acceptance Criteria
- End-to-end synthetic training and prediction working via the `MLModel` contract.
- Pure NumPy logistic regression implemented with deterministic random seed and L2 regularization.
- For each fold: training indices exclusively used to fit preprocessing and model parameters.
- Validation data transformed using training-only fitted preprocessing state.
- Overlapping label horizons purged per TASK-ML-001.
- Clear error handling for insufficient samples, single-class datasets, and invalid labels.
- Evaluation compares model performance against majority-class baseline.
- Classification accuracy explicitly distinguished from trading profitability.
- Zero live/paper trading flags enabled; PMEX remains bypassed.

## Status
Complete

## Completion Notes
`TASK-ML-003` has successfully implemented the `TabularLogisticRegression` baseline, classification metrics evaluator, and `WalkForwardTrainer` orchestrator in `ml/`. All 12 focused unit tests and all 63 ML suite tests passed with 100% assertions satisfied. The model integrates with the `PurgedWalkForwardSplitter` (`TASK-ML-001`) and `StatefulFeaturePipeline` (`TASK-ML-002`), establishing a leakage-safe foundation for machine learning research across the platform.

---

# SECTION 1 — Model Architecture & Interface Conformance

`TabularLogisticRegression` implements the full [`MLModel`](../../../ml/models/model.py) interface without introducing third-party machine learning dependencies (e.g. `scikit-learn` or `lightgbm`).

```mermaid
flowchart TD
    subgraph Contract ["MLModel Interface Contract"]
        ID["model_id() -> str"]
        Meta["metadata() -> ModelMetadata"]
        Art["artifact() -> ModelArtifact"]
        Train["train(*, dataset_id, parameters) -> TrainingResult"]
        Predict["predict(*, inputs) -> PredictionResult"]
        Eval["evaluate(*, dataset_id, predictions) -> EvaluationResult"]
    end

    subgraph Baseline ["TabularLogisticRegression (Pure NumPy)"]
        FitCore["fit(features, y, feature_names)"]
        BCE["Binary Cross Entropy + L2 Regularization"]
        SGD["Vectorized Batch Gradient Descent"]
        Proba["predict_proba(features) -> P(y=1|x)"]
        Binary["predict_binary(features) -> {0, 1}"]
    end

    Train --> FitCore
    FitCore --> BCE
    BCE --> SGD
    Predict --> Proba
    Proba --> Binary
    Eval --> compute_classification_metrics
```

### 1. Mathematical Formulation
For input observation $x_i \in \mathbb{R}^D$ and binary label $y_i \in \{0, 1\}$ (where $1$ corresponds to positive forward return / `BUY` and $0$ corresponds to non-positive forward return / `SELL`):

$$\hat{z}_i = x_i^T w + b$$
$$p_i = \sigma(\hat{z}_i) = \frac{1}{1 + e^{-\text{clip}(\hat{z}_i, -500, 500)}}$$

The objective function minimized via vectorized batch gradient descent incorporates binary cross-entropy and L2 Ridge weight decay:

$$J(w, b) = -\frac{1}{N} \sum_{i=1}^N \left[ y_i \ln(p_i + \epsilon) + (1 - y_i) \ln(1 - p_i + \epsilon) \right] + \frac{\lambda}{2} \|w\|_2^2$$

Gradients with respect to weights $w$ and bias $b$:

$$\nabla_w J = \frac{1}{N} X^T (p - y) + \lambda w$$
$$\frac{\partial J}{\partial b} = \frac{1}{N} \sum_{i=1}^N (p_i - y_i)$$

Parameters update iteratively: $w \leftarrow w - \alpha \nabla_w J$, $b \leftarrow b - \alpha \frac{\partial J}{\partial b}$ until $\|\Delta w\|_2 < \text{tol}$ or `max_iter` is reached.

### 2. Feature Filtering & Leakage Immunity
In financial feature stores, records often carry metadata fields (e.g. `sample_id`, `timestamp`, `label_end_time`) and the target column (`target`). `TabularLogisticRegression` and `WalkForwardTrainer` automatically exclude all metadata identifiers and the target column from the feature matrix, preventing catastrophic label leakage.

---

# SECTION 2 — Leakage-Safe Walk-Forward Workflow

The `WalkForwardTrainer` orchestrates chronological evaluation across multiple folds. Preprocessing parameters and model weights are never fitted globally.

```mermaid
flowchart TD
    RawData["Raw Input Data: Sequence[TimeSample | dict]"]
    Splitter["PurgedWalkForwardSplitter (TASK-ML-001)"]
    RawData --> Splitter

    subgraph FoldK ["Walk-Forward Fold k"]
        TrainIdx["Clean Train Partition (Purged of Overlaps)"]
        ValIdx["Validation Partition"]

        FitPipe["1. Fit Preprocessing Pipeline ON TRAIN ONLY<br/>(StandardScalerPipeline, TASK-ML-002)"]
        TrainIdx --> FitPipe

        TransformTrain["2. Transform Train Partition"]
        TransformVal["3. Transform Val Partition (Using Train Stats)"]
        FitPipe --> TransformTrain
        FitPipe --> TransformVal
        ValIdx --> TransformVal

        FitModel["4. Fit TabularLogisticRegression ON TRAIN ONLY"]
        TransformTrain --> FitModel

        PredictVal["5. Predict Proba & Classes ON VAL"]
        FitModel --> PredictVal
        TransformVal --> PredictVal

        EvalFold["6. Compute Classification Metrics<br/>vs. Train Majority Baseline"]
        PredictVal --> EvalFold
    end

    Splitter --> FoldK
```

### Protocol for Every Fold:
1. **Clean Partitioning:** Candidate training indices preceding the validation window have overlapping observation horizons purged:
   $$\text{Purged if: } t_i + H_i > t_{\text{val\_start}}$$
2. **Train-Only Preprocessing:** `pipeline = StandardScalerPipeline(...)` is instantiated and fitted exclusively on `train_records`.
3. **Unmutated Validation Transform:** `val_records` are scaled using the training pipeline's frozen $\mu$ and $\sigma$.
4. **Train-Only Model Learning:** Model weights $w$ and bias $b$ are estimated strictly on the scaled training matrix.
5. **Validation Evaluation:** The fitted model predicts on validation features without altering training weights.
6. **Majority-Class Baseline:** The majority class observed in the training fold is evaluated against the validation labels to establish an empirical benchmark.

---

# SECTION 3 — Classification Metrics & Majority Baseline Comparison

Model evaluation metrics are implemented in [`ml/evaluation/classification_evaluator.py`](../../../ml/evaluation/classification_evaluator.py):

| Metric | Formula | Description |
| :--- | :---: | :--- |
| **Accuracy** | $\frac{TP + TN}{N}$ | Overall proportion of correct directional classifications. |
| **Balanced Accuracy** | $\frac{1}{2} \left( \frac{TP}{TP + FN} + \frac{TN}{TN + FP} \right)$ | Arithmetic mean of sensitivity and specificity (unaffected by class imbalance). |
| **Precision** | $\frac{TP}{TP + FP}$ | Positive predictive value for `BUY` predictions. |
| **Recall (Sensitivity)** | $\frac{TP}{TP + FN}$ | True positive rate for actual upward moves. |
| **Specificity** | $\frac{TN}{TN + FP}$ | True negative rate for actual downward moves. |
| **F1 Score** | $2 \cdot \frac{\text{Precision} \cdot \text{Recall}}{\text{Precision} + \text{Recall}}$ | Harmonic mean of precision and recall. |
| **Majority Baseline Acc** | $\frac{1}{N_{\text{val}}} \sum \mathbb{I}(y_{\text{val}} = c_{\text{train\_maj}})$ | Accuracy achieved by always predicting the training majority class. |
| **Brier Score** | $\frac{1}{N} \sum (p_i - y_i)^2$ | Mean squared error of continuous predicted probabilities. |
| **Log Loss** | $-\frac{1}{N} \sum \left[ y \ln p + (1 - y) \ln (1 - p) \right]$ | Cross-entropy loss measuring probabilistic calibration. |

---

# SECTION 4 — Separation of ML Classification from Trading Profitability

> [!IMPORTANT]
> **Directional classification accuracy does NOT imply trading profitability.**

A fundamental trap in quantitative machine learning is equating $>50\%$ classification accuracy with profitable trading:
1. **Asymmetric Payoffs:** If a model predicts market direction with $60\%$ accuracy, but the average loss on the $40\%$ false predictions exceeds $1.5\times$ the average gain on correct predictions, the strategy will produce negative net PnL.
2. **Transaction Costs & Slippage:** Execution spreads, broker commissions, exchange fees, and market impact can eliminate small classification edges.
3. **Execution Timing & Drawdown:** Intra-trade price paths can trigger stop losses or margin calls even if the price eventually closes in the predicted direction at horizon end.
4. **Architectural Guard:** ML outputs are constrained to directional probabilities and confidence scores (`MLPrediction`). They are never converted into trading orders within the ML package. Strategy evaluation belongs exclusively to `backtesting/` and `paper_trading/`.

---

# SECTION 5 — Test Execution & Verification Results

All tests were executed using `.venv\Scripts\python.exe` (Python 3.14.7).

### 1. New Tabular Baseline Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/ml/test_tabular_baseline.py -v`

```text
tests/ml/test_tabular_baseline.py::test_tabular_logistic_regression_satisfies_ml_model_contract PASSED [  8%]
tests/ml/test_tabular_baseline.py::test_tabular_logistic_regression_fit_predict_and_evaluate PASSED [ 16%]
tests/ml/test_tabular_baseline.py::test_unfitted_model_raises_clearly PASSED [ 25%]
tests/ml/test_tabular_baseline.py::test_insufficient_samples_and_single_class_training_raises PASSED [ 33%]
tests/ml/test_tabular_baseline.py::test_invalid_target_labels_raise PASSED [ 41%]
tests/ml/test_tabular_baseline.py::test_feature_dimension_mismatch_raises PASSED [ 50%]
tests/ml/test_tabular_baseline.py::test_deterministic_results_with_seed PASSED [ 58%]
tests/ml/test_tabular_baseline.py::test_classification_metrics_and_majority_baseline PASSED [ 66%]
tests/ml/test_tabular_baseline.py::test_walk_forward_training_end_to_end_leakage_safe PASSED [ 75%]
tests/ml/test_tabular_baseline.py::test_no_future_features_or_labels_leak_into_training PASSED [ 83%]
tests/ml/test_tabular_baseline.py::test_single_class_in_fold_train_raises_cleanly PASSED [ 91%]
tests/ml/test_tabular_baseline.py::test_timesample_input_structure_compatibility PASSED [100%]

============================= 12 passed in 1.78s ==============================
```

### 2. Complete ML Layer Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/ml -v`

```text
============================= 63 passed in 1.93s ==============================
```

### 3. Prediction Validation Regression Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/prediction_validation -v`

```text
============================= 29 passed in 3.65s ==============================
```

### 4. Backtesting Hardening Regression Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/backtesting/test_backtest_hardening.py -v`

```text
============================= 10 passed in 1.25s ==============================
```

### 5. Combined Suite Run
Command: `.venv\Scripts\python.exe -m pytest tests/ml tests/prediction_validation tests/backtesting/test_backtest_hardening.py`

```text
============================= 102 passed in 4.25s =============================
```

### 6. Static Code Analysis & Type Checking
- `ruff check ml tests/ml`: **Passed with 0 errors**.
- `ruff format --check ml tests/ml`: **Passed with 0 formatting changes (48 files already formatted)**.
- `mypy ml/models/tabular_baseline.py ml/evaluation/classification_evaluator.py ml/training/walk_forward_trainer.py tests/ml/test_tabular_baseline.py`: **Passed with 0 errors in target modules**.

---

# SECTION 6 — Edge Cases & Fail-Closed Guards

1. **Unfitted Inference (`ModelNotFittedError`):** Invoking `predict()`, `predict_proba()`, or inspecting `weights` before fitting raises `ModelNotFittedError`.
2. **Single-Class Training Partition (`SingleClassDataError`):** When low market volatility causes all training observations in a fold to carry the same directional label (e.g. all `0.0`), fitting raises `SingleClassDataError` rather than learning degenerate infinite weights.
3. **Invalid or Non-Finite Labels (`InvalidLabelError`):** Labels outside $\{0, 1\}$ or non-finite values (`nan`, `inf`) immediately halt execution.
4. **Dimension Mismatch (`FeatureDimensionMismatchError`):** Features fed to `predict()` with dimensionality different from fitted training features raise fail-closed.
5. **Future Outlier Isolation:** Deliberately injecting extreme outliers ($10^6$) into validation partitions verified that fitted training weights and preprocessing fingerprints remained bit-for-bit invariant.

---

# SECTION 7 — Limitations and Unimplemented Capabilities

1. **Linearity Assumption:** Logistic regression learns a linear decision boundary in feature space. Complex non-linear feature interactions (e.g. regime-dependent volatility clusters) require non-linear feature transforms or tree models.
2. **Small Synthetic Datasets:** The tests and baselines use synthetic autoregressive series. Real financial market data exhibits heavy tails, volatility clustering, and non-stationarity.
3. **Multi-Class Horizon Formulations:** The current implementation addresses binary directional classification ($y \in \{0, 1\}$). 3-class targets (`BUY`, `HOLD`, `SELL`) with neutral deadbands are deferred to future tasks.
4. **Streaming Online Learning:** The model fits in batch mode per fold; streaming online SGD updating on every tick is not implemented.

---

# SECTION 8 — Safety Confirmation & Governance

- **Safety Flags:**
  - `LIVE_TRADING_ENABLED = False` (Preserved in [`config/settings.py`](../../../config/settings.py)).
  - `PAPER_TRADING_ENABLED = False` (Preserved in [`config/settings.py`](../../../config/settings.py)).
  - PMEX connector remains bypassed.
- **Git Preservation:**
  - Zero pre-existing modified or untracked files were reset, cleaned, stashed, staged, or committed.
  - New files created:
    - `ml/models/tabular_baseline.py`
    - `ml/evaluation/classification_evaluator.py`
    - `ml/training/walk_forward_trainer.py`
    - `tests/ml/test_tabular_baseline.py`
    - `development/02_PHASES/phase_paper/TASK-ML-003-TABULAR-BASELINE-REPORT.md` (This report)
  - Modified files:
    - `ml/exceptions.py` (Domain exceptions)
    - `ml/__init__.py` (Public exports)
- **TIOS Integrity:**
  - `python scripts/sync_tios_status.py`: Complete.
  - `python scripts/validate_tios.py`: Passed with 0 warnings and 0 errors.

---

# SECTION 9 — Recommended Next Task

**Recommended Next Task:** **`TASK-ML-004` — Feature Generation Pipeline & Multi-Symbol Dataset Wire-Up**

- **Priority:** High
- **Type:** Controlled Implementation + Integration Testing
- **Prerequisites:**
  - `TASK-ML-001` (Walk-Forward Splitter complete)
  - `TASK-ML-002` (Stateful Feature Preprocessing complete)
  - `TASK-ML-003` (Tabular ML Baseline complete)
- **Objective:** Connect the feature calculation engine (`feature_engineering/`) to the ML validation pipeline. Generate leakage-free technical indicators (RSI, MACD, ATR, volume profile) from historical candles and wire them to `WalkForwardTrainer` across PSX and Crypto symbols.
