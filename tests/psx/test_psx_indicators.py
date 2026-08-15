from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from psx.scanner import load_psx_signal_settings, summarize_psx_technical


@pytest.fixture
def history() -> pd.DataFrame:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    price = 100.0
    for index in range(80):
        rows.append(
            {
                "timestamp": base + timedelta(days=index),
                "open": price,
                "high": price + 2.0,
                "low": price - 1.0,
                "close": price + 1.0,
                "volume": 1000.0 + index * 10,
            }
        )
        price += 1.0
    return pd.DataFrame(rows)


def test_sufficient_history_produces_expected_indicator_fields(history: pd.DataFrame) -> None:
    result = summarize_psx_technical(history, settings=load_psx_signal_settings())

    assert {"ema20", "ema50", "rsi", "macd", "macd_signal", "macd_histogram", "atr14", "volume_sma20"} <= set(result)
    assert result["latest_price"] > 0


def test_insufficient_history_is_handled_safely(history: pd.DataFrame) -> None:
    with pytest.raises(ValueError, match="insufficient_history"):
        summarize_psx_technical(history.head(20), settings=load_psx_signal_settings())
