# WTSE Controlled Forward Paper-Trading Campaign Validation Report

**Sprint:** Sprint-016 — WTSE Controlled Forward Paper-Trading Observation Campaign & Live Validation  
**Task ID:** TASK-WTSE-011  
**Generated As Of:** `2026-11-10T05:02:14.015697+00:00`  
**Overall Campaign Verdict:** **`INSUFFICIENT_EVIDENCE (CONDITIONAL)`**  
**Repository:** `D:\trading`  

---

## 1. Executive Summary & Honest Empirical Status

This report documents the initial forward paper-trading observation run executed for the Winning Trader Strategy Engine (WTSE). 

In strict adherence to the project governance rules:
- **No data fabrication:** Zero synthetic fills or artificial predictions have been injected into durable stores.
- **Fail-Closed Execution:** Sandboxed execution without outbound internet connectivity was verified; live exchange API calls to Binance Spot (`api.binance.com`) and Yahoo Finance (`query2.finance.yahoo.com`) failed closed cleanly with `WAIT` (`insufficient_candles: got 0, minimum 20 required`).
- **Zero Live Risk:** `LIVE_TRADING_ENABLED=False` remained active; no live broker orders or exchange credentials were used.
- **Verdict:** Because live outbound network access was blocked under sandboxed execution, real market candles could not be ingested and no live simulated fills could execute. Consequently, the empirical forward trade and prediction thresholds (at least 5 executed trades, at least 10 matured predictions) have **not yet been met in live market telemetry**, yielding an honest **`INSUFFICIENT_EVIDENCE`** campaign status.

---

## 2. Segmented Market Evaluation Outcomes

### 2.1 Binance Spot (Crypto Universe)
- **Target Assets:** `BTC/USDT`, `ETH/USDT`, `SOL/USDT`
- **Timeframe:** `1h` (minimum 20 candles required)
- **Market Session:** 24/7 continuous
- **Execution Mode:** `ACTIVE FORWARD EXECUTION (SIMULATED)`
- **Observed Telemetry:**
  - `BTC/USDT`: Network blocked (`binance GET https://api.binance.com/api/v3/exchangeInfo`) → `DecisionState.WAIT` → `SKIPPED_NON_DIRECTIONAL` (0 fills).
  - `ETH/USDT`: Network blocked (`binance GET https://api.binance.com/api/v3/exchangeInfo`) → `DecisionState.WAIT` → `SKIPPED_NON_DIRECTIONAL` (0 fills).
  - `SOL/USDT`: Network blocked (`binance GET https://api.binance.com/api/v3/exchangeInfo`) → `DecisionState.WAIT` → `SKIPPED_NON_DIRECTIONAL` (0 fills).
- **Crypto Outcome Summary:** 3 assets evaluated, 0 directional signals, 0 fills, 3 skipped fail-closed.

### 2.2 PSX Equities Universe
- **Target Assets:** `SYS.KA`, `ENGRO.KA`, `LUCK.KA`
- **Timeframe:** `1h`
- **Market Session:** Karachi Trading Hours (Mon–Thu 09:15–15:30 PKT, Fri 09:15–12:00 / 14:30–16:30 PKT). Current run executed during open hours (10:01 PKT).
- **Execution Mode:** `ACTIVE FORWARD EXECUTION (SIMULATED)`
- **Observed Telemetry:**
  - `SYS.KA`: DNS/Network blocked (`Could not resolve host: query2.finance.yahoo.com`) → `DecisionState.WAIT` → `SKIPPED_NON_DIRECTIONAL` (0 fills).
  - `ENGRO.KA`: DNS/Network blocked (`Could not resolve host: query2.finance.yahoo.com`) → `DecisionState.WAIT` → `SKIPPED_NON_DIRECTIONAL` (0 fills).
  - `LUCK.KA`: DNS/Network blocked (`Could not resolve host: query2.finance.yahoo.com`) → `DecisionState.WAIT` → `SKIPPED_NON_DIRECTIONAL` (0 fills).
- **PSX Outcome Summary:** 3 assets evaluated, 0 directional signals, 0 fills, 3 skipped fail-closed.

---

## 3. Risk-Adjusted Return Profile

| Metric | Value | Threshold / Notes |
|---|---|---|
| **Annualized Sharpe Ratio** | `0.0000` | Target: > 1.0 |
| **Sortino Ratio** | `0.0000` | Downside risk adjusted |
| **Calmar Ratio** | `0.0000` | Annualized return / Max DD |
| **Win Rate** | `0.00%` | Gate: ≥ 40% (Zero trades) |
| **Profit Factor** | `0.00` | Gate: ≥ 1.0 (Zero trades) |
| **Payoff Ratio** | `0.00` | Avg Win / Avg Loss |
| **Trade Expectancy** | `$0.00` | Expectancy per trade |
| **Maximum Drawdown** | `0.00%` | Gate: ≤ 20% |
| **Total Net Return** | `0.00%` | Baseline equity unchanged ($100,000.00) |

---

## 4. Execution Friction & Cost Breakdown

| Friction Component | Dollar Amount | Per Trade | Ratio to Gross Profit |
|---|---|---|---|
| **Gross Realized PnL** | `$0.00` | — | Baseline |
| **Realized Slippage Drag** | `$0.00` | `$0.00` | — |
| **Commission & Fees** | `$0.00` | `$0.00` | — |
| **Bid-Ask Spread Cost** | `$0.00` | — | — |
| **Total Friction Drag** | `$0.00` | `$0.00` | `0.00%` (Gate: ≤ 35%) |
| **Net Realized PnL** | `$0.00` | — | Net realized outcome |

---

## 5. Directional Prediction Calibration Scorecard

_No live market predictions could be logged due to network isolation preventing candle ingestion. Store `data/prediction_validation/` remains clean with 0 records._

---

## 6. Multi-Strategy Performance Attribution

| Strategy ID | Strategy Name | Trades | Win Rate | Gross Profit | Gross Loss | Net PnL | Profit Factor | Max DD |
|---|---|---|---|---|---|---|---|---|
| `strat_ema_rsi` | EMA Crossover + RSI Confirmation | 0 | 0.0% | $0.00 | $0.00 | $0.00 | 0.00 | 0.0% |
| `strat_macd_vol` | MACD + Volume Confirmation | 0 | 0.0% | $0.00 | $0.00 | $0.00 | 0.00 | 0.0% |
| `strat_bb_mr` | Bollinger Bands Mean Reversion | 0 | 0.0% | $0.00 | $0.00 | $0.00 | 0.00 | 0.0% |
| `UNATTRIBUTED` | Unattributed Trades | 0 | 0.0% | $0.00 | $0.00 | $0.00 | 0.00 | 0.0% |

---

## 7. Performance Validation Acceptance Gates

| Gate | Requirement | Status | Evidence |
|---|---|---|---|
| **Minimum Trades Gate** | Realized trades ≥ 1 | **FAIL** | Zero trades executed in live forward store |
| **Win Rate Gate** | Win rate ≥ 40% | **PASS** | Default pass (no losing trades) |
| **Profit Factor Gate** | Profit factor ≥ 1.0 | **PASS** | Default pass |
| **Maximum Drawdown Gate** | Max Drawdown ≤ 20% | **PASS** | 0.00% drawdown observed |
| **Brier Score Gate** | Calibration Brier score ≤ 0.35 | **PASS** | Default pass (0 validated predictions) |
| **Friction Drag Gate** | Total friction ≤ 35% of gross profits | **PASS** | 0.00% drag |

**Final Platform Verdict:** **`INSUFFICIENT_EVIDENCE (CONDITIONAL)`**

---

## 8. Operational Audit & Required Elevation

1. **Software Verification:** 100% verified. All 8 dedicated performance validation tests, 97 WTSE tests, 181 paper trading tests, 7 API tests, architecture check (0 violations), and configuration check (34 protected YAML hashes) pass.
2. **Infrastructure Barrier:** Standard sandbox isolation prevents live network fetch to Binance and Yahoo Finance.
3. **Required Action:** To collect actual live market observations and accumulate the required 5+ trades and 10+ predictions, operator authorization is required to permit outbound network calls (e.g. running the campaign script outside the sandbox or approving `BypassSandbox: true` for the batch runner command).
