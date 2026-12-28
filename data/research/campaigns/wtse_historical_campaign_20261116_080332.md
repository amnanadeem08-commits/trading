# WTSE Historical Backtesting Campaign — Executive Tearsheet

**Campaign Identifier:** `wtse-camp-da0ec425f5`  
**Executed At:** `2026-11-16T08:01:50.384635+00:00`  
**Safety Mode:** `LIVE_TRADING_ENABLED=False` (Spot-Only / Long-Only / Simulation)  
**Dataset Provenance Status:** `PASSED (SHA-256 Verified)`  
**Dip-Buyer Regime Invariance:** `VERIFIED (100% BEARISH Exclusivity)`  

---

## 1. Global Multi-Asset Portfolio Summary

| Metric | Result | Benchmark / Scope |
|:---|:---|:---|
| **Datasets Analyzed** | **2 assets** | BTC/USDT, ETH/USDT |
| **Total Candles Replayed** | **4,320 bars** | 90-day 1h hourly resolution |
| **Aggregated Initial Capital** | **$200,000.00** | Fixed per-asset baseline allocation |
| **Aggregated Ending Equity** | **$197,341.02** | Return: `-1.33%` |
| **Gross Realized P&L** | **$2,656.10** | Pre-friction portfolio gains |
| **Total Transaction Costs** | **$5,315.08** | Spread (5 bps), Slippage (5 bps), Commission (10 bps) |
| **Aggregated Net Realized P&L** | **$-2,658.98** | Post-friction net portfolio outcome |
| **Total Closed Trades** | **89** | 39 Wins / 50 Losses |
| **Portfolio Win Rate** | **43.82%** | Multi-factor risk-gated execution |
| **Portfolio Profit Factor** | **0.71** | Aggregate Gross Win / Gross Loss |
| **Max Asset Drawdown** | **305371.66%** | Peak-to-trough equity decline |

---

## 2. Dataset Provenance & Integrity Audit

| Asset | Dataset ID | Timeframe | Candles | SHA-256 Fingerprint | Verification |
|:---|:---|:---|:---|:---|:---|
| `BTC/USDT` | `crypto:BTC/USDT:1h` | `1h` | 2,160 | `d37766994c8fb637...` | `VERIFIED` |
| `ETH/USDT` | `crypto:ETH/USDT:1h` | `1h` | 2,160 | `6a8e899dbbee97f9...` | `VERIFIED` |

---

## 3. Market Regime Occupancy & Partitioned Performance

| Asset | Regime | Bar Count | Occupancy% | Trades | Win Rate% | Gross P&L | Fees | Net P&L | Profit Factor | Expectancy | Avg Hold | Strategies Active |
|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|
| `BTC/USDT` | **BEARISH** | 334 | 15.8% | 2 | 0.0% | $-377.74 | $235.39 | $-456.20 | 0.00 | $-228.10 | 3.5 bars | Bearish Reversal Dip-Buyer |
| `BTC/USDT` | **BREAKOUT** | 119 | 5.6% | 9 | 55.6% | $360.05 | $1,066.00 | $4.72 | 1.01 | $0.52 | 4.3 bars | MACD with Volume Confirmation |
| `BTC/USDT` | **BULLISH** | 354 | 16.7% | 26 | 38.5% | $-727.48 | $3,086.66 | $-1,756.37 | 0.33 | $-67.55 | 4.8 bars | EMA Crossover with RSI Confirmation, MACD with Volume Confirmation |
| `BTC/USDT` | **HIGH_VOLATILITY** | 0 | 0.0% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `BTC/USDT` | **SIDEWAYS** | 635 | 29.9% | 2 | 50.0% | $36.19 | $236.19 | $-42.54 | 0.49 | $-21.27 | 16.5 bars | Bollinger Mean Reversion |
| `BTC/USDT` | **UNCERTAIN** | 678 | 32.0% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **BEARISH** | 297 | 14.1% | 9 | 77.8% | $1,498.28 | $1,083.94 | $1,136.96 | 2.70 | $126.33 | 10.6 bars | Bearish Reversal Dip-Buyer |
| `ETH/USDT` | **BREAKOUT** | 109 | 5.2% | 14 | 42.9% | $635.97 | $1,682.84 | $75.03 | 1.04 | $5.36 | 3.6 bars | MACD with Volume Confirmation |
| `ETH/USDT` | **BULLISH** | 348 | 16.5% | 26 | 38.5% | $-336.83 | $3,119.64 | $-1,376.72 | 0.50 | $-52.95 | 3.7 bars | EMA Crossover with RSI Confirmation, MACD with Volume Confirmation |
| `ETH/USDT` | **HIGH_VOLATILITY** | 0 | 0.0% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **SIDEWAYS** | 656 | 31.1% | 1 | 0.0% | $-204.03 | $119.51 | $-243.87 | 0.00 | $-243.87 | 2.0 bars | Bollinger Mean Reversion |
| `ETH/USDT` | **UNCERTAIN** | 703 | 33.3% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |

---

## 4. Strategy Attribution & Regime Invariance Audit

| Asset | Strategy Identifier | Trades | Active Regimes | Net P&L | Win Rate% | Exclusivity Check |
|:---|:---|:---|:---|:---|:---|:---|
| `BTC/USDT` | `MACD with Volume Confirmation` | 28 | BREAKOUT, BULLISH | $0.00 | 0.0% | `COMPLIANT` |
| `BTC/USDT` | `EMA Crossover with RSI Confirmation` | 7 | BULLISH | $0.00 | 0.0% | `COMPLIANT` |
| `BTC/USDT` | `Bearish Reversal Dip-Buyer` | 2 | BEARISH | $0.00 | 0.0% | `COMPLIANT` |
| `BTC/USDT` | `Bollinger Mean Reversion` | 2 | SIDEWAYS | $0.00 | 0.0% | `COMPLIANT` |
| `ETH/USDT` | `MACD with Volume Confirmation` | 31 | BREAKOUT, BULLISH | $0.00 | 0.0% | `COMPLIANT` |
| `ETH/USDT` | `Bearish Reversal Dip-Buyer` | 9 | BEARISH | $0.00 | 0.0% | `COMPLIANT` |
| `ETH/USDT` | `EMA Crossover with RSI Confirmation` | 9 | BULLISH | $0.00 | 0.0% | `COMPLIANT` |
| `ETH/USDT` | `Bollinger Mean Reversion` | 1 | SIDEWAYS | $0.00 | 0.0% | `COMPLIANT` |

---

## 5. Comparative Benchmark Analytics

| Asset | Strategy / Benchmark Profile | Trades | Win Rate% | Net P&L | Max Drawdown% | Profit Factor |
|:---|:---|:---|:---|:---|:---|:---|
| `BTC/USDT` | **WinningTraderEngine (Multi-Factor)** | 39 | 41.0% | $-2,250.39 | 305371.66% | 0.41 |
| `BTC/USDT` | **Buy and Hold Benchmark** | 1 | 100.0% | $24,504.95 | 7.98% | N/A |
| `BTC/USDT` | **EMA Crossover with RSI Confirmation** | 64 | 28.1% | $-21,758.98 | 2345857.00% | 0.19 |
| `BTC/USDT` | **MACD with Volume Confirmation** | 25 | 28.0% | $-15,504.61 | 2161896.86% | 0.51 |
| `ETH/USDT` | **WinningTraderEngine (Multi-Factor)** | 50 | 46.0% | $-408.59 | 185808.24% | 0.92 |
| `ETH/USDT` | **Buy and Hold Benchmark** | 1 | 100.0% | $25,032.66 | 16.02% | N/A |
| `ETH/USDT` | **EMA Crossover with RSI Confirmation** | 107 | 39.2% | $-967.46 | 101708.00% | 0.29 |
| `ETH/USDT` | **MACD with Volume Confirmation** | 85 | 27.1% | $-930.23 | 154273.74% | 0.58 |

---

## 6. Safety & Governance Audit Trail

- **Platform Engine:** `WinningTraderEngine` with canonical Sprint-018 matrix.
- **Trading Mode:** Spot-only, long-only (`direction=BUY`), zero short selling, zero leverage.
- **Look-Ahead Guard:** `ChronologicalCandleFeed` monotonic prefix enforcement.
- **Conservative Intra-Bar Touch:** Stop-loss strictly takes precedence over take-profit on simultaneous breach.
- **Offline Execution:** Pure local historical file replay; zero remote HTTP or broker API calls.
