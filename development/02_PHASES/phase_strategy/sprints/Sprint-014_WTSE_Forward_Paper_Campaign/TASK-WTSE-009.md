# TASK-WTSE-009 — WTSE Controlled Forward Paper-Trading Execution & Prediction Scorecard Tracking

## Sprint
Sprint-014 — WTSE Forward Paper-Trading Campaign & Empirical Scorecard Validation

## Goal
Execute a controlled forward paper-trading campaign for the Winning Trader Strategy Engine (WTSE) by providing a dedicated on-demand batch runner CLI, validating simulated orders/fills/positions across Crypto Spot and PSX assets, auto-logging predictions, scoring expired horizons, and delivering multi-strategy performance attribution in strictly non-live mode.

## Scope
1. **On-Demand Forward Campaign Runner (`scripts/run_wtse_forward_paper_trading.py`):**
   - Implement CLI with flags:
     - `--market` (e.g. `binance_spot`, `psx`, or `all`)
     - `--symbols` (comma-separated or configured default universe)
     - `--timeframe` (default `1h`)
     - `--execute-paper-trades` (explicit opt-in boolean, defaults to `False` / dry-run)
     - `--auto-log-predictions` (explicit boolean, defaults to `True` when paper trading is enabled)
     - `--output-json` (optional path to save structured batch execution results)
     - `--evaluate-scorecard` (trigger evaluation of expired predictions and print scorecard summary)
   - Strict safety enforcement:
     - `LIVE_TRADING_ENABLED=False` hardcoded assertion.
     - Insufficient candle (< 20) and stale candle fail-closed.
     - PSX session/holiday validation and PMEX rejection.
     - Idempotency deduplication check.
     - Deterministic transaction locking using `FilePaperTradingStore.transaction()`.
2. **Prediction Validation Scorecard Integration:**
   - Reconcile auto-logged forward predictions against realized market prices.
   - Output Brier score, directional accuracy, and log loss for evaluated predictions.
3. **Multi-Strategy Performance Attribution:**
   - Integrate `compute_strategy_performance_summary()` to output closed trades, win rate %, net PnL, profit factor, fees, and max drawdown per strategy.
4. **Dedicated Verification Suite (`tests/winning_trader/test_wtse_forward_paper_campaign.py`):**
   - 7 dedicated tests covering dry-run safety, forward fill persistence, market session gate, PMEX fail-closed, prediction scorecard integration, multi-strategy attribution, and idempotency.

## Out of Scope
- Real broker connections or live money trading (`LIVE_TRADING_ENABLED=False` invariant).
- Background polling loops, file watchers, or cron jobs (strictly on-demand execution).
- Modifying the 34 protected YAML configuration files.
- Accessing `D:\excelMVP`.

## Dependencies
- `winning_trader/engine/winning_trader_engine.py` (TASK-WTSE-001)
- `winning_trader/adapters/paper_trading.py` (TASK-WTSE-006)
- `winning_trader/reporting/traceability.py` (TASK-WTSE-007)
- `winning_trader/reporting/strategy_performance.py` (TASK-WTSE-008)
- `market_data/adapters/connector_candle_adapter.py` (TASK-VALIDATION-003)
- `prediction_validation/engine/batch_orchestrator.py` (TASK-VALIDATION-005)

## Architecture Impact
- Purely additive orchestration script `scripts/run_wtse_forward_paper_trading.py`.
- Purely additive test file `tests/winning_trader/test_wtse_forward_paper_campaign.py`.
- Zero alterations to frozen foundation models or configuration files.

## Implementation Notes
- Episodic Execution: all evaluation is strictly batch-triggered by the operator on-demand.
- Concurrency & Storage: all writes occur under cross-process advisory lock (`StorageProcessLock`).
- Determinism: zero Python process-salted `hash()`; all grouping keys and IDs use stable strings and SHA-256 digests.

## Files Expected
- `scripts/run_wtse_forward_paper_trading.py` (New)
- `tests/winning_trader/test_wtse_forward_paper_campaign.py` (New)

## Tests Required
1. `test_t01_campaign_batch_runner_dry_run_safety`: verifies analysis runs without mutating paper store when `--execute-paper-trades` is not set.
2. `test_t02_campaign_batch_runner_executes_forward_paper_trades`: verifies simulated orders, fills, and positions are persisted under explicit flag.
3. `test_t03_campaign_market_session_filtering`: verifies PSX orders outside session hours are safely skipped as `SKIPPED_MARKET_CLOSED`.
4. `test_t04_campaign_pmex_fail_closed`: verifies PMEX instruments are rejected as `SKIPPED_PMEX_UNSUPPORTED`.
5. `test_t05_campaign_prediction_auto_logging_and_scorecard`: verifies forward predictions are logged and scored when outcomes expire.
6. `test_t06_campaign_multi_strategy_attribution_reconciliation`: verifies strategy-level win rates, profit factor, and net PnL reconcile accurately with ledger.
7. `test_t07_campaign_idempotency_under_repeated_runs`: verifies repeated execution skips existing signals with `SKIPPED_DUPLICATE`.

## Validation Gates
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `pytest tests/winning_trader/test_wtse_forward_paper_campaign.py -v` (100% pass)
- Subsystem regressions: `tests/winning_trader/`, `tests/paper_trading/`, `tests/api/test_wtse_api.py`.
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: `scripts/run_wtse_forward_paper_trading.py` safely executes discrete, on-demand evaluation batches across Crypto Spot and PSX assets.
- [x] AC-2: Paper execution requires explicit `--execute-paper-trades` opt-in flag; otherwise operates in dry-run analysis mode with zero store mutations.
- [x] AC-3: Market session boundaries and holidays are strictly enforced; closed sessions and PMEX fail closed without crashing the batch.
- [x] AC-4: Forward paper trades record collision-free positions, fills, and journals with deterministic traceability IDs.
- [x] AC-5: Forward predictions (1h, 4h, 24h) are auto-logged to durable validation store, with expired horizons scored via prediction scorecard.
- [x] AC-6: `compute_strategy_performance_summary()` correctly reconciles campaign trades by strategy name and ID.
- [x] AC-7: Zero live trading, zero daemons, zero configuration changes, and zero architecture violations.

## Status
COMPLETED

## Completion Notes
- Completed and verified all 7 acceptance criteria on 2026-11-09.
- Added episodic on-demand campaign batch CLI `scripts/run_wtse_forward_paper_trading.py`.
- Authored dedicated verification suite `tests/winning_trader/test_wtse_forward_paper_campaign.py` (8/8 tests pass).
- Validated WTSE subsystem (90 tests), paper trading subsystem (181 tests), WTSE API (7 tests).
- Validated architecture (0 violations) and configuration (34/34 YAML hashes verified).
- Authored completion report `WTSE-009_COMPLETION_REPORT.md`.
