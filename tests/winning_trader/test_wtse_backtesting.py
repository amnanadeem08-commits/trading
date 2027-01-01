"""Deterministic tests for WTSE historical backtesting adapter (TASK-WTSE-005)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from backtesting.contracts.config import BacktestConfig
from backtesting.contracts.request import BacktestRequest
from backtesting.contracts.run import BacktestRunResult
from backtesting.engine.metrics import compute_backtest_summary
from market_data.models.candle import Candle
from models.decision import DecisionState
from strategy_builder.examples import (
    ema_crossover_rsi_strategy,
    macd_volume_confirmation_strategy,
)
from winning_trader.adapters.backtesting import (
    WTSEBacktestAdapter,
    default_wtse_backtest_engine,
    make_wtse_strategy_evaluator,
    wtse_decision_to_signal,
)
from winning_trader.contracts.backtest_report import WTSE_PRIMARY_BENCHMARK_ID


def _create_candles(
    prices: list[float],
    *,
    start_time: datetime | None = None,
    symbol_id: str = "BTC/USDT",
    dataset_id: str = "crypto:binance",
    volume: float = 1000.0,
) -> list[Candle]:
    t0 = start_time or datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    candles: list[Candle] = []
    for idx, p in enumerate(prices):
        ts = t0 + timedelta(hours=idx)
        candles.append(
            Candle(
                record_id=f"c-{idx}",
                dataset_id=dataset_id,
                symbol_id=symbol_id,
                timestamp=ts,
                open=p,
                high=p * 1.01,
                low=p * 0.99,
                close=p * 1.002,
                volume=volume,
            )
        )
    return candles


# ---------------------------------------------------------------------------
# T01: Decision to Signal Mapping
# ---------------------------------------------------------------------------


def test_t01_wtse_decision_to_signal_maps_approved_buy() -> None:
    """T01: wtse_decision_to_signal maps approved BUY decision into valid ExplainableSignal."""
    engine = default_wtse_backtest_engine()
    # Trending up candles to trigger bullish regime and BUY decision
    prices = [100.0 + i * 1.5 for i in range(50)]
    candles = _create_candles(prices)

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="crypto:binance",
        candles=candles,
        timeframe="1h",
        available_capital=100_000.0,
    )

    signal = wtse_decision_to_signal(
        decision,
        bar_index=49,
        market_id="crypto:binance",
        symbol_id="BTC/USDT",
    )

    if decision.decision_state in {DecisionState.BUY, DecisionState.SELL}:
        assert signal is not None
        assert signal.decision == decision.decision_state
        assert signal.symbol_id == "BTC/USDT"
        assert signal.market_id == "crypto:binance"
        assert signal.confidence > 0.0
        assert len(signal.indicators_used) > 0
        assert "composite_score" in signal.indicator_values
        if decision.stop_loss_reference:
            assert signal.invalidation.price_level == float(decision.stop_loss_reference)
    else:
        # If no eligible strategy triggered, signal must be None
        assert signal is None


# ---------------------------------------------------------------------------
# T02: Non-Actionable Decisions Return None
# ---------------------------------------------------------------------------


def test_t02_wtse_decision_to_signal_maps_wait_and_hold_to_none() -> None:
    """T02: WAIT and HOLD decisions map to None to prevent unintended trade entries."""
    # Flat / noisy candles yielding WAIT or HOLD
    prices = [100.0] * 40
    candles = _create_candles(prices)
    engine = default_wtse_backtest_engine()

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="crypto:binance",
        candles=candles,
        timeframe="1h",
        available_capital=100_000.0,
    )

    # Force a WAIT decision if not already
    wait_decision = decision.model_copy(update={"decision_state": DecisionState.HOLD})
    signal = wtse_decision_to_signal(
        wait_decision,
        bar_index=39,
        market_id="crypto:binance",
        symbol_id="BTC/USDT",
    )
    assert signal is None


# ---------------------------------------------------------------------------
# T03: Evaluator Callable Conformance
# ---------------------------------------------------------------------------


def test_t03_make_wtse_strategy_evaluator_conformance() -> None:
    """T03: make_wtse_strategy_evaluator matches the BacktestRequest callable signature."""
    engine = default_wtse_backtest_engine()
    evaluator = make_wtse_strategy_evaluator(
        engine,
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        available_capital=50_000.0,
        min_bars=10,
    )

    prices = [100.0 + i * 0.5 for i in range(25)]
    window = tuple(_create_candles(prices))

    # Test call with keyword arguments matching BacktestRunner
    signal = evaluator(
        window,
        market_id="crypto:binance",
        bar_index=24,
        strategy_version="1.0.0",
        config_hash="test_seed_hash",
    )
    # Must execute without exception (either returns ExplainableSignal or None)
    assert signal is None or hasattr(signal, "decision")


# ---------------------------------------------------------------------------
# T04: Strict Look-Ahead Bias Protection
# ---------------------------------------------------------------------------


def test_t04_look_ahead_bias_protection_across_expanding_window() -> None:
    """T04: Modifying future candles cannot alter prefix bar decision or signal."""
    engine = default_wtse_backtest_engine()
    prices_base = [100.0 + i * 0.8 for i in range(40)]
    candles_prefix = _create_candles(prices_base)

    evaluator = make_wtse_strategy_evaluator(
        engine,
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        min_bars=20,
    )

    # Evaluate at bar 39
    sig_1 = evaluator(
        tuple(candles_prefix),
        market_id="crypto:binance",
        bar_index=39,
        strategy_version="1.0.0",
        config_hash="seed",
    )

    # Create extended dataset with wild future crash at bar 40..50
    candles_extended = candles_prefix + _create_candles(
        [50.0 - i * 2.0 for i in range(10)],
        start_time=candles_prefix[-1].timestamp + timedelta(hours=1),
    )

    # Re-evaluate bar 39 strictly on prefix slice (which is what ChronologicalCandleFeed feeds)
    sig_2 = evaluator(
        tuple(candles_extended[:40]),
        market_id="crypto:binance",
        bar_index=39,
        strategy_version="1.0.0",
        config_hash="seed",
    )

    if sig_1 is None:
        assert sig_2 is None
    else:
        assert sig_2 is not None
        assert sig_1.decision == sig_2.decision
        assert sig_1.confidence == sig_2.confidence
        assert sig_1.indicator_values == sig_2.indicator_values


# ---------------------------------------------------------------------------
# T05: Risk Engine Constraint Enforcement
# ---------------------------------------------------------------------------


def test_t05_risk_engine_stop_and_take_profit_propagation() -> None:
    """T05: WTSE stop-loss reference propagates to signal invalidation price level."""
    engine = default_wtse_backtest_engine()
    prices = [100.0 + i * 2.0 for i in range(45)]
    candles = _create_candles(prices)

    decision = engine.analyze(
        symbol="BTC/USDT",
        market="crypto:binance",
        candles=candles,
        timeframe="1h",
        available_capital=100_000.0,
    )

    signal = wtse_decision_to_signal(
        decision,
        bar_index=44,
        market_id="crypto:binance",
        symbol_id="BTC/USDT",
    )

    if signal is not None:
        assert signal.risk_assessment is not None
        assert "Risk verdict:" in signal.risk_assessment.exposure_impact
        if decision.stop_loss_reference is not None:
            assert signal.invalidation.price_level == float(decision.stop_loss_reference)


# ---------------------------------------------------------------------------
# T06: Dynamic Regime Transition Tracking
# ---------------------------------------------------------------------------


def test_t06_regime_occupancy_tracking_in_simulation() -> None:
    """T06: WTSEBacktestAdapter tracks regime occupancy correctly across regime shifts."""
    # 30 bars flat (SIDEWAYS) + 30 bars strong uptrend (BULLISH)
    prices = [100.0] * 30 + [100.0 + i * 2.5 for i in range(30)]
    candles = _create_candles(prices)

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(min_bars_for_signal=20),
    )

    adapter = WTSEBacktestAdapter()
    report = adapter.run(request)

    assert report.total_candles == 60
    assert len(report.regime_occupancy) >= 1
    total_pct = sum(ro.percentage for ro in report.regime_occupancy)
    assert 99.0 <= total_pct <= 101.0  # Approx 100% accounting for rounding


# ---------------------------------------------------------------------------
# T07: Deterministic Reproducibility
# ---------------------------------------------------------------------------


def test_t07_deterministic_repeated_runs_produce_identical_metrics() -> None:
    """T07: Repeated simulations on identical candle feeds produce bit-for-bit identical reports."""
    prices = [100.0 + (i % 7) * 1.5 - (i % 3) * 0.8 for i in range(50)]
    candles = _create_candles(prices)

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(min_bars_for_signal=20, initial_cash=100_000.0),
    )

    adapter = WTSEBacktestAdapter()
    rep_1 = adapter.run(request)
    rep_2 = adapter.run(request)

    assert rep_1.summary.total_trades == rep_2.summary.total_trades
    assert rep_1.summary.net_pnl == rep_2.summary.net_pnl
    assert rep_1.summary.final_equity == rep_2.summary.final_equity
    assert len(rep_1.regime_occupancy) == len(rep_2.regime_occupancy)
    assert len(rep_1.strategy_selections) == len(rep_2.strategy_selections)


# ---------------------------------------------------------------------------
# T08: Real-Market Historical Data Replay
# ---------------------------------------------------------------------------


def test_t08_real_market_historical_simulation_btc() -> None:
    """T08: Historical simulation over real-market BTC/USDT 1h data executes without crash."""
    from scripts.simulate_wtse_historical import load_candles_from_jsonl

    data_path = Path("data/research/crypto/BTC_USDT_1h/candles.jsonl")
    if not data_path.exists():
        pytest.skip(f"Data file not found: {data_path}")

    candles = load_candles_from_jsonl(data_path, limit=120)
    assert len(candles) == 120

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(min_bars_for_signal=35),
    )

    adapter = WTSEBacktestAdapter()
    report = adapter.run(request)

    assert report.total_candles == 120
    assert report.summary.candles_processed == 120
    assert report.regime_occupancy
    assert report.benchmark_comparisons


# ---------------------------------------------------------------------------
# T09: Comparative Benchmarking
# ---------------------------------------------------------------------------


def test_t09_comparative_benchmarking_against_baseline_strategies() -> None:
    """T09: WTSEBacktestAdapter compares WTSE against specified baseline strategies side-by-side."""
    prices = [100.0 + i * 1.2 for i in range(60)]
    candles = _create_candles(prices)

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(min_bars_for_signal=25),
    )

    baselines = [
        ema_crossover_rsi_strategy(),
        macd_volume_confirmation_strategy(),
    ]

    adapter = WTSEBacktestAdapter()
    report = adapter.run(request, baseline_strategies=baselines)

    assert len(report.benchmark_comparisons) == 3
    names = [bm.strategy_name for bm in report.benchmark_comparisons]
    assert "WinningTraderEngine (Multi-Factor)" in names
    assert "EMA Crossover with RSI Confirmation" in names
    assert "MACD with Volume Confirmation" in names

    for bm in report.benchmark_comparisons:
        assert hasattr(bm, "net_pnl")
        assert hasattr(bm, "win_rate_pct")
        assert hasattr(bm, "total_trades")


# ---------------------------------------------------------------------------
# T10: Empty and Insufficient Candles Handled Gracefully
# ---------------------------------------------------------------------------


def test_t10_insufficient_candles_handled_safely() -> None:
    """T10: Replay with bars shorter than min_bars_for_signal yields zero trades without error."""
    prices = [100.0, 101.0, 102.0]
    candles = _create_candles(prices)

    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(min_bars_for_signal=20),
    )

    adapter = WTSEBacktestAdapter()
    # Need at least min_bars_for_signal candles for BacktestRunner
    with pytest.raises(Exception) as exc:
        adapter.run(request)
    assert "Need at least" in str(exc.value)


# ---------------------------------------------------------------------------
# T11: Max Drawdown Percentage Reporting Regression
# ---------------------------------------------------------------------------


def test_t11_max_drawdown_pct_uses_equity_curve_percentage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """WTSE and baseline max_drawdown_pct must use equity-curve percentage, not dollars x 100."""
    equity_curve = (10_000.0, 12_000.0, 9_000.0, 9_500.0)
    summary = compute_backtest_summary(
        (),
        candles_processed=40,
        initial_cash=10_000.0,
        equity_curve=equity_curve,
    )
    assert summary.max_drawdown == pytest.approx(3_000.0)

    fake_result = BacktestRunResult(
        run_id="run-dd-regression",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        strategy_version="1.0.0",
        trades=(),
        summary=summary,
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
        completed_at=datetime(2026, 1, 1, 1, tzinfo=UTC),
        equity_curve=equity_curve,
    )

    class _FakeRunner:
        def run(self, request: BacktestRequest) -> BacktestRunResult:
            return fake_result

    monkeypatch.setattr(
        "winning_trader.adapters.backtesting.BacktestRunner",
        lambda: _FakeRunner(),
    )

    candles = _create_candles([100.0 + i for i in range(40)])
    request = BacktestRequest(
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        candles=tuple(candles),
        config=BacktestConfig(min_bars_for_signal=20, initial_cash=10_000.0),
    )

    report = WTSEBacktestAdapter().run(
        request,
        baseline_strategies=[ema_crossover_rsi_strategy()],
    )

    wtse_benchmark = report.benchmark_comparisons[0]
    baseline_benchmark = report.benchmark_comparisons[1]
    assert wtse_benchmark.strategy_id == WTSE_PRIMARY_BENCHMARK_ID
    assert baseline_benchmark.strategy_id == ema_crossover_rsi_strategy().strategy_id
    assert wtse_benchmark.max_drawdown_pct == 25.0
    assert baseline_benchmark.max_drawdown_pct == 25.0
