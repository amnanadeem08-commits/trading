from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import api.runtime as api_runtime
from api.auth import is_all_routes_protected, verify_api_key
from api.config import get_api_runtime_config
from api.errors import ProviderUnavailableError, ResourceNotFoundError, UnsupportedTimeframeError
from api.schemas import (
    BinancePortfolioResponse,
    BinanceScannerResponse,
    BinanceSignalResponse,
    BinanceSignalsResponse,
    ErrorResponse,
    HealthResponse,
    PMEXBacktestRequestSchema,
    PMEXInstrumentsResponse,
    PMEXScannerResponse,
    PSXCompoundRequestBody,
    PSXDividendResponse,
    PSXFundamentalsResponse,
    PSXScannerResponse,
    WTSEAnalyzeRequest,
    WTSEDecisionResponse,
    WTSEStrategiesResponse,
    WTSEStatusResponse,
)
from api.snapshot_cache import SnapshotEnvelope, SnapshotMetadata


@asynccontextmanager
async def lifespan(_app: FastAPI):
    api_runtime.start_background_refresh()
    try:
        yield
    finally:
        api_runtime.shutdown_background_refresh()


app = FastAPI(title="Khaldun Trade API", version="1.0.0", lifespan=lifespan)
_runtime = get_api_runtime_config()
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_runtime.allowed_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=[
        "X-API-Cached",
        "X-API-Stale",
        "X-API-Refresh-In-Progress",
        "X-API-Cache-Key",
        "X-API-Cache-Age-Seconds",
        "X-API-Cache-TTL-Seconds",
        "WWW-Authenticate",
    ],
)


@app.middleware("http")
async def enforce_route_security_policy(request: Request, call_next: Any) -> Response:
    if _runtime.protect_all_routes or is_all_routes_protected():
        public_paths = {"/api/healthz", "/docs", "/redoc", "/openapi.json"}
        if request.url.path not in public_paths:
            try:
                verify_api_key(request)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code,
                    content={"detail": exc.detail},
                    headers=exc.headers or {},
                )
    return await call_next(request)


@app.exception_handler(ResourceNotFoundError)
async def _handle_not_found(_request, error: ResourceNotFoundError):
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.exception_handler(UnsupportedTimeframeError)
async def _handle_bad_timeframe(_request, error: UnsupportedTimeframeError):
    return JSONResponse(status_code=422, content={"detail": str(error)})


@app.exception_handler(ProviderUnavailableError)
async def _handle_provider_error(_request, error: ProviderUnavailableError):
    return JSONResponse(status_code=503, content={"detail": str(error)})


def _coerce_envelope(value: object) -> SnapshotEnvelope:
    if isinstance(value, SnapshotEnvelope):
        return value
    return SnapshotEnvelope(
        payload=value,
        metadata=SnapshotMetadata(
            cache_key="direct",
            cached=False,
            stale=False,
            refresh_in_progress=False,
            generated_at=None,
            age_seconds=None,
            ttl_seconds=0.0,
            last_error=None,
        ),
    )


def _invoke_runtime(func, *args, refresh: bool, **kwargs):
    try:
        return func(*args, force_refresh=refresh, **kwargs)
    except TypeError as error:
        if "force_refresh" not in str(error):
            raise
        return func(*args, **kwargs)


def _apply_cache_headers(response: Response, metadata: SnapshotMetadata) -> None:
    response.headers["X-API-Cached"] = str(metadata.cached).lower()
    response.headers["X-API-Stale"] = str(metadata.stale).lower()
    response.headers["X-API-Refresh-In-Progress"] = str(metadata.refresh_in_progress).lower()
    response.headers["X-API-Cache-Key"] = metadata.cache_key
    if metadata.age_seconds is not None:
        response.headers["X-API-Cache-Age-Seconds"] = f"{metadata.age_seconds:.4f}"
    if metadata.ttl_seconds:
        response.headers["X-API-Cache-TTL-Seconds"] = f"{metadata.ttl_seconds:.4f}"
    if metadata.last_error:
        response.headers["X-API-Cache-Last-Error"] = metadata.last_error[:200]


@app.get("/api/healthz", response_model=HealthResponse, responses={500: {"model": ErrorResponse}})
def healthz(response: Response, refresh: bool = Query(default=False)) -> Any:
    envelope = _coerce_envelope(_invoke_runtime(api_runtime.get_health_payload, refresh=refresh))
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/binance/portfolio",
    response_model=BinancePortfolioResponse,
    dependencies=[Depends(verify_api_key)],
    responses={
        401: {"model": ErrorResponse, "description": "Invalid or missing API key"},
        500: {"model": ErrorResponse},
    },
)
def binance_portfolio(response: Response, refresh: bool = Query(default=False)) -> Any:
    envelope = _coerce_envelope(
        _invoke_runtime(api_runtime.get_binance_portfolio_snapshot, refresh=refresh)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/binance/signals",
    response_model=BinanceSignalsResponse,
    responses={422: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def binance_signals(
    response: Response,
    timeframe: str | None = Query(default=None),
    symbols: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    parsed = [item.strip() for item in symbols.split(",") if item.strip()] if symbols else None
    envelope = _coerce_envelope(
        _invoke_runtime(
            api_runtime.get_binance_signals_payload,
            refresh=refresh,
            symbols=parsed,
            timeframe=timeframe,
        )
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/binance/signals/{symbol}",
    response_model=BinanceSignalResponse,
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
def binance_signal(
    response: Response,
    symbol: str,
    timeframe: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    envelope = _coerce_envelope(
        _invoke_runtime(
            api_runtime.get_binance_signal_payload, symbol, refresh=refresh, timeframe=timeframe
        )
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/binance/scanner",
    response_model=BinanceScannerResponse,
    responses={422: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def binance_scanner(
    response: Response,
    timeframe: str | None = Query(default=None),
    symbols: str | None = Query(default=None),
    strategy: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    del strategy
    parsed = [item.strip() for item in symbols.split(",") if item.strip()] if symbols else None
    envelope = _coerce_envelope(
        _invoke_runtime(
            api_runtime.get_binance_scanner_payload,
            refresh=refresh,
            symbols=parsed,
            timeframe=timeframe,
        )
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/psx/scanner", response_model=PSXScannerResponse, responses={503: {"model": ErrorResponse}}
)
def psx_scanner(
    response: Response,
    symbols: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    parsed = [item.strip() for item in symbols.split(",") if item.strip()] if symbols else None
    envelope = _coerce_envelope(
        _invoke_runtime(api_runtime.get_psx_scanner_payload, refresh=refresh, symbols=parsed)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/psx/fundamentals",
    response_model=PSXFundamentalsResponse,
    responses={503: {"model": ErrorResponse}},
)
def psx_fundamentals(
    response: Response,
    symbols: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    parsed = [item.strip() for item in symbols.split(",") if item.strip()] if symbols else None
    envelope = _coerce_envelope(
        _invoke_runtime(api_runtime.get_psx_fundamentals_payload, refresh=refresh, symbols=parsed)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/psx/fundamentals/{symbol}",
    responses={404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def psx_fundamental(response: Response, symbol: str, refresh: bool = Query(default=False)):
    envelope = _coerce_envelope(
        _invoke_runtime(api_runtime.get_psx_fundamental_payload, symbol, refresh=refresh)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/psx/dividends/{symbol}",
    response_model=PSXDividendResponse,
    responses={404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def psx_dividend(response: Response, symbol: str, refresh: bool = Query(default=False)):
    envelope = _coerce_envelope(
        _invoke_runtime(api_runtime.get_psx_dividend_payload, symbol, refresh=refresh)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.post(
    "/api/psx/compound",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
def psx_compound(
    response: Response, body: PSXCompoundRequestBody, refresh: bool = Query(default=False)
):
    envelope = _coerce_envelope(
        _invoke_runtime(
            api_runtime.get_psx_compound_payload, body.model_dump(mode="python"), refresh=refresh
        )
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/pmex/scanner",
    response_model=PMEXScannerResponse,
    responses={503: {"model": ErrorResponse}},
)
def pmex_scanner(
    response: Response,
    symbols: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    parsed = [item.strip() for item in symbols.split(",") if item.strip()] if symbols else None
    envelope = _coerce_envelope(
        _invoke_runtime(api_runtime.get_pmex_scanner_payload, refresh=refresh, symbols=parsed)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/pmex/instruments",
    response_model=PMEXInstrumentsResponse,
    responses={503: {"model": ErrorResponse}},
)
def pmex_instruments(response: Response, refresh: bool = Query(default=False)):
    envelope = _coerce_envelope(
        _invoke_runtime(api_runtime.get_pmex_instruments_payload, refresh=refresh)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.post(
    "/api/pmex/backtest",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
def pmex_backtest(response: Response, body: PMEXBacktestRequestSchema):
    envelope = _coerce_envelope(
        api_runtime.get_pmex_backtest_payload(body.symbol, lookback_days=body.lookbackDays)
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/wtse/status",
    response_model=WTSEStatusResponse,
    responses={503: {"model": ErrorResponse}},
)
def wtse_status(response: Response):
    envelope = _coerce_envelope(api_runtime.get_wtse_status_payload())
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.get(
    "/api/wtse/strategies",
    response_model=WTSEStrategiesResponse,
    responses={503: {"model": ErrorResponse}},
)
def wtse_strategies(response: Response):
    envelope = _coerce_envelope(api_runtime.get_wtse_strategies_payload())
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload


@app.post(
    "/api/wtse/analyze",
    response_model=WTSEDecisionResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
def wtse_analyze(response: Response, body: WTSEAnalyzeRequest):
    envelope = _coerce_envelope(
        api_runtime.get_wtse_analyze_payload(body.model_dump(mode="python"))
    )
    _apply_cache_headers(response, envelope.metadata)
    return envelope.payload

