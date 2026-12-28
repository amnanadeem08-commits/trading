# TASK-BACKTEST-005 — Backtesting Hardening Verification Audit Report (READ-ONLY)

**Task ID:** `TASK-BACKTEST-005`  
**Phase:** `phase_paper` / `phase_backtest`  
**Mode:** Strict Read-Only Audit  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete  
**Audit Target:** TASK-BACKTEST-004 Implementation & Test Evidence  
**Repository:** `D:\trading`  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up

## Goal
Perform an independent, evidence-based, read-only audit of the backtesting hardening changes implemented in TASK-BACKTEST-004. Determine whether findings F-01 through F-08 from `TASK-PAPER-027-BACKTEST-AUDIT-REPORT.md` are genuinely resolved, partially resolved, or still open, without modifying any code, tests, configuration, or historical datasets.

## Scope
- Verify finding F-01 (drawdown calculation and bar-by-bar mark-to-market equity curve) against actual code.
- Verify finding F-02 (fill timing `next_bar_open` vs `same_bar_close` and absence of look-ahead leakage).
- Verify finding F-03 (cash constraints and unmutated portfolio state on rejected orders).
- Verify finding F-04 (Strategy Builder integration via `StrategyDefinition` and custom callables).
- Verify finding F-05 (stop-loss gap-down fills at `candle.open` with spread and slippage).
- Verify finding F-06 (volume participation limits and zero-volume handling).
- Verify finding F-07 (PSX session gating in Asia/Karachi and PSX cash equity short-selling prohibition; Crypto Spot unaffected).
- Verify finding F-08 (gross PnL, net PnL, commission, and slippage reconciliation).
- Inspect test collection and verify exact test counts without double-counting.
- Validate safety flags, Git preservation, and TD-BT-01 architectural boundaries.

## Out of Scope
- Modifying production or backtesting source code.
- Modifying or adding unit, integration, or regression tests.
- Changing configuration settings or feature flags.
- Enabling live trading or paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).
- Enabling PMEX operational trading (remains bypassed).
- F-09 ML scaffolding implementation (remains research scaffolding).

## Dependencies
- `TASK-PAPER-027` (Backtesting & Strategy Evaluation Audit)
- `TASK-BACKTEST-004` (Backtesting Hardening + Regression Verification)
- `STRATEGY-001` (`strategy_builder` DSL and Evaluator)
- `TASK-PAPER-022` (PSX Session Gate Contract)

## Architecture Impact
- **Read-Only Invariant:** This audit makes zero changes to platform source code or test files.
- **Verification of TD-BT-01 Boundary:** Confirms that `backtesting/` has zero direct imports from `paper_trading`, preserving strict modular separation.
- **Verification of Fail-Closed Guards:** Confirms that rejected orders (insufficient cash, closed session, prohibited short, volume limit) produce explicit `BacktestTradeLifecycle.REJECTED` records with zero cash mutation.

## Implementation Notes
- Audit conducted exclusively via static code analysis, mathematical tracing, and safe read-only test suite execution.
- Evaluated `backtesting/contracts/config.py`, `backtesting/contracts/request.py`, `backtesting/contracts/run.py`, `backtesting/engine/runner.py`, `backtesting/engine/metrics.py`, `backtesting/engine/market_session.py`, and `tests/backtesting/test_backtest_hardening.py`.

## Files Expected
- `development/02_PHASES/phase_paper/TASK-BACKTEST-005-VERIFICATION-AUDIT-REPORT.md` (This audit report)

## Tests Required
- Re-run `pytest tests/backtesting/test_backtest_hardening.py -v` (10 tests).
- Re-run full backtesting test suite `tests/backtesting/` (43 tests).
- Re-run `tests/strategy_builder/` (24 tests).
- Re-run `tests/integration/test_backtesting_e2e.py` and `tests/integration/test_strategy_backtesting_adapter.py` (6 tests).
- Re-run `tests/pmex/test_pmex_backtest.py` (1 test).
- Validate 0 failures, 0 errors, and analyze test collection uniqueness.

## Validation Gates
- All 74 backtesting-related tests pass with 0 failures.
- `git status --short` confirms no source, test, or config files were modified by this audit.
- Feature flags confirmed disabled (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`, PMEX bypassed).
- `python scripts/sync_tios_status.py` passes.
- `python scripts/validate_tios.py` passes with 0 warnings and 0 errors.

## Acceptance Criteria
- Objective, evidence-based verdicts assigned for F-01 through F-08 (`FIXED`, `PARTIALLY FIXED`, `UNRESOLVED`, or `NOT VERIFIED`).
- Mathematical derivations and numerical examples provided for each finding.
- Limitations and remaining blockers clearly identified.
- Single recommended next task specified.

## Status
Complete

## Completion Notes
TASK-BACKTEST-005 independently audited TASK-BACKTEST-004. Findings F-01, F-02, F-03, F-04, F-05, F-06, F-07, and F-08 are all confirmed **FIXED**. All 74 backtesting-related tests pass with 100% pass rate. Git status and safety flags remain preserved.

---

## 1. Safety & Preservation Verification

### 1.1 Git Status & File Modification Checks
A pre-audit Git status was captured at 2026-10-24 11:23:38 PKT:
- No tracked or untracked source files were touched by this audit.
- No Git staging, committing, stashing, resetting, or cleaning was performed.
- Only the present audit report file was created in `development/02_PHASES/phase_paper/`.

### 1.2 System Feature Flags & Operational Isolation
Verified via `config/settings.py` and runtime configuration:
```python
live_trading_enabled: False
paper_trading_enabled: False
pmex_enabled: False
```
No live broker connections, operational paper-trading sessions, or market order transmissions occurred.

---

## 2. Independent Code Review: Findings F-01 through F-08

### F-01 — Drawdown Accounting & Bar-by-Bar Mark-to-Market Equity
- **Status:** **FIXED**
- **Target Files:** `backtesting/engine/runner.py:413, 697-710, 732`, `backtesting/contracts/run.py:25`
- **Code Inspection:**
  1. `equity_curve` is initialized with `[config.initial_cash]`.
  2. In the main feed loop (`for index in range(feed.total)`), equity is evaluated at the end of every candle (step 4):
     ```python
     if open_position is not None:
         if open_position.direction == DecisionState.BUY:
             unrealized_gross = (float(candle.close) - open_position.entry_price) * open_position.quantity
         else:
             unrealized_gross = (open_position.entry_price - float(candle.close)) * open_position.quantity
         bar_equity = cash + unrealized_gross - open_position.fees
     else:
         bar_equity = cash
     equity_curve.append(bar_equity)
     ```
  3. `cash` is kept constant at the cumulative realized closed-trade balance while a position is open; it is only mutated upon position closure (`cash += closed.net_pnl; open_position = None`).
  4. End-of-data handling (step 5) closes open positions at the final bar close and updates `equity_curve[-1] = cash`, ensuring the terminal equity point matches the final realized close.
  5. **Double-Counting Check:** No double-counting occurs. Realized PnL is tracked in `cash`, while unrealized PnL is tracked strictly when `open_position is not None`. When a position exits, `open_position` becomes `None` on the same bar, ensuring `bar_equity = cash`.
  6. **Intra-Trade Numerical Verification:**
     - In `test_f01_intra_trade_drawdown_captured_in_equity_curve`:
       - Account: \$100,000 cash.
       - Trade: BUY 1.0 unit at \$100.0, 30% stop, 8% target.
       - Bars 42–45: Price collapses to \$80.0 (interim unrealized loss of -\$20.00).
       - Bar 46: Price rebounds to \$110.0 (take-profit executed for +\$3.79 net profit).
       - *Legacy Engine:* Reported `max_drawdown = $0.00` because the closed trade was a win.
       - *Hardened Engine:* Reports `max_drawdown = $20.00` (capturing the interim \$80.0 dip). Verified: `result.summary.max_drawdown >= 19.5`.

---

### F-02 — Fill Timing & Execution Realism
- **Status:** **FIXED**
- **Target Files:** `backtesting/contracts/config.py:27-30`, `backtesting/engine/runner.py:416, 429-501, 618-624`
- **Code Inspection:**
  1. `fill_timing` is defined as `Literal["next_bar_open", "same_bar_close"]` defaulting to `"next_bar_open"`.
  2. When a signal is generated on candle $i$ close:
     - Signal and risk are evaluated strictly on `feed.history_window()`.
     - The signal is not filled on candle $i$; instead, it is staged into `_PendingEntry(signal, bar_index=i, timestamp=candle.timestamp, ...)`.
  3. When the loop advances to candle $i+1$:
     - Pending entry fills at `candle.open` of bar $i+1$.
     - `entry_bar_index` is recorded as $i+1$.
     - `entry_at` is recorded as `candles[i+1].timestamp`.
  4. Exit evaluation (`_check_exit`) executes on bar $i+1$ against `candle.low` and `candle.high`, properly evaluating whether the freshly opened position hit stop-loss or take-profit during bar $i+1$.
  5. **Final Candle Handling:** If a signal is generated on bar $N-1$ (the last bar of the dataset), `feed.advance_to()` terminates. The pending order expires unfilled because no subsequent bar exists. Verified by `test_f02_signal_on_last_candle_expires_unfilled_with_next_bar_open` (`total_trades == 0`).
  6. **Look-Ahead Leakage Check:** Confirmed zero look-ahead leakage. `ChronologicalCandleFeed.history_window()` returns bars $0 \dots i$; future bars remain completely inaccessible.

---

### F-03 — Cash & Capital Constraints
- **Status:** **FIXED**
- **Target Files:** `backtesting/contracts/config.py:31-34`, `backtesting/engine/runner.py:464-481, 658-675`
- **Code Inspection:**
  1. `enforce_cash_limits: bool = True` is declared on `BacktestConfig`.
  2. Prior to opening an order (both in `next_bar_open` and `same_bar_close`), the runner computes:
     $$\text{required\_cash} = \text{notional} + \text{commission}$$
     $$\text{where } \text{notional} = \text{fill\_price} \times \text{effective\_qty}$$
  3. If `cash < required_cash`, the order is rejected:
     - Appends `BacktestTradeResult` with `lifecycle=BacktestTradeLifecycle.REJECTED` and `risk_rejection_reason="insufficient_cash"`.
     - `cash` is not mutated.
  4. Verified by `test_f03_insufficient_cash_rejects_trade_and_preserves_equity`:
     - Underfunded account (\$50 cash vs \$100 asset) resulted in `rejected_trades=1`, `total_trades=0`, and `final_equity=50.0`.
     - Sufficiently funded account (\$200 cash) executed successfully (`total_trades=1`).

---

### F-04 — Strategy Builder Integration
- **Status:** **FIXED**
- **Target Files:** `backtesting/contracts/request.py:29-30`, `backtesting/engine/runner.py:367-397`
- **Code Inspection:**
  1. `BacktestRequest` was extended with:
     ```python
     strategy_definition: Any | None = None
     strategy_evaluator: Any | None = None
     ```
  2. `_evaluate_signal_source` implements strict precedence:
     ```python
     if request.strategy_evaluator is not None:
         return request.strategy_evaluator(...)
     if request.strategy_definition is not None:
         from strategy_builder.adapters.backtesting import evaluate_strategy_signal_at_bar
         return evaluate_strategy_signal_at_bar(...)
     return evaluate_signal_at_bar(...)
     ```
  3. **Silent Fallback Check:** If `strategy_definition` or `strategy_evaluator` is provided, execution never reaches `evaluate_signal_at_bar` (`RSIMACDRule`).
  4. Verified by `test_f04_strategy_definition_wiring` (executes `crossing_strategy` generating `sig-strategy-*`) and `test_f04_custom_evaluator_callable_injection` (custom evaluator flag confirmed called).

---

### F-05 — Stop-Loss Gap Handling & Adverse Fills
- **Status:** **FIXED**
- **Target Files:** `backtesting/contracts/config.py:39-42`, `backtesting/engine/runner.py:53-127`
- **Code Inspection:**
  1. `enforce_gap_slippage: bool = True` added to `BacktestConfig`.
  2. In `_check_exit`:
     - BUY Stop Loss:
       $$\text{exit\_price} = \min(\text{position.stop\_price}, \text{candle.open}) \quad \text{if enforce\_gap\_slippage else position.stop\_price}$$
     - SELL Stop Loss:
       $$\text{exit\_price} = \max(\text{position.stop\_price}, \text{candle.open}) \quad \text{if enforce\_gap\_slippage else position.stop\_price}$$
     - Invalidation Price & Take Profit gap-throughs are handled symmetrically.
  3. `_close_position` additionally applies spread, slippage, and exit commission to the resulting `exit_price`:
     $$\text{exit\_fill} = \text{exit\_price} \pm \text{spread} \pm \text{slippage}$$
     $$\text{total\_fees} = \text{entry\_commission} + \text{entry\_slippage} + \text{exit\_commission} + \text{exit\_slippage}$$
  4. Verified by `test_f05_gap_down_stop_loss_fills_at_open_price`:
     - Entry at \$100.0, 2% stop at \$98.0. Next candle opens at \$92.0 (`candle.low = 90.0`).
     - With `enforce_gap_slippage=True`: Fills at \$92.0 $\to$ net loss = -\$8.00.
     - With `enforce_gap_slippage=False`: Fills at \$98.0 $\to$ net loss = -\$2.00.

---

### F-06 — Volume & Participation Constraints
- **Status:** **FIXED (Single-Bar Atomic Fill Model)**
- **Target Files:** `backtesting/contracts/config.py:43-48`, `backtesting/engine/runner.py:355-364, 431-453, 626-647`
- **Code Inspection:**
  1. `max_volume_pct: float | None = Field(default=None, ge=0.0, le=1.0)` added to `BacktestConfig`.
  2. Order quantity resolved via `_resolve_quantity(requested, candle_volume, max_volume_pct)`.
  3. If `max_volume_pct` is configured:
     - `effective_qty = min(requested, candle.volume * max_volume_pct)`.
     - If `candle.volume <= 0.0` or `effective_qty <= 0.0`: Order rejected with `rejection_reason="volume_participation_limit"`.
     - If `effective_qty > 0.0`: Trade executed with `effective_qty`, and all downstream cash, fee, and PnL metrics use `effective_qty`.
  4. Verified by `test_f06_volume_participation_limit_caps_quantity_and_rejects_zero_volume`:
     - Requested 10.0 units against candle volume 50.0 with `max_volume_pct=0.10` capped trade to 5.0 units.
  5. **Documented Limitation:** Atomic order model only. The engine sizes the single order to the participation cap of that execution bar; it does not support multi-bar TWAP/VWAP order splitting.

---

### F-07 — PSX Market Safety, Timezones & Session Boundaries
- **Status:** **FIXED**
- **Target Files:** `backtesting/engine/market_session.py:1-125`, `backtesting/engine/runner.py:418, 540-586`
- **Code Inspection:**
  1. `backtesting/engine/market_session.py` implements session rules using standard library `zoneinfo` (`Asia/Karachi`) and `datetime.time`:
     - Permitted weekdays: Mon (0) through Fri (4). Weekends (Sat/Sun) rejected.
     - Session hours: 09:30:00 to 15:30:00 PKT (inclusive open, exclusive close).
     - Missing or naive timestamps fail closed (`missing_timestamp`, `naive_timestamp_rejected`).
  2. In `runner.py`:
     - If `is_psx_market(request.market_id)` and `enforce_psx_session`:
       - Out-of-session candle timestamps reject signals with `rejection_reason="psx_session_closed:<reason>"`.
       - Directional opening short sales (`signal.decision == DecisionState.SELL`) reject with `rejection_reason="psx_short_selling_prohibited"`.
  3. **Crypto Spot Isolation:** For `crypto:binance`, `is_psx_market` returns `False`. Crypto spot continues continuous 24/7/365 trading without PSX session or short-sale blocks.
  4. **TD-BT-01 Compliance:** `market_session.py` contains **zero** imports from `paper_trading`. Verified via static grep and AST inspection.
  5. Verified by `test_f07_psx_session_gate_and_short_selling_prohibition`.

---

### F-08 — Gross vs Net PnL Accounting Reconciliation
- **Status:** **FIXED**
- **Target Files:** `backtesting/engine/metrics.py:50-53`
- **Code Inspection:**
  1. Formula in `compute_backtest_summary`:
     ```python
     net_pnl = sum(trade.net_pnl for trade in closed)
     total_fees = sum(trade.fees for trade in closed)
     gross_pnl = net_pnl + total_fees
     ```
  2. For every closed trade in `_close_position`:
     $$\text{net\_pnl} = \text{gross\_pnl} - \text{total\_fees}$$
     $$\text{where } \text{total\_fees} = \text{commission} + \text{slippage}$$
  3. Reconciles exactly:
     $$\text{summary.gross\_pnl} - \text{summary.total\_fees} \equiv \text{summary.net\_pnl}$$
  4. Verified by `test_f08_gross_pnl_metric_reconciliation`.

---

## 3. Test Evidence & Collection Verification

### 3.1 Test Collection Uniqueness Analysis
To avoid double-counting overlapping tests, each directory was collected independently using `pytest --collect-only`:

| Test Module / Directory | Collected Tests | Description |
| :--- | :---: | :--- |
| `tests/backtesting/test_backtest_hardening.py` | 10 | Dedicated regression tests for findings F-01 through F-08 |
| `tests/backtesting/test_candle_feed.py` | 4 | Feed cursor, chronological order, peek boundary tests |
| `tests/backtesting/test_contracts.py` | 5 | Configuration, request validation, pricing math |
| `tests/backtesting/test_metrics.py` | 2 | Summary metrics and rejected trade exclusion |
| `tests/backtesting/test_pricing_compatibility.py` | 4 | Parity between backtest and paper fill pricing math |
| `tests/backtesting/test_reporting.py` | 8 | Report serialization, profitable/losing fixtures, summaries |
| `tests/backtesting/test_runner.py` | 4 | Determinism, candle count validation, trade field recording |
| `tests/backtesting/test_trade_lifecycle.py` | 6 | Stop loss, take profit, invalidation, risk rejection, EOD close |
| **Subtotal `tests/backtesting/`** | **43** | **Zero overlapping tests within backtesting** |
| `tests/strategy_builder/` | 24 | Strategy DSL contracts, indicators, evaluators, validation |
| `tests/integration/test_backtesting_e2e.py` | 3 | End-to-end replay, chronological safety, determinism |
| `tests/integration/test_strategy_backtesting_adapter.py` | 3 | StrategyBuilder $\to$ Backtesting V1 candidate/signal adapter |
| `tests/pmex/test_pmex_backtest.py` | 1 | PMEX historical data proxy simulation warning check |
| **Total Backtesting & Related Scope** | **74** | **Completely unique, non-overlapping tests** |

### 3.2 Test Execution Command & Output
Executed in `.venv` (Python 3.14.7):
```bash
pytest tests/backtesting tests/strategy_builder tests/integration/test_backtesting_e2e.py tests/integration/test_strategy_backtesting_adapter.py tests/pmex/test_pmex_backtest.py -v
```
**Result:** `74 passed in 6.34s` (Exit code: 0).

Independent execution of paper trading suite:
```bash
pytest tests/paper_trading -q
```
**Result:** `167 passed in 9.14s` (Exit code: 0).

---

## 4. Synthesis of Audit Findings

| Finding | Topic | Severity in F-027 | Audit Verdict | Source Verification |
| :--- | :--- | :---: | :---: | :--- |
| **F-01** | Intra-trade Drawdown | CRITICAL | **FIXED** | Continuous bar-by-bar mark-to-market equity curve verified |
| **F-02** | Fill Timing Bias | HIGH | **FIXED** | `next_bar_open` default with pending order staging verified |
| **F-03** | Cash Constraints | HIGH | **FIXED** | Pre-trade cash check rejects underfunded orders; zero mutation |
| **F-04** | Strategy Integration | HIGH | **FIXED** | `StrategyDefinition` and custom evaluator dispatch verified |
| **F-05** | Stop-Loss Gap Handling | MEDIUM | **FIXED** | Gap-down fills at `candle.open` with slippage/fees verified |
| **F-06** | Volume Limits | MEDIUM | **FIXED** | Volume participation cap and zero-volume rejection verified |
| **F-07** | PSX Session & Shorts | MEDIUM | **FIXED** | Asia/Karachi session gate & PSX short prohibition verified |
| **F-08** | Gross PnL Consistency | MEDIUM | **FIXED** | Exact reconciliation `gross_pnl = net_pnl + total_fees` verified |

---

## 5. Remaining Blockers & Limitations

1. **F-09 (Machine Learning Pipeline Scaffolding):**
   - Concrete machine learning models (LightGBM, XGBoost, Random Forest) and time-series cross-validation (`TimeSeriesSplit`) remain abstract scaffolding in `ml/models/model.py` and `ml/training/trainer.py`. ML strategy validation cannot be claimed until concrete ML pipelines are implemented.
2. **PMEX Futures Proxy Limitation:**
   - Backtesting for PMEX futures continues to rely on continuous Yahoo Finance proxies without contract multipliers, margin requirements, or rollover mechanics (`pmex/backtest.py`).
3. **Execution Model Simplifications:**
   - Order execution is simulated at the bar boundary (open or close) without modeling order book depth, queue position, or intra-bar tick trajectories.
   - Partial fills across multiple bars (TWAP/VWAP) are not supported.

---

## 6. Recommended Next Task

### **TASK-BACKTEST-006 — Multi-Symbol Portfolio Backtest Harness & Walk-Forward Cross-Validation Design**

**Objective:**  
Now that single-symbol execution realism, intra-trade drawdown, cash gating, and PSX session rules are hardened and verified:
1. Design and prototype a multi-symbol portfolio replay harness allowing simultaneous backtesting across universe baskets (e.g. KSE-100 top 10 liquid equities or top 5 Crypto Spot assets) with portfolio-level capital allocation.
2. Design concrete walk-forward cross-validation splits (`PurgedGroupTimeSeriesSplit`) to address finding **F-09** before developing machine learning prediction models.

---

## 7. Sign-off

**Verification Audit Verdict: APPROVED / COMPLETE**

The audit confirms that all eight prioritized defects (F-01 through F-08) from `TASK-PAPER-027` have been resolved in the codebase with high engineering fidelity, sound mathematical accounting, and rigorous test coverage.
