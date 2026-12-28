# TASK-VALIDATION-004 — Production Auto-Logging Wire-Up

## Sprint

Sprint-004 — Prediction Outcome Validation

## Goal

Wire the existing pure scanner signal mapper (`map_scanner_dict`) and prediction bridge (`bridge_signal_to_predictions`) into the production scan paths in `main.py` and `api/runtime.py`, persisting eligible scanned signals into a shared durable `FilePredictionValidationStore` (`PREDICTION_VALIDATION_STORAGE_DIR`, fallback `data/validation`) so they can be evaluated on-demand by `scripts/evaluate_predictions.py`.

## Scope

- **Auto-Logging Engine:** Add `signal_engine/adapters/scanner_auto_logger.py` (`auto_log_scanner_results`) to safely map scanner rows to `ExplainableSignal`, bridge them to `PredictionRecord`, and persist them to `FilePredictionValidationStore`.
- **Production Scan Wiring:** Wire auto-logging into `main.py` (`scan_market`) and `api/runtime.py` (`_scan_rows`, `_compute_psx_scanner_payload`, `_compute_pmex_scanner_payload`).
- **Prediction Identity & Idempotent Deduplication:** Rely on existing deterministic prediction IDs (`pred_sig_<market>_<symbol>_<hash>_<horizon>`) and `FilePredictionValidationStore` idempotency so repeated scans do not create duplicate records on disk, while genuinely new signals remain eligible.
- **Fail-Safe & Observability:** Guarantee mapping or storage write failures never crash or disrupt legacy scanner execution, Excel exports, or API response schemas, while logging structured warnings with market and failure context. Never report a prediction as persisted if store write fails.
- **Storage & CLI Alignment:** Ensure `scripts/evaluate_predictions.py` and the auto-logger read the shared storage directory configured via `PREDICTION_VALIDATION_STORAGE_DIR`, falling back to `data/validation`.
- **Focused Integration Tests:** Add comprehensive integration tests verifying production auto-logging, deduplication, fail-safe error isolation, Excel/API schema preservation, and on-demand CLI evaluation compatibility.

## Out of Scope

- Live orders, broker write operations, trading execution, or leverage.
- Background schedulers, daemons, cron jobs, or automatic recurring evaluations.
- Automated model retraining, online learning, or dynamic parameter optimization.
- Modifications to the 34 YAML configuration files protected by configuration hash.
- Modifying legacy scanner return structures or breaking existing API schemas.

## Dependencies

- `prediction_validation` durable persistence (`FilePredictionValidationStore`, `PredictionRecord`)
- `signal_engine.adapters.scanner_signal_mapper` (`map_scanner_dict`, `ScannerMappingError`)
- `signal_engine.validation.prediction_bridge` (`bridge_signal_to_predictions`)
- `scripts.evaluate_predictions` (`evaluate_stored_predictions`)

## Architecture Impact

- Respects all 33 import-linter contracts: `prediction_validation` remains pure and does not import `signal_engine` or `connectors`.
- `signal_engine` imports `prediction_validation` for recording predictions.
- `main.py` and `api/runtime.py` invoke `signal_engine.adapters.scanner_auto_logger`.
- Zero live execution or broker write imports. Read-only market data and append-only validation persistence only.

## Implementation Notes

- Storage path: uses `PREDICTION_VALIDATION_STORAGE_DIR`, falling back to `data/validation`.
- Prediction identity & deduplication: uses deterministic `prediction_id` from `bridge_signal_to_predictions` (`pred_sig_<market>_<symbol>_<hash>_<horizon>`). `FilePredictionValidationStore.record_prediction` ensures repeated scans do not append duplicate lines to `predictions.jsonl`.
- Fail-safe & observable: mapping and store write exceptions are caught, logged as structured warnings with market/symbol context, and do not crash scanner/API callers.
- Scope bounds: zero background schedulers, zero live trading, zero automated retraining.

## Files Expected

- `signal_engine/adapters/scanner_auto_logger.py`
- `signal_engine/adapters/__init__.py`
- `signal_engine/__init__.py`
- `main.py`
- `api/runtime.py`
- `scripts/evaluate_predictions.py`
- `tests/integration/test_production_auto_logging.py`

## Tests Required

- Production auto-logging unit and integration tests across Crypto, PSX, and PMEX scan paths.
- Deduplication verification: repeated scans of identical rows produce zero duplicates in `predictions.jsonl`.
- New signal verification: scans with new timestamps or distinct symbols create valid new prediction records.
- Fail-safe isolation: malformed rows, missing fields, or storage write errors log actionable warnings without crashing scanner/API execution.
- Excel output and API response schema regression tests verifying 100% backward compatibility.
- CLI evaluation compatibility: verifying `evaluate_stored_predictions` reads and evaluates auto-logged records.

## Validation Gates

- Architecture validation gate (`scripts/validate_architecture.py`)
- Import-linter gate (`lint-imports`)
- Configuration hash validation (`scripts/validate_configuration.py`)
- Targeted pytest suite for auto-logging and integration paths
- TIOS status and integrity sync (`scripts/validate_tios.py`)

## Acceptance Criteria

- [x] Production scan paths in `main.py` and `api/runtime.py` invoke auto-logging.
- [x] Mapped directional signals persist to `predictions.jsonl` in the configured storage directory.
- [x] Repeated scans of the same signal do not create duplicate predictions.
- [x] Genuinely new signals append new predictions.
- [x] Scanner mapping or store write errors log structured warnings without crashing scanner or API responses.
- [x] Legacy scanner outputs, Excel sheets, and API response schemas remain 100% backward compatible.
- [x] CLI runner `scripts/evaluate_predictions.py` successfully reads and evaluates auto-logged records.
- [x] All architecture, import-linter, and TIOS validation checks pass with 0 errors.

## Status

complete

## Completion Notes

- Implemented `auto_log_scanner_results` in `signal_engine/adapters/scanner_auto_logger.py`:
  - Accepts `pd.DataFrame`, `Sequence[Mapping]`, or records without mutating inputs.
  - Automatically maps scanner records with `map_scanner_dict`, bridges with `bridge_signal_to_predictions`, and appends predictions to `FilePredictionValidationStore`.
  - Enforces strict fail-safe isolation: mapping errors, invalid rows, or disk write exceptions log actionable warnings and are skipped without crashing callers. Failed writes are never reported as persisted.
  - Reached 100% branch coverage (67 stmts, 20 branches, 0 missing).
- Wired production scan paths:
  - `main.py`: In `scan_market()`, attached technical indicators and bar timestamp to crypto results without breaking legacy return format; wired `auto_log_scanner_results(df_result, default_market_id=market)` across Crypto, PSX, and PMEX scan paths.
  - `api/runtime.py`: Wired `auto_log_scanner_results` into `_compute_psx_scanner_payload` and `_compute_pmex_scanner_payload` (with `_scan_rows` delegating directly to `main.scan_market("crypto")`).
  - `scripts/evaluate_predictions.py`: Aligned `--storage-dir` CLI default with `PREDICTION_VALIDATION_STORAGE_DIR` (falling back to `data/validation`).
- Implemented 12 comprehensive integration tests in `tests/integration/test_production_auto_logging.py`:
  - Multi-market ingestion (Crypto, PSX, PMEX).
  - DataFrame non-mutation.
  - Idempotent deduplication (repeated scans on the same bar produce zero duplicate records in `predictions.jsonl`).
  - New signal eligibility (new timestamps append new records).
  - HOLD and status signal bypassing.
  - Malformed row resilience and storage write error containment.
  - End-to-end `main.scan_market` execution and Excel workbook compatibility.
  - End-to-end `api/runtime` execution and API response schema compatibility.
  - End-to-end evaluation runner execution against auto-logged predictions.
- Verification:
  - All 119 unit and integration tests passing.
  - All 33 import-linter contracts kept with 0 broken.
  - AST architecture rules scanned 859 files with 0 violations.
  - Configuration hash matches across all 34 protected files.
  - Zero live trading, zero broker write operations, zero model retraining, and zero background schedulers.
