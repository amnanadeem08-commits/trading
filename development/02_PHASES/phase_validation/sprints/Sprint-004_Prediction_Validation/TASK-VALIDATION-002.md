# TASK-VALIDATION-002 — Signal Engine to Prediction Outcome Auto-Logging

## Sprint

Sprint-004 — Prediction Outcome Validation

## Goal

Connect the Signal Engine's validated signal stream to the prediction validation store so directional predictions are recorded idempotently upon emission and evaluated deterministically against future market outcomes across standard horizons (1h, 4h, 24h) without live broker execution.

## Scope

- Bridge `PredictionCreatedEvent` / `ExplainableSignal` to immutable `PredictionRecord` contracts.
- Deterministic prediction ID derivation to guarantee idempotent recording and retry safety.
- Multi-horizon evaluation scheduling (1h, 4h, 24h) based on signal timeframe and market calendar.
- Handle non-directional signals (HOLD) gracefully by bypassing directional validation per contract rules.
- Robust handling of missing bars, delayed market data, system restarts, and duplicate event retries.
- Terminal outcome recording in `PredictionValidationStore` with fail-soft outcome resolution.
- Focused unit and integration tests covering signal bridge, deduplication, missing candle resilience, and multi-horizon evaluation.

## Out of Scope

- Automated model retraining, online learning, or weight adjustments.
- Automated strategy changes, parameter optimization, or dynamic weighting.
- Live order execution, exchange write operations, broker integration, futures, or leverage.
- Modifications to existing paper trading, backtesting, or portfolio-sync modules.
- New Streamlit or web UI panels (validation remains an intelligence service layer).

## Dependencies

- `signal_engine` lifecycle events (`PredictionCreatedEvent`, `ExplainableSignal`)
- `prediction_validation` foundation contracts (`PredictionRecord`, `ValidationOutcomeRecord`, `PredictionValidationService`)
- `market_data` candle models (`Candle`)

## Architecture Impact

- Additive integration bridge: `signal_engine/validation/prediction_bridge.py` and `signal_engine/validation/evaluation_runner.py`.
- Respects import-linter contracts: `prediction_validation` remains pure and does not import `signal_engine`.
- `signal_engine` imports `prediction_validation` contracts through formal boundaries.
- Read-only data access only; zero live execution imports.

## Implementation Notes

- Only directional signals (`BUY`, `SELL`) with valid reference prices generate `PredictionRecord`s.
- `prediction_id` derived deterministically from `signal_id` + horizon tag to ensure idempotency.
- If market bars are incomplete at evaluation time, the outcome state evaluates to `INSUFFICIENT_DATA` or remains pending until sufficient bars arrive.
- Reference price is extracted from signal indicator values (`close`, `price`, etc.); stop-loss invalidation is never mapped to target; take-profit target price is mapped only when explicitly present in indicator values.
- `PredictionEvaluationRunner` is an explicitly callable runner; automatic scheduling remains a separate integration task.

## Files Expected

- `signal_engine/validation/prediction_bridge.py` (created)
- `signal_engine/validation/evaluation_runner.py` (created)
- `signal_engine/validation/__init__.py` (modified)
- `signal_engine/__init__.py` (modified)
- `tests/signal_engine/test_prediction_bridge.py` (created)
- `tests/integration/test_signal_validation_loop.py` (created)

## Tests Required

- Signal-to-prediction mapping: verifies accurate extraction of direction, confidence, horizon, and reference price.
- Idempotency test: duplicate events or replayed signals produce identical `prediction_id` without duplicate storage.
- Non-directional bypass test: HOLD signals are safely filtered without errors.
- Outcome evaluation with complete bars: validates correct/incorrect directional attribution at 1h, 4h, 24h.
- Missing data resilience: evaluation gracefully handles gaps or delayed candles without crashing.
- Import boundary verification: architecture rules and import-linter contracts remain 100% kept.

## Validation Gates

- Architecture validation gate (`scripts/validate_architecture.py`): PASS (0 violations)
- Import-linter gate (`lint-imports`): PASS (33 kept, 0 broken)
- Targeted pytest suite: PASS (25 passed, 0 failures)
  - `tests/signal_engine/test_prediction_bridge.py`: 8 passed
  - `tests/integration/test_signal_validation_loop.py`: 4 passed
  - `tests/prediction_validation/test_validation.py`: 13 passed
- Coverage:
  - `signal_engine.validation`: 92.19% (exceeds 88% gate)
  - `prediction_validation`: 92.07% (exceeds 88% gate)
- TIOS status and integrity sync (`scripts/validate_tios.py`): PASS

## Acceptance Criteria

- [x] Directional signals emitted by `SignalLifecycleService` automatically map to `PredictionRecord`s via `PredictionValidationListener`
- [x] Duplicate signal events do not create duplicate prediction records (idempotent via deterministic IDs and timestamps)
- [x] Evaluation correctly computes outcome metrics at configured horizons when bars are available
- [x] Missing candle data evaluates to `INSUFFICIENT_DATA` or `EXPIRED` without crashing or dropping state
- [x] HOLD signals are safely bypassed from directional outcome evaluation
- [x] Import-linter contracts and architecture checks pass with 0 violations
- [x] Live trading, order placement, and model retraining remain completely absent
- [x] TIOS status documents synchronized and validated

## Status

done

## Completion Notes

`TASK-VALIDATION-002` delivered:
1. `SignalToPredictionBridge` and `PredictionValidationListener` in `signal_engine/validation/prediction_bridge.py` bridging `ExplainableSignal` / `PredictionCreatedEvent` into immutable `PredictionRecord` instances across configured horizons (1h, 4h, 24h).
2. `PredictionEvaluationRunner` in `signal_engine/validation/evaluation_runner.py` providing deterministic multi-horizon outcome evaluation against realized market data, with strict look-ahead masking, idempotency, and terminal outcome immutability.
3. Invocation path: `PredictionEvaluationRunner` is implemented as an explicitly callable component. Automated periodic background scheduling is not enabled in this task and remains a future runtime integration task.
