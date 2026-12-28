# TASK-WTSE-012 — WTSE Decoupled Prediction Logging & Calibrated Probability Attribution

## Sprint
Sprint-017 — WTSE Prediction Logging Independence & Calibrated Forecast Attribution

## Goal
Separate directional prediction generation and validation logging from paper-trade execution, while preserving probability semantics and deterministic traceability. Log valid directional forecasts even when execution is disabled, skipped, or risk-rejected, while never manufacturing predictions for `HOLD` or `WAIT` states, and never conflating strategy composite scores with calibrated probabilities.

## Scope
1. Implement independent prediction logging pathway in `winning_trader/reporting/prediction_logging.py`.
2. Extract genuine directional probabilities from underlying forecast providers with verified provenance.
3. Decouple campaign runner prediction logging from `--execute-paper-trades`.
4. Ensure deterministic multi-horizon prediction IDs (`pred_wtse_{decision_id}_{horizon}`) across 1h, 4h, and 24h.
5. Guarantee store idempotency without duplicate historical entries.
6. Implement comprehensive test suite `T-PRED-01` through `T-PRED-07`.

## Out of Scope
- Enabling live trading (`LIVE_TRADING_ENABLED=False` is immutable).
- Fabricating predictions for `WAIT` or `UNCERTAIN` regimes.
- Relabeling uncalibrated model scores or composite ranking scores as probabilities.
- Modifying protected YAML configuration files.
- Background daemons or automated cron loops.

## Dependencies
- `winning_trader/engine/winning_trader_engine.py` (TASK-WTSE-001)
- `winning_trader/ml/concrete_ml_provider.py` (TASK-WTSE-002)
- `winning_trader/adapters/paper_trading.py` (TASK-WTSE-006)
- `scripts/run_wtse_forward_paper_trading.py` (TASK-WTSE-009)
- `prediction_validation/engine/file_store.py` (TASK-VALIDATION-003)

## Architecture Impact
- New module `winning_trader/reporting/prediction_logging.py`.
- Integration into `scripts/run_wtse_forward_paper_trading.py` and `WinningTraderEngine`.
- Zero changes to frozen schemas or protected configuration YAML files.

## Implementation Notes
- Probability Integrity: strictly extract calibrated probability from forecast provider payload; if missing or uncalibrated, reject recording.
- Non-Fabrication: `WAIT` decisions and `UNCERTAIN` regimes produce zero prediction records.
- Deterministic IDs: `pred_wtse_{decision_id}_{horizon}` ensures exact alignment between decisions and validation horizons.

## Files Expected
- `winning_trader/reporting/prediction_logging.py` (New)
- `tests/winning_trader/test_wtse_prediction_logging_independence.py` (New)
- `scripts/run_wtse_forward_paper_trading.py` (Modified)
- `winning_trader/reporting/__init__.py` (Modified)
- `winning_trader/adapters/paper_trading.py` (Modified)
- `winning_trader/engine/winning_trader_engine.py` (Modified)

## Tests Required
1. `T-PRED-01`: Execution disabled (`--execute-paper-trades=False`) but forecast valid -> predictions recorded.
2. `T-PRED-02`: Risk-rejected execution (`REJECTED_RISK`) but forecast valid -> predictions recorded.
3. `T-PRED-03`: `WAIT` and `UNCERTAIN` produce zero fabricated directional predictions.
4. `T-PRED-04`: `HOLD` decision produces zero directional predictions.
5. `T-PRED-05`: Deterministic multi-horizon IDs (1h, 4h, 24h) with correct validation due timestamps.
6. `T-PRED-06`: Idempotency & duplicate prevention on durable store.
7. `T-PRED-07`: Calibrated probability mapping strictly from forecast provider; uncalibrated scores rejected.

## Validation Gates
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `pytest tests/winning_trader/test_wtse_prediction_logging_independence.py -v` (100% pass)
- Subsystem regressions: `tests/winning_trader/`, `tests/paper_trading/`.
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: Independent, idempotent prediction logging pathway (`log_wtse_directional_predictions`) implemented.
- [x] AC-2: Valid directional forecasts logged when paper execution is disabled, skipped, or risk-rejected.
- [x] AC-3: Strict non-fabrication enforced: zero predictions generated for WAIT decisions or UNCERTAIN regimes.
- [x] AC-4: HOLD and WAIT validation constraints preserved; HOLD never logged as BUY or SELL.
- [x] AC-5: Calibrated probabilities sourced only from underlying forecast provider; composite scores never relabeled as probabilities.
- [x] AC-6: Limitation explicitly reported if forecast provider cannot supply a calibrated probability.
- [x] AC-7: Deterministic prediction IDs per horizon (`pred_wtse_{decision_id}_{horizon}`) persisted across 1h, 4h, and 24h horizons.
- [x] AC-8: Store idempotency guaranteed without duplicate historical lines.
- [x] AC-9: Tests T-PRED-01 through T-PRED-07 pass 100%.
- [x] AC-10: All safety invariants preserved (`LIVE_TRADING_ENABLED=False`, 0 daemons, 0 configuration changes).

## Status
COMPLETE

## Completion Notes
- Completed and verified via T-PRED-01 through T-PRED-07 (8/8 tests pass). Full regression suites pass across 37 tests. Architecture validation: 0 violations across 936 files. Configuration integrity: 34 protected YAML hashes verified. Documented in WTSE-012_COMPLETION_REPORT.md.
