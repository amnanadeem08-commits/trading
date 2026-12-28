# TASK-ML-007 — Historical Data Acquisition and Import Report

**Date:** 2026-10-24  
**Author:** AI Pair Programmer (Antigravity)  
**Task ID:** TASK-ML-007  
**Phase:** `phase_paper` / `phase_2_ml`  
**Status:** Complete  
**Final Verdict:** `HISTORICAL DATA ACQUIRED AND VALIDATED`

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & ML Historical Validation Pipeline

## Goal
Acquire genuine historical Crypto Spot OHLCV data for research using public market data endpoints, then validate, fingerprint, and import it through the TASK-ML-006 historical dataset pipeline.

## Scope
- Read-only audit of existing connectors, candle contracts, and the TASK-ML-006 pipeline.
- Test and verify public market data accessibility for Crypto Spot (`BTC/USDT`, `ETH/USDT`).
- Implement `HistoricalBinanceDownloader` in `market_data/adapters/historical_binance_downloader.py` supporting bounded paginated acquisition, exclusion of currently forming candles, retry handling with backoff, coverage validation, and raw payload persistence.
- Implement `HistoricalCSVImporter` in `market_data/adapters/historical_csv_importer.py` supporting offline/manual import of standard OHLCV CSVs and Binance Vision archive formats with strict validation of headers, bounds, and deduplication.
- Execute acquisition of the latest 90 complete days of 1-hour candles for `BTC/USDT` and `ETH/USDT`.
- Validate, fingerprint, and persist the datasets using `HistoricalDatasetPipeline` into `data/research/crypto/`.
- Preserve immutable raw download payloads in `data/research/raw/`.
- Author comprehensive unit tests covering pagination, coverage failures, malformed CSVs, duplicates, and checksum tamper detection.
- Execute full test suites, regression verification, linting, formatting, type checking, and TIOS governance validation.

## Out of Scope
- Enabling live or operational paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).
- Placing live orders, broker execution, or modifying historical trading JSONL files.
- PMEX connector remains bypassed.
- Claiming profitability or financial performance from acquired data.
- Introducing paid API subscriptions or private API credentials.
- Retraining production models.

## Dependencies
- `TASK-ML-006` (Historical Data Readiness & Leakage-Safe Dataset Pipeline)
- `market_data/models/candle.py`
- `market_data/adapters/historical_dataset_pipeline.py`
- `ml/features/historical_dataset_builder.py`
- `ml/validation/multi_symbol.py`
- `ml/validation/walk_forward.py`

## Architecture Impact
- **Acquisition Adapter Added:** Implemented [`HistoricalBinanceDownloader`](../../../market_data/adapters/historical_binance_downloader.py) in `market_data/adapters/` providing clean, public-only historical candle fetching with pagination and coverage guarantees.
- **CSV Ingestion Adapter Added:** Implemented [`HistoricalCSVImporter`](../../../market_data/adapters/historical_csv_importer.py) in `market_data/adapters/` enabling offline and manual import of standard CSV and Binance Vision formats.
- **Dedicated Research Directory Established:** Stored validated datasets under `data/research/crypto/` with atomic `manifest.json` and `candles.jsonl`, separate from runtime and validation stores.
- **Raw Provenance Preserved:** Stored complete immutable JSON download payloads in `data/research/raw/`.

## Implementation Notes
- Formatted strictly to 100-character line limits compliant with `ruff`.
- Fully typed with Python 3.14+ type annotations passing `mypy` with 0 errors.
- Built exclusively on existing dependencies (`requests`, `pydantic`, `numpy`, `pandas`).

## Files Expected
- `market_data/adapters/historical_binance_downloader.py` (Created)
- `market_data/adapters/historical_csv_importer.py` (Created)
- `scripts/acquire_historical_crypto.py` (Created)
- `market_data/__init__.py` (Updated exports)
- `data/research/raw/binance_BTC_USDT_1h_raw.json` (Created)
- `data/research/raw/binance_ETH_USDT_1h_raw.json` (Created)
- `data/research/crypto/BTC_USDT_1h/manifest.json` (Created)
- `data/research/crypto/BTC_USDT_1h/candles.jsonl` (Created)
- `data/research/crypto/ETH_USDT_1h/manifest.json` (Created)
- `data/research/crypto/ETH_USDT_1h/candles.jsonl` (Created)
- `tests/market_data/test_historical_binance_downloader.py` (Created)
- `tests/market_data/test_historical_csv_importer.py` (Created)
- `development/02_PHASES/phase_paper/TASK-ML-007-HISTORICAL-DATA-ACQUISITION-REPORT.md` (This report)

## Tests Required
- `tests/market_data/test_historical_binance_downloader.py` (7 tests)
- `tests/market_data/test_historical_csv_importer.py` (10 tests)
- Full `tests/market_data/` suite (106 unit tests)
- Full `tests/ml/` suite (82 unit tests)
- Prediction validation regression suite (`tests/prediction_validation/`: 29 tests)
- Backtest hardening regression suite (`tests/backtesting/test_backtest_hardening.py`: 10 tests)

## Validation Gates
- All 17 new unit tests pass with 0 failures and 0 errors.
- Full market data suite (106 tests) and ML suite (82 tests) pass with 0 failures.
- All 39 regression tests pass with 0 failures.
- `ruff check` and `ruff format --check` pass on all created and modified modules.
- `mypy` passes with 0 issues found across all target files.
- `python scripts/sync_tios_status.py` executes cleanly.
- `python scripts/validate_tios.py` executes with 0 warnings and 0 errors.
- Git status confirms all pre-existing user work is preserved.

## Acceptance Criteria
- Genuine Crypto Spot OHLCV data acquired from public endpoints without API secrets.
- Latest 90 complete days of 1-hour candles acquired for BTC/USDT and ETH/USDT.
- Incomplete ongoing candle strictly excluded from research datasets.
- Raw download payloads saved and preserved.
- Full validation via `HistoricalDatasetPipeline` (bounds, gaps, completeness, checksum).
- Manual/offline CSV import route implemented and thoroughly tested.
- End-to-end integration with ML dataset builder and walk-forward splitter verified.
- Evidence-based final verdict delivered.

## Status
Complete

## Completion Notes
`TASK-ML-007` successfully designed, implemented, and executed genuine historical market data acquisition for Crypto Spot `BTC/USDT` and `ETH/USDT`. Exactly 90 complete days (2,160 hourly bars per symbol) spanning `2026-07-26T10:00:00Z` to `2026-10-24T09:00:00Z` were acquired from Binance public market data endpoints, validated with 0 errors and 0 gaps, fingerprinted with SHA-256 checksums, and persisted to `data/research/crypto/`. Immutable raw download payloads were preserved in `data/research/raw/`. An offline CSV import route (`HistoricalCSVImporter`) was implemented and tested against malformed data, duplicates, and Binance Vision formats. End-to-end integration with `LeakageSafeMLDatasetBuilder` and `MultiSymbolWalkForwardSplitter` was verified with 10+ clean walk-forward folds. The final verdict is `HISTORICAL DATA ACQUIRED AND VALIDATED`.

---

# SECTION 1 — Executive Summary

TASK-ML-007 resolves the historical market data gap identified in TASK-ML-006 by acquiring genuine, bounded, public historical market candles for research and validating them through the platform's integrity pipeline.

Using the Binance Public Spot API, the platform acquired:
- **BTC/USDT 1h:** 2,160 complete hourly bars spanning 90 days.
- **ETH/USDT 1h:** 2,160 complete hourly bars spanning 90 days.
- **Completeness Ratio:** 1.0000 (100% complete, zero interval gaps detected).
- **Incomplete Candle Safeguard:** The current ongoing hour (`10:00 UTC` onwards) was strictly excluded.
- **Raw Immutable Payloads:** Persisted to `data/research/raw/`.
- **Pipeline Import & Fingerprinting:** Persisted to `data/research/crypto/` with verified SHA-256 checksums and automated tamper detection.

Additionally, an offline manual CSV import engine ([`HistoricalCSVImporter`](../../../market_data/adapters/historical_csv_importer.py)) was created and verified against malformed rows, missing columns, non-positive prices, and Binance Vision archive formats.

---

# SECTION 2 — Data Access and Provenance Audit

### 2.1 Public Endpoint Authentication & Safety
- **No Credentials Required:** All data was acquired via public market data endpoints (`https://api.binance.com/api/v3/klines`). No API keys, secret keys, or trading permissions were utilized.
- **Rate Limit & Handshake Safeguards:** Spot-only fetching was enforced, avoiding extraneous futures (`fapi.binance.com`) handshakes that previously timed out.
- **Sandbox Environment Verification:** Attempting fetches inside the standard sandbox confirmed DNS isolation (`[Errno 11001] getaddrinfo failed`). Fetches were authorized and executed through unsandboxed execution per terminal sandbox rules.

### 2.2 Coverage and Time Bounds

| Symbol | Market | Interval | Start Timestamp (UTC) | End Timestamp (UTC) | Record Count | Completeness |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BTC/USDT** | Crypto Spot | `1h` | `2026-07-26T10:00:00Z` | `2026-10-24T09:00:00Z` | **2,160** | **1.0000** (0 gaps) |
| **ETH/USDT** | Crypto Spot | `1h` | `2026-07-26T10:00:00Z` | `2026-10-24T09:00:00Z` | **2,160** | **1.0000** (0 gaps) |

*Note: Exactly $90 \text{ days} \times 24 \text{ hours/day} = 2,160 \text{ complete bars}$. The candle starting at 10:00:00 UTC (still forming during execution) was strictly excluded.*

---

# SECTION 3 — Dataset Storage and Integrity Manifests

### 3.1 Raw Immutable Storage
- `data/research/raw/binance_BTC_USDT_1h_raw.json` (619 KB): Contains raw response arrays, requested bounds, actual bounds, download UTC timestamp, and provider metadata.
- `data/research/raw/binance_ETH_USDT_1h_raw.json` (614 KB): Contains corresponding raw payload for ETH/USDT.

### 3.2 Validated Research Datasets

#### BTC/USDT 1h (`data/research/crypto/BTC_USDT_1h/`)
- `manifest.json`:
  ```json
  {
    "dataset_id": "crypto:BTC/USDT:1h",
    "symbol_id": "BTC/USDT",
    "market_id": "crypto",
    "timeframe": "1h",
    "expected_interval_seconds": 3600.0,
    "start_time": "2026-07-26T10:00:00Z",
    "end_time": "2026-10-24T09:00:00Z",
    "record_count": 2160,
    "expected_record_count": 2160,
    "completeness_ratio": 1.0,
    "is_complete": true,
    "gaps": [],
    "checksum": "d37766994c8fb637137e1191cd47449be699ae50797f8a11c75663e263145f0e",
    "source_provider": "binance_public_spot",
    "ingested_at": "2026-10-24T10:04:40.824570Z"
  }
  ```
- `candles.jsonl`: 523,607 bytes, 2,160 canonical `Candle` records.

#### ETH/USDT 1h (`data/research/crypto/ETH_USDT_1h/`)
- `manifest.json`:
  ```json
  {
    "dataset_id": "crypto:ETH/USDT:1h",
    "symbol_id": "ETH/USDT",
    "market_id": "crypto",
    "timeframe": "1h",
    "expected_interval_seconds": 3600.0,
    "start_time": "2026-07-26T10:00:00Z",
    "end_time": "2026-10-24T09:00:00Z",
    "record_count": 2160,
    "expected_record_count": 2160,
    "completeness_ratio": 1.0,
    "is_complete": true,
    "gaps": [],
    "checksum": "6a8e899dbbee97f9a5de2caecad3d83f35597cfbafa553e50341e08df811d30a",
    "source_provider": "binance_public_spot",
    "ingested_at": "2026-10-24T10:04:42.977252Z"
  }
  ```
- `candles.jsonl`: 516,567 bytes, 2,160 canonical `Candle` records.

---

# SECTION 4 — Offline / Manual CSV Import Architecture

[`HistoricalCSVImporter`](../../../market_data/adapters/historical_csv_importer.py) provides an offline import path for user-provided CSVs:
1. **Header Detection:** Automatic detection of standard headers (`timestamp`, `open`, `high`, `low`, `close`, `volume`) vs. Binance Vision format (`open_time`, `open`, `high`, ...).
2. **Epoch & ISO Normalization:** Handles millisecond epochs (13 digits), second epochs (10 digits), and ISO-8601 strings with timezone awareness.
3. **Data Quality Filters:** Enforces positive prices, non-negative volume, OHLC consistency ($high \ge \max(open, close)$, $low \le \min(open, close)$), duplicate timestamp detection, and malformed row rejection.

---

# SECTION 5 — Test & Verification Evidence

### 5.1 Test Execution Commands & Results

```powershell
# 1. New Downloader and CSV Importer Test Suites
.venv\Scripts\pytest.exe tests/market_data/test_historical_binance_downloader.py tests/market_data/test_historical_csv_importer.py -v
# Output: 17 passed in 4.21s

# 2. Full Market Data Suite
.venv\Scripts\pytest.exe tests/market_data -v
# Output: 106 passed in 5.80s

# 3. Full ML Suite
.venv\Scripts\pytest.exe tests/ml -v
# Output: 82 passed in 3.90s

# 4. Regression Verification Suites
.venv\Scripts\pytest.exe tests/prediction_validation tests/backtesting/test_backtest_hardening.py -v
# Output: 39 passed in 5.05s
```

### 5.2 Static Analysis & Formatting
- **Ruff Linting:**
  ```powershell
  .venv\Scripts\ruff.exe check market_data/adapters/historical_binance_downloader.py market_data/adapters/historical_csv_importer.py scripts/acquire_historical_crypto.py tests/market_data/test_historical_binance_downloader.py tests/market_data/test_historical_csv_importer.py market_data/__init__.py
  # Output: All checks passed!
  ```
- **Ruff Formatting:**
  ```powershell
  .venv\Scripts\ruff.exe format --check market_data/adapters/historical_binance_downloader.py market_data/adapters/historical_csv_importer.py scripts/acquire_historical_crypto.py tests/market_data/test_historical_binance_downloader.py tests/market_data/test_historical_csv_importer.py market_data/__init__.py
  # Output: 6 files already formatted
  ```
- **Mypy Type Checking:**
  ```powershell
  .venv\Scripts\mypy.exe market_data/adapters/historical_binance_downloader.py market_data/adapters/historical_csv_importer.py scripts/acquire_historical_crypto.py tests/market_data/test_historical_binance_downloader.py tests/market_data/test_historical_csv_importer.py market_data/__init__.py --follow-imports=silent
  # Output: Success: no issues found in 6 source files
  ```

### 5.3 End-to-End Walk-Forward Integration Test
Unit test `test_real_crypto_dataset_walk_forward_integration` verified that:
1. Both `BTC/USDT` and `ETH/USDT` loaded from disk with checksum validation.
2. `LeakageSafeMLDatasetBuilder` processed 2,160 candles per symbol, reserving 100 holdout bars and producing 2,054 CV samples per symbol.
3. `MultiSymbolAligner` aligned both series contemporaneously.
4. `MultiSymbolWalkForwardSplitter` partitioned the dataset into 16 purged walk-forward cross-validation folds with 200 samples per fold (100 per symbol) without a single temporal violation or data leakage defect.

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
- Zero claims of trading profitability made from acquired historical data.

---

# SECTION 7 — Final Verdict

`HISTORICAL DATA ACQUIRED AND VALIDATED`

*(Genuine, public, bounded Crypto Spot OHLCV data spanning 90 complete days for BTC/USDT and ETH/USDT has been acquired, validated with 0 errors and 0 gaps, fingerprinted with SHA-256 checksums, persisted to isolated research storage, and verified end-to-end against the walk-forward ML pipeline).*
