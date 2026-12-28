# TASK-BACKTEST-006A — ML Walk-Forward Validation Readiness Audit Report (READ-ONLY)

**Task ID:** `TASK-BACKTEST-006A`  
**Phase:** `phase_paper` / `phase_backtest`  
**Mode:** Strict Read-Only Audit  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete  
**Audit Target:** Machine Learning, Feature Engineering, Prediction Validation, and Backtest Signal Pipeline  
**Repository:** `D:\trading`  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & Backtesting Verification

## Goal
Conduct an independent, evidence-based, read-only audit of the existing machine learning architecture, feature engineering pipelines, prediction outcome validation contracts, and backtest-signal integration in `D:\trading`. Design a leakage-safe, chronological walk-forward validation framework before concrete ML models (e.g., LightGBM, XGBoost, Random Forest) or multi-symbol cross-sectional features are implemented.

## Scope
- Static source-code inspection of `ml/`, `feature_engineering/`, `feature_store/`, `training_pipeline/`, `prediction_validation/`, `signal_engine/`, `strategy_builder/`, and `backtesting/`.
- Answer the 12 specific architectural and leakage questions regarding concrete models, timestamps, feature engineering, chronological train/val/test splitting, overlapping labels, purging/embargo mechanisms, model selection, missing data, metrics, multi-symbol alignment, and market-specific assumptions.
- Design a formal, mathematically rigorous walk-forward validation framework (expanding vs. rolling windows, purging formula, embargo period, and leakage detection tests).
- Define a staged, minimal-scope implementation roadmap for subsequent ML development.
- Maintain strict read-only safety: zero modifications to platform source code, tests, configurations, or historical datasets.

## Out of Scope
- Modifying or implementing production ML models or feature engineering code.
- Training, retraining, or executing production machine learning models.
- Enabling live trading or paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).
- Connecting to external exchange APIs or brokers; PMEX remains bypassed.
- Modifying protected YAML configurations, environment variables, or database records.

## Dependencies
- `TASK-PAPER-027` (Backtesting & Strategy Evaluation Audit)
- `TASK-BACKTEST-004` (Backtesting Hardening + Regression Verification)
- `TASK-BACKTEST-005` (Backtesting Hardening Verification Audit)
- `VALIDATION-001` through `VALIDATION-004` (Prediction Outcome Validation Foundation & Durable Storage)
- `STRATEGY-001` (Deterministic Rule-Based Strategy Builder Foundation)

## Architecture Impact
- **Read-Only Invariant:** This audit makes zero changes to production code or tests.
- **Architectural Boundary Identification:** Identifies that `ml/` currently contains abstract scaffolding (`MLModel`, `Trainer`, `Evaluator`, `FeaturePipeline`) without concrete trainable algorithms or time-series cross-validation splitters.
- **Leakage Surface Identification:** Highlights that `signal_engine/validation/prediction_bridge.py` produces multi-horizon records (`1h`, `4h`, `24h`) that have substantial temporal overlap across adjacent bars, creating severe serial correlation and look-ahead risks if used as ML training labels without purging.

## Implementation Notes
- The audit was executed via static code analysis, abstract syntax tree tracing, dependency graph inspection, and isolated test execution using `.venv\Scripts\python.exe` (Python 3.14.7).
- Verified test suite baselines: `tests/ml` (26 unit tests passed) and `tests/prediction_validation` + `tests/signal_engine` validation tests (39 tests passed).
- Zero git modifications or unstaged edits were introduced by this audit.

## Files Expected
- `development/02_PHASES/phase_paper/TASK-BACKTEST-006A-ML-VALIDATION-READINESS-REPORT.md` (This audit report)

## Tests Required
- Re-run existing ML unit tests: `.venv\Scripts\python.exe -m pytest tests/ml -v` (26 tests).
- Re-run prediction validation and signal bridge tests: `.venv\Scripts\python.exe -m pytest tests/prediction_validation tests/signal_engine/test_prediction_bridge.py tests/signal_engine/test_evaluation_runner.py -v` (39 tests).
- Confirm 100% test pass rate with 0 failures, 0 errors, and 0 warnings.

## Validation Gates
- All 65 inspected tests pass cleanly without errors.
- `git status --short` confirms no source code, tests, or configurations were modified.
- Safety flags remain strictly enforced (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`, PMEX bypassed).
- `python scripts/sync_tios_status.py` executes successfully.
- `python scripts/validate_tios.py` passes with 0 warnings and 0 errors.

## Acceptance Criteria
- Complete, evidence-grounded answers to all 12 audit questions with exact file and line references.
- Identification of all potential look-ahead leakage vectors in feature preprocessing, label generation, and cross-validation splitting.
- Detailed design of a Purged Walk-Forward Time-Series Splitter with explicit mathematical formulations for purging ($H$) and embargo ($E$).
- Clear staged roadmap recommending the immediate next task (`TASK-ML-001`).

## Status
Complete

## Completion Notes
TASK-BACKTEST-006A completed an exhaustive, evidence-based audit of the ML, feature engineering, and prediction validation architecture. The existing pipeline possesses robust abstract contracts and look-ahead-guarded outcome validation, but completely lacks concrete trainable models, stateful feature fitting (`fit` vs. `transform`), and time-series cross-validation splitting. All 12 audit questions are answered with exact line citations, a mathematically sound walk-forward validation framework is specified, and `TASK-ML-001` is formally defined as the next required step.

---

# SECTION 1 — Executive Summary

The trading platform currently possesses a well-structured set of **abstract interfaces** and **domain contracts** for machine learning:
1. `ml/models/model.py`: Defines the `MLModel(ABC)` interface (`train`, `predict`, `evaluate`).
2. `ml/training/trainer.py`: Defines the `Trainer(ABC)` interface and `InMemoryTrainer` execution coordinator.
3. `ml/features/feature_pipeline.py`: Defines the `FeaturePipeline(ABC)` interface.
4. `prediction_validation/`: Provides durable, write-isolated prediction tracking (`PredictionRecord`) and deterministic outcome evaluation (`evaluate_prediction_outcome`) with explicit look-ahead guards (`safe_candles = [c for c in raw_candles if c.timestamp <= eval_as_of]`).
5. `signal_engine/ml/attach.py`: Provides type-safe injection of `MLPrediction` into signal assembly requests.

However, from the standpoint of **trainable machine learning and walk-forward validation**, the platform is in an **early scaffolding state**:
- **Zero concrete trainable models** exist in production (no LightGBM, XGBoost, CatBoost, Random Forest, or linear models). The only concrete implementations are test stubs (`SampleMLModel`, `FailingMLModel` in `tests/ml_helpers.py`).
- **No stateful preprocessing separation (`fit` vs. `transform`)**: `FeaturePipeline` only implements `transform()`. Feature normalization (e.g. Z-score, MinMax) would leak future statistics across splits if computed globally.
- **Zero chronological / time-series cross-validation splitters**: No expanding-window, rolling-window, or purged splitters exist in the codebase.
- **Overlapping multi-horizon labels (`1h`, `4h`, `24h`)**: Signals evaluated at multiple horizons generate substantial temporal overlap across adjacent bars, creating severe serial correlation and information leakage if directly used as training samples without purging.
- **No unified financial metric evaluation during ML training**: `ml/evaluation/metrics.py` contains only an arbitrary dictionary wrapper (`values: dict[str, float]`). Comprehensive financial metrics (Sharpe, Calmar, max drawdown, profit factor) exist exclusively in `backtesting/engine/metrics.py` and are decoupled from the ML layer.

---

# SECTION 2 — Detailed Investigation: 12 Audit Questions

### 1. Concrete Trainable Models
*What trainable models (LightGBM, XGBoost, Random Forest, linear, etc.) currently exist in the codebase? Distinguish between production code and test stubs or mocks.*

- **Production Code (`ml/models/`):**
  - In [`ml/models/model.py`](../../../ml/models/model.py#L28-L74), only the abstract base class `MLModel(ABC)` exists. It declares:
    - `model_id(self) -> str`
    - `name(self) -> str`
    - `version(self) -> str`
    - `train(self, *, dataset_id: str, parameters: dict[str, Any]) -> TrainingResult`
    - `predict(self, *, inputs: tuple[dict[str, Any], ...]) -> PredictionResult`
    - `evaluate(self, *, dataset_id: str, predictions: tuple[dict[str, Any], ...]) -> EvaluationResult` (raises `NotImplementedError` by default).
  - There are **zero** concrete production models implemented in `ml/models/` or anywhere else in production packages.
- **Test Stubs & Mocks (`tests/ml_helpers.py`):**
  - In [`tests/ml_helpers.py`](../../../tests/ml_helpers.py#L31-L80), `SampleMLModel(MLModel)` implements hard-coded mock behaviors:
    - `train()` returns `TrainingResult(state=TrainingJobState.COMPLETED, metrics={"loss": 0.1})`.
    - `predict()` returns `PredictionResult(outputs=tuple({"score": 0.9, **record} for record in inputs))`.
    - `evaluate()` returns `EvaluationResult(metrics=EvaluationMetrics().register("accuracy", 0.95))`.
  - In [`tests/ml_helpers.py`](../../../tests/ml_helpers.py#L82-L101), `FailingMLModel(MLModel)` simply raises `RuntimeError("training failed")` during training.
- **Dependencies (`pyproject.toml`):**
  - In [`pyproject.toml`](../../../pyproject.toml#L11-L18), the core dependencies are:
    `pydantic>=2.10.0`, `pydantic-settings>=2.7.0`, `PyYAML>=6.0.2`, `python-dotenv>=1.0.0`, `numpy>=1.24.0`, and `onnxruntime>=1.17.0`.
  - Neither `scikit-learn`, `lightgbm`, `xgboost`, `catboost`, nor `torch` are declared as dependencies.
- **Verdict:** **MISSING IN PRODUCTION**. All concrete models are test stubs.

---

### 2. Timestamps, Features, Labels & Prediction Horizons
*How are timestamps, features, labels, and prediction horizons defined? What exact columns or data structures are used?*

- **Prediction Horizons & Timestamps:**
  - In [`signal_engine/validation/prediction_bridge.py`](../../../signal_engine/validation/prediction_bridge.py#L43-L55), default evaluation horizons are configured as:
    ```python
    DEFAULT_VALIDATION_HORIZONS: tuple[HorizonConfig, ...] = (
        HorizonConfig(tag="1h", duration=timedelta(hours=1)),
        HorizonConfig(tag="4h", duration=timedelta(hours=4)),
        HorizonConfig(tag="24h", duration=timedelta(hours=24)),
    )
    ```
  - In [`signal_engine/validation/prediction_bridge.py`](../../../signal_engine/validation/prediction_bridge.py#L167-L191), horizon bars and due dates are derived as:
    ```python
    bars = max(1, round(horizon_seconds / bar_seconds))
    validation_due_at = signal.created_at + (bar_interval * bars)
    ```
  - The resulting contract is `PredictionRecord` ([`prediction_validation/contracts/prediction.py`](../../../prediction_validation/contracts/prediction.py)), containing:
    `prediction_id`, `signal_id`, `symbol_id`, `market_id`, `timeframe`, `predicted_at`, `prediction_horizon_bars`, `validation_due_at`, `predicted_direction` (`SignalDirection.BUY` / `SELL`), `predicted_target`, `expected_move_pct`, `confidence`, `reference_price`, `recorded_at`.
- **Labels:**
  - In [`prediction_validation/engine/evaluator.py`](../../../prediction_validation/engine/evaluator.py#L17-L31,L87-L94), outcomes are evaluated deterministically at the candle where `candle.timestamp >= validation_due_at`:
    - Binary Directional Label:
      - BUY: `is_directionally_correct = actual_price > reference_price`
      - SELL: `is_directionally_correct = actual_price < reference_price`
    - Continuous Price Movement:
      - `actual_move_pct = (actual_price - reference_price) / reference_price * 100.0`
- **Features:**
  - In [`ml/features/feature_set.py`](../../../ml/features/feature_set.py#L13-L18), features are stored as arbitrary records:
    `records: tuple[dict[str, Any], ...] = Field(default_factory=tuple)`.
  - In [`signal_engine/ml/attach.py`](../../../signal_engine/ml/attach.py#L58-L59), features are passed to inference ports as `dict(request.indicator_values)`.
  - In [`signal_engine/indicators/technical.py`](../../../signal_engine/indicators/technical.py), indicators include `compute_sma`, `compute_rsi`, `compute_macd`, and `compute_atr`.
- **Verdict:** **PARTIALLY IMPLEMENTED**. Rich contracts exist for individual prediction records and point labels, but tabular dataset structures ($(X, y)$ matrices with defined feature columns, index timestamps, and label schemas) do not exist.

---

### 3. Preprocessing Fitting (Train vs. Val/Test)
*Are feature engineering and preprocessing steps fitted strictly on the training set and applied to validation/test sets without leakage?*

- **Current Implementation:**
  - In [`ml/features/feature_pipeline.py`](../../../ml/features/feature_pipeline.py#L12-L31), `FeaturePipeline(ABC)` defines only:
    ```python
    def transform(self, records: tuple[dict[str, Any], ...]) -> FeatureSet:
        metadata = self.metadata()
        return FeatureSet(
            feature_set_id=self.feature_set_id(),
            metadata=metadata.model_copy(update={"field_count": len(records)}),
            records=records,
        )
    ```
  - There is **no `.fit()` method** and **no state preservation** of parameters learned from training sets.
  - The concrete implementation [`IdentityFeaturePipeline`](../../../ml/features/feature_pipeline.py#L33-L56) is a stateless pass-through.
- **Leakage Risk Analysis:**
  - If feature normalizers (e.g. mean and standard deviation for Z-score scaling, min/max for normalization, or median for imputation) are computed over the full historical dataset before splitting, information from the validation and test sets leaks directly into the training features.
  - This causes optimistic bias in model training, as the model "knows" future price distribution variance.
- **Verdict:** **MISSING / CRITICAL RISK**. A `fit(train_records)` and `transform(test_records)` interface separation is required.

---

### 4. Chronological Train/Val/Test Separation
*How are train, validation, and test sets currently separated? Is there a chronological or walk-forward split?*

- **Current Implementation:**
  - In [`ml/training/trainer.py`](../../../ml/training/trainer.py#L86-L96), `InMemoryTrainer.run()` delegates directly to `model.train()`:
    ```python
    result = model.train(
        dataset_id=started.dataset_id,
        parameters=dict(started.parameters),
    )
    ```
  - The trainer accepts a single `dataset_id` without any train/validation split logic.
  - In [`training_pipeline/datasets/dataset_selector.py`](../../../training_pipeline/datasets/dataset_selector.py#L15-L45), dataset selection retrieves full immutable dataset snapshots without temporal partitioning.
  - Zero cross-validation splitters (chronological, K-fold, or walk-forward) exist in `ml/` or `training_pipeline/`.
- **Verdict:** **COMPLETELY MISSING**. All training currently assumes a single monolithic dataset without automated train/val/test partitioning.

---

### 5. Overlapping Label Horizons & Serial Correlation
*Are overlapping prediction horizons handled? If a label covers multiple future bars, does the current code prevent adjacent samples from leaking information?*

- **Mechanics of Overlap in Current Code:**
  - Consider 1-hour candles where an ML model generates predictions every hour with a 24-hour horizon ($H = 24$ bars).
  - Sample $i$ at $t = 0$ evaluates outcome at $t = 24$. Its return label spans $[0, 24]$.
  - Sample $i+1$ at $t = 1$ evaluates outcome at $t = 25$. Its return label spans $[1, 25]$.
  - The two labels share 23 hours of identical future price returns (a 95.8% overlap).
- **Leakage & Statistical Distortion:**
  - If sample $i$ is in the training set and sample $i+1$ is in the validation set, the validation outcome is already partially embedded in the training label.
  - Even within the training set, overlapping labels induce severe autocorrelation in residuals, artificially inflating t-statistics and leading tree-based models to overfit spurious correlations.
  - Currently, [`prediction_bridge.py`](../../../signal_engine/validation/prediction_bridge.py#L167-L172) generates `PredictionRecord` instances on every accepted signal without deduplication or temporal thinning.
- **Verdict:** **UNHANDLED / CRITICAL LEAKAGE RISK**. The platform lacks purging of overlapping sample windows.

---

### 6. Purged / Expanding-Window Splitter
*Does the codebase contain a purged, embargoed, or expanding-window cross-validation splitter suitable for financial time series?*

- **Search Results:**
  - Repository-wide regex search for `TimeSeriesSplit`, `walk_forward`, `purged`, `embargo`, and `PurgedKFold` yielded **0 matches**.
  - Neither `scikit-learn`'s `TimeSeriesSplit` nor Marcos López de Prado's Purged Group TimeSeries Split is implemented.
- **Missing Capabilities:**
  - **Purging:** Removing training observations whose evaluation label window $[t, t + H]$ overlaps with any validation observation window.
  - **Embargo:** Removing training observations immediately following the validation fold $[t_{val\_end}, t_{val\_end} + E]$ to prevent autoregressive feature memory leakage.
- **Verdict:** **COMPLETELY MISSING**.

---

### 7. Model Selection & Final Holdout Leakage
*How are hyperparameter tuning and model selection performed? Is there risk of selecting models based on test-set performance?*

- **Current Implementation:**
  - [`training_pipeline/experiments/experiment.py`](../../../training_pipeline/experiments/experiment.py) and `experiment_registry.py` contain metadata records for tracking experiments (`experiment_id`, `name`, `status`), but contain **no hyperparameter search engines** (no GridSearch, RandomSearch, or Optuna).
  - [`ml/training/trainer.py`](../../../ml/training/trainer.py#L24) takes a flat dictionary `parameters: dict[str, object] | None = None`.
- **Holdout Leakage Risk:**
  - Because there is no formal three-way split architecture (Train / Validation / Out-of-Sample Holdout), any manual tuning of model parameters or feature sets risks evaluating iteratively against the backtest or validation dataset.
  - This results in "backtest overfitting" (selection bias under multiple testing).
- **Verdict:** **UNPROTECTED**. A strict separation between cross-validation folds and a sealed final holdout test set is required.

---

### 8. Missing Values, Outliers & Class Imbalance
*How are missing values, outliers, and class imbalance handled in training data?*

- **Current Implementation:**
  - In [`signal_engine/indicators/technical.py`](../../../signal_engine/indicators/technical.py#L13-L19), missing values in candle history trigger an immediate exception:
    `if len(values) < minimum: raise IndicatorComputationError(...)`.
  - In [`core/indicators.py`](../../../core/indicators.py#L22), RSI fills warm-up values with a neutral constant: `return rsi.fillna(50)`.
  - In [`ml/features/feature_pipeline.py`](../../../ml/features/feature_pipeline.py), records are processed as raw dictionaries without imputation, clipping, or validation.
  - There is **no handling** of extreme outlier returns (winsorization / clipping), zero-division safeguards during low-volume periods, or class rebalancing (e.g. weighted cross-entropy, focal loss, or SMOTE) for directional signals.
- **Verdict:** **NOT IMPLEMENTED IN ML LAYER**. Handled ad-hoc in indicators or fails closed with exceptions.

---

### 9. Evaluation Metrics (Classification vs. Trading)
*What evaluation metrics are implemented (classification/regression metrics vs trading metrics like Sharpe, drawdown, profit factor)?*

- **ML Evaluation Layer (`ml/evaluation/`):**
  - In [`ml/evaluation/metrics.py`](../../../ml/evaluation/metrics.py#L10-L22), `EvaluationMetrics` is an unconstrained key-value container:
    ```python
    class EvaluationMetrics(PlatformModel):
        evaluation_id: str
        model_id: str
        values: dict[str, float] = Field(default_factory=dict)
    ```
  - In [`ml/evaluation/evaluator.py`](../../../ml/evaluation/evaluator.py#L42-L47), `InMemoryEvaluator` defaults to registering only `record_count` when `model.evaluate()` is not implemented!
- **Prediction Validation Layer (`prediction_validation/engine/metrics.py`):**
  - In [`prediction_validation/engine/metrics.py`](../../../prediction_validation/engine/metrics.py#L82-L100), metrics computed are:
    - `directional_accuracy = correct / (correct + incorrect)`
    - `calibration_buckets` (accuracy partitioned into 10% confidence buckets)
    - `average_confidence`, `average_realized_move_pct`, `average_prediction_error_pct`.
  - Standard ML metrics (ROC-AUC, PR-AUC, Brier score, Log Loss) are **missing**.
- **Backtesting Layer (`backtesting/engine/metrics.py`):**
  - In [`backtesting/engine/metrics.py`](../../../backtesting/engine/metrics.py#L35-L180), trading metrics are comprehensive:
    `sharpe_ratio`, `sortino_ratio`, `calmar_ratio`, `max_drawdown`, `profit_factor`, `win_rate`, `total_commission`, `gross_pnl`, `net_pnl`.
- **Architectural Disconnect:**
  - ML models cannot currently be evaluated on simulated trading performance during training or validation, because backtest metrics require a full `BacktestRunner` and order lifecycle execution.
- **Verdict:** **DECOUPLED / PARTIAL**. Directional accuracy exists in prediction validation; financial metrics exist in backtesting; unified evaluation during model validation is absent.

---

### 10. Multi-Symbol Data Alignment
*How does the current architecture handle multi-symbol datasets? Is there risk of look-ahead bias across symbols with different trading hours or missing bars?*

- **Current Implementation:**
  - In [`backtesting/engine/runner.py`](../../../backtesting/engine/runner.py#L20-L30), execution is strictly single-symbol:
    `def run_backtest(*, config: BacktestConfig, request: BacktestRequest, candles: Sequence[Candle]) -> BacktestResult`.
  - In [`prediction_validation/contracts/prediction.py`](../../../prediction_validation/contracts/prediction.py#L19), predictions are indexed by a single `symbol_id`.
  - In [`feature_store/models/feature_dataset.py`](../../../feature_store/models/feature_dataset.py), datasets track individual partition keys.
- **Look-Ahead & Asynchrony Risks in Multi-Symbol ML:**
  - If multiple symbols are combined into a panel (e.g. BTCUSDT and ETHUSDT in Crypto, or ENGRO and LUCK in PSX):
    1. **Missing Bars / Thin Trading:** If Symbol A has a bar at 10:00 and Symbol B misses 10:00 due to no trades, naive row-stacking or forward-filling can use future prices of Symbol B relative to Symbol A.
    2. **Point-in-Time Cross-Sectional Features:** Calculating cross-sectional momentum, market rankings, or beta requires synchronous point-in-time timestamp joins with strict forward-fill semantics without look-ahead.
- **Verdict:** **SINGLE-SYMBOL ONLY / MULTI-SYMBOL UNHANDLED**.

---

### 11. Market-Specific Assumptions (Crypto vs. PSX)
*What market-specific assumptions exist (Crypto 24/7 vs PSX fixed trading sessions)?*

| Dimension | Crypto Spot (e.g., Binance) | PSX Cash Equity (Pakistan Stock Exchange) |
| :--- | :--- | :--- |
| **Trading Hours** | Continuous 24/7/365 | Mon–Thu 09:15–15:30 PKT, Fri 09:15–12:00 & 14:30–16:30 PKT |
| **Timezone** | UTC | `Asia/Karachi` (UTC+5) |
| **Short Selling** | Spot Long-Only | Retail Cash Equity Shorting **Prohibited** (enforced in TASK-BACKTEST-004) |
| **Currency / Quote** | USDT | PKR |
| **Bar Intervals vs. Calendar** | $H = 24$ hours is exactly 24 hourly candles | $H = 24$ hours spans **> 4 business days** of market session time! |
| **Overnight & Weekend Gaps** | None (continuous trading) | Frequent weekend/holiday price gaps; high overnight jump risk |

- **Impact on ML Feature Generation and Horizon Calculation:**
  - In [`signal_engine/validation/prediction_bridge.py`](../../../signal_engine/validation/prediction_bridge.py#L171), `validation_due_at = signal.created_at + (bar_interval * bars)` assumes linear continuous time!
  - For PSX, a signal created at 15:00 on Friday with a 4-hour horizon would have `validation_due_at` at 19:00 on Friday (market closed!), rather than 12:30 on Monday!
  - Features like moving averages, ATR, and RSI must not bridge multi-day gaps as continuous time without session-aware boundaries.
- **Verdict:** **CRITICAL DISCREPANCY**. PSX requires session-aware bar indexing; linear wall-clock time math in `prediction_bridge.py` is invalid for PSX.

---

### 12. Component Status Summary

| Component | Status | Location | Evidence / Gaps |
| :--- | :---: | :--- | :--- |
| **Abstract ML Contracts** | **IMPLEMENTED** | `ml/models/model.py`, `ml/training/trainer.py` | Complete base classes for `MLModel`, `Trainer`, `Evaluator`. |
| **Prediction Outcome Validation** | **IMPLEMENTED** | `prediction_validation/engine/`, `signal_engine/validation/` | Robust storage, idempotency, look-ahead filtering (`safe_candles <= as_of`). |
| **Backtest Financial Metrics** | **IMPLEMENTED** | `backtesting/engine/metrics.py` | Sharpe, Sortino, Calmar, Max Drawdown, Profit Factor, Commissions. |
| **Concrete ML Models** | **MISSING** | `ml/models/` | Zero production models (only test mocks `SampleMLModel` in `tests/ml_helpers.py`). |
| **Stateful Preprocessing (`fit` / `transform`)** | **MISSING** | `ml/features/feature_pipeline.py` | Only `transform()` exists; no `fit()` method; high data-leakage risk. |
| **Purged Time-Series Splitter** | **MISSING** | `ml/training/` | No expanding-window, rolling-window, or purged/embargoed splitters exist. |
| **Overlapping Label Purging** | **MISSING** | `signal_engine/validation/prediction_bridge.py` | Adjacent bars with multi-hour horizons overlap, inducing severe autocorrelation. |
| **Hyperparameter Tuning & Holdout Isolation**| **MISSING** | `training_pipeline/experiments/` | No search strategies; risk of backtest overfitting on unpartitioned data. |
| **Multi-Symbol Cross-Sectional Synchronizer** | **MISSING** | `market_data/`, `backtesting/` | Single-symbol execution only; no point-in-time cross-sectional panel alignment. |
| **Session-Aware Horizon Math (PSX vs. Crypto)**| **PARTIAL** | `backtesting/engine/market_session.py` | Session gating exists in backtest, but `prediction_bridge.py` uses linear wall-clock time. |
| **Integrated Financial ML Evaluation** | **MISSING** | `ml/evaluation/` | ML layer only returns `record_count`; completely disconnected from backtest PnL. |

---

# SECTION 3 — Recommended Walk-Forward Validation Architecture

To eliminate data leakage, look-ahead bias, and serial correlation, the platform must implement a formal **Purged Walk-Forward Time-Series Validation Framework**.

```mermaid
flowchart TD
    subgraph Dataset ["Full Chronological Time Series [T_0, T_end]"]
        D1["Historical Bar Stream (Synchronized & Session-Aware)"]
    end

    subgraph Splitter ["Purged Walk-Forward Splitter (Fold k)"]
        TrainWindow["Training Window: [T_start, T_split]"]
        PurgeZone["Purge Window: (T_split - H, T_split] (Dropped)"]
        ValWindow["Validation Window: [T_split, T_val_end]"]
        EmbargoZone["Embargo Window: (T_val_end, T_val_end + E] (Dropped)"]
        Holdout["Final Out-of-Sample Holdout (Locked)"]
    end

    subgraph Pipeline ["Leakage-Safe Execution"]
        Fit["1. Preprocessor.fit(Train_Clean)"]
        TransTrain["2. Preprocessor.transform(Train_Clean)"]
        TrainModel["3. Model.train(X_train, y_train)"]
        TransVal["4. Preprocessor.transform(Val_Clean)"]
        PredictVal["5. Model.predict(X_val)"]
        EvalVal["6. Evaluate Metrics (Brier, Sharpe, PnL)"]
    end

    Dataset --> Splitter
    TrainWindow --> PurgeZone --> Fit
    Fit --> TransTrain --> TrainModel
    ValWindow --> TransVal --> PredictVal
    PredictVal --> EvalVal
```

### 1. Windowing Strategy: Expanding vs. Rolling Window
The framework must provide a parameterizable splitter interface supporting two primary modes:

1. **Expanding Window (Anchored Walk-Forward):**
   - For fold $k \in \{0, \dots, K-1\}$:
     - Training Range: $[t_0, t_k]$
     - Validation Range: $[t_k, t_{k+1}]$
   - *Rationale:* Maximizes training sample size and captures non-stationary long-term regime changes. Best suited for deep tabular models and long-cycle macro regimes.
2. **Rolling Window (Sliding Walk-Forward):**
   - For fold $k \in \{0, \dots, K-1\}$:
     - Training Range: $[t_k - W_{train}, t_k]$ (fixed window width $W_{train}$)
     - Validation Range: $[t_k, t_{k+1}]$
   - *Rationale:* Discards stale historical regimes; adapts rapidly to recent volatility environments.

### 2. Mathematical Purging Formulation
Let each observation $i$ have:
- Feature generation timestamp $t_i$
- Label outcome evaluation window $[t_i, t_i + H_i]$, where $H_i$ is the prediction horizon duration.

When partitioning observations into Training Fold $T$ and Validation Fold $V$ where $T$ chronologically precedes $V$ ($t_{train} \le t_{split} < t_{val}$):

Any training observation $i \in T$ whose label resolution extends past the start of the validation fold contains future information that belongs to the validation period.

$$\text{Purge Condition:} \quad \mathcal{P}_{T} = \left\{ i \in T \;\middle|\; t_i + H_i \ge \min_{j \in V}(t_j) \right\}$$

The cleaned training set is:
$$T_{clean} = T \setminus \mathcal{P}_{T}$$

*Concrete Example:*  
If Validation starts on 2026-06-01 00:00:00, and $H = 24\text{ hours}$, all training observations between 2026-05-31 00:00:00 and 2026-05-31 23:59:59 **must be purged**.

### 3. Mathematical Embargo Formulation
In financial time series, autoregressive indicators (e.g. 14-period RSI, 26-period MACD, 20-period moving average) evaluated immediately after a validation period contain memory of observations that occurred inside the validation fold.

When training sets follow validation sets (or in combinatorial cross-validation), an embargo period $E$ must be imposed immediately after the validation fold:

$$\text{Embargo Condition:} \quad \mathcal{E} = \left\{ i \in T_{subsequent} \;\middle|\; t_i \le \max_{j \in V}(t_j) + E \right\}$$

where:
$$E = \max(\text{Lookback Window}) \times \Delta t_{\text{bar}}$$

For standard hourly candles with 26-period MACD, $E \ge 26 \text{ hours}$.

### 4. Stateful Feature Normalization Contract
To resolve the vulnerability identified in Question 3, the `FeaturePipeline` contract must be upgraded from a stateless transform to a scikit-learn-compatible stateful preprocessor:

```python
class StatefulFeaturePipeline(ABC):
    """Stateful feature preprocessor preventing cross-fold leakage."""

    @abstractmethod
    def fit(self, records: tuple[dict[str, Any], ...]) -> StatefulFeaturePipeline:
        """Fit parameters (mean, std, quantiles) strictly on training records."""

    @abstractmethod
    def transform(self, records: tuple[dict[str, Any], ...]) -> FeatureSet:
        """Apply pre-fitted transformation to input records."""

    def fit_transform(self, records: tuple[dict[str, Any], ...]) -> FeatureSet:
        """Convenience method for training partition."""
        return self.fit(records).transform(records)
```

---

# SECTION 4 — Leakage Detection Verification Suite

Before accepting any model validation pipeline, the test suite must execute automated leakage detection assertions:

1. **Feature Point-in-Time Assertion:**
   Assert that every feature vector contains timestamps strictly $\le$ the observation decision time $t_i$. No candle with `timestamp > t_i` may contribute to indicator calculations.
2. **Label Horizon Disjointness Assertion:**
   Assert that $\max_{i \in T_{clean}}(t_i + H_i) < \min_{j \in V}(t_j)$. Verify that zero training labels overlap the validation start timestamp.
3. **Partition Disjointness Assertion:**
   Assert that $\text{set}(I_{train}) \cap \text{set}(I_{val}) = \emptyset$ and $\text{set}(I_{train}) \cap \text{set}(I_{holdout}) = \emptyset$.
4. **Synthetic Shuffling Invariance Test:**
   A unit test must intentionally shuffle time-series bar order. A leakage-safe walk-forward splitter must detect out-of-order timestamps and raise `NonChronologicalDataError`.
5. **Session-Aware Horizon Assertion (PSX):**
   Verify that on PSX, a 4-hour horizon generated on Friday afternoon resolves on Monday morning, skipping non-trading session hours.

---

# SECTION 5 — Staged Implementation Roadmap

To maintain controlled progress under TIOS guidelines, ML development should proceed in four sequential, isolated tasks:

```mermaid
flowchart LR
    Task1["TASK-ML-001<br/>Purged Walk-Forward Splitter"]
    Task2["TASK-ML-002<br/>Stateful Feature Pipeline"]
    Task3["TASK-ML-003<br/>Tabular ML Baseline"]
    Task4["TASK-ML-004<br/>Multi-Symbol Alignment"]

    Task1 --> Task2 --> Task3 --> Task4
```

### Step 1: `TASK-ML-001` — Purged & Embargoed Walk-Forward Time-Series Splitter
- **Scope:** Create `ml/validation/walk_forward.py` and `ml/validation/purged_splitter.py`.
- **Contracts:** `WalkForwardConfig`, `TimeSeriesFold`, `PurgedWalkForwardSplitter`.
- **Validation:** Mathematical unit tests verifying exact purged sample counts on synthetic overlapping candles.
- **Dependencies:** None (pure Python / NumPy).

### Step 2: `TASK-ML-002` — Stateful Feature Pipeline & Normalization
- **Scope:** Update `ml/features/feature_pipeline.py` to support `fit()` and `transform()`.
- **Components:** `StatefulFeaturePipeline`, `StandardScalerPipeline`, `RobustScalerPipeline`.
- **Validation:** Assert that validation set statistics do not affect training set feature values.

### Step 3: `TASK-ML-003` — Tabular ML Baseline Model Integration
- **Scope:** Implement the first concrete `MLModel` subclass (e.g. `LightGBMModel` or `RidgeClassifierModel`).
- **Dependencies:** Add approved tabular ML library to `pyproject.toml`.
- **Validation:** Complete walk-forward evaluation run on synthetic data, asserting Brier score, ROC-AUC, and directional accuracy without look-ahead errors.

### Step 4: `TASK-ML-004` — Multi-Symbol Point-in-Time Synchronizer & PSX Calendar Gate
- **Scope:** Build cross-sectional candle aligner in `market_data/adapters/panel_synchronizer.py`.
- **Validation:** Ensure multi-symbol datasets with missing bars align synchronously on UTC timestamps without forward-fill leakage.

---

# SECTION 6 — Recommended Next Task

**Recommended Next Task:** **`TASK-ML-001` — Purged Walk-Forward Time-Series Splitter Implementation**

- **Priority:** High
- **Type:** Controlled Implementation + Unit Testing
- **Rationale:** Implementing the walk-forward splitter first establishes the validation gate and prevents any future concrete model from being trained or evaluated using leaky cross-validation.
- **Deliverables:**
  1. `ml/validation/walk_forward.py`: Concrete `PurgedWalkForwardSplitter` with expanding and rolling window modes.
  2. `ml/validation/contracts.py`: `FoldPartition`, `SplitterConfig`, `SplitSummary`.
  3. `tests/ml/test_walk_forward_splitter.py`: Comprehensive test suite covering purging, embargo, index disjointness, and timestamp validation.
