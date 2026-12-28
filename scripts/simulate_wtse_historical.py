"""CLI runner for deterministic historical WTSE backtesting and benchmark simulation."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtesting.contracts.config import BacktestConfig
from backtesting.contracts.request import BacktestRequest
from market_data.models.candle import Candle
from strategy_builder.examples import (
    ema_crossover_rsi_strategy,
    macd_volume_confirmation_strategy,
)
from winning_trader.adapters.backtesting import WTSEBacktestAdapter


def load_candles_from_jsonl(file_path: Path, limit: int | None = None) -> list[Candle]:
    """Load chronological candles from a JSONL file."""
    candles: list[Candle] = []
    with file_path.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            ts = datetime.fromisoformat(data["timestamp"])
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            candle = Candle(
                record_id=data.get("record_id", f"c-{idx}"),
                dataset_id=data.get("dataset_id", "crypto:binance"),
                symbol_id=data.get("symbol_id", "BTC/USDT"),
                timestamp=ts,
                open=float(data["open"]),
                high=float(data["high"]),
                low=float(data["low"]),
                close=float(data["close"]),
                volume=float(data["volume"]),
            )
            candles.append(candle)
            if limit is not None and len(candles) >= limit:
                break
    candles.sort(key=lambda c: c.timestamp)
    return candles


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run deterministic historical backtest simulation of WinningTraderEngine."
    )
    parser.add_argument("--symbol", default="BTC/USDT", help="Symbol ID (default: BTC/USDT)")
    parser.add_argument("--market", default="crypto:binance", help="Market ID (default: crypto:binance)")
    parser.add_argument("--timeframe", default="1h", help="Timeframe (default: 1h)")
    parser.add_argument(
        "--data-path",
        default="data/research/crypto/BTC_USDT_1h/candles.jsonl",
        help="Path to JSONL candles file",
    )
    parser.add_argument("--initial-cash", type=float, default=100_000.0, help="Initial cash balance")
    parser.add_argument("--limit", type=int, default=None, help="Optional maximum candles to load")
    parser.add_argument("--output", type=str, default=None, help="Optional output JSON report path")

    args = parser.parse_args()

    data_file = Path(args.data_path)
    if not data_file.exists():
        print(f"Error: Data file not found: {data_file}", file=sys.stderr)
        return 1

    print(f"Loading candles from {data_file}...")
    candles = load_candles_from_jsonl(data_file, limit=args.limit)
    print(f"Loaded {len(candles)} chronological candles ({candles[0].timestamp} to {candles[-1].timestamp}).")

    config = BacktestConfig(
        initial_cash=args.initial_cash,
        fill_timing="next_bar_open",
        spread_bps=5.0,
        slippage_bps=5.0,
        commission_bps=10.0,
        min_bars_for_signal=35,
    )

    request = BacktestRequest(
        symbol_id=args.symbol,
        market_id=args.market,
        timeframe=args.timeframe,
        candles=tuple(candles),
        config=config,
    )

    baselines = [
        ema_crossover_rsi_strategy(),
        macd_volume_confirmation_strategy(),
    ]

    print("Running WTSE historical backtest simulation...")
    adapter = WTSEBacktestAdapter()
    report = adapter.run(request, baseline_strategies=baselines, include_buy_and_hold=True)

    print("\n" + "=" * 78)
    print(f"WTSE HISTORICAL SIMULATION REPORT — {args.symbol} ({args.timeframe})")
    print("=" * 78)
    print(f"Total Candles Replayed: {report.total_candles}")
    print(f"Initial Cash:           ${config.initial_cash:,.2f}")
    print(f"Final Equity:           ${report.summary.final_equity:,.2f}")
    print(f"Net PnL:                ${report.summary.net_pnl:,.2f}")
    win_rate = (report.summary.win_rate or 0.0) * 100.0
    max_dd = (report.summary.max_drawdown or 0.0) * 100.0
    print(f"Total Trades:           {report.summary.total_trades}")
    print(f"Win Rate:               {win_rate:.2f}% ({report.summary.wins}W / {report.summary.losses}L)")
    print(f"Max Drawdown:           {max_dd:.2f}%")
    print(f"Profit Factor:          {report.summary.profit_factor or 'N/A'}")

    print("\n--- Market Regime Occupancy ---")
    for ro in report.regime_occupancy:
        print(f"  {ro.regime:<16} : {ro.bars_count:>5} bars ({ro.percentage:>5.1f}%)")

    print("\n--- Strategy Selection Distribution ---")
    if report.strategy_selections:
        for ss in report.strategy_selections:
            print(f"  {ss.strategy_name:<36} : {ss.signals_count:>4} signals ({ss.percentage:>5.1f}%)")
    else:
        print("  None (no trade signals emitted)")

    print("\n--- Factor Attribution ---")
    fa = report.factor_attribution
    print(f"  Winning Trades: {fa.winning_trades_count} (Avg Score: {fa.avg_composite_score_wins:.4f})")
    print(f"  Losing Trades:  {fa.losing_trades_count} (Avg Score: {fa.avg_composite_score_losses:.4f})")
    if fa.avg_components_wins:
        print("  Win Components:  " + ", ".join(f"{k}={v:.3f}" for k, v in fa.avg_components_wins.items()))
    if fa.avg_components_losses:
        print("  Loss Components: " + ", ".join(f"{k}={v:.3f}" for k, v in fa.avg_components_losses.items()))

    print("\n--- Comparative Benchmarking ---")
    print(f"{'Strategy':<38} | {'Trades':<6} | {'Win%':<6} | {'Net PnL':<12} | {'MaxDD%':<7} | {'ProfitFactor':<12}")
    print("-" * 92)
    for bm in report.benchmark_comparisons:
        pf_str = f"{bm.profit_factor:.2f}" if bm.profit_factor is not None else "N/A"
        print(
            f"{bm.strategy_name:<38} | {bm.total_trades:<6} | {bm.win_rate_pct:<6.1f} | "
            f"${bm.net_pnl:<11,.2f} | {bm.max_drawdown_pct:<6.2f}% | {pf_str:<12}"
        )
    print("=" * 78 + "\n")

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        print(f"Report saved to {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
