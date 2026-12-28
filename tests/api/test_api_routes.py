from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from api.app import app
import api.errors as errors
import api.runtime as runtime

client = TestClient(app)


def test_health_route_reports_truthful_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runtime,
        "get_health_payload",
        lambda: {
            "status": "ok",
            "version": "1.0.0",
            "timestamp": "2026-08-14T00:00:00+00:00",
            "services": {"api": "ok", "crypto": "available", "psx": "available", "pmex": "available"},
            "signal_only": True,
            "live_trading_enabled": False,
        },
    )
    response = client.get("/api/healthz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["signal_only"] is True
    assert payload["live_trading_enabled"] is False
    assert "API_KEY" not in response.text
    assert "SECRET" not in response.text


def test_binance_portfolio_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runtime,
        "get_binance_portfolio_snapshot",
        lambda: {
            "status": "CONNECTED",
            "baseCurrency": "USDT",
            "snapshotAt": "2026-08-14T00:00:00+00:00",
            "totalValueUsdt": 123.45,
            "reserveUsdt": 10.0,
            "holdings": [
                {
                    "asset": "BTC",
                    "normalizedAsset": "BTC",
                    "analysisSymbol": "BTCUSDT",
                    "quantity": 0.01,
                    "currentPrice": 60000.0,
                    "currentValueUsdt": 600.0,
                    "holdingType": "Spot",
                    "isStableBalance": False,
                    "analysisExplanation": None,
                }
            ],
            "warnings": [],
            "diagnostics": {
                "credentialsConfigured": True,
                "fetchBalanceExecuted": True,
                "fetchBalanceSuccess": True,
                "authenticationStatus": "success",
                "nonZeroBalanceCount": 1,
                "mappedAssetCount": 0,
                "validMarketCount": 1,
                "successfullyValuedCount": 1,
                "aboveThresholdCount": 1,
                "finalHoldingCount": 1,
                "minimumHoldingUsdt": 1.0,
            },
        },
    )
    monkeypatch.setenv("API_AUTH_KEY", "test-api-key")
    unauth_response = client.get("/api/binance/portfolio")
    assert unauth_response.status_code == 401

    response = client.get("/api/binance/portfolio", headers={"X-API-Key": "test-api-key"})
    assert response.status_code == 200
    assert response.json()["holdings"][0]["analysisSymbol"] == "BTCUSDT"


def test_binance_signals_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runtime,
        "get_binance_signals_payload",
        lambda **_: {
            "timeframe": "4h",
            "generatedAt": "2026-08-14T00:00:00+00:00",
            "signals": [
                {
                    "symbol": "BTCUSDT",
                    "timeframe": "4h",
                    "status": "REAL_SIGNAL",
                    "signal": "BUY",
                    "confidence": 0.65,
                    "generatedAt": "2026-08-14T00:00:00+00:00",
                    "currentPrice": 60000.0,
                    "reasons": ["Reason"],
                    "evidence": [{"indicator": "scanner", "timeframe": "4h", "value": None, "valueJson": None, "isBullish": None, "note": "Note"}],
                    "indicatorSnapshot": {"rsi14": 55.0, "macdHistogram": 1.0, "atr14": 2.0, "lastClose": 60000.0},
                    "insufficientDataReason": None,
                    "isProxy": False,
                    "proxySymbol": None,
                    "isStale": False,
                    "source": "frozen_python_scan",
                }
            ],
        },
    )
    response = client.get("/api/binance/signals")
    assert response.status_code == 200
    assert response.json()["signals"][0]["signal"] == "BUY"


def test_binance_scanner_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runtime,
        "get_binance_scanner_payload",
        lambda **_: {
            "timeframe": "4h",
            "strategy": {"id": "frozen_python_scan", "code": "legacy_signal_scan", "name": "Frozen Python Scan", "enabled": True},
            "supportedUniverse": ["BTCUSDT"],
            "scannedSymbols": ["BTCUSDT"],
            "generatedAt": "2026-08-14T00:00:00+00:00",
            "results": [
                {
                    "symbol": "BTCUSDT",
                    "timeframe": "4h",
                    "strategyId": "frozen_python_scan",
                    "strategyCode": "legacy_signal_scan",
                    "strategyName": "Frozen Python Scan",
                    "signal": "BUY",
                    "confidence": 0.65,
                    "indicatorSummary": {"rsi14": 55.0, "macdHistogram": 1.0, "atr14": 2.0, "lastClose": 60000.0},
                    "riskVerdict": None,
                    "riskReasons": [],
                    "reasons": ["Reason"],
                    "evidence": ["Note"],
                    "timestamp": "2026-08-14T00:00:00+00:00",
                    "dataStatus": "READY",
                    "isOpportunity": True,
                    "rankScore": 0.65,
                    "isProxy": False,
                    "proxySymbol": None,
                }
            ],
        },
    )
    response = client.get("/api/binance/scanner")
    assert response.status_code == 200
    assert response.json()["results"][0]["isOpportunity"] is True


def test_psx_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "get_psx_scanner_payload", lambda **_: {"generatedAt": "2026-08-14T00:00:00+00:00", "results": [{"symbol": "MEBL", "status": "ok"}]})
    monkeypatch.setattr(runtime, "get_psx_fundamentals_payload", lambda **_: {"generatedAt": "2026-08-14T00:00:00+00:00", "results": [{"symbol": "MEBL", "fundamental_classification": "strong"}]})
    monkeypatch.setattr(runtime, "get_psx_fundamental_payload", lambda symbol: {"symbol": symbol, "provider_status": "ok"})
    monkeypatch.setattr(runtime, "get_psx_dividend_payload", lambda symbol: {"generatedAt": "2026-08-14T00:00:00+00:00", "symbol": symbol, "metrics": {"history_available": True}, "history": []})
    monkeypatch.setattr(runtime, "get_psx_compound_payload", lambda payload: {"symbol": payload["symbol"], "scenario_results": [], "historical_simulation_available": False, "historical_simulation_note": "deferred"})
    assert client.get("/api/psx/scanner").status_code == 200
    assert client.get("/api/psx/fundamentals").status_code == 200
    assert client.get("/api/psx/fundamentals/MEBL").status_code == 200
    assert client.get("/api/psx/dividends/MEBL").status_code == 200
    assert client.post("/api/psx/compound", json={"symbol": "MEBL", "initialInvestmentPkr": 100000, "horizonYears": 5, "reinvestDividends": True}).status_code == 200


def test_pmex_routes_preserve_proxy_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "get_pmex_scanner_payload", lambda **_: {"generatedAt": "2026-08-14T00:00:00+00:00", "results": [{"symbol": "GOLD", "metadata_coverage": "PROXY_ONLY", "contract_specific": False}]})
    monkeypatch.setattr(runtime, "get_pmex_instruments_payload", lambda: {"instruments": [{"canonical_symbol": "GOLD", "metadata_coverage": "PROXY_ONLY", "contract_specific": False}], "issues": []})
    monkeypatch.setattr(runtime, "get_pmex_backtest_payload", lambda symbol, lookback_days=365: {"symbol": symbol, "label": "Proxy-data simulation", "report": {"warnings": ["Proxy-data simulation only"]}})
    assert client.get("/api/pmex/scanner").status_code == 200
    instruments = client.get("/api/pmex/instruments")
    assert instruments.status_code == 200
    assert instruments.json()["instruments"][0]["metadata_coverage"] == "PROXY_ONLY"
    backtest = client.post("/api/pmex/backtest", json={"symbol": "GOLD", "lookbackDays": 365})
    assert backtest.status_code == 200
    assert backtest.json()["label"] == "Proxy-data simulation"


def test_invalid_symbol_and_provider_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "get_psx_fundamental_payload", lambda symbol: (_ for _ in ()).throw(errors.ResourceNotFoundError("Unsupported PSX symbol BAD")))
    response = client.get("/api/psx/fundamentals/BAD")
    assert response.status_code == 404

    monkeypatch.setattr(runtime, "get_pmex_scanner_payload", lambda **_: (_ for _ in ()).throw(errors.ProviderUnavailableError("provider down")))
    response = client.get("/api/pmex/scanner")
    assert response.status_code == 503


def test_malformed_compound_request_returns_422() -> None:
    response = client.post("/api/psx/compound", json={"symbol": "MEBL"})
    assert response.status_code == 422


def test_no_live_execution_routes_registered() -> None:
    registered = {route.path for route in app.routes}
    forbidden_fragments = ("/order", "/orders", "/futures", "/margin", "/leverage", "/withdraw", "/transfer", "/execute", "/broker")
    for fragment in forbidden_fragments:
        assert all(fragment not in path.lower() for path in registered)
