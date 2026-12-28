# TASK-PAPER-023 Audit Report: Stale-Price and Valuation Freshness Audit

**Task ID:** `TASK-PAPER-023`  
**Phase:** `phase_paper`  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete (Audit findings confirmed)  
**Scope:** Read-Only Audit of Market Price Freshness, Ingestion, Valuation, and Staleness Handling  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up

## Goal
Conduct a strict read-only audit of the market price lifecycle, timestamp tracking, freshness checks, stale price detection, and out-of-order update behavior across the paper trading codebase (specifically `PaperPortfolioManager`, `FilePaperTradingStore`, `ScannerPaperAdapter`, `PaperTradingOrchestrator`, and market session gates). Identify all architectural and operational risks associated with stale quotes and valuation accuracy without modifying application code or tests.

## Scope
- Inspect market price extraction, validation, storage, and retrieval across `paper_trading/adapters/scanner_paper_adapter.py`, `paper_trading/portfolio/manager.py`, `paper_trading/storage/file_store.py`, `paper_trading/fill/executor.py`, and `paper_trading/orchestration/orchestrator.py`.
- Audit timestamp propagation, timezone handling, and fail-open/fail-closed characteristics.
- Trace out-of-order price arrival and overwrite semantics in `set_market_price()` and `apply_open()`.
- Evaluate freshness check presence (or absence) before running equity, unrealized PnL, and drawdown calculations.
- Examine interaction between off-hours PSX session gating and cached mark-to-market prices.
- Analyze the quantitative and risk impact of mixed fresh/stale portfolios under both strict and non-strict valuation modes.
- Audit market isolation (Crypto Spot vs. PSX) regarding price caches and persistence.
- Review existing test coverage for stale-price scenarios and identify gaps.
- Provide objective, concrete policy questions and implementation boundaries for future remediation tasks.

## Out of Scope
- Implementing fixes, patches, or modifications to production code or test files.
- Modifying feature flags (`PAPER_TRADING_ENABLED`, `LIVE_TRADING_ENABLED`) or bypassing safeguards.
- Defining a specific TTL threshold or deciding economic policy (this audit discovers and reports gaps objectively).
- Modifying historical JSONL trading data or running live/simulated trading sessions.

## Dependencies
- `TASK-PAPER-020-RCA` (Valuation price propagation audit)
- `TASK-PAPER-021` (Safe valuation price propagation fix)
- `TASK-PAPER-022` (PSX market session gate implementation)

## Architecture Impact
- **Defects Identified:**
  1. *Out-of-order overwrite defect:* `set_market_price()` unconditionally overwrites current cached prices with incoming prices regardless of whether the incoming quote has an older timestamp.
  2. *Timestamp omission bypass:* Quotes missing timestamps store `(price, None)`, completely bypassing the staleness guard (`if max_age_seconds is not None and ts is not None`).
  3. *Production valuation bypass:* Neither `apply_open()`, `apply_close()`, `snapshot()`, `compute_portfolio_state()`, nor `auto_paper_trade_scanner_results()` configure or pass `max_age_seconds` in production execution. All cached quotes are treated as immortal.
  4. *Incomplete valuation equity collapse defect:* When `strict=False`, stale/unpriced positions have their market value set to $0.00 and their cost basis omitted from equity, causing total equity to collapse artificially by the entire value of the unpriced position and generating catastrophic false drawdown spikes.
  5. *Cache ephemerality:* `_market_prices` is purely in-memory and lost on process restart.

## Implementation Notes
- Audit conducted exclusively via static source inspection, code tracing, and isolated inspection scripts.
- No production files, configuration, or tests were altered.

## Files Expected
- `development/02_PHASES/phase_paper/TASK-PAPER-023-STALE-PRICE-AUDIT.md` (This audit deliverable)

## Tests Required
- Static verification of codebase against 10 audit questions.
- Verification that no code or test regressions were introduced.
- Existing test suites remain untouched and passing.

## Validation Gates
- All 10 audit questions answered with explicit file paths, class/function names, and line numbers.
- Pre-task and post-task Git status identical (only the audit report file added).
- Full TIOS structure and link validation passes.
- No live trading, paper trading execution, or historical data mutation occurred.

## Acceptance Criteria
- Objective confirmation/refutation of stale-price vulnerabilities.
- Complete lifecycle traces and diagrams included.
- Quantitative risk assessment of the incomplete valuation bug documented.
- Concrete recommendations for TASK-PAPER-024 provided.

## Status
Complete

## Completion Notes
Audit successfully completed. The primary hypothesis is CONFIRMED: production paper trading lacks price freshness enforcement, allows older prices to overwrite newer prices, and suffers from a critical equity collapse bug when unpriced or stale positions are encountered in non-strict mode.

---

## 1. Executive Verdict

**Verdict:** `CONFIRMED`

The audit confirms critical vulnerabilities in market price staleness handling and portfolio valuation freshness:

1. **Stale Prices Are Treated as Current:** The staleness enforcement parameter `max_age_seconds` is never passed in any production intake, orchestration, fill, or snapshot path. As a result, once a price is cached, it is treated as fresh indefinitely.
2. **Out-of-Order Overwrite Vulnerability:** `set_market_price()` and `apply_open()` unconditionally overwrite existing cached quotes without verifying that the incoming quote is newer than the existing quote. An older delayed quote will overwrite a newer quote.
3. **Missing Timestamps Bypass Staleness Checks:** If a scanner row omits timestamp metadata, `(price, None)` is stored. Because staleness checks require `ts is not None`, timeless quotes are permanently immune to age expiration.
4. **Catastrophic Incomplete Valuation Equity Collapse:** In non-strict valuation mode (`strict=False`), if any position is stale or missing a quote, its market value is zeroed out ($0.00) while its original purchase cost is deducted from cash. This causes total portfolio equity to artificially collapse by the full notional cost of the unpriced asset, triggering severe, false drawdown spikes.
5. **Mark-to-Market Continues Off-Hours:** Off-hours mark-to-market calculations continue to label equity as `"marked_to_market"` using Friday closing prices without flagging that the market is closed or indicating quote latency.

---

## 2. Git Status Baseline and Comparison

### Pre-Audit Baseline Git Status
```
 M api/app.py
 M api/runtime.py
 M api/snapshot_cache.py
 M config/settings.py
 M connectors/psx_connector.py
 M connectors/psx_foundation.py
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
?? development/02_PHASES/phase_paper/TASK-PAPER-020-RCA-VALUATION-AUDIT.md
?? development/02_PHASES/phase_paper/TASK-PAPER-021-IMPLEMENTATION-REPORT.md
?? development/02_PHASES/phase_paper/TASK-PAPER-022-PSX-SESSION-GATE-REPORT.md
?? development/02_PHASES/phase_paper/sprints/Sprint-003_Production_Paper_Trading/
?? development/02_PHASES/phase_tios/sprints/Sprint-007_Environment_Maintenance/
?? development/02_PHASES/phase_validation/sprints/Sprint-004_Prediction_Validation/TASK-VALIDATION-002.md
?? development/02_PHASES/phase_validation/sprints/Sprint-004_Prediction_Validation/TASK-VALIDATION-003.md
?? development/02_PHASES/phase_validation/sprints/Sprint-004_Prediction_Validation/TASK-VALIDATION-004.md
?? development/02_PHASES/phase_validation/sprints/Sprint-004_Prediction_Validation/VALIDATION-002_COMPLETION_REPORT.md
?? development/02_PHASES/phase_validation/sprints/Sprint-004_Prediction_Validation/VALIDATION-003_COMPLETION_REPORT.md
?? development/02_PHASES/phase_validation/sprints/Sprint-004_Prediction_Validation/VALIDATION-004_COMPLETION_REPORT.md
?? market_data/adapters/
?? paper_trading/adapters/
?? paper_trading/market_session.py
?? paper_trading/storage/
?? prediction_validation/engine/file_store.py
?? scripts/evaluate_predictions.py
?? signal_engine/adapters/
?? signal_engine/validation/evaluation_runner.py
?? signal_engine/validation/prediction_bridge.py
?? tests/integration/test_durable_validation_e2e.py
?? tests/integration/test_production_auto_logging.py
?? tests/integration/test_production_paper_trading.py
?? tests/integration/test_signal_validation_loop.py
?? tests/market_data/test_connector_candle_adapter.py
?? tests/paper_trading/test_cash_and_equity_hardening.py
?? tests/paper_trading/test_file_store.py
?? tests/paper_trading/test_position_lifecycle.py
?? tests/paper_trading/test_psx_session_gate.py
?? tests/paper_trading/test_scanner_paper_adapter.py
?? tests/paper_trading/test_storage_integrity_fail_closed.py
?? tests/paper_trading/test_storage_isolation_and_recovery.py
?? tests/paper_trading/test_valuation_price_propagation.py
?? tests/prediction_validation/test_file_store.py
?? tests/signal_engine/test_evaluation_runner.py
?? tests/signal_engine/test_prediction_bridge.py
?? tests/signal_engine/test_scanner_signal_mapper.py
```

### Post-Audit Git Status
Identical to pre-audit status with exactly one new untracked report file:
`development/02_PHASES/phase_paper/TASK-PAPER-023-STALE-PRICE-AUDIT.md`.  
Zero production code files modified. Zero test files modified.

---

## 3. Detailed Answers to Audit Questions

### Question 1: Where is each market price obtained, validated, stored, and updated?

#### 1. Price Extraction (Obtained)
- **Scanner Rows:** In [`paper_trading/adapters/scanner_paper_adapter.py`](../../../paper_trading/adapters/scanner_paper_adapter.py#L31-L47), `extract_scanner_price(row)` extracts quotes by checking fields in order:
  `("current_price", "latest_price", "last_close", "close", "price", "reference_price")`.
- **Signal Mapping:** In [`paper_trading/mapping/signal_mapper.py`](../../../paper_trading/mapping/signal_mapper.py#L62-L68), `map_scanner_dict(row)` populates `signal.indicator_values["reference_price"]` from `current_price` or `latest_price`.
- **Order Mapping:** In [`paper_trading/orchestration/orchestrator.py`](../../../paper_trading/orchestration/orchestrator.py#L100-L112), `map_signal(signal)` reads `signal.indicator_values.get("reference_price")` into `order.reference_price`.
- **Execution Fill:** In [`paper_trading/fill/executor.py`](../../../paper_trading/fill/executor.py#L98-L102), `compute_fill_price(order.reference_price, ...)` calculates the simulated execution price and slippage from `order.reference_price`.

#### 2. Price Validation
- **Scanner Adapter:** In [`paper_trading/adapters/scanner_paper_adapter.py`](../../../paper_trading/adapters/scanner_paper_adapter.py#L36-L46), quotes are validated to ensure they are numeric floats, `> 0.0`, and not `NaN` or `inf`.
- **Portfolio Manager:** In [`paper_trading/portfolio/manager.py`](../../../paper_trading/portfolio/manager.py#L115-L120) (`set_market_price`) and line 344 (`apply_open`), prices are validated:
  ```python
  if not isinstance(price, (int, float)) or price <= 0.0 or math.isnan(price) or math.isinf(price):
      raise PaperValuationError(..., reason="invalid_price")
  ```
- **Resolution Path:** In [`paper_trading/portfolio/manager.py`](../../../paper_trading/portfolio/manager.py#L173-L180) (`_resolve_market_price`), prices are checked for positive finite floats; invalid values return `(0.0, "invalid_price")`.
- **File Store:** In [`paper_trading/storage/file_store.py`](../../../paper_trading/storage/file_store.py#L736-L741) and lines 1052-1060, identical numerical validation is performed.

#### 3. Price Storage
- **In-Memory Cache in Portfolio Manager:** In [`paper_trading/portfolio/manager.py`](../../../paper_trading/portfolio/manager.py#L58), `self._market_prices: dict[str, tuple[float, UTCDateTime | None]] = {}`.
- **In-Memory Cache in File Store:** In [`paper_trading/storage/file_store.py`](../../../paper_trading/storage/file_store.py#L196), `self._market_prices: dict[str, tuple[float, UTCDateTime | None]] = {}`.
- **Non-Persistence:** Neither store nor manager serializes `_market_prices` to disk. The cache is entirely ephemeral and reset on process termination.

#### 4. Price Update
- **Phase 1 Ingestion:** In [`paper_trading/adapters/scanner_paper_adapter.py`](../../../paper_trading/adapters/scanner_paper_adapter.py#L259-L278), `auto_paper_trade_scanner_results()` iterates through all rows (including `HOLD` and `NEUTRAL`) and calls:
  - `portfolio_mgr.set_market_price(raw_sym, price, timestamp=row_ts)`
  - `resolved_store.set_market_price(raw_sym, price, timestamp=row_ts)`
- **Fill Execution:** In [`paper_trading/portfolio/manager.py`](../../../paper_trading/portfolio/manager.py#L350), `apply_open()` updates `self._market_prices[symbol] = (float(current_price), timestamp)`.

---

### Question 2: Is a timestamp stored with every market-price update? What timezone and timestamp format are used?

- **Storage Structure:** `set_market_price(symbol, price, timestamp=None)` accepts an optional timestamp:
  - Stored format: `tuple[float, UTCDateTime | None]` where `UTCDateTime` is a Python `datetime.datetime` with `tzinfo=datetime.timezone.utc`.
  - If omitted or `None`, `(price, None)` is stored.
- **Scanner Extraction:** In [`paper_trading/adapters/scanner_paper_adapter.py`](../../../paper_trading/adapters/scanner_paper_adapter.py#L50-L63), `extract_scanner_timestamp(row)` checks keys:
  `("timestamp", "generated_at", "generatedAt", "created_at", "time", "date")`.
  - If a naive datetime is found, it forces `.replace(tzinfo=UTC)`.
  - If an ISO-8601 string is found, it parses it via `datetime.fromisoformat()` and forces UTC.
  - If no timestamp key is present or conversion fails, it returns `None`.
- **Vulnerability:** When a scanner row has no timestamp field, `None` is passed to `set_market_price()`. The quote is stored as `(price, None)`. When `ts is None`, line 181 of `manager.py` (`if max_age_seconds is not None and ts is not None:`) evaluates to `False`, permanently exempting timeless quotes from age validation.

---

### Question 3: Does `set_market_price()` or the underlying storage allow an older timestamp to overwrite a newer price? What happens if out-of-order prices arrive?

- **Overwriting Behavior:**
  In [`paper_trading/portfolio/manager.py`](../../../paper_trading/portfolio/manager.py#L121-L122):
  ```python
  with self._lock:
      self._market_prices[symbol] = (float(price), timestamp)
  ```
  In [`paper_trading/storage/file_store.py`](../../../paper_trading/storage/file_store.py#L742-L743):
  ```python
  with self._lock:
      self._market_prices[symbol] = (float(price), timestamp)
  ```
  In [`paper_trading/portfolio/manager.py`](../../../paper_trading/portfolio/manager.py#L350):
  ```python
  self._market_prices[symbol] = (float(current_price), timestamp)
  ```
- **Audit Finding:**
  - **CONFIRMED:** `set_market_price()` and `apply_open()` unconditionally overwrite the existing dictionary entry.
  - There is zero comparison between the incoming `timestamp` and any existing cached timestamp.
  - **Out-of-Order Consequence:** If a fresh price arrives from 12:00, and an out-of-order or delayed scanner run feeds a price from 11:30, the 11:30 price silently replaces the 12:00 price. There is no monotonic sequence checking, versioning, or rejection of older timestamps.

---

### Question 4: Are there any freshness checks before equity, unrealized PnL, or drawdown calculations?

- **Audit Finding:**
  - **CONFIRMED: ZERO FRESHNESS CHECKS IN PRODUCTION RUNTIME.**
  - `_resolve_market_price()` in `manager.py` (lines 181-185) contains logic to detect staleness:
    ```python
    if max_age_seconds is not None and ts is not None:
        now = as_of or utc_now()
        age = (now - ts).total_seconds()
        if age > max_age_seconds:
            return 0.0, "stale_price"
    ```
  - However, across all caller locations:
    1. `apply_open()` ([line 375](../../../paper_trading/portfolio/manager.py#L375)): calls `self._compute_equity(as_of=timestamp)` with default `max_age_seconds=None`.
    2. `apply_close()` ([line 446](../../../paper_trading/portfolio/manager.py#L446)): calls `self._compute_equity(as_of=timestamp)` with default `max_age_seconds=None`.
    3. `snapshot()` ([line 473](../../../paper_trading/portfolio/manager.py#L473)): signature defaults `max_age_seconds=None`.
    4. `compute_portfolio_state()` in `file_store.py` ([line 969](../../../paper_trading/storage/file_store.py#L969)): signature defaults `max_age_seconds=None`.
    5. Production adapter `auto_paper_trade_scanner_results()` ([lines 200-350](../../../paper_trading/adapters/scanner_paper_adapter.py)): never specifies or passes `max_age_seconds`.
    6. Runtime CLI ([`main.py`](../../../main.py#L288-L292)) and API ([`api/runtime.py`](../../../api/runtime.py#L559-L563)): never pass `max_age_seconds`.
  - **Conclusion:** Mark-to-market equity, unrealized PnL, peak equity, and drawdown are computed against cached prices regardless of whether they are 5 minutes, 5 days, or 5 months old.

---

### Question 5: What happens when the PSX session gate closes the market, but the paper portfolio retains a cached price? Does mark-to-market valuation continue to report equity as if the price were current?

- **Audit Finding:**
  - The market session gate introduced in TASK-PAPER-022 (`validate_market_session`) actively gates directional order execution (`execute_simulated_fill` and `auto_paper_trade_scanner_results`).
  - However, mark-to-market valuation has **no market session check**.
  - When the market is closed (e.g. over the weekend or weeknights), calling `snapshot()` or `compute_portfolio_state()` continues to use the last cached quote (e.g. Friday 15:30 PKT).
  - The returned `PaperPortfolioState` reports:
    - `valuation_status = "marked_to_market"`
    - `unpriced_symbols = ()`
    - `updated_at = utc_now()` (the query time, not the quote time).
  - **Risk:** While using the last closing price is normal during market closures, the system provides no metadata indicating the market is closed, nor does it distinguish between an actively trading price and an off-hours closing price.

---

### Question 6: Can an off-hours price update (e.g., from an offline scanner or historical replay) make an old price appear current?

- **Audit Finding:**
  - **CONFIRMED: YES, VIA THREE DISTINCT VECTORS.**
  1. **Scanner Execution Timestamp vs. Exchange Quote Timestamp:**
     When a scanner runs on Sunday at 10:00 UTC, it pulls Friday's closing quote from Yahoo Finance. However, the scanner pipeline sets the record metadata `timestamp = now()` (Sunday 10:00 UTC). `extract_scanner_timestamp(row)` reads this execution timestamp and pairs it with Friday's quote. The price cache records Friday's price with a Sunday timestamp, masking a 48-hour-old quote as freshly produced.
  2. **Missing Timestamp Field:**
     If an offline scanner script outputs a DataFrame without an explicit timestamp column, `extract_scanner_timestamp(row)` returns `None`. The quote is stored as `(price, None)`. Staleness checks are completely bypassed.
  3. **Historical Backtest / Replay Ingestion:**
     If historical scanner rows are fed into `auto_paper_trade_scanner_results()`, Phase 1 writes historical prices into the live in-memory cache without validating whether the quote timestamp precedes the real-world current time.

---

### Question 7: How does the system distinguish between missing, invalid, and stale prices?

- **Audit Finding:**
  In `PaperPortfolioManager._resolve_market_price()` ([lines 154-188](../../../paper_trading/portfolio/manager.py#L154-L188)) and `FilePaperTradingStore.compute_portfolio_state()` ([lines 1048-1060](../../../paper_trading/storage/file_store.py#L1048-L1060)):
  - **Missing Price (`"missing_price"`):** Symbol is not found in `_market_prices` (or `current_prices`), or `raw_val is None`.
  - **Invalid Price (`"invalid_price"`):** Value cannot be cast to float, or is `<= 0.0`, `NaN`, or `inf`.
  - **Stale Price (`"stale_price"`):** Value is a valid positive float, but `max_age_seconds is not None` AND `ts is not None` AND `(now - ts).total_seconds() > max_age_seconds`.
- **Handling in Strict vs. Non-Strict Modes:**
  - **Strict Mode (`strict=True`):** Immediately raises `PaperValuationError(..., reason=err)` with the specific reason (`missing_price`, `invalid_price`, or `stale_price`).
  - **Non-Strict Mode (`strict=False`):** Silently appends the symbol to `unpriced_symbols` and returns `valuation_status = "incomplete"`.
  - **Defect:** In non-strict mode, `stale_price` is lumped together with `missing_price` and dropped completely to $0.00, rather than falling back to last valid close or cost basis with appropriate warning flags.

---

### Question 8: What is the impact on portfolio valuation if one position has a fresh price while another has a stale price?

- **Audit Finding:**
  - **CRITICAL VALUATION DEFECT IN NON-STRICT MODE:**
  - In `PaperPortfolioManager._compute_equity()` ([lines 282-290](../../../paper_trading/portfolio/manager.py#L282-L290)):
    ```python
    priced_positions = [p for p in open_rows if p.symbol not in unpriced]
    priced_val = 0.0
    for p in priced_positions:
        pr, _ = self._resolve_market_price(p.symbol, current_prices=current_prices, as_of=as_of)
        priced_val += p.quantity * pr

    equity = self._cash + priced_val
    return equity, unrealized_pnl, "incomplete", unpriced
    ```
  - And identically in `FilePaperTradingStore.compute_portfolio_state()` ([lines 1081-1082](../../../paper_trading/storage/file_store.py#L1081-L1082)):
    ```python
    equity = cash + priced_val
    val_status = "incomplete"
    ```
- **Failure Scenario Analysis:**
  Suppose a portfolio starts with $100,000 cash.
  1. Buys 5,000 shares of Symbol A at $10.00 ($50,000 notional).
  2. Buys 5,000 shares of Symbol B at $10.00 ($50,000 notional).
  3. Cash is now $0.00.
  4. Later, Symbol A has a fresh price of $10.00. Symbol B has a stale price (or scanner omitted B).
  5. In non-strict mode:
     - `unpriced = ("B",)`
     - `priced_positions = [A]`
     - `priced_val = 5000 * 10.00 = $50,000.00`
     - **Calculated Equity:** `equity = self._cash + priced_val = 0.00 + $50,000.00 = $50,000.00`!
     - **Peak Equity:** $100,000.00.
     - **Reported Drawdown:** `(100,000 - 50,000) / 100,000 = 50.0%`!
- **Consequence:** Because Symbol B's cost is NOT preserved in equity when it is unpriced, the portfolio reports an instantaneous, fictitious 50% drawdown collapse. Any risk gate monitoring drawdown would trigger an emergency liquidation or trading halt on false data.
- **In Strict Mode (`strict=True`):**
  - `PaperValuationError` is raised, completely blocking valuation computation.

---

### Question 9: Are prices shared or isolated between markets (Crypto Spot vs. PSX)? How is the price cache partitioned?

- **Audit Finding:**
  - **File Store Isolation:** `FilePaperTradingStore` directories are isolated by path:
    - PSX: `data/paper_trading/psx/` (or `data/paper_trading/equity/psx/`)
    - Crypto: `data/paper_trading/crypto/`
  - **Adapter Level Isolation:** In [`paper_trading/adapters/scanner_paper_adapter.py`](../../../paper_trading/adapters/scanner_paper_adapter.py#L266-L267), Phase 1 filters scan rows by market:
    ```python
    if m_id is not None and not _is_same_market(m_id, raw_mkt):
        continue
    ```
    This prevents PSX scanner runs from injecting prices into a Crypto manager instance.
  - **Instance-Level Weakness:** Inside `PaperPortfolioManager` and `FilePaperTradingStore`, `_market_prices` is a flat dictionary keyed only by `symbol: str`. If a store or manager instance is configured with `market_id=None`, it cannot prevent collisions if symbols ever overlap between markets.
  - **Persistence Partitioning:** Zero persistence across both markets; prices are stored strictly in RAM and vanish upon process termination.

---

### Question 10: What test coverage exists for stale-price scenarios? Are there any tests for timestamp staleness, out-of-order updates, or off-hours valuation?

- **Audit Finding:**
  - **Existing Tests:**
    Across the entire test repository, **only ONE test** touches `stale_price`:
    [`tests/paper_trading/test_cash_and_equity_hardening.py:362`](../../../tests/paper_trading/test_cash_and_equity_hardening.py#L362) (`test_stale_and_invalid_price_handling()`).
    - This test manually constructs `stale_prices = {"BTC/USDT": (110.0, old_ts)}`, passes `strict=True` and `max_age_seconds=60.0`, and asserts that `PaperValuationError` is raised.
  - **Missing Test Scenarios (Zero Coverage):**
    1. Zero tests for stale prices under `strict=False` (production default).
    2. Zero tests for the artificial drawdown collapse bug when one position is stale in a multi-position portfolio.
    3. Zero tests for `set_market_price()` with out-of-order timestamps (older overwriting newer).
    4. Zero tests for `FilePaperTradingStore.compute_portfolio_state()` handling stale prices.
    5. Zero tests for missing timestamp (`ts=None`) bypassing staleness.
    6. Zero tests for `ScannerPaperAdapter` Phase 1 price ingestion with stale rows or off-hours scanner runs.
    7. Zero integration tests verifying freshness parameter propagation from configuration or CLI/API to valuation.

---

## 4. Price Lifecycle and Timestamp Flow Trace

```mermaid
flowchart TD
    subgraph S1["1. Scanner Ingestion"]
        A["Scanner DataFrame"] --> B["extract_scanner_price()"]
        A --> C["extract_scanner_timestamp()"]
        B -->|price > 0.0| D["(price, timestamp)"]
        C -->|UTC or None| D
    end

    subgraph S2["2. Phase 1 Price Ingestion"]
        D --> E["portfolio_mgr.set_market_price()"]
        D --> F["resolved_store.set_market_price()"]
        E -->|Unconditional Overwrite| G["_market_prices[symbol] (RAM only)"]
        F -->|Unconditional Overwrite| H["_market_prices[symbol] (RAM only)"]
    end

    subgraph S3["3. Fill Execution (Phase 2)"]
        I["Directional Signal (BUY/SELL)"] --> J["validate_market_session()"]
        J -->|Open| K["SimulatedFillExecutor"]
        J -->|Closed| L["PaperMarketSessionClosedError (Blocked)"]
        K --> M["apply_open()"]
        M -->|Overwrites quote| G
    end

    subgraph S4["4. Valuation & Equity"]
        G --> N["_resolve_market_price()"]
        N -->|max_age_seconds is None| O["Quote Treated as Fresh Forever"]
        N -->|max_age_seconds passed| P{"(now - ts) > TTL?"}
        P -->|Yes and strict=True| Q["Raise PaperValuationError"]
        P -->|Yes and strict=False| R["Position Dropped to $0.00 -> Equity Collapses"]
        P -->|No| S["Marked to Market Equity"]
    end
```

---

## 5. Risk Assessment: Equity, PnL, and Drawdown

| Risk Category | Severity | Root Mechanism | Impact |
| :--- | :--- | :--- | :--- |
| **Incomplete Valuation Equity Collapse** | **CRITICAL** | In `_compute_equity()`, unpriced/stale positions are excluded from `priced_val` while cash remains reduced by their purchase cost. | Artificial 30%-90% drawdown spikes in multi-asset portfolios when one asset's quote is delayed or stale. False trigger of risk halts. |
| **Silent Staleness in Production** | **HIGH** | `max_age_seconds` is never passed by production callers (`main.py`, `runtime.py`, `orchestrator.py`). | Portfolio values remain frozen on old quotes without warning, masking market movements and true portfolio risk. |
| **Out-of-Order Quote Degradation** | **HIGH** | `set_market_price()` lacks timestamp monotonicity checks. | Delayed or retried scanner jobs overwrite fresh quotes with obsolete data, causing backward equity jumps. |
| **Timeless Quote Immortality** | **MEDIUM** | When a scanner row lacks timestamp metadata, `ts=None` is stored, bypassing age checks. | Third-party or ad-hoc scanner outputs become immortal in cache and never expire. |
| **Volatile In-Memory Cache** | **MEDIUM** | Market price caches are held exclusively in RAM (`_market_prices`). | Server restart wipes all mark-to-market prices; portfolio falls back to unpriced state until next full scanner run. |

---

## 6. Recommended Policy Decisions & Implementation Boundaries (for TASK-PAPER-024)

Before implementing fixes in TASK-PAPER-024, the following architectural and policy decisions should be aligned:

### 1. Market-Specific TTLs
- **PSX Equity:** Quotes are valid during session hours (`09:30-15:30 PKT`). Recommended TTL during active session: e.g., 900 seconds (15 minutes). Outside active session, closing quotes should remain valid until next session open.
- **Crypto Spot:** Continuous 24/7 market. Recommended TTL: e.g., 300-600 seconds (5-10 minutes).

### 2. Monotonic Timestamp Invariant in `set_market_price()`
- `set_market_price(symbol, price, timestamp)` must compare incoming `timestamp` against existing cached timestamp.
- If existing quote has a newer timestamp, the incoming quote must be **rejected** (logged as out-of-order drop) rather than overwriting.

### 3. Fail-Closed on Missing Timestamps
- If `extract_scanner_timestamp()` returns `None`, the quote should either:
  - Default to current UTC time (if confirmed freshly scanned), OR
  - Fail closed and refuse to update the market price cache without verified provenance.

### 4. Resolution of the Incomplete Valuation Equity Collapse Defect
- If a position's market price is stale or missing in non-strict mode:
  - **Option A (Safe Fallback with Flag):** Fall back to the position's `fill_price` (or last known valid close) for equity calculation, report `unrealized_pnl = 0.0` for that position, and mark `valuation_status = "degraded_cost_basis"` with `unpriced_symbols`. This prevents the equity collapse and false drawdown spikes while clearly signaling degraded valuation.
  - **Option B (Strict Fail-Closed):** Disallow non-strict portfolio valuation in production; require all open positions to have fresh quotes, or explicitly report valuation unavailable.

---

## 7. Confirmation of Zero Code Mutations

- **Code Modifications:** None. Zero lines of code modified in `paper_trading/`, `api/`, `connectors/`, or elsewhere.
- **Test Modifications:** None. Zero test files modified.
- **Flag Configuration:** Unchanged. `PAPER_TRADING_ENABLED=False`, `LIVE_TRADING_ENABLED=False`.
- **Historical Data:** Unchanged. Zero historical JSONL files accessed or modified.
- **External Connections:** None. No live brokers, scanners, or trading schedulers invoked.
