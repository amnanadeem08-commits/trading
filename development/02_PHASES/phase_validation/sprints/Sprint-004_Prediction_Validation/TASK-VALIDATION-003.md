# TASK-VALIDATION-003 — Durable Validation Storage and Read-Only Candle Adapter

## Sprint

Sprint-004 — Prediction Outcome Validation

## Goal

Provide restart-safe, append-only persistent storage for prediction validation records and outcomes, implement a read-only live candle adapter bridging existing market connectors to the `Candle` contract, and define an explicit scanner-to-signal mapping contract for safe production auto-logging without modifying legacy scanner outputs.

## Scope

- **Phase 1: Durable Append-Only Storage:** File-backed append-only JSONL persistence for `PredictionValidationStore` (`predictions.jsonl` and `outcomes.jsonl`) with startup recovery, corrupt line resilience, and terminal outcome immutability.
- **Phase 2: Live Market Candle Adapter:** Read-only adapter converting existing connector DataFrames (`fetch_ohlcv_df`, `fetch_psx_ohlcv_df`, `fetch_pmex_ohlcv_df`) into ordered, timezone-aware `tuple[Candle, ...]` satisfying `CandleProvider`.
- **Phase 3: Scanner Signal Mapping Contract:** Explicit, typed mapper from scanner result rows to `ExplainableSignal` preserving legacy DataFrame behavior.
- **Phase 4: Callable Evaluation Entry Point:** Explicitly callable evaluation function and CLI runner (`scripts/evaluate_predictions.py`) for on-demand outcome validation.

## Out of Scope

- Automatic unattended background scheduling, recurring threads, or cron jobs.
- Direct live order placement, execution, broker write operations, futures, or leverage.
- Automated model retraining, online learning, or dynamic parameter optimization.
- Database servers, ORMs, or cross-cutting schema migrations.
- Modifications to existing FastAPI route schemas, Streamlit presentation tabs, or legacy scanner return types.

## Dependencies

- `prediction_validation` core contracts (`PredictionRecord`, `ValidationOutcomeRecord`, `PredictionValidationStore`, `PredictionValidationService`)
- `signal_engine.validation` bridge and runner (`bridge_signal_to_predictions`, `PredictionValidationListener`, `PredictionEvaluationRunner`)
- `market_data.models.candle` (`Candle`)
- `connectors` read-only fetchers (`binance_connector`, `psx_connector`, `pmex_connector`)

## Architecture Impact

- Purely additive persistence and connector adapter layers.
- Respects import-linter boundaries: `prediction_validation` remains pure and does not import connectors or signal_engine.
- Candle adapter lives in `market_data` or `connectors` bridge layer.
- Read-only data access only; zero live execution imports.

## Implementation Notes

- Storage format: JSONL chosen over SQLite to align with repository append-only audit philosophy, human inspectability, zero C-dependency overhead, and existing Pydantic serialization without schema migration friction.
- Corrupt trailing line recovery: startup replay must safely skip or truncate malformed trailing bytes from abrupt process termination.
- Scanner mapper: legacy dictionary keys (`rsi`, `macd_histogram`, `reasoning`) must map explicitly to typed `ExplainableSignal` fields without altering the existing scanner return dictionaries.
- Scheduling: automatic scheduling remains out of scope until callable evaluation is proven with real market data.

## Files Expected

- `prediction_validation/engine/file_store.py` (implemented in Phase 1)
- `market_data/adapters/connector_candle_adapter.py` (implemented in Phase 2)
- `market_data/adapters/__init__.py` (implemented in Phase 2)
- `signal_engine/adapters/scanner_signal_mapper.py` (implemented in Phase 3)
- `signal_engine/adapters/__init__.py` (implemented in Phase 3)
- `scripts/evaluate_predictions.py` (proposed Phase 4)
- `tests/prediction_validation/test_file_store.py` (implemented in Phase 1)
- `tests/market_data/test_connector_candle_adapter.py` (implemented in Phase 2)
- `tests/signal_engine/test_scanner_signal_mapper.py` (implemented in Phase 3)
- `tests/signal_engine/test_evaluation_runner.py` (implemented in Phase 3)
- `tests/integration/test_durable_validation_e2e.py` (proposed Phase 4)

## Tests Required

- Store persistence & recovery: save predictions and outcomes, instantiate new store pointing to same path, verify 100% state restoration.
- Corrupt line resilience: append malformed JSON line to file, verify recovery loads valid records without crashing.
- Live candle adapter: verify Binance, PSX, and PMEX DataFrames convert into valid, strictly UTC, sequenced `Candle` records with look-ahead safety.
- Scanner signal mapper: verify directional BUY/SELL and HOLD rows map correctly with valid confidence, reference price, and invalidation rules.
- Callable evaluation: verify on-demand evaluation processes due predictions and appends terminal outcomes to disk.

## Validation Gates

- Architecture validation gate (`scripts/validate_architecture.py`)
- Import-linter gate (`lint-imports`)
- Targeted pytest suite for file store, candle adapter, and mapper
- TIOS status and integrity sync (`scripts/validate_tios.py`)

## Acceptance Criteria

- [x] Predictions and terminal outcomes persist to append-only disk storage and survive simulated process restarts
- [x] Truncated or malformed trailing records are handled gracefully on startup without data loss of preceding records
- [x] Connectors convert to validated `tuple[Candle, ...]` satisfying `CandleProvider`
- [x] Legacy scanner outputs remain 100% preserved while producing valid `ExplainableSignal`s through an explicit mapping contract
- [x] Outcome evaluation is executable on-demand via a safe callable interface
- [x] Automatic background scheduling remains strictly out of scope
- [x] Live trading, order placement, and model retraining remain completely absent
- [x] TIOS governance validation passes with 0 errors

## Status

complete

## Completion Notes

Phase 1 (Durable Append-Only Validation Storage and focused tests) completed:
- Implemented `FilePredictionValidationStore` in `prediction_validation/engine/file_store.py` with append-only JSONL persistence (`predictions.jsonl`, `outcomes.jsonl`).
- Integrated cross-process locking via `StorageProcessLock` with Windows `msvcrt` and POSIX `fcntl` support, configurable timeout, and `PredictionValidationStorageLockError` fallback.
- Added malformed line recovery: corrupted trailing or interior lines are recorded in `corrupted_records` and logged without crashing or losing preceding valid records.
- Preserved existing in-memory `PredictionValidationStore` behavior and full compatibility with `PredictionValidationService`.
- 16 new unit tests in `tests/prediction_validation/test_file_store.py` passing, 41 total prediction validation / bridge tests passing with 92.75% coverage.

Phase 2 (Read-Only Candle Adapter and focused tests) completed:
- Implemented `ConnectorCandleAdapter`, `dataframe_to_candles`, and `filter_candles_window` in `market_data/adapters/connector_candle_adapter.py`.
- Added strictly UTC timestamp normalization via `normalize_timestamp_to_utc`, supporting datetime, pandas Timestamp, date, seconds/milliseconds epochs, and ISO 8601 strings, normalizing non-UTC timezones (e.g. PSX UTC+5) safely.
- Added look-ahead safety enforcement and window filtering preventing look-ahead leaks.
- Added `CandleAdapterError` in `market_data/exceptions.py` and exported public APIs in `market_data/__init__.py`.
- Satisfied `CandleProvider` protocol callable contract `(symbol_id, market_id, start_time, end_time) -> Sequence[Candle]` integrated with `PredictionEvaluationRunner`.
- 28 new unit tests in `tests/market_data/test_connector_candle_adapter.py` passing; 80 total `market_data` tests passing with 92.69% branch coverage.
- All 33 import-linter contracts and AST architecture rules preserved with 0 violations.

Phase 3 (Scanner Signal Mapping Contract and focused tests) completed:
- Implemented pure, additive `ScannerSignalMapper` in `signal_engine/adapters/scanner_signal_mapper.py` (`map_scanner_dict`, `map_scanner_batch`, `parse_confidence`, `parse_decision`, `parse_timestamp_utc`).
- Maps supported legacy scanner result dictionaries (crypto, PSX, PMEX) into `ExplainableSignal` preserving existing scanner outputs and execution paths completely unmodified.
- Enforces strict validation: rejects missing symbol, missing signal/direction, missing/invalid confidence (direction requires confidence > 0.0), missing/non-positive price, missing timestamp, and missing technical indicators.
- Preserves explicit distinction between stop-loss/invalidation levels (`InvalidationRule.price_level`) and take-profit targets (`indicator_values["predicted_target"]`).
- Pure, side-effect-free, and deterministic. Does not mutate the input dictionary.
- Added `ScannerMappingError` in `signal_engine/exceptions.py` and exported public APIs in `signal_engine/__init__.py`.
- 27 unit tests in `tests/signal_engine/test_scanner_signal_mapper.py` and 2 unit tests in `tests/signal_engine/test_evaluation_runner.py` passing; 89 total `signal_engine` tests passing with 90.37% branch coverage.
- All 33 import-linter contracts and AST architecture rules preserved with 0 violations.

Phase 4 (Callable Evaluation Entry Point & CLI Runner and focused tests) completed:
- Implemented on-demand callable runner and CLI tool in `scripts/evaluate_predictions.py` (`evaluate_stored_predictions`, `build_default_candle_adapter`, `build_offline_candle_adapter`, `main`).
- Provides programmatic API `evaluate_stored_predictions(...)` returning an immutable `EvaluationRunResult` with comprehensive validation summary metrics and JSON serialization support (`to_dict()`).
- Added CLI interface supporting `--storage-dir`, `--as-of`, `--pending-only`, `--all`, `--market`, `--dry-run`, `--offline`, `--json`, and `--verbose` (`-v`).
- Enforces strict look-ahead safety and terminal outcome immutability (previously validated terminal records are never overwritten or re-evaluated).
- Safe read-only connector wiring for Binance, PSX, and PMEX with fallback error containment and dedicated offline adapter mode.
- Zero broker automation, zero live trading, zero model retraining, and zero background cron/scheduling.
- Implemented 12 comprehensive integration tests in `tests/integration/test_durable_validation_e2e.py` verifying full end-to-end scanner ingestion, persistence restart, evaluation against candle adapters, outcome immutability, look-ahead safety masking, corrupted line resilience, dry-run mode, market filtering, and CLI exit codes.
- 96.33% branch coverage achieved on `scripts.evaluate_predictions` (well exceeding the 88% project gate).
- All 33 import-linter contracts and AST architecture rules preserved with 0 violations.
