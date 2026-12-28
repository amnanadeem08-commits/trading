# TASK-WTSE-019 — Regime-Specific Strategy Routing Refactor (Phase A)

## Sprint
Sprint-018 — Regime-Specific Routing & Bearish Reversal Dip-Buyer Strategy

## Goal
Replace universal all-regime strategy registration in the shared WTSE engine runtime with an explicit regime-routing matrix, ensuring strategies are evaluated only in compatible regimes while strictly preserving fail-closed behavior for `UNCERTAIN` regimes.

## Scope
1. Update `api/runtime.py` to register strategies with their dedicated compatible regimes:
   - `ema_crossover_rsi_strategy`: `["BULLISH", "BREAKOUT"]`
   - `macd_volume_confirmation_strategy`: `["BULLISH", "BREAKOUT"]`
   - `bollinger_mean_reversion_strategy`: `["SIDEWAYS"]`
2. Preserve existing strategy contracts and rule definitions unchanged.
3. Preserve `UNCERTAIN` regime fail-closed behavior (emits `DecisionState.WAIT` with 0 candidate evaluation).
4. Implement dedicated unit and integration tests confirming proper filtering and isolation.
5. Verify zero regression across existing 108 tests.

## Out of Scope
- Implementing Phase B (`bearish_reversal_dip_buyer_strategy`).
- Modifying protected YAML configuration files.
- Enabling live trading (`LIVE_TRADING_ENABLED=False` is immutable).
- Altering paper trading or prediction validation contracts.
- Modifying historical campaign artifacts.

## Dependencies
- `api/runtime.py`
- `winning_trader/routing/regime_router.py`
- `strategy_builder/examples.py`
- `winning_trader/engine/winning_trader_engine.py`

## Architecture Impact
- Replaces universal registration (`["BULLISH", "BEARISH", "SIDEWAYS", "BREAKOUT", "HIGH_VOLATILITY"]`) with explicit subset mappings.
- Decouples strategy regime eligibility from multi-factor ranking.
- Zero changes to protected configuration YAML files.

## Implementation Notes
- When market regime is `BEARISH` in Phase A (prior to Phase B strategy introduction), `RegimeRouter.filter_eligible()` will return an empty list of eligible strategies.
- `WinningTraderEngine.analyze()` handles an empty eligible strategy list gracefully by returning `DecisionState.WAIT` with explanation `"No strategies registered or eligible for detected regime BEARISH"`, which is safe and fail-closed.
- In `SIDEWAYS`, only `bollinger_mean_reversion_strategy` will be evaluated.
- In `BULLISH` and `BREAKOUT`, `ema_crossover_rsi_strategy` and `macd_volume_confirmation_strategy` will be evaluated.

## Files Expected
- `api/runtime.py` (Modified)
- `tests/winning_trader/test_regime_routing_refactor.py` (New)
- `tests/winning_trader/test_regime_router.py` (Modified / Enhanced)

## Tests Required
1. `test_runtime_engine_regime_routing_matrix`: Verifies each strategy is registered to its exact approved regimes.
2. `test_bullish_regime_filters_trend_strategies_only`: Asserts only trend strategies are eligible in `BULLISH`.
3. `test_sideways_regime_filters_mean_reversion_only`: Asserts only mean-reversion is eligible in `SIDEWAYS`.
4. `test_bearish_regime_filters_no_unsuitable_strategies`: Asserts trend and sideways strategies are excluded in `BEARISH`.
5. `test_uncertain_regime_fails_closed_without_evaluation`: Asserts `UNCERTAIN` emits `WAIT` immediately.

## Validation Gates
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: `api/runtime.py` registers strategies with their exact designated regimes.
- [x] AC-2: `UNCERTAIN` regime fail-closed behavior verified.
- [x] AC-3: All routing isolation unit and integration tests pass.
- [x] AC-4: Full regression suite passes without failures.
- [x] AC-5: `LIVE_TRADING_ENABLED=False` strictly preserved.

## Status
complete

## Completion Notes
Phase A regime-specific routing refactor successfully implemented and verified:
- Refactored `api/runtime.py` `get_shared_wtse_engine()` to use explicit regime mapping:
  - `EMA Crossover with RSI Confirmation`: `["BULLISH", "BREAKOUT"]`
  - `MACD with Volume Confirmation`: `["BULLISH", "BREAKOUT"]`
  - `Bollinger Mean Reversion`: `["SIDEWAYS"]`
- Added comprehensive test suite `tests/winning_trader/test_regime_routing_refactor.py` (6 new tests: T-ROUTE-01 to T-ROUTE-06).
- Full Winning Trader subsystem test suite: 114 passed, 0 failed (baseline 108 passed + 6 new tests).
- Architecture validation: PASS (936 files scanned, 0 violations).
- Configuration validation: PASS (34 YAML files, production-safe defaults).
- Safety invariant preserved: `LIVE_TRADING_ENABLED=False`. Phase A verified and platform returned to IDLE awaiting Phase B authorization.
