# TASK-WTSE-002 — ML Inference Wire-Up & Financial NLP Sentiment Provider

## Sprint

Sprint-008 — Winning Trader Strategy Engine (Phase 2: ML Inference & Financial NLP Wire-Up)  
*(Governance note: Tracks as Sprint-008 follow-up per MASTER_ROADMAP.md; may formally activate under Sprint-008 Phase 2 or Sprint-010 per user authorization).*

## Goal

Provide production-ready, fail-closed, explainable concrete implementations of `MLPredictionProvider` and `NLPSentimentProvider` to replace the foundational stubs (`MLProviderStub` and `NLPProviderStub`) introduced in TASK-WTSE-001. The concrete providers connect the Winning Trader Strategy Engine (`WinningTraderEngine`) to the platform's existing machine learning inference runtime (`ml.inference.predictor`, `ml.models`, `ml.features.feature_pipeline`) and financial sentiment evaluation models, enabling multi-factor strategy ranking with dynamic ML confidence modulation and financial news confirmation, with zero prediction fabrication and strict graceful degradation when models or news feeds are unavailable.

## Scope

### 1. Concrete ML Inference Provider
- `winning_trader/ml/concrete_ml_provider.py` — `ConcreteMLPredictionProvider`
- Implements the `MLPredictionProvider` protocol.
- Integrates with the platform's `Predictor` and `MLModel` interfaces (`ml.inference.predictor.InMemoryPredictor`, `ml.models.tabular_baseline.TabularBaselineModel`).
- Ingests chronological market candles, constructs normalized feature vectors via existing `ml.features` pipelines, and generates directional probability distributions (`BUY`, `SELL`, `HOLD`) with calibrated confidence scores.
- Strict lifecycle states: `AVAILABLE`, `UNAVAILABLE`, `DISABLED`, `STALE`.
- **Zero Fabrication:** If model weights or checkpoints are missing, uncalibrated, or feature calculation fails, returns `MLStatus.UNAVAILABLE` with `confidence=None`.
- **Look-Ahead Bias Protection:** Restricts feature generation strictly to candles with `timestamp <= as_of`.

### 2. Concrete Financial NLP Sentiment Provider
- `winning_trader/nlp/concrete_nlp_provider.py` — `ConcreteNLPSentimentProvider`
- Implements the `NLPSentimentProvider` protocol.
- Evaluates financial headlines, market summaries, and commentary using deterministic financial lexicon / FinBERT-compatible inference adapter.
- Emits continuous sentiment polarity in range `[-1.0, +1.0]` and categorical classifications: `BULLISH`, `BEARISH`, `NEUTRAL`.
- Strict lifecycle states: `AVAILABLE`, `UNAVAILABLE`, `DISABLED`, `NO_NEWS`.
- **Fail-Closed:** When no headlines are available for a symbol, safely returns `NLPStatus.NO_NEWS` with `sentiment_score=None`. On provider errors, returns `NLPStatus.UNAVAILABLE`. Never fabricates sentiment scores.

### 3. Multi-Factor Strategy Ranking Enhancement
- `winning_trader/ranking/ranker.py` — Extend `StrategyRanker.score_candidate()`
- Incorporates ML directional probability and NLP sentiment confirmation into candidate composite ranking scores:
  - **ML Confirmation:** If ML directional prediction agrees with candidate strategy outcome, applies confidence boost; if ML strongly contradicts, applies confidence penalty.
  - **Sentiment Confirmation:** If financial news sentiment confirms strategy direction, boosts candidate ranking; if sentiment is strongly contrary, dampens candidate ranking.
- **Graceful Fallback:** When ML or NLP is `UNAVAILABLE`, `DISABLED`, or `NO_NEWS`, ranker dynamically renormalizes component weights to pure rule-based factors (`regime_compatibility`, `reward_to_risk`, `signal_confidence`, `risk_assessment`), matching WTSE-001 output exactly with zero penalty for missing external models.

### 4. End-to-End Decision & Validation Pipeline Integration
- Wire concrete providers into `WinningTraderEngine(ml_provider=..., nlp_provider=...)`.
- Propagate rich `MLPredictionPayload` and `NLPSentimentPayload` metadata into `WTSEDecision`.
- Record generated predictions into `FilePredictionValidationStore`.
- Verify performance tracking via `BatchValidationOrchestrator` and `ValidationScorecardGenerator` (`TASK-VALIDATION-005`), comparing directional accuracy and Brier calibration score between ML-augmented and baseline rule-only strategies.

## Out of Scope

- Live trading or automated broker order execution (platform remains in paper/simulation mode).
- Autonomous online model retraining, continuous weights updating, or self-modifying strategy rules.
- Modifying the 34 hash-protected YAML configuration files in `config/`.
- External commercial cloud API dependencies or unvetted remote endpoints (must operate with local, deterministic, or mockable offline providers).
- Modifying frozen public APIs without required ACP.
- UI / Streamlit dashboard development (deferred to TASK-WTSE-003).

## Dependencies

- `winning_trader` foundation (`WinningTraderEngine`, `WTSERiskEngine`, `StrategyRanker`, `RegimeDetector`, `RegimeRouter`, `WTSEDecision`).
- `ml` package (`ml.inference.predictor`, `ml.models`, `ml.features.feature_pipeline`).
- `prediction_validation` package (`FilePredictionValidationStore`, `BatchValidationOrchestrator`, `ValidationScorecardGenerator`).
- `models.common` (`PlatformModel`, `UTCDateTime`, `utc_now`).
- `models.prediction` (`SignalDirection`).

## Architecture Impact

- Preserves all 34 import-linter boundary contracts.
- `winning_trader` may import `ml` and `models`; strictly forbids importing `execution`, `connectors`, `dashboard`, `api`, `research`.
- Fully backwards-compatible with `WTSEDecision` contract and existing strategy definitions.

## Implementation Notes

- Use `from __future__ import annotations` across all new modules.
- Extend `PlatformModel` for all contracts, requests, and payloads.
- Strict latency budget: ML inference $\le 50\text{ms}$ per symbol; NLP sentiment $\le 100\text{ms}$ per symbol.
- Memory and compute budget: Lightweight CPU-executable models; no GPU/CUDA requirements mandatory.
- Deterministic synthetic fixtures for all automated tests; zero random generation.

## Files Expected

### New Components
- `winning_trader/ml/concrete_ml_provider.py`
- `winning_trader/ml/contracts.py`
- `winning_trader/nlp/concrete_nlp_provider.py`
- `winning_trader/nlp/contracts.py`
- `tests/winning_trader/test_concrete_ml_provider.py`
- `tests/winning_trader/test_concrete_nlp_provider.py`
- `tests/winning_trader/test_wtse_ml_nlp_integration.py`

### Modified Components
- `winning_trader/ranking/ranker.py` (multi-factor weights extension with dynamic fallback normalization)
- `winning_trader/engine/winning_trader_engine.py` (propagate provider outputs into candidate ranking and decision metadata)
- `winning_trader/__init__.py` (export concrete provider interfaces)

## Tests Required

| ID | Description | Category |
|---|---|---|
| T01 | Concrete ML provider generates directional predictions with valid model checkpoint | Unit |
| T02 | Concrete ML provider returns `UNAVAILABLE` when model checkpoint is missing | Unit |
| T03 | Concrete ML provider returns `UNAVAILABLE` when input candles are insufficient | Unit |
| T04 | Strict look-ahead bias protection: ML features compute only from candles $\le \text{as\_of}$ | Unit |
| T05 | Safe error containment: feature calculation exception returns `UNAVAILABLE` without crashing | Unit |
| T06 | Concrete NLP provider classifies bullish, bearish, and neutral financial headlines | Unit |
| T07 | Concrete NLP provider returns `NO_NEWS` when headline list is empty | Unit |
| T08 | Safe error containment: NLP parsing exception returns `UNAVAILABLE` without crashing | Unit |
| T09 | StrategyRanker boosts candidate score when ML agrees with rule direction | Unit |
| T10 | StrategyRanker dampens candidate score when ML strongly contradicts rule direction | Unit |
| T11 | StrategyRanker boosts candidate score when NLP sentiment confirms rule direction | Unit |
| T12 | StrategyRanker gracefully renormalizes weights when ML is `UNAVAILABLE` (matches WTSE-001) | Unit |
| T13 | StrategyRanker gracefully renormalizes weights when NLP is `NO_NEWS` or `UNAVAILABLE` | Unit |
| T14 | End-to-end WTSE analysis with active ML and NLP providers produces valid `WTSEDecision` | Integration |
| T15 | End-to-end WTSE decision auto-logged to prediction store and evaluated via batch orchestrator | Integration |
| T16 | Zero regression across existing WTSE test suite (32/32 pass) | Regression |
| T17 | Zero regression across existing prediction validation test suite (48/48 pass) | Regression |

## Validation Gates

1. `pytest tests/winning_trader/ -v` — all existing and new WTSE tests pass.
2. `pytest tests/prediction_validation/ tests/integration/ -v` — all validation tests pass.
3. `python scripts/validate_architecture.py` — 0 violations across all 918+ scanned files.
4. `python scripts/validate_configuration.py` — all 34 YAML files match registered checksums.
5. `python scripts/sync_tios_status.py`
6. `python scripts/validate_tios.py` — 0 errors.

## Acceptance Criteria

- [x] `ConcreteMLPredictionProvider` implements `MLPredictionProvider` with `AVAILABLE`, `UNAVAILABLE`, `DISABLED`, `STALE` lifecycle states
- [x] ML provider generates calibrated directional probabilities and confidence without fabricating scores
- [x] Strict look-ahead bias protection verified for all ML feature pipelines
- [x] `ConcreteNLPSentimentProvider` implements `NLPSentimentProvider` with `AVAILABLE`, `UNAVAILABLE`, `DISABLED`, `NO_NEWS` lifecycle states
- [x] NLP provider outputs normalized sentiment in `[-1.0, +1.0]` and categorical labels without fabricating sentiment
- [x] `StrategyRanker` incorporates ML and NLP confirmation into candidate scoring with configurable weights
- [x] `StrategyRanker` gracefully falls back to pure rule-based scoring when ML/NLP are unavailable or unconfigured
- [x] `WinningTraderEngine` accepts and coordinates concrete ML and NLP providers in end-to-end analysis
- [x] Fail-closed error containment: provider exceptions or missing data never crash orchestrator analysis
- [x] All unit, integration, and regression tests pass with deterministic synthetic fixtures
- [x] Zero live trading, zero broker execution, zero background daemons, zero automated retraining
- [x] `validate_tios.py` passes with 0 errors

## Status

done

## Completion Notes

Completed on 2026-11-08. Concrete ML inference (`ConcreteMLPredictionProvider`) and financial NLP sentiment (`ConcreteNLPSentimentProvider`) providers successfully implemented, verified with 15 dedicated unit and integration tests (47/47 passing in `tests/winning_trader/`), 0 regressions in prediction validation (48/48 passing) and platform suites (158/158 passing), 0 architecture violations across 922 files, 34/34 configuration checksums intact. Full details in `WTSE-002_COMPLETION_REPORT.md`.
