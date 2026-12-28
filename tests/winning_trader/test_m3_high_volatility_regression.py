"""M3 regression tests: HIGH_VOLATILITY routing fails closed through engine, payload and API."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

import api.app as app_module
import api.runtime as runtime
from models.decision import DecisionState
from tests.winning_trader.fixtures import make_high_volatility_candles
from winning_trader.adapters.backtesting import wtse_decision_to_signal
from winning_trader.regime.regime_state import MarketRegime

EVAL = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)


def _engine():
    runtime._SHARED_WTSE_ENGINE = None
    return runtime.get_shared_wtse_engine()


def test_m3_high_volatility_runtime_engine_wait():
    engine = _engine()
    candles = make_high_volatility_candles(count=70, symbol="BTCUSDT")
    d = engine.analyze(symbol="BTC/USDT", market="binance_spot", candles=candles,
                       timeframe="1h", as_of=EVAL)
    assert d.regime == MarketRegime.HIGH_VOLATILITY
    assert d.decision_state == DecisionState.WAIT
    assert d.confidence == 0.0
    assert d.ranked_candidates == ()
    assert d.strategy_id is None
    assert d.data_quality_ok is True


def test_m3_high_volatility_decision_translates_to_no_signal():
    engine = _engine()
    candles = make_high_volatility_candles(count=70, symbol="BTCUSDT")
    d = engine.analyze(symbol="BTC/USDT", market="binance_spot", candles=candles,
                       timeframe="1h", as_of=EVAL)
    assert wtse_decision_to_signal(d, market_id="binance_spot", symbol_id="BTC/USDT") is None


def test_m3_high_volatility_has_no_eligible_strategy_and_exact_matrix():
    engine = _engine()
    router = engine.regime_router
    assert list(router.filter_eligible(engine.strategies, MarketRegime.HIGH_VOLATILITY)) == []
    expected = {
        "EMA Crossover with RSI Confirmation": {MarketRegime.BULLISH, MarketRegime.BREAKOUT},
        "MACD with Volume Confirmation": {MarketRegime.BULLISH, MarketRegime.BREAKOUT},
        "Bollinger Mean Reversion": {MarketRegime.SIDEWAYS},
        "Bearish Reversal Dip-Buyer": {MarketRegime.BEARISH},
    }
    actual = {s.name: router.get_suitable_regimes(s) for s in engine.strategies}
    assert actual == expected


def test_m3_high_volatility_runtime_payload_wait():
    candles = make_high_volatility_candles(count=70, symbol="BTCUSDT")
    req = {
        "symbol": "BTC/USDT", "market": "binance_spot", "timeframe": "1h",
        "as_of": EVAL.isoformat(),
        "candles": [
            {"timestamp": c.timestamp.isoformat(), "open": c.open, "high": c.high,
             "low": c.low, "close": c.close, "volume": c.volume}
            for c in candles
        ],
    }
    env = runtime.get_wtse_analyze_payload(req)
    p = env.payload
    assert p["regime"] == "HIGH_VOLATILITY"
    assert p["decision_state"] == "WAIT"
    assert p["confidence"] == 0.0
    assert p["ranked_candidates"] == []


def test_m3_high_volatility_api_route_fails_closed():
    client = TestClient(app_module.app, raise_server_exceptions=False)
    candles = make_high_volatility_candles(count=70, symbol="BTCUSDT")
    body = {
        "symbol": "BTC/USDT", "market": "binance_spot", "timeframe": "1h",
        "as_of": EVAL.isoformat(),
        "candles": [
            {"timestamp": c.timestamp.isoformat(), "open": c.open, "high": c.high,
             "low": c.low, "close": c.close, "volume": c.volume}
            for c in candles
        ],
    }
    r = client.post("/api/wtse/analyze", json=body)
    assert r.status_code == 200, f"status={r.status_code} body={r.text[:400]}"
    payload = r.json()
    assert payload["regime"] == "HIGH_VOLATILITY"
    assert payload["decision_state"] == "WAIT"
    assert payload["confidence"] == 0.0
    assert payload["ranked_candidates"] == []
    assert payload["strategy_id"] is None
