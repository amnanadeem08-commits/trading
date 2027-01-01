"""Contracts for WTSE historical backtesting reports and multi-factor diagnostics."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from backtesting.contracts.summary import BacktestSummary  # noqa: TC001
from backtesting.contracts.trade import BacktestTradeResult  # noqa: TC001
from models.common import PlatformModel

WTSE_PRIMARY_BENCHMARK_ID = "wtse_multi_factor"


class WTSERegimeOccupancy(PlatformModel):
    """Distribution of market regimes across backtested candle horizon."""

    regime: str = Field(min_length=1)
    bars_count: int = Field(ge=0)
    percentage: float = Field(ge=0.0, le=100.0)


class WTSERegimePerformance(PlatformModel):
    """Trading performance metrics segregated by market regime."""

    regime: str = Field(min_length=1)
    bars_count: int = Field(ge=0, default=0)
    occupancy_pct: float = Field(ge=0.0, le=100.0, default=0.0)
    total_trades: int = Field(ge=0, default=0)
    winning_trades: int = Field(ge=0, default=0)
    losing_trades: int = Field(ge=0, default=0)
    win_rate_pct: float = Field(ge=0.0, le=100.0, default=0.0)
    net_pnl: float = Field(default=0.0)
    gross_pnl: float = Field(default=0.0)
    fees: float = Field(default=0.0)
    commission: float = Field(default=0.0)
    slippage: float = Field(default=0.0)
    profit_factor: float | None = None
    expectancy: float = Field(default=0.0)
    avg_holding_bars: float = Field(default=0.0)
    max_drawdown_pct: float = Field(default=0.0)
    strategies_used: list[str] = Field(default_factory=list)


class WTSEStrategySelection(PlatformModel):
    """Selection distribution of strategy definitions chosen by WTSE ranker."""

    strategy_id: str = Field(min_length=1)
    strategy_name: str = Field(min_length=1)
    signals_count: int = Field(ge=0)
    percentage: float = Field(ge=0.0, le=100.0)


class WTSEFactorAttribution(PlatformModel):
    """Mean factor component score contributions partitioned by trade profitability."""

    winning_trades_count: int = Field(ge=0, default=0)
    losing_trades_count: int = Field(ge=0, default=0)
    avg_composite_score_wins: float = Field(ge=0.0, le=1.0, default=0.0)
    avg_composite_score_losses: float = Field(ge=0.0, le=1.0, default=0.0)
    avg_components_wins: dict[str, float] = Field(default_factory=dict)
    avg_components_losses: dict[str, float] = Field(default_factory=dict)


class WTSEBenchmarkMetric(PlatformModel):
    """Key performance metrics for standalone comparative benchmarking."""

    strategy_name: str = Field(min_length=1)
    total_trades: int = Field(ge=0)
    winning_trades: int = Field(ge=0)
    losing_trades: int = Field(ge=0)
    win_rate_pct: float = Field(ge=0.0, le=100.0)
    net_pnl: float
    max_drawdown_pct: float = Field(ge=0.0)
    profit_factor: float | None = None
    strategy_id: str | None = None


class WTSEBacktestReport(PlatformModel):
    """Comprehensive backtest report combining BacktestSummary with WTSE diagnostics."""

    run_id: str = Field(min_length=1)
    symbol_id: str = Field(min_length=1)
    market_id: str = Field(min_length=1)
    timeframe: str = Field(min_length=1)
    total_candles: int = Field(ge=1)
    summary: BacktestSummary
    regime_occupancy: list[WTSERegimeOccupancy] = Field(default_factory=list)
    strategy_selections: list[WTSEStrategySelection] = Field(default_factory=list)
    factor_attribution: WTSEFactorAttribution = Field(default_factory=WTSEFactorAttribution)
    benchmark_comparisons: list[WTSEBenchmarkMetric] = Field(default_factory=list)
    regime_performance: list[WTSERegimePerformance] = Field(default_factory=list)
    trades: tuple[BacktestTradeResult, ...] = Field(default_factory=tuple)
    metadata: dict[str, Any] = Field(default_factory=dict)
