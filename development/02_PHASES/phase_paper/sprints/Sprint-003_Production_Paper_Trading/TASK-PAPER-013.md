# TASK-PAPER-013 — Paper-Trading Cash & Equity Accounting Hardening

## Sprint

Sprint-003 — Production Paper Trading Wire-Up

## Goal

Harden paper-trading accounting before any trial is authorized by enforcing available cash protection (preventing negative cash on BUY orders) and introducing true mark-to-market portfolio equity valuation with explicit handling for missing, stale, or invalid market prices.

## Scope

- **Cash Protection:**
  - Reject BUY/open requests when available cash cannot cover required notional plus commission.
  - Fail closed inside `PaperPortfolioManager.apply_open` under thread-safe mutex lock.
  - Provide fast pre-check in `SimulatedFillExecutor.execute`.
  - Recompute and preserve available cash across process restarts in `PaperPortfolioManager.__init__` from ledger transactions.
  - Ensure rejected BUY orders create no fills, positions, or journal entries in memory or on disk.
- **Mark-to-Market Equity:**
  - Decouple market price ingestion in `PaperPortfolioManager` and `FilePaperTradingStore`.
  - Support `current_prices` mapping and registered quotes with timestamps.
  - Calculate unrealized PnL and equity dynamically for open positions.
  - Define explicit behavior for missing, stale, or invalid prices; never silently treat entry price as current price.
  - Preserve exact realized PnL and cash accounting when positions close.
- **Regression Tests:**
  - BUY with sufficient cash.
  - BUY with insufficient cash (rejected, cash unmodified).
  - Commission causing insufficient available cash.
  - Rejected BUY produces zero fills, positions, or journal entries.
  - Open position valuation at higher current price (unrealized gain).
  - Open position valuation at lower current price (unrealized loss).
  - Missing and stale price handling (explicit error / status, no silent entry price fallback).
  - Closing a position realizes PnL exactly once and retains zero unrealized PnL.
  - Restart recovery and cash conservation.
- **Governance & Verification:**
  - Zero live trading, zero broker write operations, zero schedulers.
  - Pass architecture rules, configuration validation, import linting, and TIOS validation.

## Out of Scope

- Enabling `paper_trading_enabled` in production configuration.
- Modifying protected YAML configuration files.
- Live trading, live exchange orders, broker automation.
- Background daemons or scheduled recurring tasks.
- Modifying legacy scanner return structures or API schemas.
- PMEX futures margin and derivative short contracts (requires separate future task).

## Dependencies

- `paper_trading.portfolio.manager`
- `paper_trading.fill.executor`
- `paper_trading.orchestration.orchestrator`
- `paper_trading.storage.file_store`
- `paper_trading.contracts.portfolio`
- `paper_trading.exceptions`

## Architecture Impact

- Preserves all 33 import-linter contracts: `paper_trading` remains forbidden from importing forbidden layers.
- No schema breaking changes to `PaperPortfolioState` (new fields have backward-compatible defaults).
- Thread-safe cash mutation guaranteed under `RLock`.

## Implementation Notes

- Added `PaperInsufficientCashError` and `PaperValuationError` to `paper_trading.exceptions` and exported via `paper_trading`.
- Extended `PaperPortfolioState` with `unrealized_pnl: float = 0.0`, `valuation_status: str = "book_value"`, and `unpriced_symbols: tuple[str, ...] = ()`.
- Implemented cash protection in `PaperPortfolioManager.apply_open` and `SimulatedFillExecutor.execute` (raising `PaperInsufficientCashError` if `cash < notional + commission`).
- Handled `PaperInsufficientCashError` in `PaperTradingOrchestrator.execute_simulated_fill` and `ScannerPaperAdapter` so zero fills, positions, or journal entries are persisted on rejected BUY orders.
- Recomputed initial cash in `PaperPortfolioManager.__init__` from ledger transactions across restarts.
- Implemented mark-to-market pricing with explicit handling for missing, stale, or invalid market prices (strict raises `PaperValuationError`; non-strict marks `incomplete` valuation without silently assuming entry price).
- Updated `FilePaperTradingStore.compute_portfolio_state` to support mark-to-market prices and unpriced symbol tracking.

## Files Expected

- `paper_trading/exceptions.py`
- `paper_trading/contracts/portfolio.py`
- `paper_trading/__init__.py`
- `paper_trading/portfolio/manager.py`
- `paper_trading/fill/executor.py`
- `paper_trading/orchestration/orchestrator.py`
- `paper_trading/storage/file_store.py`
- `paper_trading/ledger/position_ledger.py`
- `paper_trading/adapters/scanner_paper_adapter.py`
- `tests/paper_trading/test_cash_and_equity_hardening.py`
- `tests/integration/test_production_paper_trading.py`

## Tests Required

- Unit tests for available cash sufficiency and rejection of overdraft BUY requests.
- Unit tests confirming zero fills, positions, and journal entries on cash rejection.
- Mark-to-market valuation tests for higher and lower market prices.
- Tests for explicit handling of missing, stale, or invalid prices (strict and non-strict).
- Single realized PnL realization test on position close with unrealized PnL reset.
- Restart-recovery test verifying cash preservation from historical transactions.
- Integration test suite passing with adjusted multi-symbol cash budgets.

## Validation Gates

- `pytest` test suite passing (`tests/paper_trading/` and `tests/integration/`).
- `scripts/validate_architecture.py` (0 violations).
- `lint-imports` (33 kept, 0 broken).
- `scripts/validate_configuration.py` (config hash intact).
- `scripts/validate_tios.py` (0 warnings, 0 errors).

## Acceptance Criteria

- [x] `PaperPortfolioManager.apply_open` rejects BUY orders when available cash is less than `notional + commission` with `PaperInsufficientCashError`.
- [x] Rejected orders create zero fills, zero position records, and zero journal entries in memory or on disk.
- [x] Process restarts reconstruct exact available cash from historical ledger transactions instead of resetting to initial cash.
- [x] Portfolio mark-to-market equity dynamically incorporates current prices and calculates unrealized PnL.
- [x] Missing, stale, or non-finite prices are explicitly handled (strict mode raises `PaperValuationError`; non-strict marks `valuation_status="incomplete"`) and never silently fall back to entry price.
- [x] Position close realizes PnL exactly once and resets unrealized PnL for that position to 0.0.
- [x] All 12 focused regression tests and all 106 paper trading & integration tests pass cleanly.

## Status

complete

## Completion Notes

Delivered complete implementation and validation of TASK-PAPER-013:
1. Hardened cash accounting: Mutex-locked cash verification in `apply_open`, pre-checks in `SimulatedFillExecutor`, suppression of journal logging on rejection in `PaperTradingOrchestrator`, and restart recovery of cash balance in `PaperPortfolioManager`.
2. Implemented mark-to-market valuation: Dynamic unrealized PnL and equity calculation supporting decoupled `current_prices` mapping and registered quote quotes. Missing or invalid prices are handled strictly or flagged as incomplete, preventing silent fallback to entry price.
3. Created 12 focused regression tests in `tests/paper_trading/test_cash_and_equity_hardening.py` (all 12 passing).
4. Verified entire paper trading and integration suite (106 tests passing).
5. All architecture, configuration, import linting, and TIOS validation gates passed.
