from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
import math
from typing import Any, Sequence

import pandas as pd

from api.config import get_api_runtime_config
from api.errors import ProviderUnavailableError, ResourceNotFoundError, UnsupportedTimeframeError
from api.snapshot_cache import SnapshotCache, SnapshotEnvelope, SnapshotMetadata, SnapshotPolicy
from config.settings import PortfolioSyncSettings, get_settings
from connectors.binance_spot_portfolio import BinanceSpotPortfolioGateway, PortfolioAuthenticationError
from connectors.pmex_foundation import PMEXHistoricalDataProvider, normalize_pmex_instrument
from connectors.psx_foundation import PSXHistoricalDataProvider
from connectors.psx_fundamentals import PSXFundamentalsProvider
from core.signal_universe import configured_crypto_symbols, configured_psx_symbols
from legacy_config import SIGNAL_ONLY, TIMEFRAME
from main import scan_market
from models.psx_compound import (
    PSXCompoundRequest,
    PSXCompoundScenarioBundle,
    PSXCompoundScenarioName,
    PSXContributionTiming,
    PSXShareMode,
)
from pmex.backtest import run_pmex_proxy_backtest
from pmex.scanner import scan_pmex_market
from portfolio_sync.contracts import PortfolioSyncDiagnostics, PortfolioWarningCode
from portfolio_sync.service import PortfolioSyncService, unavailable_result
from psx.compound import (
    PSXCompoundValidationError,
    analyze_psx_compound_bundle,
    build_custom_assumptions,
    build_psx_compound_context,
    compare_reinvestment_effect,
    project_psx_compound,
)
from psx.fundamentals import analyze_psx_fundamentals, scan_psx_fundamentals
from psx.scanner import scan_psx_market

_CONFIDENCE_MAP = {"high": 0.85, "medium": 0.65, "low": 0.4, "n/a": 0.0}
_STATIC_STRATEGY = {
    "id": "frozen_python_scan",
    "code": "legacy_signal_scan",
    "name": "Frozen Python Scan",
    "enabled": True,
}
_RUNTIME_CONFIG = get_api_runtime_config()
_CACHE_CONFIG = _RUNTIME_CONFIG.cache
_SNAPSHOT_CACHE = SnapshotCache(
    max_workers=_CACHE_CONFIG.max_workers,
    background_enabled=_CACHE_CONFIG.background_enabled,
    background_poll_seconds=_CACHE_CONFIG.background_poll_seconds,
    background_startup_delay_seconds=_CACHE_CONFIG.background_startup_delay_seconds,
)
_SHARED_PSX_HISTORY_PROVIDER = PSXHistoricalDataProvider()
_SHARED_PSX_FUNDAMENTALS_PROVIDER = PSXFundamentalsProvider(history_provider=_SHARED_PSX_HISTORY_PROVIDER)
_SHARED_PMEX_PROVIDER = PMEXHistoricalDataProvider()


def start_background_refresh() -> None:
    _SNAPSHOT_CACHE.start()


def shutdown_background_refresh() -> None:
    _SNAPSHOT_CACHE.shutdown()


def reset_runtime_state() -> None:
    _SNAPSHOT_CACHE.clear()


def get_snapshot_cache_status() -> dict[str, dict[str, Any]]:
    return _SNAPSHOT_CACHE.status()


def _direct_envelope(payload: Any) -> SnapshotEnvelope:
    return SnapshotEnvelope(
        payload=payload,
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


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def ensure_supported_timeframe(timeframe: str | None) -> str:
    resolved = (timeframe or TIMEFRAME).strip()
    if resolved != TIMEFRAME:
        raise UnsupportedTimeframeError(
            f"The frozen Python backend currently supports the configured timeframe {TIMEFRAME!r} only."
        )
    return resolved


def _safe_number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def safe_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): safe_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [safe_json(item) for item in value]
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if hasattr(value, "model_dump"):
        return safe_json(value.model_dump(mode="python"))
    return value


def _normalized_tuple(values: Sequence[str] | None, *, upper: bool = False) -> tuple[str, ...]:
    if not values:
        return ()
    seen: dict[str, None] = {}
    for raw in values:
        text = str(raw).strip()
        if not text:
            continue
        if upper:
            text = text.upper()
        seen[text] = None
    return tuple(seen.keys())


def _cache_key(prefix: str, *parts: object) -> str:
    rendered: list[str] = [prefix]
    for part in parts:
        if isinstance(part, (list, tuple)):
            rendered.append(",".join(str(item) for item in part) or "default")
        else:
            rendered.append(str(part or "default"))
    return "|".join(rendered)


def _configured_credentials() -> tuple[str, str]:
    import os

    key = str(os.getenv("BINANCE_API_KEY") or "").strip()
    secret = str(os.getenv("BINANCE_API_SECRET") or "").strip()
    return key, secret


def _portfolio_gateway_and_balances(settings: PortfolioSyncSettings):
    key, secret = _configured_credentials()
    if not key or not secret:
        diagnostics = PortfolioSyncDiagnostics(
            portfolio_sync_enabled=settings.enabled,
            credentials_loaded=False,
        )
        return unavailable_result(
            PortfolioWarningCode.MISSING_CREDENTIALS,
            "Read-only Binance API credentials are not configured.",
            diagnostics=diagnostics,
        ), 0.0

    try:
        gateway = BinanceSpotPortfolioGateway.from_credentials(
            api_key=key,
            api_secret=secret,
            timeout_milliseconds=settings.timeout_milliseconds,
            max_retries=settings.max_retries,
        )
    except PortfolioAuthenticationError as error:
        diagnostics = PortfolioSyncDiagnostics(
            portfolio_sync_enabled=settings.enabled,
            credentials_loaded=False,
        )
        return unavailable_result(
            PortfolioWarningCode.MISSING_CREDENTIALS,
            str(error),
            diagnostics=diagnostics,
        ), 0.0

    try:
        balances = gateway.fetch_balances()
    except Exception:
        service = PortfolioSyncService(gateway, settings)
        return service.sync(), 0.0

    reserve = sum(balance.quantity for balance in balances if balance.asset.upper() == settings.quote_asset.upper())
    service = PortfolioSyncService(gateway, settings)
    result = service._build_result(balances)
    return result, reserve


def _compute_binance_portfolio_snapshot() -> dict[str, Any]:
    settings = get_settings().portfolio_sync
    if not settings.enabled:
        result = unavailable_result(
            PortfolioWarningCode.SYNC_DISABLED,
            "Portfolio sync is disabled in config/portfolio_sync.yaml.",
            diagnostics=PortfolioSyncDiagnostics(portfolio_sync_enabled=False),
        )
        reserve = 0.0
    else:
        result, reserve = _portfolio_gateway_and_balances(settings)

    diagnostics = result.diagnostics
    warnings = [
        {
            "code": warning.code.value,
            "message": warning.message,
            "asset": warning.asset,
        }
        for warning in result.warnings
    ]
    holdings = [
        {
            "asset": holding.asset,
            "normalizedAsset": holding.asset,
            "analysisSymbol": holding.analysis_symbol,
            "quantity": holding.quantity,
            "currentPrice": holding.current_price,
            "currentValueUsdt": holding.current_value_usdt,
            "holdingType": holding.holding_type,
            "isStableBalance": holding.is_stable_balance,
            "analysisExplanation": holding.analysis_explanation,
        }
        for holding in result.holdings
    ]
    fatal_codes = {
        PortfolioWarningCode.MISSING_CREDENTIALS.value,
        PortfolioWarningCode.AUTHENTICATION_FAILED.value,
        PortfolioWarningCode.ACCOUNT_UNAVAILABLE.value,
        PortfolioWarningCode.API_TIMEOUT.value,
    }
    warning_codes = {warning["code"] for warning in warnings}
    if not diagnostics.credentials_loaded or PortfolioWarningCode.MISSING_CREDENTIALS.value in warning_codes:
        status = "NOT_CONFIGURED"
    elif warning_codes & fatal_codes and not holdings:
        status = "API_ERROR"
    elif not holdings:
        status = "NO_HOLDINGS"
    elif PortfolioWarningCode.PRICE_UNAVAILABLE.value in warning_codes:
        status = "PARTIAL_VALUATION"
    else:
        status = "CONNECTED"

    total_value = float(sum(item["currentValueUsdt"] for item in holdings) + reserve)
    return {
        "status": status,
        "baseCurrency": "USDT",
        "snapshotAt": utc_now_iso(),
        "totalValueUsdt": round(total_value, 8),
        "reserveUsdt": round(float(reserve), 8),
        "holdings": holdings,
        "warnings": warnings,
        "diagnostics": {
            "credentialsConfigured": diagnostics.credentials_loaded,
            "fetchBalanceExecuted": diagnostics.fetch_balance_executed,
            "fetchBalanceSuccess": diagnostics.fetch_balance_success,
            "authenticationStatus": diagnostics.authentication_status.value,
            "nonZeroBalanceCount": diagnostics.non_zero_balance_count,
            "mappedAssetCount": diagnostics.mapped_asset_count,
            "validMarketCount": diagnostics.valid_market_count,
            "successfullyValuedCount": diagnostics.successfully_valued_count,
            "aboveThresholdCount": diagnostics.above_threshold_count,
            "finalHoldingCount": diagnostics.final_holding_count,
            "minimumHoldingUsdt": settings.minimum_holding_usdt,
        },
    }


def _scan_rows(symbols: Sequence[str] | None = None) -> list[dict[str, Any]]:
    try:
        frame = scan_market("crypto", symbols=symbols)
    except Exception as error:
        raise ProviderUnavailableError(f"Crypto scanner is temporarily unavailable: {error}") from error
    if frame.empty:
        return []
    return [safe_json(row) for row in frame.to_dict(orient="records")]


def _compute_crypto_scan_snapshot(*, symbols: Sequence[str] | None = None, timeframe: str | None = None) -> dict[str, Any]:
    resolved_timeframe = ensure_supported_timeframe(timeframe)
    return {
        "timeframe": resolved_timeframe,
        "generatedAt": utc_now_iso(),
        "rows": _scan_rows(symbols),
    }


def _confidence_score(raw: Any) -> float:
    if isinstance(raw, (float, int)):
        return max(0.0, min(1.0, float(raw)))
    return _CONFIDENCE_MAP.get(str(raw).strip().lower(), 0.0)


def _signal_view(row: dict[str, Any], *, timeframe: str, generated_at: str) -> dict[str, Any]:
    reasoning = str(row.get("reasoning") or "No reasoning was produced.")
    fear_note = str(row.get("fomo_fear_note") or "").strip()
    reasons = [reasoning]
    if fear_note and fear_note.lower() != "n/a":
        reasons.append(fear_note)
    note = row.get("invalidation") or reasoning
    return {
        "symbol": str(row.get("symbol") or "").replace("/", ""),
        "timeframe": timeframe,
        "status": "REAL_SIGNAL" if str(row.get("signal") or "").upper() in {"BUY", "SELL", "HOLD"} else "NO_TRADE",
        "signal": str(row.get("signal") or "NO_TRADE").upper(),
        "confidence": _confidence_score(row.get("confidence")),
        "generatedAt": generated_at,
        "currentPrice": _safe_number(row.get("current_price")),
        "reasons": reasons,
        "evidence": [
            {
                "indicator": str(row.get("signal_source") or row.get("provider") or "scanner"),
                "timeframe": timeframe,
                "value": None,
                "valueJson": None,
                "isBullish": None,
                "note": str(note),
            }
        ],
        "indicatorSnapshot": {
            "rsi14": _safe_number(row.get("rsi")),
            "macdHistogram": _safe_number(row.get("macd_histogram")),
            "atr14": _safe_number(row.get("atr14")),
            "lastClose": _safe_number(row.get("current_price")),
        },
        "insufficientDataReason": None,
        "isProxy": False,
        "proxySymbol": None,
        "isStale": False,
        "source": str(row.get("signal_source") or row.get("provider") or "frozen_python_scan"),
    }


def normalize_crypto_symbol(raw: str) -> str:
    value = (raw or "").strip().upper().replace("-", "/")
    if not value:
        raise ResourceNotFoundError("Crypto symbol is required.")
    if "/" in value:
        return value
    if value.endswith("USDT") and len(value) > 4:
        return f"{value[:-4]}/USDT"
    raise ResourceNotFoundError(f"Unsupported crypto symbol {raw!r}.")


def _crypto_snapshot_envelope(
    *,
    symbols: Sequence[str] | None = None,
    timeframe: str | None = None,
    force_refresh: bool = False,
) -> SnapshotEnvelope:
    normalized_symbols = _normalized_tuple(symbols)
    resolved_timeframe = ensure_supported_timeframe(timeframe)
    return _SNAPSHOT_CACHE.get(
        _cache_key("crypto_scan", resolved_timeframe, normalized_symbols),
        policy=SnapshotPolicy(
            ttl_seconds=_CACHE_CONFIG.crypto_scan_ttl_seconds,
            refresh_interval_seconds=_CACHE_CONFIG.crypto_scan_refresh_seconds,
        ),
        compute=lambda: _compute_crypto_scan_snapshot(symbols=normalized_symbols or None, timeframe=resolved_timeframe),
        force_refresh=force_refresh,
    )


def get_health_payload(*, force_refresh: bool = False) -> SnapshotEnvelope:
    def compute() -> dict[str, Any]:
        settings = get_settings()
        crypto_status = "available"
        psx_status = "available"
        pmex_status = "available"
        overall = "ok"

        try:
            configured_crypto_symbols()
        except Exception:
            crypto_status = "unavailable"
        try:
            configured_psx_symbols()
        except Exception:
            psx_status = "unavailable"
        try:
            _SHARED_PMEX_PROVIDER.load_universe()
        except Exception:
            pmex_status = "unavailable"

        if "unavailable" in {crypto_status, psx_status, pmex_status}:
            overall = "degraded"

        return {
            "status": overall,
            "version": "1.0.0",
            "timestamp": utc_now_iso(),
            "services": {
                "api": "ok",
                "crypto": crypto_status,
                "psx": psx_status,
                "pmex": pmex_status,
            },
            "signal_only": bool(SIGNAL_ONLY),
            "live_trading_enabled": bool(settings.feature_flags.live_trading_enabled),
        }

    return _SNAPSHOT_CACHE.get(
        "healthz",
        policy=SnapshotPolicy(ttl_seconds=_CACHE_CONFIG.health_ttl_seconds, refresh_interval_seconds=None),
        compute=compute,
        force_refresh=force_refresh,
    )


def get_binance_portfolio_snapshot(*, force_refresh: bool = False) -> SnapshotEnvelope:
    return _SNAPSHOT_CACHE.get(
        "binance_portfolio",
        policy=SnapshotPolicy(ttl_seconds=_CACHE_CONFIG.binance_portfolio_ttl_seconds, refresh_interval_seconds=_CACHE_CONFIG.binance_portfolio_ttl_seconds),
        compute=_compute_binance_portfolio_snapshot,
        force_refresh=force_refresh,
    )


def get_binance_signals_payload(
    *,
    symbols: Sequence[str] | None = None,
    timeframe: str | None = None,
    force_refresh: bool = False,
) -> SnapshotEnvelope:
    snapshot = _crypto_snapshot_envelope(symbols=symbols, timeframe=timeframe, force_refresh=force_refresh)
    payload = {
        "timeframe": snapshot.payload["timeframe"],
        "generatedAt": snapshot.payload["generatedAt"],
        "signals": [
            _signal_view(row, timeframe=snapshot.payload["timeframe"], generated_at=snapshot.payload["generatedAt"])
            for row in snapshot.payload["rows"]
        ],
    }
    return SnapshotEnvelope(payload=payload, metadata=snapshot.metadata)


def get_binance_signal_payload(symbol: str, *, timeframe: str | None = None, force_refresh: bool = False) -> SnapshotEnvelope:
    normalized = normalize_crypto_symbol(symbol)
    payload = get_binance_signals_payload(symbols=[normalized], timeframe=timeframe, force_refresh=force_refresh)
    if not payload.payload["signals"]:
        raise ResourceNotFoundError(f"No signal is available for {normalized}.")
    return SnapshotEnvelope(
        payload={
            "timeframe": payload.payload["timeframe"],
            "generatedAt": payload.payload["generatedAt"],
            "signal": payload.payload["signals"][0],
        },
        metadata=payload.metadata,
    )


def get_binance_scanner_payload(
    *,
    symbols: Sequence[str] | None = None,
    timeframe: str | None = None,
    force_refresh: bool = False,
) -> SnapshotEnvelope:
    snapshot = _crypto_snapshot_envelope(symbols=symbols, timeframe=timeframe, force_refresh=force_refresh)
    resolved_timeframe = snapshot.payload["timeframe"]
    generated_at = snapshot.payload["generatedAt"]
    results = []
    for row in snapshot.payload["rows"]:
        signal = str(row.get("signal") or "NO_TRADE").upper()
        reasoning = str(row.get("reasoning") or "No reasoning was produced.")
        fear_note = str(row.get("fomo_fear_note") or "").strip()
        evidence = [str(row.get("invalidation") or reasoning)]
        if fear_note and fear_note.lower() != "n/a":
            evidence.append(fear_note)
        confidence = _confidence_score(row.get("confidence"))
        results.append(
            {
                "symbol": str(row.get("symbol") or "").replace("/", ""),
                "timeframe": resolved_timeframe,
                "strategyId": _STATIC_STRATEGY["id"],
                "strategyCode": _STATIC_STRATEGY["code"],
                "strategyName": _STATIC_STRATEGY["name"],
                "signal": signal,
                "confidence": confidence,
                "indicatorSummary": {
                    "rsi14": _safe_number(row.get("rsi")),
                    "macdHistogram": _safe_number(row.get("macd_histogram")),
                    "atr14": _safe_number(row.get("atr14")),
                    "lastClose": _safe_number(row.get("current_price")),
                },
                "riskVerdict": None,
                "riskReasons": [],
                "reasons": [reasoning] + ([fear_note] if fear_note and fear_note.lower() != "n/a" else []),
                "evidence": evidence,
                "timestamp": generated_at,
                "dataStatus": "READY",
                "isOpportunity": signal in {"BUY", "SELL"},
                "rankScore": round(confidence * (1 if signal == "BUY" else -1 if signal == "SELL" else 0), 4),
                "isProxy": False,
                "proxySymbol": None,
            }
        )
    supported = [item.replace("/", "") for item in configured_crypto_symbols()]
    return SnapshotEnvelope(
        payload={
            "timeframe": resolved_timeframe,
            "strategy": dict(_STATIC_STRATEGY),
            "supportedUniverse": supported,
            "scannedSymbols": [item["symbol"] for item in results],
            "generatedAt": generated_at,
            "results": results,
        },
        metadata=snapshot.metadata,
    )


def normalize_psx_symbol(raw: str) -> str:
    value = (raw or "").strip().upper()
    if not value:
        raise ResourceNotFoundError("PSX symbol is required.")
    return value.replace(".KA", "")


def _compute_psx_scanner_payload(*, symbols: Sequence[str] | None = None) -> dict[str, Any]:
    try:
        frame = scan_psx_market(symbols=symbols, provider=_SHARED_PSX_HISTORY_PROVIDER)
    except Exception as error:
        raise ProviderUnavailableError(f"PSX scanner is temporarily unavailable: {error}") from error
    return {"generatedAt": utc_now_iso(), "results": [safe_json(row) for row in frame.to_dict(orient="records")]}


def get_psx_scanner_payload(*, symbols: Sequence[str] | None = None, force_refresh: bool = False) -> SnapshotEnvelope:
    normalized_symbols = _normalized_tuple(symbols, upper=True)
    return _SNAPSHOT_CACHE.get(
        _cache_key("psx_scanner", normalized_symbols),
        policy=SnapshotPolicy(
            ttl_seconds=_CACHE_CONFIG.psx_scanner_ttl_seconds,
            refresh_interval_seconds=_CACHE_CONFIG.psx_scanner_refresh_seconds,
        ),
        compute=lambda: _compute_psx_scanner_payload(symbols=normalized_symbols or None),
        force_refresh=force_refresh,
    )


def _compute_psx_fundamentals_payload(*, symbols: Sequence[str] | None = None) -> dict[str, Any]:
    try:
        frame = scan_psx_fundamentals(symbols=symbols, provider=_SHARED_PSX_FUNDAMENTALS_PROVIDER)
    except Exception as error:
        raise ProviderUnavailableError(f"PSX fundamentals are temporarily unavailable: {error}") from error
    return {"generatedAt": utc_now_iso(), "results": [safe_json(row) for row in frame.to_dict(orient="records")]}


def get_psx_fundamentals_payload(*, symbols: Sequence[str] | None = None, force_refresh: bool = False) -> SnapshotEnvelope:
    normalized_symbols = _normalized_tuple(symbols, upper=True)
    return _SNAPSHOT_CACHE.get(
        _cache_key("psx_fundamentals_list", normalized_symbols),
        policy=SnapshotPolicy(
            ttl_seconds=_CACHE_CONFIG.psx_fundamentals_ttl_seconds,
            refresh_interval_seconds=_CACHE_CONFIG.psx_fundamentals_refresh_seconds,
        ),
        compute=lambda: _compute_psx_fundamentals_payload(symbols=normalized_symbols or None),
        force_refresh=force_refresh,
    )


def _compute_psx_fundamental_payload(symbol: str) -> dict[str, Any]:
    normalized = normalize_psx_symbol(symbol)
    try:
        analysis = analyze_psx_fundamentals(normalized, provider=_SHARED_PSX_FUNDAMENTALS_PROVIDER)
        return safe_json(analysis.model_dump(mode="python"))
    except Exception as error:
        message = str(error)
        if "No ticker" in message or "not found" in message.lower() or "unavailable" in message.lower():
            raise ResourceNotFoundError(f"Unsupported PSX symbol {normalized}.") from error
        raise ProviderUnavailableError(f"PSX fundamentals are temporarily unavailable for {normalized}: {message}") from error


def get_psx_fundamental_payload(symbol: str, *, force_refresh: bool = False) -> SnapshotEnvelope:
    normalized = normalize_psx_symbol(symbol)
    return _SNAPSHOT_CACHE.get(
        _cache_key("psx_fundamental_detail", normalized),
        policy=SnapshotPolicy(ttl_seconds=_CACHE_CONFIG.psx_fundamental_detail_ttl_seconds),
        compute=lambda: _compute_psx_fundamental_payload(normalized),
        force_refresh=force_refresh,
    )


def _compute_psx_dividend_payload(symbol: str) -> dict[str, Any]:
    detail = _compute_psx_fundamental_payload(symbol)
    return {
        "generatedAt": utc_now_iso(),
        "symbol": detail["symbol"],
        "metrics": detail["dividend_metrics"],
        "history": detail["dividend_history"],
    }


def get_psx_dividend_payload(symbol: str, *, force_refresh: bool = False) -> SnapshotEnvelope:
    normalized = normalize_psx_symbol(symbol)
    return _SNAPSHOT_CACHE.get(
        _cache_key("psx_dividends", normalized),
        policy=SnapshotPolicy(ttl_seconds=_CACHE_CONFIG.psx_dividends_ttl_seconds),
        compute=lambda: _compute_psx_dividend_payload(normalized),
        force_refresh=force_refresh,
    )


def build_psx_compound_request(payload: dict[str, Any]) -> PSXCompoundRequest:
    return PSXCompoundRequest(
        symbol=normalize_psx_symbol(str(payload.get("symbol") or "")),
        initial_investment_pkr=float(payload.get("initialInvestmentPkr")),
        horizon_years=int(payload.get("horizonYears")),
        reinvest_dividends=bool(payload.get("reinvestDividends", True)),
        price_growth_rate=payload.get("priceGrowthRate"),
        dividend_growth_rate=payload.get("dividendGrowthRate"),
        annual_additional_investment_pkr=float(payload.get("annualAdditionalInvestmentPkr", 0.0)),
        contribution_timing=PSXContributionTiming(str(payload.get("contributionTiming", "end_of_year"))),
        dividend_tax_rate=payload.get("dividendTaxRate"),
        transaction_cost_rate=payload.get("transactionCostRate"),
        share_mode=PSXShareMode(str(payload.get("shareMode", "whole"))),
        scenario_name=PSXCompoundScenarioName(str(payload.get("scenarioName"))) if payload.get("scenarioName") else None,
    )


def _compute_psx_compound_context(symbol: str):
    analysis = analyze_psx_fundamentals(symbol, provider=_SHARED_PSX_FUNDAMENTALS_PROVIDER)
    return build_psx_compound_context(
        symbol,
        fundamental_analysis=analysis,
        history_provider=_SHARED_PSX_HISTORY_PROVIDER,
    )


def get_psx_compound_payload(payload: dict[str, Any], *, force_refresh: bool = False) -> SnapshotEnvelope:
    request = build_psx_compound_request(payload)
    context_envelope = _SNAPSHOT_CACHE.get(
        _cache_key("psx_compound_context", request.symbol),
        policy=SnapshotPolicy(ttl_seconds=_CACHE_CONFIG.psx_compound_context_ttl_seconds),
        compute=lambda: _compute_psx_compound_context(request.symbol),
        force_refresh=force_refresh,
    )
    context = context_envelope.payload
    try:
        if request.price_growth_rate is not None or request.dividend_growth_rate is not None:
            assumptions = build_custom_assumptions(request)
            result = project_psx_compound(request, context=context, assumptions=assumptions)
            comparison = compare_reinvestment_effect(request, context=context, assumptions=assumptions)
            bundle = PSXCompoundScenarioBundle(
                symbol=request.symbol,
                observed_data=context.observed_data,
                technical_signal=None,
                scenario_results=(result,),
                reinvestment_comparisons=(comparison,),
                historical_simulation_available=False,
                historical_simulation_note="Historical compounding backtest is deferred; current Batch 4 covers scenario-based future projections only.",
            )
        else:
            bundle = analyze_psx_compound_bundle(request, context=context)
    except PSXCompoundValidationError as error:
        raise ResourceNotFoundError(str(error)) from error
    except Exception as error:
        raise ProviderUnavailableError(f"PSX compound analysis is temporarily unavailable: {error}") from error
    return SnapshotEnvelope(payload=safe_json(bundle.model_dump(mode="python")), metadata=context_envelope.metadata)


def _compute_pmex_scanner_payload(*, symbols: Sequence[str] | None = None) -> dict[str, Any]:
    try:
        frame = scan_pmex_market(symbols=symbols, provider=_SHARED_PMEX_PROVIDER)
    except Exception as error:
        raise ProviderUnavailableError(f"PMEX scanner is temporarily unavailable: {error}") from error
    return {"generatedAt": utc_now_iso(), "results": [safe_json(row) for row in frame.to_dict(orient="records")]}


def get_pmex_scanner_payload(*, symbols: Sequence[str] | None = None, force_refresh: bool = False) -> SnapshotEnvelope:
    normalized_symbols = _normalized_tuple(symbols, upper=True)
    return _SNAPSHOT_CACHE.get(
        _cache_key("pmex_scanner", normalized_symbols),
        policy=SnapshotPolicy(
            ttl_seconds=_CACHE_CONFIG.pmex_scanner_ttl_seconds,
            refresh_interval_seconds=_CACHE_CONFIG.pmex_scanner_refresh_seconds,
        ),
        compute=lambda: _compute_pmex_scanner_payload(symbols=normalized_symbols or None),
        force_refresh=force_refresh,
    )


def _compute_pmex_instruments_payload() -> dict[str, Any]:
    try:
        universe = _SHARED_PMEX_PROVIDER.load_universe()
    except Exception as error:
        raise ProviderUnavailableError(f"PMEX instrument metadata is temporarily unavailable: {error}") from error
    return {
        "instruments": [safe_json(item.model_dump(mode="python")) for item in universe.instruments],
        "issues": [safe_json(item.model_dump(mode="python")) for item in universe.issues],
    }


def get_pmex_instruments_payload(*, force_refresh: bool = False) -> SnapshotEnvelope:
    return _SNAPSHOT_CACHE.get(
        "pmex_instruments",
        policy=SnapshotPolicy(ttl_seconds=_CACHE_CONFIG.pmex_instruments_ttl_seconds),
        compute=_compute_pmex_instruments_payload,
        force_refresh=force_refresh,
    )


def get_pmex_backtest_payload(symbol: str, *, lookback_days: int = 365) -> SnapshotEnvelope:
    normalized = normalize_pmex_instrument(symbol)
    try:
        result = run_pmex_proxy_backtest(normalized, lookback_days=lookback_days)
    except Exception as error:
        raise ProviderUnavailableError(f"PMEX proxy backtest is temporarily unavailable for {normalized}: {error}") from error
    return _direct_envelope(safe_json(result.model_dump(mode="python")))
