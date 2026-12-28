# KHALDUN TRADE AI — CONTROLLED DEMO STARTUP GUIDE

**Document:** `development/02_PHASES/DEMO_STARTUP_GUIDE.md`  
**Date:** 2026-11-07  
**Platform:** Khaldun Trade AI Quantitative Analytics & Intelligence Platform  
**Target Audience:** Sales Engineers, Quantitative Analysts, Technical Presenters  
**Safety Protocol:** Strict Read-Only Advisory Mode (`LIVE_TRADING_ENABLED=False`)

---

## 1. Overview & Demo Safety Invariants

This guide provides instructions to launch and verify the Khaldun Trade AI demo environment cleanly, reproducibly, and safely without requiring live broker accounts, real customer funds, or private API secrets.

### Immutable Safety Guarantees
- **`LIVE_TRADING_ENABLED=False`**: Hard-coded in engine core. Zero broker write operations or order placement.
- **`PAPER_TRADING_ENABLED=False`**: Automated paper fills are disabled.
- **`SIGNAL_ONLY=True`**: Pure quantitative and technical market advisory analytics.
- **Binance Spot Read-Only**: Only reads market ticker and wallet balances if credentials are supplied.
- **PMEX Broker Bypassed**: PMEX commodity trading endpoints raise explicit unsupported errors.
- **Zero Real Secrets Required**: The demo functions completely using bundled historical datasets, public feeds, and placeholder authentication keys.

---

## 2. Environment Configuration

### 2.1 Quick Setup with Demo Template
A pre-configured demo environment template is provided in the repository root: [`.env.demo`](../../.env.demo).

To configure your demo environment:
```powershell
# Copy demo template to active .env
Copy-Item .env.demo .env
```

### 2.2 Key Configuration Variables
| Variable | Demo Value | Purpose |
| :--- | :--- | :--- |
| `ENVIRONMENT` | `production` | Sets optimized runtime caching policies |
| `FEATURE_FLAGS__LIVE_TRADING_ENABLED` | `false` | Hard locks broker order routing |
| `FEATURE_FLAGS__PAPER_TRADING_ENABLED`| `false` | Disables automated paper trade execution |
| `FEATURE_FLAGS__SIGNAL_ONLY` | `true` | Restricts platform to advisory analytics |
| `API_AUTH_KEY` | `demo-khaldun-secret-key-2026` | API authentication token for protected routes |
| `BINANCE_API_KEY` | *Empty* | Leave empty for safe `NOT_CONFIGURED` status card |
| `BINANCE_API_SECRET` | *Empty* | Leave empty for safe `NOT_CONFIGURED` status card |

> [!NOTE]
> If `BINANCE_API_KEY` is left blank, the Portfolio Analytics page renders a clean diagnostic card showing `status: NOT_CONFIGURED`. This is safe and expected behavior for customer demonstrations.

---

## 3. Launching the Demo Environment

You can run the demo either using **Docker Compose** (recommended for clean container isolation) or **Direct Python Virtual Environment**.

### Option A: Docker Compose Launch (Recommended)

Ensure Docker Desktop / Docker Engine is running on your machine.

```powershell
# 1. Build and start containers in background
docker compose up -d

# 2. Verify both containers are healthy
docker compose ps

# 3. View real-time container logs (optional)
docker compose logs -f
```

Expected Output from `docker compose ps`:
```text
NAME                IMAGE               COMMAND                  SERVICE             CREATED             STATUS                    PORTS
khaldun-api         khaldun-trade       "./entrypoint.sh start"  api                 30 seconds ago      Up 30 seconds (healthy)   0.0.0.0:8000->8000/tcp
khaldun-dashboard   khaldun-trade       "./entrypoint.sh start"  dashboard           30 seconds ago      Up 30 seconds (healthy)   0.0.0.0:8501->8501/tcp
```

#### Stopping Docker Containers
```powershell
# Clean container shutdown
docker compose down
```

---

### Option B: Native Python Virtual Environment Launch

If Docker is unavailable, run the backend and dashboard in two separate terminal windows:

#### Terminal 1 — FastAPI Backend (Port 8000)
```powershell
# Activate virtual environment and start FastAPI service
.venv\Scripts\python.exe -m uvicorn api.app:app --host 0.0.0.0 --port 8000
```
*Expected log:* `Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)`

#### Terminal 2 — Streamlit Dashboard (Port 8501)
```powershell
# Activate virtual environment and start Streamlit dashboard
.venv\Scripts\streamlit.exe run dashboard.py --server.port 8501 --server.address 0.0.0.0
```
*Expected log:* `You can now view your Streamlit app in your browser. Local URL: http://localhost:8501`

---

## 4. Pre-Flight Verification & Health Check URLs

Before presenting to a client, probe the following health endpoints in your browser or via curl:

| Endpoint | Target URL | Expected Status | Evidence |
| :--- | :--- | :--- | :--- |
| **API Healthz** | `http://localhost:8000/api/healthz` | `200 OK` | `{"status":"ok","signal_only":true,"live_trading_enabled":false}` |
| **API Swagger UI** | `http://localhost:8000/docs` | `200 OK` | Interactive OpenAPI documentation portal |
| **Streamlit Health** | `http://localhost:8501/_stcore/health`| `200 OK` | Returns plain text `ok` |
| **Dashboard UI** | `http://localhost:8501` | `200 OK` | Khaldun Trade Analytics Web Workspace |

#### Verification via Terminal Command:
```powershell
# Check API health
curl.exe -i http://localhost:8000/api/healthz

# Check Dashboard health
curl.exe -i http://localhost:8501/_stcore/health
```

---

## 5. Available Datasets & Known Data Boundaries

### 5.1 Bundled Demo Datasets (Ready to Run)
The following pre-packaged datasets are included in `data/research/crypto/` and are fully validated for instant backtesting:
- **`BTC/USDT (Crypto Spot 1h)`**: Located at `data/research/crypto/BTC_USDT_1h/` (includes `candles.jsonl` and `manifest.json`).
- **`ETH/USDT (Crypto Spot 1h)`**: Located at `data/research/crypto/ETH_USDT_1h/` (includes `candles.jsonl` and `manifest.json`).

### 5.2 Missing PSX Datasets (Demonstration Behavior)
- **Status:** Historical datasets for PSX equities (`data/research/psx/SYS`, `LUCK`, `OGDC`, `ENGRO`) are currently not populated in the default repository checkout.
- **Presenter Action:** In the Backtester workspace, **select `BTC/USDT` or `ETH/USDT` for live simulations**. 
- **Graceful Error Handling:** If a client asks to select `SYS` or `LUCK`, explain that off-market PSX tick datasets require local ingestion, and point to the clean UI alert:
  `"Missing Historical Dataset: Historical candle dataset for 'SYS' was not found at 'data/research/psx/SYS'. PSX and off-market datasets must be ingested into 'data/research/' before backtesting."`
  This demonstrates system robustness and absence of synthetic fabrication.

### 5.3 PMEX / Yahoo Finance Proxy Transparency
- PMEX commodity indicators (GOLD, SILVER, CRUDE) use COMEX and NYMEX proxy feeds via Yahoo Finance (`GC=F`, `CL=F`, `SI=F`).
- In the Market Screener, the UI clearly displays `[Proxy: GC=F]` badge. Presenters should highlight this as evidence of transparent risk disclosure.

---

## 6. Troubleshooting & Common Operational Issues

### Issue 1: Port Conflict (Port 8000 or 8501 already in use)
- **Symptom:** `error while attempting to bind on address ('0.0.0.0', 8000): address already in use`.
- **Remedy:** Check for existing background python/docker processes:
  ```powershell
  # Check what process is listening on port 8000 or 8501
  Get-NetTCPConnection -LocalPort 8000, 8501 -ErrorAction SilentlyContinue | Select-Object LocalPort, OwningProcess
  ```
  Stop prior Docker containers (`docker compose down`) or terminate hanging local sessions.

### Issue 2: Docker Daemon Not Connected on Windows
- **Symptom:** `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine`.
- **Remedy:** Docker Desktop must be running. Start Docker Desktop from the Start Menu or launch via:
  ```powershell
  Start-Process "C:\Users\DELL\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe"
  ```
  Wait 15 seconds for the WSL2 engine to bootstrap before running `docker compose up -d`.

### Issue 3: Market Screener Shows "No production scan workbook found"
- **Symptom:** Market Screener displays empty state.
- **Remedy:** This is the default cold-start state. Click the **"Run Market Scan"** button in the left sidebar to execute a live technical scan across Binance and PSX universes. The scan generates a new Excel workbook in `outputs/production/` and updates the table in real time.

### Issue 4: Protected API Call Returns 401 Unauthorized
- **Symptom:** Calling `/api/binance/portfolio` returns `401 Unauthorized`.
- **Remedy:** Ensure the `X-API-Key` header is included in the request:
  ```powershell
  curl.exe -i -H "X-API-Key: demo-khaldun-secret-key-2026" http://localhost:8000/api/binance/portfolio
  ```
