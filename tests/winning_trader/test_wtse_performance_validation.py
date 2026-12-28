"""Dedicated test suite for WTSE Forward Paper Performance Validation & Calibration (Sprint-015 / TASK-WTSE-010).

Verifies:
- T01: Risk-adjusted metrics computation (Sharpe, Sortino, Calmar, Expectancy, Payoff).
- T02: Benchmark comparative analytics (Alpha, Beta, Correlation, Tracking Error).
- T03: Execution friction decomposition (slippage, spread, commission, drag ratio).
- T04: Multi-horizon prediction calibration and Brier score evaluation.
- T05: End-to-end report synthesis from durable stores.
- T06: Validation CLI script JSON and Markdown artifact generation.
- T07: Strictly read-only store access and non-mutating invariant.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any
import pytest

from models.decision import DecisionSource, DecisionState
from models.prediction import SignalDirection
from paper_trading.contracts import (
    PaperOrderRequest,
    PaperOrderSide,
    SimulatedFill,
)
from paper_trading.contracts.ledger import (
    PnLLedgerEntry,
    PositionLedgerEntry,
    PositionStatus,
)
from paper_trading import reset_paper_registry
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.file_store import FilePredictionValidationStore
from winning_trader.reporting.performance_validation import (
    BenchmarkComparisonResult,
    FrictionAnalysisResult,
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


@pytest.fixture(autouse=True)
def _isolate_registry_state() -> None:
    """Ensure registry state is wiped clean before and after each test."""
    reset_paper_registry()


def _make_test_order(
    request_id: str,
    session_id: str,
    signal_id: str,
    strategy_id: str = "strat_momentum_v1",
    strategy_name: str = "Momentum Breakout",
    symbol_id: str = "BTC/USDT",
    market_id: str = "crypto",
    price: float = 50000.0,
) -> PaperOrderRequest:
    return PaperOrderRequest(
        request_id=request_id,
        session_id=session_id,
        signal_id=signal_id,
        symbol_id=symbol_id,
        market_id=market_id,
        side=PaperOrderSide.BUY,
        decision=DecisionState.BUY,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.80,
        reference_price=price,
        quantity=1.0,
        invalidation_condition="Stop breached",
        risk_exposure_impact="Low",
        prompt_version="none",
        feature_snapshot_version="1.0.0",
        metadata={
            "strategy_id": strategy_id,
            "strategy_name": strategy_name,
            "decision_id": f"wtse-{request_id}",
        },
    )


def _make_test_fill(
    fill_id: str,
    trade_id: str,
    session_id: str,
    request_id: str,
    signal_id: str,
    symbol_id: str = "BTC/USDT",
    market_id: str = "crypto",
    price: float = 50000.0,
    commission: float = 5.0,
    slippage: float = 2.0,
    spread: float = 1.0,
) -> SimulatedFill:
    return SimulatedFill(
        fill_id=fill_id,
        trade_id=trade_id,
        session_id=session_id,
        request_id=request_id,
        signal_id=signal_id,
        symbol_id=symbol_id,
        market_id=market_id,
        side=PaperOrderSide.BUY,
        quantity=1.0,
        reference_price=price,
        fill_price=price,
        commission=commission,
        slippage=slippage,
        spread=spread,
        notional=price,
        filled_at=datetime.now(UTC),
    )


def _make_test_prediction(
    prediction_id: str,
    horizon: str = "1h",
    confidence: float = 0.80,
    symbol_id: str = "BTC/USDT",
    market_id: str = "crypto",
    ref_price: float = 50000.0,
) -> PredictionRecord:
    now = datetime.now(UTC)
    bars = 1
    if horizon == "4h":
        bars = 4
    elif horizon == "24h":
        bars = 24
    due_at = now + timedelta(hours=bars)
    pred_id = f"{prediction_id}_{horizon}" if not prediction_id.endswith(f"_{horizon}") else prediction_id
    return PredictionRecord(
        prediction_id=pred_id,
        signal_id=f"sig-{prediction_id}",
        symbol_id=symbol_id,
        market_id=market_id,
        timeframe="1h",
        predicted_at=now - timedelta(hours=bars),
        prediction_horizon_bars=bars,
        validation_due_at=due_at,
        predicted_direction=SignalDirection.BUY,
        confidence=confidence,
        model_reference="wtse_trend_v1",
        reference_price=ref_price,
        recorded_at=now - timedelta(hours=bars),
    )


def _make_test_outcome(
    prediction_id: str,
    is_correct: bool = True,
    status: ValidationStatus = ValidationStatus.VALIDATED,
) -> ValidationOutcomeRecord:
    return ValidationOutcomeRecord(
        validation_id=f"val-{prediction_id}",
        prediction_id=prediction_id,
        status=status,
        actual_price=51000.0 if is_correct else 49000.0,
        actual_move_pct=2.0 if is_correct else -2.0,
        is_directionally_correct=is_correct,
        validated_at=datetime.now(UTC),
    )


# -----------------------------------------------------------------------------
# T01: Risk-Adjusted Metrics Computation
# -----------------------------------------------------------------------------


def test_t01_risk_adjusted_metrics_computation() -> None:
    """Verifies Sharpe, Sortino, Calmar, Expectancy, and edge case safety."""
    # 1. Sharpe ratio
    returns_normal = [0.01, 0.02, -0.005, 0.015, 0.008, 0.012]
    sharpe_normal = compute_annualized_sharpe(returns_normal, risk_free_rate=0.0)
    assert sharpe_normal > 0.0

    # Edge cases
    assert compute_annualized_sharpe([]) == 0.0
    assert compute_annualized_sharpe([0.01]) == 0.0
    assert compute_annualized_sharpe([0.01, 0.01, 0.01]) == 0.0  # Zero standard deviation

    # 2. Sortino ratio
    sortino_normal = compute_sortino_ratio(returns_normal, target_return=0.0)
    assert sortino_normal > 0.0

    # Zero downside deviation with positive returns returns 999.99
    all_positive = [0.02, 0.03, 0.01, 0.025]
    assert compute_sortino_ratio(all_positive, target_return=0.0) == 999.99

    # Zero downside deviation with negative returns returns 0.0
    assert compute_sortino_ratio([-0.01, -0.02], target_return=0.0) < 0.0

    # 3. Calmar ratio
    calmar = compute_calmar_ratio(annualized_return=0.25, max_drawdown_pct=0.10)
    assert calmar == 2.5
    assert compute_calmar_ratio(annualized_return=0.20, max_drawdown_pct=0.0) == 999.99
    assert compute_calmar_ratio(annualized_return=-0.10, max_drawdown_pct=0.0) == 0.0

    # 4. Expectancy
    # 60% win rate, avg win $100, avg loss $50 -> (0.60 * 100) - (0.40 * 50) = 60 - 20 = $40.0
    exp = compute_trade_expectancy(win_rate=0.60, avg_win=100.0, avg_loss=50.0)
    assert exp == 40.0

    # Breakeven expectancy
    assert compute_trade_expectancy(win_rate=0.50, avg_win=100.0, avg_loss=100.0) == 0.0


# -----------------------------------------------------------------------------
# T02: Benchmark Comparative Analytics
# -----------------------------------------------------------------------------


def test_t02_benchmark_comparative_analytics() -> None:
    """Verifies Alpha, Beta, Pearson correlation, and tracking error against benchmark."""
    strat_returns = [0.01, 0.02, 0.015, -0.005, 0.025, 0.01]
    bench_returns = [0.008, 0.015, 0.01, -0.008, 0.02, 0.007]

    res = compute_benchmark_comparison(
        strategy_returns=strat_returns,
        benchmark_returns=bench_returns,
        risk_free_rate=0.0,
        benchmark_symbol="BTC/USDT",
    )

    assert isinstance(res, BenchmarkComparisonResult)
    assert res.benchmark_symbol == "BTC/USDT"
    assert res.strategy_total_return > res.benchmark_total_return
    assert res.excess_return > 0.0
    assert res.beta > 0.0
    assert 0.0 <= res.correlation <= 1.0
    assert res.tracking_error >= 0.0

    # Edge case: fewer than 2 data points
    short_res = compute_benchmark_comparison([0.05], [0.03])
    assert short_res.beta == 0.0
    assert short_res.alpha == 0.0


# -----------------------------------------------------------------------------
# T03: Execution Friction Decomposition
# -----------------------------------------------------------------------------


def test_t03_execution_friction_decomposition() -> None:
    """Verifies slippage drag, spread, fees, and friction ratio against gross PnL."""
    now = datetime.now(UTC)
    pnl_entries = [
        PnLLedgerEntry(
            trade_id="t1",
            position_id="p1",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=400.0,
            commission=10.0,
            slippage=5.0,
            running_equity=100400.0,
            drawdown=0.0,
            timestamp=now,
            fill_id="f1",
        ),
        PnLLedgerEntry(
            trade_id="t2",
            position_id="p2",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=-100.0,
            commission=10.0,
            slippage=5.0,
            running_equity=100300.0,
            drawdown=100.0,
            timestamp=now,
            fill_id="f2",
        ),
    ]

    fills = [
        _make_test_fill("f1", "t1", "s1", "r1", "sig1", commission=10.0, slippage=5.0, spread=2.0),
        _make_test_fill("f2", "t2", "s2", "r2", "sig2", commission=10.0, slippage=5.0, spread=2.0),
    ]

    fric = compute_friction_analysis(pnl_entries=pnl_entries, fills=fills)
    assert isinstance(fric, FrictionAnalysisResult)
    assert fric.total_trades == 2
    assert fric.net_realized_pnl == 300.0
    assert fric.total_commission == 20.0
    assert fric.total_slippage == 10.0
    assert fric.total_spread_cost == 4.0
    assert fric.total_friction == 34.0
    # Gross PnL = Net PnL + Total Friction = 300.0 + 34.0 = 334.0
    assert fric.gross_realized_pnl == 334.0
    assert fric.avg_friction_per_trade == 17.0
    # Friction ratio relative to gross profits (400.0) = 34 / 400 = 0.085
    assert fric.friction_ratio == 0.085


# -----------------------------------------------------------------------------
# T04: Multi-Horizon Prediction Calibration and Brier Scores
# -----------------------------------------------------------------------------


def test_t04_prediction_calibration_and_brier_scores() -> None:
    """Verifies Brier score, accuracy, horizon breakdown, and confidence decile calibration."""
    preds = [
        _make_test_prediction("p1", horizon="1h", confidence=0.85),
        _make_test_prediction("p2", horizon="1h", confidence=0.75),
        _make_test_prediction("p3", horizon="4h", confidence=0.90),
        _make_test_prediction("p4", horizon="24h", confidence=0.60),
    ]

    outcomes = [
        _make_test_outcome(preds[0].prediction_id, is_correct=True),   # (0.85 - 1.0)^2 = 0.0225
        _make_test_outcome(preds[1].prediction_id, is_correct=True),   # (0.75 - 1.0)^2 = 0.0625
        _make_test_outcome(preds[2].prediction_id, is_correct=False),  # (0.90 - 0.0)^2 = 0.8100
        _make_test_outcome(preds[3].prediction_id, is_correct=True),   # (0.60 - 1.0)^2 = 0.1600
    ]

    calib = compute_prediction_calibration(predictions=preds, outcomes=outcomes)
    assert isinstance(calib, ScorecardCalibrationResult)
    assert calib.total_predictions == 4
    assert calib.validated_count == 4
    assert calib.correct_count == 3
    assert calib.overall_accuracy == 0.75

    # Mean Brier score: (0.0225 + 0.0625 + 0.8100 + 0.1600) / 4 = 1.055 / 4 = 0.26375 -> round 0.2638
    assert calib.overall_brier_score == pytest.approx(0.2638, abs=1e-3)
    assert "1h" in calib.horizons
    assert "4h" in calib.horizons
    assert "24h" in calib.horizons
    assert calib.horizons["1h"].accuracy == 1.0
    assert calib.horizons["4h"].accuracy == 0.0

    # Reliability deciles
    assert len(calib.calibration_deciles) == 10
    active_deciles = [d for d in calib.calibration_deciles if d.total_predictions > 0]
    assert len(active_deciles) >= 3


# -----------------------------------------------------------------------------
# T05: Validation Report Synthesis from Stores
# -----------------------------------------------------------------------------


def test_t05_validation_report_synthesis_from_stores(tmp_path: Path) -> None:
    """Verifies end-to-end report generation from durable stores."""
    paper_dir = tmp_path / "paper_store_t05"
    val_dir = tmp_path / "val_store_t05"

    p_store = FilePaperTradingStore(base_dir=paper_dir)
    v_store = FilePredictionValidationStore(base_dir=val_dir)

    now = datetime.now(UTC)

    # 1. Populate paper store
    order = _make_test_order("req-1", "sess-1", "sig-1")
    fill = _make_test_fill("f-1", "tr-1", "sess-1", "req-1", "sig-1")
    pos = PositionLedgerEntry(
        position_id="pos-1",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50000.0,
        fill_price=50000.0,
        status=PositionStatus.CLOSED,
        opened_at=now,
        closed_at=now,
        fill_id="f-1",
        trade_id="tr-1",
    )
    pnl = PnLLedgerEntry(
        trade_id="tr-1",
        position_id="pos-1",
        symbol="BTC/USDT",
        market="crypto:binance",
        realized_pnl=500.0,
        commission=5.0,
        slippage=2.0,
        running_equity=100500.0,
        drawdown=0.0,
        timestamp=now,
        fill_id="f-1",
    )

    p_store.record_order(order)
    p_store.record_fill(fill)
    p_store.record_position(pos)
    p_store.record_pnl(pnl)

    # 2. Populate validation store
    pred = _make_test_prediction("pred-1", horizon="1h", confidence=0.85)
    outcome = _make_test_outcome(pred.prediction_id, is_correct=True)
    v_store.record_prediction(pred)
    v_store.record_outcome(outcome)

    # 3. Compute report
    report = compute_performance_validation_report(
        paper_store=p_store,
        validation_store=v_store,
        initial_equity=100_000.0,
    )

    assert isinstance(report, WTSEPerformanceValidationReport)
    assert report.risk_adjusted_metrics.win_rate == 1.0
    assert report.risk_adjusted_metrics.profit_factor == 999.99
    assert report.friction_analysis.total_trades == 1
    assert report.friction_analysis.net_realized_pnl == 500.0
    assert report.prediction_calibration is not None
    assert report.prediction_calibration.validated_count == 1
    assert report.gates.min_trades_met is True
    assert report.gates.overall_verdict == "PASS"


# -----------------------------------------------------------------------------
# T06: Validation CLI Script Artifact Generation
# -----------------------------------------------------------------------------


def test_t06_validation_cli_script_artifact_generation(tmp_path: Path) -> None:
    """Verifies validate_wtse_forward_performance.py outputs JSON and Markdown artifacts."""
    paper_dir = tmp_path / "paper_store_cli"
    val_dir = tmp_path / "val_store_cli"
    out_json = tmp_path / "report.json"
    out_md = tmp_path / "report.md"

    p_store = FilePaperTradingStore(base_dir=paper_dir)
    v_store = FilePredictionValidationStore(base_dir=val_dir)

    now = datetime.now(UTC)
    order = _make_test_order("req-cli", "sess-cli", "sig-cli")
    fill = _make_test_fill("f-cli", "tr-cli", "sess-cli", "req-cli", "sig-cli")
    pnl = PnLLedgerEntry(
        trade_id="tr-cli",
        position_id="pos-cli",
        symbol="BTC/USDT",
        market="crypto:binance",
        realized_pnl=250.0,
        commission=5.0,
        slippage=2.0,
        running_equity=100250.0,
        drawdown=0.0,
        timestamp=now,
        fill_id="f-cli",
    )
    p_store.record_order(order)
    p_store.record_fill(fill)
    p_store.record_pnl(pnl)

    cmd = [
        sys.executable,
        "scripts/validate_wtse_forward_performance.py",
        "--paper-dir",
        str(paper_dir),
        "--validation-dir",
        str(val_dir),
        "--output-json",
        str(out_json),
        "--output-markdown",
        str(out_md),
    ]

    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"CLI invocation failed: {res.stderr}"

    assert out_json.exists()
    assert out_md.exists()

    # Parse and verify JSON structure
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert "risk_adjusted_metrics" in data
    assert "friction_analysis" in data
    assert "gates" in data
    assert data["gates"]["overall_verdict"] == "PASS"

    # Verify Markdown contains required sections
    md_text = out_md.read_text(encoding="utf-8")
    assert "# WTSE Forward Paper-Trading Performance Validation Report" in md_text
    assert "## 1. Risk-Adjusted Return Profile" in md_text
    assert "## 2. Execution Friction & Cost Breakdown" in md_text
    assert "## 5. Performance Validation Acceptance Gates" in md_text


# -----------------------------------------------------------------------------
# T07: Strictly Read-Only Store Access and Non-Mutating Invariant
# -----------------------------------------------------------------------------


def test_t07_validation_reporting_read_only_invariance(tmp_path: Path) -> None:
    """Verifies that performance validation execution never mutates store files."""
    paper_dir = tmp_path / "paper_readonly"
    val_dir = tmp_path / "val_readonly"

    p_store = FilePaperTradingStore(base_dir=paper_dir)
    v_store = FilePredictionValidationStore(base_dir=val_dir)

    now = datetime.now(UTC)
    p_store.record_order(_make_test_order("req-ro", "sess-ro", "sig-ro"))
    p_store.record_fill(_make_test_fill("f-ro", "tr-ro", "sess-ro", "req-ro", "sig-ro"))
    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="tr-ro",
            position_id="pos-ro",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=150.0,
            commission=5.0,
            slippage=1.0,
            running_equity=100150.0,
            drawdown=0.0,
            timestamp=now,
            fill_id="f-ro",
        )
    )

    pred = _make_test_prediction("pred-ro")
    v_store.record_prediction(pred)
    v_store.record_outcome(_make_test_outcome(pred.prediction_id))

    def get_dir_hashes(directory: Path) -> dict[str, str]:
        hashes = {}
        for f in directory.glob("*"):
            if f.is_file() and not f.name.endswith(".lock"):
                hashes[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
        return hashes

    paper_hashes_before = get_dir_hashes(paper_dir)
    val_hashes_before = get_dir_hashes(val_dir)

    # Execute validation reporting multiple times
    for _ in range(3):
        report = compute_performance_validation_report(
            paper_store=p_store,
            validation_store=v_store,
        )
        assert report is not None

    paper_hashes_after = get_dir_hashes(paper_dir)
    val_hashes_after = get_dir_hashes(val_dir)

    assert paper_hashes_before == paper_hashes_after, "Paper trading store was mutated!"
    assert val_hashes_before == val_hashes_after, "Prediction validation store was mutated!"


# -----------------------------------------------------------------------------
# T08: CLI Benchmark Symbol Integration (Sprint-016 / TASK-WTSE-011)
# -----------------------------------------------------------------------------


def test_t08_validation_cli_benchmark_symbol_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies --benchmark-symbol in CLI resolves benchmark candles and outputs comparative analytics."""
    paper_dir = tmp_path / "paper_bench_cli"
    val_dir = tmp_path / "val_bench_cli"
    out_json = tmp_path / "bench_report.json"
    out_md = tmp_path / "bench_report.md"

    p_store = FilePaperTradingStore(base_dir=paper_dir)
    v_store = FilePredictionValidationStore(base_dir=val_dir)

    now = datetime.now(UTC)
    p_store.record_order(_make_test_order("req-b", "sess-b", "sig-b"))
    p_store.record_fill(_make_test_fill("f-b", "tr-b", "sess-b", "req-b", "sig-b"))
    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="tr-b",
            position_id="pos-b",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=300.0,
            commission=5.0,
            slippage=2.0,
            running_equity=100300.0,
            drawdown=0.0,
            timestamp=now,
            fill_id="f-b",
        )
    )

    from market_data.models.candle import Candle

    # Synthetic benchmark candles
    synthetic_candles = tuple(
        Candle(
            record_id=f"c-{i}",
            dataset_id="crypto",
            symbol_id="BTC/USDT",
            timestamp=now - timedelta(hours=10 - i),
            open=50000.0 + i * 100.0,
            high=50100.0 + i * 100.0,
            low=49900.0 + i * 100.0,
            close=50050.0 + i * 100.0,
            volume=100.0,
            sequence=i,
        )
        for i in range(10)
    )

    import api.runtime
    monkeypatch.setattr(api.runtime, "resolve_wtse_candles", lambda **kw: synthetic_candles)

    from scripts.validate_wtse_forward_performance import main
    test_args = [
        "scripts/validate_wtse_forward_performance.py",
        "--paper-dir", str(paper_dir),
        "--validation-dir", str(val_dir),
        "--benchmark-symbol", "BTC/USDT",
        "--benchmark-market", "binance_spot",
        "--output-json", str(out_json),
        "--output-markdown", str(out_md),
    ]
    monkeypatch.setattr(sys, "argv", test_args)
    rc = main()
    assert rc == 0

    assert out_json.exists()
    assert out_md.exists()

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert "benchmark_comparison" in data
    assert data["benchmark_comparison"] is not None
    assert data["benchmark_comparison"]["benchmark_symbol"] == "BTC/USDT"
    assert "beta" in data["benchmark_comparison"]
    assert "alpha" in data["benchmark_comparison"]

    md_text = out_md.read_text(encoding="utf-8")
    assert "## 1.1 Benchmark Comparative Analytics (`BTC/USDT`)" in md_text
    assert "Benchmark Total Return" in md_text
    assert "Beta" in md_text

