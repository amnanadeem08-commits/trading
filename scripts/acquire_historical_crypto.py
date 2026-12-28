"""Acquire, validate, fingerprint, and import genuine Crypto Spot OHLCV data for research."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
import sys

from market_data.adapters.historical_binance_downloader import HistoricalBinanceDownloader
from market_data.adapters.historical_dataset_pipeline import HistoricalDatasetPipeline


def run_acquisition(days: int = 90) -> bool:
    """Acquire 90 complete days of 1h BTC/USDT and ETH/USDT candles from Binance."""
    base_dir = Path("data/research")
    raw_dir = base_dir / "raw"
    crypto_dir = base_dir / "crypto"

    symbols = ["BTC/USDT", "ETH/USDT"]
    downloader = HistoricalBinanceDownloader(request_limit=1000)
    pipeline = HistoricalDatasetPipeline(default_market_id="crypto")

    print(f"=== Historical Crypto Spot Acquisition (Days={days}, Timeframe=1h) ===")
    print(f"Executed at: {datetime.now(UTC).isoformat()}\n")

    for symbol in symbols:
        safe_sym = symbol.replace("/", "_")
        print(f"--- Processing {symbol} ---")

        # 1. Fetch genuine public market data
        try:
            candles, raw_payload = downloader.fetch_candles_range(
                symbol,
                timeframe="1h",
                days=days,
            )
            print(f"Fetched {len(candles)} candles.")
            print(f"  Range: {raw_payload['actual_start']} to {raw_payload['actual_end']}")
        except Exception as exc:
            print(f"FAILED to fetch {symbol}: {exc}")
            return False

        # 2. Save raw immutable download payload
        raw_file = raw_dir / f"binance_{safe_sym}_1h_raw.json"
        downloader.save_raw_payload(raw_payload, raw_file)
        print(f"Saved raw payload: {raw_file}")

        # 3. Ingest and validate through HistoricalDatasetPipeline
        try:
            ingestion_result = pipeline.ingest(
                candles,
                symbol_id=symbol,
                market_id="crypto",
                timeframe="1h",
                source_provider="binance_public_spot",
                strict_validation=True,
                enforce_completeness=True,
                min_completeness_ratio=0.99,
                metadata={
                    "download_time_utc": raw_payload["download_timestamp_utc"],
                    "requested_days": str(days),
                },
            )
        except Exception as exc:
            print(f"FAILED validation for {symbol}: {exc}")
            return False

        manifest = ingestion_result.manifest
        print("Validation Successful:")
        print(f"  Record Count:       {manifest.record_count}")
        print(f"  Expected Count:     {manifest.expected_record_count}")
        print(f"  Completeness Ratio: {manifest.completeness_ratio:.4f}")
        print(f"  Detected Gaps:      {len(manifest.gaps)}")
        print(f"  SHA-256 Checksum:   {manifest.checksum}")

        # 4. Save to isolated research directory
        target_dir = crypto_dir / f"{safe_sym}_1h"
        pipeline.save_to_directory(ingestion_result, target_dir)
        print(f"Persisted to directory: {target_dir}")

        # 5. Verify round-trip load and checksum
        reloaded = pipeline.load_from_directory(target_dir, verify_checksum=True)
        assert len(reloaded.candles) == manifest.record_count
        assert reloaded.manifest.checksum == manifest.checksum
        print("Reload and checksum verification: PASSED\n")

    print("All symbols acquired, validated, and persisted successfully.")
    return True


if __name__ == "__main__":
    success = run_acquisition()
    sys.exit(0 if success else 1)
