# KHALDUN TRADE AI — FIRST-CLIENT DEMO EXECUTION & PAID PILOT PLAN

**Document ID:** `development/02_PHASES/FIRST_CLIENT_DEMO_AND_PILOT_PLAN.md`  
**Date:** 2026-11-07  
**Platform Version:** v1.0.0 (Release Freeze MVP)  
**Author:** Business Development & Quantitative Client Solutions  
**Governing Documents:**
- [DEMO_STARTUP_GUIDE.md](DEMO_STARTUP_GUIDE.md)
- [CLIENT_DEMO_WALKTHROUGH.md](CLIENT_DEMO_WALKTHROUGH.md)
- [FINAL_RELEASE_HANDOVER.md](FINAL_RELEASE_HANDOVER.md)

---

## 1. Executive Summary & Plain Business Explanation

### What is Khaldun Trade AI?
**Khaldun Trade AI** is an institutional-grade **Quantitative Market Analytics and Risk Intelligence Platform**. It functions as an empirical **Decision Support System (DSS)** designed specifically for asset managers, family offices, proprietary trading desks, and quantitative analysts operating in multi-asset environments (Crypto Spot, PSX Equities, and Commodity Proxies).

In simple business terms:
> **"Khaldun Trade AI acts as an indefatigable, 24/7 digital quantitative research department. It sifts through market noise across thousands of data points, calculates institutional risk and volatility metrics, validates trading ideas through deterministic backtesting, and delivers clear, auditable advisory insights to the portfolio manager—without ever touching or risking customer capital."**

### What Khaldun Trade AI Is NOT
- **It is NOT an automated 'black-box' bot:** It will never automatically place live orders or trade unsupervised.
- **It does NOT guarantee profits:** Financial markets are probabilistic. We provide institutional statistical edges, tail-risk warnings, and mathematical precision—not unrealistic financial promises.
- **It does NOT require account custody or withdrawal access:** All portfolio tracking is strictly read-only. We never request API keys with order placement or withdrawal permissions.

---

## 2. Platform Safety Guarantees & Operating Invariants

Every live demonstration and pilot deployment operates under strict, immutable safety boundaries verified by 2,444 regression tests and independent runtime audits:

```text
+-------------------------------------------------------------------------------+
|                       KHALDUN TRADE AI SAFETY BOUNDARIES                      |
+-------------------------------------------------------------------------------+
|  1. LIVE_TRADING_ENABLED = False  --> Hard-coded: Zero live broker order APIs  |
|  2. PAPER_TRADING_ENABLED = False --> Automated paper execution disabled      |
|  3. SIGNAL_ONLY = True           --> Strictly advisory decision analytics    |
|  4. Binance Spot: READ-ONLY       --> Account view only; zero order/draw rights|
|  5. PMEX Execution: BYPASSED      --> Proxy indicators only; no broker write   |
|  6. Zero Private Credentials      --> Complete demo runs on bundled test data  |
+-------------------------------------------------------------------------------+
```

---

## 3. Exact Commands to Safely Start and Verify the Demo

### 3.1 Pre-Flight Setup
Before starting, ensure the pre-packaged demo configuration is copied to `.env` in the repository root:

```powershell
# Copy demo environment configuration
Copy-Item .env.demo .env
```

---

### 3.2 Starting the Platform

#### Primary Method: Docker Compose (Recommended)
Docker Compose provides complete container isolation and pre-configured port mappings:

```powershell
# 1. Build and start containers in detached mode
docker compose up -d

# 2. Check running container health
docker compose ps
```

*Expected output:* Both `khaldun-api` (port 8000) and `khaldun-dashboard` (port 8501) report status `Up (healthy)`.

#### Alternative Method: Native Python Virtual Environment
If Docker is unavailable, run the backend and dashboard in two separate PowerShell windows:

```powershell
# Terminal 1: FastAPI REST Service (Port 8000)
.venv\Scripts\python.exe -m uvicorn api.app:app --host 0.0.0.0 --port 8000

# Terminal 2: Streamlit Interactive Dashboard (Port 8501)
.venv\Scripts\streamlit.exe run dashboard.py --server.port 8501 --server.address 0.0.0.0
```

#### Clean Teardown
```powershell
# Stop and remove Docker containers
docker compose down
```

---

### 3.3 Verification of API and Streamlit Dashboard

Execute these verification commands in PowerShell before entering the client meeting:

#### Step 1: Verify API Health (Public Healthz Endpoint)
```powershell
curl.exe -s http://localhost:8000/api/healthz
```
*Expected JSON Response:*
```json
{
  "status": "ok",
  "version": "1.0.0",
  "signal_only": true,
  "live_trading_enabled": false
}
```

#### Step 2: Verify Streamlit Dashboard Health
```powershell
curl.exe -s http://localhost:8501/_stcore/health
```
*Expected Response:*
```text
ok
```

#### Step 3: Verify API Key Security (Fail-Closed Check)
```powershell
# 1. Call protected route without key -> Must return 401 Unauthorized
curl.exe -i http://localhost:8000/api/binance/portfolio

# 2. Call protected route with demo key -> Must return 200 OK
curl.exe -i -H "X-API-Key: demo-khaldun-secret-key-2026" http://localhost:8000/api/binance/portfolio
```

#### Step 4: Open Browser Workspaces
- **Streamlit Web Dashboard:** `http://localhost:8501`
- **FastAPI Interactive Documentation (Swagger UI):** `http://localhost:8000/docs`

---

## 4. 15-Minute Client Presentation Script

**Target Duration:** 15 Minutes (+ 5 Minutes Q&A)  
**Presenter Persona:** Senior Quantitative Solutions Specialist  
**Client Persona:** Chief Investment Officer, Head of Trading, or Family Office Principal  

```text
+-----------+-----------------------------------+-----------------------------------+
|  Minute   | Focus Area                        | Key Screen / Action               |
+-----------+-----------------------------------+-----------------------------------+
| 00 - 02   | Platform Philosophy & Safety      | Platform Header (Streamlit)       |
| 02 - 05   | Multi-Market Screener             | Market Screener Workspace         |
| 05 - 08   | Deterministic Backtesting         | Strategy Backtester Workspace     |
| 08 - 10   | Portfolio Intelligence            | Portfolio Analytics Workspace     |
| 10 - 12   | Volatility & Regime Intelligence  | Volatility & Risk Workspace       |
| 12 - 13   | Trade Journal & Audit Trail       | Trade Journal Workspace           |
| 13 - 15   | Developer API & Enterprise Grade  | Swagger UI (http://localhost:8000)|
| 15 - 20   | Commercial Pilot Discussion & Q&A | Pilot Term Sheet Review           |
+-----------+-----------------------------------+-----------------------------------+
```

---

### Minute 00:00 – 02:00: Platform Positioning & Architecture
- **Screen:** Open `http://localhost:8501`.
- **Script:**
  > *"Good morning [Client Name]. Thank you for your time. Today I'm presenting **Khaldun Trade AI**, an institutional-grade quantitative market analytics and risk intelligence platform.*
  >
  > *Before we look at the live dashboards, let me emphasize our core operational philosophy: Khaldun Trade is **not** an automated trading bot or speculative black box. Our architecture is built on three foundational principles:*
  > 1. ***Advisory-First Decision Support:** The platform is hard-coded in read-only advisory mode (`LIVE_TRADING_ENABLED=False`). It computes statistical edges and mathematical risk metrics, leaving capital allocation decisions strictly with your investment committee.*
  > 2. ***Total Determinism:** Every indicator, backtest, and risk score is derived from verifiable mathematical models without synthetic curve-fitting.*
  > 3. ***Zero-Custody Security:** Our platform never requests withdrawal permissions or order-routing capabilities. Your capital remains entirely within your sovereign custody.*
  >
  > *Let us look at how the platform assists your desk on a daily basis."*

---

### Minute 02:00 – 05:00: Multi-Market Screener Workspace
- **Screen:** Navigate to **"Market Screener"** in the sidebar.
- **Script & Actions:**
  > *"Here is our active Market Screener. In institutional trading, manually tracking technical conditions across dozens of pairs and equities causes cognitive fatigue and missed opportunities.*
  >
  > *Notice our multi-asset coverage: Crypto Spot, Pakistan Stock Exchange (PSX), and Commodity Proxies. For each instrument, the engine calculates normalized OHLCV metrics: RSI(14), MACD Histogram, Average True Range (ATR), and composite signal momentum.*
  >
  > *I want to highlight our commitment to data transparency: notice the `[Proxy: GC=F]` badge on Gold and Commodities. Rather than claiming fictitious direct exchange order books, the platform explicitly discloses when international benchmark proxies are used.*
  >
  > *When I click **'Run Market Scan'**, the system queries live feeds, normalizes the bars, computes statistical signals, and outputs a formatted production workbook into our auditable storage."*

---

### Minute 05:00 – 08:00: Strategy Backtester Simulation
- **Screen:** Navigate to **"Strategy Backtester"** in the sidebar.
- **Script & Actions:**
  > *"Next, let's explore our Strategy Backtester. Most backtesting software available in the market suffers from lookahead bias and unrealistic zero-slippage assumptions.*
  >
  > *Let's simulate our **RSI + MACD Momentum** strategy on historical hourly Bitcoin data (`BTC/USDT 1h`) over our bundled multi-year dataset.*
  >
  > *(Presenter Action: Select 'BTC/USDT (Crypto Spot 1h)', Strategy 'RSI + MACD Momentum', and click 'Run Backtest Simulation'.)*
  >
  > *In under two seconds, the deterministic engine executes the simulation: Here are our verified KPIs:*
  > - *Net PnL in dollars and percentage*
  > - *Win Rate percentage*
  > - *Maximum Peak-to-Trough Drawdown*
  > - *Profit Factor and Commission Deductions*
  >
  > *Beneath the metrics, you see the true Equity Curve alongside a full trade-by-trade ledger documenting exact entry prices, exits, holding durations, and realized returns.*
  >
  > *(Crucial Trust Demonstration): Now, watch what happens if I select `SYS (PSX Equities)` where off-market historical tick data has not yet been ingested. When I click Run Backtest, the platform does not crash or fabricate random numbers. It displays a clean diagnostic: 'Historical candle dataset for SYS was not found... PSX datasets must be ingested before backtesting.' That is defensive institutional software engineering in action."*

---

### Minute 08:00 – 10:00: Portfolio Analytics (Read-Only)
- **Screen:** Navigate to **"Portfolio"** in the sidebar.
- **Script & Actions:**
  > *"Here is our Portfolio Analytics module. It integrates directly with Binance Spot via secure CCXT connectors.*
  >
  > *In our demo environment, because live exchange API keys are left blank, the platform cleanly displays a `status: NOT_CONFIGURED` diagnostic card. It never leaks sensitive data or panics.*
  >
  > *In a live deployment, when configured with your desk's read-only Binance API key, the platform retrieves real-time balances, values all positions in USDT spot rates, evaluates liquid cash reserves, and tracks asset concentration.*
  >
  > *Most importantly: our portfolio connector codebase contains **zero order placement or withdrawal endpoints**. Even in the event of an external network compromise, unauthorized transactions cannot be initiated from this system."*

---

### Minute 10:00 – 12:00: Volatility & Quantitative Risk Intelligence
- **Screen:** Navigate to **"Volatility & Risk Intelligence"** in the sidebar.
- **Script & Actions:**
  > *"This module separates Khaldun Trade AI from conventional charting platforms. Standard retail tools rely almost entirely on simple moving averages. We integrate three econometric risk frameworks:*
  >
  > 1. ***HAR-RV Volatility Forecasting:** A Heterogeneous Autoregressive model that decomposes volatility into daily, weekly, and monthly persistence horizons, allowing portfolio managers to anticipate volatility clustering.*
  > 2. ***Market Regime Classification:** Classifies market conditions into High Volatility, Low Volatility, Bull Trending, or Mean-Reverting regimes.*
  > 3. ***Extreme Value Theory (EVT) Tail-Risk Gating:** Standard financial risk models assume normal Gaussian distributions, which consistently fail during market crashes. Our EVT engine models fat tails, calculating Conditional Value-at-Risk (CVaR). It acts as an automated circuit-breaker advisory, warning the desk when tail risk exceeds prudent risk tolerances."*

---

### Minute 12:00 – 13:30: Trade Journal & Auditability
- **Screen:** Navigate to **"Trade Journal"** in the sidebar.
- **Script & Actions:**
  > *"Every professional trading operation requires an unalterable audit trail. Our Trade Journal parses immutable JSONL paper trading records.*
  >
  > *It displays active positions, historical trade executions, holding periods, and realized returns. Furthermore, our underlying file store architecture includes fail-closed corruption recovery: if a disk error causes an interrupted record, the parser quarantines the damaged line in a diagnostic log while preserving the integrity of all valid historical records."*

---

### Minute 13:30 – 15:00: Developer REST API & Security
- **Screen:** Open browser to `http://localhost:8000/docs`.
- **Script & Actions:**
  > *"Finally, for desks that wish to integrate Khaldun Trade intelligence into internal proprietary dashboards, risk systems, or order management feeds, the entire platform is exposed via a high-performance FastAPI REST interface.*
  >
  > *(Presenter Action: Expand `GET /api/binance/portfolio` -> Click 'Try it out' -> Click 'Execute' without API key -> Point to instant `401 Unauthorized`.)*
  >
  > *Notice that every non-public route requires an API key passed via custom headers and validated using constant-time cryptographic comparisons (HMAC) to eliminate timing attacks.*
  >
  > *(Presenter Action: Click Authorize -> Enter `demo-khaldun-secret-key-2026` -> Re-execute -> Point to `200 OK`.)*
  >
  > *Notice again: there are no POST `/order` or `/execute` routes in this API specification. Khaldun Trade is architecturally secured as pure quantitative intelligence."*

---

### Minute 15:00 – 20:00: Client Q&A & Commercial Discussion
- **Presenter Transition:**
  > *"That concludes our technical demonstration. We are currently offering a structured 4-week Paid Pilot program for institutional partners. I would welcome your questions regarding our analytical models or how we can tailor the universe for your desk."*

---

## 5. Feature Boundary Matrix: What Works Today vs Future Roadmap

To establish institutional trust, we maintain absolute transparency regarding current v1.0.0 capabilities versus planned v2.0 roadmap milestones:

| Functional Area | Current v1.0.0 (Live & Working Today) | Future Roadmap (Planned v2.0+) |
| :--- | :--- | :--- |
| **Market Screening** | Real-time technical scanning on Binance Spot & PSX (RSI, MACD, ATR, Momentum). | Sentiment analysis, automated order flow imbalance, Level 2 book heatmaps. |
| **Strategy Backtester** | Deterministic simulation on Crypto Spot 1h datasets (BTC/USDT, ETH/USDT) with full metrics. | Multi-asset portfolio backtester; tick-level PSX backtester; automated walk-forward parameter optimizer. |
| **Portfolio Tracking** | Read-only Binance Spot wallet synchronization, USDT valuation, and holding concentration. | Multi-exchange portfolio aggregation (Binance + OKX + PSX Broker CDC accounts). |
| **Risk Analytics** | HAR-RV volatility forecasting, regime classification, and EVT tail-risk gating. | Dynamic real-time options Greeks surface and automated portfolio VaR stress testing. |
| **Deployment Model** | Dedicated single-tenant instance (Docker Compose or Native Python on client premises). | Multi-tenant SaaS with per-user billing and customer-managed encryption key vaults. |
| **Order Execution** | **Strictly Disabled (`LIVE_TRADING_ENABLED=False`). Pure advisory analytics.** | Broker FIX protocol integration (subject to regulatory licensing and customer opt-in). |
| **PMEX Commodities** | International proxy feeds (COMEX/NYMEX via Yahoo Finance) for screening. | Direct PMEX electronic broker connectivity and direct exchange feed licensing. |

---

## 6. Commercial Paid Pilot Offer (Single-Client Package)

### 6.1 Pilot Objectives
The Khaldun Trade AI Paid Pilot is designed as a **4-week to 6-week structured evaluation period**. It allows an institutional investment team to test our quantitative screening, risk models, and backtesting accuracy against their actual trading universe in an isolated, secure environment before committing to an annual enterprise contract.

---

### 6.2 Scope of Deliverables

1. **Dedicated Single-Tenant Deployment:**
   - Full containerized installation on the client's internal server, private cloud (AWS/GCP/Azure), or secure local workstation.
   - Zero multi-tenant data sharing; 100% data sovereignty.
2. **Custom Universe Configuration:**
   - Pre-configuration of up to **10 selected instruments** (e.g., top 5 Crypto Spot pairs + top 5 PSX high-volume equities).
3. **Automated Daily Quantitative Market Briefings:**
   - Daily automated technical and volatility screening reports generated prior to market open and at market close.
   - Delivery via automated formatted Excel workbooks and JSON exports.
4. **Custom Strategy Backtesting Calibration:**
   - Calibration and backtesting of up to **3 proprietary strategy configurations** on historical crypto datasets.
5. **Bi-Weekly Quantitative Strategy & Review Sessions:**
   - Two 60-minute technical sessions with our quantitative engineering lead to review regime classifications, EVT risk signals, and backtest results.
6. **Executive Pilot Tearsheet & Findings Report:**
   - Comprehensive end-of-pilot quantitative report analyzing model performance, market regime shifts during the pilot period, and recommended capital allocation parameters.

---

### 6.3 Pilot Scope Boundaries & Limitations
- **Advisory Only:** No live order placement, brokerage routing, or capital custody.
- **Single-Tenant Capacity:** Maximum of 3 internal user seats accessing the dashboard.
- **Data Boundaries:** PSX screening utilizes standard public feeds; crypto uses Binance Spot feeds. Custom proprietary tick data ingestion requires client data provision.
- **No Profitability Guarantees:** Advisory signals are statistical aids; investment decisions remain solely with the client.

---

### 6.4 Pilot Pricing Options (PKR)

| Pilot Tier | Duration | Included Scope | Price (PKR) | Payment Terms |
| :--- | :---: | :--- | :---: | :--- |
| **Tier 1: Standard Advisory Pilot** | **4 Weeks** | • Dedicated single-tenant deployment<br>• Up to 8 configured instruments<br>• Daily automated screening exports<br>• 2 Strategy backtest calibrations<br>• 2 Quantitative review consultations<br>• Final executive tearsheet | **PKR 450,000**<br>*(excl. sales tax)* | 50% upon deployment setup;<br>50% at Day 14 milestone. |
| **Tier 2: Comprehensive Institutional Pilot** | **6 Weeks** | • All Tier 1 deliverables<br>• Up to 15 configured instruments<br>• Ingestion of client's custom historical datasets<br>• EVT tail-risk gating calibration for client portfolio<br>• 4 Quantitative review consultations<br>• Full REST API integration assistance | **PKR 750,000**<br>*(excl. sales tax)* | 50% upon deployment setup;<br>50% at Day 21 milestone. |

*Conversion Credit:* **100% of the paid pilot fee is creditable** against a subsequent 1-year Enterprise Platform License if executed within 30 days of pilot completion.

---

## 7. Professional Client Outreach & Follow-Up Templates

### 7.1 Initial Outreach Message (Email / LinkedIn / WhatsApp)
**Target:** Head of Trading, Chief Investment Officer, or Family Office Principal  
**Subject:** Quantitative Decision Support & Risk Intelligence for [Client Desk / Firm Name]

```text
Dear [Name],

I hope this message finds you well.

Managing multi-asset exposure across Crypto Spot, PSX equities, and commodities increasingly demands institutional-grade quantitative screening and tail-risk analytics—without the liability of opaque automated trading bots.

Our quantitative team has engineered Khaldun Trade AI (v1.0.0), a dedicated Quantitative Decision Support and Risk Intelligence Platform.

Unlike conventional charting platforms or speculative bots, Khaldun Trade operates on three strict principles:
1. Strict Advisory Mode: Zero automated trade execution; 100% human-in-the-loop capital control.
2. Econometric Risk Intelligence: Incorporates HAR-RV realized volatility forecasting and Extreme Value Theory (EVT) tail-risk gating to protect against sudden market drawdowns.
3. Deterministic Backtesting: Transparent simulations on empirical tick/hourly data with true slippage modeling.

We are currently demonstrating the platform to selected institutional desks in Pakistan and offering a structured, 4-week on-premise Paid Pilot.

Would you have 20 minutes next Tuesday or Wednesday for a focused, live technical demonstration of the platform and our interactive analytics workspace?

Sincerely,

[Your Name]
Business Development & Quantitative Solutions
Khaldun Trade AI
[Your Contact Information]
```

---

### 7.2 Post-Demo Follow-Up & Pilot Term Sheet Summary
**Subject:** Follow-up: Khaldun Trade AI Demo & 4-Week Pilot Framework for [Firm Name]

```text
Dear [Name],

Thank you for your time during our live demonstration of Khaldun Trade AI today.

As discussed, the platform is engineered to give your desk disciplined quantitative screening, reproducible backtesting, and tail-risk warnings without exposing your operations to broker write liabilities or custody risks.

To evaluate how our quantitative models perform on your specific asset universe, we propose our 4-Week Structured Paid Pilot:

Pilot Overview:
- Deployment: Dedicated containerized instance deployed on your internal servers or private cloud.
- Universe: Pre-configured for your top 8 Crypto Spot pairs and PSX equities.
- Key Deliverables:
  1. Daily automated morning & evening quantitative scan workbooks (Excel + JSON).
  2. Calibration of 2 custom trading strategies on historical datasets.
  3. Bi-weekly quantitative review meetings with our engineering team.
  4. End-of-pilot executive risk and performance tearsheet.
- Investment: PKR 450,000 (100% creditable toward an annual enterprise subscription).
- Timeline: Deployment can be initiated within 48 hours of term sheet agreement.

Please let us know if this scope aligns with your desk's Q4 priorities, and we will prepare the mutual pilot agreement.

Sincerely,

[Your Name]
Business Development & Quantitative Solutions
Khaldun Trade AI
```

---

## 8. Final Readiness Checklist Before Client Presentation

- [ ] **Demo Configuration Copied:** Verified `.env` was copied from `.env.demo`.
- [ ] **Docker Containers Healthy:** `docker compose ps` shows `khaldun-api` and `khaldun-dashboard` healthy.
- [ ] **Ports Bound Cleanly:** Port 8000 (API) and Port 8501 (Dashboard) responding to local curl checks.
- [ ] **Safety Flags Verified:** `/api/healthz` reports `"signal_only": true` and `"live_trading_enabled": false`.
- [ ] **Datasets Validated:** Confirmed Backtester simulation on `BTC/USDT (Crypto Spot 1h)` runs cleanly.
- [ ] **Browser Tabs Arranged:** Tab 1: Dashboard (`http://localhost:8501`), Tab 2: Swagger UI (`http://localhost:8000/docs`).
- [ ] **Zero Secrets on Screen:** Closed all terminals showing environment variables, API secret keys, or private code comments.
- [ ] **Pilot Term Sheet Ready:** Pricing and scope sheet printed or accessible for immediate commercial discussion.
