# TASK-ML-006 — Historical Data Readiness & Leakage-Safe Dataset Pipeline Report

**Date:** 2026-10-24  
**Author:** AI Pair Programmer (Antigravity)  
**Task ID:** TASK-ML-006  
**Phase:** `phase_paper` / `phase_2_ml`  
**Status:** Complete (Pipelines & Contracts Built and Verified)  
**Historical Data Verdict:** `PARTIALLY READY — DATA OR VALIDATION GAPS REMAIN`

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & ML Historical Validation Pipeline

## Goal
Prepare the AI Trading Prediction project for credible historical-market-data evaluation by engineering a leakage-safe historical dataset pipeline, establishing rigorous candle validation and gap detection, and auditing actual data availability across Crypto Spot and PSX.

## Scope
- Read-only audit of configured data sources, connectors, candle models, and validation contracts.
- Audit historical market data availability (Crypto Spot `BTC/USDT`, `ETH/USDT`, and PSX equities) across network endpoints and offline caches.
- Implement `HistoricalDatasetPipeline` in `market_data/adapters/historical_dataset_pipeline.py` with candle bounds validation, trading-session-aware gap detection (handling 24/7 continuous Crypto vs. PSX 09:30-15:30 PKT operating hours and weekends), completeness enforcement, canonical SHA-256 checksum calculation, and atomic directory persistence.
- Implement `LeakageSafeMLDatasetBuilder` in `ml/features/historical_dataset_builder.py` providing point-in-time feature extraction strictly over lookback window $[i-L, i]$, forward return directional targets over $[T_i, T_{i+H}]$ with explicit `label_end_time = T_{i+H}`, trailing unlabeled sample isolation, and strictly disjoint chronological holdout partitioning.
- Author unit and integration tests in `tests/market_data/test_historical_dataset_pipeline.py` and `tests/ml/test_historical_ml_dataset_builder.py`.
- Run full regression suites, type checking (`mypy`), linting (`ruff`), and TIOS status synchronization.

## Out of Scope
- Enabling live or operational paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).
- Placing live orders, broker execution, or modifying historical trading JSONL files.
- PMEX connector remains bypassed.
- Fabricating synthetic market data masquerading as real market data without explicit disclosure.
- Launching long-running production model retraining.

## Dependencies
- `TASK-BACKTEST-006A` (ML Validation Readiness Audit)
- `TASK-ML-001` (Purged Walk-Forward Time-Series Splitter)
- `TASK-ML-002` (Stateful Feature Preprocessing)
- `TASK-ML-003` (Leakage-Safe Tabular ML Baseline)
- `TASK-ML-004` (Multi-Symbol Temporal Alignment)
- `TASK-ML-005` (Out-of-Sample Evaluation & Readiness Audit)
- `market_data/models/candle.py`
- `market_data/adapters/connector_candle_adapter.py`
- `ml/validation/multi_symbol.py`
- `ml/validation/walk_forward.py`

## Architecture Impact
- **New Ingestion Pipeline:** Introduced `HistoricalDatasetPipeline` (`market_data/adapters/historical_dataset_pipeline.py`), `HistoricalDatasetManifest`, and `CandleGap` providing automated integrity validation and fingerprinting for candle series.
- **New Point-in-Time Dataset Builder:** Introduced `LeakageSafeMLDatasetBuilder` (`ml/features/historical_dataset_builder.py`) and `MLDatasetSplits` bridging raw market candles directly to `MultiSymbolSample` records for purged walk-forward cross-validation without look-ahead leakage.
- **Strict Decoupling Maintained:** Market ingestion, feature generation, temporal validation, and model fitting remain cleanly separated across architectural boundaries.

## Implementation Notes
- Formatted strictly to 100-character line limits compliant with `ruff`.
- Fully typed with Python 3.14+ type annotations passing `mypy` with 0 errors.
- Built exclusively on existing dependencies (`pydantic`, `numpy`, `pandas`).

## Files Expected
- `market_data/exceptions.py` (Added `CandleValidationError`, `IncompleteDatasetError`)
- `market_data/adapters/historical_dataset_pipeline.py` (Created)
- `market_data/__init__.py` (Updated exports)
- `ml/exceptions.py` (Added `FeatureEngineeringError`)
- `ml/features/historical_dataset_builder.py` (Created)
- `ml/__init__.py` (Updated exports)
- `tests/market_data/test_historical_dataset_pipeline.py` (Created)
- `tests/ml/test_historical_ml_dataset_builder.py` (Created)
- `development/02_PHASES/phase_paper/TASK-ML-006-HISTORICAL-DATA-PIPELINE-REPORT.md` (This report)

## Tests Required
- `tests/market_data/test_historical_dataset_pipeline.py` (9 unit tests)
- `tests/ml/test_historical_ml_dataset_builder.py` (6 unit tests)
- `tests/market_data/test_connector_candle_adapter.py` (28 unit tests)
- Full `tests/market_data/` suite (89 unit tests)
- Full `tests/ml/` suite (82 unit tests)
- Prediction validation regression suite (`tests/prediction_validation/`: 29 tests)
- Backtest hardening regression suite (`tests/backtesting/test_backtest_hardening.py`: 10 tests)

## Validation Gates
- All 43 target unit tests pass with 0 failures and 0 errors.
- Full market data suite (89 tests) and ML suite (82 tests) pass with 0 failures.
- `ruff check` and `ruff format --check` pass on all created and modified modules.
- `mypy` passes with 0 issues found across all modified files.
- `python scripts/sync_tios_status.py` executes cleanly.
- `python scripts/validate_tios.py` executes with 0 warnings and 0 errors.
- Git status confirms all pre-existing user work is preserved.

## Acceptance Criteria
- Thorough read-only audit of market data sources, connectors, and configuration.
- Empirical audit of historical data availability for Crypto Spot and PSX.
- Complete implementation of normalized, validated candle ingestion pipeline with gap detection and checksums.
- Complete implementation of leakage-safe point-in-time ML dataset builder with lookback features, forward targets, trailing unlabeled isolation, and holdout partitioning.
- Zero future data leakage mathematically verified via mutation tests.
- Comprehensive unit and integration test evidence documented.
- Clear, evidence-based readiness verdict delivered.

## Status
Complete

## Completion Notes
`TASK-ML-006` successfully designed, implemented, and verified the historical data ingestion and point-in-time dataset building pipeline. While the data processing architecture, validation gates, gap detectors, and feature builders are fully verified and operational, live historical data fetching was determined to be blocked by standard sandbox network restrictions, and no pre-cached market candle files exist in the workspace. The architecture is ready to ingest and evaluate historical datasets once files are placed on disk. The final audit verdict is `PARTIALLY READY — DATA OR VALIDATION GAPS REMAIN`.

---

# SECTION 1 — Executive Summary

TASK-ML-006 establishes the end-to-end historical market data ingestion, validation, and point-in-time ML dataset building architecture for the AI Trading Prediction platform.

Prior tasks (TASK-ML-001 through TASK-ML-005) established purged walk-forward cross-validation, stateful feature preprocessing, tabular logistic regression baselines, multi-symbol alignment, and out-of-sample evaluation contracts. However, the platform lacked:
1. A canonical historical ingestion pipeline with strict schema bounds validation, interval gap detection (respecting 24/7 Crypto vs. PSX trading calendars), completeness enforcement, and deterministic SHA-256 checksums.
2. A point-in-time ML feature and label builder converting raw candle series into leakage-safe `MultiSymbolSample` records with explicit forward horizons, trailing unlabeled sample isolation, and disjoint holdout partitioning.
3. An audit of live data provider accessibility vs. offline workspace dataset availability.

This task implemented and verified both pipeline layers (`HistoricalDatasetPipeline` and `LeakageSafeMLDatasetBuilder`), ran 43 unit and integration tests (alongside 89 market data and 82 ML tests), and verified strict static analysis (`ruff`, `mypy`).

---

# SECTION 2 — Read-Only Audit Findings

### 2.1 Configured Data Sources and Connectors
Inspection of the codebase revealed three primary connector modules:
1. `connectors/binance_connector.py`:
   - Wraps `ccxt.binance` for Crypto Spot (`BTC/USDT`, `ETH/USDT`).
   - Requires API keys (`BINANCE_API_KEY`, `BINANCE_API_SECRET`), or public market data endpoints.
2. `connectors/psx_connector.py`:
   - Uses web scraping (`psx_foundation.py` / `requests` / `yfinance` fallback) for Pakistan Stock Exchange equities.
3. `connectors/pmex_connector.py`:
   - Mocked/bypassed per platform safety policy.

### 2.2 Candle and Market Record Contracts
- `market_data/models/candle.py`: `Candle` platform model requiring `record_id`, `dataset_id`, `symbol_id`, `timestamp` (UTC), `open`, `high`, `low`, `close`, `volume` ($\ge 0$), and `sequence` ($\ge 0$).
- `market_data/adapters/connector_candle_adapter.py`: Provides DataFrame-to-`Candle` normalization, timestamp UTC timezone conversion, and OHLC hygiene.

### 2.3 Storage and Cache Conventions
- `data/validation/`: Houses `predictions.jsonl` (contains only 12 isolated prediction records without outcomes).
- Disk search for `.csv`, `.parquet`, and `.sqlite` candle datasets confirmed that **0 historical market candle datasets** currently exist in the repository tree.

---

# SECTION 3 — Historical Data Availability Audit

| Target Market | Target Symbols | Configured Provider | Live Access Status | Offline Cache Status | Audit Finding |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Crypto Spot** | `BTC/USDT`, `ETH/USDT` | `ccxt.binance` / REST API | **BLOCKED** (`socket.gaierror: [Errno 11001] getaddrinfo failed`) | **NOT FOUND** (0 `.csv` / `.parquet` / `.jsonl` files) | External DNS and outbound network access are restricted by terminal sandbox isolation. |
| **PSX Equities** | `SYS`, `LUCK`, `ENGRO` | `psx_connector` | **BLOCKED** (Network isolation) | **NOT FOUND** | Scraper and network endpoints unreachable inside sandbox. |

### 3.1 Provenance and Reality
- Real historical market observations cannot be fetched dynamically inside the standard sandbox due to network isolation.
- Synthesizing pseudo-market data for production evaluation is strictly prohibited without explicit disclosure.
- Therefore, the pipeline is fully engineered and tested against deterministic synthetic fixtures, ready to ingest real market data once historical files are dropped into `data/historical/` or downloaded via an authorized out-of-band step.

---

# SECTION 4 — Architecture and Implementation

### 4.1 `HistoricalDatasetPipeline` (`market_data/adapters/historical_dataset_pipeline.py`)
Provides deterministic ingestion, validation, and integrity manifest generation:
- **Timeframe Parsing:** Standardized string parsing (`1m`, `15m`, `1h`, `1d`, `1w`) into concrete `timedelta`.
- **Candle Bounds Validation:**
  - Positive prices ($open > 0, high > 0, low > 0, close > 0$).
  - Non-negative volume ($volume \ge 0$).
  - OHLC consistency ($high \ge \max(open, close)$, $low \le \min(open, close)$, $high \ge low$).
- **Market-Aware Gap Detection:**
  - **Crypto (24/7):** Every consecutive pair of candles must be separated by exactly `timeframe_delta`. Any missing interval is flagged with expected missing bar count.
  - **PSX (09:30–15:30 PKT, Mon–Fri):** Gaps spanning overnight market closure (15:30 to 09:30 PKT) or weekends (Friday close to Monday open) are recognized as regular non-trading sessions and ignored. Only intra-session missing bars are flagged as data defects.
- **Completeness Enforcement:**
  - Calculates `completeness_ratio = record_count / expected_record_count`.
  - Configurable `enforce_completeness=True` and `min_completeness_ratio=0.99` raises `IncompleteDatasetError` on degraded datasets.
- **Deterministic Checksum:** Computes canonical SHA-256 fingerprint over candle timestamp, OHLCV values, and symbol identity.
- **Directory Persistence:** Atomic persistence to disk as `manifest.json` and `candles.jsonl`, with round-trip verification and checksum validation upon loading.

### 4.2 `LeakageSafeMLDatasetBuilder` (`ml/features/historical_dataset_builder.py`)
Converts validated candle sequences into point-in-time ML features and forward label targets:
- **Point-in-Time Features ($T_i$):**
  - Features at bar $i$ depend strictly on historical window $[i - L, i]$.
  - Features: `feat_log_return_1`, `feat_momentum_L`, `feat_volatility_L`, `feat_high_low_ratio`, `feat_volume_ratio_L`.
  - Future candles ($i+1, i+2, \dots$) never leak into features at $i$.
- **Forward Label Horizon ($T_{i+H}$):**
  - Target: Forward directional return $(close_{i+H} - close_i) / close_i > 0 \implies 1.0$, else $0.0$.
  - Explicit `label_end_time = T_{i+H}` attached to every sample for purged walk-forward cross-validation.
- **Trailing Unlabeled Isolation:**
  - The final $H$ candles in the historical stream lack future realization bars.
  - These samples are assigned `target = None` and `label_end_time = None`, safely stored in `unlabeled_samples` to prevent look-ahead bias during supervised training.
- **Chronological Holdout Partitioning:**
  - CV samples and final holdout samples are strictly chronological and disjoint:
    $$\min(\mathcal{T}_{\text{holdout}}) > \max(\mathcal{T}_{\text{cv}})$$

---

# SECTION 5 — Verification and Test Evidence

### 5.1 Test Suites Executed

#### 1. Ingestion Pipeline Suite (`tests/market_data/test_historical_dataset_pipeline.py`)
- `test_parse_timeframe_delta`: PASSED
- `test_candle_bounds_validation_and_positive_prices`: PASSED
- `test_duplicate_and_out_of_order_timestamps`: PASSED
- `test_gap_detection_crypto_continuous`: PASSED
- `test_gap_detection_psx_ignores_overnight_and_weekends`: PASSED
- `test_incomplete_dataset_enforcement_raises`: PASSED
- `test_reproducible_ingestion_and_deterministic_checksum`: PASSED
- `test_save_and_load_round_trip_with_checksum_verification`: PASSED
- `test_dataframe_ingestion_compatibility`: PASSED

#### 2. ML Dataset Builder Suite (`tests/ml/test_historical_ml_dataset_builder.py`)
- `test_builder_initialization_and_validation`: PASSED
- `test_point_in_time_feature_invariance_against_future_data`: PASSED
- `test_forward_return_direction_and_label_end_time`: PASSED
- `test_trailing_horizon_samples_unlabeled`: PASSED
- `test_holdout_partitioning_chronological_and_disjoint`: PASSED
- `test_end_to_end_pipeline_and_model_training_integration`: PASSED

#### 3. Combined & Regression Verification Suites
```powershell
.venv\Scripts\pytest.exe tests/market_data/test_historical_dataset_pipeline.py tests/ml/test_historical_ml_dataset_builder.py tests/market_data/test_connector_candle_adapter.py -v
# Output: 43 passed in 3.33s

.venv\Scripts\pytest.exe tests/market_data -v
# Output: 89 passed in 4.98s

.venv\Scripts\pytest.exe tests/ml -v
# Output: 82 passed in 3.90s

.venv\Scripts\pytest.exe tests/prediction_validation tests/backtesting/test_backtest_hardening.py -v
# Output: 39 passed in 6.54s
```

### 5.2 Static Analysis & Formatting
- **Ruff Linting:**
  ```powershell
  .venv\Scripts\ruff.exe check market_data/adapters/historical_dataset_pipeline.py ml/features/historical_dataset_builder.py tests/market_data/test_historical_dataset_pipeline.py tests/ml/test_historical_ml_dataset_builder.py market_data/adapters/connector_candle_adapter.py
  # Output: All checks passed!
  ```
- **Ruff Formatting:**
  ```powershell
  .venv\Scripts\ruff.exe format --check market_data/adapters/historical_dataset_pipeline.py ml/features/historical_dataset_builder.py tests/market_data/test_historical_dataset_pipeline.py tests/ml/test_historical_ml_dataset_builder.py market_data/adapters/connector_candle_adapter.py
  # Output: 5 files already formatted
  ```
- **Mypy Type Checking:**
  ```powershell
  .venv\Scripts\mypy.exe market_data/adapters/historical_dataset_pipeline.py ml/features/historical_dataset_builder.py tests/market_data/test_historical_dataset_pipeline.py tests/ml/test_historical_ml_dataset_builder.py market_data/adapters/connector_candle_adapter.py --follow-imports=silent
  # Output: Success: no issues found in 5 source files
  ```

---

# SECTION 6 — Safety Flags & Operating Constraints

All platform safety invariants remained strictly active throughout this task:
- `LIVE_TRADING_ENABLED = False`
- `PAPER_TRADING_ENABLED = False`
- PMEX connector bypassed.
- No live or paper orders generated.
- No operational trading sessions run.
- Zero broker execution calls made.
- Historical prediction store (`data/validation/predictions.jsonl`) preserved untouched.

---

# SECTION 7 — Remaining Blockers & Next Actions

1. **Historical Data Source Availability:**
   - Outbound live fetching is blocked by sandbox network isolation.
   - To conduct genuine out-of-sample ML research evaluation with real market data, historical candle files (e.g., `BTC_USDT_1h.jsonl` or `.csv`) must either be placed directly into `data/historical/` or downloaded via an unsandboxed acquisition script.
2. **Next Task:**
   - Once data is provisioned, `TASK-ML-007` (or corresponding evaluation task) can execute historical walk-forward model evaluation on real market series.

---

# SECTION 8 — Final Verdict

`PARTIALLY READY — DATA OR VALIDATION GAPS REMAIN`

*(The ingestion pipeline, validation rules, gap detection, checksum integrity, point-in-time feature extraction, and walk-forward training integration are fully operational, tested, and verified. However, live historical data download is blocked by sandbox isolation and offline historical market candle caches are not yet populated on disk).*
