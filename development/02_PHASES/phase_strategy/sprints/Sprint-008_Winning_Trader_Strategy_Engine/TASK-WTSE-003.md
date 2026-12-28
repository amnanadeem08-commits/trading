# TASK-WTSE-003 — WTSE API Endpoints & Dashboard Panel Integration

## Sprint

Sprint-008 — Winning Trader Strategy Engine (Phase 3: Presentation & UI Integration)

## Goal

Expose the Winning Trader Strategy Engine (WTSE) multi-factor decision pipeline, regime detection, risk gating, and ML/NLP status indicators through structured, production-ready FastAPI REST endpoints and an interactive Streamlit workspace in `dashboard.py`. This gives operators and automated services full visibility into WTSE analysis, strategy rankings, and risk assessments while strictly preserving fail-closed isolation from live trading and broker order execution.

## Scope

### 1. API Schemas & Runtime
- `api/schemas.py` — Add WTSE data transfer contracts:
  - `WTSEAnalyzeRequest`: `symbol`, `market`, `timeframe`, `available_capital`, optional `candles`, optional `headlines`, optional `as_of`.
  - `WTSERankedCandidateSchema`: strategy name, composite score, components, outcome, rejection reason.
  - `WTSEDecisionResponse`: decision ID, symbol, market, timestamp, regime, decision state, strategy ID, entry price, stop loss, take profit, R:R, position size, confidence, risk verdict, ML status, NLP status, ranked candidates, explanation.
  - `WTSEStatusResponse`: engine readiness, registered strategies count, default risk parameters, provider lifecycle statuses.
  - `WTSEStrategyItemSchema`: strategy ID, name, version, market, supported timeframes, regime tags.
- `api/runtime.py` — Add WTSE runtime adapter functions:
  - `get_wtse_status_payload()`
  - `get_wtse_strategies_payload()`
  - `get_wtse_analyze_payload(request_data)`
  - Seamlessly initializes default `WinningTraderEngine` with concrete ML/NLP providers, registered sample strategies, and prediction store.

### 2. FastAPI Endpoints
- `api/app.py` — Register authenticated REST endpoints:
  - `GET /api/wtse/status`: Health and readiness of WTSE engine and providers.
  - `GET /api/wtse/strategies`: Catalog of registered strategies and regime compatibility.
  - `POST /api/wtse/analyze`: Run deterministic analysis and return explainable decision.

### 3. Streamlit Dashboard Workspace
- `dashboard.py` — Add `PAGE_WTSE = "Winning Trader Engine"` to navigation:
  - Interactive symbol, market (`binance_spot`, `psx`), timeframe, and capital selectors.
  - Optional custom headlines input for financial sentiment scoring.
  - Metric summary cards: Regime, Decision State, Composite Score, Risk Verdict.
  - Provider Status badges: ML lifecycle state (`AVAILABLE`, `UNAVAILABLE`) and NLP sentiment state (`AVAILABLE`, `NO_NEWS`).
  - Multi-Factor Component breakdown showing weighted contributions.
  - Ranked Candidate Strategies data table.
  - Clean error containment and graceful offline fallback display.

## Out of Scope

- Live trading or automated broker order execution (platform remains in paper/simulation mode).
- Modifying the 34 hash-protected YAML configuration files in `config/`.
- Background daemons, polling sleep loops, or scheduled workers.
- Autonomous online model retraining or continuous weights adaptation.
- Modifying frozen public APIs without required ACP.

## Dependencies

- `winning_trader` package (`WinningTraderEngine`, `WTSERiskEngine`, `StrategyRanker`, `RegimeDetector`, `RegimeRouter`, `ConcreteMLPredictionProvider`, `ConcreteNLPSentimentProvider`).
- `api` package (`FastAPI`, `app.py`, `runtime.py`, `schemas.py`).
- `dashboard.py` Streamlit presentation layer.
- `prediction_validation` package (`FilePredictionValidationStore`).

## Architecture Impact

- Preserves all 34 import-linter boundary contracts.
- `api` and `dashboard` belong to `PRESENTATION_PACKAGES` and may import `winning_trader`.
- `winning_trader` remains strictly isolated and never imports `api` or `dashboard`.

## Implementation Notes

- Use `from __future__ import annotations` across all modified files.
- Extend `PlatformModel` for all Pydantic request and response schemas in `api/schemas.py`.
- Strict latency budget: API responses $\le 200\text{ms}$ for cached/snapshot payloads; $\le 500\text{ms}$ for on-demand analysis.
- Clean error containment: invalid symbol or malformed requests return structured 400/422 responses without server 500 crashes.
- Fail-closed isolation: no live order placement or broker connector invocation from any API route or dashboard panel.

## Files Expected

### New Components
- `tests/api/test_wtse_api.py`
- `tests/winning_trader/test_wtse_dashboard.py`

### Modified Components
- `api/schemas.py` (add WTSE Pydantic schemas)
- `api/runtime.py` (add WTSE runtime execution helpers)
- `api/app.py` (register `/api/wtse/status`, `/api/wtse/strategies`, `/api/wtse/analyze` routes)
- `dashboard.py` (register `PAGE_WTSE` and add `render_wtse_page()`)

## Tests Required

| ID | Description | Category |
|---|---|---|
| T01 | `GET /api/wtse/status` returns valid 200 payload with engine readiness and provider states | Unit |
| T02 | `GET /api/wtse/strategies` returns catalog of registered strategies and regime tags | Unit |
| T03 | `POST /api/wtse/analyze` with valid payload returns 200 with structured `WTSEDecisionResponse` | Integration |
| T04 | `POST /api/wtse/analyze` with empty candles/data falls back to safe WAIT decision | Unit |
| T05 | `POST /api/wtse/analyze` with malformed JSON or invalid types returns 422 Unprocessable Entity | Unit |
| T06 | Provider lifecycle states (`AVAILABLE`, `UNAVAILABLE`, `NO_NEWS`) correctly reflected in API response | Unit |
| T07 | Dashboard `PAGE_WTSE` workspace renders with correct layout elements and metric cards | Unit |
| T08 | Zero regression across existing WTSE test suite (47/47 pass) | Regression |
| T09 | Zero regression across existing prediction validation test suite (48/48 pass) | Regression |
| T10 | Zero regression across existing platform test suites (158/158 pass) | Regression |

## Validation Gates

1. `pytest tests/api/test_wtse_api.py tests/winning_trader/test_wtse_dashboard.py -v` — all new tests pass.
2. `pytest tests/winning_trader/ -v` — all 47 WTSE tests pass.
3. `pytest tests/prediction_validation/ tests/integration/ -v` — all 48 validation tests pass.
4. `python scripts/validate_architecture.py` — 0 violations across all 922+ scanned files.
5. `python scripts/validate_configuration.py` — all 34 YAML files match registered checksums.
6. `python scripts/sync_tios_status.py`
7. `python scripts/validate_tios.py` — 0 errors.

## Acceptance Criteria

- [x] `api/schemas.py` defines type-safe Pydantic request and response schemas for WTSE
- [x] `api/runtime.py` provides cached/safe orchestrator execution wrappers
- [x] `GET /api/wtse/status` returns engine metadata and provider lifecycle states
- [x] `GET /api/wtse/strategies` returns catalog of registered strategies and regime tags
- [x] `POST /api/wtse/analyze` executes multi-factor analysis and returns explainable decision
- [x] `dashboard.py` integrates `Winning Trader Engine` workspace with regime, score, and ranking visualizations
- [x] Provider availability states (`AVAILABLE`, `UNAVAILABLE`, `NO_NEWS`) and graceful fallbacks are clearly indicated in API and UI
- [x] Fail-closed error containment: invalid inputs return structured HTTP 422/400 errors without server 500 crashes
- [x] Zero live order execution, zero broker integration, zero daemon threads
- [x] Dedicated API and dashboard tests pass with 0 failures
- [x] Zero regression across 253 existing platform tests
- [x] `validate_architecture.py`, `validate_configuration.py`, and `validate_tios.py` pass with 0 errors

## Status

done

## Completion Notes

Completed and validated on 2026-11-08:
- Direct handler test suite `tests/api/test_wtse_api.py` passed (7/7 tests passed in 5.14s).
- AST/source analysis test suite `tests/winning_trader/test_wtse_dashboard.py` passed (2/2 tests passed in 6.17s).
- WTSE test suite `tests/winning_trader/` passed (49/49 tests passed in 11.61s).
- Platform regression suites passed (48/48 prediction validation, 158/158 strategy/signal/risk). Total platform tests: 262 passed.
- Architecture validation passed: 922 files scanned, 0 violations.
- Configuration validation passed: 34 YAML files verified against registered checksums.
- Fail-closed isolation, zero live trading, and zero broker execution strictly enforced.
