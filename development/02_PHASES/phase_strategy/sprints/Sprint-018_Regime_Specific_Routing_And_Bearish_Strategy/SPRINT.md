# Sprint-018 — Regime-Specific Routing & Bearish Reversal Dip-Buyer Strategy

## Goal
Replace universal all-regime strategy registration with an explicit regime-routing matrix, decouple regime eligibility from multi-factor ranking, and prepare the engine for the Bearish Reversal Dip-Buyer strategy without altering existing strategy contracts or violating spot short-selling prohibitions.

## Scope
1. **Phase A (TASK-WTSE-019 — Complete):**
   - Refactor `api/runtime.py` to route strategies explicitly to compatible market regimes.
   - Map `ema_crossover_rsi_strategy` and `macd_volume_confirmation_strategy` to `["BULLISH", "BREAKOUT"]`.
   - Map `bollinger_mean_reversion_strategy` to `["SIDEWAYS"]`.
   - Preserve `UNCERTAIN` regime fail-closed behavior (emits `DecisionState.WAIT` with zero strategy evaluation).
   - Add dedicated unit and integration tests verifying regime-specific routing and exclusion.
2. **Phase B (TASK-WTSE-020 — Complete):**
   - Implement deterministic, spot long-only `bearish_reversal_dip_buyer_strategy` in `strategy_builder/examples.py`.
   - Implement isolated unit test suite in `tests/winning_trader/test_bearish_reversal_dip_buyer.py`.
3. **Phase C (TASK-WTSE-023 — Complete):**
   - Register `bearish_reversal_dip_buyer_strategy` in `api/runtime.py` mapped strictly to `["BEARISH"]`.
   - Implement 8-part integration test suite verifying dynamic routing, non-bearish exclusion, and fail-closed behavior.

## Dependencies
- `TASK-WTSE-001` (Winning Trader Strategy Engine Foundation)
- `TASK-WTSE-006` (WTSE Paper Trading Adapter & Forward Execution Bridge)
- `TASK-WTSE-009` (WTSE Controlled Forward Paper-Trading Campaign Runner)
- `TASK-WTSE-012` (WTSE Decoupled Prediction Logging & Calibrated Probability Attribution)
- `TASK-WTSE-015` (Scenario C Integration Test Hardening)

## Architecture Changes
- `api/runtime.py` modified: replaces universal all-regime registration with explicit per-regime mappings.
- `RegimeRouter` dynamically filters eligible strategies before candidate ranking, preventing trend-following strategies from generating non-actionable `HOLD` states in incompatible regimes.
- Zero changes to protected configuration YAML files.

## Files Created
- `tests/winning_trader/test_regime_routing_refactor.py` (Phase A)
- `strategy_builder/examples.py` (`bearish_reversal_dip_buyer_strategy` addition, Phase B)
- `tests/winning_trader/test_bearish_reversal_dip_buyer.py` (Phase B)
- `tests/winning_trader/test_bearish_reversal_routing_integration.py` (Phase C)
- `development/02_PHASES/phase_strategy/sprints/Sprint-018_Regime_Specific_Routing_And_Bearish_Strategy/TASK-WTSE-023.md` (Phase C)

## Files Modified
- `api/runtime.py` (Phase A & Phase C)
- `tests/winning_trader/test_regime_router.py` (Phase A)
- `tests/winning_trader/test_regime_routing_refactor.py` (Phase C)

## Tests
- `tests/winning_trader/test_regime_routing_refactor.py`
- `tests/winning_trader/test_regime_router.py`
- `tests/winning_trader/test_bearish_reversal_dip_buyer.py`
- `tests/winning_trader/test_bearish_reversal_routing_integration.py`
- `tests/winning_trader/` (full subsystem regression)

## Validation
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: `api/runtime.py` routes existing strategies strictly according to the approved Sprint-018 matrix.
- [x] AC-2: `UNCERTAIN` regime strictly preserved as fail-closed (`DecisionState.WAIT`).
- [x] AC-3: Dedicated tests confirm that trend strategies are excluded from `SIDEWAYS` and `BEARISH`, while mean-reversion is excluded from `BULLISH` and `BREAKOUT`.
- [x] AC-4: Baseline tests pass without regression (134 passing).
- [x] AC-5: `LIVE_TRADING_ENABLED=False` strictly preserved; zero broker endpoints accessed.
- [x] AC-6: `bearish_reversal_dip_buyer_strategy` registered and verified exclusively for `BEARISH` regime (TASK-WTSE-023).

## Future Impact
Completes Sprint-018, delivering full 4-regime routing coverage (BULLISH, BREAKOUT, SIDEWAYS, BEARISH) with spot long-only protection.

## Completion Report
Sprint-018 completed:
- Phase A (TASK-WTSE-019): Explicit regime-routing matrix established.
- Phase B (TASK-WTSE-020): Deterministic Bearish Reversal Dip-Buyer strategy formulated and verified.
- Phase C (TASK-WTSE-023): Bearish strategy registered in shared runtime and verified with full integration test suite.
