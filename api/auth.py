"""API key authentication and security enforcement for FastAPI backend.

Provides constant-time verification for incoming API requests, protects
sensitive financial endpoints (such as portfolio balances and valuations),
and fails closed when server-side credentials are not configured.
"""

from __future__ import annotations

import hmac
import logging
import os
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from security.api_keys import ApiKeyProvider
from security.models import Identity

logger = logging.getLogger(__name__)

API_DEFAULT_KEY_HEADER = "X-API-Key"

api_key_header_scheme = APIKeyHeader(
    name=API_DEFAULT_KEY_HEADER,
    auto_error=False,
    description="API authentication key passed via request header",
)


def get_api_key_header_name() -> str:
    """Return the configured header name used to pass API keys."""
    raw = (os.getenv("API_AUTH_HEADER_NAME") or API_DEFAULT_KEY_HEADER).strip()
    return raw or API_DEFAULT_KEY_HEADER


def get_server_api_key() -> str | None:
    """Retrieve the configured server API authentication key.

    Fails closed: returns None if neither API_AUTH_KEY nor API_KEY is set,
    or if the configured value consists solely of whitespace.
    """
    key = os.getenv("API_AUTH_KEY") or os.getenv("API_KEY")
    if key is not None:
        key = key.strip()
        if not key:
            return None
    return key


def is_all_routes_protected() -> bool:
    """Return whether all non-health routes require API key authentication."""
    raw = (os.getenv("API_AUTH_PROTECT_ALL_ROUTES") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


class ConstantTimeApiKeyProvider(ApiKeyProvider):
    """ApiKeyProvider implementation utilizing constant-time comparison against server key."""

    def __init__(self, server_key: str | None = None) -> None:
        self._server_key = server_key

    def _resolve_server_key(self) -> str | None:
        if self._server_key is not None:
            return self._server_key
        return get_server_api_key()

    def validate_key(self, api_key: str) -> Identity | None:
        server_key = self._resolve_server_key()
        if not server_key or not api_key:
            return None
        if not hmac.compare_digest(api_key.encode("utf-8"), server_key.encode("utf-8")):
            return None
        return Identity(
            identity_id="api_client",
            roles=("client", "portfolio_read"),
            attributes={"authenticated_by": "api_key"},
        )


def verify_api_key(
    request: Request,
    api_key_header: str | None = Security(api_key_header_scheme),
) -> Identity:
    """Verify incoming API key header against the server configured API key.

    Security & Safety Guarantees:
    1. Constant-time comparison via hmac.compare_digest to prevent side-channel timing attacks.
    2. Fail closed: Missing or empty server-side API key configuration raises 401 Unauthorized.
    3. Missing or invalid request header raises 401 Unauthorized with WWW-Authenticate header.
    4. Credential values are NEVER logged, formatted into error details, or exposed in responses.
    """
    server_key = get_server_api_key()
    header_name = get_api_key_header_name()

    # Fail closed if server has no configured API key
    if not server_key:
        logger.warning(
            "API authentication failed: server API key is not configured (method=%s, path=%s)",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication configuration missing on server",
            headers={"WWW-Authenticate": "ApiKey"},
        )

    # Resolve header from FastAPI Security scheme or direct header lookup.
    # Direct handler calls can receive the Security() default object instead of
    # a string, so accept only a real string header value.
    provided_key = api_key_header if isinstance(api_key_header, str) else None
    if not provided_key:
        provided_key = request.headers.get(header_name) or request.headers.get(header_name.lower())

    if not isinstance(provided_key, str) or not provided_key.strip():
        logger.warning(
            "API authentication failed: missing credentials (method=%s, path=%s)",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "ApiKey"},
        )

    provided_key_clean = provided_key.strip()
    is_valid = hmac.compare_digest(
        provided_key_clean.encode("utf-8"),
        server_key.encode("utf-8"),
    )

    if not is_valid:
        logger.warning(
            "API authentication failed: invalid credentials (method=%s, path=%s)",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "ApiKey"},
        )

    return Identity(
        identity_id="api_client",
        roles=("client", "portfolio_read"),
        attributes={"authenticated_by": "api_key"},
    )


require_api_key = verify_api_key
AuthenticatedIdentity = Annotated[Identity, Depends(verify_api_key)]
