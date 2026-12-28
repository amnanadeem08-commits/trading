# TASK-WTSE-006 — WTSE Paper Trading Adapter & Forward Execution Bridge

## Sprint

Sprint-011 — WTSE Paper Trading & Forward Execution

## Goal

Build a deterministic, fail-closed paper trading adapter bridging `WinningTraderEngine` multi-factor decisions into the platform's certified V1.2 `PaperTradingOrchestrator` and `FilePaperTradingStore`. Enable operators and automated workflows to execute simulated forward trades for eligible WTSE decisions across crypto and PSX markets with strict risk gating, market session enforcement, and zero capital risk.

## Scope

### 1. WTSE Paper Trading Adapter & Signal Translation Layer
- Create `winning_trader/adapters/paper_trading.py`:
  - `auto_paper_trade_wtse_decision(decision: WTSEDecision, ...)`: Translates `WTSEDecision` into `ExplainableSignal` using `wtse_decision_to_signal()` and executes simulated fill against `PaperTradingOrchestrator` and `FilePaperTradingStore`.
  - `auto_paper_trade_wtse_decisions(decisions: Sequence[WTSEDecision], ...)`: Batch forward execution.
  - `WTSEPaperTradingAdapter`: High-level service wrapper providing execution, portfolio state queries, and open position inspection.
  - Feature-flag gating: verify `feature_flags.paper_trading_enabled` (default `False`); safely bypass when disabled.
  - Market session gating: invoke `validate_market_session(market_id, timestamp)`; enforce PSX trading hours and allow crypto 24/7; reject out-of-session signals.
  - Unsupported market handling: fail-closed on PMEX (log informational message; do not execute).
  - Idempotency & deduplication: deterministically key paper orders and sessions by `decision.decision_id`; reject duplicates in `FilePaperTradingStore`.
  - Risk gate verification: evaluate `PaperRiskGate` before fill; enforce WTSE's ATR stop distance and position size limits.
  - Transactional execution: acquire cross-process advisory lock on `FilePaperTradingStore` during fill execution and ledger update.
  - Dual Forward Logging: optionally record the underlying prediction into `FilePredictionValidationStore` (`auto_log_wtse_decision`) for horizon-based accuracy tracking when explicitly enabled.

### 2. API Runtime Integration
- Update `api/runtime.py`:
  - Add additive optional parameter `paper_trade: bool = False` to `analyze_wtse_endpoint()`.
  - If enabled and `feature_flags.paper_trading_enabled` is active, forward the analyzed decision to `auto_paper_trade_wtse_decision()`.
  - Return simulated execution details (`paper_trade: {status, order_id, fill_id, fill_price, filled_quantity, reasons}`) in the response envelope.

### 3. Comprehensive Test Suite
- Create `tests/winning_trader/test_wtse_paper_trading.py`:
  - 10 deterministic test cases covering unit translation, feature-flag gating, market session validation, PMEX rejection, idempotency, ledger updates, risk gate blocking, prediction auto-logging, and API runtime wire-up.

## Out of Scope

- Live trading or broker connector execution (`LIVE_TRADING_ENABLED=False` strictly enforced).
- Modifying frozen `paper_trading` contracts (`PaperOrderRequest`, `PaperFillResult`, `PaperPortfolioState`, etc.).
- Modifying the 34 hash-protected YAML configuration files in `config/`.
- Introducing background daemons, polling loops, or asynchronous task schedulers.
- Autonomous online model retraining or continuous parameter adaptation during simulation.
- Accessing `D:\excelMVP`.

## Dependencies

- `winning_trader` package (`WinningTraderEngine`, `WTSEDecision`, `wtse_decision_to_signal`).
- `paper_trading` package (`PaperTradingOrchestrator`, `FilePaperTradingStore`, `SimulatedFillExecutor`, `validate_market_session`).
- `prediction_validation` package (`FilePredictionValidationStore`, `bridge_signal_to_predictions`).
- `config/settings.py` (`AppSettings.paper_trading`).

## Architecture Impact

- Preserves unidirectional dependency layering:
  - Additive adapter placed under `winning_trader/adapters/paper_trading.py`.
  - Presentation packages (`api`, `dashboard`) may import `winning_trader` and its paper trading adapter; `winning_trader` never imports presentation packages.
  - Zero violation of import-linter rules across all 926+ scanned files.

## Implementation Notes

- Use `from __future__ import annotations` across all created files.
- **Fail-Closed Feature-Flag Gating:** Paper trading execution must be strictly gated by `feature_flags.paper_trading_enabled` (or explicit parameter override). If disabled, `auto_paper_trade_wtse_decision` returns an empty or disabled status without touching disk.
- **Strict Market Session Gating:** PSX market sessions are validated via `validate_market_session()`. Out-of-session orders are rejected. Crypto markets are 24/7. PMEX markets are rejected as unsupported.
- **Deduplication:** Orders and sessions are deterministically keyed by `decision.decision_id` (`sess_paper_wtse_{decision_id}`). If an order already exists for that signal in `FilePaperTradingStore`, duplicate execution is skipped.
- **Position Sizing & Risk Gate:** WTSE ATR-based position size is passed as the order quantity. The pre-fill paper risk gate is verified before simulated fill execution.
- **Transactional Store Locking:** Cross-process advisory lock on `FilePaperTradingStore` is acquired during order, fill, position, and journal recording.
- **Dual Prediction Logging:** When explicitly requested, `auto_log_wtse_decision` maps the signal into `PredictionRecord` across standard horizons and persists to `FilePredictionValidationStore`.

## Files Expected

### New Components
- `winning_trader/adapters/paper_trading.py`
- `tests/winning_trader/test_wtse_paper_trading.py`

### Modified Components
- `winning_trader/adapters/__init__.py`
- `winning_trader/adapters/backtesting.py`
- `api/runtime.py`

## Tests Required

| ID | Description | Category |
|---|---|---|
| T01 | Feature-flag gating: disabled by default; returns empty/disabled status without store mutation | Unit |
| T02 | Directional BUY decision executed into `FilePaperTradingStore` with valid fill, order, and position | Unit |
| T03 | Directional SELL decision closes open long position and computes realized PnL correctly | Unit |
| T04 | Non-directional WAIT/HOLD decisions safely skipped without creating paper orders | Unit |
| T05 | PSX market session gate strictly enforced: rejected when session closed, allowed when open | Unit |
| T06 | Crypto market verified as 24/7 eligible; simulated fill executes regardless of hour | Unit |
| T07 | PMEX market execution rejected fail-closed with structured logging | Unit |
| T08 | Deterministic idempotency: duplicate `decision_id` rejected; no duplicate order or fill created | Integration |
| T09 | Dual prediction auto-logging: records `PredictionRecord` into `FilePredictionValidationStore` when requested | Integration |
| T10 | API `/api/v1/wtse/analyze` endpoint wires `paper_trade: true` flag and returns execution result in payload | Integration |

## Validation Gates

1. `pytest tests/winning_trader/test_wtse_paper_trading.py -v` — all new adapter tests pass.
2. `pytest tests/winning_trader/ tests/paper_trading/ -v` — all WTSE and paper trading subsystem tests pass.
3. Full platform regression suite passes with 0 failures.
4. `python scripts/validate_architecture.py` — 0 violations across 926+ files.
5. `python scripts/validate_configuration.py` — all 34 YAML files match registered SHA-256 hashes.
6. `python scripts/sync_tios_status.py`
7. `python scripts/validate_tios.py` — 0 errors.

## Acceptance Criteria

- [x] `auto_paper_trade_wtse_decision()` and `WTSEPaperTradingAdapter` implemented in `winning_trader/adapters/paper_trading.py`
- [x] Feature-flag gating enforces safe disabled default (`feature_flags.paper_trading_enabled`)
- [x] PSX market session gating strictly enforced (rejected when closed, filled when open)
- [x] Crypto markets verified as 24/7 eligible
- [x] PMEX market execution rejected fail-closed with structured logging
- [x] Deterministic idempotency verified: duplicate `decision_id` values do not produce duplicate paper orders
- [x] Simulated fills correctly update cash, positions, and realize PnL on SELL orders
- [x] Dual prediction auto-logging records predictions to `FilePredictionValidationStore` when explicitly enabled
- [x] API endpoint `/api/v1/wtse/analyze` supports optional `paper_trade: bool = False` parameter and returns execution results
- [x] Dedicated unit and integration tests pass with 100% pass rate
- [x] Zero regression across 315+ existing platform tests
- [x] All validation gates (`validate_architecture.py`, `validate_configuration.py`, `validate_tios.py`) pass

## Status

done

## Completion Notes

Formally completed and validated on 2026-11-08. All 10 dedicated tests passed in 18.55s. 236 subsystem tests passed across `winning_trader` (69) and `paper_trading` (167). 492 total platform regression tests passed across API, prediction validation, strategy, signal, risk, and backtesting suites. Architecture validation scanned 927 files with 0 violations. Configuration hash validation verified all 34 YAML files. Comprehensive completion report recorded in `WTSE-006_COMPLETION_REPORT.md`.
