# Sprint-012 — WTSE Decision Journaling, Audit Trail & Paper Performance Dashboard

## Goal
Provide full historical transparency, auditability, and operational visibility for the Winning Trader Strategy Engine (WTSE) by delivering:
1. End-to-end deterministic traceability linking `WTSEDecision` to signals, paper orders, fills, unique positions, PnL, journal entries, and prediction validation records using stable SHA-256 digests (zero reliance on process-salted Python `hash()`).
2. An authoritative, versioned, offline PSX exchange calendar supporting gazetted holidays (including Youm-e-Takbeer and Juma-Tul-Wida), distinguishing confirmed from moon-sighting-dependent dates, and enforcing fail-closed protection for unverified schedules.
3. Accurate PSX Friday market session modeling enforcing pre-open (09:00–09:15, 14:15–14:30), order matching (09:15–09:17, 14:30–14:32), and continuous trading windows (09:17–12:00, 14:32–16:30 PKT).
4. A safe, opt-in forward paper trading control in the Streamlit dashboard (default `False`, fail-closed feature flag gating, prominent simulation disclaimer).
5. Strictly read-only dashboard views for decision journaling, open positions, equity curves, and prediction accuracy scorecards.

## Scope
- Implement `paper_trading/psx_calendar.py` with versioned PSX exchange calendar data (`PSX_CALENDAR_VERSION = "2026.1"`), official PSX circular citations, gazetted holidays (including May 28 Youm-e-Takbeer, bank closures Jan 1 / Jul 1, fixed national holidays, and lunar Eid/Ashura/Juma-Tul-Wida windows), and fail-closed handling for unverified dates.
- Harden `paper_trading/market_session.py` to enforce official PSX Friday two-session phases:
  - Morning Pre-Open (09:00:00–09:15:00 PKT) -> closed (`reason="psx_pre_open"`).
  - Morning Order Matching (09:15:00–09:17:00 PKT) -> closed (`reason="psx_order_matching"`).
  - Morning Continuous Trading (09:17:00–12:00:00 PKT) -> open (`reason="psx_session_open"`).
  - Inter-Session / Friday Prayer Break (12:00:00–14:15:00 PKT) -> closed (`reason="friday_prayer_break"`).
  - Afternoon Pre-Open (14:15:00–14:30:00 PKT) -> closed (`reason="psx_pre_open"`).
  - Afternoon Order Matching (14:30:00–14:32:00 PKT) -> closed (`reason="psx_order_matching"`).
  - Afternoon Continuous Trading (14:32:00–16:30:00 PKT) -> open (`reason="psx_session_open"`).
  - Post-Close (>= 16:30:00 PKT) -> closed (`reason="outside_session_hours:at_or_after_close"`).
- Implement read-only reporting services in `winning_trader/reporting/traceability.py` and `winning_trader/reporting/paper_performance.py` using stable SHA-256 digests and globally unique position IDs (`pos_{market}_{symbol}_{side}_{opened_fill_id}`).
- Integrate forward paper trading opt-in checkbox (default `False`), simulated execution disclaimer, decision journal viewer, and paper portfolio/equity inspection sections into `dashboard.py`.
- Implement comprehensive unit and AST tests in `tests/paper_trading/test_psx_calendar.py` and `tests/winning_trader/test_wtse_journal_and_dashboard.py`.

## Dependencies
- `winning_trader/adapters/paper_trading.py` (TASK-WTSE-006)
- `paper_trading/storage/file_store.py` (TASK-PAPER-014)
- `paper_trading/contracts/journal.py` (PAPER-006)
- `prediction_validation/engine/file_store.py` (TASK-VALIDATION-003)
- `dashboard.py` (TASK-WTSE-003)

## Architecture Changes
- Additive module `paper_trading/psx_calendar.py` providing versioned, immutable holiday and session definitions with official PSX notices references.
- Additive package `winning_trader/reporting/` providing non-mutating query and aggregation functions over existing paper trading and prediction validation stores.
- Additive UI controls and visualization tabs in `dashboard.py` consuming read-only reporting contracts without direct broker or ledger writer mutations.

## Files Created
- `paper_trading/psx_calendar.py`
- `winning_trader/reporting/__init__.py`
- `winning_trader/reporting/traceability.py`
- `winning_trader/reporting/paper_performance.py`
- `tests/paper_trading/test_psx_calendar.py`
- `tests/winning_trader/test_wtse_journal_and_dashboard.py`

## Files Modified
- `paper_trading/market_session.py`
- `dashboard.py`

## Tests
- `tests/paper_trading/test_psx_calendar.py`:
  - Friday session phase boundaries: 09:10 (pre-open closed), 09:16 (order matching closed), 10:00 (continuous open), 12:30 (prayer break closed), 14:20 (pre-open closed), 14:31 (order matching closed), 15:00 (continuous open), 16:31 (after close).
  - Gazetted holiday closures: Feb 5, Mar 23, May 1, May 28 (Youm-e-Takbeer), Aug 14, Nov 9, Dec 25, Jan 1, Jul 1, Eid/Ashura dates.
  - Tentative lunar vs confirmed status verification and unverified date fail-closed checks.
  - Crypto 24/7 continuous trading immunity.
- `tests/winning_trader/test_wtse_journal_and_dashboard.py`:
  - AST validation of dashboard controls: checkbox defaults to `False`, feature flag disabled state, disclaimer notice.
  - Traceability verification: SHA-256 persistent lineage across decision $\rightarrow$ signal $\rightarrow$ order $\rightarrow$ fill $\rightarrow$ unique position $\rightarrow$ PnL $\rightarrow$ journal $\rightarrow$ prediction.
  - Read-only store queries: verify zero file mutations during performance aggregation.

## Validation
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `pytest tests/paper_trading/test_psx_calendar.py tests/winning_trader/test_wtse_journal_and_dashboard.py -v`
- Subsystem and platform regression suites.

## Acceptance Criteria
- [x] AC-1: PSX Friday continuous morning session (09:17:00–12:00:00 PKT) and continuous afternoon session (14:32:00–16:30:00 PKT) are open (`reason="psx_session_open"`).
- [x] AC-2: PSX Friday pre-open (09:00:00–09:15:00, 14:15:00–14:30:00 PKT) and order matching (09:15:00–09:17:00, 14:30:00–14:32:00 PKT) reject continuous execution fail-closed with exact diagnostic reasons.
- [x] AC-3: PSX Friday prayer break (12:00:00–14:15:00 PKT) rejects execution with `reason="friday_prayer_break"`.
- [x] AC-4: Official PSX gazetted holidays (including May 28 Youm-e-Takbeer, Jan 1/Jul 1 bank closures, national holidays, and lunar circular dates) fail-closed with `reason="exchange_holiday:<name>"`.
- [x] AC-5: Unverified future dates or missing calendar years fail-closed with `reason="unverified_exchange_schedule"`.
- [x] AC-6: Persistent deterministic lineage uses stable SHA-256 digests (no Python `hash()`) and guarantees collision-free position IDs (`pos_{market}_{symbol}_{side}_{opened_fill_id}`).
- [x] AC-7: Streamlit dashboard provides opt-in paper trade toggle defaulting to `False`, disabled when `feature_flags.paper_trading_enabled` is false, and displays a prominent simulated performance disclaimer.
- [x] AC-8: Dashboard renders decision audit trail and equity performance in strictly read-only mode without storage mutations; full platform regression passes with zero architecture violations.

## Future Impact
- Establishes full operator visibility into forward simulated performance.
- Prepares the platform for empirical model calibration (`TASK-WTSE-008`) and walk-forward parameter stability evaluation.

## Completion Report
- Completed as `WTSE-007_COMPLETION_REPORT.md`. All acceptance criteria verified and passed.
