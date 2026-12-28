"""Automated unit test suite for FastAPI security hardening.

Verifies:
1. Missing API key returns 401 Unauthorized with WWW-Authenticate header.
2. Invalid API key returns 401 Unauthorized with WWW-Authenticate header.
3. Valid API key returns authenticated Identity.
4. Fail-closed behavior when server-side API key is unconfigured or empty.
5. Constant-time comparison using hmac.compare_digest.
6. Sensitive endpoint protection on /api/binance/portfolio.
7. Public health-check accessibility on /api/healthz without authentication.
8. Non-leakage of API keys in logs or error details.
9. Support for custom API key header names.
10. ConstantTimeApiKeyProvider contract compliance.
"""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from fastapi import HTTPException, Response
from fastapi.routing import APIRoute
from starlette.requests import Request

import api.runtime as api_runtime
from api.app import app, binance_portfolio, healthz
from api.auth import (
    ConstantTimeApiKeyProvider,
    get_api_key_header_name,
    get_server_api_key,
    is_all_routes_protected,
    verify_api_key,
)


def _build_request(
    path: str = "/api/binance/portfolio",
    headers: dict[str, str] | None = None,
    method: str = "GET",
) -> Request:
    """Construct a lightweight Starlette Request without background threads."""
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode("latin-1"),
        "headers": raw_headers,
    }
    return Request(scope)


# ---------------------------------------------------------------------------
# 1. Server Configuration & Fail-Closed Behavior
# ---------------------------------------------------------------------------


def test_get_server_api_key_reads_auth_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "test-auth-key-1234")
    monkeypatch.delenv("API_KEY", raising=False)
    assert get_server_api_key() == "test-auth-key-1234"


def test_get_server_api_key_falls_back_to_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_AUTH_KEY", raising=False)
    monkeypatch.setenv("API_KEY", "fallback-key-5678")
    assert get_server_api_key() == "fallback-key-5678"


def test_get_server_api_key_returns_none_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_AUTH_KEY", raising=False)
    monkeypatch.delenv("API_KEY", raising=False)
    assert get_server_api_key() is None


def test_get_server_api_key_returns_none_on_whitespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "   \t  \n  ")
    assert get_server_api_key() is None


def test_verify_api_key_fails_closed_when_server_key_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("API_AUTH_KEY", raising=False)
    monkeypatch.delenv("API_KEY", raising=False)

    req = _build_request(headers={"X-API-Key": "any-attempted-key"})
    with pytest.raises(HTTPException) as exc_info:
        verify_api_key(req, api_key_header="any-attempted-key")

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Authentication configuration missing on server"
    assert exc_info.value.headers == {"WWW-Authenticate": "ApiKey"}


# ---------------------------------------------------------------------------
# 2. Authentication Verification (Missing, Invalid, Valid)
# ---------------------------------------------------------------------------


def test_verify_api_key_rejects_missing_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "secure-token-abcdef")

    req = _build_request(headers={})
    with pytest.raises(HTTPException) as exc_info:
        verify_api_key(req, api_key_header=None)

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Invalid or missing API key"
    assert exc_info.value.headers == {"WWW-Authenticate": "ApiKey"}


def test_verify_api_key_rejects_empty_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "secure-token-abcdef")

    req = _build_request(headers={"X-API-Key": "   "})
    with pytest.raises(HTTPException) as exc_info:
        verify_api_key(req, api_key_header="   ")

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Invalid or missing API key"
    assert exc_info.value.headers == {"WWW-Authenticate": "ApiKey"}


def test_verify_api_key_rejects_invalid_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "correct-secret-999")

    req = _build_request(headers={"X-API-Key": "wrong-secret-000"})
    with pytest.raises(HTTPException) as exc_info:
        verify_api_key(req, api_key_header="wrong-secret-000")

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Invalid or missing API key"
    assert exc_info.value.headers == {"WWW-Authenticate": "ApiKey"}


def test_verify_api_key_accepts_valid_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "correct-secret-999")

    req = _build_request(headers={"X-API-Key": "correct-secret-999"})
    identity = verify_api_key(req, api_key_header="correct-secret-999")

    assert identity.identity_id == "api_client"
    assert "client" in identity.roles
    assert "portfolio_read" in identity.roles
    assert identity.attributes.get("authenticated_by") == "api_key"


def test_verify_api_key_resolves_key_from_request_headers_if_parameter_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "my-secret-key-42")

    req = _build_request(headers={"X-API-Key": "my-secret-key-42"})
    identity = verify_api_key(req, api_key_header=None)

    assert identity.identity_id == "api_client"


# ---------------------------------------------------------------------------
# 3. Constant-Time Comparison Verification
# ---------------------------------------------------------------------------


def test_verify_api_key_uses_hmac_compare_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "expected-secret-key")

    req = _build_request(headers={"X-API-Key": "provided-test-key"})

    with patch("hmac.compare_digest", return_value=True) as mock_compare:
        identity = verify_api_key(req, api_key_header="provided-test-key")
        assert identity.identity_id == "api_client"
        mock_compare.assert_called_once_with(
            b"provided-test-key",
            b"expected-secret-key",
        )


# ---------------------------------------------------------------------------
# 4. Security Log & Response Non-Leakage
# ---------------------------------------------------------------------------


def test_verify_api_key_does_not_log_sensitive_secrets(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sensitive_server_key = "super-secret-server-vault-key-777"
    sensitive_attempted_key = "attacker-injected-credential-888"

    monkeypatch.setenv("API_AUTH_KEY", sensitive_server_key)

    req = _build_request(
        path="/api/binance/portfolio",
        headers={"X-API-Key": sensitive_attempted_key},
    )

    with caplog.at_level(logging.WARNING), pytest.raises(HTTPException):
        verify_api_key(req, api_key_header=sensitive_attempted_key)

    for record in caplog.records:
        assert sensitive_server_key not in record.message
        assert sensitive_attempted_key not in record.message


# ---------------------------------------------------------------------------
# 5. Header Configuration & Provider Compliance
# ---------------------------------------------------------------------------


def test_custom_header_name_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_HEADER_NAME", "X-Custom-Auth")
    assert get_api_key_header_name() == "X-Custom-Auth"

    monkeypatch.setenv("API_AUTH_KEY", "custom-secret-key")
    req = _build_request(headers={"X-Custom-Auth": "custom-secret-key"})
    identity = verify_api_key(req, api_key_header=None)
    assert identity.identity_id == "api_client"


def test_constant_time_api_key_provider_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AUTH_KEY", "provider-secret")
    provider = ConstantTimeApiKeyProvider()

    assert provider.validate_key("wrong") is None
    assert provider.validate_key("") is None

    identity = provider.validate_key("provider-secret")
    assert identity is not None
    assert identity.identity_id == "api_client"


def test_is_all_routes_protected_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_AUTH_PROTECT_ALL_ROUTES", raising=False)
    assert is_all_routes_protected() is False

    monkeypatch.setenv("API_AUTH_PROTECT_ALL_ROUTES", "true")
    assert is_all_routes_protected() is True

    monkeypatch.setenv("API_AUTH_PROTECT_ALL_ROUTES", "0")
    assert is_all_routes_protected() is False


# ---------------------------------------------------------------------------
# 6. Route Protection & Health Check Behavior
# ---------------------------------------------------------------------------


def test_binance_portfolio_route_has_verify_api_key_dependency() -> None:
    """Verify that /api/binance/portfolio is protected by verify_api_key dependency."""
    portfolio_routes = [
        r for r in app.routes if isinstance(r, APIRoute) and r.path == "/api/binance/portfolio"
    ]
    assert len(portfolio_routes) == 1
    route = portfolio_routes[0]

    # Verify dependency is registered on the route
    dependency_callables = [d.dependency for d in route.dependencies]
    assert verify_api_key in dependency_callables

    # Verify 401 response model is declared in OpenAPI schema
    assert 401 in route.responses
    assert route.responses[401]["description"] == "Invalid or missing API key"


def test_healthz_route_remains_public_without_auth_dependency() -> None:
    """Verify that /api/healthz has no authentication dependency."""
    health_routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path == "/api/healthz"]
    assert len(health_routes) == 1
    route = health_routes[0]

    dependency_callables = [d.dependency for d in route.dependencies]
    assert verify_api_key not in dependency_callables


def test_healthz_endpoint_handler_succeeds_without_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct execution of healthz handler does not require authentication credentials."""
    monkeypatch.setattr(
        api_runtime,
        "get_health_payload",
        lambda: {
            "status": "ok",
            "version": "1.0.0",
            "timestamp": "2026-10-31T00:00:00+00:00",
            "services": {
                "api": "ok",
                "crypto": "available",
                "psx": "available",
                "pmex": "available",
            },
            "signal_only": True,
            "live_trading_enabled": False,
        },
    )
    res = Response()
    payload = healthz(res, refresh=False)
    assert payload["status"] == "ok"
    assert payload["live_trading_enabled"] is False


def test_binance_portfolio_endpoint_handler_executes_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct execution of binance_portfolio handler retrieves snapshot safely."""
    monkeypatch.setattr(
        api_runtime,
        "get_binance_portfolio_snapshot",
        lambda: {
            "status": "CONNECTED",
            "baseCurrency": "USDT",
            "snapshotAt": "2026-10-31T00:00:00+00:00",
            "totalValueUsdt": 500.0,
            "reserveUsdt": 50.0,
            "holdings": [],
            "warnings": [],
            "diagnostics": {
                "credentialsConfigured": True,
                "fetchBalanceExecuted": True,
                "fetchBalanceSuccess": True,
                "authenticationStatus": "success",
            },
        },
    )
    res = Response()
    payload = binance_portfolio(res, refresh=False)
    assert payload["status"] == "CONNECTED"
    assert payload["totalValueUsdt"] == 500.0


def test_verify_api_key_direct_call_default_security_never_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct handler call without injected header must return 401, never 500."""
    monkeypatch.setenv("API_AUTH_KEY", "direct-call-key")
    with pytest.raises(HTTPException) as missing:
        verify_api_key(_build_request())
    assert missing.value.status_code == 401
    with pytest.raises(HTTPException) as wrong:
        verify_api_key(_build_request(headers={"X-API-Key": "wrong"}))
    assert wrong.value.status_code == 401
    identity = verify_api_key(_build_request(headers={"X-API-Key": "direct-call-key"}))
    assert identity.identity_id == "api_client"


def test_no_forbidden_order_or_broker_execution_routes_registered() -> None:
    """Verify that no order generation, live execution, or broker routes exist on the API."""
    forbidden = {"order", "orders", "trade", "buy", "sell", "withdraw", "deposit", "execute"}
    for route in app.routes:
        path = getattr(route, "path", "").lower()
        parts = set(path.strip("/").split("/"))
        assert forbidden.isdisjoint(parts), f"Forbidden route exposed: {path}"
