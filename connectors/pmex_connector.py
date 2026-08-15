"""Legacy PMEX compatibility wrapper backed by the modern proxy foundation."""

from __future__ import annotations

import pandas as pd

from connectors.pmex_foundation import (
    PMEXHistoricalDataProvider,
    get_pmex_instruments as _foundation_get_pmex_instruments,
    load_pmex_foundation_settings,
)


def get_pmex_instruments() -> list[str]:
    """Return every supported PMEX instrument from configuration (no truncation)."""
    return _foundation_get_pmex_instruments()


def yahoo_symbol_for_pmex(instrument: str) -> str:
    """Map a PMEX instrument id to its Yahoo proxy ticker."""
    return PMEXHistoricalDataProvider().build_instrument(instrument).provider_symbol


def _bars_to_frame(bars) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp": [bar.timestamp for bar in bars],
            "open": [bar.open for bar in bars],
            "high": [bar.high for bar in bars],
            "low": [bar.low for bar in bars],
            "close": [bar.close for bar in bars],
            "volume": [bar.volume for bar in bars],
        }
    )


def fetch_pmex_ohlcv_df(
    instrument: str,
    *,
    period: str | None = None,
    interval: str | None = None,
) -> pd.DataFrame:
    """Return OHLCV for a PMEX instrument via the contract-aware proxy foundation."""
    settings = load_pmex_foundation_settings()
    provider = PMEXHistoricalDataProvider(
        settings=settings.model_copy(
            update={
                "default_period": period or settings.default_period,
                "default_timeframe": interval or settings.default_timeframe,
            }
        )
    )
    result = provider.fetch_daily_history(instrument, timeframe=interval or settings.default_timeframe)
    if not result.bars:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    return _bars_to_frame(result.bars)
