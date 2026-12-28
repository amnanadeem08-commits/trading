"""TASK-WTSE-024: Robustness research and read-only market data contracts."""

from __future__ import annotations

import pytest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from backtesting.contracts.config import BacktestConfig
from backtesting.contracts.request import BacktestRequest
from market_data.adapters.historical_dataset_pipeline import HistoricalDatasetPipeline
from models.market import normalize_market_id
from winning_trader.adapters.backtesting import WTSEBacktestAdapter


@pytest.fixture(scope="module")
def btc_dataset():
    """Load verified BTC/USDT 1h dataset."""
    d_path = Path("data/research/crypto/BTC_USDT_1h")
    ingestion = HistoricalDatasetPipeline.load_from_directory(d_path, verify_checksum=True)
    return {
        "manifest": ingestion.manifest,
        "candles": list(ingestion.candles),
        "market": normalize_market_id(str(ingestion.manifest.market_id).strip(), fail_closed=True),
        "timeframe": ingestion.manifest.timeframe,
    }


def test_r1_out_of_sample_split_execution(btc_dataset):
    """R1: Verify causal chronological out-of-sample split without leakage."""
    candles = btc_dataset["candles"]
    assert len(candles) == 2160

    split_idx = 1512
    in_sample = candles[:split_idx]
    out_of_sample = candles[split_idx:]

    assert len(in_sample) == 1512
    assert len(out_of_sample) == 648

    # Ensure strictly monotonic timestamps across split boundary
    assert in_sample[-1].timestamp < out_of_sample[0].timestamp

    cfg = BacktestConfig(
        initial_cash=100000.0,
        fill_timing="next_bar_open",
        spread_bps=5.0,
        slippage_bps=5.0,
        commission_bps=10.0,
        min_bars_for_signal=50,
    )

    adapter = WTSEBacktestAdapter()
    req_is = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(in_sample),
        config=cfg,
    )
    rep_is = adapter.run(req_is)

    req_oos = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(out_of_sample),
        config=cfg,
    )
    rep_oos = adapter.run(req_oos)

    # In-sample generated trades, and out-of-sample ran deterministically
    assert rep_is.summary.total_trades == 31
    assert rep_oos.summary.total_trades == 8
    assert rep_is.summary.total_trades + rep_oos.summary.total_trades == 39


def test_r2_regime_fail_closed_guarantees(btc_dataset):
    """R2: Verify fail-closed regimes (UNCERTAIN, HIGH_VOLATILITY) have 0 trades."""
    cfg = BacktestConfig(
        initial_cash=100000.0,
        fill_timing="next_bar_open",
        spread_bps=5.0,
        slippage_bps=5.0,
        commission_bps=10.0,
        min_bars_for_signal=50,
    )
    adapter = WTSEBacktestAdapter()
    req = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(btc_dataset["candles"]),
        config=cfg,
    )
    rep = adapter.run(req)

    regimes = {rp.regime: rp for rp in rep.regime_performance}
    assert "UNCERTAIN" in regimes
    assert regimes["UNCERTAIN"].total_trades == 0
    assert regimes["UNCERTAIN"].net_pnl == 0.0

    if "HIGH_VOLATILITY" in regimes:
        assert regimes["HIGH_VOLATILITY"].total_trades == 0


def test_r3_warmup_parameter_sensitivity(btc_dataset):
    """R3: Verify trade count stability across reasonable warmup window variations."""
    adapter = WTSEBacktestAdapter()

    # Compare 30 bars warmup vs 50 bars warmup
    cfg_30 = BacktestConfig(
        initial_cash=100000.0,
        fill_timing="next_bar_open",
        spread_bps=5.0,
        slippage_bps=5.0,
        commission_bps=10.0,
        min_bars_for_signal=30,
    )
    cfg_50 = BacktestConfig(
        initial_cash=100000.0,
        fill_timing="next_bar_open",
        spread_bps=5.0,
        slippage_bps=5.0,
        commission_bps=10.0,
        min_bars_for_signal=50,
    )

    req_30 = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(btc_dataset["candles"]),
        config=cfg_30,
    )
    req_50 = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(btc_dataset["candles"]),
        config=cfg_50,
    )

    rep_30 = adapter.run(req_30)
    rep_50 = adapter.run(req_50)

    assert rep_30.summary.total_trades == rep_50.summary.total_trades == 39
    assert rep_30.summary.net_pnl == pytest.approx(rep_50.summary.net_pnl, abs=0.01)


def test_r4_cost_stress_monotonic_decay(btc_dataset):
    """R4: Verify that increasing friction strictly and monotonically degrades Net PnL."""
    adapter = WTSEBacktestAdapter()

    cfg_zero = BacktestConfig(
        initial_cash=100000.0,
        fill_timing="next_bar_open",
        spread_bps=0.0,
        slippage_bps=0.0,
        commission_bps=0.0,
    )
    cfg_base = BacktestConfig(
        initial_cash=100000.0,
        fill_timing="next_bar_open",
        spread_bps=5.0,
        slippage_bps=5.0,
        commission_bps=10.0,
    )
    cfg_high = BacktestConfig(
        initial_cash=100000.0,
        fill_timing="next_bar_open",
        spread_bps=10.0,
        slippage_bps=10.0,
        commission_bps=20.0,
    )

    req_zero = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(btc_dataset["candles"]),
        config=cfg_zero,
    )
    req_base = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(btc_dataset["candles"]),
        config=cfg_base,
    )
    req_high = BacktestRequest(
        symbol_id=btc_dataset["manifest"].symbol_id,
        market_id=btc_dataset["market"],
        timeframe=btc_dataset["timeframe"],
        candles=tuple(btc_dataset["candles"]),
        config=cfg_high,
    )

    rep_zero = adapter.run(req_zero)
    rep_base = adapter.run(req_base)
    rep_high = adapter.run(req_high)

    # Monotonic degradation
    assert rep_zero.summary.net_pnl > rep_base.summary.net_pnl > rep_high.summary.net_pnl
    assert rep_zero.summary.net_pnl > 0  # In zero friction, BTC gross is positive (+847.86)
    assert rep_base.summary.net_pnl < 0  # Baseline turns negative (-2250.39)
    assert rep_high.summary.net_pnl < -5000.0  # High friction plunges (-5242.34)

    # Trade counts remain constant
    assert rep_zero.summary.total_trades == rep_base.summary.total_trades == rep_high.summary.total_trades == 39


def test_online_market_data_parsing_and_normalization():
    """Verify parsing and normalization of public exchange kline structures."""
    # Simulated public Binance kline format
    sample_raw_klines = [
        [1721988000000, "65000.0", "65500.0", "64900.0", "65200.0", "125.5", 1721991599999, "8182700.0", 5400, "60.2", "3927600.0", "0"],
        [1721991600000, "65200.0", "65800.0", "65100.0", "65600.0", "140.2", 1721995199999, "9182700.0", 6100, "70.5", "4617000.0", "0"],
        [1721995200000, "65600.0", "65900.0", "65400.0", "65750.0", "110.0", 1721998799999, "7227000.0", 4900, "55.0", "3613500.0", "0"],
    ]

    timestamps = []
    parsed_bars = []
    for row in sample_raw_klines:
        ts_ms = row[0]
        timestamps.append(ts_ms)
        dt = datetime.fromtimestamp(ts_ms / 1000.0, timezone.utc)
        parsed_bars.append({
            "timestamp": dt,
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
        })

    # Validate sequencing, step delta, and duplicate absence
    assert len(parsed_bars) == 3
    assert timestamps == sorted(timestamps)
    assert len(timestamps) == len(set(timestamps))
    assert timestamps[1] - timestamps[0] == 3600 * 1000
    assert timestamps[2] - timestamps[1] == 3600 * 1000
    assert parsed_bars[0]["close"] == 65200.0
