"""Deterministic market regime detector."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import math
from pathlib import Path
from typing import Any

import yaml

from market_data.models.candle import Candle
from winning_trader.regime.regime_state import MarketRegime, RegimeAssessment


def _calculate_ema(series: list[float], period: int) -> list[float]:
    """Calculate exponential moving average."""
    if len(series) < period or period <= 0:
        return []
    multiplier = 2.0 / (period + 1.0)
    ema_values: list[float] = [sum(series[:period]) / period]
    for price in series[period:]:
        new_val = (price - ema_values[-1]) * multiplier + ema_values[-1]
        ema_values.append(new_val)
    return ema_values


def _calculate_atr(highs: list[float], lows: list[float], closes: list[float], period: int) -> list[float]:
    """Calculate average true range."""
    if len(closes) <= period or period <= 0:
        return []
    true_ranges: list[float] = []
    for i in range(1, len(closes)):
        h = highs[i]
        l = lows[i]
        prev_c = closes[i - 1]
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        true_ranges.append(tr)

    if len(true_ranges) < period:
        return []

    atr = [sum(true_ranges[:period]) / period]
    for tr in true_ranges[period:]:
        atr.append((atr[-1] * (period - 1) + tr) / period)
    return atr


def _calculate_rsi(closes: list[float], period: int = 14) -> float | None:
    """Calculate RSI for latest period."""
    if len(closes) <= period:
        return None
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains.append(diff)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(diff))

    if len(gains) < period:
        return None

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _calculate_adx(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float | None:
    """Calculate Average Directional Index (ADX)."""
    if len(closes) <= 2 * period:
        return None

    plus_dm: list[float] = []
    minus_dm: list[float] = []
    true_ranges: list[float] = []

    for i in range(1, len(closes)):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]

        p_dm = up_move if up_move > down_move and up_move > 0 else 0.0
        m_dm = down_move if down_move > up_move and down_move > 0 else 0.0
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))

        plus_dm.append(p_dm)
        minus_dm.append(m_dm)
        true_ranges.append(tr)

    if len(true_ranges) < 2 * period:
        return None

    # Smoothed initial averages
    tr_smooth = sum(true_ranges[:period])
    plus_dm_smooth = sum(plus_dm[:period])
    minus_dm_smooth = sum(minus_dm[:period])

    dx_list: list[float] = []
    for i in range(period, len(true_ranges)):
        tr_smooth = tr_smooth - (tr_smooth / period) + true_ranges[i]
        plus_dm_smooth = plus_dm_smooth - (plus_dm_smooth / period) + plus_dm[i]
        minus_dm_smooth = minus_dm_smooth - (minus_dm_smooth / period) + minus_dm[i]

        if tr_smooth == 0:
            continue
        plus_di = 100.0 * (plus_dm_smooth / tr_smooth)
        minus_di = 100.0 * (minus_dm_smooth / tr_smooth)

        di_sum = plus_di + minus_di
        if di_sum > 0:
            dx = 100.0 * abs(plus_di - minus_di) / di_sum
            dx_list.append(dx)
        else:
            dx_list.append(0.0)

    if len(dx_list) < period:
        return None

    adx = sum(dx_list[:period]) / period
    for dx in dx_list[period:]:
        adx = (adx * (period - 1) + dx) / period
    return adx


class RegimeDetector:
    """Production-grade deterministic market regime detector."""

    def __init__(
        self,
        *,
        config_path: Path | str | None = None,
        min_candles: int = 50,
        stale_threshold_hours: float = 48.0,
        ema_fast_period: int = 20,
        ema_slow_period: int = 50,
        adx_period: int = 14,
        adx_trend_threshold: float = 25.0,
        adx_sideways_threshold: float = 20.0,
        rsi_period: int = 14,
        rsi_bullish_min: float = 50.0,
        rsi_bearish_max: float = 50.0,
        rsi_sideways_lower: float = 40.0,
        rsi_sideways_upper: float = 60.0,
        atr_period: int = 14,
        atr_high_vol_pct: float = 0.035,
        volume_sma_period: int = 20,
        breakout_volume_multiplier: float = 1.5,
    ) -> None:
        self.min_candles = min_candles
        self.stale_threshold_hours = stale_threshold_hours
        self.ema_fast_period = ema_fast_period
        self.ema_slow_period = ema_slow_period
        self.adx_period = adx_period
        self.adx_trend_threshold = adx_trend_threshold
        self.adx_sideways_threshold = adx_sideways_threshold
        self.rsi_period = rsi_period
        self.rsi_bullish_min = rsi_bullish_min
        self.rsi_bearish_max = rsi_bearish_max
        self.rsi_sideways_lower = rsi_sideways_lower
        self.rsi_sideways_upper = rsi_sideways_upper
        self.atr_period = atr_period
        self.atr_high_vol_pct = atr_high_vol_pct
        self.volume_sma_period = volume_sma_period
        self.breakout_volume_multiplier = breakout_volume_multiplier

        if config_path is not None:
            self._load_config(Path(config_path))
        else:
            default_cfg = Path("config/winning_trader.yaml")
            if default_cfg.exists():
                self._load_config(default_cfg)

    def _load_config(self, path: Path) -> None:
        try:
            with path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict) and "regime_detection" in data:
                cfg = data["regime_detection"]
                self.min_candles = int(cfg.get("min_candles", self.min_candles))
                self.stale_threshold_hours = float(cfg.get("stale_threshold_hours", self.stale_threshold_hours))
                self.ema_fast_period = int(cfg.get("ema_fast_period", self.ema_fast_period))
                self.ema_slow_period = int(cfg.get("ema_slow_period", self.ema_slow_period))
                self.adx_period = int(cfg.get("adx_period", self.adx_period))
                self.adx_trend_threshold = float(cfg.get("adx_trend_threshold", self.adx_trend_threshold))
                self.adx_sideways_threshold = float(cfg.get("adx_sideways_threshold", self.adx_sideways_threshold))
                self.rsi_period = int(cfg.get("rsi_period", self.rsi_period))
                self.rsi_bullish_min = float(cfg.get("rsi_bullish_min", self.rsi_bullish_min))
                self.rsi_bearish_max = float(cfg.get("rsi_bearish_max", self.rsi_bearish_max))
                self.rsi_sideways_lower = float(cfg.get("rsi_sideways_lower", self.rsi_sideways_lower))
                self.rsi_sideways_upper = float(cfg.get("rsi_sideways_upper", self.rsi_sideways_upper))
                self.atr_period = int(cfg.get("atr_period", self.atr_period))
                self.atr_high_vol_pct = float(cfg.get("atr_high_vol_pct", self.atr_high_vol_pct))
                self.volume_sma_period = int(cfg.get("volume_sma_period", self.volume_sma_period))
                self.breakout_volume_multiplier = float(cfg.get("breakout_volume_multiplier", self.breakout_volume_multiplier))
        except Exception:
            pass

    def detect(
        self,
        candles: Sequence[Candle | dict[str, Any]],
        *,
        as_of: datetime | None = None,
    ) -> RegimeAssessment:
        """Detect the market regime from chronological candles."""
        if not candles or len(candles) < self.min_candles:
            return RegimeAssessment(
                regime=MarketRegime.UNCERTAIN,
                confidence=0.0,
                details=f"Insufficient candle history: {len(candles) if candles else 0} < {self.min_candles}",
            )

        # Extract OHLCV series
        highs: list[float] = []
        lows: list[float] = []
        closes: list[float] = []
        volumes: list[float] = []
        timestamps: list[datetime] = []

        for c in candles:
            if isinstance(c, Candle):
                highs.append(float(c.high))
                lows.append(float(c.low))
                closes.append(float(c.close))
                volumes.append(float(c.volume))
                timestamps.append(c.timestamp)
            elif isinstance(c, dict):
                highs.append(float(c["high"]))
                lows.append(float(c["low"]))
                closes.append(float(c["close"]))
                volumes.append(float(c.get("volume", 0.0)))
                ts = c.get("timestamp")
                if isinstance(ts, datetime):
                    timestamps.append(ts)
                elif isinstance(ts, str):
                    timestamps.append(datetime.fromisoformat(ts))
                else:
                    timestamps.append(datetime.now(UTC))

        # Stale check
        if as_of is not None and timestamps:
            latest_ts = timestamps[-1]
            if latest_ts.tzinfo is None:
                latest_ts = latest_ts.replace(tzinfo=UTC)
            as_of_tz = as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=UTC)
            if as_of_tz - latest_ts > timedelta(hours=self.stale_threshold_hours):
                return RegimeAssessment(
                    regime=MarketRegime.UNCERTAIN,
                    confidence=0.0,
                    details=f"Market data is stale: latest candle {latest_ts.isoformat()} > {self.stale_threshold_hours}h before as_of {as_of_tz.isoformat()}",
                )

        current_price = closes[-1]
        if current_price <= 0:
            return RegimeAssessment(
                regime=MarketRegime.UNCERTAIN,
                confidence=0.0,
                details="Invalid non-positive closing price",
            )

        # Calculate indicators
        ema_fast = _calculate_ema(closes, self.ema_fast_period)
        ema_slow = _calculate_ema(closes, self.ema_slow_period)
        atr_series = _calculate_atr(highs, lows, closes, self.atr_period)
        rsi = _calculate_rsi(closes, self.rsi_period)
        adx = _calculate_adx(highs, lows, closes, self.adx_period)

        current_ema_fast = ema_fast[-1] if ema_fast else None
        current_ema_slow = ema_slow[-1] if ema_slow else None
        current_atr = atr_series[-1] if atr_series else 0.0
        atr_pct = (current_atr / current_price) if current_price > 0 else 0.0

        vol_recent = volumes[-self.volume_sma_period :] if len(volumes) >= self.volume_sma_period else volumes
        vol_sma = (sum(vol_recent) / len(vol_recent)) if vol_recent else 1.0
        current_vol = volumes[-1] if volumes else 0.0
        vol_ratio = (current_vol / vol_sma) if vol_sma > 0 else 1.0

        features: dict[str, float | str | int | bool] = {
            "close": current_price,
            "ema_fast": current_ema_fast or 0.0,
            "ema_slow": current_ema_slow or 0.0,
            "atr": current_atr,
            "atr_pct": round(atr_pct, 4),
            "rsi": round(rsi, 2) if rsi is not None else -1.0,
            "adx": round(adx, 2) if adx is not None else -1.0,
            "volume_ratio": round(vol_ratio, 2),
        }

        # Check HIGH_VOLATILITY first
        if atr_pct >= self.atr_high_vol_pct:
            conf = min(1.0, 0.6 + (atr_pct / self.atr_high_vol_pct - 1.0) * 0.4)
            return RegimeAssessment(
                regime=MarketRegime.HIGH_VOLATILITY,
                confidence=round(conf, 2),
                features=features,
                details=f"High volatility detected: ATR/Price ratio {atr_pct:.4f} >= {self.atr_high_vol_pct:.4f}",
            )

        # Check BREAKOUT: Elevated volume + expansion beyond recent range
        if vol_ratio >= self.breakout_volume_multiplier and current_atr > 0 and len(closes) >= 20:
            recent_high = max(highs[-21:-1])
            recent_low = min(lows[-21:-1])
            if current_price > recent_high or current_price < recent_low:
                return RegimeAssessment(
                    regime=MarketRegime.BREAKOUT,
                    confidence=0.80,
                    features=features,
                    details=f"Breakout detected: volume ratio {vol_ratio:.2f}x with price breaching 20-bar extremes",
                )

        # Check Trend conditions if EMAs and ADX available
        if current_ema_fast is not None and current_ema_slow is not None and adx is not None and rsi is not None:
            # Bullish
            if current_ema_fast > current_ema_slow and adx >= self.adx_trend_threshold and rsi >= self.rsi_bullish_min:
                conf = min(1.0, 0.65 + (adx - self.adx_trend_threshold) * 0.01)
                return RegimeAssessment(
                    regime=MarketRegime.BULLISH,
                    confidence=round(conf, 2),
                    features=features,
                    details=f"Bullish trend: EMA{self.ema_fast_period} ({current_ema_fast:.2f}) > EMA{self.ema_slow_period} ({current_ema_slow:.2f}), ADX={adx:.1f}, RSI={rsi:.1f}",
                )

            # Bearish
            if current_ema_fast < current_ema_slow and adx >= self.adx_trend_threshold and rsi <= self.rsi_bearish_max:
                conf = min(1.0, 0.65 + (adx - self.adx_trend_threshold) * 0.01)
                return RegimeAssessment(
                    regime=MarketRegime.BEARISH,
                    confidence=round(conf, 2),
                    features=features,
                    details=f"Bearish trend: EMA{self.ema_fast_period} ({current_ema_fast:.2f}) < EMA{self.ema_slow_period} ({current_ema_slow:.2f}), ADX={adx:.1f}, RSI={rsi:.1f}",
                )

            # Sideways
            if adx <= self.adx_sideways_threshold and (self.rsi_sideways_lower <= rsi <= self.rsi_sideways_upper):
                conf = min(1.0, 0.70 + (self.adx_sideways_threshold - adx) * 0.01)
                return RegimeAssessment(
                    regime=MarketRegime.SIDEWAYS,
                    confidence=round(conf, 2),
                    features=features,
                    details=f"Sideways regime: ADX={adx:.1f} <= {self.adx_sideways_threshold}, RSI={rsi:.1f} in neutral range",
                )

        # Ambiguous / Uncertain
        return RegimeAssessment(
            regime=MarketRegime.UNCERTAIN,
            confidence=0.30,
            features=features,
            details="Mixed or conflicting market signals; no clear trend or compression pattern",
        )
