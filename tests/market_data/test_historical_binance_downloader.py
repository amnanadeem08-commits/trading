"""Unit tests for HistoricalBinanceDownloader and live research data verification."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from market_data import (
    CandleValidationError,
    HistoricalBinanceDownloader,
    HistoricalDatasetPipeline,
    IncompleteDatasetError,
)


class MockExchange:
    """Mock exchange returning simulated paginated OHLCV batches."""

    def __init__(self, total_bars: int = 2500, start_ts: int = 1767225600000) -> None:
        self.total_bars = total_bars
        self.start_ts = start_ts
        self.interval_ms = 3600000  # 1h

        # Generate full candle stream
        self._all_candles: list[list[float]] = []
        for i in range(total_bars):
            ts = start_ts + i * self.interval_ms
            c = [float(ts), 100.0 + i, 105.0 + i, 95.0 + i, 102.0 + i, 500.0]
            self._all_candles.append(c)

    def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1h",
        since: int | None = None,
        limit: int = 1000,
    ) -> list[list[float]]:
        if since is None:
            since = self.start_ts
        filtered = [c for c in self._all_candles if c[0] >= since]
        return filtered[:limit]


def test_downloader_pagination_and_deduplication() -> None:
    """Downloader paginates properly and stops at end_time."""
    total_bars = 2500
    base_ts_ms = 1767225600000
    start_dt = datetime.fromtimestamp(base_ts_ms / 1000, tz=UTC)
    end_dt = start_dt + timedelta(hours=total_bars - 1)

    mock_ex = MockExchange(total_bars=total_bars, start_ts=base_ts_ms)
    downloader = HistoricalBinanceDownloader(exchange=mock_ex, request_limit=1000)

    candles, raw_payload = downloader.fetch_candles_range(
        "BTC/USDT",
        timeframe="1h",
        start_time=start_dt,
        end_time=end_dt,
    )

    assert len(candles) == total_bars
    assert candles[0].timestamp == start_dt
    assert candles[-1].timestamp == end_dt
    assert raw_payload["record_count"] == total_bars
    assert raw_payload["symbol"] == "BTC/USDT"


def test_downloader_invalid_time_range_raises() -> None:
    """start_time >= end_time raises CandleValidationError."""
    downloader = HistoricalBinanceDownloader(exchange=MagicMock())
    now = datetime.now(UTC)

    with pytest.raises(CandleValidationError) as exc:
        downloader.fetch_candles_range(
            "BTC/USDT",
            start_time=now,
            end_time=now - timedelta(hours=1),
        )
    assert "must be before end_time" in str(exc.value)


def test_downloader_coverage_failure_raises() -> None:
    """IncompleteDatasetError is raised if series fails to cover start or end."""
    # Mock returning only 500 bars when 1000 requested
    mock_ex = MockExchange(total_bars=500, start_ts=1767225600000)
    downloader = HistoricalBinanceDownloader(exchange=mock_ex, request_limit=1000)

    start_dt = datetime.fromtimestamp(1767225600000 / 1000, tz=UTC)
    end_dt = start_dt + timedelta(hours=999)  # requests 1000 bars

    with pytest.raises(IncompleteDatasetError) as exc:
        downloader.fetch_candles_range(
            "BTC/USDT",
            start_time=start_dt,
            end_time=end_dt,
        )
    assert "do not cover requested end" in str(exc.value)


def test_downloader_raw_payload_persistence(tmp_path: Path) -> None:
    """Raw payload is atomically saved as JSON to disk."""
    downloader = HistoricalBinanceDownloader()
    payload = {"test": 123, "symbol": "BTC/USDT"}
    target = tmp_path / "raw.json"

    saved = downloader.save_raw_payload(payload, target)
    assert saved.exists()
    assert json.loads(saved.read_text(encoding="utf-8")) == payload


def test_actual_acquired_datasets_integrity() -> None:
    """Verify that the actual acquired research datasets on disk pass integrity checks."""
    pipeline = HistoricalDatasetPipeline()
    research_dir = Path("data/research/crypto")

    btc_dir = research_dir / "BTC_USDT_1h"
    eth_dir = research_dir / "ETH_USDT_1h"

    if not btc_dir.exists() or not eth_dir.exists():
        pytest.skip("Research data not yet acquired on disk")

    # Load BTC/USDT
    btc_result = pipeline.load_from_directory(btc_dir, verify_checksum=True)
    assert btc_result.manifest.symbol_id == "BTC/USDT"
    assert btc_result.manifest.record_count == 2160
    assert btc_result.manifest.completeness_ratio == 1.0
    assert btc_result.manifest.is_complete is True
    assert len(btc_result.manifest.gaps) == 0

    # Load ETH/USDT
    eth_result = pipeline.load_from_directory(eth_dir, verify_checksum=True)
    assert eth_result.manifest.symbol_id == "ETH/USDT"
    assert eth_result.manifest.record_count == 2160
    assert eth_result.manifest.completeness_ratio == 1.0
    assert eth_result.manifest.is_complete is True
    assert len(eth_result.manifest.gaps) == 0


def test_checksum_mismatch_detection_on_tampered_dataset(tmp_path: Path) -> None:
    """Altering a candle record causes load_from_directory to raise CandleValidationError."""
    pipeline = HistoricalDatasetPipeline()
    btc_dir = Path("data/research/crypto/BTC_USDT_1h")
    if not btc_dir.exists():
        pytest.skip("BTC_USDT_1h not present on disk")

    # Copy files to tmp_path
    import shutil

    tamper_dir = tmp_path / "tampered"
    shutil.copytree(btc_dir, tamper_dir)

    # Tamper with candles.jsonl
    candles_file = tamper_dir / "candles.jsonl"
    lines = candles_file.read_text(encoding="utf-8").splitlines()
    first_c = json.loads(lines[0])
    first_c["close"] = first_c["close"] + 999.0  # tamper price
    lines[0] = json.dumps(first_c)
    candles_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Attempt to load with verify_checksum=True
    with pytest.raises(CandleValidationError) as exc:
        pipeline.load_from_directory(tamper_dir, verify_checksum=True)
    assert "Checksum mismatch" in str(exc.value)


def test_real_crypto_dataset_walk_forward_integration() -> None:
    """Acquired real BTC and ETH datasets feed into ML builder and multi-symbol splitter."""
    pipeline = HistoricalDatasetPipeline()
    research_dir = Path("data/research/crypto")
    btc_dir = research_dir / "BTC_USDT_1h"
    eth_dir = research_dir / "ETH_USDT_1h"

    if not btc_dir.exists() or not eth_dir.exists():
        pytest.skip("Research data not present on disk")

    btc_result = pipeline.load_from_directory(btc_dir, verify_checksum=True)
    eth_result = pipeline.load_from_directory(eth_dir, verify_checksum=True)

    from ml import (
        LeakageSafeMLDatasetBuilder,
        MultiSymbolAligner,
        MultiSymbolWalkForwardSplitter,
        WalkForwardConfig,
    )

    builder = LeakageSafeMLDatasetBuilder(lookback_bars=5, horizon_bars=1, market_id="crypto")
    btc_splits = builder.build_dataset(
        btc_result.candles,
        symbol_id="BTC/USDT",
        holdout_count=100,
    )
    eth_splits = builder.build_dataset(
        eth_result.candles,
        symbol_id="ETH/USDT",
        holdout_count=100,
    )

    assert len(btc_splits.cv_samples) == 2160 - 5 - 1 - 100
    assert len(eth_splits.cv_samples) == 2160 - 5 - 1 - 100
    assert len(btc_splits.holdout_samples) == 100
    assert len(eth_splits.holdout_samples) == 100

    # Multi-Symbol Alignment
    aligner = MultiSymbolAligner()
    panel = aligner.align(list(btc_splits.cv_samples) + list(eth_splits.cv_samples))
    assert len(panel.symbols) == 2

    # Walk-forward cross validation splitting
    wf_config = WalkForwardConfig(
        min_train_size=400,
        val_size=100,
        step_size=100,
        label_horizon=timedelta(hours=1),
    )
    splitter = MultiSymbolWalkForwardSplitter(wf_config)
    split_res = splitter.split(panel.samples)

    assert len(split_res.folds) >= 10
    # Every fold contains both BTC and ETH
    for fold in split_res.folds:
        assert "BTC/USDT" in fold.train_indices_by_symbol
        assert "ETH/USDT" in fold.train_indices_by_symbol
        assert "BTC/USDT" in fold.val_indices_by_symbol
        assert "ETH/USDT" in fold.val_indices_by_symbol
        assert fold.val_size == 200  # 100 per symbol
