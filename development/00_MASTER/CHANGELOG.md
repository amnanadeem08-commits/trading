# Changelog

All notable TIOS and platform milestones are recorded here. Historical certification files remain authoritative for their gates.

## 2026-11-17 — TASK-WTSE-024 Trading System Final Robustness, Online Read-Only Validation & Closure Completed

### Added

- `tests/winning_trader/test_wtse_robustness_and_online.py` — regression test suite verifying R1 chronological out-of-sample split execution, R2 regime fail-closed invariants, R3 parameter warmup stability, R4 cost-stress monotonicity, and public exchange kline parsing.
- `scratch/online_readonly_validation.py` — public market-data connectivity and normalization validator testing latency, ISO-8601 UTC timestamp conversion, step consistency, and graceful malformed request handling (HTTP 400).
- `development/02_PHASES/phase_strategy/sprints/Sprint-019_WTSE_Historical_Backtesting_Simulation/TASK-WTSE-024.md` — task completion documentation establishing empirical performance boundaries, limitation findings, and closure recommendations.

### Changed

- `development/02_PHASES/phase_strategy/sprints/Sprint-019_WTSE_Historical_Backtesting_Simulation/SPRINT.md` — closed Sprint-019 with delivery of TASK-WTSE-022 and TASK-WTSE-024.
- `development/00_MASTER/TASK_INDEX.md` — registered TASK-WTSE-024 as complete; set active coding task to None.
- `development/00_MASTER/NEXT_TASK.md` — updated status to awaiting_next_task; recorded TASK-WTSE-024 in recently completed queue.
- `development/00_MASTER/PROJECT_STATUS.md` — updated milestone to TASK-WTSE-024 Complete.

### Notes

- R1 Out-of-Sample: 70/30 chronological split revealed severe out-of-sample decay on ETH (win rate fell from 54.3% to 26.7%, Net PnL from +$1,434 to -$1,828) and persistent negative returns on BTC (-$1,729 IS, -$530 OOS).
- R2 Regime Robustness: BULLISH regime identified as primary friction and whipsaw loss source (-$3,133.09 combined Net PnL across 52 trades, 38.5% win rate); BEARISH regime profitable for ETH Dip-Buyer (+$1,136.96, 77.8% win rate). Fail-closed regimes (UNCERTAIN, HIGH_VOLATILITY) strictly produced 0 trades.
- R3 Parameter Invariance: Indicator warmup variations (30, 50, 70 bars) produce identical trade executions (39 BTC, 50 ETH trades), confirming indicator stability.
- R4 Cost Stress: Monotonic degradation verified from zero-friction (+$4,451.10 net) to severe stress (-$9,560.96 net at 30 bps friction). Positive signal alpha is completely eliminated by transaction friction.
- Online Read-Only Validation: Public Binance REST API verified (200 OK latency 346 ms; 5 bars parsed with monotonic UTC timestamps; malformed symbol HTTP 400 caught gracefully; zero credentials).
- Test regression suite: 308 passed, 62 warnings across `tests/strategy_builder/`, `tests/winning_trader/`, and `tests/backtesting/`.
- All 62 test warnings classified and isolated as Pydantic V2 protected namespace warnings on `model_*` fields.
- Live trading remains disabled; broker automation disabled; paper trading disabled; protected stores intact.
- Trading Prediction project formally closed and handed back for future maintenance.

## 2026-11-17 — TASK-WTSE-022 WTSE Historical Backtesting Simulation & Campaign Validation Completed

### Added

- `winning_trader/adapters/backtesting.py` — `WTSEBacktestAdapter` bridging Winning Trader Strategy Engine to `BacktestRunner`, executing deterministic strategy signals across market regimes with comprehensive cost and exposure modeling.
- `winning_trader/contracts/backtest_report.py` — `WTSERegimePerformance` and `WTSEBacktestReport` contracts tracking regime-partitioned metrics, gross fill PnL, unadjusted gross PnL, commissions, and slippage.
- `scripts/run_wtse_historical_campaign.py` — CLI campaign orchestrator executing multi-asset backtest simulations, reconciling trade logs, and rendering comprehensive performance tearsheets.
- `tests/winning_trader/test_wtse_reporting_corrections.py` — regression suite verifying trade-level, summary-level, and regime-partitioned accounting identities and reporting integrity.

### Changed

- `backtesting/contracts/summary.py` — added `unadjusted_gross_pnl` to `BacktestSummary` to distinctly represent pre-slippage gross PnL while preserving `gross_pnl` as actual gross fill PnL.
- `backtesting/engine/metrics.py` — corrected `BacktestSummary` metrics calculation to eliminate secondary deduction of slippage and align summary PnL with trade-level realized fills: `net_pnl = gross_pnl - total_commission`.
- `backtesting/execution/runner.py` — corrected slippage accounting (GAP-01) and enforced commission-inclusive 20% portfolio exposure revalidation at adverse fill price prior to position acceptance (GAP-02).
- `backtesting/reporting/tearsheet.py` — updated reporting tables and tearsheets to distinctly label Gross Fill PnL, Unadjusted Gross PnL, Commission, Slippage, Total Friction, and Net Realized PnL.
- `development/02_PHASES/phase_strategy/sprints/Sprint-019_WTSE_Historical_Backtesting_Simulation/` — completed TASK-WTSE-022 formal closure record and Sprint-019 completion report.

### Notes

- Phase G historical campaign re-execution completed and reconciled on approved datasets (BTC/USDT and ETH/USDT, 2,160 1h candles each).
- Empirical campaign results (`wtse-camp-da0ec425f5`):
  - Total Trades: 89 (BTC: 39, ETH: 50)
  - Gross Fill PnL: +$884.40 (BTC: -$708.98, ETH: +$1,593.38)
  - Unadjusted Gross PnL: +$2,656.10 (BTC: +$61.73, ETH: +$2,594.37)
  - Commissions: $3,543.38 (BTC: $1,541.41, ETH: $2,001.97)
  - Slippage: $1,771.70 (BTC: $770.71, ETH: $1,000.99)
  - Total Friction: $5,315.08 (BTC: $2,312.12, ETH: $3,002.96)
  - Combined Net Realized PnL: -$2,658.98 (-1.33% on $200,000 initial capital; BTC: -$2,250.39, ETH: -$408.59).
- Test regression suite: 303 passed, 62 warnings across `tests/strategy_builder/`, `tests/winning_trader/`, and `tests/backtesting/`.
- All 62 test warnings classified and isolated as Pydantic V2 protected namespace warnings on `model_*` fields.
- Sub-cent (±0.01) regime partition rounding residues analyzed and documented.
- Phase H (robustness, sensitivity, and parameter sweep) remains strictly NOT STARTED and NOT AUTHORIZED; proposed as future `TASK-WTSE-024`.
- Live trading remains disabled; broker automation disabled; protected stores intact.

## 2026-11-08 — TASK-WTSE-001 Winning Trader Strategy Engine Foundation

### Added

- `winning_trader/` — full production engine with deterministic market regime detection, dynamic regime routing, multi-factor strategy ranking, concrete risk management, and decision orchestration.
- `winning_trader/regime/` — `RegimeDetector` evaluating EMA 20/50, ADX 14, ATR 14, RSI 14, and volume ratios across 6 regimes (`BULLISH`, `BEARISH`, `SIDEWAYS`, `HIGH_VOLATILITY`, `BREAKOUT`, `UNCERTAIN`).
- `winning_trader/routing/` — `RegimeRouter` dynamically matching strategies to eligible regimes without mutating frozen strategy contracts.
- `winning_trader/ranking/` — `StrategyRanker` with configurable scoring weights for regime compatibility, reward-to-risk, evaluator confidence, and risk assessment.
- `winning_trader/risk/` — `WTSERiskEngine(RiskEngine)` enforcing concrete capital-based position sizing, stop-loss distance, portfolio exposure limit, and R:R gating.
- `winning_trader/ml/` and `winning_trader/nlp/` — explicit non-fabricating stubs returning `UNAVAILABLE` without fabricated confidence.
- `winning_trader/contracts/` and `winning_trader/engine/` — `WTSEDecision` contract and `WinningTraderEngine` orchestrator integrating with `prediction_validation`.
- `config/winning_trader.yaml` — regime thresholds, ranking weights, and risk management parameters.
- `tests/winning_trader/` — comprehensive 32-test unit and integration suite.
- `development/02_PHASES/phase_strategy/sprints/Sprint-008_Winning_Trader_Strategy_Engine/` — Sprint-008 documents and completion report.

### Changed

- `pyproject.toml` — registered `winning_trader` package, test paths, mypy packages, and architectural boundary contract.
- Registered Sprint-008 and TASK-WTSE-001 across TIOS control documents.

### Notes

- 32/32 tests passed in `tests/winning_trader/`.
- 113/113 regression tests passed in `strategy_builder` and `signal_engine`.
- 45/45 regression tests passed in `risk`.
- Architecture validator: 0 violations across 914 files.
- Configuration validator: 34 protected files intact.
- Live trading remains disabled; SELL signals are strictly exit-only.


## 2026-07-16 — PORTFOLIO-001 Binance Spot Portfolio Sync and Analysis

### Added

- `portfolio_sync/` — typed holdings, warnings, stable universe merge, sync service,
  and Portfolio Signals projection
- `connectors/binance_spot_portfolio.py` — read-only balance, market validation,
  and ticker gateway with timeout/authentication translation
- `config/portfolio_sync.yaml` — enabled read-only sync, 1 USDT dust floor,
  timeout/retry settings, and BNSOL analysis mapping
- Focused portfolio, scanner integration, configuration, and dashboard layout tests
- `development/02_PHASES/phase_portfolio/` — Sprint-006 task and completion report

### Changed

- Crypto scanner accepts an optional merged fixed-plus-portfolio symbol universe
- Dashboard adds a separate Portfolio Signals table and non-fatal warnings
- Market, Refresh, and Excel export controls moved to the main toolbar; redundant
  sidebar removed and diagnostics moved to an expander
- `pyproject.toml` registers portfolio package, tests, coverage, mypy, and import boundary
- NEXT_TASK → **none** (PORTFOLIO-001 foundation delivered)

### Notes

- Targeted/regression suite: 40 passed; package/gateway coverage: 91.38%
- Architecture validation and all 33 import-linter contracts passed
- All suggested actions are advisory; no execution, futures, leverage, or broker work

## 2026-07-16 — STRATEGY-001 Deterministic Strategy Foundation

### Added

- `strategy_builder/` — typed strategy/rule/indicator contracts, deterministic identity,
  serialization, registry, indicator calculations, and fail-closed evaluator
- Required EMA/RSI, Bollinger, and MACD/volume example definitions
- Backtesting signal-boundary adapter without changes to the accepted runner
- `tests/strategy_builder/` and adapter integration acceptance tests
- `development/02_PHASES/phase_strategy/` — Sprint-005 task and completion report

### Changed

- `pyproject.toml` — package, tests, coverage, mypy, and import-linter registration
- TIOS sync/validation scripts recognize the strategy phase
- NEXT_TASK → **none** (STRATEGY-001 foundation delivered)

### Notes

- Targeted suite: 27 passed; strategy package coverage: 90.49%
- Architecture validation and all 32 import-linter contracts passed
- No optimization, ranking, AI strategy generation, UI, broker, leverage, or execution work

## 2026-07-16 — VALIDATION-001 Prediction Outcome Validation Foundation

### Added

- `prediction_validation/` — prediction/outcome contracts, append-only store, evaluator, metrics, service
- `tests/prediction_validation/` — acceptance tests + fixtures
- `tests/integration/test_prediction_validation_e2e.py` — record/evaluate/summarize E2E
- `development/02_PHASES/phase_validation/` — sprint-004 task and completion report

### Changed

- `pyproject.toml` — `prediction_validation` package, coverage, import-linter contract
- NEXT_TASK → **none** (prediction validation foundation delivered)

### Notes

- Reuses `models` and `market_data` contracts; no `paper_trading`, `backtesting`, or broker imports
- No ML retraining, optimization, dashboard UI, or VALIDATION-002 work

## 2026-07-16 — BACKTEST-003 Backtesting Results, Acceptance, and Reporting

### Added

- `BacktestReport` contract with strategy/risk/simulation config references, warnings, technical notes
- `backtesting/reporting/` — `build_backtest_report`, JSON serializer, human-readable summary
- `tests/backtesting/test_reporting.py` — acceptance fixture tests (profitable, losing, no-trade, rejected, determinism, serialization, metrics)
- `development/02_PHASES/phase_backtest/BACKTESTING_V1_READINESS.md` — V1 acceptance checklist
- `development/02_PHASES/phase_backtest/sprints/Sprint-003_Backtesting/TASK-BACKTEST-003.md`

### Changed

- `backtesting/__init__.py` exports reporting APIs
- NEXT_TASK → **none** (Backtesting V1 accepted)

### Notes

- TD-BT-01/02 unchanged (documented in report technical notes)
- No UI, optimization, AI validation, or broker work

## 2026-07-16 — BACKTEST-002 Historical Signal Replay and Trade Lifecycle

### Added

- `BacktestTradeLifecycle` enum and risk verdict fields on `BacktestTradeResult`
- Full lifecycle replay: rejected, stop-loss, take-profit, signal exit, end-of-data
- `tests/backtesting/test_trade_lifecycle.py`, `test_pricing_compatibility.py`
- `development/02_PHASES/phase_backtest/sprints/Sprint-003_Backtesting/TASK-BACKTEST-002.md`

### Changed

- `BacktestRunner` records risk rejections and signal invalidation exits
- `BacktestSummary.rejected_trades` metric; closed-trade P&L excludes rejected records
- NEXT_TASK → **none** (Backtesting V1.1 lifecycle replay delivered)

### Notes

- Default bps/cash/quantity parity with paper `FillConfig` verified; `fill_fraction` paper-only (TD-BT-02)
- TD-BT-01 unchanged (local pricing adapter)
- No BACKTEST-003, AI validation, or broker work

## 2026-07-16 — BACKTEST-001 Deterministic Backtesting Foundation

### Added

- `backtesting/` package — request/config/trade/run/summary contracts, `BacktestRunner`, `ChronologicalCandleFeed`
- `tests/backtesting/` — unit tests for feed, metrics, runner, deterministic IDs
- `tests/integration/test_backtesting_e2e.py` — E2E replay, look-ahead guard, reproducibility
- `development/02_PHASES/phase_backtest/` — sprint-003 task and completion report

### Changed

- `pyproject.toml` — `backtesting` package, coverage, import-linter contract
- NEXT_TASK → **none** (Backtesting V1.1 foundation delivered)

### Notes

- Reuses signal engine + foundation risk contracts; does not import `paper_trading`
- Fill pricing adapter documented as TD-BT-01 (mirrors PAPER-004 math locally)
- No dashboard/UI, optimization, or broker integration

## 2026-07-16 — PAPER-007 E2E Suite and V1.2 Readiness

### Added

- `paper_trading/journal/metrics.py` — deterministic `PaperPerformanceMetrics` aggregation
- `tests/integration/test_paper_trading_e2e.py` — full paper path E2E (accept/reject/cancel/open/closed)
- `tests/paper_trading/test_performance_metrics.py` — metrics unit tests
- `development/02_PHASES/phase_paper/PAPER_TRADING_V1_READINESS.md` — V1.2 acceptance checklist

### Changed

- `PaperJournalService.performance_metrics()` — dashboard-ready summary via journal service boundary
- Journal entries record optional stop/target prices from signal for risk/reward metrics
- NEXT_TASK → **none** (Paper Trading V1.2 accepted)

### Notes

- Reuses PAPER-003…006 paths; no duplicate ledger/audit/journal logic
- `live_trading_enabled` remains false; broker automation still gated (V1.5)

## 2026-07-16 — PAPER-006 Journal and Review Contracts

### Added

- `paper_trading/contracts/journal.py` — journal entry, review note, filter, summary, trade-state contracts
- `paper_trading/journal/` — append-only in-memory store + service building records from fill/risk/lifecycle outcomes
- `tests/paper_trading/test_journal.py` — journal recording, review attachment, filter/summary, idempotency tests

### Changed

- `PaperTradingOrchestrator` — records journal entries on fill, reject, risk-reject prepare, and cancel paths
- NEXT_TASK → **PAPER-007** (READY)

### Notes

- Journal text and review notes are for simulated trade review only — not financial advice
- Deterministic `journal_id` prevents duplicate records on retries; no duplicate ledger/audit logic

## 2026-07-16 — PAPER-005 Paper Lifecycle Events and Audit

### Added

- `paper_trading/lifecycle/` — deterministic domain events + deterministic, append-only audit records for paper trading lifecycle
- `tests/paper_trading/test_lifecycle.py` — emit-on-fill + emit-on-reject lifecycle tests

### Changed

- `PaperTradingOrchestrator.execute_simulated_fill` — emits lifecycle events + writes audit records for fill accepted and risk/mapping failures
- `PaperSessionRegistry.update_status` — supports PAPER-005 cancellation events without ledger/portfolio mutation

### Notes

- Paper lifecycle audit/event emission is idempotent (skips duplicates via deterministic `event_id`)
- No live execution, broker integration, futures, leverage, or fund custody added

## 2026-07-16 — PAPER-004 Simulation Fill and Position/PnL Ledger

### Added

- `paper_trading/fill/` — deterministic spread/slippage/commission engine and `SimulatedFillExecutor`
- `paper_trading/ledger/` — append-only position and PnL ledgers
- `paper_trading/portfolio/` — `PaperPortfolioManager` (cash, equity, open/closed positions)
- Contracts: `SimulatedFill`, `PositionLedgerEntry`, `PnLLedgerEntry`, `PaperPortfolioState`, `PaperFillResult`
- `execute_simulated_fill` on paper orchestrator (signal → risk gate → fill → ledgers → session)
- Fill config in `config/paper_trading.yaml` / `PaperTradingSettings`
- Unit + integration tests (`test_fill_engine`, `test_ledger`, `test_fill_integration`)

### Changed

- `PaperSessionStatus` extended with `FILLED`, `PARTIALLY_FILLED`, `CANCELLED`
- NEXT_TASK → **PAPER-005** (READY)

### Notes

- Simulated PnL is for learning/review only — not guaranteed returns
- No live settlement or broker reconciliation

## 2026-07-12 — Full universe + PMEX market (config/dashboard)

### Changed

- Scan path uses full `signal_universe.yaml` lists (20 crypto, 20 PSX); removed `TOP_N` / volume-rank helpers from the legacy scan path
- PMEX enabled as third market: all configured instruments (7) via `connectors/pmex_connector.py`
- Dashboard markets: Crypto, PSX, PMEX, Both, All Markets

## 2026-07-12 — Signal universe expansion (config only)

### Changed

- `config/signal_universe.yaml`: 20 crypto + 20 PSX symbols (no PMEX)
- Duplicate symbol detection after normalization in `core/signal_universe.py`
- Dashboard Assets metric / sidebar show configured monitored universe counts

## 2026-07-11 — PAPER-003 Risk Gate Before Simulated Fill

### Added

- `paper_trading/risk` gate binder using `RiskVerdict` / `RiskResult` (fail closed)
- `authorize_fill` / `prepare_with_risk_gate` on paper orchestrator
- `PaperRiskRejectedError` with recorded rejection reasons
- Unit + integration tests for approve/reject paths

### Changed

- `risk_gate_required_before_fill` in `config/paper_trading.yaml`
- NEXT_TASK → **PAPER-004** (READY)

### Notes

- Risk gate approval is not a profit-protection guarantee
- No simulated fill/ledger yet (PAPER-004)

## 2026-07-11 — PAPER-002 Signal → Paper Order Mapping

### Added

- `paper_trading/mapping` signal→`PaperOrderRequest` mapper with explicit reject reasons
- Adapter context bridge for paper path (`live_broker=false`)
- Directional orders require market-context reference price (no invented prices)

### Changed

- NEXT_TASK → **PAPER-003** (READY)

## 2026-07-11 — PAPER-001 Paper Trading Skeleton

### Added

- `paper_trading` package (orchestrator, session registry, contracts)
- `config/paper_trading.yaml`; pipeline layer `PAPER_TRADING` (22)
- Live-trading refusal guard on paper path

### Changed

- NEXT_TASK → **PAPER-002** (READY)

## 2026-07-11 — PAPER-PLAN-001 Paper Trading Planning

### Added

- `development/02_PHASES/phase_paper/` + Sprint-002 planning package
- Tasks PAPER-PLAN-001 and PAPER-001…PAPER-007
- TIOS phase allowlist for `phase_paper`

### Changed

- NEXT_TASK → **PAPER-001** (READY)
- Signal Engine V1.0 remains accepted; broker still disabled

## 2026-07-11 — SIG-008 E2E + Signal Engine V1.0 Readiness

### Added

- `tests/integration/test_signal_engine_e2e.py` (intake→assemble→validate→event)
- `development/02_PHASES/phase_signal/SIGNAL_ENGINE_V1_READINESS.md`

### Changed

- Signal Engine V1.0 path **accepted**
- NEXT_TASK → **none** (then paper planning opened)
- Broker / live trading remain disabled

## 2026-07-11 — SIG-007 Validation / Registry / Lifecycle Events

### Added

- `signal_engine/validation` accept/reject validator with explicit reasons
- `SignalLifecycleService` — validate → register → `PredictionCreatedEvent` + audit
- Rejection emits `VALIDATION_COMPLETED` payload; no silent drops

### Changed

- NEXT_TASK → **SIG-008** (READY)

## 2026-07-11 — SIG-006 Confidence / Risk / Invalidation Binding

### Added

- `signal_engine/risk` binders for confidence, `RiskAssessment`, and `InvalidationRule`
- Structure/ATR invalidation builders, `compute_atr`, stub provider
- Explicit directional confidence rules (confidence ≠ profit probability)

### Changed

- NEXT_TASK → **SIG-007** (READY)

## 2026-07-11 — SIG-005 LLM Insight Attachment

### Added

- `signal_engine/llm` mapper from `ai` LLM/prompt contracts
- `attach_llm_insight`, provider port, stub provider, forbidden-phrase safety
- provenance `prompt_version` sync for AI-enhanced path

### Changed

- NEXT_TASK → **SIG-006** (READY)

## 2026-07-11 — SIG-004 ML Prediction Attachment

### Added

- `signal_engine/ml` mapper from inference normalized output / `InferenceExecutionResponse`
- `attach_ml_prediction`, provider port, stub provider, explicit failure errors

### Changed

- NEXT_TASK → **SIG-005** (READY)

## 2026-07-11 — SIG-003 Indicator/Rule Candidates

### Added

- Typed RSI/MACD/SMA + `RSIMACDRule` + `apply_candidate`

## 2026-07-11 — SIG-002 Market/Feature Intake

### Added

- `signal_engine/intake/` mappers + provenance builder

## 2026-07-11 — SIG-001 Signal Engine Skeleton

### Added

- `signal_engine` assembler/registry/contracts/config

## 2026-07-11 — Signal Engine Planning (Sprint-001 / SIG-PLAN-001)

### Added

- Planning package and TASK-SIG-001…008

## 2026-07-11 — TIOS Integrity Verification / Bootstrap

### Added

- TIOS `development/` SSOT, validators, Cursor workflow
- Sprint-000 TIOS Bootstrap records

## Prior Milestones (Pointers)

| Date / Tag | Milestone | Authority |
|------------|-----------|-----------|
| Foundation tag `v1.0.0-foundation` | Intelligence pipeline freeze | `FOUNDATION_CERTIFICATION.md` |
| Phase 0 | Contracts certified | `PHASE0_CERTIFICATION.md` |
| Phase 2 | ML execution | Codebase + TIOS phase doc |
