"""M3 regression tests: API protect-all middleware auth through TestClient."""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from fastapi.testclient import TestClient

import api.app as app_module
import api.runtime as runtime

if TYPE_CHECKING:
    import pytest

DUMMY_KEY = "m3-probe-test-key"


def _client(monkeypatch: pytest.MonkeyPatch, *, protect_all: bool) -> TestClient:
    monkeypatch.setenv("API_AUTH_KEY", DUMMY_KEY)
    if protect_all:
        monkeypatch.setenv("API_AUTH_PROTECT_ALL_ROUTES", "true")
    else:
        monkeypatch.delenv("API_AUTH_PROTECT_ALL_ROUTES", raising=False)
    monkeypatch.setattr(
        app_module,
        "_runtime",
        replace(app_module._runtime, protect_all_routes=protect_all),
    )
    monkeypatch.setattr(runtime, "get_health_payload", lambda: {
        "status": "ok", "version": "1.0.0", "timestamp": "2026-08-14T00:00:00+00:00",
        "services": {"api": "ok", "crypto": "available", "psx": "available", "pmex": "available"},
        "signal_only": True, "live_trading_enabled": False,
    })
    monkeypatch.setattr(runtime, "get_psx_fundamental_payload", lambda symbol: {
        "symbol": symbol, "provider_status": "ok",
    })
    monkeypatch.setattr(runtime, "get_binance_portfolio_snapshot", lambda: {
        "status": "CONNECTED",
        "baseCurrency": "USDT",
        "snapshotAt": "2026-08-14T00:00:00+00:00",
        "totalValueUsdt": 100.0,
        "reserveUsdt": 0.0,
        "holdings": [],
        "warnings": [],
        "diagnostics": {
            "credentialsConfigured": False,
            "fetchBalanceExecuted": False,
            "fetchBalanceSuccess": False,
            "authenticationStatus": "not_configured",
            "nonZeroBalanceCount": 0,
            "mappedAssetCount": 0,
            "validMarketCount": 0,
            "successfullyValuedCount": 0,
            "aboveThresholdCount": 0,
            "finalHoldingCount": 0,
            "minimumHoldingUsdt": 0.0,
        },
    })
    return TestClient(app_module.app, raise_server_exceptions=False)


def test_m3_protect_all_missing_key_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=True)
    r = client.get("/api/psx/fundamentals/MEBL")
    assert r.status_code == 401, f"status={r.status_code} body={r.text[:300]}"
    assert r.headers.get("www-authenticate") == "ApiKey"
    assert "invalid or missing api key" in r.text.lower()


def test_m3_protect_all_wrong_key_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=True)
    r = client.get("/api/psx/fundamentals/MEBL", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401, f"status={r.status_code} body={r.text[:300]}"
    assert DUMMY_KEY not in r.text


def test_m3_protect_all_valid_key_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=True)
    r = client.get("/api/psx/fundamentals/MEBL", headers={"X-API-Key": DUMMY_KEY})
    assert r.status_code == 200, f"status={r.status_code} body={r.text[:300]}"
    assert r.json().get("symbol") == "MEBL"


def test_m3_protect_all_health_remains_public(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=True)
    r = client.get("/api/healthz")
    assert r.status_code == 200


def test_m3_protect_off_portfolio_requires_key(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=False)
    r = client.get("/api/binance/portfolio")
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "ApiKey"
    assert "invalid or missing api key" in r.text.lower()


def test_m3_protect_off_portfolio_invalid_key_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=False)
    r = client.get("/api/binance/portfolio", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "ApiKey"
    assert DUMMY_KEY not in r.text


def test_m3_protect_off_portfolio_valid_key_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=False)
    r = client.get("/api/binance/portfolio", headers={"X-API-Key": DUMMY_KEY})
    assert r.status_code == 200, f"status={r.status_code} body={r.text[:300]}"
    assert r.json().get("status") == "CONNECTED"
    assert DUMMY_KEY not in r.text


def test_m3_protect_off_health_and_other_route_are_public(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, protect_all=False)
    assert client.get("/api/healthz").status_code == 200
    r = client.get("/api/psx/fundamentals/MEBL")
    assert r.status_code == 200
