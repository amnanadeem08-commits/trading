# TASK-PAPER-027 Audit Report: Backtesting and Strategy Evaluation Audit

**Task ID:** `TASK-PAPER-027`  
**Phase:** `phase_paper`  
**Date:** 2026-10-24  
**Author:** Pair Programming Assistant (Antigravity)  
**Status:** Complete (Read-Only Audit)  
**Audit Scope:** Backtesting Engine, Strategy Evaluation, Historical Replay, ML Pipelines, and Performance Accounting  

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up

## Goal
Conduct a comprehensive, read-only architectural audit of the backtesting, strategy evaluation, and historical replay implementations in `D:\trading` to determine whether reported backtest performance can be trusted, assess execution realism and look-ahead bias, evaluate risk controls and market isolation, and identify critical blockers before advancing strategy development or automated evaluation.

## Scope
- Audit look-ahead bias, feature leakage, and timestamp ordering in `ChronologicalCandleFeed`, `StrategyEvaluator`, and `prediction_validation`.
- Audit train/test separation, cross-validation, and ML training pipelines in `ml/` and `training_pipeline/`.
- Audit execution realism, fill timing, spread/slippage calculation, and liquidity/volume assumptions in `backtesting/engine/`.
- Audit performance accounting: realized/unrealized PnL, equity curve sampling, intra-trade drawdown, and win rate/profit factor metrics in `backtesting/engine/metrics.py`.
- Audit market isolation across Crypto Spot (`USDT`), PSX (`PKR`), and PMEX proxy futures.
- Audit risk controls, position sizing, cash constraints, and risk gate pass-through behavior.
- Audit reproducibility, deterministic run IDs, and configuration capture.
- Review existing test coverage across `tests/backtesting/`, `tests/strategy_builder/`, and `tests/historical/`.

## Out of Scope
- Implementing code modifications, refactors, or new features.
- Enabling live trading or paper trading (`PAPER_TRADING_ENABLED=False`, `LIVE_TRADING_ENABLED=False`).
- Retraining models or launching long-running backtest experiments.
- Modifying historical data, test fixtures, or production configurations.
- Altering PMEX bypass status (PMEX remains unsupported for operational trading).

## Dependencies
- `BACKTEST-001` (Deterministic backtesting foundation)
- `BACKTEST-002` (Historical signal replay and trade lifecycle)
- `BACKTEST-003` (Backtest results, acceptance, and reporting)
- `STRATEGY-001` (Deterministic rule-based strategy builder foundation)
- `TASK-PAPER-026` (Isolated synthetic end-to-end verification)

## Architecture Impact
- **Trustworthiness Assessment:** Audit concludes that Backtesting V1 is mechanically deterministic and reproducible, but reported performance **cannot yet be fully trusted for capital deployment** due to three core architectural gaps:
  1. *Close-to-Close Equity Curve:* Intra-trade unrealized drawdown is invisible to `max_drawdown`.
  2. *Same-Bar Close Fill Timing Bias:* Simulated entries fill at the close of the signal-generating bar.
  3. *Unconstrained Cash & Sizing:* Backtest runner opens positions without validating available cash balance.
- **Strategy Decoupling Finding:** The strategy builder (`strategy_builder`) and backtester (`backtesting`) are decoupled; `BacktestRunner` cannot execute custom `StrategyDefinition` instances without an engine adapter hook.
- **ML Pipeline Status:** `ml/` and `training_pipeline/` are domain contract scaffolds; no machine learning models or time-series cross-validation pipelines exist in production.

## Implementation Notes
- Pure read-only audit conducted via static code analysis, AST inspection, and non-destructive execution of existing test suites.
- Zero source code, tests, configs, datasets, or historical data files were modified.

## Files Expected
- `development/02_PHASES/phase_paper/TASK-PAPER-027-BACKTEST-AUDIT-REPORT.md` (This audit report)

## Tests Required
- Non-destructive execution of existing backtest, strategy, and replay test suites (64/64 passing).

## Validation Gates
- Zero source-code, configuration, or test modifications.
- All pre-existing git modifications and untracked files preserved.
- `sync_tios_status.py` and `validate_tios.py` pass cleanly.

## Acceptance Criteria
- Prioritized findings table with severity, file references, demonstrable behavior, and remediation.
- Market-specific trustworthiness verdicts for Crypto Spot, PSX, and PMEX.
- Concrete recommendation for the next engineering task.

## Status
Complete

## Completion Notes
Audit complete; comprehensive report delivered covering all 8 focus areas. 64 existing test suites verified passing without regressions.

---

## 1. Executive Summary

The backtesting subsystem in `D:\trading` (`backtesting/`) is a clean, deterministic, and auditable replay engine. It enforces strict chronological candle processing without forward index peeking, models spread, slippage, and commissions, and produces reproducible, cryptographically hashed JSON reports.

However, **reported performance metrics cannot be trusted as an accurate reflection of real-world trading viability** due to four foundational execution and accounting gaps:

1. **Intra-Trade Drawdown Blindness:** The equity curve is only sampled when a trade **closes**. Unrealized adverse price excursions during an open trade are completely omitted from `max_drawdown`. A trade that suffers a 50% temporary drawdown before recovering to a +2% take-profit reports **0.0% drawdown**.
2. **Same-Bar Close Fill Timing Bias:** Entries are simulated at the `candle.close` of the bar on which the signal is evaluated. In reality, a signal calculated upon bar close can only be filled on the **next bar's open** (`index + 1`), introducing an unachievable execution advantage.
3. **Unchecked Cash Balance (Zero Margin Enforcement):** `BacktestRunner` never evaluates whether available cash is sufficient to open a position. If initial cash is $1,000 and the trade requires $100,000 notional, the backtest enters the trade without error, inflating returns unconstrained by capital limits.
4. **Strategy Builder Disconnect:** `BacktestRunner` is hardcoded to evaluate `RSIMACDRule()`. Custom rules and strategy definitions built via `strategy_builder` cannot be backtested through the engine without manual code changes.

---

## 2. Prioritized Findings Table

| ID | Severity | Area | File & Line Reference | Current Behavior | Risk / Impact | Recommended Next Action |
| :---: | :---: | :--- | :--- | :--- | :--- | :--- |
| **F-01** | **CRITICAL** | Performance Accounting | `backtesting/engine/runner.py:324, 358, 444`<br>`backtesting/engine/metrics.py:74-82` | `equity_curve` only appends a new balance upon position closure (`_close_position`). Intermediate bars while a position is open are never evaluated. | Reported `max_drawdown` represents **close-to-close realized drawdown only**. Severe intra-trade drawdowns are masked, producing falsely attractive Sharpe/Calmar ratios. | Implement bar-by-bar mark-to-market equity sampling in the runner loop (`equity = cash + unrealized_pnl`). |
| **F-02** | **HIGH** | Execution Realism | `backtesting/engine/runner.py:368-419` | Signals evaluated on bar $i$ are filled at `candle.close` on the exact same bar $i$. | Impossible fill timing in live trading; signals calculated on candle close cannot achieve that bar's close price without forward latency. | Add configurable fill timing: `fill_timing="next_open"` (fills at `candles[i+1].open`) vs `same_close`. |
| **F-03** | **HIGH** | Risk Controls | `backtesting/engine/runner.py:403-423` | Runner opens `candidate` position without checking if `initial_cash` or current cash can cover notional plus commissions. | Backtest can simulate $1M notional trades with $1,000 cash, producing completely distorted percentage returns and impossible capital growth. | Pre-check available cash: `if cash < notional + commission: reject/skip trade`. |
| **F-04** | **HIGH** | Strategy Integration | `backtesting/engine/runner.py:368`<br>`backtesting/engine/signal_evaluator.py:38` | `BacktestRunner` calls `evaluate_signal_at_bar()`, which hardcodes `candidate = RSIMACDRule().evaluate(frames)`. | Custom strategy definitions from `strategy_builder` cannot be backtested. The adapter in `strategy_builder/adapters/backtesting.py` is bypassed. | Parameterize `BacktestRequest` with optional `strategy_evaluator` callable or `StrategyDefinition` instance. |
| **F-05** | **MEDIUM** | Execution Realism | `backtesting/engine/runner.py:55-94` | If `candle.low <= position.stop_price`, fill price is fixed at `position.stop_price`. | Ignores gap-down openings (`candle.open < stop_price`). Backtest credits stop price even when the market gapped far below it. | If `candle.open < stop_price` (on BUY), set exit price to `candle.open` (slippage from gap). |
| **F-06** | **MEDIUM** | Liquidity & Sizing | `backtesting/engine/runner.py:412` | Always fills 100% of `default_quantity` regardless of `candle.volume`. | Unlimited liquidity assumption; huge orders fill completely on low-volume bars without price impact. | Check order quantity against a configurable max percentage of bar volume (`max_volume_pct`). |
| **F-07** | **MEDIUM** | Market Isolation | `backtesting/engine/runner.py:335-423` | `BacktestRunner` has zero session gate validation for PSX candles and permits short selling (`SELL`) unconditionally. | Weekend/off-hours PSX candles trade without error. Naked short sales on PSX cash equities execute without SLB borrow validation. | Wire `validate_market_session` and disallow opening `SELL` orders when `is_psx_market(market_id)` is true. |
| **F-08** | **MEDIUM** | Performance Accounting | `backtesting/engine/metrics.py:52` | `gross_pnl = net_pnl + sum(trade.commission for trade in closed)`. | Because `net_pnl = gross - commission - slippage`, adding back only commission leaves slippage deducted, understating true gross PnL. | Correct formula: `gross_pnl = net_pnl + total_commission + total_slippage`. |
| **F-09** | **LOW** | ML Scaffolding | `ml/models/model.py:59-74`<br>`ml/training/trainer.py:64-100` | `Trainer`, `Evaluator`, and `MLModel` are abstract contracts; concrete implementations exist only as unit-test mocks (`SampleMLModel`). | No ML models (LightGBM, XGBoost, etc.) are trained. Time-series cross-validation and feature scaling are not yet implemented. | Develop concrete tabular ML models with `TimeSeriesSplit` before claiming ML strategy validity. |
| **F-10** | **LOW** | Reproducibility | `backtesting/engine/pricing.py:1-44` | Pricing and commission logic duplicated locally instead of importing shared math from `paper_trading`. | Technical debt (TD-BT-01); if paper trading modifies slippage math, backtester could drift out of parity. | Consolidate common fill pricing math into a shared platform foundation module. |

---

## 3. Detailed Audit Findings by Dimension

### 3.1 Look-Ahead Bias & Leakage
- **Chronological Cursor (`ChronologicalCandleFeed`):**
  - Strictly orders input candles by `(sequence, timestamp)` (`candle_feed.py:15`).
  - Access to future bars via `peek(index)` raises `LookAheadError` if `index > current_index` (`candle_feed.py:59-64`).
  - `history_window()` returns only bars up to `current_index` (`candle_feed.py:52`).
- **Strategy Indicator Evaluation (`StrategyEvaluator`):**
  - Enforces `key <= previous_key` check to guarantee strictly chronological data (`evaluator.py:204-206`).
  - Calculates previous-bar indicators for crossing rules using `candles[:-1]` (`evaluator.py:220`).
- **Look-Ahead Execution Gap:**
  - In `runner.py:335-419`, candle `i` is advanced, the signal is generated on `candle.close`, and the position is opened at `candle.close` on that same candle `i`. This represents same-bar fill bias.

### 3.2 Train / Test Separation & ML Pipelines
- **Status: Pure Platform Scaffolding (Not Implemented):**
  - `ml/training/trainer.py` contains `InMemoryTrainer` coordinating abstract `MLModel.train()`.
  - `ml/features/feature_pipeline.py` contains `IdentityFeaturePipeline` (pass-through).
  - No concrete machine learning algorithms (Random Forest, LightGBM, neural nets) are implemented in production.
  - No feature standardizers (e.g. Z-score, MinMax) exist that fit on training folds and transform test folds.
  - No time-series cross-validation (PurgedGroupTimeSeriesSplit or expanding-window CV) exists.
  - Any claim of ML prediction accuracy in backtesting is currently unverified.

### 3.3 Execution Realism & Market Fills
- **Slippage & Commission Math:**
  - `spread_amt = reference_price * (spread_bps / 10_000)`
  - `slippage_amt = after_spread * (slippage_bps / 10_000)`
  - `commission = notional * (commission_bps / 10_000)`
  - Correctly penalizes BUY fills upward and SELL fills downward.
- **Liquidity Assumptions:**
  - Complete fill assumed (`fill_fraction = 1.0`).
  - Zero validation against `candle.volume`.
- **Gap Risk on Stop Loss:**
  - In `_check_exit` (`runner.py:57`), if `candle.low <= position.stop_price`, the exit price is assumed to be `position.stop_price`. If the market opened below the stop price, the gap loss is ignored.

### 3.4 Performance Accounting & Drawdown
- **Realized PnL Calculation:**
  - Correctly calculates net PnL: `gross_pnl - total_commission - total_slippage`.
- **Drawdown Calculation Defect:**
  - `BacktestRunner.run()` appends to `equity_curve` only when a trade is closed (`runner.py:358, 444`).
  - As a result, `compute_backtest_summary()` evaluates `max_drawdown` solely over closed-trade balances (`metrics.py:76-81`).
  - Intermediate mark-to-market drops while a trade is open are completely invisible.
- **Gross PnL Inconsistency:**
  - `gross_pnl` is computed as `net_pnl + commission`, leaving slippage subtracted (`metrics.py:52`). True gross PnL before all transaction friction is `net_pnl + commission + slippage`.

### 3.5 Market Isolation & PMEX Disclaimers
- **Crypto Spot (`USDT`):**
  - Fully compatible with 24/7/365 trading; spread and commission defaults match Binance Spot.
- **PSX (`PKR`):**
  - Session gating (`Mon-Fri 09:30-15:30 PKT`) is absent from `BacktestRunner`.
  - Short-selling opening orders (`SELL`) are permitted indiscriminately, which violates PSX retail spot equity rules.
- **PMEX Futures (`pmex/backtest.py`):**
  - Backtesting is explicitly labeled as a proxy simulation using continuous Yahoo Finance proxies (`_PROXY_SIMULATION_WARNING`).
  - Margin, contract multipliers, and expiration dates are omitted (`metadata_status: "Contract metadata remains unavailable"`). PMEX remains bypassed.

### 3.6 Risk Controls & Capital Constraints
- **Cash Constraints:**
  - Completely absent in `BacktestRunner`. Position entry proceeds regardless of available capital.
- **Position Sizing:**
  - Static quantity only (`config.default_quantity`). No fixed-fractional, volatility (ATR), or risk-budgeted sizing.
- **Risk Gate Pass-Through:**
  - `resolve_backtest_risk_verdict` returns `RiskVerdictStatus.APPROVED` by default for all bars unless specifically indexed in `force_reject_bar_indices`.

### 3.7 Reproducibility & Test Coverage
- **Cryptographic Reproducibility:**
  - `resolve_run_id` generates a deterministic SHA-256 digest over seed, symbol, timeframe, strategy version, bar count, and boundary timestamps (`ids.py:20-26`).
  - Identical requests produce bit-for-bit identical trade results and summary metrics.
- **Test Evidence:**
  - `pytest tests/backtesting tests/strategy_builder -v` $\to$ **57 passed in 6.50s**.
  - `pytest tests/integration/test_backtesting_e2e.py tests/integration/test_strategy_backtesting_adapter.py` $\to$ **6 passed in 2.13s**.
  - `pytest tests/pmex/test_pmex_backtest.py` $\to$ **1 passed in 3.06s**.
  - Total verified test suite: **64 passing tests**.

---

## 4. Market-Specific Trustworthiness Verdicts

| Market | Asset Class | Current Trustworthiness | Primary Rationale |
| :--- | :--- | :---: | :--- |
| **Crypto Spot** | BTC, ETH, SOL / USDT | **PARTIAL** | Chronological feed, fee math, and determinism are solid. However, reported `max_drawdown` understates intra-trade risk, and fills use same-bar close timing without cash constraints. |
| **PSX Equity** | KSE-100 / PKR | **LOW** | Backtester does not enforce PSX market session hours (`09:30-15:30 PKT`), permits unborrowed short selling, and omits cash limits. |
| **PMEX Futures** | Commodity Futures | **UNSUPPORTED / PROXY ONLY** | Contract multipliers, margin requirements, tick values, and expiration rollovers are unmodeled. Labeled as proxy simulation only. |

---

## 5. Recommended Next Engineering Task

### **TASK-BACKTEST-004 — Backtest Execution Realism & Intra-Trade Drawdown Hardening**

**Objective:** Upgrade `BacktestRunner` to produce production-grade, trustworthy evaluation metrics by:
1. **Mark-to-Market Equity Curve:** Evaluating open positions on every bar to track real intra-trade peak equity and accurate maximum drawdown.
2. **Next-Bar Open Fill Option:** Adding configurable fill timing (`next_bar_open` vs `same_bar_close`) to eliminate look-ahead fill bias.
3. **Cash & Margin Constraint Enforcement:** Blocking entry orders when cash balance is insufficient to cover notional plus commission.
4. **Strategy Builder Wiring:** Exposing a `strategy_evaluator` hook in `BacktestRequest` so `StrategyDefinition` instances from `strategy_builder` can be replayed and evaluated directly.
5. **PSX Session Gate Integration:** Enforcing market hours and blocking short selling when evaluating `equity:psx` candles.
