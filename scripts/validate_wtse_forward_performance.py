"""On-demand CLI script for WTSE Forward Paper-Trading Performance Validation (Sprint-015 / Sprint-016).

Evaluates durable stores for forward paper trading and prediction validation:
- Computes annualized Sharpe, Sortino, Calmar, Expectancy, and Win Rate.
- Computes execution friction breakdown (slippage drag, commission, spread).
- Computes empirical prediction calibration and Brier score.
- Reconciles multi-strategy performance attribution.
- Evaluates quantitative performance acceptance gates.
- Resolves benchmark asset candles and computes Alpha, Beta, Correlation, Tracking Error.
- Emits structured JSON summary and formatted Markdown tearsheet.
- Strictly non-mutating and safe: LIVE_TRADING_ENABLED=False invariant.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any

# Ensure repository root is on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.runtime import resolve_wtse_candles
from config.settings import get_settings
from market_data.models.candle import Candle
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.engine.file_store import FilePredictionValidationStore
from winning_trader.reporting.performance_validation import (
    WTSEPerformanceValidationReport,
    compute_performance_validation_report,
)

logger = logging.getLogger("validate_wtse_forward_performance")


def render_markdown_tearsheet(report: WTSEPerformanceValidationReport) -> str:
    """Render comprehensive Markdown performance validation tearsheet."""
    r = report.risk_adjusted_metrics
    f = report.friction_analysis
    g = report.gates
    c = report.prediction_calibration
    b = report.benchmark_comparison

    md = [
        "# WTSE Forward Paper-Trading Performance Validation Report",
        "",
        f"**Generated As Of:** `{report.as_of.isoformat()}`  ",
        f"**Overall Gate Verdict:** **`{g.overall_verdict}`**",
        "",
        "---",
        "",
        "## 1. Risk-Adjusted Return Profile",
        "",
        "| Metric | Value | Threshold / Notes |",
        "|---|---|---|",
        f"| **Annualized Sharpe Ratio** | `{r.annualized_sharpe:.4f}` | > 1.0 target |",
        f"| **Sortino Ratio** | `{r.sortino_ratio:.4f}` | Downside risk adjusted |",
        f"| **Calmar Ratio** | `{r.calmar_ratio:.4f}` | Annualized return / Max DD |",
        f"| **Win Rate** | `{r.win_rate * 100.0:.2f}%` | Gate: ≥ 40% |",
        f"| **Profit Factor** | `{r.profit_factor:.2f}` | Gate: ≥ 1.0 |",
        f"| **Payoff Ratio** | `{r.payoff_ratio:.2f}` | Avg Win / Avg Loss |",
        f"| **Trade Expectancy** | `${r.trade_expectancy:.2f}` | Mathematical expectancy per trade |",
        f"| **Maximum Drawdown** | `{r.max_drawdown_pct * 100.0:.2f}%` | Gate: ≤ 20% |",
        f"| **Total Net Return** | `{r.total_return_pct * 100.0:.2f}%` | Cumulative forward return |",
        "",
    ]

    if b is not None:
        md.extend([
            "---",
            "",
            f"## 1.1 Benchmark Comparative Analytics (`{b.benchmark_symbol}`)",
            "",
            "| Metric | Value | Description |",
            "|---|---|---|",
            f"| **Benchmark Total Return** | `{b.benchmark_total_return * 100.0:.2f}%` | Buy-and-hold benchmark return |",
            f"| **Strategy Total Return** | `{b.strategy_total_return * 100.0:.2f}%` | Strategy cumulative net return |",
            f"| **Excess Return** | `{b.excess_return * 100.0:.2f}%` | Strategy return minus benchmark return |",
            f"| **Beta** | `{b.beta:.4f}` | Systematic market sensitivity |",
            f"| **Annualized Alpha** | `{b.alpha * 100.0:.2f}%` | Jensen's Alpha (annualized excess return) |",
            f"| **Pearson Correlation** | `{b.correlation:.4f}` | Correlation with benchmark returns |",
            f"| **Tracking Error** | `{b.tracking_error * 100.0:.2f}%` | Annualized volatility of excess returns |",
            f"| **Information Ratio** | `{b.information_ratio:.4f}` | Excess return / Tracking error |",
            "",
        ])

    md.extend([
        "---",
        "",
        "## 2. Execution Friction & Cost Breakdown",
        "",
        "| Friction Component | Dollar Amount | Per Trade | Ratio to Gross Profit |",
        "|---|---|---|---|",
        f"| **Gross Realized PnL** | `${f.gross_realized_pnl:,.2f}` | — | Baseline |",
        f"| **Realized Slippage Drag** | `${f.total_slippage:,.2f}` | `${f.avg_slippage_per_trade:.2f}` | — |",
        f"| **Commission & Fees** | `${f.total_commission:,.2f}` | `${f.avg_commission_per_trade:.2f}` | — |",
        f"| **Bid-Ask Spread Cost** | `${f.total_spread_cost:,.2f}` | — | — |",
        f"| **Total Friction Drag** | `${f.total_friction:,.2f}` | `${f.avg_friction_per_trade:.2f}` | `{f.friction_ratio * 100.0:.2f}%` (Gate: ≤ 35%) |",
        f"| **Net Realized PnL** | `${f.net_realized_pnl:,.2f}` | — | Net realized outcome |",
        "",
        "---",
        "",
        "## 3. Directional Prediction Calibration Scorecard",
        "",
    ])

    if c and c.validated_count > 0:
        md.extend([
            f"- **Total Forward Predictions:** `{c.total_predictions}`",
            f"- **Validated Horizons:** `{c.validated_count}` (`{c.correct_count}` correct / `{c.incorrect_count}` incorrect)",
            f"- **Directional Accuracy:** `{c.overall_accuracy * 100.0:.2f}%`",
            f"- **Overall Brier Score:** `{c.overall_brier_score:.4f}` (Gate: ≤ 0.35)",
            f"- **Expected Calibration Error (ECE):** `{c.expected_calibration_error:.4f}`",
            "",
            "### Horizon Breakdown",
            "",
            "| Horizon | Total | Validated | Correct | Accuracy | Brier Score | Avg Conf |",
            "|---|---|---|---|---|---|---|",
        ])
        for h, hp in c.horizons.items():
            md.append(
                f"| `{hp.horizon}` | `{hp.total}` | `{hp.validated}` | `{hp.correct}` | `{hp.accuracy * 100.0:.1f}%` | `{hp.brier_score:.4f}` | `{hp.avg_confidence:.2f}` |"
            )
        md.append("")
        md.extend([
            "### Confidence Reliability Deciles",
            "",
            "| Bin | Predictions | Accuracy | Mean Confidence | Calibration Gap |",
            "|---|---|---|---|---|",
        ])
        for d in c.calibration_deciles:
            if d.total_predictions > 0:
                md.append(
                    f"| `{d.decile_label}` | `{d.total_predictions}` | `{d.empirical_accuracy * 100.0:.1f}%` | `{d.mean_predicted_confidence * 100.0:.1f}%` | `{d.calibration_error * 100.0:.2f}%` |"
                )
        md.append("")
    else:
        md.extend([
            "_No expired or validated multi-horizon predictions recorded yet._",
            "",
        ])

    md.extend([
        "---",
        "",
        "## 4. Multi-Strategy Performance Attribution",
        "",
    ])

    if report.strategy_report and report.strategy_report.strategies:
        md.extend([
            "| Strategy ID | Strategy Name | Trades | Win Rate | Gross Profit | Gross Loss | Net PnL | Profit Factor | Max DD |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for s in report.strategy_report.strategies:
            md.append(
                f"| `{s.strategy_id}` | {s.strategy_name} | `{s.total_trades}` | `{s.win_rate * 100.0:.1f}%` | `${s.gross_profit:,.2f}` | `${s.gross_loss:,.2f}` | `${s.net_realized_pnl:,.2f}` | `{s.profit_factor:.2f}` | `{s.max_drawdown_pct * 100.0:.2f}%` |"
            )
        if report.strategy_report.unattributed:
            u = report.strategy_report.unattributed
            md.append(
                f"| `UNATTRIBUTED` | Unattributed Trades | `{u.total_trades}` | `{u.win_rate * 100.0:.1f}%` | `${u.gross_profit:,.2f}` | `${u.gross_loss:,.2f}` | `${u.net_realized_pnl:,.2f}` | `{u.profit_factor:.2f}` | `{u.max_drawdown_pct * 100.0:.2f}%` |"
            )
        md.append("")
    else:
        md.extend([
            "_Zero closed trades recorded in paper trading store._",
            "",
        ])

    md.extend([
        "---",
        "",
        "## 5. Performance Validation Acceptance Gates",
        "",
        "| Gate | Requirement | Status |",
        "|---|---|---|",
        f"| **Minimum Trades Gate** | Realized trades ≥ 1 | {'`PASS`' if g.min_trades_met else '`FAIL` (Zero trades)'} |",
        f"| **Win Rate Gate** | Win rate ≥ 40% | {'`PASS`' if g.win_rate_gate else '`FAIL`'} |",
        f"| **Profit Factor Gate** | Profit factor ≥ 1.0 | {'`PASS`' if g.profit_factor_gate else '`FAIL`'} |",
        f"| **Maximum Drawdown Gate** | Max Drawdown ≤ 20% | {'`PASS`' if g.max_drawdown_gate else '`FAIL`'} |",
        f"| **Brier Score Gate** | Calibration Brier score ≤ 0.35 | {'`PASS`' if g.brier_score_gate else '`FAIL`'} |",
        f"| **Friction Drag Gate** | Total friction ≤ 35% of gross profits | {'`PASS`' if g.friction_ratio_gate else '`FAIL`'} |",
        "",
        f"**Final Platform Verdict:** **`{g.overall_verdict}`**",
        "",
    ])

    return "\n".join(md)


def main() -> int:
    """CLI entry point for performance validation tearsheet generation."""
    parser = argparse.ArgumentParser(
        description="WTSE Forward Paper-Trading Performance Validation & Calibration CLI"
    )
    parser.add_argument(
        "--paper-dir",
        type=str,
        default=None,
        help="Path to paper trading store directory (defaults to PAPER_TRADING_STORAGE_DIR or data/paper_trading)",
    )
    parser.add_argument(
        "--validation-dir",
        type=str,
        default=None,
        help="Path to prediction validation store directory (defaults to PREDICTION_VALIDATION_STORAGE_DIR or data/prediction_validation)",
    )
    parser.add_argument(
        "--initial-equity",
        type=float,
        default=100_000.0,
        help="Initial capital baseline for equity curve calculations (default 100,000.0)",
    )
    parser.add_argument(
        "--benchmark-symbol",
        type=str,
        default=None,
        help="Optional benchmark asset symbol (e.g. BTC/USDT, SYS.KA) for comparative Alpha/Beta analytics",
    )
    parser.add_argument(
        "--benchmark-market",
        type=str,
        default="binance_spot",
        help="Market identifier for benchmark asset (default: binance_spot)",
    )
    parser.add_argument(
        "--output-json",
        type=str,
        default=None,
        help="Optional path to write structured JSON validation tearsheet",
    )
    parser.add_argument(
        "--output-markdown",
        type=str,
        default=None,
        help="Optional path to write formatted Markdown validation tearsheet",
    )
    args = parser.parse_args()

    # 1. Safety invariant
    settings = get_settings()
    if getattr(settings, "live_trading_enabled", False):
        raise RuntimeError(
            "FATAL SAFETY INVARIANT VIOLATION: live_trading_enabled is True. "
            "Forward performance validation can only be executed in paper trading mode."
        )

    # 2. Resolve storage directories
    paper_path = Path(
        args.paper_dir
        or os.getenv("PAPER_TRADING_STORAGE_DIR", "data/paper_trading")
    ).resolve()

    val_path = Path(
        args.validation_dir
        or os.getenv("PREDICTION_VALIDATION_STORAGE_DIR", "data/prediction_validation")
    ).resolve()

    p_store = FilePaperTradingStore(base_dir=paper_path) if paper_path.exists() else None
    v_store = FilePredictionValidationStore(base_dir=val_path) if val_path.exists() else None

    # 3. Resolve benchmark candles if requested
    bench_candles: tuple[Any, ...] = ()
    if args.benchmark_symbol:
        try:
            bench_candles = resolve_wtse_candles(
                symbol=args.benchmark_symbol,
                market=args.benchmark_market,
                timeframe="1h",
                limit=100,
            )
            if bench_candles:
                logger.info("Resolved %d benchmark candles for %s", len(bench_candles), args.benchmark_symbol)
        except Exception as exc:
            logger.warning("Benchmark candle resolution failed for %s: %s", args.benchmark_symbol, exc)
            bench_candles = ()

    # 4. Compute report
    report = compute_performance_validation_report(
        paper_store=p_store,
        validation_store=v_store,
        benchmark_candles=bench_candles if bench_candles else None,
        initial_equity=args.initial_equity,
    )

    # 5. Generate tearsheets
    md_content = render_markdown_tearsheet(report)
    json_content = report.model_dump_json(indent=2)

    # Console display
    print("=" * 72)
    print("  WTSE FORWARD PAPER-TRADING PERFORMANCE VALIDATION TEARSHEET")
    print("=" * 72)
    print(f" As of:          {report.as_of.isoformat()}")
    print(f" Overall Verdict: {report.gates.overall_verdict}")
    print("-" * 72)
    r = report.risk_adjusted_metrics
    print(f" Sharpe Ratio:   {r.annualized_sharpe:.4f}  | Sortino Ratio: {r.sortino_ratio:.4f}")
    print(f" Win Rate:       {r.win_rate * 100.0:.2f}%     | Profit Factor: {r.profit_factor:.2f}")
    print(f" Max Drawdown:   {r.max_drawdown_pct * 100.0:.2f}%     | Expectancy:    ${r.trade_expectancy:.2f}")
    if report.benchmark_comparison:
        b = report.benchmark_comparison
        print("-" * 72)
        print(f" Benchmark:      {b.benchmark_symbol} | Beta: {b.beta:.4f} | Alpha: {b.alpha * 100.0:.2f}%")
        print(f" Excess Return:  {b.excess_return * 100.0:.2f}% | Correlation: {b.correlation:.4f} | Info Ratio: {b.information_ratio:.4f}")
    print("-" * 72)
    f = report.friction_analysis
    print(f" Gross PnL:      ${f.gross_realized_pnl:,.2f} | Net Realized:  ${f.net_realized_pnl:,.2f}")
    print(f" Total Friction: ${f.total_friction:,.2f} | Drag Ratio:    {f.friction_ratio * 100.0:.2f}%")
    print("=" * 72)

    # File export
    if args.output_json:
        out_j = Path(args.output_json).resolve()
        out_j.parent.mkdir(parents=True, exist_ok=True)
        out_j.write_text(json_content, encoding="utf-8")
        print(f"[OK] Wrote JSON report to: {out_j}")

    if args.output_markdown:
        out_m = Path(args.output_markdown).resolve()
        out_m.parent.mkdir(parents=True, exist_ok=True)
        out_m.write_text(md_content, encoding="utf-8")
        print(f"[OK] Wrote Markdown tearsheet to: {out_m}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
