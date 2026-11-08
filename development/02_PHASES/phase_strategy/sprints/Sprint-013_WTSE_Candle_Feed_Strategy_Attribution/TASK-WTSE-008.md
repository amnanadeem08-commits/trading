# TASK-WTSE-008 — WTSE Live Candle Adapter Wire-Up & Multi-Strategy Forward Performance Attribution

## Sprint
Sprint-013 — WTSE Candle Feed Integration & Strategy Performance Attribution

## Goal
Wire the existing certified `ConnectorCandleAdapter` into the WTSE API and Streamlit dashboard runtime to automatically supply validated chronological candle history (>= 20 candles) to `WinningTraderEngine.analyze()`, and implement a deterministic join between `WTSETraceabilityRecord` and `PnLLedgerEntry` to deliver strategy-attributed paper-trading performance analytics (win rate, gross profit/loss, profit factor, net PnL, fees, slippage, and drawdown per strategy definition) in strictly read-only mode.

## Scope
1. **Candle Feed Integration (`api/runtime.py` & `dashboard.py`):**
   - Wire `get_wtse_analyze_payload()` to resolve candles via `ConnectorCandleAdapter` when `candles` is omitted from the request payload.
   - For `binance_spot`: invoke `BinanceConnector` historical kline fetcher with configured timeframe (default `1h`) and lookback (e.g. 100 bars).
   - For `psx`: invoke `PSXConnector` / historical provider with configured daily/hourly bars.
   - Enforce the minimum 20-candle requirement (`min_candles=20`). If fewer than 20 validated candles are obtained, fail closed with `decision_state=DecisionState.WAIT` and diagnostic explanation `insufficient_candles: got X, minimum 20 required`.
   - Normalization & Data Integrity: enforce UTC timezone-awareness, chronological sorting ascending, timestamp deduplication, high/low/close bounds integrity, and non-negative volume using `dataframe_to_candles()`.
   - Stale Data Protection: reject candle feeds where the latest bar timestamp is older than `stale_threshold_seconds` relative to evaluation time `as_of`.
   - Prevent background loops: candle resolution must be strictly on-demand per request.

2. **Strategy-Attributed Performance Service (`winning_trader/reporting/strategy_performance.py`):**
   - Implement `StrategyPerformanceSummary` contract:
     - `strategy_id: str`
     - `strategy_name: str`
     - `total_trades: int`
     - `winning_trades: int`
     - `losing_trades: int`
     - `win_rate: float`
     - `gross_profit: float`
     - `gross_loss: float`
     - `profit_factor: float`
     - `net_realized_pnl: float`
     - `total_fees_and_costs: float`
     - `max_drawdown: float`
     - `max_drawdown_pct: float`
     - `equity_curve: tuple[EquityPoint, ...]`
   - Expose `strategy_id` and `strategy_name` directly on `WTSETraceabilityRecord`.
   - Implement deterministic join algorithm:
     - For each `PnLLedgerEntry` in `store.list_pnl_entries()`:
       1. Resolve `fill_id` or `position_id`.
       2. Match against `WTSETraceabilityRecord` in `store.list_journal_entries()` via `signal_id` / `session_id`.
       3. Extract winning candidate `strategy_name` and `strategy_id`.
       4. If join succeeds: attribute PnL, fees, and drawdown to that specific strategy.
       5. If join is unresolved (e.g. legacy scanner or manual trades): assign to `strategy_name="UNATTRIBUTED"`.
   - Non-mutating guarantee: all operations consume read-only iterators over `FilePaperTradingStore` and `FilePredictionValidationStore`.

3. **Dashboard Reporting Enhancement (`dashboard.py`):**
   - Update `dashboard.py` WTSE Workspace with a new sub-tab: **"Strategy Performance Attribution"**.
   - Render comparative metrics table broken down by strategy:
     - Strategy Name, Trades, Win Rate %, Net Realized PnL, Profit Factor, Max Drawdown.
   - Graceful fallback: when stores are empty or newly initialized, display clean informational messages without exception.

4. **Testing Suite (`tests/winning_trader/test_wtse_candle_and_strategy_performance.py`):**
   - Verify candle adapter normalization, bounds checking, stale data rejection, and insufficient candle fail-closed behavior.
   - Verify deterministic 1:1 join between traceability records and PnL ledger rows.
   - Verify multi-strategy attribution metrics (gross PnL, net PnL, profit factor, fees, win rate).
   - Verify handling of unattributed trades, duplicate records, and empty stores.
   - Verify AST safety of dashboard integration (strictly read-only queries, zero write locks).

## Out of Scope
- Live broker execution or real money trading (`LIVE_TRADING_ENABLED=False` is immutable).
- Background polling daemons, file watchers, or autonomous execution cron jobs.
- Modifying the 34 protected YAML files without explicit approval.
- Altering existing frozen Backtesting V1 or Paper Trading V1.2 core contracts.
- Model retraining or weight optimization.
- Accessing or referencing `D:\excelMVP`.

## Dependencies
- `winning_trader/engine/winning_trader_engine.py` (TASK-WTSE-001)
- `market_data/adapters/connector_candle_adapter.py` (TASK-VALIDATION-003)
- `winning_trader/adapters/paper_trading.py` (TASK-WTSE-006)
- `winning_trader/reporting/traceability.py` (TASK-WTSE-007)
- `winning_trader/reporting/paper_performance.py` (TASK-WTSE-007)
- `paper_trading/storage/file_store.py` (TASK-PAPER-014)

## Architecture Impact
- Purely additive:
  - New service module `winning_trader/reporting/strategy_performance.py` in the strategy reporting layer.
  - Wire-up within `api/runtime.py` connecting `get_wtse_analyze_payload()` to `ConnectorCandleAdapter`.
  - Additive reporting tab in `dashboard.py`.
- Preserves clean unidirectional dependencies: Presentation (`dashboard.py`) -> API Runtime -> Strategy Engine / Reporting -> Storage.
- Zero reverse imports into core frozen models.

## Implementation Notes
- Candle caching: leverage `SnapshotCache` in `api/snapshot_cache.py` to prevent redundant network/connector requests for the same symbol within the candle refresh interval.
- Concurrency: read-only access to ledger stores must not request write locks or block concurrent forward paper-trading simulator transactions.
- Zero Python `hash()`: all joins and grouping dictionaries must use immutable strings (`strategy_name`, `strategy_id`, `position_id`).

## Files Expected
- `winning_trader/reporting/strategy_performance.py` (New)
- `api/runtime.py` (Modified — additive candle resolution)
- `dashboard.py` (Modified — strategy attribution UI tab)
- `tests/winning_trader/test_wtse_candle_and_strategy_performance.py` (New)

## Tests Required
1. `test_t01_connector_candle_adapter_supplies_valid_candles_to_wtse`: verifies `ConnectorCandleAdapter` returns >= 20 chronological UTC candles accepted by `analyze()`.
2. `test_t02_insufficient_candles_fails_closed`: verifies fewer than 20 candles returns `DecisionState.WAIT` with `insufficient_candles` diagnostic.
3. `test_t03_stale_candle_feed_fails_closed`: verifies data older than threshold triggers stale data fail-closed decision.
4. `test_t04_deterministic_traceability_pnl_join`: verifies `WTSETraceabilityRecord` joins 1:1 with `PnLLedgerEntry` via `position_id` / `trade_id`.
5. `test_t05_multi_strategy_attribution_metrics`: verifies accurate win rate, profit factor, net PnL, and fees computed across distinct registered strategies.
6. `test_t06_unattributed_trades_handled_transparently`: verifies legacy/scanner trades without WTSE decision records are grouped under `"UNATTRIBUTED"` without crash.
7. `test_t07_dashboard_ast_and_read_only_safety`: verifies new strategy attribution UI consumes read-only APIs and creates zero file write locks.

## Validation Gates
- `python scripts/validate_architecture.py` (0 violations)
- `python scripts/validate_configuration.py` (34 protected YAML hashes verified)
- `pytest tests/winning_trader/test_wtse_candle_and_strategy_performance.py -v` (100% pass)
- Subsystem regressions: `tests/winning_trader/`, `tests/paper_trading/`, `tests/api/test_wtse_api.py`.
- `python scripts/sync_tios_status.py`
- `python scripts/validate_tios.py`

## Acceptance Criteria
- [x] AC-1: `get_wtse_analyze_payload()` automatically resolves chronological, UTC-normalized candles using `ConnectorCandleAdapter` when `candles` is omitted from request.
- [x] AC-2: Candle feed validation enforces the 20-candle minimum; feeds with < 20 valid candles fail closed with `decision_state=DecisionState.WAIT` and explicit reason.
- [x] AC-3: `WTSETraceabilityRecord` exposes `strategy_id` and `strategy_name` linking decision to execution.
- [x] AC-4: `compute_strategy_performance_summary()` deterministically joins `WTSETraceabilityRecord` with `PnLLedgerEntry` to compute strategy-level closed trades, win rate, gross profit, gross loss, net PnL, profit factor, fees, slippage, and max drawdown.
- [x] AC-5: Unresolved joins or legacy trades are transparently grouped into an `"UNATTRIBUTED"` category without raising exceptions.
- [x] AC-6: Streamlit dashboard includes a dedicated "Strategy Performance Attribution" view operating strictly in read-only mode.
- [x] AC-7: Zero background daemons, zero live broker calls (`LIVE_TRADING_ENABLED=False`), zero modifications to protected YAML hashes, and zero architecture violations.

## Status
COMPLETED

## Completion Notes
Task authorized by user and active under Sprint-013. Implementation in progress.
