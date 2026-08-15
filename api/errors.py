from __future__ import annotations

from fastapi import HTTPException


class ProviderUnavailableError(RuntimeError):
    """Safe wrapper for upstream temporary failures."""


class ResourceNotFoundError(RuntimeError):
    """Raised when a requested symbol/resource is unsupported."""


class UnsupportedTimeframeError(ValueError):
    """Raised when the frozen backend does not support a requested timeframe."""


def http_error(status_code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=detail)
