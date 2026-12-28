# TASK-PAPER-014 — Storage Isolation, Multi-Process Consistency & Partial-Write Recovery

## Sprint

Sprint-003 — Production Paper Trading Wire-Up

## Goal

Harden paper-trading persistence and execution before any trial authorization by enforcing cross-market currency and cash isolation (preventing USDT and PKR balance mixing), guaranteeing process-level transactional locking across the read-check-execute-write cycle, and implementing auditable partial-write detection and recovery without corrupting append-only history.

## Scope

- **Market and Currency Isolation:**
  - Enforce explicit market (`market_id`) and quote currency representation across paper contracts (`PaperOrderRequest`, `SimulatedFill`, `PositionLedgerEntry`, `PnLLedgerEntry`, `PaperJournalEntry`).
  - Isolate storage directories by market (`data/paper_trading/crypto`, `data/paper_trading/psx`) to prevent cross-market contamination.
  - Reject PMEX signals at the paper trading adapter (PMEX remains unsupported and disabled for paper trading).
  - Scope in-memory ledgers and `PaperPortfolioManager` instances per market so USDT and PKR never share a cash balance.
  - Enforce market and quote currency validation in `FilePaperTradingStore` and `PaperPortfolioManager`, rejecting cross-market record insertions.
  - Preserve backward compatibility with existing JSONL records that lack explicit currency fields.
- **Concurrency and Cash Consistency:**
  - Provide atomic transactional context manager in `FilePaperTradingStore` (`store.transaction()`) holding the cross-process lock (`StorageProcessLock`) across the complete read-check-decide-write lifecycle.
  - Ensure disk state reload upon acquiring lock so concurrent processes do not act on stale cash or position state.
  - Prevent concurrent BUY orders from causing cash overdrafts across processes or threads.
  - Prevent concurrent opposite signals from executing duplicate closes or generating duplicate realized PnL.
  - Document operational limitations of file-based concurrency (single-writer per market recommended; flat-file lock contention under high load).
- **Partial-Write Detection and Recovery:**
  - Provide atomic multi-record write (`record_transaction`) validating and persisting order, fill, position, pnl, and journal entries.
  - Implement transaction integrity audit (`verify_integrity() -> IntegrityReport`) detecting orphaned orders, incomplete fills, missing positions, and corrupted lines.
  - Preserve append-only auditability without rewriting historical JSONL files.
  - Ensure `compute_portfolio_state` only credits/debits validated, complete transaction sets and ignores corrupted/incomplete records.
- **Regression Tests & Verification:**
  - Focused tests for cash ledger isolation, currency mismatch rejection, concurrent process locking, restart recovery with commissions, injected partial writes, and PMEX rejection.
  - Pass all existing regression suites, architecture validation, import linting, configuration validation, and TIOS validation.

## Out of Scope

- Enabling `paper_trading_enabled` or `live_trading_enabled`.
- Implementing PMEX futures margin, short selling, or lot multipliers.
- Rewriting historical JSONL data files or database migrations.
- Background schedulers, cron jobs, or automated continuous trading loops.
- Modifications to the 34 protected configuration YAML files.
- Changing scanner technical indicators or model training parameters.

## Dependencies

- `paper_trading.storage.file_store`
- `paper_trading.adapters.scanner_paper_adapter`
- `paper_trading.portfolio.manager`
- `paper_trading.contracts.paper_order`
- `paper_trading.contracts.fill`
- `paper_trading.contracts.ledger`
- `paper_trading.contracts.journal`
- `paper_trading.exceptions`

## Architecture Impact

- Preserves all 33 import-linter contracts: `paper_trading` remains forbidden from importing forbidden layers (`api`, `dashboard`, `research`).
- Additive, backward-compatible fields with defaults on Pydantic contracts.
- Thread-safe and cross-process safe file-level locking semantics.

## Implementation Notes

- Added `quote_currency` to order and fill contracts, and `currency` to position, pnl, and journal contracts with default `None` for backward compatibility.
- Added `PaperMarketMismatchError`, `PaperCurrencyMismatchError`, `PaperIntegrityError`, and `PaperConcurrencyError` to `paper_trading.exceptions`.
- Added market and currency configuration and validation to `FilePaperTradingStore` and `PaperPortfolioManager`.
- Added `record_transaction()` and `transaction()` context manager in `FilePaperTradingStore`.
- Added `verify_integrity()` to detect orphaned orders, missing positions, or corrupted records.
- Enforced market-isolated default storage subdirectories (`{base_dir}/{market_id}`) in `scanner_paper_adapter.py`.
- Explicitly rejected PMEX signals in `auto_paper_trade_scanner_results` (PMEX unsupported).

## Files Expected

- `paper_trading/exceptions.py`
- `paper_trading/contracts/paper_order.py`
- `paper_trading/contracts/fill.py`
- `paper_trading/contracts/ledger.py`
- `paper_trading/contracts/journal.py`
- `paper_trading/storage/file_store.py`
- `paper_trading/portfolio/manager.py`
- `paper_trading/adapters/scanner_paper_adapter.py`
- `tests/paper_trading/test_storage_isolation_and_recovery.py`
- `tests/integration/test_production_paper_trading.py`

## Tests Required

- Unit tests for Crypto (USDT) and PSX (PKR) storage and cash isolation.
- Currency and market mismatch validation tests (rejecting PSX order into Crypto store/manager).
- Multi-process / concurrent BUY overdraft prevention tests under cross-process lock.
- Concurrent duplicate close prevention tests.
- Replay and restart recovery verifying commissions and cash integrity.
- Injected partial-write failure tests (aborted write after order, fill, or position).
- Transaction integrity verification test (`verify_integrity`).
- Backward compatibility test loading legacy records without currency fields.
- PMEX disabled test verifying zero orders/fills are recorded.

## Validation Gates

- `pytest tests/paper_trading/ test_storage_isolation_and_recovery.py`
- Full paper-trading & integration suite `pytest tests/paper_trading/ tests/integration/`
- `python scripts/validate_architecture.py` (0 violations)
- `lint-imports.exe` (33 kept, 0 broken)
- `python scripts/validate_configuration.py` (config hash intact)
- `python scripts/validate_tios.py` (0 warnings, 0 errors)

## Acceptance Criteria

- [x] Crypto Spot (USDT) and PSX (PKR) data are isolated into distinct storage directories and cash ledgers.
- [x] Attempting to record cross-market or mismatched currency entries raises an explicit validation error.
- [x] PMEX scanner results are safely ignored for paper trading with an explicit informational/warning log.
- [x] `FilePaperTradingStore.transaction()` provides cross-process locked read-check-execute-write protection.
- [x] Injected partial writes (orphaned orders or incomplete fills) are detected by `verify_integrity()` and do not corrupt portfolio cash.
- [x] Replay correctly reconstructs cash and positions without double-counting.
- [x] All unit, integration, architecture, import linter, configuration, and TIOS validation checks pass.

## Status

complete

## Completion Notes

Delivered complete implementation and validation of TASK-PAPER-014:
1. Market and currency isolation: Added explicit quote currency to order, fill, position, pnl, and journal contracts. Default storage directories are isolated per market (`{base_dir}/{market_id}`). Enforced market and currency validation in `FilePaperTradingStore` and `PaperPortfolioManager`, rejecting cross-market record insertions with `PaperMarketMismatchError` or `PaperCurrencyMismatchError`.
2. PMEX gating: Safely disabled and bypassed PMEX signals in `auto_paper_trade_scanner_results` (PMEX futures/short contracts unsupported).
3. Concurrency and cash consistency: Added `FilePaperTradingStore.transaction()` context manager holding `StorageProcessLock` and reloading disk state across the read-check-execute-write sequence. Added `record_transaction()` for atomic multi-file append.
4. Partial-write recovery and integrity: Implemented `verify_integrity() -> IntegrityReport` to detect orphaned orders, incomplete fills, missing PnL entries, corrupted records, and cross-market contamination. Portfolio cash replay ignores partial writes and calculates exact cash and positions.
5. Regression test suite: Added 10 comprehensive tests in `tests/paper_trading/test_storage_isolation_and_recovery.py` (all 10 passing). All 110 paper trading and integration tests pass cleanly. All architecture, import linting, configuration, and TIOS validation gates passed.
