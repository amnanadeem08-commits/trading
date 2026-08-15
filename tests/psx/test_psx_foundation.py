from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from connectors.exceptions import RateLimitError
from connectors.psx_foundation import (
    PSXEmptyHistoryError,
    PSXHistoricalDataProvider,
    PSXMalformedResponseError,
    PSXSymbolUniverseProvider,
    PSXTemporaryFailureError,
    fetch_psx_daily_history,
    normalize_psx_symbol,
)
from historical.storage.repository import Repository


@pytest.fixture
def provider() -> PSXHistoricalDataProvider:
    return PSXHistoricalDataProvider(repository=Repository())


def _history_frame(*rows: dict[str, object]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def test_psx_symbols_normalize_and_duplicates_are_removed_safely() -> None:
    result = PSXSymbolUniverseProvider().load(["MEBL", "mebl.ka", "UBL", "", "bad$$"])

    assert [instrument.symbol for instrument in result.instruments] == ["MEBL", "UBL"]
    assert {issue.reason for issue in result.issues} == {"duplicate_symbol", "blank_symbol", "invalid_symbol"}


def test_normalize_psx_symbol_returns_canonical_exchange_symbol() -> None:
    assert normalize_psx_symbol("mebl.ka") == "MEBL"


def test_valid_ohlcv_response_normalizes_successfully(provider: PSXHistoricalDataProvider) -> None:
    provider._download = lambda *_args, **_kwargs: _history_frame(
        {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 105.0, "Low": 99.0, "Close": 104.0, "Volume": 1000},
        {"Date": datetime(2026, 8, 11), "Open": 104.0, "High": 106.0, "Low": 103.0, "Close": 105.0, "Volume": 800},
    )

    result = provider.fetch_daily_history("MEBL")

    assert len(result.bars) == 2
    assert result.bars[0].timestamp.tzinfo == UTC
    assert result.instrument.symbol == "MEBL"



def test_live_like_ohlc_envelope_anomalies_are_normalized_safely(provider: PSXHistoricalDataProvider) -> None:
    provider._download = lambda *_args, **_kwargs: _history_frame(
        {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 99.5, "Low": 98.0, "Close": 101.0, "Volume": 1000},
        {"Date": datetime(2026, 8, 11), "Open": 101.0, "High": 103.0, "Low": 101.5, "Close": 100.5, "Volume": 900},
    )

    result = provider.fetch_daily_history("MEBL")

    assert len(result.bars) == 2
    assert result.bars[0].high == 101.0
    assert result.bars[1].low == 100.5
def test_empty_response_is_handled_safely(provider: PSXHistoricalDataProvider) -> None:
    provider._download = lambda *_args, **_kwargs: pd.DataFrame()

    with pytest.raises(PSXEmptyHistoryError):
        provider.fetch_daily_history("MEBL")


def test_malformed_response_is_handled_safely(provider: PSXHistoricalDataProvider) -> None:
    provider._download = lambda *_args, **_kwargs: _history_frame(
        {"Date": datetime(2026, 8, 10), "Open": "bad", "High": 105.0, "Low": 99.0, "Close": 104.0, "Volume": 1000},
    )

    with pytest.raises(PSXMalformedResponseError):
        provider.fetch_daily_history("MEBL")


def test_timeout_or_upstream_failure_does_not_crash(provider: PSXHistoricalDataProvider) -> None:
    def _raise(*_args, **_kwargs):
        raise TimeoutError("provider timeout")

    provider._download = _raise
    with pytest.raises(PSXTemporaryFailureError):
        provider.fetch_daily_history("MEBL")


def test_rate_limit_is_exposed_as_structured_error(provider: PSXHistoricalDataProvider) -> None:
    def _raise(*_args, **_kwargs):
        raise RuntimeError("HTTP 429 rate limit")

    provider._download = _raise
    with pytest.raises(RateLimitError):
        provider.fetch_daily_history("MEBL")


def test_candles_are_sorted_and_duplicate_timestamps_removed(provider: PSXHistoricalDataProvider) -> None:
    provider._download = lambda *_args, **_kwargs: _history_frame(
        {"Date": datetime(2026, 8, 11), "Open": 104.0, "High": 106.0, "Low": 103.0, "Close": 105.0, "Volume": 800},
        {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 105.0, "Low": 99.0, "Close": 104.0, "Volume": 1000},
        {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 105.0, "Low": 99.0, "Close": 103.0, "Volume": 900},
    )

    result = provider.fetch_daily_history("MEBL")

    assert len(result.bars) == 2
    assert result.bars[0].timestamp < result.bars[1].timestamp
    assert result.bars[0].close == 103.0


def test_missing_volume_is_handled_safely(provider: PSXHistoricalDataProvider) -> None:
    provider._download = lambda *_args, **_kwargs: _history_frame(
        {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 105.0, "Low": 99.0, "Close": 104.0},
    )

    result = provider.fetch_daily_history("MEBL")

    assert result.bars[0].volume == 0.0


def test_cross_market_dataset_ids_prevent_symbol_collisions(provider: PSXHistoricalDataProvider) -> None:
    provider._download = lambda *_args, **_kwargs: _history_frame(
        {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 105.0, "Low": 99.0, "Close": 104.0, "Volume": 1000},
    )

    psx_result = provider.fetch_daily_history("MEBL")
    crypto_like_result = provider.fetch_daily_history("BTC")

    assert psx_result.dataset_id != crypto_like_result.dataset_id
    assert psx_result.instrument.symbol_id != crypto_like_result.instrument.symbol_id


def test_mebl_request_uses_psx_provider_path_and_conforms_to_shared_contract() -> None:
    calls: list[str] = []

    def _download(symbol: str, **_kwargs):
        calls.append(symbol)
        return _history_frame(
            {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 105.0, "Low": 99.0, "Close": 104.0, "Volume": 1000},
            {"Date": datetime(2026, 8, 11), "Open": 104.0, "High": 106.0, "Low": 103.0, "Close": 105.0, "Volume": 800},
        )

    provider = PSXHistoricalDataProvider(repository=Repository(), download=_download)
    result = fetch_psx_daily_history("MEBL", provider=provider)
    records = provider.load_market_records(result)

    assert calls == ["MEBL.KA"]
    assert result.instrument.symbol_id == "PSX:MEBL"
    assert len(records) == 2
    assert all(record.symbol_id == "PSX:MEBL" for record in records)


def test_cache_is_used_for_repeat_requests(provider: PSXHistoricalDataProvider) -> None:
    calls: list[int] = []

    def _download(*_args, **_kwargs):
        calls.append(1)
        return _history_frame(
            {"Date": datetime(2026, 8, 10), "Open": 100.0, "High": 105.0, "Low": 99.0, "Close": 104.0, "Volume": 1000},
        )

    provider._download = _download
    first = provider.fetch_daily_history("MEBL", start=datetime(2026, 8, 1).date(), end=datetime(2026, 8, 12).date())
    second = provider.fetch_daily_history("MEBL", start=datetime(2026, 8, 1).date(), end=datetime(2026, 8, 12).date())

    assert len(calls) == 1
    assert first.from_cache is False
    assert second.from_cache is True
