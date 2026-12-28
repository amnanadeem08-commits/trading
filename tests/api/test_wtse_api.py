"""Unit and integration tests for WTSE REST API endpoints (TASK-WTSE-003).

Follows the direct-handler execution convention established in
tests/api/test_security_hardening.py to avoid Starlette TestClient loopback socket
deadlocks in sandboxed environments.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from fastapi import Response
from fastapi.routing import APIRoute
import pytest
from pydantic import ValidationError

from api.app import app, wtse_analyze, wtse_status, wtse_strategies
from api.schemas import WTSEAnalyzeRequest


def test_t01_wtse_routes_registered_in_fastapi_app() -> None:
    """Test T01: WTSE endpoints are registered on FastAPI application router."""
    routes = {r.path: r for r in app.routes if isinstance(r, APIRoute)}

    assert "/api/wtse/status" in routes
    assert "/api/wtse/strategies" in routes
    assert "/api/wtse/analyze" in routes

    status_route = routes["/api/wtse/status"]
    assert "GET" in status_route.methods

    strategies_route = routes["/api/wtse/strategies"]
    assert "GET" in strategies_route.methods

    analyze_route = routes["/api/wtse/analyze"]
    assert "POST" in analyze_route.methods


def test_t02_wtse_status_handler_response() -> None:
    """Test T02: wtse_status handler returns valid ready payload and provider states."""
    res = Response()
    data = wtse_status(res)

    assert data["status"] == "ready"
    assert data["engine"] == "WinningTraderEngine"
    assert data["version"] == "1.0.0"
    assert data["registered_strategies_count"] >= 1
    assert data["ml_provider_status"] in ("AVAILABLE", "UNAVAILABLE", "DISABLED")
    assert data["nlp_provider_status"] in ("AVAILABLE", "NO_NEWS", "UNAVAILABLE")
    assert "default_risk_limits" in data
    assert "default_risk_pct" in data["default_risk_limits"]


def test_t03_wtse_strategies_handler_response() -> None:
    """Test T03: wtse_strategies handler returns catalog of registered strategies."""
    res = Response()
    data = wtse_strategies(res)

    assert "generatedAt" in data
    assert data["count"] >= 1
    assert len(data["strategies"]) == data["count"]

    first_strat = data["strategies"][0]
    assert "strategy_id" in first_strat
    assert "name" in first_strat
    assert "supported_timeframes" in first_strat
    assert "regime_tags" in first_strat


def test_t04_wtse_analyze_handler_success() -> None:
    """Test T04: wtse_analyze handler with valid candles produces structured decision."""
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    candles = []
    for i in range(50):
        ts = t0 + timedelta(hours=i)
        p = 100.0 + i * 0.5
        candles.append({
            "timestamp": ts.isoformat(),
            "open": p,
            "high": p + 0.3,
            "low": p - 0.2,
            "close": p + 0.4,
            "volume": 1000.0 + i * 10.0,
        })

    body = WTSEAnalyzeRequest(
        symbol="BTC/USDT",
        market="binance_spot",
        timeframe="1h",
        available_capital=50_000.0,
        candles=candles,
        headlines=["Corporate profits surge to all-time record", "Bullish momentum continues"],
    )

    res = Response()
    data = wtse_analyze(res, body)

    assert data["decision_id"].startswith("wtse-")
    assert data["symbol"] == "BTC/USDT"
    assert data["market"] == "binance_spot"
    assert data["decision_state"] in ("BUY", "SELL", "WAIT", "HOLD")
    assert data["regime"] in ("BULLISH", "BEARISH", "SIDEWAYS", "HIGH_VOLATILITY", "BREAKOUT", "UNCERTAIN")
    assert data["confidence"] >= 0.0
    assert data["risk_verdict"] in ("approved", "rejected", "n/a")
    assert data["ml_status"] in ("AVAILABLE", "UNAVAILABLE")
    assert data["nlp_status"] in ("AVAILABLE", "NO_NEWS")
    assert isinstance(data["ranked_candidates"], list)
    assert len(data["ranked_candidates"]) >= 1


def test_t05_wtse_analyze_handler_empty_candles_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test T05: wtse_analyze handler without candles falls back safely to WAIT decision."""
    import socket

    import api.runtime as runtime

    def _block_network(*args, **kwargs):
        raise AssertionError("T05 must not access the network")

    monkeypatch.setattr(runtime, "resolve_wtse_candles", lambda **kwargs: ())
    monkeypatch.setattr(socket.socket, "connect", _block_network)
    monkeypatch.setattr(socket, "create_connection", _block_network)

    body = WTSEAnalyzeRequest(
        symbol="BTC/USDT",
        market="binance_spot",
        timeframe="1h",
    )
    res = Response()
    data = wtse_analyze(res, body)

    assert data["decision_state"] == "WAIT"
    assert data["data_quality_ok"] is False
    assert "insufficient" in data["explanation"].lower() or "candle" in data["explanation"].lower()


def test_t06_wtse_analyze_request_schema_validation() -> None:
    """Test T06: WTSEAnalyzeRequest rejects invalid data types."""
    with pytest.raises(ValidationError):
        WTSEAnalyzeRequest(symbol="BTC/USDT", available_capital="NOT_A_FLOAT")  # type: ignore[arg-type]


def test_t07_wtse_analyze_handler_nlp_sentiment_propagation() -> None:
    """Test T07: wtse_analyze handler propagates NLP sentiment into decision metadata."""
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    candles = [
        {
            "timestamp": (t0 + timedelta(hours=i)).isoformat(),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": 1000.0,
        }
        for i in range(30)
    ]
    body = WTSEAnalyzeRequest(
        symbol="ENGRO.KA",
        market="psx",
        candles=candles,
        headlines=["Company posts massive loss and dividend cut amid recession"],
    )
    res = Response()
    data = wtse_analyze(res, body)

    assert "metadata" in data
    assert "nlp_sentiment" in data["metadata"]
    nlp_meta = data["metadata"]["nlp_sentiment"]
    assert nlp_meta["sentiment_label"] == "BEARISH"
    assert nlp_meta["sentiment_score"] < 0.0
