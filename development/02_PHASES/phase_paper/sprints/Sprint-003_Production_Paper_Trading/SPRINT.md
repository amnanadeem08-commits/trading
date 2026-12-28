# Sprint-003 — Production Paper Trading Wire-Up

## Goal

Wire the certified paper-trading engine (`paper_trading/`) to eligible production scanner signals in `main.py` and `api/runtime.py` with feature-flag gating, durable cross-process JSONL persistence, idempotent deduplication, risk gate enforcement, and fail-safe error isolation.

## Scope

- Create durable `FilePaperTradingStore` supporting append-only JSONL persistence (`orders.jsonl`, `fills.jsonl`, `positions.jsonl`, `pnl.jsonl`, `journal.jsonl`) with cross-process locking and restart-recovery replay.
- Implement `auto_paper_trade_scanner_results` adapter in `paper_trading/adapters/scanner_paper_adapter.py`.
- Add `paper_trading_enabled` feature flag in `config/settings.py` (default disabled: `False`).
- Wire production scan paths in `main.py` and `api/runtime.py` safely.
- Enforce risk verification and deterministic deduplication.
- Fix position lifecycle defect in `open_for_symbol` preventing repeated closes and double-counted PnL (TASK-PAPER-010).
- Zero live execution credentials, zero broker automation, zero background daemons.

## Dependencies

- `paper_trading` V1.2 certified engine (`PaperTradingOrchestrator`, `SimulatedFillExecutor`, `PositionLedger`, `PnLLedger`, `PaperJournalService`).
- `signal_engine.adapters.scanner_signal_mapper` (`map_scanner_dict`).
- `config.settings` (`AppSettings`, `FeatureFlagSettings`).

## Architecture Changes

- No new layer violations.
- `paper_trading` remains forbidden from importing `api`, `dashboard`, `research`.
- Root entry point `main.py` and `api/runtime.py` import `paper_trading.adapters.scanner_paper_adapter`.

## Files Created

- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/SPRINT.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/TASK-PAPER-008.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/PAPER-008_COMPLETION_REPORT.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/TASK-PAPER-010.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/PAPER-010_COMPLETION_REPORT.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/TASK-PAPER-013.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/PAPER-013_COMPLETION_REPORT.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/TASK-PAPER-014.md`
- `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/PAPER-014_COMPLETION_REPORT.md`
- `paper_trading/storage/__init__.py`
- `paper_trading/storage/file_store.py`
- `paper_trading/adapters/__init__.py`
- `paper_trading/adapters/scanner_paper_adapter.py`
- `tests/paper_trading/test_file_store.py`
- `tests/paper_trading/test_scanner_paper_adapter.py`
- `tests/paper_trading/test_position_lifecycle.py`
- `tests/paper_trading/test_cash_and_equity_hardening.py`
- `tests/paper_trading/test_storage_isolation_and_recovery.py`
- `tests/integration/test_production_paper_trading.py`

## Files Modified

- `config/settings.py`
- `paper_trading/__init__.py`
- `paper_trading/exceptions.py`
- `paper_trading/ledger/position_ledger.py`
- `paper_trading/portfolio/manager.py`
- `main.py`
- `api/runtime.py`
- `development/02_PHASES/phase_paper/README.md`
- `development/00_MASTER/NEXT_TASK.md`
- `development/10_STATUS/NEXT_TASK.md`
- `development/00_MASTER/PROJECT_STATUS.md`
- `development/00_MASTER/TASK_INDEX.md`

## Tests

- Unit tests for durable file store, restart replay, and corrupted line handling.
- Unit tests for scanner paper adapter, feature flag gating, risk gate rejection, and deduplication.
- Regression tests for position lifecycle latest-status evaluation, repeated close prevention, and multi-cycle trading.
- End-to-end integration tests verifying Crypto, PSX, and PMEX production scan paths, schema preservation, and restart recovery.

## Validation

- `pytest` suite green (82 tests passing).
- `scripts/validate_architecture.py` passes (0 violations).
- `lint-imports` all 33 contracts kept.
- `scripts/validate_configuration.py` passes (34 files, hash intact, safe defaults).
- `scripts/sync_tios_status.py` and `scripts/validate_tios.py` pass with 0 warnings/errors.

## Acceptance Criteria

- [x] `paper_trading_enabled` feature flag defaults to `False`.
- [x] Durable append-only `FilePaperTradingStore` persists orders, fills, positions, pnl, and journal entries with cross-process locking.
- [x] Restart-recovery replays existing transactions and reconstructs cash, positions, and equity.
- [x] Repeated scans of identical signal produce zero duplicate orders or fills.
- [x] Risk checks reject invalid prices, missing markets, and failed risk gates.
- [x] Position state evaluates latest entry so already-closed positions cannot be re-closed or double-count PnL.
- [x] Production scan paths in `main.py` and `api/runtime.py` wired with complete fail-safe error isolation.
- [x] Zero live exchange orders, broker automation, or background daemons.
- [x] All validation gates pass and TIOS records synced.

## Future Impact

Enables live simulated trading performance tracking against scanner signals across all markets before considering live broker execution.

## Completion Report

Completed:
- [`PAPER-008_COMPLETION_REPORT.md`](PAPER-008_COMPLETION_REPORT.md)
- [`PAPER-010_COMPLETION_REPORT.md`](PAPER-010_COMPLETION_REPORT.md)
- [`PAPER-013_COMPLETION_REPORT.md`](PAPER-013_COMPLETION_REPORT.md)
