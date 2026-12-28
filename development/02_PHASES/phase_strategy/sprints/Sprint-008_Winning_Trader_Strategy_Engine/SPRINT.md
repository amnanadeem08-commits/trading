# Sprint-008 — Winning Trader Strategy Engine (Foundation)

## Goal

Deliver the foundational orchestration layer of the Winning Trader Strategy Engine (WTSE):
a regime-aware, risk-validated, multi-strategy ranking system that composes existing
`strategy_builder`, `signal_engine`, `risk`, and `backtesting` components into a
single deterministic decision pipeline. This sprint covers TASK-WTSE-001 only.

## Scope

- Market regime detection engine (concrete implementation; deterministic; fail-closed)
- Regime-suitability metadata extension on `StrategyContent` (additive only)
- Regime-to-strategy routing filter
- Configurable strategy ranking / scoring framework
- Concrete WTSE risk engine implementation (`WTSERiskEngine`) with position sizing,
  stop-loss distance, R:R validation, and exposure limit checks
- WTSE orchestrator entry point (`WinningTraderEngine`) composing all of the above
- Structured `WTSEDecision` output contract
- ML and NLP ports remain as stubs (production wire-up deferred to WTSE-002)
- Focused unit and integration tests
- Architecture boundary enforcement (import-linter)

## Dependencies

- Signal Engine V1.0 (accepted)
- Strategy Builder STRATEGY-001 (complete)
- Backtesting V1 (accepted)
- Paper Trading V1.2 (accepted)
- Prediction Validation VALIDATION-001..004 (complete)
- Shared `models`, `risk`, `decision` contracts

## Architecture Changes

- New additive `winning_trader/` package (or equivalent; must pass import-linter)
- `strategy_builder/contracts/strategy.py` — additive `regime_suitability` field only
- No changes to any accepted V1 / V1.2 / V1.0 engines
- No changes to frozen public APIs without ACP
- No new phase directory (placed in `phase_strategy` to respect existing `validate_tios.py`)

## Files Created

- `winning_trader/` package (regime detector, risk engine, ranker, orchestrator, contracts)
- `tests/winning_trader/` (unit and integration tests)
- `development/02_PHASES/phase_strategy/sprints/Sprint-008_Winning_Trader_Strategy_Engine/`

## Files Modified

- `strategy_builder/contracts/strategy.py` — additive `regime_suitability` field (ACP if frozen)
- `development/00_MASTER/TASK_INDEX.md` — add TASK-WTSE-001 to queue
- `development/00_MASTER/MASTER_ROADMAP.md` — add WTSE to Active Work queue
- TIOS status documents

## Tests

- Bullish / bearish / sideways / high-volatility / uncertain regime detection
- Regime detection with insufficient data → `UNCERTAIN`
- Strategy regime filter — eligible vs. ineligible
- Strategy ranking with configurable weights
- Position sizing (ATR-based and %-based)
- Stop-loss and take-profit distance calculation
- R:R ratio validation and rejection
- Exposure limit enforcement
- WTSE orchestrator end-to-end with deterministic synthetic data
- ML stub fallback behavior
- NLP stub fallback behavior
- Look-ahead bias protection test
- PSX market path
- Crypto Spot market path
- Backtesting adapter compatibility

## Validation

- Targeted `tests/winning_trader/` suite first
- Coverage ≥ 88% for `winning_trader/` package
- Architecture boundary check (`python scripts/validate_architecture.py`)
- Import-linter contracts
- Full TIOS gates: `validate_tios.py` and `sync_tios_status.py`

## Acceptance Criteria

- [x] Market regime detected deterministically for all supported enum values
- [x] `UNCERTAIN` returned when data is insufficient; no guess
- [x] Strategy filtering respects regime suitability; eligible strategies only ranked
- [x] Strategy ranking is configurable; weights documented in config; no arbitrary values
- [x] Concrete risk engine validates position size, stop distance, R:R, exposure
- [x] Risk rejection is explicit, explained, and recorded
- [x] WTSE orchestrator produces a valid `WTSEDecision` per request
- [x] ML and NLP remain as stubs with graceful unavailable fallback
- [x] No look-ahead bias; no future candle consumed
- [x] No live trading activated; no broker automation enabled
- [x] All new tests pass with deterministic synthetic data only
- [x] No existing tests broken
- [x] Coverage gate ≥ 88% maintained
- [x] TIOS documents synchronized; `validate_tios.py` PASSED

## Future Impact

- TASK-WTSE-002: ML inference wire-up (concrete `MLPredictionProvider`), NLP/sentiment
- TASK-WTSE-003: API endpoints and dashboard panel integration
- TASK-WTSE-004: Urdu-English NLP (optional, requires validated dataset)

## Completion Report

Completed. See `WTSE-001_COMPLETION_REPORT.md`, `WTSE-002_COMPLETION_REPORT.md`, and `WTSE-003_COMPLETION_REPORT.md`.
