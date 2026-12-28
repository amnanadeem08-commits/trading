# WTSE Forward Paper-Trading Campaign Execution Runbook

**Control System:** TIOS (Trading Intelligence Operating System)  
**Applies To:** Sprint-016 / TASK-WTSE-011  
**Target Environment:** Local / Controlled Operator Terminal  
**Safety Invariant:** `LIVE_TRADING_ENABLED=False` (Hardcoded Immutable Assertion)

---

## 1. Pre-Flight Operational Checklist

Before executing any forward paper-trading observation batch, complete the following verification steps:

- [ ] **1.1 Python Environment:** Verify the project virtual environment `.venv` is active and dependencies are loaded:
  ```powershell
  .\.venv\Scripts\python.exe -c "import ccxt, yfinance; print('ccxt:', ccxt.__version__, '| yfinance:', yfinance.__version__)"
  ```
- [ ] **1.2 Platform Invariants:** Confirm live trading is disabled in configuration:
  ```powershell
  .\.venv\Scripts\python.exe -c "from config.settings import get_settings; s = get_settings(); assert not getattr(s, 'live_trading_enabled', False), 'FATAL: Live trading must be False'"
  ```
- [ ] **1.3 Storage Directory Verification:** Ensure persistence folders exist with clean advisory lock files:
  - `data/paper_trading/`
  - `data/prediction_validation/`
- [ ] **1.4 Governance Alignment:** Verify TIOS status:
  ```powershell
  .\.venv\Scripts\python.exe scripts/validate_tios.py
  ```

---

## 2. Market Session & Calendar Constraints

All simulated orders must respect exchange operational boundaries. The system strictly fails closed when market conditions are invalid:

### 2.1 Binance Spot (Crypto)
- **Session:** 24/7 continuous trading.
- **Timeframe:** Standard default `1h` (requires minimum 20 historical candles).
- **Price Freshness:** Maximum candle age threshold: 300 seconds.

### 2.2 PSX Equities (Pakistan Stock Exchange)
- **Timezone:** Asia/Karachi (`PKT`, UTC+5).
- **Trading Hours:**
  - **Monday – Thursday:** `09:15 – 15:30 PKT` (Continuous session).
  - **Friday Session 1:** `09:15 – 12:00 PKT`.
  - **Friday Session 2:** `14:30 – 16:30 PKT`.
  - **Weekends & Official Holidays:** Strictly closed.
- **Off-Hours Behavior:** Fails closed cleanly as `SKIPPED_MARKET_CLOSED`. No orders or fills are created.

### 2.3 PMEX (Commodities & Futures)
- **Status:** **UNSUPPORTED / FAIL-CLOSED**.
- Any execution attempt fails closed cleanly as `SKIPPED_PMEX_UNSUPPORTED`.

---

## 3. Network Boundaries & Execution Modes

1. **Standard Sandbox Mode:**
   - Outbound internet access is disabled by default in sandbox environments.
   - If market data cannot be reached, the candle resolver catches network errors and returns 0 candles.
   - The engine automatically emits `DecisionState.WAIT` (`insufficient_candles: got 0, minimum 20 required`).
2. **Operator Live Data Execution:**
   - Ingesting real-time market data from public exchange APIs requires network connectivity.
   - Execution commands must be operator-triggered from an authorized terminal.
   - **Zero Live Credentials:** All market data fetchers use public endpoints (`ccxt.binance` public REST, Yahoo Finance public API). No API keys or trading secrets are used.

---

## 4. Episodic Batch Execution Procedures

All campaign batches are strictly on-demand. Never run background loops, timers, or daemons.

### 4.1 Dry-Run Analysis (Zero Mutations)
Evaluate market conditions without placing simulated paper trades:
```powershell
.\.venv\Scripts\python.exe scripts/run_wtse_forward_paper_trading.py --market binance_spot --symbols BTC/USDT,ETH/USDT,SOL/USDT
```

### 4.2 Active Paper Execution (Simulated)
Execute simulated trades and auto-log multi-horizon forward predictions:
```powershell
# Crypto Spot Universe
.\.venv\Scripts\python.exe scripts/run_wtse_forward_paper_trading.py `
    --market binance_spot `
    --symbols BTC/USDT,ETH/USDT,SOL/USDT `
    --capital 100000 `
    --execute-paper-trades `
    --auto-log-predictions

# PSX Equities Universe (During Karachi market hours only)
.\.venv\Scripts\python.exe scripts/run_wtse_forward_paper_trading.py `
    --market psx `
    --symbols SYS.KA,ENGRO.KA,LUCK.KA `
    --capital 100000 `
    --execute-paper-trades `
    --auto-log-predictions
```

### 4.3 Prediction Scorecard Evaluation
After prediction horizons (1h, 4h, 24h) have matured, score expired forecasts:
```powershell
.\.venv\Scripts\python.exe scripts/run_wtse_forward_paper_trading.py --evaluate-scorecard
```

### 4.4 Performance Validation Tearsheet Generation
Run comprehensive performance validation with benchmark comparison:
```powershell
.\.venv\Scripts\python.exe scripts/validate_wtse_forward_performance.py `
    --benchmark-symbol BTC/USDT `
    --output-json data/paper_trading/campaign_validation.json `
    --output-markdown WTSE_CAMPAIGN_VALIDATION_REPORT.md
```

---

## 5. Fail-Closed & Troubleshooting Matrix

| Symptom / Error | Cause | Remediation / System Response |
|---|---|---|
| `insufficient_candles: got 0` | Network blocked or exchange timeout | System fails closed to `WAIT`. Check network access or wait for API rate limits to reset. |
| `SKIPPED_MARKET_CLOSED` | PSX batch executed outside trading hours | Normal fail-closed behavior. Run PSX batches only during Karachi session hours. |
| `SKIPPED_DUPLICATE` | Signal or session already executed for bar | Idempotency safeguard prevents duplicate orders on same timestamp. |
| `SKIPPED_PMEX_UNSUPPORTED` | Attempted execution on PMEX asset | Normal fail-closed behavior. PMEX spot execution is disabled. |
| `StorageProcessLock timeout` | Concurrent process holding `.store.lock` | Verify no second CLI process is accessing `data/paper_trading/`. Wait 10s for lock release. |
