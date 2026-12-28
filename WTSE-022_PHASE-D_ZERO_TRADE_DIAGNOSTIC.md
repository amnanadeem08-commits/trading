# TASK-WTSE-022 — Phase D: Complete Full-Candle Zero-Trade Diagnostic Audit

**Repository:** `D:\trading`  
**Task:** TASK-WTSE-022  
**Sprint:** Sprint-019 — WTSE Historical Backtesting Simulation  
**Mode:** STRICT READ-ONLY AUDIT  
**Date:** 2026-11-14  
**Investigator:** Senior Quantitative Trading Systems Architect & Python Test Engineer  

---

## 1. Executive Summary

A comprehensive, full-candle empirical diagnostic was performed across all 2,160 1-hour candles of both `BTC/USDT` and `ETH/USDT` (4,320 candles total, 2,125 post-warmup bars per asset). The investigation traced the exact execution pipeline from dataset manifest discovery down to trade execution in `BacktestRunner`.

The zero-trade result is the consequence of **three compounding, verified mechanisms**:

1. **PRIMARY CAUSE (Confirmed Implementation Defect — Market Identifier Mismatch):**  
   The dataset manifests (`manifest.json`) in `data/research/crypto/` declare `"market_id": "crypto"`. The campaign runner passed `request.market_id = "crypto"`. However, the strategy definitions in `strategy_builder/examples.py` declare:
   - `EMA Crossover with RSI Confirmation`: `market="crypto:binance"`
   - `MACD with Volume Confirmation`: `market="crypto:binance"`
   - `Bollinger Mean Reversion`: `market="crypto:binance"`
   - `Bearish Reversal Dip-Buyer`: `market="binance_spot"`  
   In `strategy_builder/evaluation/evaluator.py:185`, an exact string check (`if market != strategy.market: raise StrategyValidationError(...)`) triggered on **every single post-warmup bar (2,125 out of 2,125 bars, 100%)**, causing `StrategyEvaluator` to fail closed to `valid=False, outcome=HOLD`. For baselines, `candidate_from_evaluation()` discarded invalid results, returning `None`. For WTSE, `WinningTraderEngine` received `HOLD`, resulting in zero directional entries.

2. **SECONDARY CAUSE (Configuration / Design Restriction — Risk Sizing vs. Exposure Ceiling):**  
   When market compatibility is isolated by running a diagnostic probe with matching market strings (`market="crypto:binance"`):
   - EMA Crossover generates **103 raw BUY matches on BTC** and **104 on ETH** (12 on BTC and 14 on ETH in BULLISH/BREAKOUT regimes).
   - MACD Confirmation generates **161 raw BUY matches on BTC** and **137 on ETH** (38 on BTC and 32 on ETH in BULLISH/BREAKOUT regimes).
   - Bearish Dip-Buyer generates **10 raw BUY matches on BTC** and **16 on ETH** (100% in BEARISH regimes).
   However, inside `WinningTraderEngine`, `WTSERiskEngine.evaluate_trade()` sizes positions using:
   $$\text{unit\_size} = \frac{\text{available\_capital} \times \text{default\_risk\_pct}}{\text{stop\_loss\_distance}} = \frac{\$100,000 \times 0.01}{\text{entry} \times 0.02}$$
   $$\text{pos\_val} = \text{unit\_size} \times \text{entry} = \$100,000 \times \frac{0.01}{0.02} = \$50,000.00 \quad (50.0\% \text{ of portfolio})$$
   `WTSERiskEngine:190` enforces `max_exposure_per_asset_pct = 0.20` (20.0%). Because 50.0% > 20.0%, **98 out of 98 directional candidates on BTC and 98 out of 98 on ETH (100%) were rejected** by the risk engine with `"Total asset exposure 50.0% exceeds limit of 20.0%"`. `StrategyRanker` flags the candidate as unapproved, forcing `WinningTraderEngine` into `DecisionState.WAIT`.

3. **TERTIARY CAUSE (Design Parameter Infeasibility — Bollinger Mean Reversion):**  
   The `bollinger_mean_reversion_strategy()` is configured with `period=5, standard_deviations=2.0`. Under Samuelson's Inequality, the sample deviation of any observation in a sample of size $N=5$ is strictly bounded by $\frac{N-1}{\sqrt{N}}\sigma = \frac{4}{\sqrt{5}}\sigma \approx 1.789\sigma < 2.0\sigma$. Consequently, the entry condition `close < bb_lower` is **mathematically impossible** to satisfy on real price data for $N=5, k=2.0$. It generates 0 raw condition matches across the entire 4,320 bars regardless of routing.

---

## 2. Complete Market Identifier Trace

| Step | Component | File & Line | Market Value Extracted / Passed | Notes |
|:---|:---|:---|:---|:---|
| **1. Dataset Manifest** | Local JSON file | [`data/research/crypto/BTC_USDT_1h/manifest.json#L4`](file:///d:/trading/data/research/crypto/BTC_USDT_1h/manifest.json#L4) | `"market_id": "crypto"` | Static provenance metadata |
| **2. Pipeline Ingestion** | `HistoricalDatasetPipeline` | [`market_data/adapters/historical_dataset_pipeline.py#L325`](file:///d:/trading/market_data/adapters/historical_dataset_pipeline.py#L325) | `ingestion.manifest.market_id == "crypto"` | Loaded into Python memory |
| **3. Request Construction** | Campaign Runner CLI | [`scripts/run_wtse_historical_campaign.py#L371`](file:///d:/trading/scripts/run_wtse_historical_campaign.py#L371) | `request.market_id = "crypto"` | Conditional fallback ignored because manifest value is truthy |
| **4. Adapter Bridge** | `WTSEBacktestAdapter` | [`winning_trader/adapters/backtesting.py#L217`](file:///d:/trading/winning_trader/adapters/backtesting.py#L217) | `market="crypto"` | Passed to `engine.analyze(...)` |
| **5. Engine Analysis** | `WinningTraderEngine` | [`winning_trader/engine/winning_trader_engine.py#L263`](file:///d:/trading/winning_trader/engine/winning_trader_engine.py#L263) | `market="crypto"` | Passed to `self.evaluator.evaluate(...)` |
| **6. Context Gate** | `StrategyEvaluator` | [`strategy_builder/evaluation/evaluator.py#L185`](file:///d:/trading/strategy_builder/evaluation/evaluator.py#L185) | `if market != strategy.market:` | **Mismatch detected:** `"crypto"` vs. `"crypto:binance"` / `"binance_spot"` |
| **7. Fail-Closed Return** | `StrategyEvaluator` | [`strategy_builder/evaluation/evaluator.py#L164-L173`](file:///d:/trading/strategy_builder/evaluation/evaluator.py#L164-L173) | `valid=False, outcome=HOLD` | `StrategyValidationError` caught; safe fallback |

---

## 3. Canonical Market Identifiers Expected by Strategies

| Strategy Name | Function in Code | Source File & Line | Expected Canonical `strategy.market` |
|:---|:---|:---|:---|
| **EMA Crossover with RSI Confirmation** | `ema_crossover_rsi_strategy()` | [`strategy_builder/examples.py#L92`](file:///d:/trading/strategy_builder/examples.py#L92) | `"crypto:binance"` |
| **MACD with Volume Confirmation** | `macd_volume_confirmation_strategy()` | [`strategy_builder/examples.py#L181`](file:///d:/trading/strategy_builder/examples.py#L181) | `"crypto:binance"` |
| **Bollinger Mean Reversion** | `bollinger_mean_reversion_strategy()` | [`strategy_builder/examples.py#L116`](file:///d:/trading/strategy_builder/examples.py#L116) | `"crypto:binance"` |
| **Bearish Reversal Dip-Buyer** | `bearish_reversal_dip_buyer_strategy(market="binance_spot")` | [`strategy_builder/examples.py#L308`](file:///d:/trading/strategy_builder/examples.py#L308) | `"binance_spot"` |

---

## 4. Full-Candle Empirical Diagnostic Counts

The following data reflects complete candle-by-candle enumeration across the 2,125 post-warmup bars of both datasets (persisted in [`data/research/campaigns/wtse_full_diagnostic_data.json`](file:///d:/trading/data/research/campaigns/wtse_full_diagnostic_data.json)).

### 4.1. Campaign Execution Counts (`market="crypto"`, as run in Phase C)

| Asset | Strategy | Attempted Evaluations | Valid Evaluations | Invalid Evaluations | Raw BUY Matches | Raw SELL Matches | Raw HOLD Matches | Candidates Generated | Confidence Rejections | Risk Rejections | Valid Signals | Accepted Entries |
|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|
| **BTC/USDT** | EMA Crossover RSI | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **BTC/USDT** | MACD Volume | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **BTC/USDT** | Bollinger Reversion | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **BTC/USDT** | Bearish Dip-Buyer | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **BTC/USDT** | **WTSE Multi-Factor** | **2,125** | **0** | **2,125** | **0** | **0** | **2,125** | **0** | **0** | **0** | **0** | **0** |
| **ETH/USDT** | EMA Crossover RSI | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **ETH/USDT** | MACD Volume | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **ETH/USDT** | Bollinger Reversion | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **ETH/USDT** | Bearish Dip-Buyer | 2,125 | 0 | 2,125 | 0 | 0 | 2,125 | 0 | 0 | 0 | 0 | 0 |
| **ETH/USDT** | **WTSE Multi-Factor** | **2,125** | **0** | **2,125** | **0** | **0** | **2,125** | **0** | **0** | **0** | **0** | **0** |

*WTSE Engine States under `market="crypto"`:*  
- `BTC/USDT`: `HOLD`: 1,447 bars (68.1%), `WAIT`: 678 bars (31.9%).  
- `ETH/USDT`: `HOLD`: 1,418 bars (66.7%), `WAIT`: 707 bars (33.3%).  

---

### 4.2. Diagnostic Probe Counts (`market=strategy.market`, Market Matched)

| Asset | Strategy | Attempted Evaluations | Valid Evaluations | Invalid Evaluations | Raw BUY Matches | Raw SELL Matches | In-Regime Eligible Matches | Directional Candidates Created | Risk Gate Rejections | Confidence Rejections | Emitted Signals | Accepted Entries |
|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|
| **BTC/USDT** | EMA Crossover RSI | 2,125 | 2,125 | 0 | 103 | 110 | 12 (BULLISH/BREAKOUT) | NOT INSTRUMENTED | NOT APPLICABLE | NOT APPLICABLE | 103 | 103 |
| **BTC/USDT** | MACD Volume | 2,125 | 2,125 | 0 | 161 | 166 | 38 (BULLISH/BREAKOUT) | NOT INSTRUMENTED | NOT APPLICABLE | NOT APPLICABLE | 161 | 161 |
| **BTC/USDT** | Bollinger Reversion | 2,125 | 2,125 | 0 | 0 | 0 | 0 (SIDEWAYS) | 0 | 0 | 0 | 0 | 0 |
| **BTC/USDT** | Bearish Dip-Buyer | 2,125 | 2,125 | 0 | 10 | 0 | 10 (BEARISH) | 10 | Checked | 0 | 10 | 10 |
| **BTC/USDT** | **WTSE Engine Probe** | **2,125** | **2,125** | **0** | **274** | **276** | **60 in-regime** | **98** | **98 (100%)** | **0** | **0** | **0** |
| **ETH/USDT** | EMA Crossover RSI | 2,125 | 2,125 | 0 | 104 | 101 | 14 (BULLISH/BREAKOUT) | NOT INSTRUMENTED | NOT APPLICABLE | NOT APPLICABLE | 104 | 104 |
| **ETH/USDT** | MACD Volume | 2,125 | 2,125 | 0 | 137 | 142 | 32 (BULLISH/BREAKOUT) | NOT INSTRUMENTED | NOT APPLICABLE | NOT APPLICABLE | 137 | 137 |
| **ETH/USDT** | Bollinger Reversion | 2,125 | 2,125 | 0 | 0 | 0 | 0 (SIDEWAYS) | 0 | 0 | 0 | 0 | 0 |
| **ETH/USDT** | Bearish Dip-Buyer | 2,125 | 2,125 | 0 | 16 | 0 | 16 (BEARISH) | 16 | Checked | 0 | 16 | 16 |
| **ETH/USDT** | **WTSE Engine Probe** | **2,125** | **2,125** | **0** | **257** | **243** | **62 in-regime** | **98** | **98 (100%)** | **0** | **0** | **0** |

*WTSE Engine Probe Notes:*  
- Directional candidates created: 98 on BTC, 98 on ETH.  
- Risk rejections: 98 out of 98 (100.0%) rejected by `WTSERiskEngine` with rejection reason: `"Total asset exposure 50.0% exceeds limit of 20.0%"`.  
- Confidence rejections: 0 (candidates never passed risk gate, so confidence ranking was not the blocking factor).  
- Single-factor baselines (EMA & MACD) run without WTSE's `WTSERiskEngine`, so when evaluated with matching market string, they directly emit signals and accept entries in `BacktestRunner`.

---

## 5. Root-Cause Classification

1. **Market Identifier Discrepancy:** **Confirmed Implementation Defect**.  
   The campaign runner failed to translate/normalize manifest-level asset-class taxonomy (`"crypto"`) into the exchange-specific contract market (`"crypto:binance"` / `"binance_spot"`) expected by `StrategyEvaluator`.
2. **Risk Engine Exposure Ceiling Conflict:** **Configuration / Design Restriction**.  
   Fixed-fraction unit sizing based on volatility/stop-loss distance ($1.0\%$ risk / $2.0\%$ stop $= 50\%$ position) directly clashes with a strict $20\%$ portfolio concentration ceiling, rejecting valid trades rather than clipping position size.
3. **Bollinger Band Period Bounding:** **Design Parameter Infeasibility**.  
   A period of 5 bars cannot mathematically deviate by 2.0 sample standard deviations from the mean (Samuelson's Inequality limit $= 1.789\sigma$).

---

## 6. Recommendations (Pending Separate Operator Authorization)

1. **Campaign Runner Market Normalization:**  
   In `scripts/run_wtse_historical_campaign.py:371`, map manifest market `"crypto"` $\rightarrow$ `"crypto:binance"`.
2. **Unified Strategy Market Registration:**  
   Standardize `bearish_reversal_dip_buyer_strategy` in `winning_trader/adapters/backtesting.py` to use `market="crypto:binance"`.
3. **Risk Engine Position Size Clipping:**  
   In `winning_trader/risk/wtse_risk_engine.py:180-194`, clamp position size to `max_exposure_per_asset_pct` rather than rejecting the trade when sizing exceeds exposure limits:
   ```python
   max_val = eff_portfolio_value * self.max_exposure_per_asset_pct
   if pos_val > max_val:
       pos_val = max_val
       unit_size = pos_val / entry_price
   ```
4. **Bollinger Parameter Alignment:**  
   In `strategy_builder/examples.py:147`, update `bollinger_mean_reversion_strategy()` from test parameters (`period=5`) to canonical parameters (`period=20, standard_deviations=2.0`).

---

**Safety Invariants Verified:**  
`LIVE_TRADING_ENABLED=False` | `paper_trading_enabled=False` | `signal_only=True`.  
Audit complete. No code or configuration modified. Awaiting operator authorization.
