# TASK-PAPER-024 Implementation Report: Safe Price Freshness and Incomplete Valuation Fix

**Task ID:** `TASK-PAPER-024`  
**Phase:** `phase_paper`  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete  
**Source Document:** `development/02_PHASES/phase_paper/TASK-PAPER-023-STALE-PRICE-AUDIT.md`  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up

## Goal
Implement active, configurable market-price freshness validation (`max_age_seconds`), monotonic quote timestamp sequence enforcement, timezone-awareness validation, off-hours PSX closing price valuation marks, and incomplete-portfolio equity/drawdown protections across production paper-trading paths (`PaperPortfolioManager`, `FilePaperTradingStore`, `ScannerPaperAdapter`, `PaperTradingOrchestrator`), verified by a comprehensive regression test suite.

## Scope
- Define and implement market-specific freshness TTL configuration in `PaperTradingSettings` and `FillConfig` (PSX: 900.0s / 15m; Crypto Spot: 300.0s / 5m; Default: 300.0s).
- Implement active freshness enforcement in production valuation callers (`apply_open()`, `apply_close()`, `snapshot()`, `compute_portfolio_state()`, `auto_paper_trade_scanner_results()`).
- Implement monotonic timestamp sequence protections in `set_market_price()` preventing older out-of-order quotes from overwriting newer quotes.
- Enforce fail-closed validation for missing timestamps (`timestamp=None` -> `"timestamp_unknown"`) and timezone-naive datetimes (`tzinfo=None` -> `"naive_timestamp"`).
- Implement off-hours closing price valuation marks via `is_valid_closing_mark_off_hours()`, permitting Friday closing marks within a 72-hour window during weekend/off-hours closures without falsifying quote observation times.
- Implement incomplete valuation safeguards in `_compute_equity()`: unpriced/stale positions are excluded from `priced_val`, cost basis is retained for display as `estimated_equity`, and authoritative drawdown in `PnLLedgerEntry` is preserved (not recalculated against collapsed equity).
- Deliver 15 dedicated regression tests in `tests/paper_trading/test_price_freshness_and_incomplete_valuation.py`.

## Out of Scope
- Enabling live or paper trading in production configurations (`PAPER_TRADING_ENABLED=False`, `LIVE_TRADING_ENABLED=False`).
- Automated background polling threads or continuous schedulers.
- Broker connectivity or external market data feeds.
- Strategy signal generation logic or ML retraining thresholds.
- Modifying or migrating historical JSONL files.

## Dependencies
- `TASK-PAPER-018` (Storage integrity fail-closed gate)
- `TASK-PAPER-019` (Concurrency-only verification of storage integrity)
- `TASK-PAPER-020-RCA` (Valuation price propagation audit)
- `TASK-PAPER-021` (Safe valuation price propagation fix)
- `TASK-PAPER-022` (PSX market session gate implementation)
- `TASK-PAPER-023` (Stale-price and valuation freshness audit)

## Architecture Impact
- **Configurable Freshness Contract:** Market-specific freshness thresholds (`price_freshness_psx_seconds`, `price_freshness_crypto_seconds`, `price_freshness_default_seconds`) are propagated from settings into `FillConfig` and evaluated dynamically via `get_max_age_seconds(market_id)`.
- **Timestamp Provenance and Monotonicity:** Quotes track `source_time`, `receipt_time`, and `is_closing_price`. Out-of-order quotes with older timestamps are rejected, preserving quote sequence integrity.
- **Fail-Closed Timestamp Validation:** Quotes lacking timestamps or carrying naive datetimes fail closed with distinct reason codes (`timestamp_unknown`, `naive_timestamp`) rather than bypassing staleness checks.
- **Drawdown Invariant Protection:** Incomplete portfolio valuations due to stale or missing quotes do not update `_peak_equity` and do not generate false catastrophic drawdown entries in `pnl.jsonl`.
- **Session Gate vs. Off-Hours Mark Separation:** Off-hours Friday closing marks are permitted strictly for mark-to-market valuation, while TASK-PAPER-022 session gates continue to block simulated order placement and fills outside market hours.

## Implementation Notes
- Freshness boundary evaluation uses strict inequality: `(now - ts).total_seconds() > effective_ttl`. Quotes at exactly `age == effective_ttl` are accepted as fresh; quotes at `age > effective_ttl` fail as `stale_price`.
- Monotonic timestamp sequence check: When `existing_ts` is recorded, any quote with `ts < existing_ts` is rejected and returns `False`. If an incoming quote has `ts is None`, the price is updated while keeping `existing_ts`, preventing quote observation time manipulation.
- Off-hours closing marks: `is_valid_closing_mark_off_hours` verifies that the market is closed, the quote was observed on or before closing time, and the reference time is within the configured off-hours window (default 72h).
- Incomplete equity protection: In `apply_open()` and `apply_close()`, if `val_status == "incomplete"`, `_peak_equity` is not updated, and `drawdown` records the last authoritative drawdown (or 0.0), preventing false 50%+ drawdown spikes.

## Files Expected
- `config/settings.py` (Extended `PaperTradingSettings` with TTL configurations)
- `paper_trading/contracts/fill.py` (Extended `FillConfig` with TTL fields and `get_max_age_seconds`)
- `paper_trading/contracts/portfolio.py` (Extended `PaperPortfolioState` with `unpriced_reasons` and `estimated_equity`)
- `paper_trading/orchestration/orchestrator.py` (Propagated settings into `FillConfig`)
- `paper_trading/market_session.py` (Added `is_valid_closing_mark_off_hours`)
- `paper_trading/portfolio/manager.py` (Implemented monotonic checks, freshness TTLs, incomplete valuation protections)
- `paper_trading/storage/file_store.py` (Implemented matching storage replay and valuation safeguards)
- `paper_trading/adapters/scanner_paper_adapter.py` (Propagated TTLs and closing price flags)
- `tests/paper_trading/test_price_freshness_and_incomplete_valuation.py` (Dedicated regression test suite)

## Tests Required
- 15 dedicated regression tests covering:
  1. Fresh quote accepted for valuation
  2. Quote older than configured TTL marked stale
  3. Exact TTL boundary behavior (inclusive vs exclusive)
  4. Older timestamp cannot overwrite newer quote
  5. Missing timestamp cannot bypass freshness validation
  6. Invalid and timezone-naive timestamps fail closed
  7. PSX and Crypto Spot use independent freshness settings
  8. Friday closing mark retains original observation time off-hours
  9. TASK-PAPER-022 still rejects off-session PSX execution
  10. HOLD price updates work without creating trades
  11. Stale price in multi-position portfolio produces incomplete valuation
  12. Strict mode raises expected valuation error
  13. Incomplete valuation does not persist authoritative false drawdown
  14. Later valid quote restores complete valuation
  15. Integration: end-to-end freshness through production adapter

## Validation Gates
- All 15 new regression tests pass (15/15).
- All prior paper-trading test suites pass without regressions (156/156 total).
- Zero whitespace or format check violations (`git diff --check` clean).
- Zero unpermitted file mutations, git commits, or stash operations.
- `sync_tios_status.py` and `validate_tios.py` pass cleanly.

## Acceptance Criteria
- Production valuation paths actively enforce market-specific TTLs.
- Monotonic timestamp rules block out-of-order quote corruption.
- Incomplete valuations never record false peak equity or spurious drawdown spikes.
- Friday closing marks support weekend valuation without advancing observation timestamps.
- Zero orders or fills can be executed outside market hours.

## Status
Complete

## Completion Notes
All 15 regression test scenarios and 141 existing paper trading tests passed (156/156 passing). Storage integrity, market isolation, and session gates preserved.

---

## 1. Root Causes Addressed

As documented in `TASK-PAPER-023-STALE-PRICE-AUDIT.md`, five key vulnerabilities existed in the valuation pipeline:

1. **Unenforced TTL in Production Callers:** While `_resolve_market_price()` accepted `max_age_seconds`, production callers (`apply_open()`, `apply_close()`, `snapshot()`, `compute_portfolio_state()`, `auto_paper_trade_scanner_results()`) passed `None`, treating all quotes as immortal.
2. **Missing and Naive Timestamp Bypass:** Missing timestamps (`timestamp=None`) were cached without restriction and bypassed freshness checks. Timezone-naive datetimes raised unhandled comparison errors during TTL evaluation.
3. **Out-of-Order Quote Overwrite:** Incoming prices unconditionally replaced cached values even when their timestamps were older than existing quotes, allowing delayed scanner rows to regress portfolio valuations.
4. **Catastrophic Incomplete Valuation Drawdown:** In non-strict mode, unpriced or stale positions were valued at $0.00 with their cost basis omitted from equity, collapsing portfolio equity and writing false 50%+ drawdowns into `pnl.jsonl`.
5. **Off-Hours PSX Staleness Paradox:** On weekends, PSX quotes observed at Friday close (e.g. 15:30 PKT) exceeded standard TTLs (900s), leaving portfolios unpriceable during weekend valuation checks.

---

## 2. Market-Specific Freshness Policy and Justification

| Market Identifier | Asset Class | Configured TTL | Justification |
| :--- | :--- | :--- | :--- |
| `psx`, `equity:psx` | Pakistan Equity | 900.0s (15 min) | PSX intraday trading exhibits lower tick frequency; 15-minute window accounts for typical scanner batch intervals while preventing obsolete intraday marks. |
| `crypto_spot`, `crypto` | Crypto Spot | 300.0s (5 min) | Continuous 24/7/365 crypto markets experience rapid volatility; a tighter 5-minute TTL limits execution and valuation risk. |
| `default` | Other / Fallback | 300.0s (5 min) | Conservative default for any unlisted market class. |

Freshness boundary condition:
$$\text{age} = (\text{now} - \text{timestamp}).\text{total\_seconds}()$$
- $\text{age} \le \text{effective\_ttl} \implies \text{FRESH}$ (accepted)
- $\text{age} > \text{effective\_ttl} \implies \text{STALE}$ (marked `"stale_price"`)

---

## 3. Timestamp Provenance and Monotonic Sequence Rule

Each cached market quote is tracked with structured metadata:
- `price`: validated float (> 0.0)
- `timestamp`: timezone-aware UTC datetime
- `receipt_time`: monotonic system time of ingestion
- `is_closing_price`: boolean indicating official off-hours closing mark

### Monotonic Rule:
When `set_market_price(symbol, price, timestamp)` is called:
1. If `timestamp` is timezone-naive (`ts.tzinfo is None`), it is rejected with reason `"naive_timestamp"`.
2. If `symbol` already has a cached `existing_ts`:
   - If incoming `timestamp < existing_ts`, the quote is discarded as out-of-order and returns `False`.
   - If incoming `timestamp is None`, the price is updated while preserving `existing_ts`, preventing manipulation of quote observation age.
   - If incoming `timestamp >= existing_ts`, both price and timestamp are updated.

---

## 4. Valuation Semantics: Strict vs. Incomplete Mode

When evaluating portfolio equity:

### Strict Mode (`strict=True`):
If any open position lacks a fresh, valid market price:
- Immediately raises `PaperValuationError(symbol, reason, ...)`.
- Rejects transaction continuation (fail-closed).

### Non-Strict Mode (`strict=False`):
If an open position is unpriced or stale:
- Position market value is set to $0.00 in `priced_val`.
- `valuation_status` is marked `"incomplete"`.
- `unpriced_symbols` and `unpriced_reasons` (`stale_price`, `missing_price`, `timestamp_unknown`, `naive_timestamp`) are recorded in `PaperPortfolioState`.
- `estimated_equity` provides informational display preserving cost basis:
  $$\text{estimated\_equity} = \text{cash} + \sum \text{cost\_basis}_{\text{unpriced}} + \sum \text{market\_value}_{\text{priced}}$$
- **Authoritative Drawdown Protection:** `_peak_equity` is NOT modified, and `drawdown` in `PnLLedgerEntry` is set to the last authoritative drawdown (or 0.0), preventing false liquidation signals or corrupted ledger statistics.

---

## 5. Off-Hours Closing Marks vs. PSX Trading Session Gate

- **TASK-PAPER-022 Session Gate:** Gating rule strictly enforces `Mon-Fri 09:30-15:30 Asia/Karachi` for order mapping and simulated fill execution. Out-of-session attempts raise `PaperMarketSessionClosedError` with zero durable writes.
- **TASK-PAPER-024 Off-Hours Closing Mark:** `is_valid_closing_mark_off_hours()` allows Friday closing marks (observed $\le$ 15:30 PKT) to be used for portfolio valuation during weekend closures (up to 72 hours / 259,200s), without advancing quote observation timestamps or weakening execution restrictions.

---

## 6. Regression Test Results

Suite: `tests/paper_trading/test_price_freshness_and_incomplete_valuation.py`  
Command: `.venv\Scripts\python.exe -m pytest tests\paper_trading\test_price_freshness_and_incomplete_valuation.py -v`

| # | Test Identifier | Requirement Covered | Result |
| :---: | :--- | :--- | :---: |
| 1 | `test_fresh_quote_accepted_for_valuation` | Fresh quote accepted for valuation within configured TTL | **PASSED** |
| 2 | `test_quote_older_than_configured_ttl_marked_stale` | Quote older than TTL marked stale | **PASSED** |
| 3 | `test_exact_ttl_boundary_behavior` | Exact boundary: age <= TTL is fresh; age > TTL is stale | **PASSED** |
| 4 | `test_older_timestamp_cannot_overwrite_newer_quote` | Monotonic timestamp prevents out-of-order overwrite | **PASSED** |
| 5 | `test_missing_timestamp_cannot_bypass_freshness_validation` | Timeless quote produces `timestamp_unknown` and fails closed | **PASSED** |
| 6 | `test_invalid_and_timezone_naive_timestamps_fail_closed` | Timezone-naive timestamp rejected as `naive_timestamp` | **PASSED** |
| 7 | `test_psx_and_crypto_spot_use_independent_freshness_settings` | Independent market TTLs (900s for PSX vs 300s for Crypto) | **PASSED** |
| 8 | `test_friday_closing_mark_retains_original_observation_time_off_hours` | Off-hours Friday mark valid for valuation without timestamp advance | **PASSED** |
| 9 | `test_task_paper_022_still_rejects_off_session_psx_execution` | Session gate still blocks off-hours PSX order fills | **PASSED** |
| 10 | `test_hold_price_updates_work_without_creating_trades` | HOLD signals update prices without placing orders | **PASSED** |
| 11 | `test_stale_price_in_multi_position_portfolio_produces_incomplete_valuation` | Stale position produces incomplete valuation status | **PASSED** |
| 12 | `test_strict_mode_raises_expected_valuation_error` | Strict mode raises `PaperValuationError` on stale price | **PASSED** |
| 13 | `test_incomplete_valuation_does_not_persist_authoritative_false_drawdown` | Incomplete valuation preserves last authoritative drawdown | **PASSED** |
| 14 | `test_later_valid_quote_restores_complete_valuation` | Arriving fresh quote restores complete valuation and updates equity | **PASSED** |
| 15 | `test_integration_end_to_end_freshness_through_production_adapter` | End-to-end integration via ScannerPaperAdapter | **PASSED** |

### Complete Paper-Trading Test Suite Summary:
```text
============================ 156 passed in 19.30s =============================
```

---

## 7. Remaining Limitations and Future Tasks

1. **Exchange Holiday Calendar:** PSX holiday schedule (e.g. Eid, Independence Day) is currently approximated by standard weekend rules. Integration of an explicit market holiday calendar is recommended for future hardening.
2. **Persistence of Price Cache Across Restarts:** The in-memory `_market_prices` cache is re-populated on each scanner cycle. Replaying closing prices from durable ledger snapshots on cold start could provide immediate valuation marks before the first scan cycle.

---

## 8. Verification and Safety Confirmation

- **Pre-existing User Changes:** Fully preserved; no user modifications were reset, reverted, cleaned, or stashed.
- **Feature Flags:** `PAPER_TRADING_ENABLED=False` and `LIVE_TRADING_ENABLED=False` maintained. PMEX remains bypassed.
- **Historical Data:** Zero production or historical JSONL records were modified.
- **Formatting and Whitespace:** `git diff --check` passed cleanly with 0 errors across touched files.
- **TIOS Integrity:** `scripts/sync_tios_status.py` and `scripts/validate_tios.py` passed with 0 errors and 0 warnings.
