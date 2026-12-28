# KHALDUN TRADE AI — 15-MINUTE CLIENT DEMO WALKTHROUGH

**Document:** `development/02_PHASES/CLIENT_DEMO_WALKTHROUGH.md`  
**Date:** 2026-11-07  
**Platform:** Khaldun Trade AI Quantitative Analytics & Intelligence Platform  
**Target Duration:** 15 Minutes (+ 5 Minutes Q&A)  
**Presenter Persona:** Senior Quantitative Solutions Architect / Product Lead  
**Audience:** Institutional Desk Leads, Fund Managers, Family Offices, Technical Partners  

---

## 1. Demo Schedule & Minute-by-Minute Breakdown

| Time Window | Section | Primary Visual / Screen | Core Value Message |
| :--- | :--- | :--- | :--- |
| **00:00 – 02:00** | **1. Platform Architecture & Safety** | Title Slide / Streamlit Header | Advisory analytics; deterministic models; zero black-box risks |
| **02:00 – 05:00** | **2. Market Screener Workspace** | Streamlit: Market Screener | Multi-asset scanning (Crypto, PSX); RSI/MACD/ATR; proxy transparency |
| **05:00 – 08:00** | **3. Strategy Backtesting Engine** | Streamlit: Strategy Backtester | Deterministic simulation on real BTC 1h data; true equity curves |
| **08:00 – 10:00** | **4. Portfolio Analytics** | Streamlit: Portfolio | Binance Spot read-only valuation; zero-write security; clean diagnostics |
| **10:00 – 12:00** | **5. Volatility & Risk Intelligence** | Streamlit: Volatility & Risk | HAR-RV volatility forecasting; market regimes; EVT tail-risk gating |
| **12:00 – 13:30** | **6. Trade Journal & Audit** | Streamlit: Trade Journal | Immutable ledger parsing; corrupt-line recovery; trade auditability |
| **13:30 – 15:00** | **7. Developer REST API & Security**| FastAPI Swagger (`/docs`) | OpenAPI standard; constant-time HMAC auth; fail-closed architecture |
| **15:00 – 20:00** | **8. Client Q&A & Technical Discussion**| Live Q&A / Architecture Doc | Transparent boundaries; single-tenant B2B pilot scope |

---

## 2. Minute-by-Minute Presentation Script & Actions

### Section 1: Platform Overview & Safety Architecture (00:00 – 02:00)
- **Visual:** Open browser to `http://localhost:8501`. Display the Streamlit platform header and navigation sidebar.
- **Presenter Script:**
  > "Welcome, everyone. Today I'm pleased to demonstrate **Khaldun Trade AI**, an institutional-grade quantitative market analytics and risk intelligence platform.
  >
  > Before we dive into the analytical modules, let me clarify our core design philosophy: Khaldun Trade is **not** an opaque, black-box automated trading bot promising guaranteed profits. 
  > 
  > It is built on three strict architectural pillars:
  > 1. **Pure Advisory Analytics:** Our platform is hard-locked in read-only advisory mode (`LIVE_TRADING_ENABLED=False`). It evaluates empirical market evidence and leaves capital allocation decisions with the professional portfolio manager.
  > 2. **Deterministic Mathematical Engines:** Every indicator, backtest, and risk score is computed using auditable, reproducible statistical methods—no simulated fabrications or phantom metrics.
  > 3. **Defense-in-Depth Security:** The platform operates with strict boundary enforcement, constant-time API authentication, and zero broker write capabilities."

---

### Section 2: Market Screener Workspace (02:00 – 05:00)
- **Visual:** Select **"Market Screener"** from the navigation sidebar.
- **Presenter Actions:**
  1. Show the multi-market universe selector: **Crypto Spot**, **PSX Equities**, and **PMEX Commodities**.
  2. Point out the technical indicator columns: `Price`, `Signal` (Buy / Sell / Neutral), `Confidence`, `RSI(14)`, `MACD Histogram`, and `ATR(14)`.
  3. Highlight the **PMEX proxy indicator**:
     > "Notice how our PMEX commodity indicators (such as Gold and Crude) feature an explicit `[Proxy: GC=F]` badge. We believe in total data provenance: rather than claiming fictitious direct exchange order books, we transparently disclose where international proxy feeds are utilized."
  4. Point to the **"Run Market Scan"** button in the sidebar:
     > "With a single click, the platform queries active Binance Spot and PSX feeds, normalizes the OHLCV bars, evaluates statistical thresholds, and records a structured audit workbook."

---

### Section 3: Strategy Backtesting Engine (05:00 – 08:00)
- **Visual:** Navigate to **"Strategy Backtester"** in the sidebar.
- **Presenter Actions:**
  1. Select **`BTC/USDT (Crypto Spot 1h)`** from the *Target Instrument* dropdown.
  2. Select **`RSI + MACD Momentum`** from the *Strategy* dropdown.
  3. Leave default capital parameters: `Initial Cash: $100,000`, `Order Quantity: 0.1 BTC`, `Stop Loss: 2.0%`, `Take Profit: 4.0%`.
  4. Click the blue **"Run Backtest Simulation"** button.
  5. The simulation executes in under 2 seconds. Display the verified metric cards:
     - **Net PnL ($ and %)**
     - **Win Rate (%)**
     - **Maximum Drawdown (%)**
     - **Profit Factor**
     - **Total Trades & Commission/Slippage Deductions**
  6. Scroll down to show the **Interactive Equity Curve chart** and the **Trade-by-Trade Execution Log**.
  7. **Demonstrate Honesty & Error Handling (Crucial Step):**
     > "Now watch what happens if I select an instrument where off-market historical tick data has not yet been ingested—such as `SYS (PSX Equities)`."
     Select `SYS (PSX Equities)` and click Run Backtest.
     Point to the clean, non-fatal warning card:
     `"Missing Historical Dataset: Historical candle dataset for 'SYS' was not found at 'data/research/psx/SYS'..."`
     > "Notice that the platform does not crash, fabricate random data, or display generic placeholder numbers. It explicitly validates data prerequisites and informs the trader."

---

### Section 4: Portfolio Analytics (08:00 – 10:00)
- **Visual:** Select **"Portfolio"** from the sidebar.
- **Presenter Actions:**
  1. If running in zero-credential demo mode, display the clean status banner:
     > "Here is our Binance Spot Portfolio synchronization module. Right now, running without live exchange credentials, notice how the platform displays a clean `NOT_CONFIGURED` status card rather than crashing or throwing unhandled exceptions.
     >
     > When configured with a client's read-only Binance API key, the connector uses CCXT to securely fetch wallet balances, values holdings against live USDT spot prices, calculates liquid cash reserves, and profiles asset concentration.
     >
     > Crucially, our connector code contains **zero order entry, margin borrowing, or withdrawal methods**. It is physically impossible for the software to execute an unauthorized transaction on the user's exchange account."

---

### Section 5: Volatility & Risk Intelligence (10:00 – 12:00)
- **Visual:** Select **"Volatility & Risk Intelligence"** from the sidebar.
- **Presenter Actions:**
  1. Showcase the three institutional risk research panels:
     - **HAR-RV Volatility Forecasting:** Heterogeneous Autoregressive Realized Volatility model analyzing daily, weekly, and monthly volatility persistence.
     - **Market Regime Classification:** High Volatility, Low Volatility, Trending Bull, and Sideways regime probabilities.
     - **Extreme Value Theory (EVT) Risk Gating:** Parametric tail-risk estimation modeling drawdown distributions beyond normal Gaussian assumptions.
  2. Explain the value proposition:
     > "Most retail platforms rely solely on basic 14-day RSI. Khaldun Trade incorporates institutional econometrics. Our EVT tail-risk gating acts as a circuit breaker, signaling when market conditions enter extreme fat-tailed risk regimes where standard algorithmic assumptions break down."

---

### Section 6: Trade Journal & Auditability (12:00 – 13:30)
- **Visual:** Select **"Trade Journal"** from the sidebar.
- **Presenter Actions:**
  1. Display the Journal storage location selector (`data/paper_trading/crypto`, `data/paper_trading/psx`).
  2. Point out the summary cards: `Total Trades`, `Active Positions`, `Realized PnL`, and `Virtual Cash`.
  3. Explain the non-mutating reader architecture:
     > "Our trade journal operates under strict read-only guarantees. It parses historical JSONL ledgers without writing or mutating historical lines. 
     >
     > If an unexpected disk corruption occurs, our file store integrity scanner isolates and skips corrupted lines, reporting them in a dedicated diagnostic drawer while preserving full visualization of all valid records."

---

### Section 7: Developer REST API & Security Hardening (13:30 – 15:00)
- **Visual:** Open a new tab to `http://localhost:8000/docs`.
- **Presenter Actions:**
  1. Display the interactive FastAPI Swagger UI.
  2. Expand `GET /api/healthz`. Click **"Try it out"** -> **"Execute"**.
     Show the response:
     ```json
     {
       "status": "ok",
       "version": "1.0.0",
       "signal_only": true,
       "live_trading_enabled": false
     }
     ```
  3. Expand `GET /api/binance/portfolio`. Click **"Try it out"** -> **"Execute"** *without* an API key.
     Show the instant `401 Unauthorized` response with `WWW-Authenticate: ApiKey`.
  4. Click the green **Authorize** button at top right. Enter `demo-khaldun-secret-key-2026`.
  5. Re-execute `GET /api/binance/portfolio` -> Show `200 OK` response with portfolio diagnostics.
  6. Conclude the API segment:
     > "Notice two things: first, authentication is constant-time via HMAC to eliminate side-channel timing attacks and fails closed. Second, review the route list: there is not a single `/order`, `/execute`, or `/withdraw` endpoint registered. The attack surface for financial loss is zero."

---

## 3. Handling Client Questions & Objections (15:00 – 20:00)

### Q1: "Can this system execute trades directly on our Binance or broker account?"
- **Answer:**  
  *"No, and that is an intentional safety architecture. The platform is strictly advisory. We provide quantitative signals, regime classification, and portfolio tracking. Capital allocation decisions remain under human control. This eliminates regulatory broker-dealer liabilities, fat-finger errors, and API key exposure risks."*

### Q2: "Can we onboard 50 different clients to this single API deployment right now?"
- **Answer:**  
  *"Our current v1.0.0 architecture is designed for **single-tenant B2B deployments**—such as a dedicated instance for your fund or trading desk. In this model, you have full dedicated resources and isolated exchange credentials. Our upcoming roadmap milestone will introduce multi-tenant database authentication and encrypted customer credential vaults for public SaaS."*

### Q3: "Is the PSX and commodity data real-time directly from the exchanges?"
- **Answer:**  
  *"Our Binance Spot data connects directly to Binance exchange APIs. For PSX equities and commodities, our demo uses Yahoo Finance proxy feeds (COMEX/NYMEX proxies and `.KA` tickers). For enterprise pilot deployments, we integrate licensed data vendor feeds (such as TwelveData or direct PSX DPS feeds)."*

### Q4: "What happens if our connection to the server drops?"
- **Answer:**  
  *"All core API endpoints feature snapshot caching with bounded TTLs (5s to 20s). The server buffers responses, and our UI handles network interruptions gracefully with automatic reconnect and stale-data warning badges."*

---

## 4. Presenter Checklist (Before You Start)

- [ ] Docker containers running (`docker compose ps` shows `Up (healthy)`)
- [ ] Browser tabs prepared:
  - Tab 1: `http://localhost:8501` (Streamlit Dashboard)
  - Tab 2: `http://localhost:8000/docs` (Swagger UI)
- [ ] Confirmed `.env` contains `API_AUTH_KEY=demo-khaldun-secret-key-2026`
- [ ] Verified Backtester runs cleanly on `BTC/USDT (Crypto Spot 1h)`
- [ ] No personal secrets, private keys, or passwords open on screen
