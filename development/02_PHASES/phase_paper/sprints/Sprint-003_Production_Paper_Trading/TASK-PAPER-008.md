# TASK-PAPER-008 — Production Paper-Trading Wire-Up

## Sprint

Sprint-003 — Production Paper Trading Wire-Up

## Goal

Connect the existing certified paper-trading engine to eligible production scanner signals in `main.py` and `api/runtime.py` so the application can create, manage, and report simulated trades, positions, journal records, and PnL durably without placing real orders.

## Scope

- **Feature Flag Gating:** Require explicit `paper_trading_enabled` flag (default disabled `False`) via `FeatureFlagSettings` / environment variable.
- **Durable Persistence & Restart Recovery:** Implement `FilePaperTradingStore` in `paper_trading/storage/file_store.py` with cross-process locking (`StorageProcessLock`), append-only JSONL files (`orders.jsonl`, `fills.jsonl`, `positions.jsonl`, `pnl.jsonl`, `journal.jsonl`), and replay recovery of active positions, cash, and metrics.
- **Scanner Paper Adapter:** Implement `auto_paper_trade_scanner_results` in `paper_trading/adapters/scanner_paper_adapter.py` mapping scanner rows via `map_scanner_dict`, evaluating pre-fill risk gates, executing deterministic simulated fills via `PaperTradingOrchestrator`, and recording journal entries.
- **Deterministic Deduplication:** Derive order/session IDs deterministically from signal ID; repeated scans on the exact same signal must not create duplicate simulated orders or duplicate fills.
- **Fail-Safe Isolation:** Ensure paper-trading errors NEVER disrupt legacy scanner execution, Excel outputs, API responses, or prediction auto-logging.
- **Production Scan Wiring:** Wire adapter into `main.py` (`scan_market`) and `api/runtime.py` (`_compute_psx_scanner_payload`, `_compute_pmex_scanner_payload`).
- **Comprehensive Testing:** Unit and integration tests covering feature gating, risk rejection, deduplication, restart recovery, and production scan wiring.

## Out of Scope

- Live orders, real exchange credentials, live broker automation, or real money execution.
- Background schedulers, daemons, cron jobs, or automatic recurring evaluations.
- Modifications to the 34 YAML configuration files protected by configuration hash.
- Modifying legacy scanner return structures, Excel outputs, or API schemas.

## Dependencies

- `paper_trading` engine (`PaperTradingOrchestrator`, `SimulatedFillExecutor`, `PositionLedger`, `PnLLedger`, `PaperJournalService`).
- `signal_engine.adapters.scanner_signal_mapper` (`map_scanner_dict`).
- `config.settings` (`AppSettings`, `FeatureFlagSettings`).

## Architecture Impact

- Preserves all 33 import-linter contracts: `paper_trading` does not import `api`, `dashboard`, or `research`.
- Root entry point `main.py` and `api/runtime.py` invoke `paper_trading.adapters.scanner_paper_adapter`.
- Zero live execution or broker write imports. Purely simulated paper fills and append-only state persistence.

## Implementation Notes

- Storage path: uses `PAPER_TRADING_STORAGE_DIR`, falling back to `data/paper_trading`.
- Replay reconstructs cash, open positions, peak equity, and trade journal without data loss.
- Safe defaults: `paper_trading_enabled` defaults to `False`.

## Files Expected

- `paper_trading/storage/__init__.py`
- `paper_trading/storage/file_store.py`
- `paper_trading/adapters/__init__.py`
- `paper_trading/adapters/scanner_paper_adapter.py`
- `paper_trading/__init__.py`
- `config/settings.py`
- `main.py`
- `api/runtime.py`
- `tests/paper_trading/test_file_store.py`
- `tests/paper_trading/test_scanner_paper_adapter.py`
- `tests/integration/test_production_paper_trading.py`

## Tests Required

- Store persistence, cross-process locking, replay recovery, and corrupted record handling.
- Adapter feature flag gating, risk gate rejection, deterministic deduplication.
- Production wire-up in `main.py` and `api/runtime.py` for Crypto, PSX, and PMEX with schema preservation.

## Validation Gates

- `pytest` test suite passing.
- `scripts/validate_architecture.py` (0 violations).
- `lint-imports` (33 kept, 0 broken).
- `scripts/validate_configuration.py` (config hash intact).
- `scripts/validate_tios.py` (0 warnings, 0 errors).

## Acceptance Criteria

- [x] `paper_trading_enabled` flag defaults to `False`.
- [x] Durable append-only `FilePaperTradingStore` persists state and safely recovers upon process restart.
- [x] Repeated scans produce zero duplicate orders or fills.
- [x] Risk checks fail closed for invalid prices or unapproved signals.
- [x] Production scan paths wired with fail-safe error isolation.
- [x] Zero live broker automation or live exchange orders.
- [x] All validation gates pass and documentation synced.

## Status

complete

## Completion Notes

Delivered complete implementation and end-to-end integration tests for `TASK-PAPER-008`:
1. `config/settings.py`: Added `paper_trading_enabled` feature flag defaulting to `False` (safe default).
2. `paper_trading/storage/file_store.py`: Built append-only JSONL storage (`orders.jsonl`, `fills.jsonl`, `positions.jsonl`, `pnl.jsonl`, `journal.jsonl`) with cross-process file locking, corrupted record tolerance, and restart recovery replay.
3. `paper_trading/adapters/scanner_paper_adapter.py`: Implemented `auto_paper_trade_scanner_results` with feature gating, mapping via `map_scanner_dict`, deterministic deduplication, pre-fill risk evaluation, position ledger synchronization, and fail-safe isolation.
4. `main.py` & `api/runtime.py`: Production scan paths wired with fail-safe error containment.
5. Tests: 77 tests passing in `tests/paper_trading` and `tests/integration/test_production_paper_trading.py`; 88.47% test coverage achieved for `paper_trading`.
6. Validation: 0 architecture violations (863 files), 33/33 import contracts kept, 34/34 configuration files intact, zero live execution code.
7. Completion report: `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/PAPER-008_COMPLETION_REPORT.md`.
