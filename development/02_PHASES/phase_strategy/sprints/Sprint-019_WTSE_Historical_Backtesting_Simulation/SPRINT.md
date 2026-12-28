# Sprint-019 — Historical Backtesting Adapter, Multi-Factor Strategy Simulation & Campaign Validation

## Goal

Build, integrate, and validate the complete historical backtesting infrastructure for the Winning Trader Strategy Engine (WTSE). Align the WTSE backtesting adapter with the canonical 4-regime strategy matrix, bridge position-aware strategy exit evaluation and dynamic ATR-based take-profit/stop-loss into the backtesting runner loop, and deliver a deterministic, multi-asset historical campaign runner operating strictly offline over verified local datasets.

## Scope

1. **Phase A (Adapter Alignment):** Refactor `default_wtse_backtest_engine()` to implement the canonical 4-regime routing matrix (`BULLISH`/`BREAKOUT` -> EMA/MACD, `SIDEWAYS` -> Bollinger Bands, `BEARISH` -> Bearish Reversal Dip-Buyer), preserve strategy contracts, and map dynamic targets.
2. **Phase B (Dynamic Exit & Take-Profit Bridge):** Extend `BacktestRunner` to evaluate strategy exit rules while in position via `PositionContext`, honor dynamic ATR take-profit and stop-loss levels, enforce deterministic exit precedence, and resolve dual-touch events conservatively.
3. **Phase C (Historical Campaign Runner):** Create `scripts/run_wtse_historical_campaign.py` to execute batch multi-asset campaigns over local verified datasets (`BTC/USDT` and `ETH/USDT`), partition performance by market regime, compare against baselines, and emit structured reports and tearsheets.

## Dependencies

- `TASK-WTSE-001` (Winning Trader Strategy Engine Foundation)
- `TASK-WTSE-005` (WTSE Historical Backtesting Adapter V1)
- `TASK-WTSE-019` (Regime-Specific Strategy Routing Refactor)
- `TASK-WTSE-020` (Bearish Reversal Dip-Buyer Strategy Contract)
- `TASK-WTSE-023` (Bearish Strategy Runtime Registration & Integration Verification)
- `backtesting/engine/runner.py` (Backtest V1 runner)
- `backtesting/engine/candle_feed.py` (`ChronologicalCandleFeed`)
- `market_data/adapters/historical_dataset_pipeline.py` (Dataset manifests & checksum verification)
- Local historical datasets: `data/research/crypto/BTC_USDT_1h/` and `data/research/crypto/ETH_USDT_1h/`

## Architecture Changes

- Extends `BacktestRunner` with in-position evaluation of strategy exit rules using `PositionContext`.
- Bridges dynamic take-profit references from WTSE decisions through `ExplainableSignal` into backtest position tracking.
- Establishes conservative intra-bar touch precedence (stop-loss takes priority over take-profit).
- Adds multi-asset historical campaign batch execution CLI with regime-segregated attribution reporting.

## Files Created

- `development/02_PHASES/phase_strategy/sprints/Sprint-019_WTSE_Historical_Backtesting_Simulation/SPRINT.md`
- `development/02_PHASES/phase_strategy/sprints/Sprint-019_WTSE_Historical_Backtesting_Simulation/TASK-WTSE-022.md`
- `scripts/run_wtse_historical_campaign.py` (Pending task implementation)
- `tests/winning_trader/test_wtse_backtest_regime_matrix.py` (Pending task implementation)
- `tests/winning_trader/test_backtest_dynamic_exits.py` (Pending task implementation)
- `tests/winning_trader/test_wtse_historical_campaign.py` (Pending task implementation)

## Files Modified

- `winning_trader/adapters/backtesting.py` (Pending task implementation)
- `backtesting/engine/runner.py` (Pending task implementation)
- `backtesting/contracts/trade.py` (Pending task implementation)

## Tests

- `tests/winning_trader/test_wtse_backtest_regime_matrix.py`
- `tests/winning_trader/test_backtest_dynamic_exits.py`
- `tests/winning_trader/test_wtse_historical_campaign.py`
- `tests/backtesting/` (Full backtest regression suite)
- `tests/winning_trader/` (Full WTSE regression suite)

## Validation

- `pytest tests/backtesting/ -q`
- `pytest tests/winning_trader/ -q`
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria

- [x] AC-1: `default_wtse_backtest_engine()` strictly implements the canonical 4-regime routing matrix (`BULLISH`/`BREAKOUT` -> EMA/MACD, `SIDEWAYS` -> BB, `BEARISH` -> Dip Buyer).
- [x] AC-2: `UNCERTAIN` regime emits `DecisionState.WAIT` with zero candidate evaluations; `HIGH_VOLATILITY` fails closed.
- [x] AC-3: Existing strategy contracts in `strategy_builder/examples.py` remain completely unaltered.
- [x] AC-4: `BacktestRunner` passes valid `PositionContext` to strategy evaluator while positions are active.
- [x] AC-5: Bearish dip buyer's `bb-middle-mean-reversion-exit` (`close > bb_middle`) successfully closes positions in backtest replay.
- [x] AC-6: Positions reflect dynamic ATR-based stop-loss (`1.5 * ATR_14`) and take-profit (`3.0 * ATR_14`) price levels.
- [x] AC-7: Dual-touch intra-bar events deterministically execute stop-loss first; gap slippage fills at candle open.
- [x] AC-8: Backtest replay verified causal and deterministic across expanding windows with zero future bar leakage.
- [x] AC-9: `scripts/run_wtse_historical_campaign.py` runs batch campaigns across local `BTC/USDT` and `ETH/USDT` datasets with SHA-256 verification and zero network calls.
- [x] AC-10: Campaign reports partition performance by market regime, validating dip-buyer trades strictly within `BEARISH` periods.
- [x] AC-11: Structured JSON artifacts and executive tearsheets generated under `data/research/campaigns/`.
- [x] AC-12: Platform safety invariants preserved (`LIVE_TRADING_ENABLED=False`, `paper_trading_enabled=False`, `signal_only=True`, zero short selling).

## Future Impact

Validates multi-factor strategy performance historically across bullish, sideways, and bearish regimes, providing empirical evidence of regime-routing effectiveness and grounded parameters before live observation campaigns.

## Completion Report

Sprint-019 is COMPLETE. Both TASK-WTSE-022 and TASK-WTSE-024 are delivered and verified:

1. **TASK-WTSE-022 (Historical Backtesting Adapter & Multi-Asset Campaign):**
   - Built and verified `WTSEBacktestAdapter` bridging Winning Trader Strategy Engine to `BacktestRunner`.
   - Canonical 4-regime strategy matrix alignment and in-position dynamic ATR/strategy exit bridge.
   - Two-stage risk-to-execution quantity enforcement, all-in risk budget ceiling ($\le 1.0\%$), and 20% exposure cap.
   - Multi-asset historical campaign execution over 4,320 bars (BTC/USDT and ETH/USDT) verifying 100% BEARISH Dip-Buyer exclusivity.
   - Authoritative campaign performance (`wtse-camp-da0ec425f5`): 89 trades, 39 wins (43.82% win rate), Gross Fill PnL +$884.40, Friction $5,315.08, Net PnL -$2,658.98 (-1.33%), Max Drawdown 3.05%.
   - Corrected summary PnL semantics (Gross Fill PnL vs Unadjusted Gross PnL separation) and regime fee single-counting.
   - Distinct tearsheet presentation clarity across CLI and engine reports.

2. **TASK-WTSE-024 (Robustness Research, Online Read-Only Validation & Final Closure):**
   - R1 Out-of-Sample: 70/30 chronological split demonstrated out-of-sample decay (ETH win rate dropped from 54.3% to 26.7%, Net PnL flipped from +$1,434 to -$1,828; BTC consistently negative).
   - R2 Regime Robustness: BULLISH regime identified as primary friction and whipsaw loss source (-$3,133.09 combined Net PnL across 52 trades).
   - R3 Parameter Invariance: Indicator warmup variations (30, 50, 70 bars) produce identical executions (39 BTC, 50 ETH trades).
   - R4 Cost Stress: Monotonic degradation verified from zero-friction (+$4,451.10 net) to severe stress (-$9,560.96 net at 30 bps friction).
   - Online Read-Only Validation: Public Binance REST API verified (200 OK latency 346 ms; 5 bars parsed with monotonic UTC timestamps; malformed symbol HTTP 400 caught gracefully; zero credentials).
   - Full regression suite passed (308/308 tests passed, 62 known Pydantic V2 warnings).
   - Final system readiness and risk boundaries documented; Trading Prediction project ready for formal closure.
