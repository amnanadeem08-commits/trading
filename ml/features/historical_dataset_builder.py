"""Leakage-safe point-in-time ML feature and label dataset builder from historical candles."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

from market_data.models.candle import Candle
from ml.exceptions import FeatureEngineeringError, InsufficientDataError, LabelHorizonError
from ml.validation.multi_symbol import MultiSymbolSample
from models.common import PlatformModel


class MLDatasetSplits(PlatformModel):
    """Container holding strictly partitioned cross-validation and final holdout samples."""

    cv_samples: tuple[MultiSymbolSample, ...]
    holdout_samples: tuple[MultiSymbolSample, ...] = ()
    unlabeled_samples: tuple[MultiSymbolSample, ...] = ()
    feature_names: tuple[str, ...] = ()
    symbol_id: str
    market_id: str
    lookback_bars: int
    horizon_bars: int
    total_candles: int


class LeakageSafeMLDatasetBuilder:
    """Constructs point-in-time features and forward label targets from historical candles.

    Guarantees:
    1. Features at bar T_i strictly depend only on candles at or before T_i (window [i - L, i]).
    2. Future candles (i+1, i+2, ...) never leak into earlier features.
    3. Label target represents forward return over [T_i, T_{i+H}].
    4. Explicit label_end_time = T_{i+H} is assigned to every sample for purged CV splitting.
    5. Trailing H samples whose forward outcomes extend past the dataset have target=None.
    6. Final holdout data is strictly chronological and completely disjoint from CV samples.
    """

    def __init__(
        self,
        *,
        lookback_bars: int = 5,
        horizon_bars: int = 1,
        market_id: str = "crypto",
    ) -> None:
        if lookback_bars < 1:
            raise FeatureEngineeringError(f"lookback_bars must be >= 1, got {lookback_bars}")
        if horizon_bars < 1:
            raise LabelHorizonError(f"horizon_bars must be >= 1, got {horizon_bars}")

        self._lookback = lookback_bars
        self._horizon = horizon_bars
        self._market_id = market_id

    def build_dataset(
        self,
        candles: Sequence[Candle],
        *,
        symbol_id: str | None = None,
        market_id: str | None = None,
        holdout_count: int = 0,
        holdout_ratio: float = 0.0,
    ) -> MLDatasetSplits:
        """Transform historical candle sequence into point-in-time ML samples."""
        n_candles = len(candles)
        min_required = self._lookback + self._horizon + 1

        if n_candles < min_required:
            msg = (
                f"Insufficient candles for feature generation and label calculation: "
                f"need at least {min_required} bars "
                f"(lookback={self._lookback} + horizon={self._horizon} + 1), "
                f"but only received {n_candles}."
            )
            raise InsufficientDataError(msg)

        # 1. Ensure strictly monotonic chronological order
        sorted_candles = sorted(candles, key=lambda c: c.timestamp)
        actual_symbol = symbol_id or sorted_candles[0].symbol_id
        actual_market = market_id or self._market_id

        # Validate symbol consistency
        for idx, c in enumerate(sorted_candles):
            if c.symbol_id != actual_symbol:
                msg = (
                    f"Candle at index {idx} symbol '{c.symbol_id}' does not match "
                    f"dataset symbol '{actual_symbol}'"
                )
                raise FeatureEngineeringError(msg)

        samples: list[MultiSymbolSample] = []
        feature_names: tuple[str, ...] = (
            "feat_log_return_1",
            f"feat_momentum_{self._lookback}",
            f"feat_volatility_{self._lookback}",
            "feat_high_low_ratio",
            f"feat_volume_ratio_{self._lookback}",
        )

        # 2. Iterate each bar i where lookback window [i - L, i] is available
        for i in range(self._lookback, n_candles):
            curr_candle = sorted_candles[i]
            curr_close = curr_candle.close
            curr_ts = curr_candle.timestamp

            # Point-in-time feature calculation using window [i - lookback, i] ONLY
            prev_close = sorted_candles[i - 1].close
            base_lookback_close = sorted_candles[i - self._lookback].close

            log_ret_1 = math.log(curr_close / prev_close) if prev_close > 0 else 0.0
            momentum = (curr_close - base_lookback_close) / base_lookback_close

            # Rolling returns over lookback
            window_returns: list[float] = []
            for w in range(i - self._lookback + 1, i + 1):
                p_c = sorted_candles[w - 1].close
                c_c = sorted_candles[w].close
                window_returns.append(math.log(c_c / p_c) if p_c > 0 else 0.0)

            volatility = float(np.std(window_returns, ddof=1)) if len(window_returns) > 1 else 0.0
            hl_ratio = (curr_candle.high - curr_candle.low) / curr_close if curr_close > 0 else 0.0

            # Volume ratio relative to lookback average
            window_vols = [sorted_candles[w].volume for w in range(i - self._lookback, i + 1)]
            mean_vol = float(np.mean(window_vols)) if window_vols else 1.0
            vol_ratio = curr_candle.volume / (mean_vol + 1e-8)

            feats: dict[str, float] = {
                "feat_log_return_1": log_ret_1,
                f"feat_momentum_{self._lookback}": momentum,
                f"feat_volatility_{self._lookback}": volatility,
                "feat_high_low_ratio": hl_ratio,
                f"feat_volume_ratio_{self._lookback}": vol_ratio,
            }

            # 3. Target calculation over forward horizon H: [i, i + H]
            target_idx = i + self._horizon
            if target_idx < n_candles:
                target_candle = sorted_candles[target_idx]
                target_close = target_candle.close
                label_end_time = target_candle.timestamp

                forward_ret = (target_close - curr_close) / curr_close
                target_direction = 1.0 if forward_ret > 0.0 else 0.0
            else:
                # Horizon extends beyond available candle history
                label_end_time = None
                target_direction = None

            sid = f"{actual_symbol}_{curr_ts.strftime('%Y%m%dT%H%M%SZ')}"
            meta: dict[str, Any] = {
                "candle_index": i,
                "reference_price": curr_close,
                "lookback_bars": self._lookback,
                "horizon_bars": self._horizon,
            }

            sample = MultiSymbolSample(
                sample_id=sid,
                symbol_id=actual_symbol,
                market_id=actual_market,
                timestamp=curr_ts,
                label_end_time=label_end_time,
                features=feats,
                target=target_direction,
                metadata=meta,
            )
            samples.append(sample)

        # 4. Filter labeled and unlabeled samples
        labeled_samples = [s for s in samples if s.target is not None]
        unlabeled_samples = [s for s in samples if s.target is None]

        if not labeled_samples:
            raise InsufficientDataError("Zero samples remained after forward horizon allocation")

        # 5. Partition into CV and final Holdout
        total_labeled = len(labeled_samples)
        if holdout_count > 0:
            num_holdout = min(holdout_count, total_labeled // 2)
        elif holdout_ratio > 0.0:
            num_holdout = round(total_labeled * holdout_ratio)
        else:
            num_holdout = 0

        if num_holdout > 0:
            cv_partition = tuple(labeled_samples[:-num_holdout])
            holdout_partition = tuple(labeled_samples[-num_holdout:])
        else:
            cv_partition = tuple(labeled_samples)
            holdout_partition = ()

        return MLDatasetSplits(
            cv_samples=cv_partition,
            holdout_samples=holdout_partition,
            unlabeled_samples=tuple(unlabeled_samples),
            feature_names=feature_names,
            symbol_id=actual_symbol,
            market_id=actual_market,
            lookback_bars=self._lookback,
            horizon_bars=self._horizon,
            total_candles=n_candles,
        )
