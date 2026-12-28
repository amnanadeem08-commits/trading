# TASK-PAPER-021 Implementation Report: Safe Valuation Price Propagation Fix

**Task ID:** `TASK-PAPER-021`  
**Phase:** `phase_paper`  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete  
**Source Document:** `development/02_PHASES/phase_paper/TASK-PAPER-020-RCA-VALUATION-AUDIT.md`  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up

## Goal
Fix the confirmed market-price propagation defect identified in `TASK-PAPER-020-RCA-VALUATION-AUDIT.md` so that valid market prices (`current_price`, `latest_price`, etc.) from scanners propagate accurately into the portfolio valuation layer and durable file store without weakening storage integrity, cash guards, or market isolation.

## Scope
- Propagate scanner prices through the production call chain:  
  `Scanner → ScannerPaperAdapter → Orchestrator → Executor → PaperPortfolioManager → FilePaperTradingStore`.
- Update mark-to-market valuations for existing open positions upon receiving non-directional scan rows (`HOLD`, `NEUTRAL`, `WAIT`) without executing trades or mutating positions.
- Fix initial position valuation in `PaperPortfolioManager.apply_open()` to evaluate equity using the validated reference price, eliminating collapsed equity and artificial 100% notional drawdowns.
- Preserve strict and incomplete valuation error contracts when market prices are missing or invalid (never silently fall back to entry price).
- Add regression test coverage for all 12 requirements specified in Section 5 of `TASK-PAPER-021`.

## Out of Scope
- PSX session / market-hours gating (reserved for subsequent task).
- Enabling live or paper trading in production configurations (`PAPER_TRADING_ENABLED=False`, `LIVE_TRADING_ENABLED=False`).
- Automated background schedulers or polling threads.
- Strategy signal logic, ML models, or retraining thresholds.
- Migrating or repairing historical JSONL trading records.

## Dependencies
- `TASK-PAPER-018` (Storage integrity fail-closed gate)
- `TASK-PAPER-019` (Concurrency-only verification of storage integrity)
- `TASK-PAPER-020-RCA` (Valuation price propagation root-cause analysis)

## Implementation Notes
- Canonical scanner price extraction inspects `current_price`, PSX alias `latest_price`, and fallbacks (`last_close`, `close`, `price`, `reference_price`).
- Non-directional signals (`HOLD`, `NEUTRAL`, `WAIT`) update market prices across store and portfolio manager without placing orders or modifying position lifecycles.
- Initial position valuation in `apply_open()` receives `order.reference_price`, setting `_market_prices` prior to `_compute_equity()` calculation, eliminating false 100% drawdowns.

## Architecture Impact
- **Non-breaking interface preservation:** All existing method signatures preserved or extended with optional backwards-compatible parameters (`current_price: float | None = None`).
- **Separation of price refresh and order execution:** `auto_paper_trade_scanner_results` now executes a dedicated Phase 1 price ingestion step for all rows matching the store's market, before evaluating directional trading signals in Phase 2.
- **Fail-closed valuation contract preserved:** Missing prices continue to produce explicit `valuation_status="incomplete"` in non-strict mode and raise `PaperValuationError` in strict mode. Entry price is never fabricated as current price.

---

## 1. Root Cause Addressed

As established in `TASK-PAPER-020-RCA-VALUATION-AUDIT.md`:
1. **Initial Valuation Gap in `apply_open()`:** When `PaperPortfolioManager.apply_open()` was called during fill execution, it computed equity via `self._compute_equity(as_of=timestamp)` without any market price passed or cached for the new symbol. Because `_compute_equity()` valued unpriced positions at $0.00, equity collapsed to remaining cash immediately upon position creation, falsely recording an execution drawdown equal to 100% of notional plus commission.
2. **Scanner Adapter Discarded Non-Directional Rows:** In `paper_trading/adapters/scanner_paper_adapter.py`, scanner rows were pre-filtered to directional signals (`BUY`/`SELL`). Non-directional rows (`HOLD`, `NEUTRAL`, `WAIT`) carrying valid prices were dropped immediately, preventing mark-to-market updates for held assets.
3. **Orchestrator Injection Reference Gap:** When an orchestrator instance was provided to `auto_paper_trade_scanner_results`, `portfolio_mgr` was resolved as `None` instead of accessing `orchestrator.fill_executor.portfolio_manager`, causing ledger updates to skip manager cache synchronization.

---

## 2. Exact Files Changed and Why

| File | Change Type | Reason |
|---|---|---|
| [`paper_trading/portfolio/manager.py`](../../../paper_trading/portfolio/manager.py) | Tracked modification | Added `current_price: float | None = None` parameter to `apply_open()`. When provided and valid, registers price in `self._market_prices[symbol]` prior to `_compute_equity()` evaluation. Added `get_all_market_prices()` getter. Rejects invalid ($\le 0$, NaN, Inf) prices with `PaperValuationError`. |
| [`paper_trading/fill/executor.py`](../../../paper_trading/fill/executor.py) | Tracked modification | In `execute()`, passes `current_price=order.reference_price` to `self._portfolio.apply_open()`, ensuring initial mark-to-market valuation reflects the reference market price. |
| [`paper_trading/storage/file_store.py`](../../../paper_trading/storage/file_store.py) | Untracked modification | Added in-memory `self._market_prices` dictionary with `set_market_price()`, `update_market_prices()`, `get_market_price()`, and `get_all_market_prices()`. Updated `compute_portfolio_state()` to fall back to `self._market_prices` when `current_prices` is omitted or does not include an open position's symbol. |
| [`paper_trading/orchestration/orchestrator.py`](../../../paper_trading/orchestration/orchestrator.py) | Tracked modification | Added `set_market_price()` and `update_market_prices()` delegation methods pointing to `self._fill_executor.portfolio_manager`. |
| [`paper_trading/adapters/scanner_paper_adapter.py`](../../../paper_trading/adapters/scanner_paper_adapter.py) | Untracked modification | Added `_is_same_market()` helper. Added `extract_scanner_price()` supporting canonical `current_price`, PSX alias `latest_price`, and fallbacks (`last_close`, `close`, `price`, `reference_price`). Added `extract_scanner_timestamp()`. Split processing into Phase 1 (price ingestion for all matching-market rows) and Phase 2 (trade execution for directional BUY/SELL signals only). Fixed orchestrator portfolio manager resolution. |
| [`tests/paper_trading/test_valuation_price_propagation.py`](../../../tests/paper_trading/test_valuation_price_propagation.py) | New file (untracked) | Dedicated regression test suite implementing all 12 test requirements from Section 5 of `TASK-PAPER-021`. |

---

## 3. Price Propagation Path Before and After

### Before
```
Scanner Row (current_price / latest_price)
    │
    ▼
auto_paper_trade_scanner_results:
    ├── Discarded HOLD, NEUTRAL, WAIT rows immediately (no price ingestion).
    └── Processed BUY rows:
            │
            ▼
        Orchestrator.submit() -> FillExecutor.execute()
            │
            ▼
        PaperPortfolioManager.apply_open(..., current_price=None)
            │
            ▼
        _compute_equity(prices={})
            ├── Position valued at $0.00
            ├── Equity = cash only
            └── Drawdown = 100% of position notional (FALSE DRAWDOWN BUG)
```

### After
```
Scanner Row (current_price / latest_price / last_close)
    │
    ▼
auto_paper_trade_scanner_results:
    ├── Phase 1: Price Ingestion (All Rows matching Market)
    │     ├── extract_scanner_price() validates finite positive price
    │     ├── portfolio_mgr.set_market_price(symbol, price, ts)
    │     └── store.set_market_price(symbol, price, ts)
    │
    └── Phase 2: Trade Execution (Directional Signals Only)
          ├── BUY / SELL evaluated through risk gate & deduplication
          ├── HOLD / NEUTRAL / WAIT ignored (0 orders, 0 fills created)
          └── For BUY:
                │
                ▼
            Orchestrator.submit() -> FillExecutor.execute()
                │
                ▼
            PaperPortfolioManager.apply_open(..., current_price=order.reference_price)
                │
                ▼
            self._market_prices[symbol] = (reference_price, timestamp)
            _compute_equity(as_of=timestamp)
                ├── Position market_value = qty * reference_price
                ├── Equity = cash + market_value ($99,914.96 for $100k start)
                ├── Unrealized PnL = -$35.00 (slippage only)
                └── Drawdown = $85.04 (execution friction only, NOT 100% notional)
```

---

## 4. Tests and Verification Results

### Focused Regression Tests
**Command:**
```powershell
.venv\Scripts\python.exe -m pytest tests/paper_trading/test_valuation_price_propagation.py -v
```

**Results (12/12 Passed, Exit Code 0):**
1. `test_scanner_current_price_reaches_portfolio_valuation_layer`: PASSED (Scanner `current_price` reaches store & portfolio state).
2. `test_supported_latest_price_alias_for_psx`: PASSED (PSX `latest_price` alias extracted and valued in PKR).
3. `test_hold_row_refreshes_open_position_price_without_creating_order`: PASSED (HOLD row refreshes price; 0 new orders/fills).
4. `test_opening_position_produces_correct_market_value_equity_and_unrealized_pnl`: PASSED (Equity reflects market value + cash; drawdown < $100).
5. `test_price_change_updates_market_value_and_unrealized_pnl`: PASSED (Price up to 55k increases equity/PnL; down to 45k reflects drawdown).
6. `test_missing_or_invalid_price_never_silently_falls_back_to_entry_price`: PASSED (Missing price gives unpriced/incomplete status; invalid price raises `PaperValuationError`).
7. `test_missing_price_strict_and_incomplete_contract`: PASSED (Strict mode raises `PaperValuationError`; non-strict marks `incomplete`).
8. `test_multiple_positions_valued_correctly_when_all_prices_available`: PASSED (BTC + ETH valued accurately together).
9. `test_missing_price_for_one_position_marks_portfolio_incomplete`: PASSED (Missing ETH price flags portfolio as `incomplete`).
10. `test_crypto_spot_usdt_and_psx_pkr_market_and_price_isolation`: PASSED (Crypto USDT and PSX PKR stores completely isolated).
11. `test_integration_real_adapter_to_portfolio_production_chain`: PASSED (End-to-end scanner row → adapter → orchestrator → fill → store replay).
12. `test_non_directional_rows_neutral_wait_refresh_prices_without_trading`: PASSED (NEUTRAL and WAIT rows refresh prices with 0 orders/fills).

### Full Paper Trading Test Suite
**Command:**
```powershell
.venv\Scripts\python.exe -m pytest tests/paper_trading/ -v
```
**Outcome:** **123 passed in 6.60s** (Exit Code 0).

---

## 5. Equity and PnL Test Results

Using synthetic test parameters (Initial Cash: $100,000.00; Order: BUY 1.0 BTC at $50,000.00 reference price; Spread: 5 bps, Slippage: 2 bps on after-spread price, Commission: 10 bps):

- **Fill Price:** $50,035.005
- **Notional:** $50,035.005
- **Commission Paid:** $50.035
- **Cash Remaining:** $49,914.960
- **Market Value of Position (at $50,000.00 current price):** $50,000.000
- **Total Portfolio Equity:** $99,914.960
- **Unrealized PnL:** -$35.005 (reflecting spread and slippage)
- **Realized PnL:** $0.000
- **Valuation Status:** `marked_to_market`
- **Peak Equity:** $100,000.00
- **Drawdown:** $85.040 (representing execution friction only)

When a subsequent scan arrives with `signal="HOLD"` and `current_price=55,000.0`:
- **New Orders / Fills:** 0
- **Position Count:** 1 (unchanged)
- **Market Value:** $55,000.000
- **Total Portfolio Equity:** $104,914.960
- **Unrealized PnL:** +$4,964.995
- **Drawdown:** $0.000

---

## 6. Confirmation of Safety Invariants

1. **No Silent Fallback to Entry Price:**
   Confirmed: Neither `PaperPortfolioManager` nor `FilePaperTradingStore` ever falls back to entry price when current market price is missing. Unpriced assets are reported with `unpriced_symbols` and valued at $0.00 in non-strict mode (`valuation_status="incomplete"`), and raise `PaperValuationError` in strict mode.
2. **Storage Integrity Protections Maintained:**
   Confirmed: All 13 tests in `test_storage_integrity_fail_closed.py` and all 10 tests in `test_storage_isolation_and_recovery.py` continue to pass. The fail-closed gate blocks any transaction if orphaned records or corrupt lines exist.
3. **Market & Currency Isolation Maintained:**
   Confirmed: Crypto Spot (USDT) and PSX (PKR) records and prices cannot cross-contaminate. Cross-market prices are rejected or ignored.
4. **Feature-Flag Safety:**
   `PAPER_TRADING_ENABLED=False`  
   `LIVE_TRADING_ENABLED=False`  
   PMEX remains bypassed.

---

## 7. Git Status and Diff Summary

### Git Status (`git status --short`)
- Tracked files modified for this task:
  - `paper_trading/fill/executor.py`
  - `paper_trading/orchestration/orchestrator.py`
  - `paper_trading/portfolio/manager.py`
- Untracked files modified/created for this task:
  - `paper_trading/adapters/scanner_paper_adapter.py`
  - `paper_trading/storage/file_store.py`
  - `tests/paper_trading/test_valuation_price_propagation.py`
  - `development/02_PHASES/phase_paper/TASK-PAPER-021-IMPLEMENTATION-REPORT.md`
- Pre-existing untracked and tracked files from earlier tasks preserved without modification.

### Whitespace and Git Diff Check
`git diff --check paper_trading/fill/executor.py paper_trading/orchestration/orchestrator.py paper_trading/portfolio/manager.py` returned code 0 (zero whitespace errors).

---

## 8. Remaining Limitations

1. **PSX Session / Market-Hours Gating:**
   PSX trading session validation was explicitly excluded from this task and remains a pending task for the PSX integration track.
2. **Crash Atomicity:**
   Multi-file JSONL appends rely on process-level locking and re-load integrity validation; an OS-level atomic transactional multi-file commit is not implemented.
3. **Stale-Price Policy:**
   There is currently no automatic time-based invalidation threshold for market prices in the memory cache; prices persist with their recorded timestamps until refreshed.

## Files Expected
- `paper_trading/portfolio/manager.py`
- `paper_trading/fill/executor.py`
- `paper_trading/storage/file_store.py`
- `paper_trading/orchestration/orchestrator.py`
- `paper_trading/adapters/scanner_paper_adapter.py`
- `tests/paper_trading/test_valuation_price_propagation.py`
- `development/02_PHASES/phase_paper/TASK-PAPER-021-IMPLEMENTATION-REPORT.md`

## Tests Required
- `tests/paper_trading/test_valuation_price_propagation.py` (12 tests)
- `tests/paper_trading/test_cash_and_equity_hardening.py` (12 tests)
- `tests/paper_trading/test_position_lifecycle.py` (5 tests)
- `tests/paper_trading/test_storage_integrity_fail_closed.py` (13 tests)
- `tests/paper_trading/test_storage_isolation_and_recovery.py` (10 tests)
- `tests/paper_trading/test_scanner_paper_adapter.py` (13 tests)

## Validation Gates
1. `git diff --check` on modified code files passes with code 0.
2. `pytest tests/paper_trading/test_valuation_price_propagation.py` passes 12/12 tests.
3. `pytest tests/paper_trading/` passes 123/123 tests.
4. Feature flags verified disabled (`PAPER_TRADING_ENABLED=False`, `LIVE_TRADING_ENABLED=False`).
5. Pre-existing changes and untracked files preserved.

## Acceptance Criteria
- [x] Canonical scanner `current_price` and PSX alias `latest_price` propagate to portfolio valuation layer.
- [x] Non-directional signals (`HOLD`, `NEUTRAL`, `WAIT`) update market prices without generating orders or positions.
- [x] Position opening valuation uses reference price, eliminating collapsed equity and artificial 100% drawdowns.
- [x] Missing or invalid prices never silently fall back to entry price.
- [x] Strict and incomplete valuation error contracts fully preserved.
- [x] Crypto Spot (USDT) and PSX (PKR) markets and stores remain strictly isolated.
- [x] All 123 paper trading tests pass cleanly.

## Status
Complete

## Completion Notes
TASK-PAPER-021 successfully implemented and verified. All 12 regression tests in `test_valuation_price_propagation.py` and the full paper-trading test suite (123 tests) pass. Feature flags remain safely disabled. PSX market-hours validation remains deferred to its designated task.
