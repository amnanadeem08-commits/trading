# TASK-WTSE-007 — WTSE Decision Journaling, Audit Trail & Paper Performance Dashboard

## Sprint
Sprint-012 — WTSE Decision Journaling, Audit Trail & Paper Performance Dashboard

## Goal
Implement a comprehensive decision journaling, audit trail, and paper performance reporting suite for WTSE. Provide operators with deterministic multi-level traceability (decision $\rightarrow$ signal $\rightarrow$ order $\rightarrow$ fill $\rightarrow$ unique position $\rightarrow$ PnL $\rightarrow$ journal $\rightarrow$ prediction) using persistent SHA-256 digests, enforce authoritative PSX exchange holiday and Friday two-session phase boundaries (distinguishing pre-open, order-matching, and continuous trading), and provide a safe, read-only Streamlit UI panel with explicit opt-in controls for simulated execution and clear simulation disclaimers.

## Scope
1. **Authoritative PSX Exchange Session Timing & Friday Phases:**
   - Harden `paper_trading/market_session.py` to enforce official PSX Regular Market Friday timings based on PSX Trading System (KATS/JASDEC) procedures:
     - Morning Pre-Open (Order Entry): `09:00:00` to `09:15:00` PKT -> fail-closed (`reason="psx_pre_open"`). Orders cannot execute continuous fills.
     - Morning Order Matching: `09:15:00` to `09:17:00` PKT -> fail-closed (`reason="psx_order_matching"`). Auction uncrossing window.
     - **Morning Continuous Trading:** `09:17:00` to `12:00:00` PKT -> open (`reason="psx_session_open"`).
     - Inter-Session / Friday Prayer Break: `12:00:00` to `14:15:00` PKT -> fail-closed (`reason="friday_prayer_break"`).
     - Afternoon Pre-Open: `14:15:00` to `14:30:00` PKT -> fail-closed (`reason="psx_pre_open"`).
     - Afternoon Order Matching: `14:30:00` to `14:32:00` PKT -> fail-closed (`reason="psx_order_matching"`).
     - **Afternoon Continuous Trading:** `14:32:00` to `16:30:00` PKT -> open (`reason="psx_session_open"`).
     - Post-Close: `>= 16:30:00` PKT -> fail-closed (`reason="outside_session_hours:at_or_after_close"`).
   - Standard Monday–Thursday continuous trading (`09:17:00` to `15:30:00` PKT) remains active with pre-open (`09:00–09:15`) and order matching (`09:15–09:17`) recognized.
   - Crypto 24/7/365 continuous spot trading remains completely unaffected.

2. **Authoritative & Versioned PSX Holiday Registry:**
   - Implement `paper_trading/psx_calendar.py` backed by official sources (PSX Annual Notices on Trading & Clearing Holidays, State Bank of Pakistan Banking Policy & Regulations Department Circulars, and Federal Government Gazettes):
     - `PSX_CALENDAR_VERSION: str = "2026.1"`
     - Data model: `PSXHolidayEntry(date: date, name: str, status: HolidayStatus, gazetted_ref: str, notes: str)`
     - `HolidayStatus`:
       - `CONFIRMED_GAZETTED`: Fixed statutory public holidays and bank closures.
         - January 1: Bank Holiday (Off-session / books closure)
         - February 5: Kashmir Solidarity Day
         - March 23: Pakistan Day
         - May 1: Labour Day
         - May 28: Youm-e-Takbeer (Commemorating historic nuclear tests; officially gazetted as public holiday via Federal Cabinet Division Notification No. 10-01/2024-Min-II and PSX circular)
         - July 1: Bank Holiday (Off-session / half-yearly accounts closing)
         - August 14: Independence Day
         - November 9: Iqbal Day
         - December 25: Quaid-e-Azam Day / Christmas
       - `TENTATIVE_LUNAR`: Subject to moon sighting by the Central Ruet-e-Hilal Committee.
         - Juma-Tul-Wida (Last Friday of Ramadan)
         - Eid-ul-Fitr (1st to 3rd/4th Shawwal)
         - Eid-ul-Adha (10th to 12th Zil-Hajj)
         - Ashura (9th and 10th Moharram)
         - Eid Milad-un-Nabi (12th Rabi-ul-Awwal)
     - Maintainable yearly manifests for 2024, 2025, and 2026 with published circular dates.
     - **Fail-Closed Protection:** Unverified dates, unconfirmed lunar windows, or unsupported calendar years outside validated manifests return `is_open=False, reason="unverified_exchange_schedule"` to prevent erroneous order execution.

3. **Deterministic Traceability & Unique Ledger Identifiers:**
   - Implement `winning_trader/reporting/traceability.py` providing `get_wtse_traceability_record(decision_id: str, store: FilePaperTradingStore | None, validation_store: FilePredictionValidationStore | None)`.
   - **Stable Identifier Guarantee:** Replace any use of Python's built-in `hash()` (which is non-deterministic and salted per-process by `PYTHONHASHSEED`) with deterministic SHA-256 digests:
     - `signal_digest = hashlib.sha256(f"{decision_id}|{symbol_id}|{bar_index}|{decision_state}|{entry_ref}".encode()).hexdigest()[:16]`
     - `signal_id = f"sig-wtse-{signal_digest}"`
   - **Collision-Proof Position IDs:** Prevent collisions when multiple positions are opened sequentially or concurrently for the same symbol and side:
     - `position_id = f"pos_{market}_{symbol}_{side}_{opened_fill_id}"`
   - **Exact Chain of Custody Lineage:**
     - `decision_id`: Root identifier (e.g. `wtse_dec_{timestamp}_{sha256(features)[:8]}`)
     - `signal_id`: Deterministically derived from `decision_id`
     - `client_order_id` / `request_id`: `f"req_paper_wtse_{decision_id}"`
     - `session_id`: `f"sess_paper_wtse_{decision_id}"`
     - `fill_id`: `f"fill_{client_order_id}_{fill_seq}"`
     - `position_id`: `f"pos_{market}_{symbol}_{side}_{fill_id}"`
     - `pnl_entry_id`: `f"pnl_{fill_id}"` (open) / `f"pnl_close_{position_id}_{close_fill_id}"` (close)
     - `journal_id`: `f"jrn_{session_id}"`
     - `prediction_id`: `f"pred_{signal_id}_h{horizon_bars}"` (horizons 1, 4, 24)
     - `outcome_id`: `f"val_{prediction_id}"`

4. **Paper Performance & Equity Aggregator:**
   - Implement `winning_trader/reporting/paper_performance.py` providing strictly non-mutating reporting functions:
     - Total trades, win count, loss count, win rate %.
     - Gross realized PnL, commission/slippage drag, net realized PnL.
     - Profit factor, average trade return, maximum drawdown.
     - Cumulative equity timeseries points for charting.
     - Summary of currently open positions, cost basis, and unrealized marks.

5. **Streamlit WTSE Dashboard Integration & Safety:**
   - Update `dashboard.py` within `render_wtse_page()`:
     - **Safe Opt-In Control:** Checkbox `st.checkbox("Enable Forward Paper Trading (Simulated Fill & Ledger Recording)", value=False, key="wtse_paper_trade_toggle")`.
     - **Feature-Flag Gating:** Inspects `is_paper_trading_enabled()`. If `False`, checkbox is rendered with `disabled=True`, and an informative warning is displayed.
     - **Prominent Simulation Disclaimer:** When enabled, display an amber warning:
       `"⚠️ SIMULATED PAPER TRADING DISCLAIMER: All trades, fills, positions, and PnL metrics shown here are simulated for algorithmic validation. They do NOT represent real capital, live broker execution, actual market liquidity, slippage, or financial advice."`
     - **Read-Only Inspection Workspace:**
       - **Audit Trail & Journal:** Filter and review historical decisions with strategy rank breakdowns and execution notes.
       - **Paper Positions & Portfolio:** Real-time inspect open positions, quantities, entry prices, and unrealized marks.
       - **Simulated Equity Curve:** Chart cumulative realized performance over time.
       - **Prediction Validation:** View directional accuracy hit rates for WTSE signals across 1h, 4h, and 24h horizons.
     - Ensure all dashboard operations on ledger and journal files are strictly read-only (zero file writes, no transaction write locks).

6. **Testing & Verification:**
   - Dedicated unit test suite in `tests/paper_trading/test_psx_calendar.py` covering all Friday session boundaries, gazetted holidays, tentative lunar states, and fail-closed edge cases.
   - AST and structural unit test suite in `tests/winning_trader/test_wtse_journal_and_dashboard.py` verifying dashboard safety controls, read-only queries, and end-to-end traceability.

## Out of Scope
- Live broker execution or real money transactions (`LIVE_TRADING_ENABLED=False` is immutable).
- Background polling loops, autonomous scheduler daemons, or cron jobs.
- Modifying the 34 protected YAML files.
- Altering existing Backtesting V1 or Paper Trading V1.2 frozen contracts.
- ML model retraining or online weight adaptation.
- Accessing or referencing `D:\excelMVP`.

## Dependencies
- `winning_trader/adapters/paper_trading.py` (Sprint-011)
- `paper_trading/market_session.py` (Sprint-003)
- `paper_trading/storage/file_store.py` (TASK-PAPER-014)
- `paper_trading/contracts/journal.py` (PAPER-006)
- `prediction_validation/engine/file_store.py` (TASK-VALIDATION-003)
- `dashboard.py` (Sprint-008)

## Architecture Impact
- Purely additive reporting and calendar modules; preserves all existing core contracts.
- `paper_trading/market_session.py` remains backward-compatible while returning refined rejection reasons (`exchange_holiday:*`, `psx_pre_open`, `psx_order_matching`, `friday_prayer_break`, `unverified_exchange_schedule`).
- `dashboard.py` interacts only with public read-only reporting APIs, preserving clean separation between presentation and persistence layers.

## Implementation Notes
- Calendar dates must be statically declared to avoid external network calls, scrapers, or third-party calendar libraries not present in `.venv`.
- Stable identifier generation must exclusively use `hashlib.sha256()` rather than Python `hash()`.
- Position IDs must incorporate `opened_fill_id` or session sequence to guarantee uniqueness across re-entries.
- Dashboard reads must gracefully handle nonexistent or empty data stores (e.g. freshly initialized environments) by rendering clean informational placeholders.
- Concurrency safety: all file store reads should be non-locking or read-only stream iterations to avoid blocking active simulator writers.

## Files Expected
- `paper_trading/psx_calendar.py` (New)
- `paper_trading/market_session.py` (Modified)
- `winning_trader/reporting/__init__.py` (New)
- `winning_trader/reporting/traceability.py` (New)
- `winning_trader/reporting/paper_performance.py` (New)
- `dashboard.py` (Modified)
- `tests/paper_trading/test_psx_calendar.py` (New)
- `tests/winning_trader/test_wtse_journal_and_dashboard.py` (New)

## Tests Required
1. PSX Friday phases:
   - 09:10:00 PKT -> rejected (`reason="psx_pre_open"`).
   - 09:16:00 PKT -> rejected (`reason="psx_order_matching"`).
   - 10:00:00 PKT -> accepted (`reason="psx_session_open"` / `is_open=True`).
   - 12:30:00 PKT -> rejected (`reason="friday_prayer_break"`).
   - 14:20:00 PKT -> rejected (`reason="psx_pre_open"`).
   - 14:31:00 PKT -> rejected (`reason="psx_order_matching"`).
   - 15:00:00 PKT -> accepted (`reason="psx_session_open"` / `is_open=True`).
   - 16:31:00 PKT -> rejected (`reason="outside_session_hours:at_or_after_close"`).
2. PSX Gazetted Holidays:
   - Fixed: Jan 1 (Bank holiday), Feb 5 (Kashmir Day), Mar 23 (Pakistan Day), May 1 (Labour Day), May 28 (Youm-e-Takbeer), Jul 1 (Bank holiday), Aug 14 (Independence Day), Nov 9 (Iqbal Day), Dec 25 (Quaid Day) fail closed.
   - Lunar: Juma-Tul-Wida, Eid-ul-Fitr, Eid-ul-Adha, Ashura, Eid Milad-un-Nabi fail closed.
3. Unverified schedule fail-closed: verify dates in an unverified year or unconfirmed lunar window reject execution with `reason="unverified_exchange_schedule"`.
4. Crypto 24/7 continuous trading immunity: verify BTC/USDT trades successfully across holidays and session breaks.
5. Decision Traceability: verify mock decision links to paper order, fill, position, PnL, and prediction records using SHA-256 digests and zero Python `hash()`.
6. Position ID collision prevention: verify opening two successive BUY positions on ENGRO.KA produces distinct, unique `position_id` entries.
7. Paper Performance Aggregation: verify realized PnL, win rate, and equity curve calculations on simulated ledger entries without disk mutation.
8. Dashboard AST and layout tests: verify presence of opt-in checkbox, default False state, feature-flag check, simulation disclaimer, and read-only inspection views.

## Validation Gates
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `pytest tests/paper_trading/test_psx_calendar.py tests/winning_trader/test_wtse_journal_and_dashboard.py -v` (100% pass)
- Full platform regression suite (`tests/winning_trader/`, `tests/paper_trading/`, `tests/api/test_wtse_api.py`, `tests/prediction_validation/`, `tests/backtesting/`).
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: `validate_psx_session()` accepts Friday continuous morning trading (`09:17:00`–`12:00:00` PKT) and afternoon trading (`14:32:00`–`16:30:00` PKT) with `reason="psx_session_open"`.
- [x] AC-2: `validate_psx_session()` rejects Friday pre-open (`09:00:00`–`09:15:00`, `14:15:00`–`14:30:00`) with `reason="psx_pre_open"`, order matching (`09:15:00`–`09:17:00`, `14:30:00`–`14:32:00`) with `reason="psx_order_matching"`, and prayer break (`12:00:00`–`14:15:00`) with `reason="friday_prayer_break"`.
- [x] AC-3: `validate_psx_session()` rejects gazetted PSX holidays (including May 28 Youm-e-Takbeer, Jan 1/Jul 1 bank closures, national holidays, and lunar dates) with `reason="exchange_holiday:<name>"`.
- [x] AC-4: `validate_psx_session()` fails closed on unverified calendar years or dates with `reason="unverified_exchange_schedule"`.
- [x] AC-5: `get_wtse_traceability_record()` returns complete deterministic lineage from `decision_id` across all paper and validation artifacts using SHA-256 digests with zero reliance on Python `hash()`.
- [x] AC-6: Position IDs are globally collision-free (`pos_{market}_{symbol}_{side}_{opened_fill_id}`) across repeated entries of identical symbols and sides.
- [x] AC-7: `compute_paper_performance_summary()` correctly aggregates win rate, profit factor, net PnL, and equity curve points without store mutation.
- [x] AC-8: Streamlit WTSE dashboard includes forward paper trading opt-in checkbox defaulting to `False`, disabled when feature flag is off, and displays a prominent simulated performance disclaimer.
- [x] AC-9: Streamlit WTSE dashboard renders Decision Journal, Positions, and Equity Curve inspection sections strictly in read-only mode.
- [x] AC-10: Dedicated test suites pass 100%; platform regression shows zero failures and zero architecture violations.

## Status
COMPLETED

## Completion Notes
Completed and validated under Sprint-012. 20 dedicated unit and structural tests pass. Subsystem regressions (75 WTSE, 181 paper trading, 7 WTSE API) pass with 100% success. Zero architecture violations across 931 files. All 34 YAML configuration hashes preserved. Platform returned to IDLE.
