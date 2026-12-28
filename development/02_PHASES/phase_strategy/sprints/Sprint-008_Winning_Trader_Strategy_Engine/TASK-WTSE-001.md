# TASK-WTSE-001 — Winning Trader Strategy Engine Foundation

## Sprint

Sprint-008 — Winning Trader Strategy Engine (Foundation)

## Goal

Implement the foundational layer of the Winning Trader Strategy Engine: a regime-aware,
risk-validated, multi-strategy ranking and decision orchestration pipeline. This task
composes existing `strategy_builder`, `signal_engine`, `risk`, and `backtesting`
components. It does NOT activate live trading, broker automation, or automatic execution.

## Scope

### Market Regime Detection

- `winning_trader/regime/detector.py` — concrete `RegimeDetector` class
- `winning_trader/regime/regime_state.py` — `MarketRegime` enum:
  `BULLISH`, `BEARISH`, `SIDEWAYS`, `HIGH_VOLATILITY`, `BREAKOUT`, `UNCERTAIN`
- Regime derived from: EMA relationship (20/50), ADX threshold, ATR relative to SMA,
  RSI level, volume trend vs. average
- Deterministic; no ML required; fail-closed: insufficient data → `UNCERTAIN`
- PSX and Crypto Spot paths both supported via market-agnostic indicator inputs
- Reuses `strategy_builder/indicators/calculator.py` and/or
  `signal_engine/indicators/technical.py`; no new indicator library

### Strategy Regime Routing

- `winning_trader/routing/regime_router.py` — filters registered strategies by regime
- Requires additive `regime_suitability: tuple[str, ...]` field on `StrategyContent`
  (architecture review required before modifying frozen contract)
- Returns only strategies eligible for the current regime

### Strategy Ranking

- `winning_trader/ranking/ranker.py` — `StrategyRanker` class
- Scoring factors (all configurable via YAML; no hardcoded weights):
  - Regime compatibility score (binary pass/fail gate first)
  - Historical R:R (if backtest data available; else neutral)
  - Signal confidence from evaluator
  - Risk assessment verdict
- Returns `RankedStrategy` list ordered by composite score
- Rejects any strategy scoring below minimum threshold

### Concrete Risk Engine

- `winning_trader/risk/wtse_risk_engine.py` — `WTSERiskEngine(RiskEngine)`
- Implements `assess(context: RiskContext) -> RiskResult`
- Position sizing: `risk_amount = capital × risk_pct`; `size = risk_amount / sl_distance`
  where `sl_distance` is ATR-multiple or %-based from strategy's `stop_loss_rule`
- Validates: minimum size, maximum position, available capital, existing exposure, R:R ≥ minimum
- If any constraint violated: `RiskVerdictStatus.REJECTED` + explicit rejection reason
- Configuration driven: reads from existing config system; no hardcoded risk percentages

### WTSE Orchestrator

- `winning_trader/engine/winning_trader_engine.py` — `WinningTraderEngine`
- Sequence: regime detection → strategy candidate filter → strategy evaluation
  (existing evaluator) → risk assessment → ranking → signal assembly → decision
- `winning_trader/contracts/decision.py` — `WTSEDecision` output contract:
  symbol, market, timestamp, regime, strategy_id, decision_state, entry_ref, sl_ref,
  tp_ref, rr_ratio, position_size, confidence, risk_verdict, rejection_reasons,
  ml_status (stub), nlp_status (stub), explanation, data_quality_ok
- ML and NLP slots present in output but populated with stub/unavailable status
- Uses existing `prediction_validation` service to record decisions
- Fail-closed: any unhandled exception → `DecisionState.WAIT` + logged explanation

### Stubs (Explicit, Not Silent)

- `winning_trader/ml/ml_provider_stub.py` — returns `MLStatus.UNAVAILABLE`; no fabrication
- `winning_trader/nlp/nlp_provider_stub.py` — returns `NLPStatus.UNAVAILABLE`; no fabrication

## Out of Scope

- ML model training, retraining, or online learning
- FinBERT or any NLP model (deferred to WTSE-002)
- Production ML inference wire-up (deferred to WTSE-002)
- API endpoint additions (deferred to WTSE-003)
- Streamlit dashboard changes (deferred to WTSE-003)
- Urdu-English NLP (deferred indefinitely; requires labeled dataset)
- Live order execution, broker integration, or automatic trading
- Short selling (SELL signal = exit existing long only)
- Futures, leverage, or margin
- Modifying accepted V1 engines (backtesting, paper trading, signal engine)
- Modifying frozen public contracts without ACP

## Dependencies

- Signal Engine V1.0 (accepted) — `signal_engine/assembly/assembler.py`,
  `signal_engine/validation/validator.py`
- Strategy Builder STRATEGY-001 (complete) — `strategy_builder/evaluation/evaluator.py`,
  `strategy_builder/indicators/calculator.py`, `strategy_builder/contracts/`
- Backtesting V1 (accepted) — `backtesting/engine/runner.py`,
  `strategy_builder/adapters/backtesting.py`
- Paper Trading V1.2 (accepted) — `paper_trading/orchestration/orchestrator.py`
- Prediction Validation VALIDATION-001..004 (complete) — `prediction_validation/engine/service.py`
- Risk abstract contracts — `risk/engine/risk_engine.py`, `models/risk.py`
- Shared models — `models/decision.py`, `models/prediction.py`, `models/signal.py`
- Configuration system — `config/settings.py` and existing config loader

## Architecture Impact

- New additive `winning_trader/` package
- Must not import: `execution`, `connectors`, `backtesting` (except via adapters),
  `paper_trading`, `research`; enforced by import-linter
- `strategy_builder/contracts/strategy.py` modification requires ACP review if frozen;
  alternatively, regime suitability stored externally in a YAML registry
- All new code follows existing project conventions (Pydantic models, type hints,
  structured logging, dependency injection)

## Implementation Notes

- Use `from __future__ import annotations` on all new files
- All new models extend `models.common.PlatformModel`
- Logging via existing `platform_logging` package
- Config via existing `config/settings.py` patterns; no hardcoded values
- No `random` module; all test fixtures deterministic using fixed seeds or literal values
- Decision output must distinguish: BUY candidate, SELL/EXIT candidate, HOLD, NO TRADE,
  REJECTED SIGNAL — using existing `DecisionState` enum where possible
- SELL signal = "exit existing position" only; no short-selling permission
- Crypto Spot: spot-only; no leverage inferred from PMEX connector

## Files Expected

**New package:**
- `winning_trader/__init__.py`
- `winning_trader/regime/detector.py`, `regime_state.py`, `__init__.py`
- `winning_trader/routing/regime_router.py`, `__init__.py`
- `winning_trader/ranking/ranker.py`, `ranked_strategy.py`, `__init__.py`
- `winning_trader/risk/wtse_risk_engine.py`, `__init__.py`
- `winning_trader/ml/ml_provider_stub.py`, `__init__.py`
- `winning_trader/nlp/nlp_provider_stub.py`, `__init__.py`
- `winning_trader/contracts/decision.py`, `__init__.py`
- `winning_trader/engine/winning_trader_engine.py`, `__init__.py`
- `winning_trader/exceptions.py`
- `winning_trader/py.typed`

**Tests:**
- `tests/winning_trader/__init__.py`
- `tests/winning_trader/test_regime_detector.py`
- `tests/winning_trader/test_regime_router.py`
- `tests/winning_trader/test_strategy_ranker.py`
- `tests/winning_trader/test_wtse_risk_engine.py`
- `tests/winning_trader/test_winning_trader_engine.py`
- `tests/winning_trader/test_stubs.py`
- `tests/winning_trader/fixtures.py`

**Config:**
- `config/winning_trader.yaml` (regime thresholds, ranker weights, risk parameters)

**Modified (additive):**
- `strategy_builder/contracts/strategy.py` — `regime_suitability` field (additive; ACP required if frozen API)
- `pyproject.toml` — register `winning_trader` package, tests, coverage, mypy, import-linter
- `development/00_MASTER/TASK_INDEX.md` — TASK-WTSE-001 added to queue
- `development/00_MASTER/MASTER_ROADMAP.md` — WTSE initiative added to Active Work

## Tests Required

| ID | Description | Category |
|----|-------------|----------|
| T01 | Bullish regime detected from EMA cross + ADX above threshold | Unit |
| T02 | Bearish regime detected correctly | Unit |
| T03 | Sideways regime from ADX below threshold + RSI mid-range | Unit |
| T04 | High-volatility regime from elevated ATR | Unit |
| T05 | Insufficient OHLCV data → `UNCERTAIN` returned | Unit |
| T06 | Stale data input → `UNCERTAIN` returned | Unit |
| T07 | Regime router filters to eligible strategies only | Unit |
| T08 | Regime router returns empty list when no strategies eligible | Unit |
| T09 | Ranker orders strategies by composite score | Unit |
| T10 | Ranker rejects all strategies below minimum threshold | Unit |
| T11 | Ranker weight config is read from YAML; no hardcoded values | Unit |
| T12 | WTSERiskEngine approves valid ATR-based position sizing | Unit |
| T13 | WTSERiskEngine rejects when R:R below minimum | Unit |
| T14 | WTSERiskEngine rejects when exposure limit exceeded | Unit |
| T15 | WTSERiskEngine rejects when capital insufficient for minimum size | Unit |
| T16 | WTSERiskEngine rejection reason is explicit and non-empty | Unit |
| T17 | ML stub returns UNAVAILABLE without fabricated confidence | Unit |
| T18 | NLP stub returns UNAVAILABLE without fabricated sentiment | Unit |
| T19 | WTSE orchestrator E2E — BUY candidate produced for bullish input | Integration |
| T20 | WTSE orchestrator E2E — NO TRADE when no eligible strategies | Integration |
| T21 | WTSE orchestrator E2E — REJECTED when risk gate fails | Integration |
| T22 | PSX market path produces valid decision | Integration |
| T23 | Crypto Spot market path produces valid decision | Integration |
| T24 | No future candle consumed — look-ahead bias protection | Unit |
| T25 | Decision output recorded via prediction_validation service | Integration |
| T26 | Unhandled exception → WAIT decision + logged; no crash | Unit |
| T27 | Existing strategy_builder tests unaffected | Regression |
| T28 | Existing signal_engine tests unaffected | Regression |
| T29 | Architecture import-linter boundaries respected | Architecture |

## Validation Gates

1. `pytest tests/winning_trader/ -v` — all 29 tests pass
2. `pytest tests/winning_trader/ --cov=winning_trader --cov-fail-under=88`
3. `python scripts/validate_architecture.py`
4. Import-linter: `lint-imports`
5. `python scripts/validate_tios.py` — PASSED
6. `python scripts/sync_tios_status.py`
7. `python scripts/validate_tios.py` — re-validate after sync

## Acceptance Criteria

- [x] `MarketRegime` enum covers BULLISH, BEARISH, SIDEWAYS, HIGH_VOLATILITY, BREAKOUT, UNCERTAIN
- [x] `RegimeDetector` is deterministic and fail-closed; `UNCERTAIN` on insufficient data
- [x] Strategy regime routing correctly filters eligible vs. ineligible strategies
- [x] `StrategyRanker` scoring weights are configurable via YAML; no hardcoded values
- [x] Strategies below minimum threshold are explicitly rejected with reasons
- [x] `WTSERiskEngine` implements position sizing, stop distance, R:R check, exposure limit
- [x] Risk rejection is explicit, explained, and recorded; no silent bypass
- [x] `WTSEDecision` output contract covers all required fields
- [x] ML and NLP slots return `UNAVAILABLE` from stubs; no fabricated values
- [x] `WinningTraderEngine` orchestrator composes regime → routing → evaluation → risk → ranking → assembly
- [x] No look-ahead bias; `candle_feed` chronological guarantee preserved
- [x] No live trading; no broker automation; execution flags unchanged
- [x] All 29 new tests pass with deterministic synthetic data
- [x] Zero existing tests broken by changes
- [x] Coverage ≥ 88% maintained across the platform
- [x] `validate_tios.py` PASSED after sync

## Status

done

## Completion Notes

Completed on 2026-11-08.
- Implemented `winning_trader` package with full deterministic regime detection, regime routing, multi-factor ranking, concrete risk engine, prediction store integration, and ML/NLP explicit stubs.
- 32/32 tests passing in `tests/winning_trader/`.
- 113/113 regression tests passing in `strategy_builder` and `signal_engine`.
- 45/45 regression tests passing in `risk`.
- Architecture validator passed with 0 violations (914 files scanned).
- Configuration validator passed with 34 protected files intact.
- TIOS synchronization and validation passed with 0 warnings, 0 errors.
