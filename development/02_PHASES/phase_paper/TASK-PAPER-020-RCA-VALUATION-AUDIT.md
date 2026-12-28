# TASK-PAPER-020-RCA: End-to-End Market Price Valuation Audit Report

**Target Scope:** Paper-Trading Valuation Price Propagation, Mark-to-Market Equity Accuracy, and PSX Market Hours Enforcement  
**Repository:** `D:\trading`  
**Mode:** Read-Only Root-Cause Analysis  
**Audit Date:** 2026-10-24  

---
## Sprint
Sprint-003 — Production Paper Trading Wire-Up

## Goal
Conduct a strict read-only root-cause analysis into why scanner market prices fail to reach the portfolio valuation layer and identify the source of collapsed equity and spurious drawdowns.

## Scope
- Inspect scanner price propagation through ScannerPaperAdapter, Orchestrator, Executor, and PaperPortfolioManager.
- Audit valuation calculations, cash accounting, equity computation, and drawdown persistence.
- Inspect PSX market session metadata and trading hour enforcement.

## Out of Scope
- Modifying production or test code.
- Enabling live or paper trading.
- Modifying historical JSONL records.

## Dependencies
- TASK-PAPER-018 (Storage integrity fail-closed gate)
- TASK-PAPER-019 (Concurrency-only verification of storage integrity)

## Architecture Impact
- Audit confirmed market prices are dropped from portfolio valuation layer and PSX session hours are unenforced.

## Implementation Notes
- Read-only audit conducted via source inspection and isolated probe execution.

## Files Expected
- development/02_PHASES/phase_paper/TASK-PAPER-020-RCA-VALUATION-AUDIT.md

## Tests Required
- N/A (Read-only audit)

## Validation Gates
- Zero modifications to production source code or test suites.

## Acceptance Criteria
- Complete root cause analysis with verified file locations and line numbers.

## Status
Complete

## Completion Notes
Root cause confirmed across 5 key areas; fix implemented in subsequent tasks (TASK-PAPER-021, TASK-PAPER-022, TASK-PAPER-024).

---

## 1. Executive Verdict

### **CONFIRMED**

The audit **fully confirms** the hypothesis:
1. **Market Price Propagation Failure:** Market prices produced by the scanners (`current_price` / `latest_price`) are completely dropped from the portfolio valuation pipeline.
2. **Immediate Collapsed Equity on Position Open:** At the moment of opening an order, `apply_open()` deducts required cash (notional + commission) from cash balance, but because no current market price is registered or passed, the newly opened position is treated as `missing_price` / `unpriced` (`priced_val = 0.0`). As a result, position market value is counted as **$0.0**, causing instantaneous equity collapse:
   $$\text{Equity} = \text{Cash} + 0.0 = \text{Initial Cash} - \text{Notional} - \text{Commission}$$
3. **Severe Spurious Drawdown:** Because peak equity remains at initial cash, the ledger records a spurious drawdown equal to the **entire position notional plus commission** (e.g., $50,085 on a $50,000 position, representing a false ~50% portfolio collapse). This corrupted snapshot is permanently persisted to disk in `pnl.jsonl`.
4. **Subsequent Scans Discard Price Updates:** In `auto_paper_trade_scanner_results`, scanner rows with non-directional signals (`HOLD`, `NEUTRAL`, `WAIT`) are discarded before processing. Consequently, subsequent scanner passes that carry updated market prices for existing positions never update mark-to-market valuations.
5. **Absence of PSX Session Gate:** PSX trading hours (`Mon-Fri 09:30-15:30 Asia/Karachi`) exist purely as static metadata strings in `connectors/psx_foundation.py`. Zero session validation is enforced across the scanner, adapter, risk gate, or orchestrator, allowing weekend and off-hours signals to trigger simulated fills and ledger entries.

---

## 2. Initial vs. Final Repository Status

### Initial Git Status
```text
 M api/app.py
 M api/runtime.py
 M api/snapshot_cache.py
 M config/settings.py
 M connectors/psx_connector.py
 M core/llm_analyzer.py
 M development/00_MASTER/NEXT_TASK.md
 M development/00_MASTER/PROJECT_STATUS.md
 M development/00_MASTER/TASK_INDEX.md
 M development/02_PHASES/phase_paper/README.md
 M development/02_PHASES/phase_tios/README.md
 M development/02_PHASES/phase_validation/README.md
 M development/10_STATUS/CURRENT.md
 M development/10_STATUS/NEXT_TASK.md
 M main.py
 M market_data/__init__.py
 M market_data/exceptions.py
 M paper_trading/__init__.py
 M paper_trading/contracts/fill.py
 M paper_trading/contracts/journal.py
 M paper_trading/contracts/ledger.py
 M paper_trading/contracts/paper_order.py
 M paper_trading/contracts/portfolio.py
 M paper_trading/exceptions.py
 M paper_trading/fill/executor.py
 M paper_trading/ledger/position_ledger.py
 M paper_trading/mapping/signal_mapper.py
 M paper_trading/orchestration/orchestrator.py
 M paper_trading/portfolio/manager.py
 M paper_trading/risk/gate.py
 M prediction_validation/__init__.py
 M prediction_validation/engine/__init__.py
 M prediction_validation/exceptions.py
 M scripts/sync_tios_status.py
 M signal_engine/__init__.py
 M signal_engine/exceptions.py
 M signal_engine/validation/__init__.py
 M tests/api/test_snapshot_cache.py
 M tests/paper_trading/test_ledger.py
 M tests/test_llm_analyzer.py
?? data/validation/
?? development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/
?? development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/
?? development/02_PHASES/phase_validation/sprints/Sprint-004_Prediction_Validation/
?? market_data/adapters/
?? paper_trading/adapters/
?? paper_trading/storage/
?? prediction_validation/engine/file_store.py
?? scripts/evaluate_predictions.py
?? signal_engine/adapters/
?? signal_engine/validation/
?? tests/integration/
?? tests/market_data/
?? tests/paper_trading/test_cash_and_equity_hardening.py
?? tests/paper_trading/test_file_store.py
?? tests/paper_trading/test_position_lifecycle.py
?? tests/paper_trading/test_scanner_paper_adapter.py
?? tests/paper_trading/test_storage_integrity_fail_closed.py
?? tests/paper_trading/test_storage_isolation_and_recovery.py
?? tests/prediction_validation/
?? tests/signal_engine/
```

### Safety Confirmation
- No application code, test scripts, or configuration files were modified.
- Feature flags remained untouched: `PAPER_TRADING_ENABLED: False`, `LIVE_TRADING_ENABLED: False`.
- Zero live trading, PMEX, broker connections, or scanners were initiated.
- No historical production trading JSONL data was accessed or altered.
- All empirical verification tests ran in isolated, temporary directories (`tmp_path`).
- The only newly created file is this RCA markdown report.

---

## 3. Production Call-Chain Architecture

```mermaid
flowchart TD
    Scanner["1. Market Scanners<br/>(main.py / api.runtime / psx.scanner)<br/>Produces: current_price / latest_price"]
    
    Scanner -->|dict / DataFrame| Adapter["2. ScannerPaperAdapter<br/>(auto_paper_trade_scanner_results)<br/>Filters out non-BUY/SELL rows<br/>Drops current_price feed!"]

    Adapter -->|ExplainableSignal| Orch["3. PaperTradingOrchestrator<br/>(execute_simulated_fill)<br/>Extracts reference_price for order only"]

    Orch -->|PaperOrderRequest| Exec["4. SimulatedFillExecutor<br/>(execute)<br/>Computes fill_price with slippage<br/>Does NOT register price in portfolio"]

    Exec -->|apply_open| PortMgr["5. PaperPortfolioManager<br/>(apply_open / _compute_equity)<br/>Deducts Cash: notional + comm<br/>Calls _compute_equity without prices!<br/>New position marked UNPRICED<br/>Equity drops to cash; Drawdown = notional!"]

    PortMgr -->|Position + PnL| Store["6. FilePaperTradingStore<br/>(record_transaction)<br/>Persists corrupted running_equity<br/>and false drawdown to pnl.jsonl!"]

    classDef broken fill:#ffdddd,stroke:#ff0000,stroke-width:2px;
    class Adapter,Exec,PortMgr broken;
```

---

## 4. Layer-by-Layer Price Propagation Analysis

| Layer | File & Function | Input Fields | Output Fields | Price Transformation / Handling | Failure / Loss Point |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Scanner Output** | `main.py:239`, `psx/scanner.py:266` | OHLCV bars, technical summaries | `current_price` (Crypto) or `latest_price` (PSX) | Floating-point closing price extracted from last bar. | **Preserved:** Price is present in the scanner output dictionary. |
| **2. Scanner Adapter Intake** | `scanner_paper_adapter.py:209-240` | `row: Mapping[str, Any]` | `ExplainableSignal` or row dropped | Pre-filters non-directional signals (`HOLD`, `NEUTRAL`, `WAIT`, `""`). | **PRICE LOST FOR OPEN POSITIONS:** Rows for existing open positions that now read `HOLD` are skipped. Prices are never passed to the portfolio manager. |
| **3. Signal Mapper** | `scanner_signal_mapper.py:280`, `signal_mapper.py:62-68` | `row`, `signal.indicator_values` | `order.reference_price` | Maps `current_price` / `latest_price` $\rightarrow$ `reference_price`. | **Transformation:** Price ceases to be a market quote feed and becomes a static order execution reference price. |
| **4. Orchestration** | `orchestrator.py:176-186` | `signal: ExplainableSignal` | `order: PaperOrderRequest` | Invokes `self._fill_executor.execute(order)`. | **Omission:** Orchestrator contains `get_portfolio_snapshot(current_prices=...)`, but passes nothing to `fill_executor.execute`. |
| **5. Fill Execution** | `executor.py:98-105, 198-212` | `order.reference_price`, `order.side` | `fill_price`, `entry_price` | Adds slippage / spread to compute fill price. | **Omission:** Executor never registers `fill_price` or `reference_price` into `portfolio_manager.set_market_price()`. |
| **6. Portfolio Manager** | `manager.py:280-366` | `apply_open(entry_price, fill_price, ...)` | `PositionLedgerEntry`, `PnLLedgerEntry` | Deducts required cash ($Q \cdot P_{\text{fill}} + \text{comm}$). Calls `self._compute_equity(as_of=timestamp)` with `current_prices=None`. | **CRITICAL ROOT CAUSE:** `_resolve_market_price()` cannot find `symbol` in empty `self._market_prices`. Position is marked `unpriced`. `priced_val = 0.0`. Equity becomes strictly cash. |
| **7. Storage Persistence** | `file_store.py:721-748` | `order`, `fill`, `position`, `pnl` | Appended to 5 JSONL files | Persists the generated records. | **Corrupted State Landed:** `pnl.jsonl` permanently stores collapsed `running_equity` and artificial `drawdown`. |
| **8. Valuation Replay** | `file_store.py:915-1044` | `store.compute_portfolio_state()` | `PaperPortfolioState` | Replays positions and PnL. Defaults `current_prices=None`. | **Permanent Incompletion:** Replay marks all open positions as `unpriced`, `incomplete`, with 0 unrealized PnL. |

---

## 5. Root Causes Confirmed with Source Evidence

### Root Cause 1: `apply_open()` Computes Equity in a Vacuum Without Prices
In `paper_trading/portfolio/manager.py:347-362`:
```python
# Lines 326: Cash is reduced by full notional + commission
self._cash -= required_cash
...
# Line 347: Equity is recomputed with no prices supplied!
equity, _, _, _ = self._compute_equity(as_of=timestamp)
self._peak_equity = max(self._peak_equity, equity)
drawdown = max(0.0, self._peak_equity - equity)
```
In `_compute_equity()` (lines 257-278):
- Because `current_prices` is `None` and `self._market_prices` is `{}`:
- `_resolve_market_price(pos.symbol)` returns `(0.0, "missing_price")`.
- `unpriced` is populated with `pos.symbol`.
- `priced_val = sum(p.quantity * 0.0) = 0.0`.
- Resulting equity:
  $$\text{equity} = \text{self.\_cash} + \text{priced\_val} = \text{self.\_cash} + 0.0 = \text{self.\_cash}$$
- Because `self._peak_equity` was `initial_cash` (e.g. $100,000):
  $$\text{drawdown} = \$100,000 - \$49,914.96 = \$50,085.04$$

### Root Cause 2: Non-Directional Scanner Rows (Price Feeds) are Dropped
In `paper_trading/adapters/scanner_paper_adapter.py:209-215`:
```python
raw_sig = (
    str(row.get("signal") or row.get("decision") or row.get("direction") or "")
    .strip()
    .lower()
)
if raw_sig in {"hold", "neutral", "wait", "ignore", "no_trade", ""}:
    continue
```
In standard trading, an open position will most frequently encounter `HOLD` or `NEUTRAL` signals during subsequent scanner cycles while the trade develops. By discarding these rows immediately, the adapter drops the latest market price (`current_price`) for every active position.

### Root Cause 3: Disconnect Between Production Callers and Price Registry
`PaperPortfolioManager` provides:
- `set_market_price(symbol, price, timestamp)`
- `update_market_prices(prices)`

However, a codebase-wide audit revealed:
- `update_market_prices` is called in **0 production locations**.
- `set_market_price` is called in **0 production locations**.
- Neither `SimulatedFillExecutor` nor `ScannerPaperAdapter` ever populates `_market_prices`. The internal price registry is permanently empty in production.

---

## 6. Disconnect Between Production Wiring and Unit Tests

The discrepancy between passing test suites and broken production valuation is explained by testing shortcuts:

| Suite | File | Setup Pattern | Flaw / Why It Masked the Bug |
| :--- | :--- | :--- | :--- |
| **Cash & Equity Hardening** | `test_cash_and_equity_hardening.py:278` | `state = mgr.snapshot(ts, current_prices={"BTC/USDT": 150.0}, strict=True)` | Tests manually construct and pass a mock `current_prices` dict directly into `snapshot()`. They never test whether production pipelines populate prices. |
| **Store Replay Hardening** | `test_cash_and_equity_hardening.py:485` | `state2 = store2.compute_portfolio_state(cfg, current_prices={"BTC/USDT": 450.0}, strict=True)` | Manually passes prices directly to the storage helper, bypassing adapter and orchestrator. |
| **Adapter Lifecycle** | `test_scanner_paper_adapter.py:218-232` | Asserts `status == PositionStatus.OPEN` on BUY and `status == PositionStatus.CLOSED` on SELL. | Only checks status enums and final realized PnL on close. **Never checks `running_equity`, `drawdown`, or `valuation_status` on open.** |

---

## 7. Valuation Scenarios and Current Repository Behavior

Empirically verified via isolated sandbox probes:

| Scenario | Input / State | Expected Accounting Behavior | Current Production Behavior | Status |
| :--- | :--- | :--- | :--- | :--- |
| **A. Clean Position Open** | Buy 1 BTC at $50,000, Cash $100,000, Comm $50. | Cash: $49,950<br/>Equity: $99,950<br/>Unrealized PnL: $0.0<br/>Drawdown: $50.00 | Cash: $49,914.96<br/>**Equity: $49,914.96**<br/>**Unpriced: ('BTC/USDT',)**<br/>**Drawdown: $50,085.04** | **BROKEN** |
| **B. Price Appreciation (HOLD)** | BTC moves to $55,000. Scanner outputs HOLD with `current_price=55000`. | Cash: $49,950<br/>Equity: $104,950<br/>Unrealized PnL: +$5,000<br/>Valuation: `marked_to_market` | Row dropped by adapter pre-filter.<br/>**Equity remains: $49,914.96**<br/>**Unrealized PnL: $0.0**<br/>Valuation: `incomplete` | **BROKEN** |
| **C. Multiple Positions** | Buy 1 BTC ($50k), then Buy 1 ETH ($3k). | Cash: $46,950<br/>Equity: $99,900 (less comms)<br/>Drawdown: Comms only | Cash: $46,909.86<br/>**Equity: $46,909.86**<br/>**Unpriced: ('BTC/USDT', 'ETH/USDT')**<br/>**Drawdown: $53,090.14** | **BROKEN** |
| **D. Missing Market Price** | Symbol has no quote in scan. Non-strict mode. | Flag position as unpriced. Do not assume entry price. | Correctly marks `valuation_status: incomplete` and adds symbol to `unpriced_symbols`. (Accounting handles contract correctly, but pipeline triggers it erroneously). | **PARTIAL** |
| **E. Invalid / Stale Price** | Non-numeric or negative price, or quote age > max age. | Reject price; flag `invalid_price` or `stale_price`. | Supported in `manager.py`, but `max_age_seconds` is never passed by callers; freshness is never enforced. | **DEFECTIVE** |
| **F. Market & Currency Isolation** | Crypto (USDT) and PSX (PKR) transactions. | Disallow mixed-currency valuations; separate by market. | Handled if `market_id` is set; but `auto_paper_trade_scanner_results` defaults to unisolated `base_dir` if legacy `orders.jsonl` exists. | **RISK** |

---

## 8. PSX Session-Gate Audit

### Inspection Findings
1. **Metadata Definition:** PSX session parameters are defined in `connectors/psx_foundation.py:31, 86`:
   - `PSX_TIMEZONE = "Asia/Karachi"`
   - `session_hours = "Mon-Fri 09:30-15:30 Asia/Karachi"`
   - `config/psx.yaml`: `timezone: Asia/Karachi`
2. **Enforcement Gap:** Neither `psx/scanner.py`, `scanner_paper_adapter.py`, `orchestrator.py`, nor `paper_trading/risk/gate.py` contains any logic validating whether the current timestamp falls within market hours.
3. **Out-of-Session Leakage:**
   - A scanner run on Sunday or outside 09:30–15:30 PKT will fetch Yahoo Finance daily bars, generate signals, pass the default `APPROVED` risk verdict, execute a simulated fill, and append orders, fills, positions, and PnL entries to the durable paper trading store.
4. **Required Gate Architecture:**
   - A timezone-aware validator inspecting `Asia/Karachi` time against the Mon–Fri 09:30–15:30 window (excluding PSX public holidays if modeled) must be introduced in the intake/risk path before simulated fill execution.

---

## 9. Storage Integrity Boundary and Valuation

- **Integrity Gate Placement:** `FilePaperTradingStore._assert_integrity()` verifies referential consistency (orders $\leftrightarrow$ fills $\leftrightarrow$ positions $\leftrightarrow$ PnL) and structural line syntax before writing.
- **Valuation Relative to Storage:**
  - Portfolio valuation happens **in-memory** in `PaperPortfolioManager.apply_open()` before storage is invoked.
  - The resulting `PnLLedgerEntry` (with corrupted `running_equity` and `drawdown`) is passed to `store.record_transaction()`.
  - Because `_assert_integrity()` checks referential linking (`trade_id`, `position_id`, `fill_id`), it verifies that the PnL entry exists and points to valid records; it does **not** validate the financial correctness of `running_equity`.
  - Thus, storage integrity passes cleanly while persisting financially corrupted valuation metrics.

---

## 10. Existing Test Coverage and Missing Tests

### Existing Tests
- `tests/paper_trading/test_cash_and_equity_hardening.py` (Unit tests with manual price dict injection).
- `tests/paper_trading/test_scanner_paper_adapter.py` (Tests order/fill/position creation, but ignores equity/drawdown values).
- `tests/paper_trading/test_storage_integrity_fail_closed.py` (Storage fail-closed referential integrity).

### Missing Tests Required for Fix
1. **End-to-End Position Open Valuation Test:**
   - Execute `auto_paper_trade_scanner_results` with a BUY scanner row.
   - Assert `result[0].portfolio.valuation_status == "marked_to_market"`.
   - Assert `result[0].portfolio.unpriced_symbols == ()`.
   - Assert `result[0].portfolio.equity == pytest.approx(initial_cash - commission)`.
   - Assert `result[0].pnl_entry.running_equity == pytest.approx(initial_cash - commission)`.
   - Assert `result[0].pnl_entry.drawdown == pytest.approx(commission)`.
2. **Scanner Price Feed Ingestion Test (HOLD Rows):**
   - Provide a batch of scanner rows containing both directional signals and `HOLD` updates with new prices.
   - Assert portfolio manager registers latest market prices for held positions.
   - Assert `unrealized_pnl` reflects the price movement.
3. **PSX Session Gate Tests:**
   - Test PSX paper execution at 11:00 PKT on a Tuesday $\rightarrow$ Accepted.
   - Test PSX paper execution at 20:00 PKT on a Tuesday $\rightarrow$ Rejected (Out of market hours).
   - Test PSX paper execution at 12:00 PKT on a Sunday $\rightarrow$ Rejected (Weekend).

---

## 11. Recommended Fix Boundaries (For Next Task)

Do **NOT** implement during this task. For the subsequent fix task:
1. **Initialize Market Price on Fill:** In `SimulatedFillExecutor.execute()` or `PaperPortfolioManager.apply_open()`, immediately register the `fill_price` (or reference price) into `self._market_prices[symbol] = (fill_price, timestamp)` before computing initial equity.
2. **Batch Ingest Scanner Prices:** In `auto_paper_trade_scanner_results`, extract `current_price` / `latest_price` from **all** rows (including `HOLD` and `NEUTRAL`) and call `portfolio_mgr.update_market_prices(extracted_prices)`.
3. **Pass Prices to Orchestrator:** Allow `orchestrator.execute_simulated_fill` and `snapshot` to propagate current price feeds down to the portfolio valuation layer.
4. **Implement PSX Session Validator:** Introduce a market session check in the adapter or risk gate before simulated fill authorization.
5. **Preserve Fail-Closed Invariants:** Ensure that positions genuinely lacking market data continue to fail closed or report `incomplete` rather than silently assuming entry price.
