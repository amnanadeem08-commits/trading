"""Deterministic PMEX technical scanner and ranking."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import numpy as np
import pandas as pd
from pydantic import Field

from config.loader import load_yaml_config
from connectors.exceptions import RateLimitError
from connectors.pmex_foundation import (
    PMEXEmptyHistoryError,
    PMEXHistoricalDataProvider,
    PMEXInstrument,
    PMEXTemporaryFailureError,
)
from core.indicators import compute_macd, compute_rsi
from models.common import ConfigurationError, PlatformModel
from models.pmex_signal import PMEXScanStatus, PMEXTechnicalSignal

_SIGNAL_SOURCE = "pmex_technical_scanner"
_REQUIRED_COLUMNS = {"timestamp", "open", "high", "low", "close", "volume"}


class PMEXSignalSettings(PlatformModel):
    """Thin PMEX-specific policy overlay for proxy commodity analysis."""

    min_history_days: int = Field(ge=30, default=60)
    ema_fast_period: int = Field(ge=2, default=20)
    ema_slow_period: int = Field(ge=5, default=50)
    rsi_period: int = Field(ge=2, default=14)
    macd_fast: int = Field(ge=2, default=12)
    macd_slow: int = Field(ge=3, default=26)
    macd_signal: int = Field(ge=2, default=9)
    atr_period: int = Field(ge=2, default=14)
    volume_sma_period: int = Field(ge=2, default=20)
    bullish_rsi_min: float = Field(ge=0.0, le=100.0, default=55.0)
    bearish_rsi_max: float = Field(ge=0.0, le=100.0, default=45.0)
    volume_confirmation_ratio: float = Field(gt=0.0, default=1.05)
    buy_score_threshold: float = Field(default=3.25)
    sell_score_threshold: float = Field(default=-3.25)
    high_volatility_atr_pct: float = Field(gt=0.0, default=0.03)
    stop_distance_atr_multiple: float = Field(gt=0.0, default=1.5)


@lru_cache(maxsize=1)
def load_pmex_signal_settings() -> PMEXSignalSettings:
    payload = load_yaml_config("pmex_signals.yaml").get("pmex_signals", {})
    if not isinstance(payload, dict):
        raise ConfigurationError("pmex_signals.yaml must define a pmex_signals mapping")
    return PMEXSignalSettings.model_validate(payload)


def clear_pmex_signal_settings_cache() -> None:
    load_pmex_signal_settings.cache_clear()


def _compute_ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def _compute_atr(df: pd.DataFrame, period: int) -> pd.Series:
    previous_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - previous_close).abs(),
            (df["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()


def _compute_volume_sma(volume: pd.Series, period: int) -> pd.Series:
    return volume.rolling(period, min_periods=period).mean()


def _bars_to_frame(bars) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "timestamp": [bar.timestamp for bar in bars],
            "open": [bar.open for bar in bars],
            "high": [bar.high for bar in bars],
            "low": [bar.low for bar in bars],
            "close": [bar.close for bar in bars],
            "volume": [bar.volume for bar in bars],
        }
    )
    return frame.sort_values("timestamp").reset_index(drop=True)


def summarize_pmex_technical(
    df: pd.DataFrame,
    *,
    instrument: PMEXInstrument,
    settings: PMEXSignalSettings | None = None,
) -> dict:
    config = settings or load_pmex_signal_settings()
    if not _REQUIRED_COLUMNS.issubset(df.columns):
        raise ValueError("malformed_input")
    if len(df) < config.min_history_days:
        raise ValueError("insufficient_history")

    frame = df.copy().sort_values("timestamp").reset_index(drop=True)
    ema20 = _compute_ema(frame["close"], config.ema_fast_period)
    ema50 = _compute_ema(frame["close"], config.ema_slow_period)
    rsi = compute_rsi(frame, period=config.rsi_period)
    macd_line, signal_line, histogram = compute_macd(
        frame,
        fast=config.macd_fast,
        slow=config.macd_slow,
        signal=config.macd_signal,
    )
    atr = _compute_atr(frame, config.atr_period)
    volume_sma = _compute_volume_sma(frame["volume"], config.volume_sma_period)

    latest = frame.iloc[-1]
    latest_price = float(latest["close"])
    latest_atr = float(atr.iloc[-1]) if not np.isnan(atr.iloc[-1]) else None
    latest_volatility = (
        (latest_atr / latest_price) if latest_atr is not None and latest_price > 0 else None
    )
    volume_sma_value = (
        float(volume_sma.iloc[-1]) if not np.isnan(volume_sma.iloc[-1]) else None
    )
    volume_ratio = (
        float(latest["volume"] / volume_sma_value)
        if volume_sma_value not in (None, 0.0)
        else None
    )
    prev_hist = float(histogram.iloc[-2]) if len(histogram) >= 2 else 0.0
    current_hist = float(histogram.iloc[-1])
    macd_state = (
        "bullish"
        if current_hist > 0 and prev_hist <= 0
        else "bearish"
        if current_hist < 0 and prev_hist >= 0
        else "positive"
        if current_hist > 0
        else "negative"
    )

    return {
        "latest_price": round(latest_price, 4),
        "timestamp": latest["timestamp"],
        "ema20": round(float(ema20.iloc[-1]), 4),
        "ema50": round(float(ema50.iloc[-1]), 4),
        "rsi": round(float(rsi.iloc[-1]), 2),
        "macd": round(float(macd_line.iloc[-1]), 6),
        "macd_signal": round(float(signal_line.iloc[-1]), 6),
        "macd_histogram": round(current_hist, 6),
        "macd_state": macd_state,
        "atr14": round(latest_atr, 6) if latest_atr is not None else None,
        "volume_sma20": round(volume_sma_value, 4) if volume_sma_value is not None else None,
        "volume_ratio": round(volume_ratio, 4) if volume_ratio is not None else None,
        "volatility_pct": round(latest_volatility * 100.0, 3)
        if latest_volatility is not None
        else None,
        "volatility_status": (
            "high"
            if latest_volatility is not None and latest_volatility >= config.high_volatility_atr_pct
            else "normal"
        ),
        "stop_distance_pct": round(latest_volatility * config.stop_distance_atr_multiple * 100.0, 3)
        if latest_volatility is not None
        else None,
        "volume_usable": bool(frame["volume"].fillna(0.0).sum() > 0),
        "metadata_coverage": instrument.metadata_coverage.value,
    }


def classify_pmex_signal(
    summary: dict,
    *,
    instrument: PMEXInstrument,
    settings: PMEXSignalSettings | None = None,
) -> tuple[str, str, float, str, str, str]:
    config = settings or load_pmex_signal_settings()
    latest_price = float(summary["latest_price"])
    ema20 = float(summary["ema20"])
    ema50 = float(summary["ema50"])
    rsi = float(summary["rsi"])
    macd = float(summary["macd"])
    macd_signal = float(summary["macd_signal"])
    macd_histogram = float(summary["macd_histogram"])
    volume_ratio = summary.get("volume_ratio")
    atr14 = summary.get("atr14")
    stop_distance_pct = summary.get("stop_distance_pct")

    score = 0.0
    evidence: list[str] = [
        "Yahoo continuous futures proxy, not direct PMEX contract-month pricing",
    ]
    bullish_trend = latest_price >= ema20 >= ema50
    bearish_trend = latest_price <= ema20 <= ema50
    if bullish_trend:
        score += 2.0
        evidence.append("price above EMA20 and EMA50 trend support")
    elif bearish_trend:
        score -= 2.0
        evidence.append("price below EMA20 and EMA50 trend pressure")
    else:
        evidence.append("EMA trend mixed")

    if rsi >= config.bullish_rsi_min:
        score += 1.0
        evidence.append(f"RSI {rsi:.2f} in bullish commodity regime")
    elif rsi <= config.bearish_rsi_max:
        score -= 1.0
        evidence.append(f"RSI {rsi:.2f} in weak commodity regime")
    else:
        evidence.append(f"RSI {rsi:.2f} neutral")

    if macd > macd_signal and macd_histogram > 0:
        score += 1.5
        evidence.append("MACD confirmed upside momentum")
    elif macd < macd_signal and macd_histogram < 0:
        score -= 1.5
        evidence.append("MACD confirmed downside momentum")
    else:
        evidence.append("MACD momentum mixed")

    if summary.get("volume_usable") and volume_ratio is not None and volume_ratio >= config.volume_confirmation_ratio:
        if score > 0:
            score += 0.25
        elif score < 0:
            score -= 0.25
        evidence.append(f"volume ratio {volume_ratio:.2f} confirms move")
    else:
        evidence.append("volume confirmation unavailable or weak")

    if summary.get("volatility_status") == "high":
        evidence.append("ATR-based volatility elevated; reduce confidence")

    if score >= config.buy_score_threshold and bullish_trend and macd > macd_signal:
        signal = "BUY"
    elif score <= config.sell_score_threshold and bearish_trend and macd < macd_signal:
        signal = "SELL"
    else:
        signal = "HOLD"

    absolute_score = abs(score)
    if summary.get("volatility_status") == "high" or instrument.metadata_coverage.value == "PROXY_ONLY":
        confidence = "medium" if absolute_score >= 4.0 else "low"
    else:
        confidence = "high" if absolute_score >= 4.0 else "medium" if absolute_score >= 2.5 else "low"

    atr_note = f"ATR14 {atr14:.4f}" if atr14 is not None else "ATR14 unavailable"
    evidence_summary = "; ".join(evidence) + f"; {atr_note}."
    invalidation = (
        f"Close back below EMA20 or below an estimated {stop_distance_pct:.2f}% ATR-based stop distance."
        if signal == "BUY" and stop_distance_pct is not None
        else f"Close back above EMA20 or above an estimated {stop_distance_pct:.2f}% ATR-based stop distance."
        if signal == "SELL" and stop_distance_pct is not None
        else "Breakout beyond the EMA trend with MACD confirmation."
    )
    return signal, confidence, round(score, 2), "; ".join(evidence), evidence_summary, invalidation


def _status_row(
    *,
    instrument: PMEXInstrument | None,
    symbol: str,
    provider_symbol: str,
    status: PMEXScanStatus,
    reasoning: str,
    provider_status: str,
) -> dict:
    now = datetime.now(UTC)
    underlying = instrument.underlying_commodity if instrument is not None else symbol.title()
    metadata_coverage = instrument.metadata_coverage.value if instrument is not None else "UNAVAILABLE"
    metadata_status = instrument.metadata_status if instrument is not None else "Instrument metadata unavailable."
    proxy_contract_status = instrument.instrument_type.value if instrument is not None else "unavailable"
    return PMEXTechnicalSignal(
        symbol=symbol,
        underlying=underlying,
        provider_symbol=provider_symbol,
        status=status,
        data_status=status.value,
        provider_status=provider_status,
        signal="n/a",
        confidence="n/a",
        volatility_status="unavailable",
        proxy_contract_status=proxy_contract_status,
        contract_metadata_status=metadata_status,
        metadata_coverage=metadata_coverage,
        reasoning=reasoning,
        evidence_summary=reasoning,
        invalidation="n/a",
        timestamp=now,
    ).model_dump(mode="json")


def scan_pmex_market(
    *,
    symbols: Sequence[str] | None = None,
    provider: PMEXHistoricalDataProvider | None = None,
    settings: PMEXSignalSettings | None = None,
) -> pd.DataFrame:
    data_provider = provider or PMEXHistoricalDataProvider()
    config = settings or load_pmex_signal_settings()
    universe = data_provider.load_universe(symbols)
    rows: list[dict] = []

    for instrument in universe.instruments:
        try:
            lookback_days = max(365, config.min_history_days * 8)
            history = data_provider.fetch_daily_history(
                instrument,
                start=(datetime.now(UTC) - timedelta(days=lookback_days)).date(),
            )
            frame = _bars_to_frame(history.bars)
            summary = summarize_pmex_technical(frame, instrument=instrument, settings=config)
            signal, confidence, score, reasoning, evidence_summary, invalidation = classify_pmex_signal(
                summary,
                instrument=instrument,
                settings=config,
            )
            rows.append(
                PMEXTechnicalSignal(
                    symbol=instrument.canonical_symbol,
                    underlying=instrument.underlying_commodity,
                    provider_symbol=instrument.provider_symbol,
                    market_id=instrument.market_id,
                    status=PMEXScanStatus.OK,
                    data_status="history_loaded",
                    provider_status="history_loaded",
                    signal=signal,
                    confidence=confidence,
                    score=score,
                    latest_price=summary["latest_price"],
                    ema20=summary["ema20"],
                    ema50=summary["ema50"],
                    rsi=summary["rsi"],
                    macd=summary["macd"],
                    macd_signal=summary["macd_signal"],
                    macd_histogram=summary["macd_histogram"],
                    macd_state=summary["macd_state"],
                    atr14=summary["atr14"],
                    volume_sma20=summary["volume_sma20"],
                    volume_ratio=summary["volume_ratio"],
                    volatility_pct=summary["volatility_pct"],
                    volatility_status=summary["volatility_status"],
                    stop_distance_pct=summary["stop_distance_pct"],
                    proxy_contract_status=instrument.instrument_type.value,
                    contract_metadata_status=instrument.metadata_status,
                    metadata_coverage=instrument.metadata_coverage.value,
                    contract_month=instrument.contract_month or "unavailable",
                    expiry_date=instrument.expiry_date.isoformat() if instrument.expiry_date else "unavailable",
                    lot_size=str(instrument.lot_size) if instrument.lot_size is not None else "unavailable",
                    tick_size=str(instrument.tick_size) if instrument.tick_size is not None else "unavailable",
                    reasoning=reasoning,
                    evidence_summary=evidence_summary,
                    invalidation=invalidation,
                    signal_source=_SIGNAL_SOURCE,
                    llm_used=False,
                    llm_status="not_requested",
                    timestamp=summary["timestamp"],
                ).model_dump(mode="json")
            )
        except ValueError as error:
            reason = str(error)
            if reason == "insufficient_history":
                rows.append(
                    _status_row(
                        instrument=instrument,
                        symbol=instrument.canonical_symbol,
                        provider_symbol=instrument.provider_symbol,
                        status=PMEXScanStatus.INSUFFICIENT_DATA,
                        reasoning="Insufficient proxy history for EMA50, ATR14, and defensible PMEX ranking.",
                        provider_status="insufficient_history",
                    )
                )
                continue
            rows.append(
                _status_row(
                    instrument=instrument,
                    symbol=instrument.canonical_symbol,
                    provider_symbol=instrument.provider_symbol,
                    status=PMEXScanStatus.PROVIDER_ERROR,
                    reasoning=f"Scanner input error: {reason}.",
                    provider_status="malformed_input",
                )
            )
        except PMEXEmptyHistoryError:
            rows.append(
                _status_row(
                    instrument=instrument,
                    symbol=instrument.canonical_symbol,
                    provider_symbol=instrument.provider_symbol,
                    status=PMEXScanStatus.EMPTY_HISTORY,
                    reasoning="Provider returned no proxy history for this instrument.",
                    provider_status="empty_history",
                )
            )
        except (PMEXTemporaryFailureError, RateLimitError) as error:
            rows.append(
                _status_row(
                    instrument=instrument,
                    symbol=instrument.canonical_symbol,
                    provider_symbol=instrument.provider_symbol,
                    status=PMEXScanStatus.PROVIDER_ERROR,
                    reasoning=f"Provider error: {error}",
                    provider_status="provider_error",
                )
            )
        except Exception as error:
            rows.append(
                _status_row(
                    instrument=instrument,
                    symbol=instrument.canonical_symbol,
                    provider_symbol=instrument.provider_symbol,
                    status=PMEXScanStatus.PROVIDER_ERROR,
                    reasoning=f"Unexpected scanner error: {error}",
                    provider_status="provider_error",
                )
            )

    for issue in universe.issues:
        if issue.reason == "duplicate_symbol":
            continue
        normalized = issue.normalized_symbol or str(issue.raw_symbol).strip().upper() or "UNKNOWN"
        rows.append(
            _status_row(
                instrument=None,
                symbol=normalized,
                provider_symbol="UNKNOWN",
                status=PMEXScanStatus.PROVIDER_ERROR,
                reasoning=f"Universe issue: {issue.reason}.",
                provider_status=issue.reason,
            )
        )
    return rank_pmex_signals(pd.DataFrame(rows))


def rank_pmex_signals(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    ranked = df.copy()
    ranked["_hold_strength"] = ranked["score"].fillna(0.0).abs()
    buys = ranked[(ranked["status"] == PMEXScanStatus.OK.value) & (ranked["signal"] == "BUY")].sort_values(
        ["score", "symbol"],
        ascending=[False, True],
    )
    holds = ranked[(ranked["status"] == PMEXScanStatus.OK.value) & (ranked["signal"] == "HOLD")].sort_values(
        ["_hold_strength", "symbol"],
        ascending=[False, True],
    )
    sells = ranked[(ranked["status"] == PMEXScanStatus.OK.value) & (ranked["signal"] == "SELL")].sort_values(
        ["score", "symbol"],
        ascending=[True, True],
    )
    other = ranked[ranked["status"] != PMEXScanStatus.OK.value].sort_values(
        ["status", "symbol"],
        ascending=[True, True],
    )
    ordered = pd.concat([buys, holds, sells, other], ignore_index=True)
    return ordered.drop(columns=["_hold_strength"])
