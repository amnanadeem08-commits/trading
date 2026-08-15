from __future__ import annotations

import pandas as pd

from connectors.pmex_foundation import PMEXHistoricalDataProvider
from pmex.backtest import run_pmex_proxy_backtest


def _history_frame() -> pd.DataFrame:
    closes = [120.0 - index * 1.2 for index in range(40)] + [72.0 + index * 0.5 for index in range(40)]
    index = pd.date_range("2026-01-01", periods=len(closes), freq="D", tz="UTC")
    frame = pd.DataFrame(
        {
            "Open": closes,
            "High": [value + 2.0 for value in closes],
            "Low": [value - 2.0 for value in closes],
            "Close": closes,
            "Volume": [100.0 + idx for idx in range(len(closes))],
        },
        index=index,
    )
    frame.index.name = "Date"
    return frame


def test_pmex_proxy_backtest_uses_historical_normalized_data_and_labels_proxy_simulation() -> None:
    provider = PMEXHistoricalDataProvider(download=lambda symbol, **kwargs: _history_frame())

    result = run_pmex_proxy_backtest("GOLD", provider=provider)

    assert result.label == "Proxy-data simulation"
    assert result.report.market_id == "commodity:pmex"
    assert result.report.deterministic is True
    assert any("Proxy-data simulation only" in warning for warning in result.report.warnings)
    assert any("no margin, leverage, or lot-size P&L" in note for note in result.report.technical_notes)
