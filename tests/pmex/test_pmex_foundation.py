from __future__ import annotations

import pandas as pd
import pytest

import main
from config.settings import AppSettings
from connectors.market_registry import get_connector_registry, reset_connector_registry
from connectors.pmex_connector import fetch_pmex_ohlcv_df, get_pmex_instruments, yahoo_symbol_for_pmex
from connectors.pmex_foundation import (
    PMEXEmptyHistoryError,
    PMEXHistoricalDataProvider,
    PMEXMalformedResponseError,
    PMEXMarketConnector,
    PMEXTemporaryFailureError,
    PMEX_MARKET_ID,
    load_pmex_instruments,
    register_pmex_connector,
)
from data.cache import InMemoryDatasetCache
from historical.storage.repository import Repository
from market_data.registry.market_registry import MarketDataRegistry
from models.pmex import PMEXInstrumentType, PMEXMetadataCoverage


@pytest.fixture(autouse=True)
def _reset_registries() -> None:
    reset_connector_registry()
    yield
    reset_connector_registry()


def _frame(*, duplicate: bool = False, include_volume: bool = True) -> pd.DataFrame:
    index = pd.to_datetime(["2026-08-10", "2026-08-11", "2026-08-12"], utc=True)
    data = {
        "Open": [100.0, 101.0, 102.0],
        "High": [101.0, 102.0, 103.0],
        "Low": [99.0, 100.0, 101.0],
        "Close": [100.5, 101.5, 102.5],
    }
    if include_volume:
        data["Volume"] = [10.0, 11.0, 12.0]
    frame = pd.DataFrame(data, index=index)
    frame.index.name = "Date"
    if duplicate:
        return pd.concat([frame.iloc[[0]], frame])
    return frame


def test_configured_universe_and_mapping_remain_the_current_seven_instruments() -> None:
    instruments = get_pmex_instruments()

    assert instruments == ["GOLD", "SILVER", "CRUDE_OIL", "BRENT", "NATURAL_GAS", "COPPER", "COTTON"]
    assert yahoo_symbol_for_pmex("gold") == "GC=F"
    assert yahoo_symbol_for_pmex("natural gas") == "NG=F"


def test_universe_loader_handles_duplicates_and_unsupported_mappings() -> None:
    result = load_pmex_instruments(["GOLD", "gold", "UNKNOWN", "  "])

    assert [item.canonical_symbol for item in result.instruments] == ["GOLD"]
    assert {issue.reason for issue in result.issues} == {"duplicate_symbol", "unsupported_mapping", "blank_symbol"}


def test_proxy_metadata_is_represented_honestly_and_unknown_contract_fields_stay_unavailable() -> None:
    instrument = load_pmex_instruments(["GOLD"]).instruments[0]

    assert instrument.instrument_type == PMEXInstrumentType.PROXY
    assert instrument.contract_specific is False
    assert instrument.provider_market == "Yahoo"
    assert instrument.target_market == "PMEX"
    assert instrument.metadata_coverage == PMEXMetadataCoverage.PROXY_ONLY
    assert instrument.contract_month is None
    assert instrument.expiry_date is None
    assert instrument.lot_size is None
    assert instrument.tick_size is None


def test_valid_history_normalizes_and_uses_cache() -> None:
    calls: list[str] = []

    def download(symbol: str, **kwargs):
        calls.append(symbol)
        return _frame(duplicate=True)

    provider = PMEXHistoricalDataProvider(download=download, cache=InMemoryDatasetCache(max_entries=8))
    first = provider.fetch_daily_history("GOLD")
    second = provider.fetch_daily_history("GOLD")

    assert len(first.bars) == 3
    assert second.from_cache is True
    assert calls == ["GC=F"]
    assert [bar.close for bar in first.bars] == [100.5, 101.5, 102.5]


def test_failed_call_does_not_poison_cache() -> None:
    attempts = {"count": 0}

    def download(symbol: str, **kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise TimeoutError("temporary timeout")
        return _frame()

    provider = PMEXHistoricalDataProvider(download=download, cache=InMemoryDatasetCache(max_entries=8))

    with pytest.raises(PMEXTemporaryFailureError):
        provider.fetch_daily_history("SILVER")

    recovered = provider.fetch_daily_history("SILVER")
    cached = provider.fetch_daily_history("SILVER")

    assert recovered.from_cache is False
    assert cached.from_cache is True
    assert attempts["count"] == 2


def test_empty_and_malformed_history_are_handled_safely() -> None:
    empty_provider = PMEXHistoricalDataProvider(download=lambda symbol, **kwargs: pd.DataFrame())
    with pytest.raises(PMEXEmptyHistoryError):
        empty_provider.fetch_daily_history("BRENT")

    malformed = pd.DataFrame({"Date": pd.to_datetime(["2026-08-10"]), "Open": [100.0], "High": [101.0], "Close": [100.5]})
    malformed_provider = PMEXHistoricalDataProvider(download=lambda symbol, **kwargs: malformed)
    with pytest.raises(PMEXMalformedResponseError):
        malformed_provider.fetch_daily_history("COPPER")


def test_missing_volume_is_normalized_to_zero_without_fabricating_candles() -> None:
    provider = PMEXHistoricalDataProvider(download=lambda symbol, **kwargs: _frame(include_volume=False))
    result = provider.fetch_daily_history("COTTON")

    assert len(result.bars) == 3
    assert all(bar.volume == 0.0 for bar in result.bars)


def test_one_symbol_provider_failure_is_isolated_from_subsequent_requests() -> None:
    def download(symbol: str, **kwargs):
        if symbol == "CL=F":
            raise TimeoutError("crude unavailable")
        return _frame()

    provider = PMEXHistoricalDataProvider(download=download)
    with pytest.raises(PMEXTemporaryFailureError):
        provider.fetch_daily_history("CRUDE_OIL")

    success = provider.fetch_daily_history("GOLD")
    assert len(success.bars) == 3


def test_cross_market_dataset_identity_does_not_collide_and_no_binance_provider_is_invoked(monkeypatch: pytest.MonkeyPatch) -> None:
    repository = Repository()
    provider = PMEXHistoricalDataProvider(download=lambda symbol, **kwargs: _frame(), repository=repository)
    pmex = provider.fetch_daily_history("GOLD")

    assert pmex.dataset_id.startswith("pmex:")
    assert PMEX_MARKET_ID in repository.metadata(pmex.dataset_id).tags

    monkeypatch.setattr(main, "fetch_ohlcv_df", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Binance fetch should not run for PMEX")))
    monkeypatch.setattr(main, "analyze", lambda symbol, technicals, sentiment_note, market_name: {"symbol": symbol, "signal": "HOLD", "confidence": "low", "reasoning": "ok", "fomo_fear_note": "n/a", "invalidation": "n/a"})
    sample_df = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=40, freq="D", tz="UTC"),
        "open": [100.0 + i for i in range(40)],
        "high": [101.0 + i for i in range(40)],
        "low": [99.0 + i for i in range(40)],
        "close": [100.5 + i for i in range(40)],
        "volume": [10.0 + i for i in range(40)],
    })
    monkeypatch.setattr(main, "get_symbols_and_fetcher", lambda market, symbols_override=None: (["GOLD"], lambda symbol: sample_df, 0.0))

    result = main.scan_market("pmex")
    assert list(result["symbol"]) == ["GOLD"]


def test_modern_registration_recognizes_pmex_and_market_catalog_can_store_proxy_history() -> None:
    register_pmex_connector()
    registry = get_connector_registry()
    assert registry.connector_exists(PMEX_MARKET_ID) is True
    connector = registry.get(PMEX_MARKET_ID)
    assert isinstance(connector, PMEXMarketConnector)

    provider = PMEXHistoricalDataProvider(download=lambda symbol, **kwargs: _frame())
    result = provider.fetch_daily_history("GOLD")
    market_registry = MarketDataRegistry()
    entry = provider.register_market_dataset(result, registry=market_registry)

    assert market_registry.exists(result.dataset_id) is True
    assert entry.symbol_id == result.instrument.symbol_id


def test_pmex_market_registration_is_present_in_settings() -> None:
    settings = AppSettings.from_sources()

    assert any(
        entry.market_id == PMEX_MARKET_ID
        and entry.connector_class == "connectors.pmex_foundation.PMEXMarketConnector"
        and entry.enabled is True
        for entry in settings.markets
    )


def test_legacy_scan_market_pmex_path_remains_reachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "analyze", lambda symbol, technicals, sentiment_note, market_name: {"symbol": symbol, "signal": "BUY", "confidence": "medium", "reasoning": "legacy path ok", "fomo_fear_note": "n/a", "invalidation": "n/a"})
    sample_df = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=40, freq="D", tz="UTC"),
        "open": [100.0 + i for i in range(40)],
        "high": [101.0 + i for i in range(40)],
        "low": [99.0 + i for i in range(40)],
        "close": [100.5 + i for i in range(40)],
        "volume": [10.0 + i for i in range(40)],
    })
    monkeypatch.setattr(main, "get_symbols_and_fetcher", lambda market, symbols_override=None: (["GOLD", "SILVER"], lambda symbol: sample_df, 0.0))

    frame = main.scan_market("pmex")

    assert set(frame["symbol"]) == {"GOLD", "SILVER"}
    assert set(frame["signal"]) <= {"BUY", "HOLD", "SELL"}
    assert set(frame["status"]) == {"ok"}

    assert set(frame["symbol"]) == {"GOLD", "SILVER"}
    assert set(frame["signal"]) <= {"BUY", "HOLD", "SELL"}
    assert set(frame["status"]) == {"ok"}
    assert set(frame["signal"]) <= {"BUY", "HOLD", "SELL"}
