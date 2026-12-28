# TASK-WTSE-020: Bearish Reversal Dip-Buyer Strategy Contract & Isolated Test Suite

## Sprint
Sprint-018 — Regime-Specific Routing & Bearish Reversal Dip-Buyer Strategy

## Goal
Implement the deterministic, long-only, spot-compatible `bearish_reversal_dip_buyer_strategy()` definition in `strategy_builder/examples.py` and establish an exhaustive isolated unit test suite validating entry rules, rejection filters, data quality, ATR-based protections, and market parameterization.

## Scope
- Implement `bearish_reversal_dip_buyer_strategy(market: str = "binance_spot")` in `strategy_builder/examples.py`.
- Formulate the entry rule tree requiring simultaneous:
  1. Oversold RSI ceiling ($RSI_{14} \le 36.0$ for crypto, $\le 33.0$ for PSX) and extreme floor ($RSI_{14} > 15.0$).
  2. Lower Bollinger Band reclaim event (`CROSSING_ABOVE` on `(close, bb_lower)`).
  3. Volume confirmation above 20-period Volume Moving Average (`volume > volume_sma_20`).
- Configure dynamic ATR-multiple protections ($1.5 \times ATR_{14}$ stop-loss, $3.0 \times ATR_{14}$ take-profit).
- Configure Bollinger Middle Band mean-reversion exit rule (`close > bb_middle`).
- Strictly omit `entry_rules.sell` to enforce spot long-only execution.
- Create `tests/winning_trader/test_bearish_reversal_dip_buyer.py` verifying all specified edge cases.
- Run isolated and regression validation suites.

## Out of Scope
- Registering the strategy in `api/runtime.py` (deferred to TASK-WTSE-023).
- Modifying protected YAML configuration files.
- Enabling live trading (`LIVE_TRADING_ENABLED=False` is strictly immutable).
- Altering paper trading or prediction validation contracts.
- Modifying historical campaign artifacts or prediction validation stores.
- Running historical backtests or live/market-data campaigns (deferred to TASK-WTSE-022).

## Dependencies
- `strategy_builder/contracts/`
- `strategy_builder/identity.py`
- `strategy_builder/examples.py`
- `strategy_builder/evaluation/evaluator.py`
- `tests/winning_trader/fixtures.py`

## Architecture Impact
- Introduces the first dedicated spot mean-reversion strategy engineered for bearish regimes.
- Parameterizes market support (`binance_spot` and `psx`) with deterministic strategy ID and version hash resolution.
- Enforces strict long-only spot semantics with zero short-selling capability.

## Implementation Notes
- Strategy factory accepts `market: str = "binance_spot"`.
- Required indicators: `close`, `rsi_14`, `bb_lower`, `bb_middle`, `bb_upper`, `volume`, `volume_sma_20`, `atr_14`.
- Incorporates operator clarifications:
  1. Stop-loss gap handling: If a candle opens below stop price, fill is marked at adverse open price plus slippage/fees.
  2. Middle Bollinger exit: Signals at candle close; execution preference at next candle open, documenting any single-bar backtest evaluation limitation.
  3. Statistical methodology: Percentile bootstrap with trade dependence awareness; $N \ge 30$ treated as minimum reporting threshold.
  4. Prediction maturity: Anchors 1h, 4h, 24h horizons to entry fill; distinguishes 24 elapsed clock hours from tradable session bars in PSX.

## Files Expected
- `strategy_builder/examples.py`
- `tests/winning_trader/test_bearish_reversal_dip_buyer.py`

## Tests Required
1. `test_valid_reversal_buy_crypto`: Asserts BUY triggered when oversold, crossing above lower band, and volume confirms.
2. `test_valid_reversal_buy_psx`: Asserts BUY triggered under PSX parameterization.
3. `test_spot_long_only_invariance`: Asserts `entry_rules.sell is None` and short orders cannot be formed.
4. `test_extreme_freefall_knife_rejection`: Asserts $RSI \le 15.0$ emits HOLD.
5. `test_rsi_rebound_boundary_rejection`: Asserts $RSI > 36.0$ emits HOLD.
6. `test_prolonged_downtrend_without_reclaim`: Asserts consecutive bars below band without cross-above emit HOLD.
7. `test_weak_volume_rejection`: Asserts volume $\le$ SMA20 emits HOLD.
8. `test_zero_volume_rejection`: Asserts missing/zero volume emits HOLD.
9. `test_atr_protection_rule_configuration`: Verifies stop-loss is $1.5 \times ATR$ and take-profit is $3.0 \times ATR$.
10. `test_bollinger_middle_exit_rule`: Verifies exit rule triggers when $Close > BB\_Middle$.
11. `test_deterministic_identity_and_version_hash`: Verifies stable strategy ID and hash across markets.

## Validation Gates
- `pytest tests/winning_trader/test_bearish_reversal_dip_buyer.py -v`
- `pytest tests/winning_trader/ -q`
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: `bearish_reversal_dip_buyer_strategy()` implemented in `strategy_builder/examples.py`.
- [x] AC-2: Strategy is strictly spot long-only (`entry_rules.sell is None`).
- [x] AC-3: Entry requires simultaneous oversold condition ($15 < RSI \le 36$), lower BB reclaim (`CROSSING_ABOVE`), and volume confirmation ($Volume > VolumeSMA$).
- [x] AC-4: ATR-multiple protections configured ($1.5 \times ATR$ stop-loss, $3.0 \times ATR$ take-profit) and middle BB exit defined.
- [x] AC-5: Multi-market parameterization verified for `binance_spot` and `psx`.
- [x] AC-6: All isolated unit tests pass (100%).
- [x] AC-7: Full Winning Trader regression suite passes without failures.
- [x] AC-8: `LIVE_TRADING_ENABLED=False` and platform governance certified.

## Status
complete

## Completion Notes
TASK-WTSE-020 completed and verified:
- Implemented `bearish_reversal_dip_buyer_strategy(market: str = "binance_spot")` in `strategy_builder/examples.py`.
- Enforced strictly long-only spot semantics (`entry_rules.buy` defined, `entry_rules.sell` strictly None).
- Formulated 4-part compound entry condition: RSI oversold ceiling (36.0 crypto / 33.0 PSX), RSI freefall floor (> 15.0), Lower BB reclaim (`CROSSING_ABOVE`), and volume accumulation (`volume > volume_sma_20`).
- Configured dynamic ATR-multiple protections ($1.5 \times ATR$ stop-loss, $3.0 \times ATR$ take-profit) and middle Bollinger band exit.
- Implemented dedicated isolated test suite `tests/winning_trader/test_bearish_reversal_dip_buyer.py` covering 12 distinct unit and contract tests (T-DIP-01 to T-DIP-12), all passing 100%.
- Verified existing strategy builder suite: 24 passed.
- Full Winning Trader subsystem regression: 126 passed, 0 failed.
- Architecture validation: PASS (936 files scanned, 0 violations).
- Configuration validation: PASS (34 YAML files, production-safe defaults).
- Safety invariant preserved: `LIVE_TRADING_ENABLED=False`. Strategy has NOT been registered in `api/runtime.py` (deferred to TASK-WTSE-023). Platform returned to IDLE awaiting operator authorization.
