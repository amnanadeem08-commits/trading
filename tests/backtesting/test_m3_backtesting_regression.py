"""M3 regression tests: backtesting fill timing, gap slippage, commission and equity."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from backtesting import BacktestConfig, BacktestRequest, BacktestRunner
from market_data.models.candle import Candle
from models.decision import DecisionState
from signal_engine import SignalAssembler
from tests.signal_helpers import make_assembly_request


def _candle(index: int, o: float, h: float, l: float, c: float) -> Candle:
    return Candle(
        record_id=f"c-{index}",
        dataset_id="crypto:binance",
        symbol_id="BTC/USDT",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=index),
        open=o, high=h, low=l, close=c, volume=100.0, sequence=index,
    )


def _signal():
    return SignalAssembler().assemble(
        make_assembly_request(decision=DecisionState.BUY, signal_id="sig-m3")
    )


def _flat_candles(n=50, price=100.0):
    return tuple(_candle(i, price, price + 1, price - 1, price) for i in range(n))


def test_m3_next_bar_open_and_same_bar_close_fill():
    candles = list(_flat_candles(41))
    candles.append(_candle(41, 105, 106, 104, 105))
    candles += [_candle(i, 105, 106, 104, 105) for i in range(42, 50)]
    sig = _signal()

    def fake(*args, **kwargs):
        return sig if kwargs.get("bar_index") == 40 else None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=fake):
        r_next = BacktestRunner().run(BacktestRequest(
            symbol_id="BTC/USDT", market_id="crypto:binance", timeframe="1h",
            candles=tuple(candles),
            config=BacktestConfig(min_bars_for_signal=35, fill_timing="next_bar_open",
                                  slippage_bps=0, spread_bps=0, commission_bps=0,
                                  default_quantity=1.0),
        ))
        r_same = BacktestRunner().run(BacktestRequest(
            symbol_id="BTC/USDT", market_id="crypto:binance", timeframe="1h",
            candles=tuple(candles),
            config=BacktestConfig(min_bars_for_signal=35, fill_timing="same_bar_close",
                                  slippage_bps=0, spread_bps=0, commission_bps=0,
                                  default_quantity=1.0),
        ))
    assert r_next.trades[0].entry_bar_index == 41
    assert r_next.trades[0].entry_price == pytest.approx(105.0)
    assert r_same.trades[0].entry_bar_index == 40
    assert r_same.trades[0].entry_price == pytest.approx(100.0)


def test_m3_gap_down_stop_and_flag_off():
    candles = list(_flat_candles(41))
    candles.append(_candle(41, 100, 101, 99, 100))
    candles.append(_candle(42, 92, 93, 90, 91))
    candles += [_candle(i, 91, 92, 90, 91) for i in range(43, 50)]
    sig = _signal()

    def fake(*args, **kwargs):
        return sig if kwargs.get("bar_index") == 40 else None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=fake):
        on = BacktestRunner().run(BacktestRequest(
            symbol_id="BTC/USDT", market_id="crypto:binance", timeframe="1h",
            candles=tuple(candles),
            config=BacktestConfig(min_bars_for_signal=35, stop_loss_pct=0.02,
                                  commission_bps=0, slippage_bps=0, spread_bps=0,
                                  enforce_gap_slippage=True),
        ))
        off = BacktestRunner().run(BacktestRequest(
            symbol_id="BTC/USDT", market_id="crypto:binance", timeframe="1h",
            candles=tuple(candles),
            config=BacktestConfig(min_bars_for_signal=35, stop_loss_pct=0.02,
                                  commission_bps=0, slippage_bps=0, spread_bps=0,
                                  enforce_gap_slippage=False),
        ))
    assert on.trades[0].exit_price == pytest.approx(92.0)
    assert on.trades[0].net_pnl == pytest.approx(-8.0)
    assert off.trades[0].exit_price == pytest.approx(98.0)
    assert off.trades[0].net_pnl == pytest.approx(-2.0)


def test_m3_commission_and_summary_identity_single_roundtrip():
    candles = tuple(_candle(i, 100.0 + i, 101.0 + i, 99.0 + i, 100.0 + i) for i in range(60))
    sig = _signal()

    def fake(*args, **kwargs):
        return sig if kwargs.get("bar_index") == 40 else None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=fake):
        res = BacktestRunner().run(BacktestRequest(
            symbol_id="BTC/USDT", market_id="crypto:binance", timeframe="1h",
            candles=candles,
            config=BacktestConfig(min_bars_for_signal=35, commission_bps=10.0,
                                  slippage_bps=5.0, spread_bps=2.0,
                                  take_profit_pct=0.02, fill_timing="next_bar_open"),
        ))
    s = res.summary
    assert s.total_trades == 1
    assert s.total_commission > 0
    assert s.gross_pnl - s.total_commission == pytest.approx(s.net_pnl)
    assert s.unadjusted_gross_pnl == pytest.approx(s.net_pnl + s.total_fees)
    assert s.total_fees == pytest.approx(s.total_commission + s.total_slippage)


def test_m3_equity_curve_length_and_terminal_value():
    candles = list(_flat_candles(50))
    sig = _signal()

    def fake(*args, **kwargs):
        return sig if kwargs.get("bar_index") == 40 else None

    with patch("backtesting.engine.runner.evaluate_signal_at_bar", side_effect=fake):
        res = BacktestRunner().run(BacktestRequest(
            symbol_id="BTC/USDT", market_id="crypto:binance", timeframe="1h",
            candles=tuple(candles),
            config=BacktestConfig(min_bars_for_signal=35, commission_bps=0,
                                  slippage_bps=0, spread_bps=0, default_quantity=1.0),
        ))
    assert len(res.equity_curve) == len(candles) + 1
    assert res.equity_curve[-1] == pytest.approx(res.summary.final_equity)
