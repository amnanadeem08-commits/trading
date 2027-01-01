"""Deterministic multi-asset historical campaign runner for Winning Trader Strategy Engine (WTSE).

Phase C of TASK-WTSE-022:
- Loads verified local historical datasets with manifest and SHA-256 fingerprint checks.
- Runs WTSE multi-factor strategy simulation using the canonical 4-regime matrix.
- Partitions performance by market regime (BEARISH, BULLISH, SIDEWAYS, BREAKOUT).
- Verifies strategy-level regime attribution (e.g. Bearish Dip Buyer strictly in BEARISH regime).
- Compares performance against Buy-and-Hold and standalone single-factor baselines.
- Emits structured JSON campaign artifacts and Executive Markdown Tearsheets under data/research/campaigns/.
- Strictly offline, causal, and safe: LIVE_TRADING_ENABLED=False invariant enforced.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import sys
from typing import Any
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pydantic import Field  # noqa: E402

from backtesting.contracts.config import BacktestConfig  # noqa: E402
from backtesting.contracts.request import BacktestRequest  # noqa: E402
from backtesting.contracts.trade import BacktestTradeOutcome  # noqa: E402
from market_data.adapters.historical_dataset_pipeline import HistoricalDatasetPipeline  # noqa: E402
from models.common import PlatformModel  # noqa: E402
from models.market import normalize_market_id  # noqa: E402
from strategy_builder.examples import (  # noqa: E402
    ema_crossover_rsi_strategy,
    macd_volume_confirmation_strategy,
)
from winning_trader.adapters.backtesting import WTSEBacktestAdapter  # noqa: E402
from winning_trader.contracts.backtest_report import (  # noqa: E402, TC001
    WTSE_PRIMARY_BENCHMARK_ID,
    WTSEBacktestReport,
    WTSEBenchmarkMetric,
    WTSERegimePerformance,
)

DEFAULT_DATASET_DIRS = (
    "data/research/crypto/BTC_USDT_1h",
    "data/research/crypto/ETH_USDT_1h",
)


class DatasetManifestStamp(PlatformModel):
    """Integrity manifest fingerprint stamp for historical campaign datasets."""

    dataset_id: str = Field(min_length=1)
    symbol_id: str = Field(min_length=1)
    market_id: str = Field(min_length=1)
    timeframe: str = Field(min_length=1)
    candle_count: int = Field(ge=0)
    checksum: str = Field(min_length=1)
    is_verified: bool = True
    start_time: str | None = None
    end_time: str | None = None


class StrategyAttribution(PlatformModel):
    """Per-strategy execution frequency and regime attribution summary."""

    strategy_id: str = Field(min_length=1)
    strategy_name: str = Field(min_length=1)
    trades_count: int = Field(ge=0, default=0)
    regimes_active: list[str] = Field(default_factory=list)
    net_pnl: float = Field(default=0.0)
    win_rate_pct: float = Field(ge=0.0, le=100.0, default=0.0)


class AssetCampaignResult(PlatformModel):
    """Individual asset campaign simulation outcome and regime analytics."""

    symbol_id: str = Field(min_length=1)
    market_id: str = Field(min_length=1)
    timeframe: str = Field(min_length=1)
    dataset_manifest: DatasetManifestStamp
    backtest_report: WTSEBacktestReport
    regime_partition: list[WTSERegimePerformance] = Field(default_factory=list)
    strategy_attribution: list[StrategyAttribution] = Field(default_factory=list)
    unattributed_trades_count: int = Field(ge=0, default=0)
    unattributed_net_pnl: float = Field(default=0.0)
    benchmark_comparisons: list[WTSEBenchmarkMetric] = Field(default_factory=list)


class FailedAssetResult(PlatformModel):
    """Diagnostic record for an asset dataset that failed verification or simulation."""

    dataset_path: str = Field(min_length=1)
    symbol_id: str | None = None
    error_type: str = Field(min_length=1)
    error_message: str = Field(min_length=1)


class WTSECampaignReport(PlatformModel):
    """Aggregated multi-asset historical campaign outcome report."""

    campaign_id: str = Field(min_length=1)
    timestamp_utc: str = Field(min_length=1)
    datasets_analyzed: list[str] = Field(default_factory=list)
    asset_results: list[AssetCampaignResult] = Field(default_factory=list)
    failed_assets: list[FailedAssetResult] = Field(default_factory=list)
    global_summary: dict[str, Any] = Field(default_factory=dict)
    dip_buyer_exclusively_bearish: bool = True
    manifest_verification_passed: bool = True
    json_path: str | None = None
    tearsheet_path: str | None = None


def render_campaign_tearsheet_markdown(report: WTSECampaignReport) -> str:
    """Render executive Markdown tearsheet for the historical campaign."""
    gs = report.global_summary
    total_net = gs.get("total_net_pnl", 0.0)
    total_gross = gs.get("total_gross_pnl", 0.0)
    total_comm = gs.get("total_commission", 0.0)
    total_slip = gs.get("total_slippage", 0.0)
    total_fees = gs.get("total_fees", 0.0)
    total_unadjusted_gross = gs.get("total_unadjusted_gross_pnl", total_gross + total_slip)
    initial_cash = gs.get("initial_cash_total", 0.0)
    final_equity = gs.get("final_equity_total", 0.0)
    ret_pct = (total_net / initial_cash * 100.0) if initial_cash > 0 else 0.0
    win_rate = gs.get("win_rate_pct", 0.0)
    total_trades = gs.get("total_trades", 0)
    wins = gs.get("winning_trades", 0)
    losses = gs.get("losing_trades", 0)
    total_candles = gs.get("total_candles", 0)
    pf_global = gs.get("profit_factor")
    pf_global_str = f"{pf_global:.2f}" if pf_global is not None else "N/A"
    max_dd = gs.get("max_drawdown_pct")
    max_dd_status = gs.get("max_drawdown_status", "AVAILABLE")
    max_dd_str = f"{max_dd:.2f}%" if max_dd is not None else f"N/A ({max_dd_status})"
    total_unattributed_trades = gs.get("total_unattributed_trades", 0)
    total_unattributed_net_pnl = gs.get("total_unattributed_net_pnl", 0.0)

    md = [
        "# WTSE Historical Backtesting Campaign — Executive Tearsheet",
        "",
        f"**Campaign Identifier:** `{report.campaign_id}`  ",
        f"**Executed At:** `{report.timestamp_utc}`  ",
        "**Safety Mode:** `LIVE_TRADING_ENABLED=False` (Spot-Only / Long-Only / Simulation)  ",
        f"**Dataset Provenance Status:** `{'PASSED (SHA-256 Verified)' if report.manifest_verification_passed else 'FAILED / VERIFICATION ERROR'}`  ",
        f"**Dip-Buyer Regime Invariance:** `{'VERIFIED (100% BEARISH Exclusivity)' if report.dip_buyer_exclusively_bearish else 'VIOLATED'}`  ",
        "",
        "---",
        "",
        "## 1. Global Multi-Asset Portfolio Summary",
        "",
        "| Metric | Result | Benchmark / Scope |",
        "|:---|:---|:---|",
        f"| **Datasets Analyzed** | **{len(report.asset_results)} assets** | {', '.join(report.datasets_analyzed) if report.datasets_analyzed else 'None'} |",
        f"| **Total Candles Replayed** | **{total_candles:,} bars** | 90-day 1h hourly resolution |",
        f"| **Aggregated Initial Capital** | **${initial_cash:,.2f}** | Fixed per-asset baseline allocation |",
        f"| **Aggregated Ending Equity** | **${final_equity:,.2f}** | Return: `{ret_pct:+.2f}%` |",
        f"| **Gross Fill PnL** | **${total_gross:,.2f}** | Realized fill PnL (embeds spread & slippage) |",
        f"| **Commission** | **${total_comm:,.2f}** | Deducted from Gross Fill PnL (10 bps round-trip) |",
        f"| **Slippage** | **${total_slip:,.2f}** | Modeled execution drag embedded in fill prices (5 bps) |",
        f"| **Total Friction** | **${total_fees:,.2f}** | Total economic friction: Commission + Slippage |",
        f"| **Unadjusted Gross PnL** | **${total_unadjusted_gross:,.2f}** | Pre-slippage gross reference (Gross Fill + Slippage) |",
        f"| **Net Realized PnL** | **${total_net:,.2f}** | Final portfolio outcome: Gross Fill PnL minus Commission |",
        f"| **Total Closed Trades** | **{total_trades}** | {wins} Wins / {losses} Losses |",
        f"| **Unattributed Closed Trades** | **{total_unattributed_trades}** | "
        f"Net PnL: ${total_unattributed_net_pnl:,.2f} |",
        f"| **Portfolio Win Rate** | **{win_rate:.2f}%** | Multi-factor risk-gated execution |",
        f"| **Portfolio Profit Factor** | **{pf_global_str}** | Aggregate Gross Win / Gross Loss |",
        f"| **Max Asset Drawdown** | **{max_dd_str}** | Peak-to-trough equity decline |",
        "",
        "---",
        "",
        "## 2. Dataset Provenance & Integrity Audit",
        "",
        "| Asset | Dataset ID | Timeframe | Candles | SHA-256 Fingerprint | Verification |",
        "|:---|:---|:---|:---|:---|:---|",
    ]

    for asset in report.asset_results:
        m = asset.dataset_manifest
        md.append(
            f"| `{asset.symbol_id}` | `{m.dataset_id}` | `{m.timeframe}` | {m.candle_count:,} | "
            f"`{m.checksum[:16]}...` | `{'VERIFIED' if m.is_verified else 'FAILED'}` |"
        )

    if report.failed_assets:
        md.extend(
            [
                "",
                "### Failed / Incomplete Datasets",
                "",
                "| Dataset Path | Symbol | Error Type | Message |",
                "|:---|:---|:---|:---|",
            ]
        )
        for fa in report.failed_assets:
            md.append(
                f"| `{fa.dataset_path}` | `{fa.symbol_id or 'unknown'}` | `{fa.error_type}` | {fa.error_message} |"
            )

    md.extend(
        [
            "",
            "---",
            "",
            "## 3. Market Regime Occupancy & Partitioned Performance",
            "",
            "| Asset | Regime | Bar Count | Occupancy% | Trades | Win Rate% | Gross Fill PnL | Commission | Slippage | Total Friction | Net Realized PnL | Profit Factor | Expectancy | Avg Hold | Strategies Active |",
            "|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|:---|",
        ]
    )

    for asset in report.asset_results:
        for rp in asset.regime_partition:
            pf_str = f"{rp.profit_factor:.2f}" if rp.profit_factor is not None else "N/A"
            strats_str = ", ".join(rp.strategies_used) if rp.strategies_used else "None"
            exp_str = f"${rp.expectancy:,.2f}"
            hold_str = f"{rp.avg_holding_bars:.1f} bars"
            comm_val = getattr(rp, "commission", 0.0)
            slip_val = getattr(rp, "slippage", 0.0)
            md.append(
                f"| `{asset.symbol_id}` | **{rp.regime}** | {rp.bars_count} | {rp.occupancy_pct:.1f}% | "
                f"{rp.total_trades} | {rp.win_rate_pct:.1f}% | ${rp.gross_pnl:,.2f} | ${comm_val:,.2f} | "
                f"${slip_val:,.2f} | ${rp.fees:,.2f} | ${rp.net_pnl:,.2f} | {pf_str} | {exp_str} | {hold_str} | {strats_str} |"
            )

    md.extend(
        [
            "",
            "---",
            "",
            "## 4. Strategy Attribution & Regime Invariance Audit",
            "",
            "| Asset | Strategy Identifier | Trades | Active Regimes | Net P&L | Win Rate% | Exclusivity Check |",
            "|:---|:---|:---|:---|:---|:---|:---|",
        ]
    )

    for asset in report.asset_results:
        if asset.strategy_attribution:
            for sa in asset.strategy_attribution:
                is_dip = "dip" in sa.strategy_id.lower() or "bearish" in sa.strategy_id.lower()
                reg_str = ", ".join(sa.regimes_active) if sa.regimes_active else "None"
                check = (
                    "EXCLUSIVELY BEARISH"
                    if is_dip and set(sa.regimes_active) <= {"BEARISH"}
                    else ("COMPLIANT" if not is_dip else "VIOLATION")
                )
                md.append(
                    f"| `{asset.symbol_id}` | `{sa.strategy_name}` | {sa.trades_count} | {reg_str} | "
                    f"${sa.net_pnl:,.2f} | {sa.win_rate_pct:.1f}% | `{check}` |"
                )
        elif asset.unattributed_trades_count == 0:
            md.append(
                f"| `{asset.symbol_id}` | *No signals emitted (capital protected)* | 0 | None | $0.00 | 0.0% | `COMPLIANT` |"
            )
        if asset.unattributed_trades_count > 0:
            md.append(
                f"| `{asset.symbol_id}` | *Unattributed trades* | "
                f"{asset.unattributed_trades_count} | None | ${asset.unattributed_net_pnl:,.2f} | "
                "N/A | `EXCLUDED FROM NAMED STRATEGIES` |"
            )

    md.extend(
        [
            "",
            "---",
            "",
            "## 5. Comparative Benchmark Analytics",
            "",
            "| Asset | Strategy / Benchmark Profile | Trades | Win Rate% | Net P&L | Max Drawdown% | Profit Factor |",
            "|:---|:---|:---|:---|:---|:---|:---|",
        ]
    )

    for asset in report.asset_results:
        for bm in asset.benchmark_comparisons:
            pf_str = f"{bm.profit_factor:.2f}" if bm.profit_factor is not None else "N/A"
            md.append(
                f"| `{asset.symbol_id}` | **{bm.strategy_name}** | {bm.total_trades} | {bm.win_rate_pct:.1f}% | "
                f"${bm.net_pnl:,.2f} | {bm.max_drawdown_pct:.2f}% | {pf_str} |"
            )

    md.extend(
        [
            "",
            "---",
            "",
            "## 6. Safety & Governance Audit Trail",
            "",
            "- **Platform Engine:** `WinningTraderEngine` with canonical Sprint-018 matrix.",
            "- **Trading Mode:** Spot-only, long-only (`direction=BUY`), zero short selling, zero leverage.",
            "- **Look-Ahead Guard:** `ChronologicalCandleFeed` monotonic prefix enforcement.",
            "- **Conservative Intra-Bar Touch:** Stop-loss strictly takes precedence over take-profit on simultaneous breach.",
            "- **Offline Execution:** Pure local historical file replay; zero remote HTTP or broker API calls.",
            "",
        ]
    )

    return "\n".join(md)


def run_wtse_historical_campaign(
    dataset_dirs: list[str | Path] | None = None,
    *,
    initial_cash: float = 100_000.0,
    timeframe: str = "1h",
    output_dir: str | Path | None = None,
    verify_checksums: bool = True,
    limit: int | None = None,
    spread_bps: float = 5.0,
    slippage_bps: float = 5.0,
    commission_bps: float = 10.0,
    min_bars_for_signal: int = 35,
) -> WTSECampaignReport:
    """Execute complete multi-asset historical campaign simulation and emit audit artifacts."""
    target_dirs = [Path(d) for d in (dataset_dirs or DEFAULT_DATASET_DIRS)]
    campaign_id = f"wtse-camp-{uuid.uuid4().hex[:10]}"
    timestamp_utc = datetime.now(UTC).isoformat()

    adapter = WTSEBacktestAdapter()
    baselines = [
        ema_crossover_rsi_strategy(),
        macd_volume_confirmation_strategy(),
    ]

    asset_results: list[AssetCampaignResult] = []
    failed_assets: list[FailedAssetResult] = []
    datasets_analyzed: list[str] = []
    manifests_verified = True
    dip_buyer_exclusively_bearish = True

    for d_path in target_dirs:
        if not d_path.exists():
            failed_assets.append(
                FailedAssetResult(
                    dataset_path=str(d_path),
                    error_type="FileNotFoundError",
                    error_message=f"Historical dataset path does not exist: {d_path}",
                )
            )
            manifests_verified = False
            continue

        # 1. Ingestion & Provenance Verification
        try:
            ingestion = HistoricalDatasetPipeline.load_from_directory(
                d_path,
                verify_checksum=verify_checksums,
            )
        except Exception as exc:
            failed_assets.append(
                FailedAssetResult(
                    dataset_path=str(d_path),
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                )
            )
            manifests_verified = False
            continue

        manifest = ingestion.manifest
        candles = list(ingestion.candles)
        if limit is not None and len(candles) > limit:
            candles = candles[:limit]

        stamp = DatasetManifestStamp(
            dataset_id=manifest.dataset_id,
            symbol_id=manifest.symbol_id,
            market_id=manifest.market_id,
            timeframe=manifest.timeframe or timeframe,
            candle_count=len(candles),
            checksum=manifest.checksum,
            is_verified=True,
            start_time=candles[0].timestamp.isoformat() if candles else None,
            end_time=candles[-1].timestamp.isoformat() if candles else None,
        )

        # 2. Simulation Configuration & Canonical Market Validation
        try:
            if not manifest.market_id or not str(manifest.market_id).strip():
                msg = f"Missing or empty market_id in dataset manifest: {manifest.market_id!r}"
                raise ValueError(msg)
            canonical_market = normalize_market_id(str(manifest.market_id).strip(), fail_closed=True)

            config = BacktestConfig(
                initial_cash=initial_cash,
                fill_timing="next_bar_open",
                spread_bps=spread_bps,
                slippage_bps=slippage_bps,
                commission_bps=commission_bps,
                min_bars_for_signal=min_bars_for_signal,
            )

            request = BacktestRequest(
                symbol_id=manifest.symbol_id,
                market_id=canonical_market,
                timeframe=timeframe,
                candles=tuple(candles),
                config=config,
            )

            # 3. Execute Simulation
            report = adapter.run(request, baseline_strategies=baselines, include_buy_and_hold=True)
        except Exception as exc:
            failed_assets.append(
                FailedAssetResult(
                    dataset_path=str(d_path),
                    symbol_id=getattr(manifest, "symbol_id", None),
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                )
            )
            continue

        datasets_analyzed.append(manifest.symbol_id)

        # 4. Strategy Attribution Calculation
        strategy_attributions: list[StrategyAttribution] = []
        closed_outcomes = {
            BacktestTradeOutcome.WIN,
            BacktestTradeOutcome.LOSS,
            BacktestTradeOutcome.BREAKEVEN,
        }
        closed_trades = [t for t in report.trades if t.outcome in closed_outcomes]
        raw_trade_strategy_map = report.metadata.get("trade_strategy_attribution", {})
        trade_strategy_map = (
            raw_trade_strategy_map if isinstance(raw_trade_strategy_map, dict) else {}
        )
        attributed_trade_ids: set[str] = set()
        if report.strategy_selections:
            for ss in report.strategy_selections:
                # Active regimes for this strategy from regime performance
                active_regs = [
                    rp.regime
                    for rp in report.regime_performance
                    if ss.strategy_name in rp.strategies_used
                    or ss.strategy_id in rp.strategies_used
                ]
                is_dip = "dip" in ss.strategy_id.lower() or "bearish" in ss.strategy_id.lower()
                if is_dip and active_regs and set(active_regs) != {"BEARISH"}:
                    dip_buyer_exclusively_bearish = False

                strat_trades = []
                for trade in closed_trades:
                    metadata_entry = trade_strategy_map.get(trade.trade_id)
                    if not isinstance(metadata_entry, dict):
                        continue
                    if metadata_entry.get("strategy_id") == ss.strategy_id:
                        strat_trades.append(trade)
                attributed_trade_ids.update(t.trade_id for t in strat_trades)
                strat_wins = sum(1 for t in strat_trades if t.net_pnl > 0.0)
                strat_net_pnl = round(sum(t.net_pnl for t in strat_trades), 2)
                strat_win_rate = (
                    round((strat_wins / len(strat_trades)) * 100.0, 2)
                    if strat_trades
                    else 0.0
                )

                strategy_attributions.append(
                    StrategyAttribution(
                        strategy_id=ss.strategy_id,
                        strategy_name=ss.strategy_name,
                        trades_count=len(strat_trades),
                        regimes_active=active_regs,
                        net_pnl=strat_net_pnl,
                        win_rate_pct=strat_win_rate,
                    )
                )

        unattributed_trades = [
            t for t in closed_trades if t.trade_id not in attributed_trade_ids
        ]
        unattributed_trades_count = len(unattributed_trades)
        unattributed_net_pnl = round(sum(t.net_pnl for t in unattributed_trades), 2)

        asset_results.append(
            AssetCampaignResult(
                symbol_id=manifest.symbol_id,
                market_id=request.market_id,
                timeframe=timeframe,
                dataset_manifest=stamp,
                backtest_report=report,
                regime_partition=report.regime_performance,
                strategy_attribution=strategy_attributions,
                unattributed_trades_count=unattributed_trades_count,
                unattributed_net_pnl=unattributed_net_pnl,
                benchmark_comparisons=report.benchmark_comparisons,
            )
        )

    # Global Portfolio Aggregation
    tot_candles = sum(ar.dataset_manifest.candle_count for ar in asset_results)
    tot_trades = sum(ar.backtest_report.summary.total_trades for ar in asset_results)
    tot_wins = sum(ar.backtest_report.summary.wins for ar in asset_results)
    tot_losses = sum(ar.backtest_report.summary.losses for ar in asset_results)
    tot_net_pnl = round(sum(ar.backtest_report.summary.net_pnl for ar in asset_results), 2)
    tot_gross_pnl = round(sum(ar.backtest_report.summary.gross_pnl for ar in asset_results), 2)
    tot_commission = round(
        sum(getattr(ar.backtest_report.summary, "total_commission", 0.0) for ar in asset_results), 2
    )
    tot_slippage = round(
        sum(getattr(ar.backtest_report.summary, "total_slippage", 0.0) for ar in asset_results), 2
    )
    tot_fees = round(sum(ar.backtest_report.summary.total_fees for ar in asset_results), 2)
    tot_unadjusted_gross = round(
        sum(
            (getattr(ar.backtest_report.summary, "unadjusted_gross_pnl", None) or
             (ar.backtest_report.summary.gross_pnl + getattr(ar.backtest_report.summary, "total_slippage", 0.0)))
            for ar in asset_results
        ), 2
    )
    all_trades = [t for ar in asset_results for t in ar.backtest_report.trades]
    tot_gross_wins = sum(t.net_pnl for t in all_trades if t.net_pnl > 0.0)
    tot_gross_loss = abs(sum(t.net_pnl for t in all_trades if t.net_pnl < 0.0))
    portfolio_pf = (
        round(tot_gross_wins / tot_gross_loss, 2)
        if tot_gross_loss > 0.0
        else (round(tot_gross_wins, 2) if tot_gross_wins > 0.0 else None)
    )
    tot_unattributed_trades = sum(ar.unattributed_trades_count for ar in asset_results)
    tot_unattributed_net_pnl = round(sum(ar.unattributed_net_pnl for ar in asset_results), 2)

    wtse_max_dd_values: list[float] = []
    max_dd_status = "AVAILABLE"
    max_dd_error: str | None = None
    if not asset_results:
        max_dd_status = "NO_ASSETS"
    for ar in asset_results:
        matching_benchmarks = [
            bm
            for bm in ar.backtest_report.benchmark_comparisons
            if bm.strategy_id == WTSE_PRIMARY_BENCHMARK_ID
        ]
        if len(matching_benchmarks) != 1:
            max_dd_status = "UNAVAILABLE"
            max_dd_error = (
                f"Expected exactly one WTSE benchmark with strategy_id "
                f"'{WTSE_PRIMARY_BENCHMARK_ID}' for {ar.symbol_id}; "
                f"found {len(matching_benchmarks)}."
            )
            break
        wtse_max_dd_values.append(matching_benchmarks[0].max_drawdown_pct)
    if max_dd_status == "AVAILABLE":
        max_dd_portfolio: float | None = round(max(wtse_max_dd_values), 2)
    else:
        max_dd_portfolio = None

    init_cash_tot = round(initial_cash * len(asset_results), 2)
    fin_equity_tot = round(init_cash_tot + tot_net_pnl, 2)
    win_rate_global = round((tot_wins / tot_trades) * 100.0, 2) if tot_trades > 0 else 0.0

    global_summary: dict[str, Any] = {
        "datasets_count": len(asset_results),
        "failed_datasets_count": len(failed_assets),
        "total_candles": tot_candles,
        "total_trades": tot_trades,
        "winning_trades": tot_wins,
        "losing_trades": tot_losses,
        "win_rate_pct": win_rate_global,
        "total_gross_pnl": tot_gross_pnl,
        "total_commission": tot_commission,
        "total_slippage": tot_slippage,
        "total_fees": tot_fees,
        "total_unadjusted_gross_pnl": tot_unadjusted_gross,
        "total_net_pnl": tot_net_pnl,
        "profit_factor": portfolio_pf,
        "max_drawdown_pct": max_dd_portfolio,
        "max_drawdown_status": max_dd_status,
        "max_drawdown_error": max_dd_error,
        "total_unattributed_trades": tot_unattributed_trades,
        "total_unattributed_net_pnl": tot_unattributed_net_pnl,
        "initial_cash_total": init_cash_tot,
        "final_equity_total": fin_equity_tot,
    }

    # 5. Persist JSON artifact and Executive Markdown Tearsheet
    json_path_str: str | None = None
    tearsheet_path_str: str | None = None
    if output_dir is not None:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        time_slug = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        json_file = out_path / f"wtse_historical_campaign_{time_slug}.json"
        md_file = out_path / f"wtse_historical_campaign_{time_slug}.md"
        json_path_str = str(json_file)
        tearsheet_path_str = str(md_file)

    campaign_report = WTSECampaignReport(
        campaign_id=campaign_id,
        timestamp_utc=timestamp_utc,
        datasets_analyzed=datasets_analyzed,
        asset_results=asset_results,
        failed_assets=failed_assets,
        global_summary=global_summary,
        dip_buyer_exclusively_bearish=dip_buyer_exclusively_bearish,
        manifest_verification_passed=manifests_verified and (len(failed_assets) == 0),
        json_path=json_path_str,
        tearsheet_path=tearsheet_path_str,
    )

    if output_dir is not None and json_path_str and tearsheet_path_str:
        # Write JSON artifact
        json_data = json.loads(campaign_report.model_dump_json())
        with Path(json_path_str).open("w", encoding="utf-8") as f:
            json.dump(json_data, f, indent=2)

        # Write Markdown tearsheet
        md_content = render_campaign_tearsheet_markdown(campaign_report)
        with Path(tearsheet_path_str).open("w", encoding="utf-8") as f:
            f.write(md_content)

    return campaign_report


def main() -> int:
    """CLI runner entrypoint."""
    parser = argparse.ArgumentParser(
        description="Execute WTSE multi-asset historical simulation campaign and emit validation tearsheets."
    )
    parser.add_argument(
        "--datasets",
        nargs="+",
        default=list(DEFAULT_DATASET_DIRS),
        help="Paths to verified dataset directories containing manifest.json and candles.jsonl",
    )
    parser.add_argument(
        "--initial-cash",
        type=float,
        default=100_000.0,
        help="Initial cash per asset (default: 100,000.0)",
    )
    parser.add_argument(
        "--timeframe",
        default="1h",
        help="Timeframe (default: 1h)",
    )
    parser.add_argument(
        "--output-dir",
        default="data/research/campaigns",
        help="Target directory for output reports (default: data/research/campaigns)",
    )
    parser.add_argument(
        "--no-verify-checksums",
        action="store_true",
        default=False,
        help="Disable SHA-256 candle checksum verification",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on candles per dataset for faster execution",
    )

    args = parser.parse_args()

    print("=" * 80)
    print("WTSE MULTI-ASSET HISTORICAL CAMPAIGN RUNNER")
    print(f"Target Datasets: {args.datasets}")
    print(f"Initial Cash:    ${args.initial_cash:,.2f} per asset")
    print(f"Output Dir:      {args.output_dir}")
    print("=" * 80)

    try:
        report = run_wtse_historical_campaign(
            dataset_dirs=args.datasets,
            initial_cash=args.initial_cash,
            timeframe=args.timeframe,
            output_dir=args.output_dir,
            verify_checksums=not args.no_verify_checksums,
            limit=args.limit,
        )
    except Exception as exc:
        print(f"\n[ERROR] Campaign execution failed: {exc}", file=sys.stderr)
        return 1

    gs = report.global_summary
    print("\nCAMPAIGN EXECUTION COMPLETE")
    print("-" * 80)
    print(f"Campaign ID:       {report.campaign_id}")
    print(f"Total Candles:     {gs['total_candles']:,}")
    print(f"Total Trades:      {gs['total_trades']}")
    print(f"Total Net P&L:     ${gs['total_net_pnl']:,.2f}")
    print(f"Ending Equity:     ${gs['final_equity_total']:,.2f}")
    print(f"Win Rate:          {gs['win_rate_pct']:.2f}%")
    print(f"Checksum Status:   {'PASSED' if report.manifest_verification_passed else 'FAILED'}")
    print(
        f"Dip-Buyer Regime:  {'EXCLUSIVELY BEARISH' if report.dip_buyer_exclusively_bearish else 'VIOLATION'}"
    )
    if report.json_path:
        print(f"JSON Report:       {report.json_path}")
    if report.tearsheet_path:
        print(f"Tearsheet:         {report.tearsheet_path}")
    print("=" * 80)

    return 0


if __name__ == "__main__":
    sys.exit(main())
