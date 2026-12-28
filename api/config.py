from __future__ import annotations

import os
from dataclasses import dataclass

from config.settings import get_settings

_DEFAULT_ALLOWED_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)


@dataclass(frozen=True)
class ApiCacheConfig:
    background_enabled: bool
    background_poll_seconds: float
    background_startup_delay_seconds: float
    max_workers: int
    health_ttl_seconds: float
    binance_portfolio_ttl_seconds: float
    crypto_scan_ttl_seconds: float
    crypto_scan_refresh_seconds: float
    psx_scanner_ttl_seconds: float
    psx_scanner_refresh_seconds: float
    psx_fundamentals_ttl_seconds: float
    psx_fundamentals_refresh_seconds: float
    psx_fundamental_detail_ttl_seconds: float
    psx_dividends_ttl_seconds: float
    psx_compound_context_ttl_seconds: float
    pmex_scanner_ttl_seconds: float
    pmex_scanner_refresh_seconds: float
    pmex_instruments_ttl_seconds: float


@dataclass(frozen=True)
class ApiRuntimeConfig:
    host: str
    port: int
    allowed_origins: tuple[str, ...]
    cache: ApiCacheConfig
    auth_key: str | None = None
    auth_header_name: str = "X-API-Key"
    protect_all_routes: bool = False


def _split_origins(raw: str | None) -> tuple[str, ...]:
    values = [item.strip() for item in (raw or "").split(",") if item.strip()]
    return tuple(dict.fromkeys(values)) or _DEFAULT_ALLOWED_ORIGINS


def _get_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a number.") from error


def _get_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer.") from error


def _get_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean.")


def _build_cache_config() -> ApiCacheConfig:
    return ApiCacheConfig(
        background_enabled=_get_bool("API_CACHE_BACKGROUND_ENABLED", True),
        background_poll_seconds=_get_float("API_CACHE_BACKGROUND_POLL_SECONDS", 5.0),
        background_startup_delay_seconds=_get_float(
            "API_CACHE_BACKGROUND_STARTUP_DELAY_SECONDS", 5.0
        ),
        max_workers=_get_int("API_CACHE_MAX_WORKERS", 4),
        health_ttl_seconds=_get_float("API_HEALTH_TTL_SECONDS", 5.0),
        binance_portfolio_ttl_seconds=_get_float("API_BINANCE_PORTFOLIO_TTL_SECONDS", 20.0),
        crypto_scan_ttl_seconds=_get_float("API_CRYPTO_SCAN_TTL_SECONDS", 120.0),
        crypto_scan_refresh_seconds=_get_float("API_CRYPTO_SCAN_REFRESH_SECONDS", 120.0),
        psx_scanner_ttl_seconds=_get_float("API_PSX_SCANNER_TTL_SECONDS", 300.0),
        psx_scanner_refresh_seconds=_get_float("API_PSX_SCANNER_REFRESH_SECONDS", 300.0),
        psx_fundamentals_ttl_seconds=_get_float("API_PSX_FUNDAMENTALS_TTL_SECONDS", 1800.0),
        psx_fundamentals_refresh_seconds=_get_float("API_PSX_FUNDAMENTALS_REFRESH_SECONDS", 1800.0),
        psx_fundamental_detail_ttl_seconds=_get_float(
            "API_PSX_FUNDAMENTAL_DETAIL_TTL_SECONDS", 1800.0
        ),
        psx_dividends_ttl_seconds=_get_float("API_PSX_DIVIDENDS_TTL_SECONDS", 3600.0),
        psx_compound_context_ttl_seconds=_get_float("API_PSX_COMPOUND_CONTEXT_TTL_SECONDS", 1800.0),
        pmex_scanner_ttl_seconds=_get_float("API_PMEX_SCANNER_TTL_SECONDS", 300.0),
        pmex_scanner_refresh_seconds=_get_float("API_PMEX_SCANNER_REFRESH_SECONDS", 300.0),
        pmex_instruments_ttl_seconds=_get_float("API_PMEX_INSTRUMENTS_TTL_SECONDS", 3600.0),
    )


def get_api_runtime_config() -> ApiRuntimeConfig:
    get_settings()
    host = (os.getenv("API_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    port_raw = (os.getenv("API_PORT") or "8000").strip() or "8000"
    try:
        port = int(port_raw)
    except ValueError as error:
        raise ValueError("API_PORT must be an integer.") from error
    origins = _split_origins(os.getenv("API_ALLOWED_ORIGINS") or os.getenv("CORS_ALLOWED_ORIGINS"))
    auth_key = (os.getenv("API_AUTH_KEY") or os.getenv("API_KEY") or "").strip() or None
    auth_header_name = (os.getenv("API_AUTH_HEADER_NAME") or "X-API-Key").strip() or "X-API-Key"
    protect_all_routes = _get_bool("API_AUTH_PROTECT_ALL_ROUTES", False)
    return ApiRuntimeConfig(
        host=host,
        port=port,
        allowed_origins=origins,
        cache=_build_cache_config(),
        auth_key=auth_key,
        auth_header_name=auth_header_name,
        protect_all_routes=protect_all_routes,
    )
