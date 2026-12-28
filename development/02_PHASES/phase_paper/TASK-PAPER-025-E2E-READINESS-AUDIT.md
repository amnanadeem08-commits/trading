# TASK-PAPER-025 Audit Report: End-to-End Paper Trading Readiness Audit

**Task ID:** `TASK-PAPER-025`  
**Phase:** `phase_paper`  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete (Read-Only Readiness Audit)  
**Target:** Production Paper-Trading Wire-Up, Valuation Pipeline, Session Gates, Storage Integrity, and Cash Accounting  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up

## Goal
Perform a comprehensive, evidence-based read-only audit of the existing paper-trading system in `D:\trading`. Determine whether the full execution pipeline is internally consistent and identify all remaining blockers before considering a separately authorized, isolated synthetic-only test.

## Scope
- Trace the end-to-end execution path from scanner ingestion to durable storage.
- Audit price ingestion and mark-to-market propagation for non-directional signals (`HOLD`, `NEUTRAL`, `WAIT`).
- Audit market normalization, alias handling, and currency isolation (`USDT` for Crypto Spot, `PKR` for PSX).
- Audit price freshness, TTL enforcement, monotonic sequence rules, and incomplete valuation protections.
- Audit the active PSX market session gate and off-hours weekend closing marks.
- Audit storage integrity fail-closed gates, cross-process locking, and reentrancy protections.
- Audit cash guards, commission accounting, and position sizing boundaries.
- Identify architectural blockers and operational prerequisites before synthetic testing.

## Out of Scope
- Implementing code patches or test modifications.
- Enabling paper trading or live trading in production settings (`PAPER_TRADING_ENABLED=False`, `LIVE_TRADING_ENABLED=False`).
- Placing real orders or connecting to live broker/exchange write APIs.
- Automated background schedulers or polling loops.
- Modifying historical JSONL records or production trading data.
- PMEX futures or short selling (remains strictly unsupported/bypassed).

## Dependencies
- `TASK-PAPER-018` (Storage integrity fail-closed gate)
- `TASK-PAPER-019` (Storage concurrency verification)
- `TASK-PAPER-020-RCA` (Valuation price propagation audit)
- `TASK-PAPER-021` (Safe valuation price propagation fix)
- `TASK-PAPER-022` (PSX market session gate implementation)
- `TASK-PAPER-023` (Stale-price and freshness audit)
- `TASK-PAPER-024` (Safe price freshness and incomplete valuation fix)

## Architecture Impact
- **Comprehensive Verification:** Read-only audit confirms that the five core hardening layers implemented across TASK-PAPER-018 through TASK-PAPER-024 are present, wired into production paths, and mutually consistent.
- **Fail-Closed Safety Contract Verified:** Every stage of execution (session gating, risk gating, mapping, cash check, storage integrity check) fails closed before ledger mutations can occur.
- **Identified Residual Limitations:** Cold-restart in-memory quote ephemerality, absence of exchange holiday calendar data, and lack of dynamic multi-position volatility sizing.

## Implementation Notes
- Audit conducted strictly through source code inspection, AST/file analysis, and read-only verification of existing passing test suites.
- Zero production files, configuration values, or historical data files were altered.

## Files Expected
- `development/02_PHASES/phase_paper/TASK-PAPER-025-E2E-READINESS-AUDIT.md` (This audit report)

## Tests Required
- Full verification of existing paper trading test suite (156 tests passing).

## Validation Gates
- Zero modifications to production source code or test suites.
- All pre-existing git modifications and untracked files preserved.
- `sync_tios_status.py` and `validate_tios.py` pass cleanly.

## Acceptance Criteria
- Complete execution trace documented with verified file paths and line numbers.
- Detailed evaluation of freshness, session gating, storage integrity, and cash controls.
- Objective assessment of system readiness and remaining blockers.

## Status
Complete

## Completion Notes
Audit completed; pipeline is internally consistent across all hardened subsystems with 156 passing tests. Three operational gaps identified prior to synthetic live-simulation.

---

## 1. Executive Summary and Readiness Verdict

### Verdict: **CONDITIONALLY READY FOR ISOLATED SYNTHETIC-ONLY TESTING**

The paper-trading pipeline in `D:\trading` is architecturally robust and internally consistent across its five primary defensive boundaries:
1. **Intake & Price Propagation:** Phase 1 price ingestion accurately captures market prices for both directional and non-directional scanner rows.
2. **Session Gating:** PSX market hours (`Mon-Fri 09:30-15:30 Asia/Karachi`) are actively enforced; Crypto Spot operates 24/7/365; PMEX is completely bypassed.
3. **Freshness & Valuation:** Market-specific TTLs (PSX 900s, Crypto 300s), monotonic quote sequence checks, timezone-naive rejections, and incomplete portfolio drawdown protections prevent corrupted equity or false drawdown spikes.
4. **Storage Integrity:** `FilePaperTradingStore` reconciles all 5 JSONL files under cross-process locking; detected corruption blocks all new transactions.
5. **Cash & Margin Accounting:** Cash deductions enforce `notional + commission` strictly before fill creation, preventing negative cash balances.

**Pre-requisite for Any Future Synthetic Test:**
Any testing must be executed in a dedicated, isolated temporary directory with synthetic data, using explicit parameter overrides (`enabled=True`), keeping `PAPER_TRADING_ENABLED=False` in repository configuration files.

---

## 2. Complete Execution Path Trace

The production execution chain proceeds as follows:

```
Scanner Results (DataFrame / Sequence[dict])
  │
  ▼
`auto_paper_trade_scanner_results()` (`paper_trading/adapters/scanner_paper_adapter.py:130`)
  ├─ Feature Flag Gate: `is_paper_trading_enabled()` (returns () if disabled)
  ├─ PMEX Gate: `if m_id == "pmex": return ()`
  ├─ Storage Resolution: `FilePaperTradingStore(base_dir=storage_dir/m_id, quote_currency="PKR"|"USDT")`
  ├─ Orchestrator Resolution: `PaperTradingOrchestrator` with `SimulatedFillExecutor` & `PaperPortfolioManager`
  │
  ▼
Cross-Process Lock & Storage Transaction (`file_store.py:315`)
  ├─ `with resolved_store.transaction():`
  │    ├─ `StorageProcessLock.acquire()` (OS file lock on `.store.lock`)
  │    ├─ `self.reload()` (replays `orders.jsonl`, `fills.jsonl`, `positions.jsonl`, `pnl.jsonl`, `journal.jsonl`)
  │    └─ `self._assert_integrity()` (fails closed with `PaperIntegrityError` if corruption detected)
  │
  ▼
Phase 1: Market Price Ingestion for ALL Rows (`scanner_paper_adapter.py:276-300`)
  ├─ Iterates over all rows (including `HOLD`, `NEUTRAL`, `WAIT`, `BUY`, `SELL`)
  ├─ Market Filter: `_is_same_market(m_id, raw_mkt)`
  ├─ Price Extraction: `extract_scanner_price(row)` (`current_price`, `latest_price`, `last_close`, `close`, `price`)
  ├─ Timestamp Extraction: `extract_scanner_timestamp(row)` (`quote_timestamp`, `price_timestamp`, etc.)
  ├─ Off-Hours Mark: checks if PSX is closed; flags `is_closing_price=True`
  ├─ Updates `portfolio_mgr.set_market_price(sym, price, timestamp=row_ts)` (`manager.py:220`)
  │    ├─ Monotonic Check: rejects if `timestamp < existing_ts`
  │    └─ Timezone Check: rejects naive datetime
  └─ Updates `resolved_store.set_market_price(sym, price, timestamp=row_ts)` (`file_store.py:732`)
  │
  ▼
Phase 2: Directional Signal Filtering & Execution (`scanner_paper_adapter.py:301-475`)
  ├─ Pre-filter: skips non-directional signals (`hold`, `neutral`, `wait`, `ignore`, `no_trade`, `""`)
  ├─ Mapping: `map_scanner_dict(row)` (`scanner_signal_mapper.py:220`) → `ExplainableSignal`
  ├─ Decision Filter: requires `signal.decision in {BUY, SELL}`
  ├─ Active Session Gate: `validate_market_session(signal.market_id, signal.created_at)` (`market_session.py:198`)
  │    └─ If closed: logs and skips directional trade (0 writes)
  ├─ SELL Guard: requires open BUY position in `resolved_store.open_for_symbol()`; otherwise skips
  ├─ Deduplication: checks `resolved_store.has_order_for_signal()` and orchestrator registry
  ├─ Risk Gate: `build_paper_risk_verdict(signal, APPROVED)` → `evaluate_paper_risk_gate()` (`gate.py:91`)
  ├─ Order Mapping: `resolved_orch.map_signal()` → `paper_order_from_signal()` (`signal_mapper.py:164`)
  │    ├─ Quote Currency Resolution: `PKR` for PSX, `USDT` for Crypto
  │    └─ Reference Price Validation: extracts from `indicator_values` (`close`, `price`, `reference_price`)
  │
  ▼
Simulated Fill Execution (`orchestrator.py:180`)
  ├─ Session Re-Check: raises `PaperMarketSessionClosedError` if closed at `fill_timestamp`
  ├─ Risk Authorization: `authorize_fill()` raises `PaperRiskRejectedError` if blocked
  ├─ Execution: `_fill_executor.execute(order)` (`executor.py:78`)
  │    ├─ Deterministic Fill Price: `compute_fill_price(ref_price, side)` (includes spread + slippage)
  │    ├─ Commission: `compute_commission(notional, commission_bps)`
  │    ├─ Cash Pre-Check (BUY): if `cash < notional + commission`, raises `PaperInsufficientCashError`
  │    ├─ Opening Order (BUY): `portfolio_mgr.apply_open()` (`manager.py:374`)
  │    │    ├─ Cash deduction: `cash -= (notional + commission)`
  │    │    ├─ Market price registration: `set_market_price(symbol, ref_price)`
  │    │    ├─ Position Ledger Append: `PositionLedgerEntry(status=OPEN)`
  │    │    ├─ Equity Evaluation: `_compute_equity(as_of=timestamp)`
  │    │    ├─ Drawdown Guard: preserves last authoritative drawdown if `val_status == "incomplete"`
  │    │    └─ PnL Ledger Append: `PnLLedgerEntry(running_equity=equity, drawdown=drawdown)`
  │    └─ Closing Order (SELL): `portfolio_mgr.apply_close()` (`manager.py:490`)
  │         ├─ Cash addition: `cash += (notional - commission)`
  │         ├─ Realized PnL: `(fill_price - entry_price) * qty - commission`
  │         ├─ Position Ledger Append: `PositionLedgerEntry(status=CLOSED)`
  │         └─ PnL Ledger Append: `PnLLedgerEntry(realized_pnl=realized, running_equity=equity)`
  │
  ▼
Atomic Persistence (`scanner_paper_adapter.py:453-475`)
  └─ `resolved_store.record_transaction()` (`file_store.py:817`)
       ├─ `self._assert_integrity()`
       ├─ Market & Currency validation
       ├─ Immutability checks on existing IDs
       ├─ Atomic sequential append: `orders.jsonl`, `fills.jsonl`, `positions.jsonl`, `pnl.jsonl`, `journal.jsonl`
       └─ Flushing to disk under file lock
```

---

## 3. Detailed Component Audit Findings

### 3.1 Non-Directional Signal Mark-to-Market Refresh
- **Verified Behavior:** In Phase 1 (`scanner_paper_adapter.py:276-300`), all rows—including `HOLD`, `NEUTRAL`, and `WAIT`—have their market prices extracted and passed to both `portfolio_mgr.set_market_price()` and `resolved_store.set_market_price()`.
- **Trade Immunity:** In Phase 2 (`lines 311-318`), non-directional rows are explicitly skipped before mapping or execution. Held positions have their market value and unrealized PnL refreshed without creating simulated orders, fills, or trade records.

### 3.2 Market Alias Normalization & Currency Isolation
- **Market Alias Normalization:** `_is_same_market(m1, m2)` handles canonical variants:
  - `psx`, `equity:psx` are treated as identical (`is_psx_market`).
  - `crypto`, `crypto:binance`, `spot`, `crypto_spot` are treated as identical (`is_crypto_market`).
  - Cross-market matching between Crypto and PSX fails closed.
- **Currency Isolation:**
  - PSX uses `PKR`; Crypto Spot uses `USDT`.
  - Disparate currencies in a single store trigger `PaperCurrencyMismatchError`.
  - Disparate markets in a single store trigger `PaperMarketMismatchError`.
  - Storage directory separation (`data/paper_trading/psx` vs `data/paper_trading/crypto`) ensures complete physical isolation.

### 3.3 Price Freshness and Valuation Quality
- **Configured TTLs:**
  - PSX: 900.0s (15 minutes)
  - Crypto Spot: 300.0s (5 minutes)
  - Default: 300.0s (5 minutes)
- **Monotonic Timestamp Protection:** `set_market_price()` rejects quotes with timestamps older than currently cached quotes, preventing out-of-order latency corruption.
- **Timestamp Validation:**
  - Missing timestamp (`None`) evaluated against a TTL fails closed as `"timestamp_unknown"`.
  - Timezone-naive timestamp fails closed as `"naive_timestamp"`.
- **Valuation Modes:**
  - Strict Mode (`strict=True`): Raises `PaperValuationError` if any position is unpriced, stale, or invalid. Entry price is never assumed.
  - Non-Strict Mode (`strict=False`): Marks `valuation_status="incomplete"`. Stale/unpriced assets contribute $0.00 to `priced_val`. Cost basis is preserved for display in `estimated_equity`.
- **Drawdown Protection:** When `valuation_status == "incomplete"`, `_peak_equity` is not updated and `drawdown` preserves the last authoritative drawdown (or `0.0`), preventing catastrophic false drawdown spikes in `pnl.jsonl`.
- **Off-Hours Closing Marks:** `is_valid_closing_mark_off_hours()` allows Friday closing marks (observed $\le$ 15:30 PKT) to mark held positions to market over weekends (up to 72 hours), without advancing observation timestamps or weakening execution restrictions.

### 3.4 PSX Market Session Gating
- **Active Hours:** Mon-Fri 09:30:00 to 15:30:00 Asia/Karachi (UTC+5).
  - Open boundary: 09:30:00 PKT is inclusive.
  - Close boundary: 15:30:00 PKT is exclusive.
  - Weekends: Saturday and Sunday are strictly closed.
- **Enforcement Layers:**
  1. Intake adapter skips directional processing and logs reason.
  2. Orchestrator pre-fill check raises `PaperMarketSessionClosedError`.
- **Zero-Write Guarantee:** Out-of-session signals produce exactly zero ledger, order, fill, or journal writes.
- **Crypto Spot:** Evaluates as 24/7/365 continuous trading.
- **PMEX:** Bypassed with `pmex_unsupported` reason.

### 3.5 Storage Integrity & Fail-Closed Gate
- **Reconciliation Engine:** `FilePaperTradingStore.verify_integrity()` audits:
  - Orphaned orders (orders without matching fills).
  - Orphaned fills (fills without matching orders).
  - Incomplete fills (fills without open or closed positions).
  - Unmatched positions (positions without fills).
  - Missing PnL entries (fills without PnL records).
  - Corrupted JSONL lines (malformed JSON, schema validation failures).
  - Cross-market contamination.
- **Fail-Closed Gate:** `_assert_integrity()` is evaluated at transaction entry and inside `record_transaction()`. Any detected defect raises `PaperIntegrityError`, blocking new transactions.
- **Reentrancy:** `_transaction_depth` counter supports nested transactions and prevents lock deadlocks.

### 3.6 Cash Accounting & Pre-Execution Sizing
- **Cash Deductions:** `notional + commission` deducted upon BUY opening.
- **Insufficient Cash Guard:** `SimulatedFillExecutor` pre-checks available cash against `notional + commission` before creating fills or modifying positions. Insufficient cash raises `PaperInsufficientCashError` with zero durable records.
- **Cash Flow on Close:** Position closure credits `notional - commission` back to cash balance.

---

## 4. Identified Gaps and Operational Blockers

Before conducting an isolated synthetic test, the following operational characteristics must be taken into account:

| # | Item / Gap | Current Behavior | Risk / Impact | Recommendation for Synthetic Test |
| :---: | :--- | :--- | :--- | :--- |
| 1 | **Quote Cache Cold-Start** | In-memory `_market_prices` is empty upon fresh initialization until first scan cycle runs. | If `compute_portfolio_state()` is called immediately on cold restart before scanning, portfolio state marks positions as `"incomplete"` (`missing_price`). | Ensure synthetic test driver executes a Phase 1 quote refresh before requesting initial snapshots. |
| 2 | **Exchange Holiday Calendar** | PSX gating checks Monday–Friday and weekends, but has no holiday dataset (e.g. Eid, Independence Day). | A simulated trade scheduled on a public holiday falling on a weekday would be accepted. | For synthetic testing, supply explicit simulated timestamps during standard business days. |
| 3 | **Position Sizing Dynamics** | Sizing uses static `quantity` or `default_quantity`. | No dynamic ATR / volatility-based sizing or portfolio heat limit; trades execute until cash is exhausted. | Test with explicitly parameterized fixed quantities to verify cash depletion boundaries. |
| 4 | **Production Feature Flags** | `paper_trading_enabled: bool = False` in `settings.py`. | Calling `auto_paper_trade_scanner_results()` with default settings returns `()` immediately. | Synthetic test must pass explicit parameter `enabled=True` to the adapter, keeping repository settings disabled. |

---

## 5. Audit Conclusion

The paper trading architecture in `D:\trading` is verified to be **internally consistent, safety-hardened, and fail-closed**. All prior RCA findings from TASK-PAPER-017 through TASK-PAPER-023 have been remediated and verified by 156 passing regression tests.

The system is ready for a separately authorized, isolated synthetic-only test run once authorized.
