# TASK-PROD-001B: Dashboard Cold-Start Recovery & Navigation Audit Report

**Date:** 2026-10-31  
**Project:** AI Trading Analytics Platform (`D:\trading`)  
**Task ID:** TASK-PROD-001B  
**Author:** Antigravity AI Engineering  
**Status:** COMPLETE & VERIFIED  

---

## 1. Executive Summary

This engineering task addressed the critical cold-start crash and fragmented user experience in the Streamlit web dashboard (`dashboard.py`). Previously, when `outputs/production/` contained no scan workbooks (such as in fresh checkouts, new user onboarding, or clean deployments), the dashboard terminated immediately via fatal `st.stop()` calls, presenting an unusable blank screen and blocking access to Binance spot portfolio holdings, backtesting indicators, and system diagnostics.

In this implementation:
1. **Cold-Start Startup Restored:** Replaced all fatal `st.stop()` halts with an informative, user-friendly `render_screener_empty_state()` banner showing configured universe counts (Crypto pairs, PSX symbols, PMEX instruments) and one-click instructions to execute a live scan.
2. **Decoupled Portfolio Sync on Startup:** Startup Binance Spot balance synchronization is no longer gated on preexisting crypto scanner results. Users with configured read-only credentials immediately view their spot balances and asset distributions even on a cold startup.
3. **Resilient Workbook Loading:** Wrapped `pd.read_excel()` in `load_workbook()` with fail-soft exception handling returning `{}` on missing, truncated, or corrupted scan files.
4. **Unified Top-Level Navigation:** Introduced a clean 4-workspace horizontal navigation bar adhering strictly to layout guardrails (avoiding `st.sidebar`):
   - **Market Screener:** Multi-market signal dashboard for Crypto, PSX, and PMEX with live refresh and Excel export.
   - **Portfolio:** Dedicated Binance Spot holdings, valuation breakdowns, LD* Earn mapping, and portfolio sync diagnostics.
   - **Strategy Backtester:** Simulation workspace with module status cards, parameter controls, and API trigger documentation.
   - **Trade Journal:** Virtual paper trading ledger audit trail with mark-to-market summaries and atomic JSONL integrity info.
5. **Rigorous Verification:** Added 10 automated unit tests in `tests/test_dashboard_cold_start.py`. All 10 new tests, 54 portfolio sync tests, 4 workbook isolation tests, and 20 security tests pass with 0 errors and 0 TIOS warnings.

---

## 2. Root Cause Analysis of Cold-Start Failure

An in-depth audit of `dashboard.py` and workbook lifecycle revealed three distinct fatal bottlenecks:

| Issue | Location | Root Cause | Impact |
| :--- | :--- | :--- | :--- |
| **Empty Available Tabs Halt** | `dashboard.py:1252` | `if not available_tabs: st.stop()` executed when `results` was `{}`. | Script execution aborted unconditionally before rendering portfolio holdings or system diagnostics. |
| **Coupled Portfolio Sync** | `dashboard.py:1121-1123` | `st.session_state.portfolio_sync_pending = (portfolio_settings.enabled and "crypto" in results)` | If no scan workbook existed, Binance spot sync was never scheduled on startup, leaving portfolio balances empty. |
| **Unprotected Excel Read** | `dashboard.py:328-331` | `pd.read_excel(path, sheet_name=None)` had no catch block for corrupted/0-byte files. | Corrupted workbooks crashed the Streamlit script runner with unhandled openpyxl / zip errors. |
| **Fatal AI Auth Exception** | `dashboard.py:1184-1186` | `except (AIAuthenticationError, ...) as error: st.stop()` | An authentication failure during a manual refresh terminated the dashboard instead of gracefully alerting the user. |

---

## 3. Implementation Details

### 3.1 Resilient File Loading (`load_workbook`)
`dashboard.py` was updated to trap file I/O and format errors:
```python
def load_workbook(path: Path) -> dict[str, pd.DataFrame]:
    try:
        data = pd.read_excel(path, sheet_name=None)
    except Exception:
        return {}
    normalized = {}
    for market, sheet in MARKET_SHEETS.items():
        if sheet in data:
            normalized[market] = data[sheet]
    return normalized
```

### 3.2 Decoupled Startup Portfolio Sync
Startup portfolio sync now triggers if `portfolio_settings.enabled` is True, independently of whether previous crypto scan workbooks are present on disk:
```python
if "portfolio_sync_pending" not in st.session_state:
    portfolio_settings = get_settings().portfolio_sync
    st.session_state.portfolio_sync_pending = portfolio_settings.enabled
```

### 3.3 Four Workspace Pages (`PAGES`)
Added constants and modular page renderers:
```python
PAGE_SCREENER = "Market Screener"
PAGE_PORTFOLIO = "Portfolio"
PAGE_BACKTESTER = "Strategy Backtester"
PAGE_JOURNAL = "Trade Journal"
PAGES = (PAGE_SCREENER, PAGE_PORTFOLIO, PAGE_BACKTESTER, PAGE_JOURNAL)
```

1. **`render_screener_empty_state()`**:
   - Replaces `st.stop()` when `available_tabs` is empty.
   - Displays clear explanation of `outputs/production/` scanning.
   - Highlights the "Refresh Results" button and `python main.py --market all` CLI command.
   - Renders 4 universe metrics from `config/signal_universe.yaml` (Crypto pairs, PSX equities, PMEX commodities, total monitored).
2. **`render_portfolio_page(...)`**:
   - Dedicated workspace for Binance Spot holdings.
   - Provides "Sync Portfolio" manual trigger button.
   - Shows empty-state guidance with read-only API setup instructions if credentials are missing or balance is below $1.00 USDT.
   - Renders portfolio signals, LD* asset mappings, and collapsible sync diagnostics.
3. **`render_backtester_page()`**:
   - Foundation workspace displaying backtesting modules: Commodity Proxy (Available), Walk-Forward CV (Research), Rule-Based Runner (Offline).
   - Interactive parameter controls for Target Instrument, Lookback Window, and Strategy Profile.
   - Safe simulation disclaimer: `LIVE_TRADING_ENABLED=False`.
4. **`render_journal_page()`**:
   - Foundation workspace displaying virtual paper portfolio summary cards (Total Trades, Active Positions, Realized PnL, Virtual Cash).
   - Visual execution lifecycle diagram (Signal Engine &rarr; Risk Gate &rarr; Virtual Order &rarr; Fill Simulator &rarr; Position Ledger &rarr; Trade Journal).
   - Paper trading disclaimer: `PAPER_TRADING_ENABLED=False`.

### 3.4 Main Router and Layout Compliance
The top-level navigation is rendered using `st.radio` on the main page with custom CSS styling:
- **No `st.sidebar` usage:** Fully adheres to `tests/portfolio_sync/test_dashboard_layout.py` guardrails.
- **Single Instance Controls:** Exactly one `"Refresh Results"` and one `"Download Excel"` button across the entire file.
- **Zero `st.stop()` calls:** Flow control is handled entirely by branch evaluation (`if active_page == ...`), ensuring reliable execution flow.

---

## 4. Automated Verification Results

### 4.1 New Cold-Start & Navigation Test Suite
Executed `tests/test_dashboard_cold_start.py`:
```bash
.venv\Scripts\pytest.exe tests/test_dashboard_cold_start.py -v
```
**Results: 10 passed in 21.79s**
- `test_navigation_constants_and_pages`: PASSED
- `test_no_fatal_st_stop_in_dashboard_source`: PASSED
- `test_cold_start_empty_directory_returns_none`: PASSED
- `test_load_workbook_non_existent_file`: PASSED
- `test_load_workbook_corrupted_file`: PASSED
- `test_load_workbook_valid_excel`: PASSED
- `test_render_screener_empty_state_executes`: PASSED
- `test_render_portfolio_page_executes`: PASSED
- `test_render_backtester_page_executes`: PASSED
- `test_render_journal_page_executes`: PASSED

### 4.2 Layout Guardrail Verification
Executed `tests/portfolio_sync/test_dashboard_layout.py`:
```bash
.venv\Scripts\pytest.exe tests/portfolio_sync/test_dashboard_layout.py -v
```
**Results: 1 passed in 0.09s**
- Verified: `"with st.sidebar"` not in source.
- Verified: `"st.sidebar."` not in source.
- Verified: `source.count('"Refresh Results"') == 1`.
- Verified: `source.count('"Download Excel"') == 1`.
- Verified: `source.count('"System and diagnostics"') >= 1`.

### 4.3 Full Portfolio Sync Test Suite
Executed all tests in `tests/portfolio_sync/`:
```bash
.venv\Scripts\pytest.exe tests/portfolio_sync/ -v
```
**Results: 54 passed in 20.81s**

### 4.4 Signal Workbook Isolation Verification
Executed `tests/test_signal_workbook_isolation.py`:
```bash
.venv\Scripts\pytest.exe tests/test_signal_workbook_isolation.py -v
```
**Results: 4 passed in 20.68s**

### 4.5 Security Hardening (TASK-PROD-001A) Regression Verification
Executed `tests/api/test_security_hardening.py`:
```bash
.venv\Scripts\pytest.exe tests/api/test_security_hardening.py -v
```
**Results: 20 passed in 8.74s**

### 4.6 Code Quality & TIOS Validation
- Ruff check on `tests/test_dashboard_cold_start.py`: **0 errors**.
- `scripts/sync_tios_status.py`: **PASSED**.
- `scripts/validate_tios.py`: **PASSED (0 warning(s), 0 errors)**.

---

## 5. Safety & Governance Adherence

Throughout TASK-PROD-001B, all core safety guardrails were strictly maintained:
1. `LIVE_TRADING_ENABLED=False` and `PAPER_TRADING_ENABLED=False` remained set and active in all configurations and runtime checks.
2. PMEX broker automation remained bypassed.
3. Binance connectivity remained strictly read-only (`fetch_balance`, batch tickers). No trade or withdrawal endpoints exist or were called.
4. Zero broker write APIs or orders were invoked.
5. All existing Git working tree modifications and untracked research/validation files were preserved without reset, stash, or clean.

---

## 6. Next Steps & Recommendations

With TASK-PROD-001B complete, the dashboard is fully recovered from cold-start failures and provides a cohesive navigation experience across four functional areas.

Recommended next tasks:
1. **TASK-PROD-001C — Strategy Backtester UI Integration:** Connect the Strategy Backtester workspace to the existing `POST /api/pmex/backtest` and `backtesting.engine.runner` modules to allow simulated historical backtests to be visualized interactively.
2. **TASK-PROD-001D — Trade Journal Live Ledger Stream:** Connect the Trade Journal workspace to `paper_trading.ledger` to inspect historical JSONL paper trades and mark-to-market positions directly within the web UI.
