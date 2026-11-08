# Sprint-013 — WTSE Candle Feed Integration & Strategy Performance Attribution

## Goal
Complete the forward paper-trading execution loop for the Winning Trader Strategy Engine (WTSE) by:
1. Wiring certified on-demand candle adapters to supply live/connector market data (>= 20 bars) to `WinningTraderEngine.analyze()`.
2. Delivering strategy-level performance attribution joining decision audit trails to paper ledgers in strictly read-only mode.
3. Enabling operators to run on-demand forward paper simulations with end-to-end strategy attribution in the dashboard.

## Scope
- Integrate `market_data/adapters/connector_candle_adapter.py` into `api/runtime.py` for on-demand candle resolution.
- Enforce strict validation: minimum 20 bars, UTC timestamps, ascending order, deduplication, bounds check, and stale data rejection.
- Implement `winning_trader/reporting/strategy_performance.py` providing `compute_strategy_performance_summary()`.
- Expose `strategy_id` and `strategy_name` directly in `WTSETraceabilityRecord`.
- Add Strategy Performance Attribution inspection tab to `dashboard.py`.
- Implement dedicated unit and regression tests in `tests/winning_trader/test_wtse_candle_and_strategy_performance.py`.

## Dependencies
- `TASK-WTSE-006` (Paper Trading Adapter & Forward Execution Bridge)
- `TASK-WTSE-007` (Decision Journaling, Audit Trail & Paper Performance Dashboard)
- `TASK-VALIDATION-003` (Connector Candle Adapter & Read-Only Feed)

## Architecture Changes
- Additive module `winning_trader/reporting/strategy_performance.py`.
- Additive fields `strategy_id` and `strategy_name` on `WTSETraceabilityRecord`.
- Clean wire-up in `api/runtime.py` connecting API request handler to `ConnectorCandleAdapter`.
- Zero alterations to frozen foundation contracts, risk engines, or configuration files.

## Files Created
- `winning_trader/reporting/strategy_performance.py`
- `tests/winning_trader/test_wtse_candle_and_strategy_performance.py`

## Files Modified
- `winning_trader/reporting/traceability.py`
- `winning_trader/reporting/__init__.py`
- `api/runtime.py`
- `dashboard.py`

## Tests
- `tests/winning_trader/test_wtse_candle_and_strategy_performance.py`:
  - Candle adapter resolution and normalization.
  - Insufficient candle (< 20) and stale candle fail-closed behavior.
  - Deterministic join between traceability records and PnL ledger.
  - Strategy attribution metric calculations and edge cases.
  - Dashboard AST read-only verification.

## Validation
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- Subsystem regressions: `tests/winning_trader/`, `tests/paper_trading/`, `tests/api/test_wtse_api.py`.
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: Automated candle resolution via `ConnectorCandleAdapter` in `get_wtse_analyze_payload()`.
- [x] AC-2: Fail-closed enforcement for feeds with < 20 candles or stale timestamps.
- [x] AC-3: `WTSETraceabilityRecord` exposes `strategy_id` and `strategy_name` linking decision to execution.
- [x] AC-4: Accurate strategy-level performance metrics (win rate, profit factor, net PnL, fees, drawdown).
- [x] AC-5: Unattributed trades transparently grouped under `"UNATTRIBUTED"`.
- [x] AC-6: Streamlit dashboard renders Strategy Performance Attribution in read-only mode.
- [x] AC-7: Zero live trading, zero daemons, 0 architecture violations, 34 YAML config hashes preserved.

## Future Impact
- Completes automated forward validation capability for WTSE.
- Prepares the platform for empirical walk-forward parameter calibration (`TASK-WTSE-009`).

## Completion Report
- Completed and documented in `WTSE-008_COMPLETION_REPORT.md`.

## Status
COMPLETED
