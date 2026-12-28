"""Tests for read-only connector candle adapter and CandleProvider contract."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pandas as pd
import pytest

from market_data import (
    Candle,
    CandleAdapterError,
    ConnectorCandleAdapter,
    MarketNormalizationError,
    dataframe_to_candles,
    filter_candles_window,
    normalize_timestamp_to_utc,
)
from prediction_validation.contracts.prediction import PredictionRecord, SignalDirection
from prediction_validation.engine.file_store import FilePredictionValidationStore
from prediction_validation.engine.service import PredictionValidationService
from signal_engine.validation.evaluation_runner import PredictionEvaluationRunner


# ---------------------------------------------------------------------------
# Timestamp Normalization Tests
# ---------------------------------------------------------------------------


def test_normalize_timestamp_from_datetime_utc() -> None:
    dt = datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)
    result = normalize_timestamp_to_utc(dt)
    assert result == dt
    assert result.tzinfo == UTC


def test_normalize_timestamp_from_datetime_naive() -> None:
    dt = datetime(2026, 3, 15, 12, 0, 0)
    result = normalize_timestamp_to_utc(dt)
    assert result == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)
    assert result.tzinfo == UTC


def test_normalize_timestamp_from_datetime_non_utc() -> None:
    # Asia/Karachi is UTC+5
    tz_karachi = timezone(timedelta(hours=5))
    dt = datetime(2026, 3, 15, 17, 0, 0, tzinfo=tz_karachi)
    result = normalize_timestamp_to_utc(dt)
    assert result.tzinfo == UTC
    assert result == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)


def test_normalize_timestamp_from_pandas_timestamp() -> None:
    ts = pd.Timestamp("2026-03-15 12:00:00", tz="UTC")
    result = normalize_timestamp_to_utc(ts)
    assert result.tzinfo == UTC
    assert result == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)

    # Naive pandas timestamp
    ts_naive = pd.Timestamp("2026-03-15 12:00:00")
    result_naive = normalize_timestamp_to_utc(ts_naive)
    assert result_naive.tzinfo == UTC
    assert result_naive == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)


def test_normalize_timestamp_from_date() -> None:
    d = date(2026, 3, 15)
    result = normalize_timestamp_to_utc(d)
    assert result == datetime(2026, 3, 15, 0, 0, 0, tzinfo=UTC)
    assert result.tzinfo == UTC


def test_normalize_timestamp_from_numeric_epochs() -> None:
    # Seconds epoch (1773576000 is 2026-03-15 12:00:00 UTC)
    result_sec = normalize_timestamp_to_utc(1773576000)
    assert result_sec.tzinfo == UTC
    assert result_sec == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)

    # Milliseconds epoch (1773576000000)
    result_ms = normalize_timestamp_to_utc(1773576000000)
    assert result_ms.tzinfo == UTC
    assert result_ms == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)


def test_normalize_timestamp_from_iso_strings() -> None:
    result_z = normalize_timestamp_to_utc("2026-03-15T12:00:00Z")
    assert result_z == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)

    result_offset = normalize_timestamp_to_utc("2026-03-15T17:00:00+05:00")
    assert result_offset == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)

    result_plain = normalize_timestamp_to_utc("2026-03-15 12:00:00")
    assert result_plain == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)


def test_normalize_timestamp_invalid_inputs_raise() -> None:
    with pytest.raises(MarketNormalizationError, match="cannot be None"):
        normalize_timestamp_to_utc(None)

    with pytest.raises(MarketNormalizationError, match="Empty timestamp string"):
        normalize_timestamp_to_utc("   ")

    with pytest.raises(MarketNormalizationError, match="cannot be None or NaT"):
        normalize_timestamp_to_utc(pd.NaT)

    with pytest.raises(MarketNormalizationError, match="Invalid numeric timestamp"):
        normalize_timestamp_to_utc(float("nan"))

    with pytest.raises(MarketNormalizationError, match="Unsupported timestamp"):
        normalize_timestamp_to_utc("not-a-valid-timestamp-at-all")

    with pytest.raises(MarketNormalizationError, match="Unsupported timestamp type"):
        normalize_timestamp_to_utc([2026, 3, 15])


# ---------------------------------------------------------------------------
# Binance DataFrame Adapter Tests
# ---------------------------------------------------------------------------


def test_binance_dataframe_conversion() -> None:
    # Simulated ccxt / fetch_ohlcv_df return structure
    raw_timestamps = [
        1773576000000,  # 12:00 UTC
        1773579600000,  # 13:00 UTC
        1773583200000,  # 14:00 UTC
    ]
    df = pd.DataFrame({
        "timestamp": pd.to_datetime(raw_timestamps, unit="ms"),
        "open": [100.0, 101.0, 102.5],
        "high": [102.0, 103.5, 104.0],
        "low": [99.5, 100.5, 101.5],
        "close": [101.0, 102.5, 103.0],
        "volume": [150.0, 200.0, 180.0],
    })

    candles = ConnectorCandleAdapter.from_binance_dataframe(df, "BTC/USDT")
    assert len(candles) == 3

    assert all(isinstance(c, Candle) for c in candles)
    assert all(c.symbol_id == "BTC/USDT" for c in candles)
    assert all(c.dataset_id == "binance_ohlcv" for c in candles)
    assert all(c.timestamp.tzinfo == UTC for c in candles)

    # Check order and sequence
    assert [c.sequence for c in candles] == [0, 1, 2]
    assert candles[0].timestamp == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)
    assert candles[1].timestamp == datetime(2026, 3, 15, 13, 0, 0, tzinfo=UTC)
    assert candles[2].timestamp == datetime(2026, 3, 15, 14, 0, 0, tzinfo=UTC)

    # Check values
    assert candles[0].open == 100.0
    assert candles[0].high == 102.0
    assert candles[0].low == 99.5
    assert candles[0].close == 101.0
    assert candles[0].volume == 150.0
    assert "binance_ohlcv:BTC/USDT:" in candles[0].record_id


# ---------------------------------------------------------------------------
# PSX DataFrame Adapter Tests
# ---------------------------------------------------------------------------


def test_psx_dataframe_conversion_with_timezone() -> None:
    # PSX data often comes with UTC+5 timezone or Datetime index
    tz_karachi = timezone(timedelta(hours=5))
    times = [
        datetime(2026, 3, 15, 14, 30, tzinfo=tz_karachi),  # 09:30 UTC
        datetime(2026, 3, 15, 15, 30, tzinfo=tz_karachi),  # 10:30 UTC
    ]
    df = pd.DataFrame({
        "timestamp": times,
        "open": [250.0, 252.0],
        "high": [255.0, 256.0],
        "low": [249.0, 251.0],
        "close": [252.0, 254.5],
        "volume": [50000.0, 65000.0],
    })

    candles = ConnectorCandleAdapter.from_psx_dataframe(df, "ENGRO")
    assert len(candles) == 2
    assert all(c.dataset_id == "psx_ohlcv" for c in candles)
    assert all(c.symbol_id == "ENGRO" for c in candles)

    # Confirm timestamps are converted to UTC
    assert candles[0].timestamp == datetime(2026, 3, 15, 9, 30, tzinfo=UTC)
    assert candles[1].timestamp == datetime(2026, 3, 15, 10, 30, tzinfo=UTC)
    assert candles[0].close == 252.0
    assert candles[1].close == 254.5


def test_psx_dataframe_conversion_datetime_index_and_casing() -> None:
    # yfinance often returns TitleCase columns with DatetimeIndex
    idx = pd.to_datetime(["2026-03-10", "2026-03-11"])
    df = pd.DataFrame(
        {
            "Open": [300.0, 305.0],
            "High": [310.0, 312.0],
            "Low": [298.0, 302.0],
            "Close": [305.0, 308.0],
            "Volume": [12000.0, 15000.0],
        },
        index=idx,
    )
    df.index.name = "Date"

    candles = dataframe_to_candles(df, symbol_id="OGDC.KA", dataset_id="psx_daily")
    assert len(candles) == 2
    assert candles[0].symbol_id == "OGDC.KA"
    assert candles[0].dataset_id == "psx_daily"
    assert candles[0].timestamp == datetime(2026, 3, 10, 0, 0, tzinfo=UTC)
    assert candles[1].timestamp == datetime(2026, 3, 11, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# PMEX DataFrame Adapter Tests
# ---------------------------------------------------------------------------


def test_pmex_dataframe_conversion() -> None:
    df = pd.DataFrame({
        "timestamp": [
            datetime(2026, 3, 15, 8, 0, tzinfo=UTC),
            datetime(2026, 3, 15, 9, 0, tzinfo=UTC),
        ],
        "open": [2350.0, 2355.0],
        "high": [2360.0, 2362.0],
        "low": [2345.0, 2350.0],
        "close": [2355.0, 2358.0],
        "volume": [10.0, 15.0],
    })

    candles = ConnectorCandleAdapter.from_pmex_dataframe(df, "GOLD")
    assert len(candles) == 2
    assert all(c.dataset_id == "pmex_ohlcv" for c in candles)
    assert candles[0].symbol_id == "GOLD"
    assert candles[0].close == 2355.0
    assert candles[1].close == 2358.0


# ---------------------------------------------------------------------------
# Edge Cases and Data Hygiene Tests
# ---------------------------------------------------------------------------


def test_empty_and_none_dataframe_handling() -> None:
    assert dataframe_to_candles(None, symbol_id="BTC/USDT") == ()
    assert dataframe_to_candles(pd.DataFrame(), symbol_id="BTC/USDT") == ()
    assert ConnectorCandleAdapter.from_binance_dataframe(None, "BTC/USDT") == ()


def test_missing_symbol_id_raises() -> None:
    df = pd.DataFrame({"timestamp": [datetime.now(UTC)], "close": [100.0]})
    with pytest.raises(CandleAdapterError, match="symbol_id must not be empty"):
        dataframe_to_candles(df, symbol_id="")

    with pytest.raises(CandleAdapterError, match="symbol_id must not be empty"):
        dataframe_to_candles(df, symbol_id="   ")


def test_negative_sequence_start_raises() -> None:
    df = pd.DataFrame({"timestamp": [datetime.now(UTC)], "close": [100.0]})
    with pytest.raises(CandleAdapterError, match="sequence_start must be >= 0"):
        dataframe_to_candles(df, symbol_id="TEST", sequence_start=-1)


def test_missing_required_columns_raises() -> None:
    # Missing timestamp
    df_no_ts = pd.DataFrame({"close": [100.0], "open": [99.0]})
    with pytest.raises(CandleAdapterError, match="missing required timestamp column"):
        dataframe_to_candles(df_no_ts, symbol_id="TEST")

    # Missing close
    df_no_close = pd.DataFrame({"timestamp": [datetime.now(UTC)], "open": [99.0]})
    with pytest.raises(CandleAdapterError, match="missing required close price column"):
        dataframe_to_candles(df_no_close, symbol_id="TEST")


def test_missing_optional_columns_and_bounds_correction() -> None:
    # Only timestamp and close provided
    df = pd.DataFrame({
        "timestamp": [datetime(2026, 1, 1, 10, 0, tzinfo=UTC)],
        "close": [105.0],
    })
    candles = dataframe_to_candles(df, symbol_id="TEST")
    assert len(candles) == 1
    candle = candles[0]
    assert candle.open == 105.0
    assert candle.high == 105.0
    assert candle.low == 105.0
    assert candle.close == 105.0
    assert candle.volume == 0.0


def test_anomalous_data_hygiene() -> None:
    # Test high < low correction, negative volume clipping, NaNs dropping
    df = pd.DataFrame({
        "timestamp": [
            datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
            None,  # Null timestamp dropped
            datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        ],
        "open": [100.0, 110.0, 120.0, 95.0],
        "high": [90.0, float("nan"), 125.0, 100.0],  # high is lower than open/close -> corrected
        "low": [115.0, 105.0, 115.0, 90.0],  # low is higher than high -> corrected
        "close": [105.0, 108.0, 122.0, float("nan")],  # row 3 has NaN close -> dropped
        "volume": [-50.0, 100.0, 30.0, 20.0],  # row 0 has negative volume -> clipped to 0.0
    })

    candles = dataframe_to_candles(df, symbol_id="TEST")
    assert len(candles) == 2

    # Row 0: high was 90, low was 115, open was 100, close was 105
    c0 = candles[0]
    assert c0.high == 115.0
    assert c0.low == 90.0
    assert c0.volume == 0.0

    # Row 1: high was NaN -> replaced by max(open, close)=110
    c1 = candles[1]
    assert c1.high == 110.0
    assert c1.low == 105.0
    assert c1.volume == 100.0


def test_sorting_and_deduplication() -> None:
    # Unordered timestamps with duplicates
    t1 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    df = pd.DataFrame({
        "timestamp": [t3, t1, t2, t2],  # Duplicate t2
        "close": [103.0, 101.0, 102.0, 102.5],  # Latter t2 should overwrite
    })

    candles = dataframe_to_candles(df, symbol_id="TEST")
    assert len(candles) == 3
    assert [c.timestamp for c in candles] == [t1, t2, t3]
    assert [c.sequence for c in candles] == [0, 1, 2]
    # The deduplication retained the latest value for t2 (102.5)
    assert candles[1].close == 102.5


# ---------------------------------------------------------------------------
# Look-Ahead Safety and Filtering Tests
# ---------------------------------------------------------------------------


def test_filter_candles_window_and_lookahead_safety() -> None:
    times = [
        datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 13, 0, tzinfo=UTC),
    ]
    candles = tuple(
        Candle(
            record_id=f"c:{i}",
            dataset_id="test",
            symbol_id="TEST",
            timestamp=t,
            close=100.0 + i,
            sequence=i,
        )
        for i, t in enumerate(times)
    )

    # Filter with start_time and end_time
    w1 = filter_candles_window(
        candles,
        start_time=datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
        end_time=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
    )
    assert len(w1) == 2
    assert [c.sequence for c in w1] == [1, 2]

    # Look-ahead safety cutoff via as_of
    w2 = filter_candles_window(
        candles,
        as_of=datetime(2026, 1, 1, 11, 30, tzinfo=UTC),
    )
    assert len(w2) == 2
    assert [c.sequence for c in w2] == [0, 1]

    # Cutoff takes min of end_time and as_of
    w3 = filter_candles_window(
        candles,
        end_time=datetime(2026, 1, 1, 13, 0, tzinfo=UTC),
        as_of=datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
    )
    assert len(w3) == 2
    assert [c.sequence for c in w3] == [0, 1]


# ---------------------------------------------------------------------------
# ConnectorCandleAdapter Class and CandleProvider Contract Tests
# ---------------------------------------------------------------------------


def test_connector_candle_adapter_satisfies_candle_provider() -> None:
    adapter = ConnectorCandleAdapter()

    # Empty registration check
    with pytest.raises(CandleAdapterError, match="No candle fetcher registered for market 'binance'"):
        adapter("BTC/USDT", "binance", datetime.now(UTC), datetime.now(UTC))

    with pytest.raises(CandleAdapterError, match="market_id cannot be empty"):
        adapter.register_fetcher("", lambda *a, **k: pd.DataFrame())

    # Register mock fetcher for binance
    def fake_binance_fetcher(symbol: str, **kwargs: object) -> pd.DataFrame:
        assert symbol == "BTC/USDT"
        return pd.DataFrame({
            "timestamp": [
                datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
                datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
                datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
            ],
            "open": [100.0, 101.0, 102.0],
            "high": [102.0, 103.0, 104.0],
            "low": [99.0, 100.0, 101.0],
            "close": [101.0, 102.0, 103.0],
            "volume": [10.0, 20.0, 15.0],
        })

    adapter.register_fetcher("binance", fake_binance_fetcher)
    assert adapter.has_fetcher("binance") is True
    assert adapter.has_fetcher("BINANCE") is True
    assert adapter.has_fetcher("psx") is False

    # Call as CandleProvider: (symbol_id, market_id, start_time, end_time)
    start = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    end = datetime(2026, 1, 1, 11, 30, tzinfo=UTC)
    candles = adapter("BTC/USDT", "binance", start, end)

    assert len(candles) == 2  # The 12:00 candle is after end_time (look-ahead blocked)
    assert candles[0].timestamp == datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    assert candles[1].timestamp == datetime(2026, 1, 1, 11, 0, tzinfo=UTC)


def test_connector_candle_adapter_with_initial_mapping() -> None:
    psx_fetcher = MagicMock(
        return_value=pd.DataFrame({
            "timestamp": [datetime(2026, 1, 1, 9, 30, tzinfo=UTC)],
            "close": [250.0],
        })
    )
    adapter = ConnectorCandleAdapter(fetchers={"psx": psx_fetcher}, default_dataset_id="psx_custom")
    candles = adapter.fetch_candles("ENGRO", "PSX")

    assert len(candles) == 1
    assert candles[0].symbol_id == "ENGRO"
    assert candles[0].dataset_id == "psx_custom"
    psx_fetcher.assert_called_once()


# ---------------------------------------------------------------------------
# Integration with PredictionEvaluationRunner
# ---------------------------------------------------------------------------


def test_runner_evaluates_predictions_using_connector_candle_adapter(tmp_path) -> None:
    # 1. Setup persistent file store and service
    store = FilePredictionValidationStore(base_dir=tmp_path / "val_storage")
    service = PredictionValidationService(store=store)

    # 2. Setup mock fetcher in candle adapter
    t_pred = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    t_due = datetime(2026, 1, 1, 13, 0, tzinfo=UTC)
    t_future = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)

    def fetch_market_df(symbol: str, **kwargs: object) -> pd.DataFrame:
        return pd.DataFrame({
            "timestamp": [t_pred, t_due, t_future],
            "open": [100.0, 105.0, 110.0],
            "high": [106.0, 108.0, 112.0],
            "low": [99.0, 104.0, 108.0],
            "close": [105.0, 107.0, 111.0],  # Price reached 107 at due time
            "volume": [100.0, 150.0, 200.0],
        })

    adapter = ConnectorCandleAdapter(fetchers={"binance": fetch_market_df})

    # 3. Create PredictionRecord
    pred = PredictionRecord(
        prediction_id="pred-e2e-001",
        signal_id="sig-001",
        symbol_id="BTC/USDT",
        market_id="binance",
        timeframe="1h",
        predicted_at=t_pred,
        prediction_horizon_bars=1,
        validation_due_at=t_due,
        predicted_direction=SignalDirection.BUY,
        predicted_target=106.0,
        expected_move_pct=6.0,
        confidence=0.8,
        model_reference="trend_v1",
        reference_price=100.0,
    )
    store.record_prediction(pred)

    # 4. Instantiate runner with adapter satisfying CandleProvider
    runner = PredictionEvaluationRunner(
        validation_service=service,
        candle_provider=adapter,
    )

    # Verify due check before due time
    due_early = runner.get_due_predictions(as_of=datetime(2026, 1, 1, 12, 30, tzinfo=UTC))
    assert len(due_early) == 0

    # Evaluate at due time (as_of = t_due)
    outcomes = runner.evaluate_due_predictions(as_of=t_due)
    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.prediction_id == "pred-e2e-001"
    # Target 106.0 was hit by high 108.0 / close 107.0 -> VALIDATED
    assert outcome.is_directionally_correct is True
    assert outcome.actual_price == 107.0

    # Check persistence: outcome was saved in store
    saved_outcome = store.get_outcome("pred-e2e-001")
    assert saved_outcome is not None
    assert saved_outcome.is_directionally_correct is True


# ---------------------------------------------------------------------------
# Additional Deep Coverage & Robustness Tests
# ---------------------------------------------------------------------------


def test_multi_index_columns_dataframe() -> None:
    cols = pd.MultiIndex.from_tuples([
        ("timestamp", "base"),
        ("open", "base"),
        ("high", "base"),
        ("low", "base"),
        ("close", "base"),
        ("volume", "base"),
    ])
    df = pd.DataFrame(
        [[datetime(2026, 1, 1, 12, 0, tzinfo=UTC), 10.0, 12.0, 9.0, 11.0, 50.0]],
        columns=cols,
    )
    candles = dataframe_to_candles(df, symbol_id="MULTI")
    assert len(candles) == 1
    assert candles[0].close == 11.0


def test_all_rows_filtered_out_returns_empty() -> None:
    df = pd.DataFrame({
        "timestamp": [None, pd.NaT, "invalid-timestamp"],
        "close": [100.0, 101.0, 102.0],
    })
    candles = dataframe_to_candles(df, symbol_id="INVALID")
    assert candles == ()


def test_unparseable_close_and_open_fallback() -> None:
    df = pd.DataFrame({
        "timestamp": [
            datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
        ],
        "close": ["invalid_str", 100.0],  # First row has unparseable close
        "open": ["not_a_number", 99.0],  # Second row has unparseable open -> falls back to close
        "high": ["bad_high", 105.0],
        "low": ["bad_low", 95.0],
        "volume": ["bad_vol", 50.0],
    })
    candles = dataframe_to_candles(df, symbol_id="FALLBACK")
    assert len(candles) == 1
    c = candles[0]
    assert c.timestamp == datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
    assert c.close == 100.0
    assert c.open == 99.0


def test_invoke_fetcher_with_exchange_and_client_arguments() -> None:
    def fake_ccxt_fetcher(exchange, symbol, timeframe="1h", limit=100) -> pd.DataFrame:
        assert exchange == "mock_exchange_inst"
        assert symbol == "ETH/USDT"
        assert timeframe == "1h"
        return pd.DataFrame({
            "timestamp": [datetime(2026, 1, 1, 12, 0, tzinfo=UTC)],
            "close": [3000.0],
        })

    def fake_client_fetcher(client, symbol, start=None, end=None) -> pd.DataFrame:
        assert client == "mock_client"
        assert symbol == "SOL/USDT"
        return pd.DataFrame({
            "timestamp": [datetime(2026, 1, 1, 12, 0, tzinfo=UTC)],
            "close": [150.0],
        })

    adapter = ConnectorCandleAdapter()
    adapter.register_fetcher("binance_exchange", fake_ccxt_fetcher)
    adapter.register_fetcher("binance_client", fake_client_fetcher)

    c1 = adapter.fetch_candles(
        "ETH/USDT",
        "binance_exchange",
        exchange="mock_exchange_inst",
    )
    assert len(c1) == 1
    assert c1[0].close == 3000.0

    c2 = adapter.fetch_candles(
        "SOL/USDT",
        "binance_client",
        client="mock_client",
        start=datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
        end=datetime(2026, 1, 1, 14, 0, tzinfo=UTC),
    )
    assert len(c2) == 1
    assert c2[0].close == 150.0


def test_invoke_fetcher_with_start_time_and_end_time_signatures() -> None:
    def fake_start_end_fetcher(symbol: str, start_time=None, end_time=None) -> pd.DataFrame:
        return pd.DataFrame({
            "timestamp": [start_time or datetime(2026, 1, 1, 12, 0, tzinfo=UTC)],
            "close": [50.0],
        })

    adapter = ConnectorCandleAdapter(fetchers={"start_end": fake_start_end_fetcher})
    st = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    et = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
    candles = adapter.fetch_candles("TEST", "start_end", start_time=st, end_time=et)
    assert len(candles) == 1
    assert candles[0].timestamp == st

