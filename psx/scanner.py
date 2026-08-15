"""Deterministic PSX scanner and ranking for Batch 2."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import numpy as np
import pandas as pd
from pydantic import Field

from config.loader import load_yaml_config
from connectors.exceptions import RateLimitError
from connectors.psx_foundation import (
    PSXEmptyHistoryError,
    PSXHistoricalDataProvider,
    PSXTemporaryFailureError,
)
from core.indicators import compute_macd, compute_rsi
from models.common import ConfigurationError, PlatformModel
from models.psx_signal import PSXScanStatus, PSXTechnicalSignal

_SIGNAL_SOURCE = "psx_technical_scanner"


class PSXSignalSettings(PlatformModel):
    """Configurable thresholds for deterministic PSX scanning."""

    min_history_days: int = Field(ge=30, default=60)
    ema_fast_period: int = Field(ge=2, default=20)
    ema_slow_period: int = Field(ge=5, default=50)
    rsi_period: int = Field(ge=2, default=14)
    macd_fast: int = Field(ge=2, default=12)
    macd_slow: int = Field(ge=3, default=26)
    macd_signal: int = Field(ge=2, default=9)
    atr_period: int = Field(ge=2, default=14)
    volume_sma_period: int = Field(ge=2, default=20)
    bullish_rsi_min: float = Field(ge=0.0, le=100.0, default=52.0)
    bearish_rsi_max: float = Field(ge=0.0, le=100.0, default=48.0)
    volume_confirmation_ratio: float = Field(gt=0.0, default=1.10)
    buy_score_threshold: float = Field(default=3.0)
    sell_score_threshold: float = Field(default=-3.0)


@lru_cache(maxsize=1)
def load_psx_signal_settings() -> PSXSignalSettings:
    payload = load_yaml_config("psx_signals.yaml").get("psx_signals", {})
    if not isinstance(payload, dict):
        raise ConfigurationError("psx_signals.yaml must define a psx_signals mapping")
    return PSXSignalSettings.model_validate(payload)


def clear_psx_signal_settings_cache() -> None:
    load_psx_signal_settings.cache_clear()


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


def summarize_psx_technical(df: pd.DataFrame, *, settings: PSXSignalSettings | None = None) -> dict:
    config = settings or load_psx_signal_settings()
    if len(df) < config.min_history_days:
        raise ValueError("insufficient_history")

    ema20 = _compute_ema(df["close"], config.ema_fast_period)
    ema50 = _compute_ema(df["close"], config.ema_slow_period)
    rsi = compute_rsi(df, period=config.rsi_period)
    macd_line, signal_line, histogram = compute_macd(
        df,
        fast=config.macd_fast,
        slow=config.macd_slow,
        signal=config.macd_signal,
    )
    atr = _compute_atr(df, config.atr_period)
    volume_sma = _compute_volume_sma(df["volume"], config.volume_sma_period)

    latest = df.iloc[-1]
    prev_hist = float(histogram.iloc[-2]) if len(histogram) >= 2 else 0.0
    current_hist = float(histogram.iloc[-1])
    macd_state = (
        "bullish"
        if current_hist > 0 and prev_hist <= 0
        else "bearish" if current_hist < 0 and prev_hist >= 0 else "positive" if current_hist > 0 else "negative"
    )
    volume_sma_value = float(volume_sma.iloc[-1]) if not np.isnan(volume_sma.iloc[-1]) else None
    volume_ratio = (
        float(latest["volume"] / volume_sma_value)
        if volume_sma_value not in (None, 0.0)
        else None
    )
    atr_value = float(atr.iloc[-1]) if not np.isnan(atr.iloc[-1]) else None

    return {
        "latest_price": round(float(latest["close"]), 4),
        "timestamp": latest["timestamp"],
        "ema20": round(float(ema20.iloc[-1]), 4),
        "ema50": round(float(ema50.iloc[-1]), 4),
        "rsi": round(float(rsi.iloc[-1]), 2),
        "macd": round(float(macd_line.iloc[-1]), 6),
        "macd_signal": round(float(signal_line.iloc[-1]), 6),
        "macd_histogram": round(current_hist, 6),
        "macd_state": macd_state,
        "atr14": round(atr_value, 6) if atr_value is not None else None,
        "volume_sma20": round(volume_sma_value, 4) if volume_sma_value is not None else None,
        "volume_ratio": round(volume_ratio, 4) if volume_ratio is not None else None,
    }


def _score_signal(summary: dict, *, settings: PSXSignalSettings | None = None) -> tuple[str, str, float, str, str]:
    config = settings or load_psx_signal_settings()
    latest_price = float(summary["latest_price"])
    ema20 = float(summary["ema20"])
    ema50 = float(summary["ema50"])
    rsi = float(summary["rsi"])
    macd = float(summary["macd"])
    macd_signal = float(summary["macd_signal"])
    macd_histogram = float(summary["macd_histogram"])
    volume_ratio = summary.get("volume_ratio")
    atr14 = summary.get("atr14")

    score = 0.0
    evidence: list[str] = []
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
        evidence.append(f"RSI {rsi:.2f} in bullish regime")
    elif rsi <= config.bearish_rsi_max:
        score -= 1.0
        evidence.append(f"RSI {rsi:.2f} in weak regime")
    else:
        evidence.append(f"RSI {rsi:.2f} neutral")

    if macd > macd_signal and macd_histogram > 0:
        score += 1.5
        evidence.append("MACD confirmed positive momentum")
    elif macd < macd_signal and macd_histogram < 0:
        score -= 1.5
        evidence.append("MACD confirmed downside momentum")
    else:
        evidence.append("MACD not fully confirmed")

    if volume_ratio is not None and volume_ratio >= config.volume_confirmation_ratio:
        if score > 0:
            score += 0.5
        elif score < 0:
            score -= 0.5
        evidence.append(f"volume confirmation ratio {volume_ratio:.2f}")
    else:
        evidence.append("volume confirmation unavailable or muted")

    if score >= config.buy_score_threshold and bullish_trend and macd > macd_signal:
        signal = "BUY"
    elif score <= config.sell_score_threshold and bearish_trend and macd < macd_signal:
        signal = "SELL"
    else:
        signal = "HOLD"

    confidence = "high" if abs(score) >= 4.0 else "medium" if abs(score) >= 2.5 else "low"
    atr_note = f"ATR14 {atr14:.4f}" if atr14 is not None else "ATR14 unavailable"
    reasoning = "; ".join(evidence)
    invalidation = (
        "Close back below EMA20 or MACD momentum rollover."
        if signal == "BUY"
        else "Close back above EMA20 or MACD upside crossover."
        if signal == "SELL"
        else "Breakout beyond EMA trend with MACD confirmation."
    )
    evidence_summary = f"{reasoning}; {atr_note}."
    return signal, confidence, round(score, 2), reasoning, evidence_summary


def _status_row(
    *,
    symbol: str,
    provider_symbol: str,
    status: PSXScanStatus,
    reasoning: str,
    provider_status: str,
) -> dict:
    now = datetime.now(UTC)
    return PSXTechnicalSignal(
        symbol=symbol,
        provider_symbol=provider_symbol,
        status=status,
        signal="n/a",
        confidence="n/a",
        reasoning=reasoning,
        evidence_summary=reasoning,
        invalidation="n/a",
        provider_status=provider_status,
        timestamp=now,
    ).model_dump(mode="json")


def scan_psx_market(
    *,
    symbols: Sequence[str] | None = None,
    provider: PSXHistoricalDataProvider | None = None,
    settings: PSXSignalSettings | None = None,
) -> pd.DataFrame:
    data_provider = provider or PSXHistoricalDataProvider()
    config = settings or load_psx_signal_settings()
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
            summary = summarize_psx_technical(frame, settings=config)
            signal, confidence, score, reasoning, evidence_summary = _score_signal(summary, settings=config)
            rows.append(
                PSXTechnicalSignal(
                    symbol=instrument.symbol,
                    exchange=instrument.exchange,
                    provider_symbol=instrument.provider_symbol,
                    market_id=instrument.market_id,
                    status=PSXScanStatus.OK,
                    latest_price=summary["latest_price"],
                    signal=signal,
                    confidence=confidence,
                    score=score,
                    rsi=summary["rsi"],
                    ema20=summary["ema20"],
                    ema50=summary["ema50"],
                    macd=summary["macd"],
                    macd_signal=summary["macd_signal"],
                    macd_histogram=summary["macd_histogram"],
                    macd_state=summary["macd_state"],
                    atr14=summary["atr14"],
                    volume_sma20=summary["volume_sma20"],
                    volume_ratio=summary["volume_ratio"],
                    reasoning=reasoning,
                    evidence_summary=evidence_summary,
                    invalidation=(
                        "Close below EMA20 or bearish MACD crossover."
                        if signal == "BUY"
                        else "Close above EMA20 or bullish MACD crossover."
                        if signal == "SELL"
                        else "Await stronger EMA/MACD confirmation."
                    ),
                    provider_status="history_loaded",
                    signal_source=_SIGNAL_SOURCE,
                    llm_used=False,
                    llm_status="not_requested",
                    timestamp=summary["timestamp"],
                ).model_dump(mode="json")
            )
        except ValueError as error:
            if str(error) == "insufficient_history":
                rows.append(
                    _status_row(
                        symbol=instrument.symbol,
                        provider_symbol=instrument.provider_symbol,
                        status=PSXScanStatus.INSUFFICIENT_DATA,
                        reasoning="Insufficient daily history for EMA50/ATR14/volume context.",
                        provider_status="insufficient_history",
                    )
                )
                continue
            raise
        except PSXEmptyHistoryError:
            rows.append(
                _status_row(
                    symbol=instrument.symbol,
                    provider_symbol=instrument.provider_symbol,
                    status=PSXScanStatus.EMPTY_HISTORY,
                    reasoning="Provider returned no historical candles for this symbol.",
                    provider_status="empty_history",
                )
            )
        except (PSXTemporaryFailureError, RateLimitError) as error:
            rows.append(
                _status_row(
                    symbol=instrument.symbol,
                    provider_symbol=instrument.provider_symbol,
                    status=PSXScanStatus.PROVIDER_ERROR,
                    reasoning=f"Provider error: {error}",
                    provider_status="provider_error",
                )
            )
        except Exception as error:
            rows.append(
                _status_row(
                    symbol=instrument.symbol,
                    provider_symbol=instrument.provider_symbol,
                    status=PSXScanStatus.PROVIDER_ERROR,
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
                symbol=normalized,
                provider_symbol=f"{normalized}.KA" if normalized != "UNKNOWN" else "UNKNOWN",
                status=PSXScanStatus.PROVIDER_ERROR,
                reasoning=f"Universe issue: {issue.reason}.",
                provider_status=issue.reason,
            )
        )
    return rank_psx_signals(pd.DataFrame(rows))


def rank_psx_signals(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    ranked = df.copy()
    status_priority = {
        PSXScanStatus.OK.value: 0,
        PSXScanStatus.INSUFFICIENT_DATA.value: 1,
        PSXScanStatus.EMPTY_HISTORY.value: 2,
        PSXScanStatus.PROVIDER_ERROR.value: 3,
    }
    signal_priority = {"BUY": 0, "HOLD": 1, "SELL": 2, "n/a": 3}
    ranked["_status_order"] = ranked["status"].map(status_priority).fillna(9)
    ranked["_signal_order"] = ranked["signal"].map(signal_priority).fillna(9)
    ranked["_score_desc"] = ranked["score"].fillna(-9999.0)
    ranked["_score_asc"] = ranked["score"].fillna(9999.0)
    ranked["_hold_strength"] = ranked["score"].fillna(0.0).abs()

    buys = ranked[(ranked["status"] == PSXScanStatus.OK.value) & (ranked["signal"] == "BUY")].sort_values(
        ["_score_desc", "symbol"], ascending=[False, True]
    )
    holds = ranked[(ranked["status"] == PSXScanStatus.OK.value) & (ranked["signal"] == "HOLD")].sort_values(
        ["_hold_strength", "symbol"], ascending=[False, True]
    )
    sells = ranked[(ranked["status"] == PSXScanStatus.OK.value) & (ranked["signal"] == "SELL")].sort_values(
        ["_score_asc", "symbol"], ascending=[True, True]
    )
    other = ranked[ranked["status"] != PSXScanStatus.OK.value].sort_values(["_status_order", "symbol"])
    ordered = pd.concat([buys, holds, sells, other], ignore_index=True)
    return ordered.drop(columns=["_status_order", "_signal_order", "_score_desc", "_score_asc", "_hold_strength"])
