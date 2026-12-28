# TASK-ML-001 — Purged Walk-Forward Time-Series Splitter Report

**Task ID:** `TASK-ML-001`  
**Phase:** `phase_paper` / `phase_2_ml`  
**Mode:** Controlled Implementation + Unit Testing  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete  
**Repository:** `D:\trading`  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & ML Validation Scaffolding

## Goal
Implement a reusable, deterministic, leakage-safe walk-forward cross-validation splitter for the existing ML architecture in `D:\trading`. Provide expanding-window and rolling-window splitting, exact timestamp-based purging of overlapping label horizons, post-validation embargo, deterministic index alignment, and comprehensive unit tests proving zero temporal leakage.

## Scope
- Implement `ml/validation/contracts.py`: defining `TimeSample`, `WalkForwardFold`, `WalkForwardConfig`, and `SplitResult`.
- Implement `ml/validation/exceptions.py`: defining domain exceptions (`WalkForwardError`, `InvalidSplitConfigError`, `InsufficientDataError`, `NonChronologicalDataError`, `DuplicateTimestampError`, `InvalidTimestampError`, `LabelHorizonError`, and `DataLeakageError`).
- Implement `ml/validation/walk_forward.py`: implementing `PurgedWalkForwardSplitter`, `normalize_samples`, and `validate_fold_leakage`.
- Integrate public exports in `ml/__init__.py` and `ml/exceptions.py`.
- Implement focused unit test suite in `tests/ml/test_walk_forward_splitter.py` covering all 12 required test scenarios.
- Verify zero regression across existing ML tests and validation test suites.

## Out of Scope
- Implementing concrete trainable ML models (e.g., LightGBM, XGBoost, Random Forest).
- Implementing stateful feature preprocessing or scaling (`fit` vs. `transform`).
- Multi-symbol panel dataset alignment or cross-sectional feature engineering.
- Modifying production strategy logic, paper trading, or backtest runners.
- Enabling live trading or paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).

## Dependencies
- `TASK-BACKTEST-006A` (ML Walk-Forward Validation Readiness Audit)
- `ml/exceptions.py` (Base platform `MLError` hierarchy)
- `models/common.py` (`PlatformModel`, timezone-aware UTC datetime utilities)

## Architecture Impact
- **Decoupled Validation Engine:** Introduces the `ml/validation/` module as an independent temporal cross-validation authority.
- **Fail-Closed Leakage Guard:** Provides `validate_fold_leakage()`, mathematically asserting disjointness and strict chronological ordering across train, val, and test partitions.
- **Explicit Horizon Modeling:** Purging is computed dynamically per observation timestamp ($t_i + H_i > t_{val\_start}$), completely eliminating hard-coded hourly assumptions.

## Implementation Notes
- Formatted strictly to 100-character line limits compliant with `black` and `ruff`.
- Fully typed with Python 3.14+ type annotations passing `mypy` without errors.
- Support for `Candle`, `TimeSample`, `dict`, and `datetime` inputs with automatic UTC normalization.

## Files Expected
- `ml/validation/__init__.py`
- `ml/validation/contracts.py`
- `ml/validation/exceptions.py`
- `ml/validation/walk_forward.py`
- `tests/ml/test_walk_forward_splitter.py`
- `development/02_PHASES/phase_paper/TASK-ML-001-WALK-FORWARD-SPLITTER-REPORT.md` (This report)

## Tests Required
- Run `tests/ml/test_walk_forward_splitter.py` (12 unit tests).
- Run full `tests/ml/` test suite (38 unit tests).
- Run prediction validation regression suite (`tests/prediction_validation/` + `tests/signal_engine/` validation tests: 39 tests).
- Run backtesting hardening regression tests (`tests/backtesting/test_backtest_hardening.py`: 10 tests).

## Validation Gates
- All 99 relevant unit and regression tests pass with 0 failures and 0 errors.
- `ruff check` passes with 0 linting errors.
- `mypy` passes on `ml` and `tests/ml/test_walk_forward_splitter.py` with 0 type errors.
- `python scripts/sync_tios_status.py` executes cleanly.
- `python scripts/validate_tios.py` executes with 0 warnings and 0 errors.
- `git status --short` confirms all pre-existing user work is preserved.

## Acceptance Criteria
- Expanding-window and rolling-window walk-forward splits implemented and verified.
- Purging of overlapping 1-hour and 24-hour horizons verified with exact sample index assertions.
- Irregular timestamps, non-hourly data, and weekend gaps handled correctly.
- Post-validation embargo enforced by time duration, not naive row count.
- Deliberately constructed leakage test case identified and excluded.
- Zero live/paper trading flags enabled; PMEX remains bypassed.

## Status
Complete

## Completion Notes
`TASK-ML-001` successfully implemented the `PurgedWalkForwardSplitter` and associated contracts in `ml/validation/`. All 12 required test scenarios passed with 100% assertions satisfied. The splitter enforces strict chronological ordering, dynamic label-horizon purging, post-validation embargo, and mathematical disjointness across all cross-validation partitions.

---

# SECTION 1 — Architecture & API Design

The `ml/validation` module provides a modular, dependency-free temporal cross-validation framework designed specifically for financial time series under look-ahead and autocorrelation constraints.

```mermaid
flowchart TD
    subgraph Input ["Data Intake & Normalization"]
        RawData["Input Data: Sequence[TimeSample | Candle | dict | datetime]"]
        Norm["normalize_samples()"]
        RawData --> Norm
    end

    subgraph Splitter ["PurgedWalkForwardSplitter"]
        Config["WalkForwardConfig<br/>(min_train, val_size, mode, horizon, embargo)"]
        SplitExec["split()"]
        Norm --> SplitExec
        Config --> SplitExec
    end

    subgraph Partitions ["WalkForwardFold (Fold k)"]
        TrainClean["Clean Train Indices (Precedes Val)"]
        Purged["Purged Indices (t_i + H_i > val_start)"]
        Val["Validation Indices [val_start, val_end]"]
        Embargo["Embargoed Indices [val_end, val_end + E)"]
        Test["Fold Test Indices (Starts >= val_end + E)"]
    end

    SplitExec --> TrainClean
    SplitExec --> Purged
    SplitExec --> Val
    SplitExec --> Embargo
    SplitExec --> Test

    subgraph LeakGuard ["Invariance Verification"]
        Audit["validate_fold_leakage()"]
        TrainClean --> Audit
        Purged --> Audit
        Val --> Audit
        Embargo --> Audit
        Test --> Audit
    end
```

### 1. Data Contracts ([`ml/validation/contracts.py`](../../../ml/validation/contracts.py))

- **`TimeSample`:** Represents a single point-in-time observation with an observation timestamp, an explicit label end time, an original sequence index, and custom metadata.
- **`WalkForwardFold`:** Immutable container representing a single CV fold, providing exact integer indices for `train_indices`, `val_indices`, `test_indices`, `purged_indices`, and `embargoed_indices`, along with boundary timestamps and aligned sample IDs.
- **`WalkForwardConfig`:** Validated configuration specifying `min_train_size`, `val_size`, `step_size`, `max_train_size`, `max_train_duration`, `mode` (`expanding` or `rolling`), `test_size`, `final_test_size`, `label_horizon`, `embargo`, `duplicate_timestamp_policy`, and `purge_overlap_strict`.
- **`SplitResult`:** Aggregate result containing all generated folds, total sample count, configuration, and optional global final holdout test indices.

### 2. Core API Methods ([`ml/validation/walk_forward.py`](../../../ml/validation/walk_forward.py))

```python
class PurgedWalkForwardSplitter:
    def __init__(self, config: WalkForwardConfig) -> None:
        ...

    def split(
        self,
        data: Sequence[TimeSample | Candle | dict[str, Any] | datetime],
    ) -> SplitResult:
        """Generate deterministic, purged walk-forward cross-validation folds."""

    def split_indices(
        self,
        timestamps: Sequence[datetime],
        label_end_times: Sequence[datetime] | None = None,
    ) -> SplitResult:
        """Convenience method to split directly from timestamp sequences."""
```

---

# SECTION 2 — Purge and Embargo Semantics

### 1. Dynamic Horizon Purging
In financial machine learning, predicting forward returns over horizon $H$ means that an observation made at $t_i$ has an outcome evaluated at $t_i + H_i$.

When candidate training samples precede a validation window $[t_{val\_start}, t_{val\_end}]$:
If $t_i + H_i > t_{val\_start}$, the price used to evaluate observation $i$ occurs during the validation period.

$$\text{Purge Condition:} \quad \mathcal{P} = \left\{ i \in \text{Candidate Train} \;\middle|\; t_i + H_i > t_{val\_start} \right\}$$

- When `purge_overlap_strict=True`, the condition is $t_i + H_i \ge t_{val\_start}$.
- Purged samples are placed in `fold.purged_indices` and excluded from `fold.train_indices`.
- If purging causes remaining training samples to drop below `min_train_size` and `enforce_min_train_after_purge=True`, the splitter raises `InsufficientDataError`.

### 2. Time-Based Embargo
To prevent autoregressive feature memory (e.g. 26-period MACD or 14-period RSI) from leaking across validation boundaries into subsequent evaluation windows:
- The embargo is defined strictly as a `timedelta` duration $E$.
- For any evaluation sample following validation, observations occurring within $[t_{val\_end}, t_{val\_end} + E)$ are placed in `fold.embargoed_indices` and excluded from the test partition.
- If a global holdout test partition is configured, the splitter enforces that `final_test_start >= last_fold_end + embargo`, raising `DataLeakageError` if the holdout begins prematurely.

---

# SECTION 3 — Example Folds with Actual Sample Boundaries

### Example 1: Expanding Window with 2-Hour Horizon
- **Configuration:** $N = 100$ hourly bars, `min_train_size=40`, `val_size=20`, `step_size=20`, `n_folds=3`, `label_horizon=timedelta(hours=2)`.

| Fold Index | Candidate Train | Purged Index | Clean Train Indices | Validation Indices | Validation Time Window |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **0** | `[0, 40)` | `(39,)` | `0 .. 38` (39 samples) | `40 .. 59` (20 samples) | `2026-01-02 16:00` to `2026-01-03 11:00` |
| **1** | `[0, 60)` | `(59,)` | `0 .. 58` (59 samples) | `60 .. 79` (20 samples) | `2026-01-03 12:00` to `2026-01-04 07:00` |
| **2** | `[0, 80)` | `(79,)` | `0 .. 78` (79 samples) | `80 .. 99` (20 samples) | `2026-01-04 08:00` to `2026-01-05 03:00` |

*Sample 39 (hour 39) has label end at hour 41, which strictly overlaps validation start at hour 40, and is purged.*

### Example 2: Rolling Window with `max_train_size=30`
- **Configuration:** $N = 100$ hourly bars, `min_train_size=30`, `max_train_size=30`, `val_size=20`, `step_size=20`, `n_folds=3`, `mode="rolling"`.

| Fold Index | Candidate Train | Purged Index | Clean Train Indices | Validation Indices | Rolling Window Behavior |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **0** | `[0, 30)` | `(29,)` | `0 .. 28` (29 samples) | `30 .. 49` (20 samples) | Anchored at beginning |
| **1** | `[20, 50)` | `(49,)` | `20 .. 48` (29 samples) | `50 .. 69` (20 samples) | Samples `0..19` rolled out |
| **2** | `[40, 70)` | `(69,)` | `40 .. 68` (29 samples) | `70 .. 89` (20 samples) | Samples `0..39` rolled out |

### Example 3: Post-Validation Embargo
- **Configuration:** $N = 50$ hourly bars, `min_train_size=20`, `val_size=10`, `test_size=5`, `embargo=timedelta(hours=4)`.
- Validation Window: indices `20 .. 29` (hours 20 to 29). `val_end` = hour 29.
- Embargo Cutoff: `hour 29 + 4h = hour 33`.
- Embargoed Samples: indices `(30, 31, 32)` (timestamps hours 30, 31, and 32).
- Fold Test Partition: indices `(33, 34, 35, 36, 37)` (starts at hour 33, exactly after embargo expires).

---

# SECTION 4 — Test Execution & Verification Results

All tests were executed using `.venv\Scripts\python.exe` (Python 3.14.7).

### 1. New Walk-Forward Splitter Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/ml/test_walk_forward_splitter.py -v`

```text
tests/ml/test_walk_forward_splitter.py::test_basic_expanding_window_splits PASSED [  8%]
tests/ml/test_walk_forward_splitter.py::test_rolling_window_max_training_size PASSED [ 16%]
tests/ml/test_walk_forward_splitter.py::test_purging_overlapping_horizons_1h_and_24h PASSED [ 25%]
tests/ml/test_walk_forward_splitter.py::test_irregular_timestamps_and_non_hourly_data PASSED [ 33%]
tests/ml/test_walk_forward_splitter.py::test_embargo_boundaries PASSED   [ 41%]
tests/ml/test_walk_forward_splitter.py::test_chronological_ordering_and_partition_disjointness PASSED [ 50%]
tests/ml/test_walk_forward_splitter.py::test_no_label_leakage_between_train_val_and_final_test PASSED [ 58%]
tests/ml/test_walk_forward_splitter.py::test_insufficient_data_and_invalid_configuration PASSED [ 66%]
tests/ml/test_walk_forward_splitter.py::test_duplicate_and_invalid_timestamps PASSED [ 75%]
tests/ml/test_walk_forward_splitter.py::test_deterministic_splits_across_repeated_runs PASSED [ 83%]
tests/ml/test_walk_forward_splitter.py::test_alignment_with_source_records PASSED [ 91%]
tests/ml/test_walk_forward_splitter.py::test_deliberate_leakage_case_excluded_and_caught PASSED [100%]

============================= 12 passed in 1.37s ==============================
```

### 2. Complete ML Layer Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/ml -v`

```text
============================= 38 passed in 1.97s ==============================
```

### 3. Prediction Validation Regression Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/prediction_validation tests/signal_engine/test_prediction_bridge.py tests/signal_engine/test_evaluation_runner.py -v`

```text
============================= 39 passed in 4.47s ==============================
```

### 4. Backtesting Hardening Regression Test Suite
Command: `.venv\Scripts\python.exe -m pytest tests/backtesting/test_backtest_hardening.py -v`

```text
============================= 10 passed in 2.45s ==============================
```

### 5. Static Code Analysis & Type Checking
- `ruff check`: **Passed with 0 errors**.
- `ruff format --check`: **Passed with 0 formatting changes**.
- `mypy ml tests/ml/test_walk_forward_splitter.py`: **Passed with 0 errors in target modules**.

---

# SECTION 5 — Limitations and Unimplemented Capabilities

1. **Feature Preprocessing Fit/Transform:** This task implements the sample and index splitter only. Preprocessing normalization (e.g. Z-score scaling fitted strictly on training indices) is not implemented and is designated for `TASK-ML-002`.
2. **Concrete Model Training:** This task does not implement or wrap trainable ML algorithms (LightGBM, XGBoost, etc.).
3. **Multi-Symbol Synchronization:** The splitter processes single-symbol time series or pre-aligned panels; multi-symbol asynchronous bar alignment across different session calendars (e.g. PSX vs. Crypto) is not handled in this splitter.
4. **Session-Aware Horizon Clocks:** On PSX, overnight and weekend hours are non-trading periods. The splitter operates on the timestamps provided on each sample; session calendar translation must be performed before passing samples to the splitter.

---

# SECTION 6 — Safety Confirmation & Governance

- **Safety Flags:**
  - `LIVE_TRADING_ENABLED = False` (Preserved in [`config/settings.py`](../../../config/settings.py)).
  - `PAPER_TRADING_ENABLED = False` (Preserved in [`config/settings.py`](../../../config/settings.py)).
  - PMEX connector remains bypassed.
- **Git Preservation:**
  - Zero pre-existing modified or untracked files were reset, cleaned, stashed, staged, or committed.
  - New files created:
    - `ml/validation/__init__.py`
    - `ml/validation/contracts.py`
    - `ml/validation/exceptions.py`
    - `ml/validation/walk_forward.py`
    - `tests/ml/test_walk_forward_splitter.py`
    - `development/02_PHASES/phase_paper/TASK-ML-001-WALK-FORWARD-SPLITTER-REPORT.md`
  - Modified files:
    - `ml/__init__.py` (Public re-exports)
    - `ml/exceptions.py` (Walk-forward exception classes)
- **TIOS Integrity:**
  - `python scripts/sync_tios_status.py`: Complete.
  - `python scripts/validate_tios.py`: Passed with 0 warnings and 0 errors.

---

# SECTION 7 — Recommended Next Task

**Recommended Next Task:** **`TASK-ML-002` — Stateful Feature Normalization & Preprocessing Pipeline**

- **Priority:** High
- **Type:** Controlled Implementation + Unit Testing
- **Prerequisite:** `TASK-ML-001` (Walk-Forward Splitter complete)
- **Objective:** Upgrade `ml/features/feature_pipeline.py` with `StatefulFeaturePipeline(ABC)` declaring `fit(train_samples)` and `transform(test_samples)`. Implement robust, leakage-free Z-score and MinMax scalers that fit parameters strictly on training indices produced by `PurgedWalkForwardSplitter`.
