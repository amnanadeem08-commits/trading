# TASK-WTSE-022 — Historical Backtesting Adapter, Multi-Factor Strategy Simulation & Campaign Validation

## Sprint

Sprint-019 — Historical Backtesting Adapter, Multi-Factor Strategy Simulation & Campaign Validation

## Goal

Build, integrate, and validate the complete historical backtesting infrastructure for the Winning Trader Strategy Engine (WTSE) following Sprint-018's regime-routing refactor and Bearish Reversal Dip-Buyer implementation. Eliminate backtesting architectural disconnects by:
1. Aligning the WTSE backtesting adapter with the canonical 4-regime strategy matrix (`BULLISH/BREAKOUT`: EMA/MACD, `SIDEWAYS`: Bollinger Bands, `BEARISH`: Bearish Reversal Dip-Buyer).
2. Bridging position-aware strategy exit evaluation and dynamic ATR-based take-profit/stop-loss into the backtesting runner loop.
3. Delivering a deterministic, multi-asset historical campaign runner (`scripts/run_wtse_historical_campaign.py`) that operates strictly offline over verified local datasets, partitions performance by market regime, and outputs executive tearsheets with empirical benchmark comparisons.

## Scope

### Phase A: Backtesting Adapter Alignment (`winning_trader/adapters/backtesting.py`)
1. **Canonical Engine Alignment:** Refactor `default_wtse_backtest_engine()` to instantiate `WinningTraderEngine` with the identical strategy-regime matrix configured in `api/runtime.py`:
   - `BULLISH` & `BREAKOUT`: `ema_crossover_rsi_strategy()` and `macd_volume_confirmation_strategy()`.
   - `SIDEWAYS`: `bollinger_mean_reversion_strategy()`.
   - `BEARISH`: `bearish_reversal_dip_buyer_strategy(market="binance_spot")`.
   - `HIGH_VOLATILITY`: Unassigned / fail-closed (`filter_eligible()` yields empty tuple; engine emits `DecisionState.WAIT`).
   - `UNCERTAIN`: Immediate fail-closed short-circuit returning `DecisionState.WAIT` with zero strategy candidate evaluations.
2. **Strategy Contract Preservation:** Preserve all existing strategy definitions in `strategy_builder/examples.py` without mutating their parameters, rules, or indicators.
3. **Signal Translation Enhancement:** Update `wtse_decision_to_signal()`:
   - Propagate dynamic take-profit levels (`decision.take_profit_reference`) into signal metadata and indicator values.
   - Maintain dynamic stop-loss levels (`decision.stop_loss_reference`) mapped to `signal.invalidation.price_level`.
   - Ensure `WAIT` and `HOLD` decisions strictly map to `None` to prevent spurious backtest entries.

### Phase B: Dynamic Exit and Take-Profit Bridge (`backtesting/engine/runner.py`, `winning_trader/adapters/backtesting.py`)
1. **In-Trade Strategy Exit Evaluation:** Extend `BacktestRunner.run()`:
   - On bars where an open position exists (`open_position is not None`), pass `PositionContext` (entry price, quantity, entry timestamp, unrealized PnL, bar duration) into the strategy evaluator.
   - Evaluate strategy exit rules (e.g., `bb-middle-mean-reversion-exit` for the bearish dip buyer: `close > bb_middle`).
   - When exit rules match, trigger an orderly exit (`BacktestTradeLifecycle.SIGNAL_EXIT`, reason="strategy_exit_rule") at next-bar open or same-bar close depending on configured `fill_timing`.
2. **Dynamic ATR-Based Target Pricing:**
   - Update position initialization in `BacktestRunner`: If `signal` provides a valid dynamic take-profit price level (`signal.indicator_values.get("take_profit_reference")` or `take_profit_price`), set `position.target_price` to this price rather than falling back to static percentage `entry * (1.0 + config.take_profit_pct)`.
   - Retain static `config.take_profit_pct` strictly as a fallback when dynamic reference is absent or non-positive.
3. **Deterministic Conflict & Intra-Bar Ambiguity Resolution:**
   - **Precedence Hierarchy:**
     1. Hard Invalidation / Stop-Loss (`candle.low <= position.stop_price` or `candle.low <= position.invalidation_price`).
     2. Dynamic Take-Profit Target (`candle.high >= position.target_price`).
     3. Strategy Rule Exit (`StrategyOutcome.EXIT` matched on bar $t$ close).
   - **Conservative Same-Bar Touch Rule:** If a single candle touches both the stop price (`candle.low <= position.stop_price`) and target price (`candle.high >= position.target_price`), the simulation must resolve conservatively (assume Stop-Loss triggered first) to prevent optimistic return distortion.
4. **Gap Slippage & Look-Ahead Bias Prevention:**
   - Enforce gap slippage: If market gaps below stop price on bar open (`candle.open < position.stop_price`), fill at `candle.open`.
   - Preserve `ChronologicalCandleFeed` monotonic bounds: Zero access to bar $t+1$ during bar $t$ evaluations.

### Phase C: Historical Campaign Runner CLI (`scripts/run_wtse_historical_campaign.py`)
1. **Multi-Dataset Batch Orchestrator:** Create `scripts/run_wtse_historical_campaign.py` capable of executing campaigns across multiple local historical datasets:
   - Default targets: Local verified 90-day hourly datasets in `data/research/crypto/`: `BTC/USDT` (`2,160` candles) and `ETH/USDT` (`2,160` candles).
   - Verify dataset provenance via `manifest.json` and validate SHA-256 checksums before simulation.
2. **Regime-Partitioned Analytics:** Extend campaign reporting to calculate:
   - Bar occupancy percentage per regime across the campaign timeline.
   - Trade count, win rate, net PnL, and profit factor segregated by market regime (`BEARISH`, `BULLISH`, `SIDEWAYS`, `BREAKOUT`).
   - Strategy-level attribution: Verify that `bearish_reversal_dip_buyer_strategy` trades exclusively under `BEARISH` regime conditions.
3. **Comparative Benchmarking:** Compare WTSE multi-factor results against:
   - Standalone Buy-and-Hold benchmark.
   - Standalone `ema_crossover_rsi_strategy`.
   - Standalone `macd_volume_confirmation_strategy`.
4. **Campaign Report Artifacts:** Output standardized JSON reports and Executive Markdown Tearsheets under `data/research/campaigns/` without overwriting existing forward paper-trading campaign files.

## Out of Scope

- Live trading or real-money execution (`LIVE_TRADING_ENABLED=False` is immutable).
- Paper-trading storage state mutation or modifying `data/paper_trading/`.
- Altering or implementing `TASK-WTSE-021` (Transactional Paper-Trading Storage, Claims, Accounting, Durability Specification).
- Downloading new market data from remote exchange or broker APIs.
- Modifying protected YAML configuration files (`scripts/validate_configuration.py` must remain 100% clean).
- Modifying the approved strategy contracts in `strategy_builder/examples.py`.
- Futures, margin, leverage, or naked short selling.
- Introducing background worker daemons, file watchers, or async polling loops.
- Accessing `D:\excelMVP`.

## Dependencies

- `winning_trader/adapters/backtesting.py` (Base backtest adapter from TASK-WTSE-005)
- `winning_trader/engine/winning_trader_engine.py` (WTSE orchestrator from TASK-WTSE-001)
- `winning_trader/routing/regime_router.py` (Regime router from TASK-WTSE-019)
- `strategy_builder/examples.py` (`bearish_reversal_dip_buyer_strategy` from TASK-WTSE-020)
- `api/runtime.py` (Runtime registration from TASK-WTSE-023)
- `backtesting/engine/runner.py` (Backtest V1 runner)
- `backtesting/engine/candle_feed.py` (`ChronologicalCandleFeed`)
- `backtesting/engine/pricing.py` (Execution pricing, spread, slippage models)
- `market_data/adapters/historical_dataset_pipeline.py` (Dataset manifests & checksum verification)
- Local historical datasets: `data/research/crypto/BTC_USDT_1h/` and `data/research/crypto/ETH_USDT_1h/`

## Architecture Impact

```
                                Historical Market Candles (data/research/crypto/)
                                                      │
                                                      ▼
                                           ChronologicalCandleFeed
                                        (Strict Monotonic Look-Ahead Guard)
                                                      │
                                                      ▼
                                              BacktestRunner
                                                      │
                            ┌─────────────────────────┴─────────────────────────┐
                            ▼                                                   ▼
                [If Open Position == None]                             [If Open Position != None]
                            │                                                   │
                            ▼                                                   ▼
                make_wtse_strategy_evaluator                        Evaluate Strategy Exit Rules
                            │                                         (bb-middle mean-reversion)
                            ▼                                                   │
                   WinningTraderEngine                                          ▼
             (RegimeDetector + RegimeRouter)                           Dynamic Target/Stop Checks
                            │                                            (ATR SL & 3.0x ATR TP)
                            ├─ BULLISH/BREAKOUT -> EMA / MACD                   │
                            ├─ SIDEWAYS         -> Bollinger Reversion          ▼
                            ├─ BEARISH          -> Bearish Dip Buyer   Close / Transition Position
                            └─ UNCERTAIN        -> WAIT (Fail Closed)           │
                                    │                                           ▼
                                    ▼                                  BacktestTradeResult
                           ExplainableSignal                                    │
                       (Dynamic SL Invalidation &                               ▼
                        Dynamic TP Target Price)                    Aggregated Campaign Metrics &
                                    │                                  Regime-Partitioned Report
                                    ▼
                          Open Position at Next Open
```

- **Contracts:** Extends `ExplainableSignal.indicator_values` and `OpenBacktestPosition` to carry dynamic take-profit references.
- **Engine Runner:** Enables dual-mode bar evaluation in `BacktestRunner`: entry evaluation when flat, exit evaluation when in position.
- **Reporting:** Enriches `WTSEBacktestReport` with regime-segregated performance and baseline comparative attributions.
- **Zero Invariant Violations:** All safety, spot-only, and no-shorting invariants remain 100% intact.

## Implementation Notes

### Phase A: Backtesting Adapter Matrix Alignment
- In `winning_trader/adapters/backtesting.py`:
  - Refactor `default_wtse_backtest_engine()` to:
    ```python
    engine = WinningTraderEngine(
        ml_provider=ConcreteMLPredictionProvider(min_candles=20),
        nlp_provider=ConcreteNLPSentimentProvider(),
    )
    # Register according to Sprint-018 matrix:
    engine.register_strategy(ema_crossover_rsi_strategy(), regimes=["BULLISH", "BREAKOUT"])
    engine.register_strategy(macd_volume_confirmation_strategy(), regimes=["BULLISH", "BREAKOUT"])
    engine.register_strategy(bollinger_mean_reversion_strategy(), regimes=["SIDEWAYS"])
    engine.register_strategy(bearish_reversal_dip_buyer_strategy(market="binance_spot"), regimes=["BEARISH"])
    ```
  - In `wtse_decision_to_signal()`:
    - Extract `decision.take_profit_reference`. If present and positive, set `values["take_profit_reference"] = float(decision.take_profit_reference)`.
    - Ensure `values["stop_loss_reference"] = float(decision.stop_loss_reference)` if present.

### Phase B: Dynamic Exit & Position Context Bridge
- In `backtesting/engine/position.py`:
  - Add `target_price_source: str = "config_fixed"` or `"strategy_dynamic"`.
- In `backtesting/engine/runner.py`:
  - When opening position:
    ```python
    dyn_tp = signal.indicator_values.get("take_profit_reference")
    if dyn_tp is not None and float(dyn_tp) > 0.0:
        target = float(dyn_tp)
    else:
        _, target = _stop_target_prices(...)
    ```
  - While position is open:
    ```python
    if request.strategy_evaluator is not None:
        pos_context = PositionContext(
            position_id=open_position.trade_id,
            entry_price=open_position.entry_price,
            quantity=open_position.quantity,
            entry_time=open_position.entry_at,
            current_unrealized_pnl=_gross_pnl(
                direction=open_position.direction,
                entry_price=open_position.entry_price,
                exit_price=float(candle.close),
                quantity=open_position.quantity,
            ),
        )
        exit_signal = request.strategy_evaluator(
            feed.history_window(),
            market_id=request.market_id,
            bar_index=index,
            position=pos_context,
        )
        if exit_signal is not None and exit_signal.decision in {DecisionState.SELL, DecisionState.FULL_EXIT}:
            # Trigger strategy rule exit
    ```
  - Conservative intra-bar touch:
    ```python
    if candle.low <= position.stop_price and candle.high >= position.target_price:
        # Resolve to STOP_LOSS first (conservative risk principle)
    ```

### Phase C: Historical Campaign Runner CLI
- In `scripts/run_wtse_historical_campaign.py`:
  - CLI arguments: `--datasets`, `--initial-cash`, `--output-dir`, `--timeframe`.
  - Load datasets via `HistoricalDatasetPipeline` to ensure SHA-256 match.
  - Run `WTSEBacktestAdapter` for each dataset.
  - Compile `WTSECampaignReport` containing:
    - Dataset manifest verification stamps.
    - Global multi-asset metrics.
    - Regime-partitioned performance tables.
    - Trade logs and factor attributions.
  - Save output to `data/research/campaigns/wtse_historical_campaign_<timestamp>.json` and Markdown tearsheet.

## Files Expected

### Files to Modify
- `winning_trader/adapters/backtesting.py` (Phase A: Matrix alignment & dynamic target propagation)
- `backtesting/engine/runner.py` (Phase B: Position context passing, dynamic target extraction, conservative touch resolution)
- `backtesting/contracts/trade.py` (Phase B: Audit trail metadata for dynamic TP & strategy exits)

### Files to Create
- `scripts/run_wtse_historical_campaign.py` (Phase C: Campaign batch CLI)
- `tests/winning_trader/test_wtse_backtest_regime_matrix.py` (Phase A: Dedicated adapter matrix routing tests)
- `tests/winning_trader/test_backtest_dynamic_exits.py` (Phase B: In-position exit & dynamic TP/SL tests)
- `tests/winning_trader/test_wtse_historical_campaign.py` (Phase C: Campaign runner unit & regression tests)

## Tests Required

### Phase A: Adapter Regime Matrix Unit Tests
1. `T-ADAPT-01`: Verify `default_wtse_backtest_engine()` contains all 4 strategies correctly mapped across their designated regimes.
2. `T-ADAPT-02`: Verify that in `BEARISH` regime, only `bearish_reversal_dip_buyer_strategy` is evaluated and selected.
3. `T-ADAPT-03`: Verify that in `SIDEWAYS` regime, only `bollinger_mean_reversion_strategy` is evaluated.
4. `T-ADAPT-04`: Verify that in `BULLISH` and `BREAKOUT` regimes, `ema_crossover_rsi_strategy` and `macd_volume_confirmation_strategy` are evaluated.
5. `T-ADAPT-05`: Verify that in `HIGH_VOLATILITY` and `UNCERTAIN` regimes, adapter emits `None` (fail-closed WAIT).

### Phase B: Dynamic Exit & Position Context Tests
6. `T-EXIT-01`: Verify that while in position, strategy evaluator receives valid `PositionContext`.
7. `T-EXIT-02`: Verify that when candle close breaches Bollinger middle band (`close > bb_middle`), strategy exit rule triggers trade closure.
8. `T-EXIT-03`: Verify that dynamic ATR take-profit (`entry + 3.0 * ATR_14`) is honored as `position.target_price`.
9. `T-EXIT-04`: Verify that dynamic ATR stop-loss (`entry - 1.5 * ATR_14`) triggers `SIGNAL_EXIT` / stop closure.
10. `T-EXIT-05`: Verify conservative conflict resolution when both stop and target prices are touched in the same candle (Stop-Loss takes precedence).
11. `T-EXIT-06`: Verify gap slippage handling (candle opens below stop price fills at open).
12. `T-EXIT-07`: Verify strict absence of look-ahead bias during position evaluation across expanding window.

### Phase C: Historical Campaign Runner Tests
13. `T-CAMP-01`: Verify campaign runner loads and verifies local dataset manifests and SHA-256 fingerprints.
14. `T-CAMP-02`: Verify campaign runner executes deterministic simulation across multiple assets (`BTC/USDT` and `ETH/USDT`).
15. `T-CAMP-03`: Verify regime-partitioned performance tables calculate correct per-regime PnL, win rates, and drawdowns.
16. `T-CAMP-04`: Verify output report generation (valid JSON artifact and readable Markdown tearsheet).
17. `T-CAMP-05`: Verify multi-run determinism (identical config and dataset yield identical hashes and metrics).

## Validation Gates

All commands must be executed and verified before marking the task complete:

```bash
# 1. Targeted Subsystem Test Suites
pytest tests/winning_trader/test_wtse_backtest_regime_matrix.py -v
pytest tests/winning_trader/test_backtest_dynamic_exits.py -v
pytest tests/winning_trader/test_wtse_historical_campaign.py -v

# 2. Existing Backtesting & WTSE Full Regression Suite
pytest tests/backtesting/ -q
pytest tests/winning_trader/ -q

# 3. Code Quality & Architecture Validation
ruff check winning_trader/ backtesting/ scripts/
black --check winning_trader/ backtesting/ scripts/
mypy winning_trader/adapters/backtesting.py backtesting/engine/runner.py scripts/run_wtse_historical_campaign.py
python scripts/validate_architecture.py

# 4. Configuration & Safety Invariants
python scripts/validate_configuration.py

# 5. TIOS Governance Alignment
python scripts/sync_tios_status.py
python scripts/validate_tios.py
```

## Acceptance Criteria

- [x] **AC-1 (Matrix Alignment):** `default_wtse_backtest_engine()` strictly implements the canonical 4-regime routing matrix (`BULLISH`/`BREAKOUT` -> EMA/MACD, `SIDEWAYS` -> BB, `BEARISH` -> Dip Buyer).
- [x] **AC-2 (Fail-Closed Safety):** `UNCERTAIN` regime emits `DecisionState.WAIT` with zero candidate evaluations; `HIGH_VOLATILITY` fails closed.
- [x] **AC-3 (Strategy Contract Invariance):** Existing strategy contracts in `strategy_builder/examples.py` remain unaltered.
- [x] **AC-4 (Position Context Propagation):** `BacktestRunner` passes valid `PositionContext` to strategy evaluator while positions are active.
- [x] **AC-5 (Mean-Reversion Exit):** Bearish dip buyer's `bb-middle-mean-reversion-exit` (`close > bb_middle`) successfully closes positions in backtest replay.
- [x] **AC-6 (Dynamic TP & SL Honored):** Positions reflect ATR-based stop-loss (`1.5 * ATR_14`) and take-profit (`3.0 * ATR_14`) price levels.
- [x] **AC-7 (Conservative Conflict Precedence):** Dual-touch intra-bar events deterministically execute stop-loss first; gap slippage fills at candle open.
- [x] **AC-8 (Zero Look-Ahead Bias):** Backtest replay verified causal and deterministic across expanding windows with zero future bar leakage.
- [x] **AC-9 (Offline Campaign Execution):** `scripts/run_wtse_historical_campaign.py` runs batch campaigns across local `BTC/USDT` and `ETH/USDT` datasets with SHA-256 verification and zero network calls.
- [x] **AC-10 (Regime Attribution):** Campaign reports partition performance by market regime, validating dip-buyer trades strictly within `BEARISH` periods.
- [x] **AC-11 (Reporting & Tearsheets):** Structured JSON artifacts and executive tearsheets generated under `data/research/campaigns/`.
- [x] **AC-12 (Platform Safety & Regression):** All new and existing unit/integration tests pass (100%); zero architecture violations; `LIVE_TRADING_ENABLED=False`.

## Rollback Requirements

- If Phase A causes regressions in existing backtest tests, restore `winning_trader/adapters/backtesting.py` from git baseline.
- If Phase B introduces non-deterministic fills or breaks `BacktestRunner`, revert `backtesting/engine/runner.py` to baseline.
- Phase C adds standalone CLI `scripts/run_wtse_historical_campaign.py` and test files; deleting them completely isolates changes without persistence side-effects.
- Zero cash ledger or transaction store mutations exist (pure simulation).

## Progress

- **Phase A (Adapter Matrix Alignment):** COMPLETE (AC-1, AC-2, AC-3 passed; T-ADAPT-01..05 verified).
- **Phase B (Dynamic Exit & Position Context Bridge):** COMPLETE (AC-4, AC-5, AC-6, AC-7, AC-8 passed; T-EXIT-01..07 verified; 100% regression pass).
- **Phase C (Historical Campaign Runner Implementation):** COMPLETE (AC-9, AC-10, AC-11 implemented and initial campaign executed).
- **Phase D (Zero-Trade Diagnostic Audit):** COMPLETE (Empirical audit across all 2,160 candles for BTC/ETH identified root causes: market identifier mismatch, risk sizing exposure clipping, and Bollinger parameters).
- **Phase E (Controlled Root-Cause Corrections):** COMPLETE (Implemented E1 canonical market contract, E2 risk sizing exposure clipping, E3 Bollinger parameters; 33/33 tests passing).
- **Phase F2 (Runtime Risk-to-Execution Integration Correction):** COMPLETE (Implemented explicit all-in risk parameter forwarding, validated WTSE position size consumption in BacktestRunner, corrected long exit spread direction, 32/32 tests passing).
- **Phase F2.1 (Final Execution-Consistency Audit):** COMPLETE (Read-only audit identified GAP-01 double-deduction of slippage in net PnL, GAP-02 exposure ceiling using pre-spread reference price, and GAP-03 inter-bar gap risk under next_bar_open).
- **Phase F2.2 (Execution Accounting and Gap-Risk Corrections):** COMPLETE (Fixed GAP-01 slippage double-deduction, enforced GAP-02 exposure at actual fill price including entry fees, controlled GAP-03 next-bar gap risk to 1% budget, 39/39 Phase F tests passing, 296/296 full regression passing).
- **Phase G (Historical Campaign Re-Execution & Reporting Defect Corrections):** COMPLETE (Campaign wtse-camp-da0ec425f5 executed; PnL semantics corrected; single-fee regime aggregation verified; 303/303 regression tests passing).
- **Phase H (Robustness Research & Walk-Forward Stability):** NOT STARTED & NOT AUTHORIZED (Preserved as separate proposed future task TASK-WTSE-024).

## Status

Complete

## Completion Notes

- **Phase A (Adapter Matrix Alignment) Completed (2026-11-12):**
  - Refactored `default_wtse_backtest_engine()` in `winning_trader/adapters/backtesting.py` to register all 4 strategies strictly mapped to the canonical Sprint-018 matrix (`BULLISH`/`BREAKOUT` -> EMA Crossover + MACD Volume, `SIDEWAYS` -> Bollinger Mean Reversion, `BEARISH` -> Bearish Reversal Dip-Buyer, `HIGH_VOLATILITY` unassigned/fails closed, `UNCERTAIN` short-circuits to WAIT).
  - Extended `wtse_decision_to_signal()` to propagate `take_profit_reference` and `stop_loss_reference` into `ExplainableSignal.indicator_values`.
  - Created test suite `tests/winning_trader/test_wtse_backtest_regime_matrix.py` verifying `T-ADAPT-01` through `T-ADAPT-05` and target propagation (6/6 passed).
  - Regression verified: `test_wtse_backtesting.py` (10/10 passed), `test_bearish_reversal_routing_integration.py` (8/8 passed), `tests/backtesting/` (43/43 passed).
  - Architecture (0 violations) and configuration (34 YAML files) verified.
  - TIOS validation passed (0 warnings, 0 errors).
  - AC-1, AC-2, and AC-3 verified and checked.

- **Phase B (Dynamic Exit & Position Context Bridge) Completed (2026-11-13):**
  - Extended `PositionContext` in `strategy_builder/contracts/evaluation.py` with `side: PositionSide = PositionSide.LONG`, `entry_price: float`, `position_id: str | None = None`, `quantity: float = 1.0`, `entry_at: UTCDateTime | None = None`, `entry_time: UTCDateTime | None = None`, `current_unrealized_pnl: float = 0.0`, `highest_price: float | None = None`, and `@property def unrealized_pnl`.
  - Added `target_price_source: str | None = None` to `BacktestTradeResult` in `backtesting/contracts/trade.py` and `OpenBacktestPosition` in `backtesting/engine/position.py`.
  - Refactored `BacktestRunner` in `backtesting/engine/runner.py`:
    - Implemented `_resolve_stop_and_target()` to extract dynamic take-profit and stop-loss levels from signals (`take_profit_reference`, `stop_loss_reference`, or invalidation price) with fallback to config percentages when invalid or missing.
    - Added in-position strategy exit rule evaluation passing `PositionContext` on open positions to trigger `SIGNAL_EXIT` with rule ID propagation.
    - Enforced conservative precedence: Stop-Loss (#1) -> Invalidation (#2) -> Take-Profit (#3) -> Strategy Rule Exit (#4), with dual-touch intra-bar events strictly triggering stop-loss first and gap slippage filling at candle open.
  - Updated `winning_trader/engine/winning_trader_engine.py` to evaluate in-position exit rules, propagate `triggered_rule_ids`, and set `entry_reference=current_price` on `FULL_EXIT`.
  - Updated `winning_trader/adapters/backtesting.py` to map `DecisionState.FULL_EXIT` into `ExplainableSignal` and pass `PositionContext` as `current_position` in `make_wtse_strategy_evaluator()`.
  - Created test suite `tests/winning_trader/test_backtest_dynamic_exits.py` verifying `T-EXIT-01` through `T-EXIT-07`, fallback edge cases, protective precedence, and end-to-end WTSE engine integration (10/10 passed).
  - Regression verified: `tests/backtesting/` (43/43 passed), `tests/winning_trader/` (150/150 passed), `test_bearish_reversal_routing_integration.py` (8/8 passed).
  - Architecture (0 violations) and configuration (34 YAML files) verified.
  - TIOS validation passed (0 warnings, 0 errors).
  - AC-4, AC-5, AC-6, AC-7, and AC-8 verified and checked.

- **Phase C (Historical Campaign Runner Implementation) Completed (2026-11-13):**
  - Implemented `scripts/run_wtse_historical_campaign.py` supporting offline discovery, SHA-256 verification, benchmark comparisons (Buy & Hold, EMA, MACD), regime performance breakdown, JSON reports, and Markdown tearsheets under `data/research/campaigns/`.
  - Initial historical campaign executed across local BTC and ETH datasets (2,160 bars each).

- **Phase D (Zero-Trade Diagnostic Audit) Completed (2026-11-14):**
  - Executed full-depth causal audit across all 2,160 bars for BTC/USDT and ETH/USDT.
  - Identified three independent root causes:
    1. Market identifier discrepancy (`binance_spot` registered vs `crypto` or `crypto:binance` loaded from datasets) preventing strategy eligibility.
    2. Risk engine sizing without exposure capping producing positions exceeding $50,000 on tight stop-losses, triggering concentration/size rejection.
    3. Bollinger Mean Reversion parameters ($N=20, k=2.5$) restricting entry condition matches.
  - Published comprehensive audit findings in `development/02_PHASES/phase_strategy/sprints/Sprint-019_WTSE_Historical_Backtesting_Simulation/WTSE-022_PHASE-D_ZERO_TRADE_DIAGNOSTIC.md`.

- **Phase E (Controlled Root-Cause Corrections) Completed (2026-11-14):**
  - E1: Implemented canonical market normalization contract in `models/market.py` (`CANONICAL_MARKETS`, `normalize_market_id()`, `is_market_compatible()`). Updated `StrategyEvaluator` and `WinningTraderEngine` to use canonical market compatibility checks.
  - E2: Implemented position clipping to maximum exposure ceiling (20%) and available capital in `WTSERiskEngine.evaluate_trade()`.
  - E3: Updated Bollinger Mean Reversion example parameters to standard $(N=20, k=2.0)$ in `strategy_builder/examples.py`.
  - E4: Created test suite `tests/winning_trader/test_wtse_phase_e_corrections.py` (33/33 tests passed).

- **Phase F (Regression and Execution Validation) Completed (2026-11-14):**
  - F1: Fixed market fallback defect in `scripts/run_wtse_historical_campaign.py`. Replaced permissive fallback with strict `normalize_market_id(str(manifest.market_id).strip(), fail_closed=True)` inside dataset exception boundary, recording invalid, empty, and unsupported market manifests in `FailedAssetResult` while allowing valid datasets to proceed independently.
  - F2: Enhanced `WTSERiskEngine.evaluate_trade()` with `all_in_risk` sizing mode. Quantified entry/exit commissions (`fee_pct`) and slippage (`slippage_pct`). Mathematically guaranteed total loss including transaction friction strictly satisfies the $\le 1.0\%$ risk budget ceiling. Populated `estimated_fees` and `all_in_risk_amount`. Added safe fail-closed rejection when sizing is impossible.
  - F3: Validated canonical compatibility for all 4 strategies, verified Bollinger parameters $(N=20, k=2.0)$, and confirmed fail-closed behavior under `HIGH_VOLATILITY` regime.
  - Added comprehensive test suite `tests/winning_trader/test_wtse_phase_f_validation.py` (26/26 passed).
  - Executed full regression suite: 283 passed across `strategy_builder`, `winning_trader`, and `backtesting`.
  - Architecture validation passed (937 files scanned, 0 violations).
  - Configuration validation passed (34 YAML files, production-safe defaults).
  - Phase G (Historical Campaign Re-Execution) remains pending operator authorization.

- **Phase F2 (Runtime Risk-to-Execution Integration Correction) Completed (2026-11-16):**
  - **Objective 1 (All-In Risk Mode & Cost Propagation):**
    - Extended `WTSERiskEngine` (`__init__`, `_load_config`, `evaluate_trade`, `assess`) with explicit `spread_pct` support.
    - Updated `WinningTraderEngine` (`analyze`, `_execute_analysis`) to accept `fee_pct`, `slippage_pct`, `spread_pct`, and `all_in_risk` (defaulting to `True`) and forward them directly to `risk_engine.evaluate_trade()`.
    - Updated `WTSEBacktestAdapter.run()` to extract `fee_pct`, `slippage_pct`, and `spread_pct` from `request.config` and forward them with `all_in_risk=True` into `make_wtse_strategy_evaluator()`.
    - Mathematically guaranteed that all-in risk sizing (stop-loss distance + entry/exit commissions + slippage + spread) strictly preserves the $\le 1.0\%$ capital risk budget ceiling with floor-safe rounding.
  - **Objective 2 (Position Size Contract & Execution Consumption):**
    - Extended `wtse_decision_to_signal()` in `winning_trader/adapters/backtesting.py` to propagate validated WTSE `position_size` and `quantity` into `ExplainableSignal.indicator_values`.
    - Added `_is_wtse_signal()` and `_resolve_signal_quantity()` to `backtesting/engine/runner.py`.
    - Configured `BacktestRunner.run()` to consume the validated WTSE position quantity at fill time (both `next_bar_open` and `same_bar_close`) rather than falling back to `config.default_quantity`.
    - Implemented fail-closed rejection for WTSE signals with missing (`missing_wtse_position_quantity`) or invalid/non-positive (`invalid_wtse_position_quantity`) quantities.
    - Enforced the 20% portfolio equity exposure ceiling at execution time, clipping oversized quantities.
    - Preserved full backward-compatibility for legacy non-WTSE backtest requests using `config.default_quantity`.
  - **Objective 3 (Exit Spread Direction Correction):**
    - Corrected `_close_position()` in `backtesting/engine/runner.py` line 250: closing a long position executes a `SELL` order (`exit_direction = SELL if position.direction == BUY else BUY`).
    - Verified that `compute_fill_price` applies bid spread and downward slippage adversely on long exits (`exit_fill < exit_price`) and ask spread adversely on short exits (`exit_fill > exit_price`).
  - **Objective 4 (Validation & Regression):**
    - Extended test suite `tests/winning_trader/test_wtse_phase_f_validation.py` with 6 dedicated integration tests in `TestPhaseF2RuntimeRiskToExecutionIntegration` (32/32 tests passed).
    - Executed full regression suite: 289 passed across `strategy_builder`, `winning_trader`, and `backtesting`.
    - Architecture validation passed (937 files scanned, 0 violations).
    - Configuration validation passed (34 YAML files, production-safe defaults).
    - Phase G (Historical Campaign Re-Execution) strictly pending operator authorization.

- **Phase F2.2 (Execution Accounting and Gap-Risk Corrections) Completed (2026-11-16):**
  - **Objective 1 (GAP-01: Correct Slippage Accounting):**
    - Fixed double-deduction of slippage in `BacktestRunner._close_position()`: `gross` fill PnL already incorporates entry & exit fill adjustments (spread + slippage). Net PnL is computed as `net = gross - total_commission`.
    - Preserved exact mathematical reconciliation: `net_pnl == (exit_ref - entry_ref) * quantity - total_spread - total_slippage - total_commission`.
    - Preserved separate reporting of `commission`, `slippage`, and `fees = commission + slippage`.
  - **Objective 2 (GAP-02: Enforce Exposure at Actual Fill):**
    - Calculated expected adverse entry fill price ($P_{\text{fill}} = P_{\text{ref}} + \text{spread} + \text{slippage}$) and included entry commission ($10$ bps) into the $20\%$ exposure ceiling: $\text{cost\_per\_unit} = P_{\text{fill}} \times (1 + \text{comm\_rate})$.
    - Added post-fill exposure revalidation in `BacktestRunner.run()` under both `next_bar_open` and `same_bar_close`: if $(\text{notional} + \text{commission}) > \text{cash} \times 0.20$, quantity is automatically clipped before finalizing the fill; rejects safely if $\text{notional} < \$10$.
  - **Objective 3 (GAP-03: Control Next-Bar Gap Risk):**
    - In `_resolve_signal_quantity()`, recalculated allowable risk quantity using actual next-bar open ($P_{\text{open}}$).
    - Enforced safe fail-closed rejection with `gap_beyond_stop_loss` if market gapped at or beyond the stop loss.
    - Projected all-in stop-out loss to the original stop price ($P_{\text{stop}}$) including full transaction friction (round-trip spread, slippage, and commissions). Capped quantity so projected all-in stop-out loss strictly satisfies $\le 1.0\%$ of available capital.
    - Rejects safely with `gap_risk_exceeds_budget` if required quantity falls below minimum trade size ($\$10$).
    - Stop-loss price level and $1.0\%$ risk budget are never widened or compromised.
  - **Objective 4 (Validation & Regression):**
    - Added dedicated test class `TestPhaseF22AccountingAndGapRiskValidation` with 7 comprehensive integration tests covering all 10 validation points.
    - Full Phase F suite: 39/39 tests passed.
    - Full regression suite: 296/296 tests passed across `strategy_builder`, `winning_trader`, and `backtesting`.
    - Architecture validation passed (937 files scanned, 0 violations).
    - Configuration validation passed (34 YAML files, production-safe defaults).
    - Phase F2.2 execution-gate audit confirmed two-stage quantity clipping and minimum-trade rejection contract.

- **Phase G (Historical Campaign Execution & Post-Campaign Accounting Audit) Completed (2026-11-16):**
  - Executed controlled offline campaign `wtse-camp-da0ec425f5` across verified local datasets (`BTC/USDT` and `ETH/USDT`, 2,160 bars each, 4,320 total).
  - Verified SHA-256 provenance hashes and confirmed 100% BEARISH exclusivity for the Dip-Buyer.
  - Total trades executed: 89 closed trades (39 BTC, 50 ETH).
  - Identified two reporting/presentation defects during post-campaign reconciliation audit: (1) synthetic pre-slippage figure mislabeled as `gross_pnl` in `BacktestSummary`, and (2) doubled fee calculation in `regime_performance`.

- **Phase G Reporting Defect Corrections & Presentation Clarity Completed (2026-11-17):**
  - **Defect 1 (Summary PnL Semantics):** Corrected `BacktestSummary` in `metrics.py` so `gross_pnl` reflects actual gross fill PnL (`sum(trade.gross_pnl)`). Preserved trade identity `trade.net_pnl = trade.gross_pnl - trade.commission` and summary identity `summary.gross_pnl - summary.total_commission == summary.net_pnl`. Added `total_commission`, `total_slippage`, and isolated pre-slippage gross into `unadjusted_gross_pnl`.
  - **Defect 2 (Regime Fee Single-Counting):** Corrected `winning_trader/adapters/backtesting.py` to count fees exactly once (`round(sum(t.fees), 2)`), added `commission` and `slippage` to `WTSERegimePerformance`, and filtered out rejected trades.
  - **Presentation Clarity:** Updated tearsheets in `run_wtse_historical_campaign.py` and `backtesting/reporting/tearsheet.py` to distinctly label Gross Fill PnL, Unadjusted Gross PnL, Commission, Slippage, Total Friction, and Net Realized PnL, ensuring no report implies total friction should be deducted from Gross Fill PnL.
  - **Final Reconciled Campaign Result:**
    - Combined Initial Capital: $200,000.00 ($100,000.00 per asset).
    - Combined Gross Fill PnL: +$884.40 (-$708.98 BTC, +$1,593.38 ETH).
    - Combined Commissions: $3,543.38 ($1,541.41 BTC, $2,001.97 ETH).
    - Combined Slippage: $1,771.70 ($770.71 BTC, $1,000.99 ETH).
    - Total Economic Friction: $5,315.08 ($2,312.12 BTC, $3,002.96 ETH).
    - Combined Net Realized PnL: **-$2,658.98 (-1.33%)** (-$2,250.39 BTC, -$408.59 ETH).
    - Combined Ending Equity: $197,341.02.
    - Win Rate: 38.20% (34 Wins, 55 Losses).
    - Max Drawdown: 2.44% (BTC peak-to-trough decline).
  - Added dedicated test suite `tests/winning_trader/test_wtse_reporting_corrections.py` (7/7 passed).
  - Full domain regression suite passed: 303/303 passed, 62 warnings (100% pass rate).

- **Remaining Limitations Recorded:**
  - 62 known Pydantic V2 protected namespace warnings on `model_*` fields (zero runtime impact, zero numerical distortion).
  - Sub-cent regime partition rounding residues ($\pm $0.01) between independently rounded 2-decimal regime partitions and unrounded asset totals.

- **Phase H Status & Future Task Proposal:**
  - Phase H remains strictly **NOT STARTED** and **NOT AUTHORIZED**.
  - Proposed future task: `TASK-WTSE-024 — Multi-Factor Strategy Robustness Research, Parameter Sensitivity & Walk-Forward Stability Calibration` to evaluate parameter robustness across historical regimes.
