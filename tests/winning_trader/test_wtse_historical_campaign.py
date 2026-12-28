"""Comprehensive test suite for Phase C: WTSE Historical Campaign Runner & Reporting.

Verifies:
- T-CAMP-01: Manifest provenance and SHA-256 fingerprint verification (tamper rejection).
- T-CAMP-02: Multi-asset batch simulation execution across independent assets.
- T-CAMP-03: Regime-partitioned performance tables and factor attribution.
- T-CAMP-04: Structured JSON report and Executive Markdown tearsheet generation.
- T-CAMP-05: Multi-run determinism across identical runs.
- T-CAMP-06: Asset-level error isolation without silent omission.
- T-CAMP-07: Strategy attribution and dip-buyer BEARISH regime exclusivity audit.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from market_data.adapters.historical_dataset_pipeline import HistoricalDatasetPipeline
from market_data.models.candle import Candle
from scripts.run_wtse_historical_campaign import (
    render_campaign_tearsheet_markdown,
    run_wtse_historical_campaign,
)


def _create_synthetic_dataset(
    target_dir: Path,
    *,
    symbol: str = "BTC/USDT",
    candle_count: int = 40,
    price_start: float = 100.0,
    price_trend: float = 0.5,
) -> Path:
    """Create a verified historical dataset on disk with manifest.json and candles.jsonl."""
    target_dir.mkdir(parents=True, exist_ok=True)
    base_ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    candles: list[Candle] = []

    for i in range(candle_count):
        p = price_start + (i * price_trend)
        ts = base_ts + timedelta(hours=i)
        c = Candle(
            record_id=f"test:{symbol}:{ts.isoformat()}:{i}",
            dataset_id=f"test_{symbol.replace('/', '_')}",
            symbol_id=symbol,
            timestamp=ts,
            open=round(p, 2),
            high=round(p + 1.0, 2),
            low=round(p - 1.0, 2),
            close=round(p + 0.2, 2),
            volume=500.0,
            sequence=i,
        )
        candles.append(c)

    pipeline = HistoricalDatasetPipeline()
    res = pipeline.ingest(candles, symbol_id=symbol, market_id="crypto:binance", timeframe="1h")
    HistoricalDatasetPipeline.save_to_directory(res, target_dir)
    return target_dir


# ===========================================================================
# T-CAMP-01: Manifest Provenance & SHA-256 Fingerprint Verification
# ===========================================================================


def test_t_camp_01_manifest_and_checksum_verification(tmp_path: Path) -> None:
    """T-CAMP-01: Valid datasets pass verification; tampered/mismatched checksums are caught."""
    dir_valid = tmp_path / "btc_valid"
    _create_synthetic_dataset(dir_valid, symbol="BTC/USDT", candle_count=40)

    # Valid run passes checksum check
    report = run_wtse_historical_campaign(
        dataset_dirs=[dir_valid],
        min_bars_for_signal=20,
        verify_checksums=True,
    )
    assert report.manifest_verification_passed is True
    assert len(report.asset_results) == 1
    assert report.asset_results[0].dataset_manifest.is_verified is True
    assert len(report.failed_assets) == 0

    # Tamper with the candles file to invalidate checksum
    dir_tampered = tmp_path / "btc_tampered"
    _create_synthetic_dataset(dir_tampered, symbol="BTC/USDT", candle_count=40)
    candles_file = dir_tampered / "candles.jsonl"
    with candles_file.open("a", encoding="utf-8") as f:
        # Append a spurious unindexed line
        f.write('{"spurious": true}\n')

    report_tampered = run_wtse_historical_campaign(
        dataset_dirs=[dir_tampered],
        min_bars_for_signal=20,
        verify_checksums=True,
    )
    # Failure is isolated, recorded in failed_assets, and verification marked FAILED
    assert report_tampered.manifest_verification_passed is False
    assert len(report_tampered.failed_assets) == 1
    assert "btc_tampered" in report_tampered.failed_assets[0].dataset_path


# ===========================================================================
# T-CAMP-02: Multi-Asset Batch Campaign Orchestration
# ===========================================================================


def test_t_camp_02_multi_asset_batch_orchestration(tmp_path: Path) -> None:
    """T-CAMP-02: Campaign runner executes independent simulations across multiple assets."""
    dir_btc = tmp_path / "btc_1h"
    dir_eth = tmp_path / "eth_1h"
    _create_synthetic_dataset(dir_btc, symbol="BTC/USDT", candle_count=45, price_start=60_000.0)
    _create_synthetic_dataset(dir_eth, symbol="ETH/USDT", candle_count=45, price_start=3_000.0)

    report = run_wtse_historical_campaign(
        dataset_dirs=[dir_btc, dir_eth],
        initial_cash=100_000.0,
        min_bars_for_signal=20,
    )

    assert len(report.asset_results) == 2
    symbols = [ar.symbol_id for ar in report.asset_results]
    assert "BTC/USDT" in symbols
    assert "ETH/USDT" in symbols

    # Global summary portfolio aggregation
    gs = report.global_summary
    assert gs["datasets_count"] == 2
    assert gs["failed_datasets_count"] == 0
    assert gs["total_candles"] == 90
    assert gs["initial_cash_total"] == 200_000.0
    assert "final_equity_total" in gs
    assert "total_net_pnl" in gs
    assert "profit_factor" in gs
    assert "max_drawdown_pct" in gs


# ===========================================================================
# T-CAMP-03: Regime-Partitioned Performance Tables
# ===========================================================================


def test_t_camp_03_regime_partitioned_analytics(tmp_path: Path) -> None:
    """T-CAMP-03: Output partitions performance by canonical market regimes."""
    dir_btc = tmp_path / "btc_regime"
    _create_synthetic_dataset(dir_btc, symbol="BTC/USDT", candle_count=50)

    report = run_wtse_historical_campaign(
        dataset_dirs=[dir_btc],
        min_bars_for_signal=20,
    )

    asset = report.asset_results[0]
    regimes = [rp.regime for rp in asset.regime_partition]
    # Check that canonical regimes are represented
    assert "BEARISH" in regimes
    assert "BULLISH" in regimes
    assert "SIDEWAYS" in regimes
    assert "BREAKOUT" in regimes
    assert "UNCERTAIN" in regimes
    assert "HIGH_VOLATILITY" in regimes

    for rp in asset.regime_partition:
        assert hasattr(rp, "bars_count")
        assert hasattr(rp, "occupancy_pct")
        assert hasattr(rp, "total_trades")
        assert hasattr(rp, "win_rate_pct")
        assert hasattr(rp, "net_pnl")
        assert hasattr(rp, "gross_pnl")
        assert hasattr(rp, "fees")
        assert hasattr(rp, "profit_factor")
        assert hasattr(rp, "expectancy")
        assert hasattr(rp, "avg_holding_bars")


# ===========================================================================
# T-CAMP-04: Structured JSON Report and Executive Markdown Tearsheet
# ===========================================================================


def test_t_camp_04_json_and_tearsheet_artifacts(tmp_path: Path) -> None:
    """T-CAMP-04: Campaign creates standardized JSON and Markdown files under output_dir."""
    dir_btc = tmp_path / "btc_data"
    _create_synthetic_dataset(dir_btc, symbol="BTC/USDT", candle_count=40)
    out_dir = tmp_path / "campaign_artifacts"

    report = run_wtse_historical_campaign(
        dataset_dirs=[dir_btc],
        output_dir=out_dir,
        min_bars_for_signal=20,
    )

    assert report.json_path is not None
    assert report.tearsheet_path is not None

    json_p = Path(report.json_path)
    md_p = Path(report.tearsheet_path)

    assert json_p.exists()
    assert md_p.exists()

    # Verify JSON content
    with json_p.open("r", encoding="utf-8") as f:
        loaded = json.load(f)
    assert loaded["campaign_id"] == report.campaign_id
    assert "global_summary" in loaded
    assert "asset_results" in loaded

    # Verify Markdown tearsheet sections
    content = md_p.read_text(encoding="utf-8")
    assert "# WTSE Historical Backtesting Campaign — Executive Tearsheet" in content
    assert "## 1. Global Multi-Asset Portfolio Summary" in content
    assert "## 2. Dataset Provenance & Integrity Audit" in content
    assert "## 3. Market Regime Occupancy & Partitioned Performance" in content
    assert "## 4. Strategy Attribution & Regime Invariance Audit" in content
    assert "## 5. Comparative Benchmark Analytics" in content
    assert "## 6. Safety & Governance Audit Trail" in content
    assert "LIVE_TRADING_ENABLED=False" in content


# ===========================================================================
# T-CAMP-05: Multi-Run Determinism
# ===========================================================================


def test_t_camp_05_multi_run_determinism(tmp_path: Path) -> None:
    """T-CAMP-05: Identical inputs produce bit-for-bit identical metrics and trade outcomes."""
    dir_btc = tmp_path / "btc_determ"
    _create_synthetic_dataset(dir_btc, symbol="BTC/USDT", candle_count=45)

    rep1 = run_wtse_historical_campaign(
        dataset_dirs=[dir_btc],
        initial_cash=50_000.0,
        min_bars_for_signal=20,
    )
    rep2 = run_wtse_historical_campaign(
        dataset_dirs=[dir_btc],
        initial_cash=50_000.0,
        min_bars_for_signal=20,
    )

    gs1 = rep1.global_summary
    gs2 = rep2.global_summary

    assert gs1["total_candles"] == gs2["total_candles"]
    assert gs1["total_trades"] == gs2["total_trades"]
    assert gs1["total_net_pnl"] == gs2["total_net_pnl"]
    assert gs1["win_rate_pct"] == gs2["win_rate_pct"]
    assert gs1["profit_factor"] == gs2["profit_factor"]

    # Comparative benchmarks must match identically
    bm1 = rep1.asset_results[0].benchmark_comparisons
    bm2 = rep2.asset_results[0].benchmark_comparisons
    assert len(bm1) == len(bm2)
    for b_a, b_b in zip(bm1, bm2, strict=False):
        assert b_a.strategy_name == b_b.strategy_name
        assert b_a.net_pnl == b_b.net_pnl
        assert b_a.total_trades == b_b.total_trades


# ===========================================================================
# T-CAMP-06: Asset-Level Error Isolation
# ===========================================================================


def test_t_camp_06_asset_level_error_isolation(tmp_path: Path) -> None:
    """T-CAMP-06: Corrupted or missing datasets do not crash batch; errors are isolated."""
    dir_valid = tmp_path / "valid_asset"
    dir_invalid = tmp_path / "non_existent_asset"
    _create_synthetic_dataset(dir_valid, symbol="BTC/USDT", candle_count=40)

    report = run_wtse_historical_campaign(
        dataset_dirs=[dir_valid, dir_invalid],
        min_bars_for_signal=20,
    )

    # Valid asset executed successfully
    assert len(report.asset_results) == 1
    assert report.asset_results[0].symbol_id == "BTC/USDT"

    # Invalid asset explicitly recorded in failed_assets
    assert len(report.failed_assets) == 1
    assert "non_existent_asset" in report.failed_assets[0].dataset_path
    assert report.manifest_verification_passed is False

    # Tearsheet reflects failed asset
    tearsheet = render_campaign_tearsheet_markdown(report)
    assert "Failed / Incomplete Datasets" in tearsheet
    assert "non_existent_asset" in tearsheet


# ===========================================================================
# T-CAMP-07: Strategy Attribution and Dip-Buyer Regime Exclusivity
# ===========================================================================


def test_t_camp_07_dip_buyer_regime_exclusivity(tmp_path: Path) -> None:
    """T-CAMP-07: Strategy attribution validates dip-buyer is active strictly in BEARISH."""
    dir_btc = tmp_path / "btc_dip"
    _create_synthetic_dataset(dir_btc, symbol="BTC/USDT", candle_count=40)

    report = run_wtse_historical_campaign(
        dataset_dirs=[dir_btc],
        min_bars_for_signal=20,
    )

    # Invariance holds
    assert report.dip_buyer_exclusively_bearish is True
    tearsheet = render_campaign_tearsheet_markdown(report)
    assert "VERIFIED (100% BEARISH Exclusivity)" in tearsheet
