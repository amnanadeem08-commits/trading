# TASK-WTSE-023 — Bearish Reversal Dip-Buyer Strategy Runtime Registration & Integration Verification

## Sprint
Sprint-018 — Regime-Specific Routing & Bearish Reversal Dip-Buyer Strategy

## Goal
Register `bearish_reversal_dip_buyer_strategy` in the shared WTSE engine runtime (`api/runtime.py`) exclusively for the `["BEARISH"]` regime, verify dynamic strategy routing and strict isolation across all other regimes, preserve the `UNCERTAIN` fail-closed contract, and validate end-to-end integration without altering existing strategy contracts or platform safety invariants.

## Scope
1. Register `bearish_reversal_dip_buyer_strategy` in `api/runtime.py` mapped strictly to `["BEARISH"]`.
2. Verify dynamic strategy routing in `WinningTraderEngine` / `RegimeRouter` so that under a `BEARISH` market regime, `bearish_reversal_dip_buyer_strategy` is selected as the sole eligible strategy.
3. Verify strict exclusion from non-bearish regimes:
   - In `BULLISH`: only `ema_crossover_rsi_strategy` and `macd_volume_confirmation_strategy` are eligible.
   - In `BREAKOUT`: only `ema_crossover_rsi_strategy` and `macd_volume_confirmation_strategy` are eligible.
   - In `SIDEWAYS`: only `bollinger_mean_reversion_strategy` is eligible.
   - In `HIGH_VOLATILITY`: empty eligible set / fail-closed.
   - In `UNCERTAIN`: immediate fail-closed `DecisionState.WAIT` with zero strategy evaluations.
4. Implement integration and regression test suite verifying end-to-end engine execution under bearish market conditions with real and synthetic candle fixtures.
5. Maintain spot long-only enforcement (`entry_rules.sell is None`) and zero short selling.
6. Ensure `LIVE_TRADING_ENABLED=False` is strictly immutable.

## Out of Scope
- Modifying strategy logic or contracts in `strategy_builder/examples.py`.
- Executing forward paper-trading runs or historical backtest campaigns (reserved for `TASK-WTSE-022`).
- Modifying historical campaign artifacts or prediction validation stores.
- Modifying protected YAML configuration files (`scripts/validate_configuration.py` must stay 100% clean).
- Modifying broker endpoints or enabling live trading.
- Altering the scope of `TASK-WTSE-021` (Transactional Paper-Trading Storage, Execution Claims, Accounting, Crash Recovery and Durability Specification).
- Altering the scope of `TASK-WTSE-022` (Historical Backtesting Adapter & Multi-Factor Strategy Simulation).

## Dependencies
- `TASK-WTSE-019` (Regime-Specific Strategy Routing Refactor — Phase A)
- `TASK-WTSE-020` (Bearish Reversal Dip-Buyer Strategy Contract & Unit Tests — Phase B)
- `api/runtime.py`
- `strategy_builder/examples.py`
- `winning_trader/engine/winning_trader_engine.py`
- `winning_trader/routing/regime_router.py`
- `tests/winning_trader/fixtures.py`

## Architecture Impact
- Completes Sprint-018 regime-routing matrix in `api/runtime.py` by mapping `BEARISH` -> `["bearish_reversal_dip_buyer_strategy"]`.
- Establishes a complete 4-regime coverage matrix:
  - `BULLISH` -> `[ema_crossover_rsi_strategy, macd_volume_confirmation_strategy]`
  - `BREAKOUT` -> `[ema_crossover_rsi_strategy, macd_volume_confirmation_strategy]`
  - `SIDEWAYS` -> `[bollinger_mean_reversion_strategy]`
  - `BEARISH` -> `[bearish_reversal_dip_buyer_strategy]`
  - `UNCERTAIN` -> `[]` (immediate fail-closed `WAIT`)
- Zero breaking changes to existing contracts or schemas.

## Implementation Notes
- In `api/runtime.py`:
  - Import `bearish_reversal_dip_buyer_strategy` from `strategy_builder.examples`.
  - In `create_engine()` / runtime initialization, register `bearish_reversal_dip_buyer_strategy(market="binance_spot")` with `regimes=["BEARISH"]`.
- Test suite will construct `WinningTraderEngine` with the registered matrix and evaluate multi-candle datasets across each regime.

## Files Expected
- `api/runtime.py` (Modified upon task implementation)
- `tests/winning_trader/test_bearish_reversal_routing_integration.py` (Created upon task implementation)
- `tests/winning_trader/test_regime_routing_refactor.py` (Updated upon task implementation)

## Tests Required
1. `test_runtime_engine_registers_bearish_reversal_strategy`: Verify runtime engine registration contains the bearish strategy mapped exclusively to `["BEARISH"]`.
2. `test_bearish_regime_routes_exclusively_to_dip_buyer`: In confirmed `BEARISH` regime, only `bearish_reversal_dip_buyer_strategy` is evaluated.
3. `test_exclusion_of_bearish_strategy_from_bullish_and_breakout`: Verify `bearish_reversal_dip_buyer_strategy` is never evaluated in `BULLISH` or `BREAKOUT`.
4. `test_exclusion_of_bearish_strategy_from_sideways`: Verify `bearish_reversal_dip_buyer_strategy` is never evaluated in `SIDEWAYS`.
5. `test_uncertain_regime_preserves_immediate_wait`: Verify `UNCERTAIN` regime short-circuits to `WAIT` with zero strategy evaluations.
6. `test_end_to_end_bearish_buy_decision_generation`: Verify `WinningTraderEngine.analyze()` generates valid `BUY` decision when bearish dip-buying criteria are met.
7. `test_end_to_end_bearish_hold_when_filters_reject`: Verify engine generates `WAIT`/`HOLD` when dip criteria reject (extreme freefall or non-reclaim).
8. `test_spot_long_only_invariance_in_runtime`: Verify runtime engine cannot emit short orders from bearish strategy.

## Validation Gates
- `pytest tests/winning_trader/test_bearish_reversal_routing_integration.py -v`
- `pytest tests/winning_trader/ -q` (Full Winning Trader regression suite)
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: `bearish_reversal_dip_buyer_strategy` registered in `api/runtime.py` exclusively with `regimes=["BEARISH"]`.
- [x] AC-2: `RegimeRouter` dynamically routes exclusively to the bearish strategy under `BEARISH` regime.
- [x] AC-3: Complete isolation verified: bearish strategy is never evaluated in `BULLISH`, `BREAKOUT`, `SIDEWAYS`, or `HIGH_VOLATILITY`.
- [x] AC-4: `UNCERTAIN` regime fail-closed behavior strictly preserved (`DecisionState.WAIT`).
- [x] AC-5: End-to-end `WinningTraderEngine.analyze()` correctly yields `BUY` when entry conditions are met and `WAIT`/`HOLD` when rejected.
- [x] AC-6: All new and existing Winning Trader tests pass without regression (100%).
- [x] AC-7: Architecture and configuration validation pass with 0 errors.
- [x] AC-8: `LIVE_TRADING_ENABLED=False` and spot long-only constraints strictly preserved.

## Rollback Requirements
- If any existing regression test fails or regime cross-contamination occurs, revert `api/runtime.py` to Sprint-018 Phase A state where `BEARISH` regime maps to an empty list (fail-closed `WAIT`).
- Delete `tests/winning_trader/test_bearish_reversal_routing_integration.py` if test setup causes unintended side effects.
- Zero persistence or ledger mutations exist to undo (read-only strategy evaluation).

## Status
complete

## Completion Notes
TASK-WTSE-023 completed and verified:
- Registered `bearish_reversal_dip_buyer_strategy(market="binance_spot")` in `api/runtime.py` with `regimes=["BEARISH"]`.
- Implemented targeted 8-part integration test suite in `tests/winning_trader/test_bearish_reversal_routing_integration.py` (T-INT-01 to T-INT-08), all passing 100%.
- Updated existing regime-routing test suite in `tests/winning_trader/test_regime_routing_refactor.py` (T-ROUTE-01 to T-ROUTE-06), all passing 100%.
- Verified full Winning Trader subsystem regression: 134 passed, 0 failed.
- Verified WTSE API endpoints: 7 passed, 0 failed.
- Architecture validation: PASS (936 files scanned, 0 violations).
- Configuration validation: PASS (34 YAML files, production-safe defaults).
- Safety invariant preserved: `LIVE_TRADING_ENABLED=False`, strictly spot long-only execution, zero broker endpoints accessed.
