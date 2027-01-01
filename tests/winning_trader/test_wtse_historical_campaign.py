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

import pytest

import scripts.run_wtse_historical_campaign as campaign_module
from backtesting.contracts.trade import (
    BacktestTradeLifecycle,
    BacktestTradeOutcome,
    BacktestTradeResult,
)
from backtesting.engine.metrics import compute_backtest_summary
from market_data.adapters.historical_dataset_pipeline import HistoricalDatasetPipeline
from market_data.models.candle import Candle
from models.decision import DecisionState
from models.risk import RiskVerdictStatus
from scripts.run_wtse_historical_campaign import (
    render_campaign_tearsheet_markdown,
    run_wtse_historical_campaign,
)
from winning_trader.contracts.backtest_report import (
    WTSE_PRIMARY_BENCHMARK_ID,
    WTSEBacktestReport,
    WTSEBenchmarkMetric,
    WTSEStrategySelection,
)

_STRATEGY_A_ID = "strategy-aaaaaaaaaaaaaaaa"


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


def _make_closed_trade(trade_id: str, net_pnl: float) -> BacktestTradeResult:
    """Create a deterministic closed trade for campaign reporting tests."""
    if net_pnl > 0.0:
        outcome = BacktestTradeOutcome.WIN
        lifecycle = BacktestTradeLifecycle.TAKE_PROFIT
    elif net_pnl < 0.0:
        outcome = BacktestTradeOutcome.LOSS
        lifecycle = BacktestTradeLifecycle.STOP_LOSS
    else:
        outcome = BacktestTradeOutcome.BREAKEVEN
        lifecycle = BacktestTradeLifecycle.SIGNAL_EXIT

    ts = datetime(2026, 1, 1, tzinfo=UTC)
    commission = 1.0
    return BacktestTradeResult(
        trade_id=trade_id,
        run_id="run-attribution-test",
        signal_id=f"sig-{trade_id}",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        direction=DecisionState.BUY,
        lifecycle=lifecycle,
        risk_verdict_status=RiskVerdictStatus.APPROVED,
        entry_price=100.0,
        exit_price=100.0 + net_pnl / 10.0,
        stop_price=90.0,
        target_price=120.0,
        quantity=10.0,
        commission=commission,
        slippage=0.5,
        fees=commission + 0.5,
        gross_pnl=net_pnl + commission,
        net_pnl=net_pnl,
        return_pct=net_pnl / 10.0,
        outcome=outcome,
        entry_at=ts,
        exit_at=ts,
        entry_bar_index=1,
        exit_bar_index=2,
        exit_reason="test_exit",
    )


def _make_test_backtest_report(
    *,
    trades: tuple[BacktestTradeResult, ...],
    metadata: dict[str, dict[str, str]],
    benchmark_strategy_id: str | None,
    benchmark_strategy_name: str = "WinningTraderEngine (Multi-Factor)",
    benchmark_max_drawdown_pct: float = 12.34,
) -> WTSEBacktestReport:
    """Build a WTSE report with controlled trades and benchmark metadata."""
    summary = compute_backtest_summary(
        trades,
        candles_processed=40,
        initial_cash=100_000.0,
        equity_curve=(100_000.0, 100_000.0 + sum(t.net_pnl for t in trades)),
    )
    wins = sum(1 for t in trades if t.outcome == BacktestTradeOutcome.WIN)
    losses = sum(1 for t in trades if t.outcome == BacktestTradeOutcome.LOSS)
    win_rate = round((wins / len(trades)) * 100.0, 2) if trades else 0.0
    return WTSEBacktestReport(
        run_id="run-attribution-test",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        total_candles=40,
        summary=summary,
        strategy_selections=[
            WTSEStrategySelection(
                strategy_id=_STRATEGY_A_ID,
                strategy_name="Strategy A",
                signals_count=len(trades),
                percentage=100.0,
            )
        ],
        benchmark_comparisons=[
            WTSEBenchmarkMetric(
                strategy_id=benchmark_strategy_id,
                strategy_name=benchmark_strategy_name,
                total_trades=len(trades),
                winning_trades=wins,
                losing_trades=losses,
                win_rate_pct=win_rate,
                net_pnl=round(sum(t.net_pnl for t in trades), 2),
                max_drawdown_pct=benchmark_max_drawdown_pct,
                profit_factor=1.0 if wins else None,
            )
        ],
        trades=trades,
        metadata={"trade_strategy_attribution": metadata},
    )


def _run_campaign_with_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    report: WTSEBacktestReport,
):
    """Run the campaign runner with a fake adapter returning the supplied report."""
    dir_btc = tmp_path / "btc_attr"
    _create_synthetic_dataset(dir_btc, symbol="BTC/USDT", candle_count=40)

    class _FakeAdapter:
        def run(self, request, **kwargs):
            return report

    monkeypatch.setattr(campaign_module, "WTSEBacktestAdapter", lambda: _FakeAdapter())
    return run_wtse_historical_campaign(
        dataset_dirs=[dir_btc],
        min_bars_for_signal=20,
    )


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


# ===========================================================================
# T-CAMP-08: Strategy Attribution Metrics and Global Drawdown Regression
# ===========================================================================


def test_t_camp_08_strategy_attribution_reports_real_pnl_and_win_rate() -> None:
    """Strategy attribution must reconcile to closed trades and report real drawdown percentage."""
    btc_dir = Path("data/research/crypto/BTC_USDT_1h")
    if not btc_dir.exists():
        pytest.skip(f"Dataset not found: {btc_dir}")

    report = run_wtse_historical_campaign(
        dataset_dirs=[btc_dir],
        limit=260,
        min_bars_for_signal=35,
    )
    asset = report.asset_results[0]
    closed_outcomes = {
        BacktestTradeOutcome.WIN,
        BacktestTradeOutcome.LOSS,
        BacktestTradeOutcome.BREAKEVEN,
    }
    closed_trades = [t for t in asset.backtest_report.trades if t.outcome in closed_outcomes]
    assert closed_trades

    trade_strategy_map = asset.backtest_report.metadata["trade_strategy_attribution"]
    attributed = [sa for sa in asset.strategy_attribution if sa.trades_count > 0]
    assert attributed
    assert sum(sa.trades_count for sa in attributed) + asset.unattributed_trades_count == len(
        closed_trades
    )
    assert sum(sa.net_pnl for sa in attributed) + asset.unattributed_net_pnl == pytest.approx(
        sum(t.net_pnl for t in closed_trades), abs=0.02
    )

    for sa in attributed:
        strat_trades = [
            t
            for t in closed_trades
            if trade_strategy_map[t.trade_id]["strategy_id"] == sa.strategy_id
        ]
        expected_wins = sum(1 for t in strat_trades if t.net_pnl > 0.0)
        expected_win_rate = round((expected_wins / len(strat_trades)) * 100.0, 2)
        assert sa.net_pnl == pytest.approx(sum(t.net_pnl for t in strat_trades), abs=0.02)
        assert sa.win_rate_pct == pytest.approx(expected_win_rate)
        assert sa.win_rate_pct > 0.0 or expected_wins == 0

    wtse_benchmark = next(
        bm
        for bm in asset.benchmark_comparisons
        if bm.strategy_id == WTSE_PRIMARY_BENCHMARK_ID
    )
    assert wtse_benchmark.max_drawdown_pct < 100.0
    assert report.global_summary["max_drawdown_pct"] == pytest.approx(
        wtse_benchmark.max_drawdown_pct
    )


# ===========================================================================
# T-CAMP-09: Missing/Unmatched Strategy Metadata Reconciliation
# ===========================================================================


def test_t_camp_09_unattributed_trades_are_excluded_and_reconciled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unmatched or missing metadata must be unattributed and reconcile to total PnL."""
    trades = (
        _make_closed_trade("t1", 100.0),
        _make_closed_trade("t2", -40.0),
        _make_closed_trade("t3", -10.0),
        _make_closed_trade("t4", 25.0),
    )
    metadata = {
        "t1": {"strategy_id": _STRATEGY_A_ID, "strategy_name": "Strategy A"},
        "t2": {"strategy_id": _STRATEGY_A_ID, "strategy_name": "Strategy A"},
        "t4": {"strategy_id": "strategy-ghost", "strategy_name": "Ghost"},
    }
    report = _make_test_backtest_report(
        trades=trades,
        metadata=metadata,
        benchmark_strategy_id=WTSE_PRIMARY_BENCHMARK_ID,
    )
    campaign = _run_campaign_with_report(tmp_path, monkeypatch, report)
    asset = campaign.asset_results[0]

    assert len(asset.strategy_attribution) == 1
    strategy = asset.strategy_attribution[0]
    assert strategy.strategy_id == _STRATEGY_A_ID
    assert strategy.trades_count == 2
    assert strategy.net_pnl == pytest.approx(60.0)
    assert strategy.win_rate_pct == pytest.approx(50.0)

    assert asset.unattributed_trades_count == 2
    assert asset.unattributed_net_pnl == pytest.approx(15.0)
    named_trades = sum(sa.trades_count for sa in asset.strategy_attribution)
    named_net = sum(sa.net_pnl for sa in asset.strategy_attribution)
    assert named_trades + asset.unattributed_trades_count == (
        asset.backtest_report.summary.total_trades
    )
    assert named_net + asset.unattributed_net_pnl == pytest.approx(
        asset.backtest_report.summary.net_pnl, abs=0.02
    )
    assert campaign.global_summary["total_unattributed_trades"] == 2
    assert campaign.global_summary["total_unattributed_net_pnl"] == pytest.approx(15.0)

    tearsheet = render_campaign_tearsheet_markdown(campaign)
    assert "Unattributed Closed Trades" in tearsheet
    assert "EXCLUDED FROM NAMED STRATEGIES" in tearsheet


# ===========================================================================
# T-CAMP-10: Stable Benchmark Identifier Lookup
# ===========================================================================


def test_t_camp_10_global_drawdown_uses_benchmark_id_when_name_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Renaming the WTSE benchmark must not break drawdown identification."""
    trades = (_make_closed_trade("t1", 10.0),)
    report = _make_test_backtest_report(
        trades=trades,
        metadata={"t1": {"strategy_id": _STRATEGY_A_ID, "strategy_name": "Strategy A"}},
        benchmark_strategy_id=WTSE_PRIMARY_BENCHMARK_ID,
        benchmark_strategy_name="Renamed WTSE Benchmark",
        benchmark_max_drawdown_pct=7.89,
    )
    campaign = _run_campaign_with_report(tmp_path, monkeypatch, report)

    assert campaign.global_summary["max_drawdown_pct"] == pytest.approx(7.89)
    assert campaign.global_summary["max_drawdown_status"] == "AVAILABLE"
    assert campaign.global_summary["max_drawdown_error"] is None


# ===========================================================================
# T-CAMP-11: Missing Benchmark Identifier Is Explicitly Unavailable
# ===========================================================================


def test_t_camp_11_missing_benchmark_id_is_explicitly_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Old benchmark name without stable id must report unavailable, not zero."""
    trades = (_make_closed_trade("t1", 10.0),)
    report = _make_test_backtest_report(
        trades=trades,
        metadata={"t1": {"strategy_id": _STRATEGY_A_ID, "strategy_name": "Strategy A"}},
        benchmark_strategy_id=None,
        benchmark_strategy_name="WinningTraderEngine (Multi-Factor)",
        benchmark_max_drawdown_pct=7.89,
    )
    campaign = _run_campaign_with_report(tmp_path, monkeypatch, report)

    assert campaign.global_summary["max_drawdown_pct"] is None
    assert campaign.global_summary["max_drawdown_status"] == "UNAVAILABLE"
    assert campaign.global_summary["max_drawdown_error"]
    tearsheet = render_campaign_tearsheet_markdown(campaign)
    assert "N/A (UNAVAILABLE)" in tearsheet
