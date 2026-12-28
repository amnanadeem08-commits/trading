"""Unit tests for HistoricalCSVImporter."""

from __future__ import annotations

import io

import pytest

from market_data import (
    CandleValidationError,
    HistoricalCSVImporter,
)


def test_import_standard_ohlcv_csv_with_header() -> None:
    """Standard CSV with ISO timestamps parses into canonical Candle objects."""
    csv_data = """timestamp,open,high,low,close,volume
2026-01-01T00:00:00Z,100.0,105.0,95.0,102.0,500.0
2026-01-01T01:00:00Z,102.0,108.0,101.0,106.0,600.0
2026-01-01T02:00:00Z,106.0,107.0,99.0,100.0,450.0
"""
    importer = HistoricalCSVImporter()
    candles = importer.import_from_csv(
        io.StringIO(csv_data),
        symbol_id="BTC/USDT",
        market_id="crypto",
        timeframe="1h",
    )
    assert len(candles) == 3
    assert candles[0].open == 100.0
    assert candles[0].close == 102.0
    assert candles[0].symbol_id == "BTC/USDT"
    assert candles[1].timestamp.isoformat() == "2026-01-01T01:00:00+00:00"


def test_import_binance_vision_format_with_epoch_ms() -> None:
    """Binance Vision format with millisecond epochs and 12 columns parses correctly."""
    headers = (
        "open_time,open,high,low,close,volume,"
        "close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore"
    )
    csv_data = f"""{headers}
1767225600000,200.0,205.0,195.0,202.0,1500.0,1767229199999,303000.0,120,700.0,141400.0,0
1767229200000,202.0,210.0,201.0,208.0,1800.0,1767232799999,374400.0,150,900.0,187200.0,0
"""
    importer = HistoricalCSVImporter()
    candles = importer.import_from_csv(
        io.StringIO(csv_data),
        symbol_id="ETH/USDT",
        market_id="crypto",
        timeframe="1h",
    )
    assert len(candles) == 2
    assert candles[0].open == 200.0
    assert candles[0].volume == 1500.0
    assert candles[1].close == 208.0


def test_import_headerless_binance_format() -> None:
    """Headerless Binance CSV format with at least 6 columns parses cleanly."""
    csv_data = """1767225600000,50.0,55.0,48.0,52.0,1000.0,1767229199999,0,0,0,0,0
1767229200000,52.0,54.0,50.0,53.0,1100.0,1767232799999,0,0,0,0,0
"""
    importer = HistoricalCSVImporter()
    candles = importer.import_from_csv(
        io.StringIO(csv_data),
        symbol_id="SOL/USDT",
        market_id="crypto",
        timeframe="1h",
        has_header=False,
    )
    assert len(candles) == 2
    assert candles[0].open == 50.0
    assert candles[1].close == 53.0


def test_import_empty_or_whitespace_csv_raises() -> None:
    """Empty CSV raises CandleValidationError."""
    importer = HistoricalCSVImporter()
    with pytest.raises(CandleValidationError) as exc:
        importer.import_from_csv(io.StringIO("   \n\n  "), symbol_id="BTC/USDT")
    assert "CSV source is empty" in str(exc.value)


def test_import_missing_required_columns_raises() -> None:
    """CSV missing required OHLC columns raises CandleValidationError."""
    csv_data = """timestamp,open,close
2026-01-01T00:00:00Z,100.0,102.0
"""
    importer = HistoricalCSVImporter()
    with pytest.raises(CandleValidationError) as exc:
        importer.import_from_csv(io.StringIO(csv_data), symbol_id="BTC/USDT")
    assert "CSV missing required OHLCV columns" in str(exc.value)


def test_import_malformed_short_rows_raises() -> None:
    """Rows with missing column values raise CandleValidationError."""
    csv_data = """timestamp,open,high,low,close,volume
2026-01-01T00:00:00Z,100.0,105.0,95.0,102.0,500.0
2026-01-01T01:00:00Z,102.0,108.0
"""
    importer = HistoricalCSVImporter()
    with pytest.raises(CandleValidationError) as exc:
        importer.import_from_csv(io.StringIO(csv_data), symbol_id="BTC/USDT")
    assert "Malformed row at line 3" in str(exc.value)


def test_import_non_numeric_values_raises() -> None:
    """Non-numeric values raise CandleValidationError."""
    csv_data = """timestamp,open,high,low,close,volume
2026-01-01T00:00:00Z,100.0,invalid_high,95.0,102.0,500.0
"""
    importer = HistoricalCSVImporter()
    with pytest.raises(CandleValidationError) as exc:
        importer.import_from_csv(io.StringIO(csv_data), symbol_id="BTC/USDT")
    assert "Non-numeric price or volume" in str(exc.value)


def test_import_non_positive_prices_and_negative_volume_raises() -> None:
    """Non-positive prices or negative volume raise CandleValidationError."""
    csv_data = """timestamp,open,high,low,close,volume
2026-01-01T00:00:00Z,0.0,105.0,95.0,102.0,500.0
"""
    importer = HistoricalCSVImporter()
    with pytest.raises(CandleValidationError) as exc:
        importer.import_from_csv(io.StringIO(csv_data), symbol_id="BTC/USDT")
    assert "Non-positive price" in str(exc.value)

    csv_neg_vol = """timestamp,open,high,low,close,volume
2026-01-01T00:00:00Z,100.0,105.0,95.0,102.0,-10.0
"""
    with pytest.raises(CandleValidationError) as exc_v:
        importer.import_from_csv(io.StringIO(csv_neg_vol), symbol_id="BTC/USDT")
    assert "Negative volume" in str(exc_v.value)


def test_import_ohlc_inconsistencies_raises() -> None:
    """Inconsistent high < low or high < open raises CandleValidationError."""
    csv_data = """timestamp,open,high,low,close,volume
2026-01-01T00:00:00Z,100.0,90.0,95.0,102.0,500.0
"""
    importer = HistoricalCSVImporter()
    with pytest.raises(CandleValidationError) as exc:
        importer.import_from_csv(io.StringIO(csv_data), symbol_id="BTC/USDT")
    assert "Inconsistent high price" in str(exc.value)


def test_import_duplicate_timestamps_raises() -> None:
    """Duplicate timestamps within CSV raise CandleValidationError."""
    csv_data = """timestamp,open,high,low,close,volume
2026-01-01T00:00:00Z,100.0,105.0,95.0,102.0,500.0
2026-01-01T00:00:00Z,101.0,106.0,96.0,103.0,550.0
"""
    importer = HistoricalCSVImporter()
    with pytest.raises(CandleValidationError) as exc:
        importer.import_from_csv(io.StringIO(csv_data), symbol_id="BTC/USDT")
    assert "Duplicate timestamp" in str(exc.value)
