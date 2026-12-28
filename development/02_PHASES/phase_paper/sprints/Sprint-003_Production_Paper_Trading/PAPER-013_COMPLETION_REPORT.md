# PAPER-013 Completion Report

**Task:** TASK-PAPER-013 — Paper-Trading Cash & Equity Accounting Hardening  
**Date:** 2026-10-24  
**Type:** Accounting Hardening + Mark-to-Market Valuation + Tests + Governance  
**Result:** Complete

## Summary of Changes

`TASK-PAPER-013` resolves the accounting weaknesses identified in `TASK-PAPER-012` prior to authorizing any paper-trading trial:

1. **Available Cash Protection:**
   - In `PaperPortfolioManager.apply_open`, under thread-safe `RLock`: Enforced mandatory check `if self._cash < notional + commission: raise PaperInsufficientCashError(...)`.
   - In `SimulatedFillExecutor.execute`: Provided fast pre-check on available cash before constructing order execution seeds or fills.
   - In `PaperTradingOrchestrator.execute_simulated_fill`: When `PaperInsufficientCashError` is raised, journal recording is bypassed.
   - In `scanner_paper_adapter.py`: Caught `PaperInsufficientCashError`, logging a clear actionable warning and skipping durable store writes. Rejected BUY orders produce zero fills, zero positions, and zero journal entries in memory or on disk.
   - On initialization of `PaperPortfolioManager`, cash is dynamically recomputed from existing ledger transactions (`_recompute_cash`), preventing available cash resets across restarts.

2. **True Mark-to-Market Portfolio Equity:**
   - Decoupled pricing from scanners: `PaperPortfolioManager` accepts market quotes via `snapshot(current_prices=...)`, `compute_unrealized_pnl(current_prices=...)`, `set_market_price(symbol, price)`, and `update_market_prices(prices)`.
   - `FilePaperTradingStore.compute_portfolio_state` updated to accept `current_prices` and support mark-to-market valuation.
   - Dynamic unrealized PnL: For BUY positions, `qty * (current_price - fill_price)`. Equity is calculated as `cash + total_open_cost + unrealized_pnl`.
   - Explicit behavior for missing, invalid, or stale prices:
     - Strict mode (`strict=True`): Raises `PaperValuationError` if any open position lacks a fresh, valid market price. Entry price is **never silently assumed**.
     - Non-strict mode (`strict=False`): Labels `valuation_status="incomplete"`, sets `unpriced_symbols` tuple, and prices only valid instruments.
     - Cash-only mode: When all positions are closed, `unrealized_pnl = 0.0`, `valuation_status="cash_only"`, and `equity = cash`.
   - Position closure realizes PnL exactly once and retains zero unrealized PnL.

3. **Position Ledger & Manager Open Position Synchronization:**
   - Added `open_positions()` to `PositionLedger` and `PaperPortfolioManager`, returning active open positions based strictly on the latest entry per symbol.

## Changed Files

| File | Change |
|------|--------|
| `paper_trading/exceptions.py` | Added `PaperInsufficientCashError` and `PaperValuationError`. |
| `paper_trading/contracts/portfolio.py` | Added `unrealized_pnl`, `valuation_status`, and `unpriced_symbols` to `PaperPortfolioState`. |
| `paper_trading/__init__.py` | Exported `PaperInsufficientCashError` and `PaperValuationError`. |
| `paper_trading/ledger/position_ledger.py` | Added `open_positions()` evaluating latest status per symbol. |
| `paper_trading/portfolio/manager.py` | Enforced cash protection, `_recompute_cash` on init, mark-to-market equity, and explicit missing/stale price handling. |
| `paper_trading/fill/executor.py` | Pre-checks available cash for BUY orders; raises `PaperInsufficientCashError`. |
| `paper_trading/orchestration/orchestrator.py` | Suppresses rejected journal entry on `PaperInsufficientCashError`; added `get_portfolio_snapshot`. |
| `paper_trading/storage/file_store.py` | Updated `compute_portfolio_state` to support mark-to-market prices and explicit missing-price handling. |
| `paper_trading/adapters/scanner_paper_adapter.py` | Added explicit catch and logging for `PaperInsufficientCashError`. |
| `tests/paper_trading/test_cash_and_equity_hardening.py` | Added 12 comprehensive unit and integration tests for cash protection, mark-to-market valuation, and restart recovery. |
| `tests/integration/test_production_paper_trading.py` | Updated mock ETH price to allow sufficient cash in multi-symbol scan test. |

## Before vs. After Accounting Examples

### 1. Cash Protection on Overdraft
- **Before:**
  - Initial cash: $10,000.
  - Signal BUY 1 BTC @ $60,000 (notional + commission = $60,060).
  - Signal BUY 1 ETH @ $60,000 (notional + commission = $60,060).
  - Both executed. Cash became -$110,120.00. Positions and fills were recorded despite negative cash.
- **After:**
  - Initial cash: $10,000.
  - Signal BUY 1 BTC @ $60,000 (notional + commission = $60,060).
  - Raised `PaperInsufficientCashError`: `required 60060.0000, available 10000.0000`.
  - Cash remains strictly $10,000.00.
  - Zero fills, zero positions, zero journal entries created.

### 2. Mark-to-Market Valuation
- **Before:**
  - Initial cash: $10,000. Buy 1 BTC @ $100. Cash = $899.85.
  - Price moves to $150.
  - `_compute_equity()` = `cash + 1.0 * fill_price` = $899.85 + $100.05 = $999.90. (Equity silently remained fixed at book cost).
- **After:**
  - Initial cash: $10,000. Buy 1 BTC @ $100. Cash = $899.85.
  - Price moves to $150.
  - `snapshot(current_prices={"BTC/USDT": 150.0})`:
    - `unrealized_pnl` = +$49.95.
    - `equity` = `cash + 1.0 * 150.00` = $1,049.85.
    - `valuation_status` = `"marked_to_market"`.
  - If price drops to $70:
    - `unrealized_pnl` = -$30.05.
    - `equity` = `cash + 1.0 * 70.00` = $969.85.

### 3. Missing / Stale Price Valuation
- **Before:**
  - If a price was missing from scanner/quotes, entry fill price was silently assumed forever.
- **After:**
  - In `strict=True` mode: Raises `PaperValuationError("missing_price for open position 'BTC/USDT'. Entry price cannot be silently assumed.")`.
  - In `strict=False` mode: Sets `valuation_status="incomplete"`, `unpriced_symbols=("BTC/USDT",)`.

## Test Execution Results

- `pytest tests/paper_trading/test_cash_and_equity_hardening.py`: 12/12 PASSED (2.52s)
- `pytest tests/paper_trading/ tests/integration/`: 106/106 PASSED (11.67s)
- `scripts/validate_configuration.py`: PASS (Exit Code: 0)
- `scripts/validate_architecture.py`: PASS (0 violations, Exit Code: 0)
- `lint-imports.exe`: PASS (33 kept, 0 broken, Exit Code: 0)
- `scripts/validate_tios.py`: PASS (0 warnings, 0 errors, Exit Code: 0)

## Confirmation of Invariants
- `paper_trading_enabled`: **False**
- `live_trading_enabled`: **False**
- Live exchange write operations: **Zero**
