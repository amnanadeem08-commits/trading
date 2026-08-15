from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

import main
from connectors.pmex_foundation import PMEXHistoricalDataProvider
from models.pmex_signal import PMEXScanStatus
from pmex.scanner import (
    classify_pmex_signal,
    load_pmex_signal_settings,
    rank_pmex_signals,
    scan_pmex_market,
    summarize_pmex_technical,
)


def _history_frame(
    closes: list[float],
    *,
    volumes: list[float] | None = None,
    start: datetime | None = None,
) -> pd.DataFrame:
    base = start or datetime(2026, 1, 1, tzinfo=UTC)
    index = pd.date_range(base, periods=len(closes), freq="D", tz="UTC")
    frame = pd.DataFrame(
        {
            "Open": closes,
            "High": [value + 2.0 for value in closes],
            "Low": [value - 2.0 for value in closes],
            "Close": closes,
            "Volume": volumes or [100.0 + idx for idx in range(len(closes))],
        },
        index=index,
    )
    frame.index.name = "Date"
    return frame


def _download_from_mapping(mapping: dict[str, object]):
    def _download(symbol: str, **kwargs):
        value = mapping[symbol]
        if isinstance(value, Exception):
            raise value
        return value

    return _download


def test_all_configured_instruments_can_be_processed_from_mocked_bars() -> None:
    bullish = _history_frame([100.0 + index * 1.8 for index in range(90)])
    provider = PMEXHistoricalDataProvider(
        download=_download_from_mapping(
            {
                "GC=F": bullish,
                "SI=F": bullish,
                "CL=F": bullish,
                "BZ=F": bullish,
                "NG=F": bullish,
                "HG=F": bullish,
                "CT=F": bullish,
            }
        )
    )

    frame = scan_pmex_market(provider=provider)

    assert len(frame) == 7
    assert set(frame["status"]) == {PMEXScanStatus.OK.value}
    assert set(frame["metadata_coverage"]) == {"PROXY_ONLY"}


def test_one_provider_failure_isolated_from_remaining_pmex_symbols() -> None:
    bullish = _history_frame([100.0 + index * 1.6 for index in range(90)])
    provider = PMEXHistoricalDataProvider(
        download=_download_from_mapping(
            {
                "GC=F": bullish,
                "SI=F": bullish,
                "CL=F": TimeoutError("proxy timeout"),
                "BZ=F": bullish,
                "NG=F": bullish,
                "HG=F": bullish,
                "CT=F": bullish,
            }
        )
    )

    frame = scan_pmex_market(provider=provider)

    crude = frame.loc[frame["symbol"] == "CRUDE_OIL"].iloc[0]
    gold = frame.loc[frame["symbol"] == "GOLD"].iloc[0]
    assert crude["status"] == PMEXScanStatus.PROVIDER_ERROR.value
    assert gold["status"] == PMEXScanStatus.OK.value


def test_insufficient_history_is_reported_honestly() -> None:
    short_frame = _history_frame([100.0 + index for index in range(20)])
    provider = PMEXHistoricalDataProvider(download=lambda symbol, **kwargs: short_frame)

    frame = scan_pmex_market(symbols=["GOLD"], provider=provider)

    row = frame.iloc[0]
    assert row["status"] == PMEXScanStatus.INSUFFICIENT_DATA.value
    assert row["signal"] == "n/a"


def test_summarize_pmex_technical_rejects_malformed_input_safely() -> None:
    provider = PMEXHistoricalDataProvider()
    instrument = provider.build_instrument("GOLD")
    malformed = pd.DataFrame({"timestamp": [], "open": []})

    with pytest.raises(ValueError, match="malformed_input"):
        summarize_pmex_technical(malformed, instrument=instrument)


def test_deterministic_buy_hold_sell_behavior_and_evidence_are_testable() -> None:
    provider = PMEXHistoricalDataProvider()
    instrument = provider.build_instrument("GOLD")
    settings = load_pmex_signal_settings()

    buy_summary = summarize_pmex_technical(
        pd.DataFrame(
            {
                "timestamp": pd.date_range("2026-01-01", periods=90, freq="D", tz="UTC"),
                "open": [100.0 + index * 2.0 for index in range(90)],
                "high": [101.0 + index * 2.0 for index in range(90)],
                "low": [99.0 + index * 2.0 for index in range(90)],
                "close": [100.0 + index * 2.0 for index in range(90)],
                "volume": [200.0 + index for index in range(90)],
            }
        ),
        instrument=instrument,
        settings=settings,
    )
    hold_summary = {
        "latest_price": 100.0,
        "timestamp": pd.Timestamp("2026-03-31", tz="UTC"),
        "ema20": 100.1,
        "ema50": 100.0,
        "rsi": 50.0,
        "macd": 0.01,
        "macd_signal": 0.02,
        "macd_histogram": -0.01,
        "macd_state": "negative",
        "atr14": 1.0,
        "volume_sma20": 120.0,
        "volume_ratio": 0.95,
        "volatility_pct": 1.0,
        "volatility_status": "normal",
        "stop_distance_pct": 1.5,
        "volume_usable": True,
        "metadata_coverage": instrument.metadata_coverage.value,
    }
    sell_summary = summarize_pmex_technical(
        pd.DataFrame(
            {
                "timestamp": pd.date_range("2026-01-01", periods=90, freq="D", tz="UTC"),
                "open": [280.0 - index * 2.0 for index in range(90)],
                "high": [281.0 - index * 2.0 for index in range(90)],
                "low": [279.0 - index * 2.0 for index in range(90)],
                "close": [280.0 - index * 2.0 for index in range(90)],
                "volume": [220.0 + index for index in range(90)],
            }
        ),
        instrument=instrument,
        settings=settings,
    )

    buy_signal = classify_pmex_signal(buy_summary, instrument=instrument, settings=settings)
    hold_signal = classify_pmex_signal(hold_summary, instrument=instrument, settings=settings)
    sell_signal = classify_pmex_signal(sell_summary, instrument=instrument, settings=settings)

    assert buy_signal[0] == "BUY"
    assert hold_signal[0] == "HOLD"
    assert sell_signal[0] == "SELL"
    assert "Yahoo continuous futures proxy" in buy_signal[4]


def test_ranking_orders_buys_then_holds_then_sells_then_errors() -> None:
    ranked = rank_pmex_signals(
        pd.DataFrame(
            [
                {"symbol": "SELLER", "status": "ok", "signal": "SELL", "score": -5.0},
                {"symbol": "BUYER", "status": "ok", "signal": "BUY", "score": 5.0},
                {"symbol": "HOLDER", "status": "ok", "signal": "HOLD", "score": 0.4},
                {"symbol": "ERROR", "status": "provider_error", "signal": "n/a", "score": None},
            ]
        )
    )

    assert list(ranked["symbol"]) == ["BUYER", "HOLDER", "SELLER", "ERROR"]


def test_main_pmex_path_uses_deterministic_scanner_not_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = pd.DataFrame([{"symbol": "GOLD", "signal": "BUY", "confidence": "low"}])
    monkeypatch.setattr(main, "scan_pmex_market", lambda symbols=None: expected)
    monkeypatch.setattr(
        main,
        "analyze",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM path must not run for PMEX")),
    )

    result = main.scan_market("pmex")

    assert result.equals(expected)
