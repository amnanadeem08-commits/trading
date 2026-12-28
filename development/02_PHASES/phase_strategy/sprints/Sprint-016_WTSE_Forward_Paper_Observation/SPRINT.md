# Sprint-016 — WTSE Controlled Forward Paper-Trading Observation Campaign & Live Validation

## Goal
Execute a controlled forward paper-trading observation campaign for the Winning Trader Strategy Engine (WTSE) across Binance Spot (Crypto) and PSX equities. Establish an operational execution runbook; enhance the performance validation CLI with automated benchmark comparison (`--benchmark-symbol`); trigger episodic on-demand paper-trading batches against live market data; record durable simulated orders, fills, positions, and multi-horizon forward predictions (1h, 4h, 24h); validate predictions upon horizon maturation; and generate a comprehensive validation report (`WTSE_CAMPAIGN_VALIDATION_REPORT.md`) distinguishing Crypto and PSX performance.

## Scope
1. **Campaign Execution Runbook:**
   - Author operational guide documenting pre-flight checks, market sessions, network boundaries, safety invariants, and episodic execution commands.
2. **Benchmark Integration in Performance Validation CLI:**
   - Add `--benchmark-symbol` and `--benchmark-market` arguments to `scripts/validate_wtse_forward_performance.py`.
   - Wire candle resolution via `resolve_wtse_candles()` into `compute_performance_validation_report()`.
   - Update tests in `tests/winning_trader/test_wtse_performance_validation.py` to verify CLI benchmark tearsheets.
3. **Controlled Episodic Forward Paper-Trading Execution:**
   - Execute controlled batches for Crypto (`BTC/USDT`, `ETH/USDT`, `SOL/USDT`) and PSX (`SYS.KA`, `ENGRO.KA`, `LUCK.KA`) via `scripts/run_wtse_forward_paper_trading.py`.
   - Respect market session hours and holiday calendars.
   - Enforce `LIVE_TRADING_ENABLED=False`.
4. **Durable Persistence & Horizon Maturation:**
   - Persist simulated trades into `data/paper_trading/` and predictions into `data/prediction_validation/`.
   - Validate matured prediction horizons against realized market prices.
5. **Campaign Performance Reporting:**
   - Generate `WTSE_CAMPAIGN_VALIDATION_REPORT.md` providing segmented Crypto and PSX results, risk metrics, friction analysis, and calibration scorecards.
6. **Governance & Audit Trail:**
   - Deliver completion report `WTSE-011_COMPLETION_REPORT.md`.
   - Return platform state to IDLE upon completion.

## Dependencies
- `TASK-WTSE-006` (WTSE Paper Trading Adapter & Forward Execution Bridge)
- `TASK-WTSE-007` (WTSE Decision Journaling & Dashboard)
- `TASK-WTSE-008` (WTSE Live Candle Adapter & Strategy Attribution)
- `TASK-WTSE-009` (WTSE Forward Paper Campaign Runner & Scorecard Tracking)
- `TASK-WTSE-010` (WTSE Performance Validation & Calibration Engine)

## Architecture Changes
- Additive CLI enhancement to `scripts/validate_wtse_forward_performance.py` (`--benchmark-symbol`).
- Operational runbook `docs/runbooks/wtse_forward_paper_trading_runbook.md`.
- Zero alterations to frozen foundation models, risk boundaries, or configuration files.

## Files Created
- `docs/runbooks/wtse_forward_paper_trading_runbook.md`
- `WTSE_CAMPAIGN_VALIDATION_REPORT.md`

## Files Modified
- `scripts/validate_wtse_forward_performance.py`
- `tests/winning_trader/test_wtse_performance_validation.py`

## Tests
- Verification of `--benchmark-symbol` CLI argument and tearsheet rendering.
- All WTSE subsystem tests (`tests/winning_trader/`).
- All paper-trading subsystem tests (`tests/paper_trading/`).
- WTSE API integration tests (`tests/api/test_wtse_api.py`).

## Validation
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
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

## Future Impact
- Establishes empirical baseline for live canary execution evaluation (`PHASE-003`).
- Provides real forward telemetry for automated strategy ranking and regime suitability tuning.

## Completion Report
- Will be created upon completion as `WTSE-011_COMPLETION_REPORT.md`.

## Status
IN_PROGRESS
