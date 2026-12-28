# TASK-PAPER-010 — Position Lifecycle & PnL Integrity Fix

## Sprint

Sprint-003 — Production Paper Trading Wire-Up

## Goal

Fix the position state tracking defect in `PositionLedger.open_for_symbol` and `FilePaperTradingStore.open_for_symbol` so that the latest position entry for a symbol determines whether an open position exists. Ensure that already-closed positions cannot be repeatedly closed by subsequent signals and realized PnL cannot be double-counted.

## Scope

- **Inspect implementations & callers:** Review `PositionLedger`, `FilePaperTradingStore`, `SimulatedFillExecutor`, and portfolio management callers.
- **Fix `open_for_symbol`:** Update `PositionLedger.open_for_symbol(symbol)` and `FilePaperTradingStore.open_for_symbol(symbol)`:
  - Latest record for symbol is OPEN $\to$ return that entry.
  - Latest record for symbol is CLOSED $\to$ return `None`.
  - No records for symbol $\to$ return `None`.
- **Fill Executor & Lifecycle Safeguards:** Ensure `SimulatedFillExecutor` does not re-close an already-closed position, and that subsequent opposite-direction signals (e.g. SELL following a closed BUY) do not produce phantom fills or duplicate PnL.
- **Durable File Store Consistency:** Maintain append-only file persistence without modifying or rewriting historical records.
- **Regression Tests:** Add comprehensive unit and integration tests covering:
  - BUY $\to$ SELL closes once.
  - BUY $\to$ SELL $\to$ SELL does not re-close the old position.
  - Subsequent new positions (BUY $\to$ SELL $\to$ BUY $\to$ SELL) open and close cleanly.
  - Consistency between in-memory `PositionLedger` and disk-backed `FilePaperTradingStore`.
  - Restart-recovery consistency after reopening the store.
  - Realized PnL and cash/equity accounting invariants.

## Out of Scope

- Enabling `paper_trading_enabled` in real configuration.
- Live trading, live exchange orders, broker write operations.
- Modifications to the 34 protected configuration YAML files.
- Background schedulers, daemons, or cron jobs.
- Modifying legacy scanner return structures or API schemas.
- Rewriting historical JSONL records.

## Dependencies

- `paper_trading.ledger.position_ledger`
- `paper_trading.storage.file_store`
- `paper_trading.fill.executor`
- `paper_trading.portfolio.manager`

## Architecture Impact

- Preserves all 33 import-linter contracts: `paper_trading` does not import `api`, `dashboard`, or `research`.
- No new layer dependencies or contract changes.
- In-memory ledgers and durable file store remain decoupled and synchronized.

## Implementation Notes

- Latest position record determines symbol status: if latest record for a symbol has `status == PositionStatus.CLOSED`, `open_for_symbol` returns `None`.
- Replay recovery and in-memory ledgers remain append-only without modifying historical data.
- Safe defaults: `paper_trading_enabled` remains `False`.

## Files Expected

- `paper_trading/ledger/position_ledger.py`
- `paper_trading/storage/file_store.py`
- `paper_trading/portfolio/manager.py`
- `paper_trading/adapters/scanner_paper_adapter.py`
- `tests/paper_trading/test_position_lifecycle.py`
- `tests/paper_trading/test_ledger.py`

## Tests Required

- Unit tests for `PositionLedger.open_for_symbol` and `FilePaperTradingStore.open_for_symbol` latest status behavior.
- Regression tests for BUY $\to$ SELL $\to$ SELL sequence preventing duplicate closes and double-counted PnL.
- Regression tests for multi-cycle BUY $\to$ SELL $\to$ BUY $\to$ SELL sequence.
- Restart-recovery test verifying PnL and portfolio cash integrity.

## Validation Gates

- `pytest` test suite passing.
- `scripts/validate_architecture.py` (0 violations).
- `lint-imports` (33 kept, 0 broken).
- `scripts/validate_configuration.py` (config hash intact).
- `scripts/validate_tios.py` (0 warnings, 0 errors).

## Acceptance Criteria

- [x] `PositionLedger.open_for_symbol(symbol)` checks the latest entry for `symbol` and returns `None` if that latest entry is `CLOSED`.
- [x] `FilePaperTradingStore.open_for_symbol(symbol)` checks the latest entry for `symbol` and returns `None` if that latest entry is `CLOSED`.
- [x] In BUY $\to$ SELL $\to$ SELL scenario, the second SELL cannot close the closed BUY position and does not double-count PnL.
- [x] Genuinely new positions can open and close cleanly after previous positions have closed.
- [x] Reopening the file store restores exactly the correct active positions, cash, equity, and realized PnL.
- [x] All unit, integration, architecture, import linter, and TIOS validation checks pass.

## Status

complete

## Completion Notes

Delivered complete fix and verified under TIOS governance:
1. `paper_trading/ledger/position_ledger.py` & `paper_trading/storage/file_store.py`: `open_for_symbol(symbol)` evaluates the latest entry for the symbol, returning `None` if latest entry is `CLOSED`.
2. `paper_trading/portfolio/manager.py`: Added defensive guard in `apply_close` rejecting non-OPEN positions.
3. `paper_trading/adapters/scanner_paper_adapter.py`: Gated scanner `SELL` signals so they only execute if an active open `BUY` position exists.
4. Added 5 dedicated regression tests in `tests/paper_trading/test_position_lifecycle.py` covering single close, repeated SELL prevention, multi-cycle trading, and restart recovery.
5. All 82 paper-trading tests pass with 88.62% test coverage.
6. Completion report: `development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/PAPER-010_COMPLETION_REPORT.md`.
