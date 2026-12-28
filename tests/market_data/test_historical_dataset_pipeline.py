"""Unit tests for HistoricalDatasetPipeline and candle dataset integrity."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path  # noqa: TC003

import pandas as pd  # type: ignore[import-untyped]
import pytest

from market_data import (
    Candle,
    CandleValidationError,
    HistoricalDatasetPipeline,
    IncompleteDatasetError,
    parse_timeframe_delta,
)


def _make_candle(
    symbol: str,
    ts: datetime,
    *,
    open_p: float = 100.0,
    high_p: float | None = None,
    low_p: float | None = None,
    close_p: float = 102.0,
    volume: float = 500.0,
    seq: int = 0,
) -> Candle:
    if high_p is None:
        high_p = max(open_p, close_p) + 5.0
    if low_p is None:
        low_p = min(open_p, close_p) - 5.0

    return Candle(
        record_id=f"test:{symbol}:{ts.isoformat()}:{seq}",
        dataset_id=f"test_{symbol}",
        symbol_id=symbol,
        timestamp=ts,
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        volume=volume,
        sequence=seq,
    )


def test_parse_timeframe_delta() -> None:
    """Verify standard timeframe parsing and invalid timeframe rejection."""
    assert parse_timeframe_delta("1m") == timedelta(minutes=1)
    assert parse_timeframe_delta("15m") == timedelta(minutes=15)
    assert parse_timeframe_delta("1h") == timedelta(hours=1)
    assert parse_timeframe_delta("1d") == timedelta(days=1)
    assert parse_timeframe_delta("1w") == timedelta(weeks=1)

    with pytest.raises(CandleValidationError) as exc:
        parse_timeframe_delta("invalid_tf")
    assert "Unsupported timeframe" in str(exc.value)


def test_candle_bounds_validation_and_positive_prices() -> None:
    """Verify strict validation of positive prices, volume, and OHLC consistency."""
    pipeline = HistoricalDatasetPipeline()
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    # 1. Valid candle passes
    valid_c = _make_candle("BTC", base_ts, open_p=100.0, high_p=105.0, low_p=95.0, close_p=102.0)
    assert pipeline.validate_candle_bounds(valid_c, strict=True) == []

    # 2. Non-positive price
    zero_close = _make_candle("BTC", base_ts, close_p=0.0)
    with pytest.raises(CandleValidationError) as exc_zero:
        pipeline.validate_candle_bounds(zero_close, strict=True)
    assert "close must be positive" in str(exc_zero.value)

    negative_low = _make_candle("BTC", base_ts, low_p=-10.0)
    with pytest.raises(CandleValidationError) as exc_neg:
        pipeline.validate_candle_bounds(negative_low, strict=True)
    assert "low must be positive" in str(exc_neg.value)

    # 3. Negative volume
    neg_vol = _make_candle("BTC", base_ts, volume=0.0)
    object.__setattr__(neg_vol, "volume", -5.0)
    with pytest.raises(CandleValidationError) as exc_vol:
        pipeline.validate_candle_bounds(neg_vol, strict=True)
    assert "volume must be non-negative" in str(exc_vol.value)

    # 4. OHLC Inconsistencies
    high_less_than_low = _make_candle("BTC", base_ts, high_p=90.0, low_p=95.0)
    with pytest.raises(CandleValidationError) as exc_hl:
        pipeline.validate_candle_bounds(high_less_than_low, strict=True)
    assert "high (90.0) < low (95.0)" in str(exc_hl.value)

    low_greater_than_close = _make_candle("BTC", base_ts, low_p=105.0, close_p=100.0)
    with pytest.raises(CandleValidationError) as exc_lc:
        pipeline.validate_candle_bounds(low_greater_than_close, strict=True)
    assert "low (105.0) > close (100.0)" in str(exc_lc.value)


def test_duplicate_and_out_of_order_timestamps() -> None:
    """Verify out-of-order candles are sorted and duplicate timestamps raise."""
    pipeline = HistoricalDatasetPipeline()
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t0 = base_ts
    t1 = base_ts + timedelta(hours=1)
    t2 = base_ts + timedelta(hours=2)

    # 1. Shuffled input gets sorted chronologically
    c0 = _make_candle("BTC", t0, seq=0)
    c1 = _make_candle("BTC", t1, seq=1)
    c2 = _make_candle("BTC", t2, seq=2)

    res = pipeline.ingest([c2, c0, c1], symbol_id="BTC/USDT", market_id="crypto")
    assert len(res.candles) == 3
    assert [c.timestamp for c in res.candles] == [t0, t1, t2]

    # 2. Duplicate timestamp raises CandleValidationError
    dup_c = _make_candle("BTC", t1, seq=99)
    with pytest.raises(CandleValidationError) as exc_dup:
        pipeline.ingest([c0, c1, dup_c], symbol_id="BTC/USDT", market_id="crypto")
    assert "Duplicate timestamp" in str(exc_dup.value)


def test_gap_detection_crypto_continuous() -> None:
    """Verify unobserved missing intervals in 24/7 crypto series are detected as gaps."""
    pipeline = HistoricalDatasetPipeline()
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    # Create sequence with a 3-hour gap between hour 2 and hour 6
    # Hours: 0, 1, 2, 6, 7 (missing hours 3, 4, 5 -> 3 missing bars)
    hours = [0, 1, 2, 6, 7]
    candles = [
        _make_candle("BTC", base_ts + timedelta(hours=h), seq=idx) for idx, h in enumerate(hours)
    ]

    res = pipeline.ingest(
        candles,
        symbol_id="BTC/USDT",
        market_id="crypto",
        timeframe="1h",
        enforce_completeness=False,
    )

    manifest = res.manifest
    assert manifest.is_complete is False
    assert len(manifest.gaps) == 1

    gap = manifest.gaps[0]
    assert gap.missing_bars == 3
    assert gap.start_time == base_ts + timedelta(hours=3)
    assert gap.end_time == base_ts + timedelta(hours=5)
    assert manifest.record_count == 5
    assert manifest.expected_record_count == 8  # 5 actual + 3 missing
    assert manifest.completeness_ratio == 5 / 8


def test_gap_detection_psx_ignores_overnight_and_weekends() -> None:
    """PSX session gap detection ignores normal overnight (15:30-09:30) and weekend closures."""
    pipeline = HistoricalDatasetPipeline()

    # 2026-01-05 (Monday) 15:30 PKT == 10:30 UTC
    # 2026-01-06 (Tuesday) 09:30 PKT == 04:30 UTC
    monday_close_utc = datetime(2026, 1, 5, 10, 30, tzinfo=UTC)
    tuesday_open_utc = datetime(2026, 1, 6, 4, 30, tzinfo=UTC)

    c_mon = _make_candle("OGDC", monday_close_utc, seq=0)
    c_tue = _make_candle("OGDC", tuesday_open_utc, seq=1)

    gaps = pipeline.detect_candle_gaps([c_mon, c_tue], timeframe="1h", market_id="psx")
    # Overnight gap should NOT be flagged as a data error for PSX
    assert len(gaps) == 0

    # Friday close to Monday open
    # 2026-01-09 (Friday) 15:30 PKT == 10:30 UTC
    # 2026-01-12 (Monday) 09:30 PKT == 04:30 UTC
    fri_close_utc = datetime(2026, 1, 9, 10, 30, tzinfo=UTC)
    mon_open_utc = datetime(2026, 1, 12, 4, 30, tzinfo=UTC)
    c_fri = _make_candle("OGDC", fri_close_utc, seq=2)
    c_mon_next = _make_candle("OGDC", mon_open_utc, seq=3)

    gaps_weekend = pipeline.detect_candle_gaps([c_fri, c_mon_next], timeframe="1h", market_id="psx")
    assert len(gaps_weekend) == 0


def test_incomplete_dataset_enforcement_raises() -> None:
    """When enforce_completeness=True, any missing bars raise IncompleteDatasetError."""
    pipeline = HistoricalDatasetPipeline()
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    # Missing hour 2
    candles = [
        _make_candle("ETH", base_ts, seq=0),
        _make_candle("ETH", base_ts + timedelta(hours=1), seq=1),
        _make_candle("ETH", base_ts + timedelta(hours=3), seq=2),
    ]

    with pytest.raises(IncompleteDatasetError) as exc:
        pipeline.ingest(
            candles,
            symbol_id="ETH/USDT",
            market_id="crypto",
            timeframe="1h",
            enforce_completeness=True,
            min_completeness_ratio=1.0,
        )
    assert "failed completeness check" in str(exc.value)


def test_reproducible_ingestion_and_deterministic_checksum() -> None:
    """Repeated ingestion of identical data produces identical checksums and manifests."""
    pipeline = HistoricalDatasetPipeline()
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    candles = [
        _make_candle("BTC", base_ts + timedelta(hours=i), close_p=100.0 + i, seq=i)
        for i in range(10)
    ]

    res1 = pipeline.ingest(candles, symbol_id="BTC/USDT", market_id="crypto")
    res2 = pipeline.ingest(candles, symbol_id="BTC/USDT", market_id="crypto")

    assert res1.manifest.checksum == res2.manifest.checksum
    assert res1.manifest.record_count == 10
    assert res1.manifest.is_complete is True


def test_save_and_load_round_trip_with_checksum_verification(tmp_path: Path) -> None:
    """Verify saving to directory and loading back validates checksum integrity."""
    pipeline = HistoricalDatasetPipeline()
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    candles = [
        _make_candle("BTC", base_ts + timedelta(hours=i), close_p=100.0 + i, seq=i)
        for i in range(5)
    ]
    res = pipeline.ingest(candles, symbol_id="BTC/USDT", market_id="crypto")

    target_dir = tmp_path / "btc_1h"
    pipeline.save_to_directory(res, target_dir)

    # Verify files created
    assert (target_dir / "manifest.json").exists()
    assert (target_dir / "candles.jsonl").exists()

    # Load back
    loaded = pipeline.load_from_directory(target_dir, verify_checksum=True)
    assert len(loaded.candles) == 5
    assert loaded.manifest.checksum == res.manifest.checksum
    assert loaded.manifest.symbol_id == "BTC/USDT"

    # Tamper with candle file and verify load fails checksum
    candles_file = target_dir / "candles.jsonl"
    with candles_file.open("a", encoding="utf-8") as f:
        tampered_candle = _make_candle("BTC", base_ts + timedelta(hours=99), close_p=999.0)
        f.write(tampered_candle.model_dump_json() + "\n")

    with pytest.raises(CandleValidationError) as exc_tamper:
        pipeline.load_from_directory(target_dir, verify_checksum=True)
    assert "Checksum mismatch" in str(exc_tamper.value)


def test_dataframe_ingestion_compatibility() -> None:
    """Verify ingestion from pandas DataFrame conforms to canonical Candle outputs."""
    pipeline = HistoricalDatasetPipeline()
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    df = pd.DataFrame(
        {
            "timestamp": [base_ts + timedelta(hours=i) for i in range(4)],
            "open": [100.0, 101.0, 102.0, 103.0],
            "high": [105.0, 106.0, 107.0, 108.0],
            "low": [98.0, 99.0, 100.0, 101.0],
            "close": [102.0, 103.0, 104.0, 105.0],
            "volume": [1000.0, 1200.0, 1100.0, 1300.0],
        }
    )

    res = pipeline.ingest(df, symbol_id="BTC/USDT", market_id="crypto", timeframe="1h")
    assert len(res.candles) == 4
    assert res.manifest.record_count == 4
    assert res.manifest.is_complete is True
    assert res.candles[0].open == 100.0
    assert res.candles[-1].close == 105.0
