from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from connectors.psx_foundation import PSXHistoricalDataProvider, PSXTemporaryFailureError
from historical.storage.repository import Repository
from models.psx_signal import PSXScanStatus
from psx.scanner import rank_psx_signals, scan_psx_market


def _history(*, start: float = 100.0, step: float = 1.0, periods: int = 80) -> pd.DataFrame:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    price = start
    for index in range(periods):
        rows.append(
            {
                "Date": base + timedelta(days=index),
                "Open": price,
                "High": price + 2.0,
                "Low": price - 1.0,
                "Close": price + 1.0,
                "Volume": 1000.0 + index * 25,
            }
        )
        price += step
    return pd.DataFrame(rows)


def test_multiple_psx_symbols_scan_successfully() -> None:
    def _download(symbol: str, **_kwargs):
        return _history(start=100.0 if symbol.startswith("M") else 90.0, step=1.0)

    provider = PSXHistoricalDataProvider(repository=Repository(), download=_download)
    result = scan_psx_market(symbols=["MEBL", "HBL"], provider=provider)

    assert list(result["symbol"]) == ["HBL", "MEBL"] or list(result["symbol"]) == ["MEBL", "HBL"]
    assert (result["status"] == PSXScanStatus.OK.value).all()
    assert set(result["signal"]) <= {"BUY", "HOLD", "SELL"}


def test_one_symbol_provider_failure_does_not_terminate_scan() -> None:
    def _download(symbol: str, **_kwargs):
        if symbol == "HBL.KA":
            raise PSXTemporaryFailureError("temporary failure")
        return _history()

    provider = PSXHistoricalDataProvider(repository=Repository(), download=_download)
    result = scan_psx_market(symbols=["MEBL", "HBL", "UBL"], provider=provider)

    assert list(result["symbol"].sort_values()) == ["HBL", "MEBL", "UBL"]
    failed = result[result["symbol"] == "HBL"].iloc[0]
    assert failed["status"] == PSXScanStatus.PROVIDER_ERROR.value
    assert (result[result["symbol"] != "HBL"]["status"] == PSXScanStatus.OK.value).all()


def test_duplicate_symbol_does_not_generate_duplicate_result() -> None:
    provider = PSXHistoricalDataProvider(repository=Repository(), download=lambda *_args, **_kwargs: _history())
    result = scan_psx_market(symbols=["MEBL", "mebl.ka", "MEBL"], provider=provider)

    assert list(result["symbol"]) == ["MEBL"]


def test_scanner_continues_after_empty_data() -> None:
    def _download(symbol: str, **_kwargs):
        return pd.DataFrame() if symbol == "HBL.KA" else _history()

    provider = PSXHistoricalDataProvider(repository=Repository(), download=_download)
    result = scan_psx_market(symbols=["MEBL", "HBL"], provider=provider)

    assert len(result) == 2
    empty_row = result[result["symbol"] == "HBL"].iloc[0]
    assert empty_row["status"] == PSXScanStatus.EMPTY_HISTORY.value


def test_deterministic_buy_hold_sell_behavior_is_testable() -> None:
    def _sideways_history() -> pd.DataFrame:
        base = datetime(2026, 1, 1, tzinfo=UTC)
        rows = []
        close_cycle = (100.2, 99.8, 100.0, 100.0)
        for index in range(80):
            close = close_cycle[index % len(close_cycle)]
            rows.append(
                {
                    "Date": base + timedelta(days=index),
                    "Open": 100.0,
                    "High": 100.8,
                    "Low": 99.2,
                    "Close": close,
                    "Volume": 1000.0 + (index % 3) * 5,
                }
            )
        return pd.DataFrame(rows)

    def _download(symbol: str, **_kwargs):
        if symbol == "BUYME.KA":
            return _history(start=100.0, step=1.2)
        if symbol == "SELLME.KA":
            return _history(start=200.0, step=-1.1)
        return _sideways_history()

    provider = PSXHistoricalDataProvider(repository=Repository(), download=_download)
    result = scan_psx_market(symbols=["BUYME", "SELLME", "HOLDME"], provider=provider)
    by_symbol = {row["symbol"]: row for row in result.to_dict(orient="records")}

    assert by_symbol["BUYME"]["signal"] == "BUY"
    assert by_symbol["SELLME"]["signal"] == "SELL"
    assert by_symbol["HOLDME"]["signal"] == "HOLD"


def test_malformed_indicator_path_is_handled_safely() -> None:
    provider = PSXHistoricalDataProvider(repository=Repository(), download=lambda *_args, **_kwargs: _history(periods=20))
    result = scan_psx_market(symbols=["MEBL"], provider=provider)

    row = result.iloc[0].to_dict()
    assert row["status"] == PSXScanStatus.INSUFFICIENT_DATA.value
    assert row["signal"] == "n/a"


def test_signal_result_includes_transparent_evidence_source() -> None:
    provider = PSXHistoricalDataProvider(repository=Repository(), download=lambda *_args, **_kwargs: _history())
    result = scan_psx_market(symbols=["MEBL"], provider=provider)

    row = result.iloc[0].to_dict()
    assert row["signal_source"] == "psx_technical_scanner"
    assert row["provider_symbol"] == "MEBL.KA"
    assert row["reasoning"]
    assert row["evidence_summary"]
    assert row["llm_used"] is False


def test_ranking_is_deterministic_for_equal_inputs() -> None:
    df = pd.DataFrame(
        [
            {"symbol": "BBB", "status": "ok", "signal": "BUY", "score": 4.0},
            {"symbol": "AAA", "status": "ok", "signal": "BUY", "score": 4.0},
            {"symbol": "ERR", "status": "provider_error", "signal": "n/a", "score": None},
        ]
    )

    ranked = rank_psx_signals(df)

    assert list(ranked["symbol"]) == ["AAA", "BBB", "ERR"]


def test_psx_scanner_uses_psx_provider_not_binance() -> None:
    calls: list[str] = []

    def _download(symbol: str, **_kwargs):
        calls.append(symbol)
        return _history()

    provider = PSXHistoricalDataProvider(repository=Repository(), download=_download)
    result = scan_psx_market(symbols=["MEBL"], provider=provider)

    assert calls == ["MEBL.KA"]
    assert result.iloc[0]["market_id"] == "equity:psx"


def test_mebl_flows_provider_to_signal_result() -> None:
    provider = PSXHistoricalDataProvider(repository=Repository(), download=lambda *_args, **_kwargs: _history())
    result = scan_psx_market(symbols=["MEBL"], provider=provider)

    row = result.iloc[0].to_dict()
    assert row["symbol"] == "MEBL"
    assert row["provider_symbol"] == "MEBL.KA"
    assert row["status"] == PSXScanStatus.OK.value
    assert row["timestamp"]
