# TASK-VALIDATION-005 — Periodic/Batch Validation Automation

## Sprint

Sprint-009 — Batch Validation Automation

## Goal

Implement an automated, non-blocking batch validation orchestrator and execution service that periodically scans durable prediction storage (`FilePredictionValidationStore`), resolves due predictions against realized market candle data, records immutable validation outcomes (`outcomes.jsonl`), expires stale/unresolvable predictions, and generates structured multi-horizon calibration scorecards without human CLI intervention.

## Scope

### 1. Batch Validation Orchestrator Engine
- `prediction_validation/engine/batch_orchestrator.py` — `BatchValidationOrchestrator`
- Discovers pending predictions where `validation_due_at <= as_of`.
- Queries connector candle adapters (`ConnectorCandleAdapter`) via existing `PredictionEvaluationRunner`.
- Enforces strict look-ahead bias protection: evaluates solely against historical candles up to the prediction horizon cutoff.
- Records outcomes atomically into `outcomes.jsonl`.
- Idempotent: already-evaluated predictions are never duplicated or overwritten.
- Multi-market support: processes Crypto Spot (`binance_spot`), PSX (`psx`), and PMEX (`pmex`).

### 2. Validation Expiration & Anomaly Handling
- Evaluates predictions where candle data is missing, incomplete, or discontinuous.
- Explicit lifecycle status transitions: `VALIDATED`, `EXPIRED`, `INSUFFICIENT_DATA`, `INVALID`.
- Fail-closed error isolation: store or network read errors on a single symbol/market never crash the batch run.

### 3. Automated Performance Scorecard Reporting
- `prediction_validation/reporting/scorecard.py` — `ValidationScorecardGenerator`
- Aggregates directional accuracy, Brier score, Mean Absolute Percentage Error (MAPE), and win/loss ratio.
- Segmented metrics by:
  - Market (`binance_spot`, `psx`, `pmex`)
  - Prediction horizon (`1h`, `4h`, `24h`)
  - Signal/model source (`statistical`, `strategy_<id>`, `wtse_engine`)
- Exports structured summaries to JSON (`data/validation/scorecard_latest.json`) and human-readable Markdown/text reports.

### 4. Automated Execution Hook & Runner
- `scripts/run_batch_validation.py` — Callable batch script and integration point for scanner completion hooks, market close routines, and headless scheduled jobs.
- Safe lock acquisition via existing `StorageProcessLock`.

## Out of Scope

- Background threading daemons or persistent polling sleep loops inside API processes (must remain an on-demand batch callable).
- Automatic model retraining, online learning, or dynamic strategy hyperparameter mutation.
- Live trading or broker order execution.
- Modifying the 34 hash-protected YAML configuration files in `config/`.
- UI/Streamlit dashboard additions (deferred to dashboard milestone).

## Dependencies

- `prediction_validation` package (`FilePredictionValidationStore`, `PredictionRecord`, `ValidationOutcomeRecord`)
- `signal_engine.validation.evaluation_runner` (`PredictionEvaluationRunner`)
- `market_data.adapters.connector_candle_adapter` (`ConnectorCandleAdapter`)
- Predictions recorded by `signal_engine` and `winning_trader.engine.winning_trader_engine`
- `scripts.evaluate_predictions` (reused as underlying evaluation logic)

## Architecture Impact

- Preserves all 34 import-linter boundary contracts.
- `prediction_validation` remains pure; the orchestrator consumes `market_data` adapters via dependency injection.
- Zero new external Python package dependencies required.

## Implementation Notes

- Use `from __future__ import annotations` on all new modules.
- Extend `models.common.PlatformModel` for all scorecard schemas.
- Strictly deterministic test fixtures using literal timestamps and fixed prices; zero `random` usage.
- Store isolation: respects `PREDICTION_VALIDATION_STORAGE_DIR`.

## Files Expected

**New Components:**
- `prediction_validation/engine/batch_orchestrator.py`
- `prediction_validation/reporting/scorecard.py`
- `scripts/run_batch_validation.py`
- `tests/prediction_validation/test_batch_orchestrator.py`
- `tests/prediction_validation/test_scorecard.py`
- `tests/integration/test_batch_validation_e2e.py`

**Modified Files:**
- `prediction_validation/__init__.py` (export batch orchestrator and scorecard generator)
- `pyproject.toml` (if test paths or contracts need registration)
- TIOS control documents (`NEXT_TASK.md`, `PROJECT_STATUS.md`, `TASK_INDEX.md`)

## Tests Required

| ID | Description | Category |
|---|---|---|
| V01 | Batch orchestrator identifies due predictions and skips pending future predictions | Unit |
| V02 | Realized outcome correctly computed for bullish target hit | Unit |
| V03 | Realized outcome correctly computed for stop-loss hit | Unit |
| V04 | Realized outcome correctly marked expired when horizon elapsed without candles | Unit |
| V05 | Insufficient data correctly flagged without raising unhandled exception | Unit |
| V06 | Batch run is strictly idempotent (repeated runs produce 0 duplicate outcomes) | Unit |
| V07 | Multi-market batch execution processes Crypto, PSX, and PMEX records | Integration |
| V08 | Cross-process file lock protects against concurrent store access | Integration |
| V09 | Scorecard generator aggregates accuracy and Brier score accurately | Unit |
| V10 | Scorecard breaks down performance by model reference (scanner vs WTSE strategy) | Unit |
| V11 | Look-ahead bias protection: evaluation uses only candles up to due date | Unit |
| V12 | Malformed prediction records in JSONL are contained and logged | Unit |
| V13 | End-to-end: WTSE decision recorded → batch evaluation → scorecard emitted | Integration |
| V14 | Zero regression across existing `prediction_validation` tests | Regression |
| V15 | Zero regression across existing `winning_trader` tests (32/32 pass) | Regression |

## Validation Gates

1. `pytest tests/prediction_validation/ tests/integration/test_batch_validation_e2e.py -v` — all tests pass.
2. `pytest tests/winning_trader/ -v` — all 32 tests pass.
3. `python scripts/validate_architecture.py` — 0 violations.
4. `python scripts/validate_configuration.py` — 34 files hash match.
5. `python scripts/sync_tios_status.py`
6. `python scripts/validate_tios.py` — 0 warnings, 0 errors.

## Acceptance Criteria

- [x] `BatchValidationOrchestrator` evaluates all due predictions across Crypto, PSX, and PMEX
- [x] Outcomes written atomically to `outcomes.jsonl` with deterministic outcome IDs
- [x] Zero duplicate outcomes written on repeated runs
- [x] Stale or discontinuous predictions safely transitioned to `EXPIRED` or `INSUFFICIENT_DATA`
- [x] `ValidationScorecardGenerator` outputs aggregated accuracy, Brier score, and win rate
- [x] Evaluates predictions generated by both `signal_engine` and `winning_trader`
- [x] `scripts/run_batch_validation.py` provides an operational CLI and callable entrypoint
- [x] Zero live trading, zero automated retraining, zero background daemon threads
- [x] All unit and integration tests pass with deterministic synthetic fixtures
- [x] `validate_tios.py` passes with 0 errors and 0 warnings

## Status

done

## Completion Notes

Completed on 2026-11-08. Implemented `BatchValidationOrchestrator`, `ValidationScorecardGenerator`, `scripts/run_batch_validation.py`, and 19 new unit/integration tests with 100% pass rate. All 238 platform tests pass with zero regressions. All validation gates passed.
