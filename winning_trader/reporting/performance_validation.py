"""Strictly read-only WTSE forward paper-trading performance validation & calibration service (Sprint-015).

Provides deterministic computation of:
1. Risk-adjusted return analytics:
   - Annualized Sharpe Ratio
   - Downside Sortino Ratio
   - Calmar Ratio / Drawdown Recovery
   - Trade Expectancy & Payoff Ratio
2. Benchmark comparative analytics:
   - Alpha, Beta, Pearson Correlation against benchmark asset
   - Tracking Error and Information Ratio
3. Execution friction audit:
   - Realized slippage, spread, and commission drag
   - Friction ratio relative to gross profits
4. Multi-horizon prediction calibration:
   - Brier score, directional accuracy, log loss rollup
   - Confidence decile binning and calibration curve metrics
5. Overall performance validation tearsheet synthesis from durable stores
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
import math
from typing import Any

from pydantic import Field

from market_data.models.candle import Candle
from models.common import PlatformModel, UTCDateTime, utc_now
from paper_trading.contracts.ledger import PnLLedgerEntry
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.file_store import FilePredictionValidationStore
from winning_trader.reporting.strategy_performance import (
    MultiStrategyPerformanceReport,
    compute_strategy_performance_summary,
)


# -----------------------------------------------------------------------------
# Math Utility Helpers
# -----------------------------------------------------------------------------


def compute_annualized_sharpe(
    returns: Sequence[float],
    risk_free_rate: float = 0.0,
    periods_per_year: int = 252,
) -> float:
    """Compute annualized Sharpe ratio from a sequence of periodic returns.

    Returns 0.0 if fewer than 2 periods or standard deviation is zero.
    """
    if len(returns) < 2:
        return 0.0

    n = len(returns)
    mean_ret = sum(returns) / n
    var = sum((r - mean_ret) ** 2 for r in returns) / (n - 1)
    std = math.sqrt(var)

    if std <= 1e-12:
        return 0.0

    rf_period = risk_free_rate / periods_per_year
    excess_ret = mean_ret - rf_period
    sharpe = (excess_ret / std) * math.sqrt(periods_per_year)
    return round(sharpe, 4)


def compute_sortino_ratio(
    returns: Sequence[float],
    target_return: float = 0.0,
    periods_per_year: int = 252,
) -> float:
    """Compute annualized Sortino ratio evaluating downside deviation below target return.

    Returns 0.0 if fewer than 2 periods or downside deviation is zero with non-positive mean.
    Returns 999.99 if downside deviation is zero and mean excess return is positive.
    """
    if len(returns) < 2:
        return 0.0

    n = len(returns)
    mean_ret = sum(returns) / n
    target_period = target_return / periods_per_year
    excess_ret = mean_ret - target_period

    downside_sq_sum = sum(min(0.0, r - target_period) ** 2 for r in returns)
    downside_std = math.sqrt(downside_sq_sum / n)

    if downside_std <= 1e-12:
        return 999.99 if excess_ret > 0.0 else 0.0

    sortino = (excess_ret / downside_std) * math.sqrt(periods_per_year)
    return round(sortino, 4)


def compute_calmar_ratio(annualized_return: float, max_drawdown_pct: float) -> float:
    """Compute Calmar ratio as annualized return divided by maximum drawdown percentage.

    If max_drawdown_pct is zero: returns 999.99 if annualized return is positive, else 0.0.
    """
    dd = abs(max_drawdown_pct)
    if dd <= 1e-12:
        return 999.99 if annualized_return > 0.0 else 0.0

    calmar = annualized_return / dd
    return round(calmar, 4)


def compute_trade_expectancy(win_rate: float, avg_win: float, avg_loss: float) -> float:
    """Compute mathematical expectancy per trade in base units.

    Formula: (win_rate * avg_win) - ((1.0 - win_rate) * abs(avg_loss))
    """
    loss = abs(avg_loss)
    expectancy = (win_rate * avg_win) - ((1.0 - win_rate) * loss)
    return round(expectancy, 4)


# -----------------------------------------------------------------------------
# Benchmark Comparison
# -----------------------------------------------------------------------------


class BenchmarkComparisonResult(PlatformModel):
    """Comparative performance metrics against a benchmark series."""

    benchmark_symbol: str = "BENCHMARK"
    strategy_total_return: float = 0.0
    benchmark_total_return: float = 0.0
    excess_return: float = 0.0
    beta: float = 0.0
    alpha: float = 0.0
    correlation: float = 0.0
    tracking_error: float = 0.0
    information_ratio: float = 0.0


def compute_benchmark_comparison(
    strategy_returns: Sequence[float],
    benchmark_returns: Sequence[float],
    risk_free_rate: float = 0.0,
    periods_per_year: int = 252,
    benchmark_symbol: str = "BENCHMARK",
) -> BenchmarkComparisonResult:
    """Compute Alpha, Beta, Correlation, Tracking Error, and Information Ratio."""
    n = min(len(strategy_returns), len(benchmark_returns))
    if n < 2:
        s_ret = sum(strategy_returns) if strategy_returns else 0.0
        b_ret = sum(benchmark_returns) if benchmark_returns else 0.0
        return BenchmarkComparisonResult(
            benchmark_symbol=benchmark_symbol,
            strategy_total_return=round(s_ret, 4),
            benchmark_total_return=round(b_ret, 4),
            excess_return=round(s_ret - b_ret, 4),
        )

    s_slice = list(strategy_returns[:n])
    b_slice = list(benchmark_returns[:n])

    s_mean = sum(s_slice) / n
    b_mean = sum(b_slice) / n

    cov = sum((s_slice[i] - s_mean) * (b_slice[i] - b_mean) for i in range(n)) / (n - 1)
    b_var = sum((b - b_mean) ** 2 for b in b_slice) / (n - 1)
    s_var = sum((s - s_mean) ** 2 for s in s_slice) / (n - 1)

    beta = (cov / b_var) if b_var > 1e-12 else 0.0

    # Annualized Alpha (Jensen's Alpha)
    s_ann = s_mean * periods_per_year
    b_ann = b_mean * periods_per_year
    alpha = s_ann - (risk_free_rate + beta * (b_ann - risk_free_rate))

    # Pearson correlation
    denom = math.sqrt(s_var) * math.sqrt(b_var)
    corr = (cov / denom) if denom > 1e-12 else 0.0

    # Tracking error & Information Ratio
    diffs = [s_slice[i] - b_slice[i] for i in range(n)]
    diff_mean = sum(diffs) / n
    diff_var = sum((d - diff_mean) ** 2 for d in diffs) / (n - 1)
    tracking_error = math.sqrt(diff_var) * math.sqrt(periods_per_year)
    info_ratio = (
        ((s_ann - b_ann) / tracking_error)
        if tracking_error > 1e-12
        else 0.0
    )

    s_total = math.prod(1.0 + r for r in s_slice) - 1.0
    b_total = math.prod(1.0 + r for r in b_slice) - 1.0

    return BenchmarkComparisonResult(
        benchmark_symbol=benchmark_symbol,
        strategy_total_return=round(s_total, 4),
        benchmark_total_return=round(b_total, 4),
        excess_return=round(s_total - b_total, 4),
        beta=round(beta, 4),
        alpha=round(alpha, 4),
        correlation=round(corr, 4),
        tracking_error=round(tracking_error, 4),
        information_ratio=round(info_ratio, 4),
    )


# -----------------------------------------------------------------------------
# Friction Analysis
# -----------------------------------------------------------------------------


class FrictionAnalysisResult(PlatformModel):
    """Audit breakdown of execution frictions (slippage, spread, fees)."""

    total_trades: int = 0
    gross_realized_pnl: float = 0.0
    net_realized_pnl: float = 0.0
    total_slippage: float = 0.0
    total_commission: float = 0.0
    total_spread_cost: float = 0.0
    total_friction: float = 0.0
    friction_ratio: float = 0.0
    avg_slippage_per_trade: float = 0.0
    avg_commission_per_trade: float = 0.0
    avg_friction_per_trade: float = 0.0


def compute_friction_analysis(
    pnl_entries: Sequence[Any],
    fills: Sequence[Any] = (),
) -> FrictionAnalysisResult:
    """Compute realized transaction cost and execution friction breakdown."""
    realized_pnls = [p for p in pnl_entries if getattr(p, "realized_pnl", 0.0) != 0.0]
    total_trades = len(realized_pnls)
    net_pnl = sum(getattr(p, "realized_pnl", 0.0) for p in realized_pnls)

    total_slippage = sum(getattr(f, "slippage", 0.0) for f in fills)
    total_commission = sum(getattr(f, "commission", 0.0) for f in fills)
    total_spread = sum(getattr(f, "spread", 0.0) for f in fills)

    # Fallback to pnl entry fields if fills list is empty
    if not fills:
        total_slippage = sum(getattr(p, "slippage", 0.0) for p in pnl_entries)
        total_commission = sum(getattr(p, "commission", 0.0) for p in pnl_entries)

    total_friction = total_slippage + total_commission + total_spread
    gross_pnl = net_pnl + total_friction

    # Friction ratio relative to gross profits (if positive)
    gross_profit = sum(p.realized_pnl for p in realized_pnls if p.realized_pnl > 0.0)
    friction_ratio = (
        round(total_friction / gross_profit, 4)
        if gross_profit > 1e-12
        else 0.0
    )

    avg_slip = (total_slippage / total_trades) if total_trades > 0 else 0.0
    avg_comm = (total_commission / total_trades) if total_trades > 0 else 0.0
    avg_fric = (total_friction / total_trades) if total_trades > 0 else 0.0

    return FrictionAnalysisResult(
        total_trades=total_trades,
        gross_realized_pnl=round(gross_pnl, 2),
        net_realized_pnl=round(net_pnl, 2),
        total_slippage=round(total_slippage, 2),
        total_commission=round(total_commission, 2),
        total_spread_cost=round(total_spread, 2),
        total_friction=round(total_friction, 2),
        friction_ratio=friction_ratio,
        avg_slippage_per_trade=round(avg_slip, 4),
        avg_commission_per_trade=round(avg_comm, 4),
        avg_friction_per_trade=round(avg_fric, 4),
    )


# -----------------------------------------------------------------------------
# Empirical Prediction Calibration
# -----------------------------------------------------------------------------


class ConfidenceDecileBin(PlatformModel):
    """Reliability decile evaluating confidence calibration."""

    decile_label: str
    total_predictions: int = 0
    correct_predictions: int = 0
    empirical_accuracy: float = 0.0
    mean_predicted_confidence: float = 0.0
    calibration_error: float = 0.0


class HorizonPerformance(PlatformModel):
    """Scorecard performance metrics by prediction horizon."""

    horizon: str
    total: int = 0
    validated: int = 0
    correct: int = 0
    incorrect: int = 0
    accuracy: float = 0.0
    brier_score: float = 0.0
    avg_confidence: float = 0.0


class ScorecardCalibrationResult(PlatformModel):
    """Multi-horizon prediction calibration and reliability metrics."""

    total_predictions: int = 0
    validated_count: int = 0
    correct_count: int = 0
    incorrect_count: int = 0
    overall_accuracy: float = 0.0
    overall_brier_score: float = 0.0
    horizons: dict[str, HorizonPerformance] = {}
    calibration_deciles: tuple[ConfidenceDecileBin, ...] = ()
    expected_calibration_error: float = 0.0


def _resolve_horizon_tag(pred: PredictionRecord) -> str:
    """Derive standard horizon label from prediction record."""
    parts = pred.prediction_id.split("_")
    if len(parts) > 1 and parts[-1] in {"1h", "4h", "24h", "1d"}:
        return parts[-1]
    if pred.prediction_horizon_bars == 1:
        return "1h"
    if pred.prediction_horizon_bars == 4:
        return "4h"
    if pred.prediction_horizon_bars == 24:
        return "24h"
    return f"{pred.prediction_horizon_bars}bars"


def compute_prediction_calibration(
    predictions: Sequence[PredictionRecord],
    outcomes: Sequence[ValidationOutcomeRecord],
) -> ScorecardCalibrationResult:
    """Compute Brier score, accuracy, and confidence decile calibration."""
    outcome_map = {o.prediction_id: o for o in outcomes}

    horizon_groups: dict[str, list[tuple[PredictionRecord, ValidationOutcomeRecord]]] = defaultdict(list)
    validated_pairs: list[tuple[PredictionRecord, ValidationOutcomeRecord]] = []

    for p in predictions:
        o = outcome_map.get(p.prediction_id)
        if o is not None and o.status == ValidationStatus.VALIDATED and o.is_directionally_correct is not None:
            tag = _resolve_horizon_tag(p)
            horizon_groups[tag].append((p, o))
            validated_pairs.append((p, o))

    total_preds = len(predictions)
    val_count = len(validated_pairs)

    if val_count == 0:
        return ScorecardCalibrationResult(
            total_predictions=total_preds,
            validated_count=0,
            correct_count=0,
            incorrect_count=0,
            overall_accuracy=0.0,
            overall_brier_score=0.0,
        )

    correct_count = sum(1 for p, o in validated_pairs if o.is_directionally_correct)
    incorrect_count = val_count - correct_count
    overall_acc = correct_count / val_count

    # Brier score: mean squared difference between predicted confidence and outcome (1 or 0)
    brier_sq_errors = [
        (p.confidence - (1.0 if o.is_directionally_correct else 0.0)) ** 2
        for p, o in validated_pairs
    ]
    overall_brier = sum(brier_sq_errors) / val_count

    # Horizon breakdown
    horizon_results: dict[str, HorizonPerformance] = {}
    for h, pairs in horizon_groups.items():
        h_val = len(pairs)
        h_corr = sum(1 for p, o in pairs if o.is_directionally_correct)
        h_acc = (h_corr / h_val) if h_val > 0 else 0.0
        h_brier = sum(
            (p.confidence - (1.0 if o.is_directionally_correct else 0.0)) ** 2
            for p, o in pairs
        ) / h_val
        h_conf = sum(p.confidence for p, o in pairs) / h_val
        horizon_results[h] = HorizonPerformance(
            horizon=h,
            total=sum(1 for p in predictions if _resolve_horizon_tag(p) == h),
            validated=h_val,
            correct=h_corr,
            incorrect=h_val - h_corr,
            accuracy=round(h_acc, 4),
            brier_score=round(h_brier, 4),
            avg_confidence=round(h_conf, 4),
        )

    # 10 Decile bins: [0.0-0.1), [0.1-0.2), ..., [0.9-1.0]
    bin_pairs: dict[int, list[tuple[PredictionRecord, ValidationOutcomeRecord]]] = defaultdict(list)
    for p, o in validated_pairs:
        idx = min(9, int(p.confidence * 10))
        bin_pairs[idx].append((p, o))

    deciles: list[ConfidenceDecileBin] = []
    weighted_calib_error = 0.0
    for idx in range(10):
        low = idx / 10.0
        high = (idx + 1) / 10.0
        label = f"{low:.1f}-{high:.1f}"
        pairs = bin_pairs.get(idx, [])
        bin_total = len(pairs)
        if bin_total > 0:
            bin_corr = sum(1 for p, o in pairs if o.is_directionally_correct)
            emp_acc = bin_corr / bin_total
            mean_conf = sum(p.confidence for p, o in pairs) / bin_total
            cal_err = abs(emp_acc - mean_conf)
            weighted_calib_error += (bin_total / val_count) * cal_err
            deciles.append(
                ConfidenceDecileBin(
                    decile_label=label,
                    total_predictions=bin_total,
                    correct_predictions=bin_corr,
                    empirical_accuracy=round(emp_acc, 4),
                    mean_predicted_confidence=round(mean_conf, 4),
                    calibration_error=round(cal_err, 4),
                )
            )
        else:
            deciles.append(
                ConfidenceDecileBin(
                    decile_label=label,
                    total_predictions=0,
                    correct_predictions=0,
                    empirical_accuracy=0.0,
                    mean_predicted_confidence=round((low + high) / 2.0, 4),
                    calibration_error=0.0,
                )
            )

    return ScorecardCalibrationResult(
        total_predictions=total_preds,
        validated_count=val_count,
        correct_count=correct_count,
        incorrect_count=incorrect_count,
        overall_accuracy=round(overall_acc, 4),
        overall_brier_score=round(overall_brier, 4),
        horizons=horizon_results,
        calibration_deciles=tuple(deciles),
        expected_calibration_error=round(weighted_calib_error, 4),
    )


# -----------------------------------------------------------------------------
# Aggregated Performance Validation Report
# -----------------------------------------------------------------------------


class RiskAdjustedMetrics(PlatformModel):
    """Aggregate risk-adjusted portfolio return metrics."""

    annualized_sharpe: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    trade_expectancy: float = 0.0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    payoff_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    total_return_pct: float = 0.0


class PerformanceValidationGates(PlatformModel):
    """Quantitative thresholds evaluating forward performance health."""

    min_trades_met: bool = False
    win_rate_gate: bool = False
    profit_factor_gate: bool = False
    max_drawdown_gate: bool = False
    brier_score_gate: bool = False
    friction_ratio_gate: bool = False
    overall_verdict: str = "PASS"  # PASS, CONDITIONAL, FAIL


class WTSEPerformanceValidationReport(PlatformModel):
    """Auditable domain report encapsulating full forward performance validation."""

    as_of: UTCDateTime
    risk_adjusted_metrics: RiskAdjustedMetrics
    benchmark_comparison: BenchmarkComparisonResult | None = None
    friction_analysis: FrictionAnalysisResult
    prediction_calibration: ScorecardCalibrationResult | None = None
    strategy_report: MultiStrategyPerformanceReport | None = None
    gates: PerformanceValidationGates


def compute_performance_validation_report(
    paper_store: FilePaperTradingStore | None,
    validation_store: FilePredictionValidationStore | None = None,
    benchmark_candles: Sequence[Candle] | None = None,
    initial_equity: float = 100_000.0,
    risk_free_rate: float = 0.0,
    periods_per_year: int = 252,
) -> WTSEPerformanceValidationReport:
    """Synthesize complete performance validation tearsheet in strictly read-only mode."""
    # 1. Ingest paper trading data
    pnl_entries: tuple[PnLLedgerEntry, ...] = ()
    fills: tuple[Any, ...] = ()
    if paper_store is not None:
        try:
            pnl_entries = paper_store.list_pnl_entries()
            fills = paper_store.list_fills()
        except Exception:
            pnl_entries = ()
            fills = ()

    # 2. Strategy-level attribution
    strat_report = compute_strategy_performance_summary(
        store=paper_store,
        initial_equity=initial_equity,
    )

    # 3. Realized trade statistics
    realized_pnls = [p for p in pnl_entries if p.realized_pnl != 0.0]
    total_trades = len(realized_pnls)
    winning = [p.realized_pnl for p in realized_pnls if p.realized_pnl > 0.0]
    losing = [abs(p.realized_pnl) for p in realized_pnls if p.realized_pnl < 0.0]

    win_rate = (len(winning) / total_trades) if total_trades > 0 else 0.0
    avg_win = (sum(winning) / len(winning)) if winning else 0.0
    avg_loss = (sum(losing) / len(losing)) if losing else 0.0
    gross_profit = sum(winning)
    gross_loss = sum(losing)

    if gross_loss > 0.0:
        profit_factor = round(gross_profit / gross_loss, 2)
    elif gross_profit > 0.0:
        profit_factor = 999.99
    else:
        profit_factor = 0.0

    payoff_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0.0 else (999.99 if avg_win > 0.0 else 0.0)
    expectancy = compute_trade_expectancy(win_rate, avg_win, avg_loss)

    # Periodic returns from running equity
    equity_series = [initial_equity] + [p.running_equity for p in realized_pnls]
    returns: list[float] = []
    for i in range(1, len(equity_series)):
        prev = equity_series[i - 1]
        if prev > 0.0:
            returns.append((equity_series[i] - prev) / prev)

    sharpe = compute_annualized_sharpe(returns, risk_free_rate, periods_per_year)
    sortino = compute_sortino_ratio(returns, target_return=risk_free_rate, periods_per_year=periods_per_year)

    # Peak-to-trough max drawdown
    peak = initial_equity
    max_dd = 0.0
    max_dd_pct = 0.0
    for eq in equity_series:
        if eq > peak:
            peak = eq
        dd = peak - eq
        dd_pct = (dd / peak) if peak > 0.0 else 0.0
        if dd > max_dd:
            max_dd = dd
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct

    final_equity = equity_series[-1] if equity_series else initial_equity
    total_ret_pct = ((final_equity - initial_equity) / initial_equity) if initial_equity > 0.0 else 0.0
    calmar = compute_calmar_ratio(total_ret_pct, max_dd_pct)

    risk_metrics = RiskAdjustedMetrics(
        annualized_sharpe=sharpe,
        sortino_ratio=sortino,
        calmar_ratio=calmar,
        trade_expectancy=expectancy,
        win_rate=round(win_rate, 4),
        profit_factor=profit_factor,
        payoff_ratio=payoff_ratio,
        max_drawdown_pct=round(max_dd_pct, 4),
        total_return_pct=round(total_ret_pct, 4),
    )

    # 4. Benchmark comparison (if candles supplied)
    bench_result: BenchmarkComparisonResult | None = None
    if benchmark_candles and len(benchmark_candles) >= 2:
        b_closes = [float(c.close) for c in benchmark_candles]
        b_returns: list[float] = []
        for i in range(1, len(b_closes)):
            prev = b_closes[i - 1]
            if prev > 0.0:
                b_returns.append((b_closes[i] - prev) / prev)
        bench_result = compute_benchmark_comparison(
            strategy_returns=returns,
            benchmark_returns=b_returns,
            risk_free_rate=risk_free_rate,
            periods_per_year=periods_per_year,
            benchmark_symbol=getattr(
                benchmark_candles[0],
                "symbol_id",
                getattr(benchmark_candles[0], "symbol", "BENCHMARK"),
            ),
        )

    # 5. Friction analysis
    friction_res = compute_friction_analysis(pnl_entries=pnl_entries, fills=fills)

    # 6. Prediction calibration
    calib_res: ScorecardCalibrationResult | None = None
    if validation_store is not None:
        try:
            preds = validation_store.list_predictions()
            outs = validation_store.list_outcomes()
            calib_res = compute_prediction_calibration(preds, outs)
        except Exception:
            calib_res = None

    # 7. Evaluate validation acceptance gates
    min_trades_met = total_trades >= 1
    win_rate_gate = win_rate >= 0.40 if total_trades > 0 else True
    pf_gate = (profit_factor >= 1.0 or total_trades == 0)
    dd_gate = max_dd_pct <= 0.20
    brier_gate = (calib_res.overall_brier_score <= 0.35) if (calib_res and calib_res.validated_count > 0) else True
    friction_gate = friction_res.friction_ratio <= 0.35 if gross_profit > 0.0 else True

    # Overall verdict
    failed_critical = not dd_gate or (total_trades > 0 and not pf_gate and profit_factor < 0.7)
    if failed_critical:
        verdict = "FAIL"
    elif not min_trades_met or not win_rate_gate or not pf_gate or not brier_gate or not friction_gate:
        verdict = "CONDITIONAL"
    else:
        verdict = "PASS"

    gates = PerformanceValidationGates(
        min_trades_met=min_trades_met,
        win_rate_gate=win_rate_gate,
        profit_factor_gate=pf_gate,
        max_drawdown_gate=dd_gate,
        brier_score_gate=brier_gate,
        friction_ratio_gate=friction_gate,
        overall_verdict=verdict,
    )

    return WTSEPerformanceValidationReport(
        as_of=utc_now(),
        risk_adjusted_metrics=risk_metrics,
        benchmark_comparison=bench_result,
        friction_analysis=friction_res,
        prediction_calibration=calib_res,
        strategy_report=strat_report,
        gates=gates,
    )
