"""Reporting, traceability, and paper performance analytics for WTSE (Sprint-012, Sprint-013, Sprint-015)."""

from winning_trader.reporting.paper_performance import (
    EquityPoint,
    PaperPerformanceSummary,
    compute_paper_performance_summary,
)
from winning_trader.reporting.performance_validation import (
    BenchmarkComparisonResult,
    ConfidenceDecileBin,
    FrictionAnalysisResult,
    HorizonPerformance,
    PerformanceValidationGates,
    RiskAdjustedMetrics,
    ScorecardCalibrationResult,
    WTSEPerformanceValidationReport,
    compute_annualized_sharpe,
    compute_benchmark_comparison,
    compute_calmar_ratio,
    compute_friction_analysis,
    compute_performance_validation_report,
    compute_prediction_calibration,
    compute_sortino_ratio,
    compute_trade_expectancy,
)
from winning_trader.reporting.prediction_logging import (
    PredictionLoggingResult,
    extract_calibrated_probability,
    log_wtse_directional_predictions,
)
from winning_trader.reporting.strategy_performance import (
    MultiStrategyPerformanceReport,
    StrategyPerformanceSummary,
    compute_strategy_performance_summary,
)
from winning_trader.reporting.traceability import (
    WTSETraceabilityRecord,
    derive_stable_position_id,
    derive_stable_signal_id,
    get_wtse_traceability_record,
    list_wtse_traceability_records,
)

__all__ = [
    "BenchmarkComparisonResult",
    "ConfidenceDecileBin",
    "EquityPoint",
    "FrictionAnalysisResult",
    "HorizonPerformance",
    "MultiStrategyPerformanceReport",
    "PaperPerformanceSummary",
    "PerformanceValidationGates",
    "PredictionLoggingResult",
    "RiskAdjustedMetrics",
    "ScorecardCalibrationResult",
    "StrategyPerformanceSummary",
    "WTSEPerformanceValidationReport",
    "WTSETraceabilityRecord",
    "compute_annualized_sharpe",
    "compute_benchmark_comparison",
    "compute_calmar_ratio",
    "compute_friction_analysis",
    "compute_paper_performance_summary",
    "compute_performance_validation_report",
    "compute_prediction_calibration",
    "compute_sortino_ratio",
    "compute_strategy_performance_summary",
    "compute_trade_expectancy",
    "derive_stable_position_id",
    "derive_stable_signal_id",
    "extract_calibrated_probability",
    "get_wtse_traceability_record",
    "list_wtse_traceability_records",
    "log_wtse_directional_predictions",
]
