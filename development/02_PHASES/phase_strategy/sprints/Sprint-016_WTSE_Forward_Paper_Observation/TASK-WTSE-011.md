# TASK-WTSE-011 — WTSE Controlled Forward Paper-Trading Observation Campaign & Live Validation

## Sprint
Sprint-016 — WTSE Controlled Forward Paper-Trading Observation Campaign & Live Validation

## Goal
Execute a controlled forward paper-trading observation campaign for the Winning Trader Strategy Engine (WTSE). Document operational runbooks, enhance the validation CLI with benchmark integration, trigger episodic paper-trading batches across Binance Spot and PSX, validate matured predictions, and deliver an auditable forward performance validation tearsheet (`WTSE_CAMPAIGN_VALIDATION_REPORT.md`).

## Scope
1. **Campaign Execution Runbook:**
   - Author operational guide documenting pre-flight checklists, network boundaries, Karachi session rules, safety invariants, and batch commands.
2. **Benchmark Integration in Validation CLI:**
   - Support `--benchmark-symbol` and `--benchmark-market` in `scripts/validate_wtse_forward_performance.py`.
   - Resolve benchmark candles and compute Alpha, Beta, Pearson correlation, and tracking error.
   - Author regression test in `tests/winning_trader/test_wtse_performance_validation.py`.
3. **Controlled Episodic Forward Execution:**
   - Execute paper-trading batches across Binance Spot (`BTC/USDT`, `ETH/USDT`, `SOL/USDT`) and PSX (`SYS.KA`, `ENGRO.KA`, `LUCK.KA`).
   - Persist simulated orders, fills, positions, and forward predictions.
4. **Prediction Maturation & Scoring:**
   - Evaluate predictions against realized candles upon horizon expiration.
   - Compute empirical Brier score, directional accuracy, and confidence decile calibration.
5. **Campaign Tearsheet Generation:**
   - Emit `WTSE_CAMPAIGN_VALIDATION_REPORT.md` breaking down Crypto and PSX results.
6. **Governance & Audit Trail:**
   - Author completion report `WTSE-011_COMPLETION_REPORT.md`.
   - Return platform to IDLE state.

## Out of Scope
- Real broker connections or live money trading (`LIVE_TRADING_ENABLED=False` immutable invariant).
- Autonomous background loops or cron daemons (strictly episodic operator execution).
- Modifying the 34 protected YAML configuration files.
- Accessing `D:\excelMVP`.
- Online model retraining.

## Dependencies
- `winning_trader/engine/winning_trader_engine.py` (TASK-WTSE-001)
- `winning_trader/adapters/paper_trading.py` (TASK-WTSE-006)
- `winning_trader/reporting/traceability.py` (TASK-WTSE-007)
- `winning_trader/reporting/strategy_performance.py` (TASK-WTSE-008)
- `scripts/run_wtse_forward_paper_trading.py` (TASK-WTSE-009)
- `winning_trader/reporting/performance_validation.py` (TASK-WTSE-010)

## Architecture Impact
- Additive CLI flags in `scripts/validate_wtse_forward_performance.py`.
- Operational documentation `docs/runbooks/wtse_forward_paper_trading_runbook.md`.
- Zero alterations to frozen foundation models, risk boundaries, or configuration files.

## Implementation Notes
- Deterministic Math: strictly deterministic float arithmetic; handle missing benchmarks or zero trade counts cleanly.
- Storage Safety: all simulated trade writes guarded by cross-process advisory lock.
- Live Data Integrity: reject stale, insufficient (<20), or invalid candles fail-closed.

## Files Expected
- `docs/runbooks/wtse_forward_paper_trading_runbook.md` (New)
- `WTSE_CAMPAIGN_VALIDATION_REPORT.md` (New)
- `scripts/validate_wtse_forward_performance.py` (Modified)
- `tests/winning_trader/test_wtse_performance_validation.py` (Modified)

## Tests Required
1. `test_t08_validation_cli_benchmark_symbol_integration`: verifies `--benchmark-symbol` flag in CLI produces valid Alpha/Beta benchmark comparison in output JSON and Markdown.
2. All existing tests in `tests/winning_trader/` (T01–T07).

## Validation Gates
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `pytest tests/winning_trader/test_wtse_performance_validation.py -v` (100% pass)
- Subsystem regressions: `tests/winning_trader/`, `tests/paper_trading/`, `tests/api/test_wtse_api.py`.
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [ ] AC-1: Operational runbook authored covering pre-flight checks, market sessions, safety constraints, and episodic batch commands.
- [ ] AC-2: `--benchmark-symbol` integrated into `scripts/validate_wtse_forward_performance.py` with passing tests.
- [ ] AC-3: Controlled forward paper-trading batches executed with `LIVE_TRADING_ENABLED=False`.
- [ ] AC-4: At least 5 executed paper trades persisted with complete strategy attribution and zero orphaned fills.
- [ ] AC-5: Forward predictions recorded, matured, and scored for empirical Brier calibration.
- [ ] AC-6: `WTSE_CAMPAIGN_VALIDATION_REPORT.md` generated with segmented Crypto and PSX performance tearsheets.
- [ ] AC-7: Zero live broker orders, zero daemons, zero configuration changes, and zero architecture violations.

## Status
IN_PROGRESS

## Completion Notes
- In progress.
