# WTSE Historical Backtesting Campaign — Executive Tearsheet

**Campaign Identifier:** `wtse-camp-ef0e201543`  
**Executed At:** `2026-11-14T04:33:07.491642+00:00`  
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
| **Aggregated Ending Equity** | **$200,000.00** | Return: `+0.00%` |
| **Gross Realized P&L** | **$0.00** | Pre-friction portfolio gains |
| **Total Transaction Costs** | **$0.00** | Spread (5 bps), Slippage (5 bps), Commission (10 bps) |
| **Aggregated Net Realized P&L** | **$0.00** | Post-friction net portfolio outcome |
| **Total Closed Trades** | **0** | 0 Wins / 0 Losses |
| **Portfolio Win Rate** | **0.00%** | Multi-factor risk-gated execution |
| **Portfolio Profit Factor** | **N/A** | Aggregate Gross Win / Gross Loss |
| **Max Asset Drawdown** | **0.00%** | Peak-to-trough equity decline |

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
| `BTC/USDT` | **BEARISH** | 335 | 15.8% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `BTC/USDT` | **BREAKOUT** | 122 | 5.7% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `BTC/USDT` | **BULLISH** | 355 | 16.7% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `BTC/USDT` | **HIGH_VOLATILITY** | 0 | 0.0% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `BTC/USDT` | **SIDEWAYS** | 635 | 29.9% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `BTC/USDT` | **UNCERTAIN** | 679 | 31.9% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **BEARISH** | 299 | 14.1% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **BREAKOUT** | 112 | 5.3% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **BULLISH** | 349 | 16.4% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **HIGH_VOLATILITY** | 0 | 0.0% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **SIDEWAYS** | 658 | 30.9% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |
| `ETH/USDT` | **UNCERTAIN** | 708 | 33.3% | 0 | 0.0% | $0.00 | $0.00 | $0.00 | N/A | $0.00 | 0.0 bars | None |

---

## 4. Strategy Attribution & Regime Invariance Audit

| Asset | Strategy Identifier | Trades | Active Regimes | Net P&L | Win Rate% | Exclusivity Check |
|:---|:---|:---|:---|:---|:---|:---|
| `BTC/USDT` | *No signals emitted (capital protected)* | 0 | None | $0.00 | 0.0% | `COMPLIANT` |
| `ETH/USDT` | *No signals emitted (capital protected)* | 0 | None | $0.00 | 0.0% | `COMPLIANT` |

---

## 5. Comparative Benchmark Analytics

| Asset | Strategy / Benchmark Profile | Trades | Win Rate% | Net P&L | Max Drawdown% | Profit Factor |
|:---|:---|:---|:---|:---|:---|:---|
| `BTC/USDT` | **WinningTraderEngine (Multi-Factor)** | 0 | 0.0% | $0.00 | 0.00% | N/A |
| `BTC/USDT` | **Buy and Hold Benchmark** | 1 | 100.0% | $24,504.95 | 7.98% | N/A |
| `BTC/USDT` | **EMA Crossover with RSI Confirmation** | 0 | 0.0% | $0.00 | 0.00% | N/A |
| `BTC/USDT` | **MACD with Volume Confirmation** | 0 | 0.0% | $0.00 | 0.00% | N/A |
| `ETH/USDT` | **WinningTraderEngine (Multi-Factor)** | 0 | 0.0% | $0.00 | 0.00% | N/A |
| `ETH/USDT` | **Buy and Hold Benchmark** | 1 | 100.0% | $25,032.66 | 16.02% | N/A |
| `ETH/USDT` | **EMA Crossover with RSI Confirmation** | 0 | 0.0% | $0.00 | 0.00% | N/A |
| `ETH/USDT` | **MACD with Volume Confirmation** | 0 | 0.0% | $0.00 | 0.00% | N/A |

---

## 6. Safety & Governance Audit Trail

- **Platform Engine:** `WinningTraderEngine` with canonical Sprint-018 matrix.
- **Trading Mode:** Spot-only, long-only (`direction=BUY`), zero short selling, zero leverage.
- **Look-Ahead Guard:** `ChronologicalCandleFeed` monotonic prefix enforcement.
- **Conservative Intra-Bar Touch:** Stop-loss strictly takes precedence over take-profit on simultaneous breach.
- **Offline Execution:** Pure local historical file replay; zero remote HTTP or broker API calls.
