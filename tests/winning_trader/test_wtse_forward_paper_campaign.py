"""Dedicated test suite for WTSE Forward Paper-Trading Campaign Runner (Sprint-014 / TASK-WTSE-009).

Verifies:
- T01: Campaign runner dry-run mode (execute_paper_trades=False) produces zero mutations in store.
- T02: Campaign runner active forward paper execution (execute_paper_trades=True) generates simulated orders, fills, and positions.
- T03: PSX market session filter gates trades outside continuous trading hours or on weekends (SKIPPED_MARKET_CLOSED).
- T04: PMEX market instruments fail-closed (SKIPPED_PMEX_UNSUPPORTED or non-directional wait) with zero order generation.
- T05: Forward predictions are auto-logged to durable store and scorecard evaluation computes calibration metrics.
- T06: Multi-strategy performance attribution reconciles closed trades accurately with PnL ledger.
- T07: Deterministic deduplication enforces idempotency under repeated batch execution.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import io
from pathlib import Path
import sys
from zoneinfo import ZoneInfo
import pytest

from models.decision import DecisionSource, DecisionState
from paper_trading import reset_paper_registry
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
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus
from prediction_validation.engine.file_store import FilePredictionValidationStore
from scripts.run_wtse_forward_paper_trading import (
    CampaignBatchReport,
    print_campaign_tearsheet,
    run_forward_campaign_batch,
)
from tests.winning_trader.fixtures import make_bullish_candles, make_sample_strategy
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.ml.concrete_ml_provider import ConcreteMLPredictionProvider
from winning_trader.regime.regime_state import MarketRegime

PKT = ZoneInfo("Asia/Karachi")


def _make_test_engine(market: str = "binance_spot") -> WinningTraderEngine:
    """Helper to create a deterministic engine configured with an active trend strategy."""
    engine = WinningTraderEngine(ml_provider=ConcreteMLPredictionProvider(min_candles=30))
    strategy = make_sample_strategy(name="Bullish Momentum EMA", market=market)
    engine.register_strategy(strategy, [MarketRegime.BULLISH, MarketRegime.BREAKOUT])
    return engine


@pytest.fixture(autouse=True)
def _isolate_registry_state() -> None:
    reset_paper_registry()
    yield
    reset_paper_registry()


def test_t01_campaign_batch_runner_dry_run_safety(tmp_path: Path) -> None:
    """Test T01: Dry-run campaign execution evaluates WTSE engine with zero storage mutations."""
    paper_dir = tmp_path / "paper_dry_run"
    val_dir = tmp_path / "val_dry_run"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")
    v_store = FilePredictionValidationStore(base_dir=val_dir)
    engine = _make_test_engine("binance_spot")

    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=70, symbol="BTCUSDT", end_time=eval_time)

    report = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        timeframe="1h",
        available_capital=50_000.0,
        execute_paper_trades=False,
        auto_log_predictions=False,
        as_of=eval_time,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"BTC/USDT": candles},
        engine=engine,
    )

    assert report.execute_paper_trades is False
    assert report.total_evaluated == 1
    assert report.executed_trades == 0
    assert len(report.outcomes) == 1

    outcome = report.outcomes[0]
    assert outcome.symbol == "BTC/USDT"
    assert outcome.market == "binance_spot"
    assert outcome.paper_executed is False
    assert outcome.paper_status == "DRY_RUN_ONLY"
    assert outcome.order_id is None
    assert outcome.fill_id is None

    # Assert storage isolation - zero mutations
    assert len(p_store.list_orders()) == 0
    assert len(p_store.list_fills()) == 0
    assert len(p_store.list_positions()) == 0
    assert len(v_store.list_predictions()) == 0


def test_t02_campaign_batch_runner_executes_forward_paper_trades(tmp_path: Path) -> None:
    """Test T02: Active forward campaign batch records orders, fills, and positions in store."""
    paper_dir = tmp_path / "paper_active"
    val_dir = tmp_path / "val_active"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")
    v_store = FilePredictionValidationStore(base_dir=val_dir)
    engine = _make_test_engine("binance_spot")

    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=70, symbol="BTCUSDT", end_time=eval_time)

    report = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        timeframe="1h",
        available_capital=100_000.0,
        execute_paper_trades=True,
        auto_log_predictions=True,
        as_of=eval_time,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"BTC/USDT": candles},
        engine=engine,
    )

    assert report.execute_paper_trades is True
    assert report.total_evaluated == 1
    assert report.executed_trades == 1
    assert len(report.outcomes) == 1

    outcome = report.outcomes[0]
    assert outcome.symbol == "BTC/USDT"
    assert outcome.paper_executed is True
    assert outcome.paper_status == "FILLED"
    assert outcome.order_id is not None
    assert outcome.fill_id is not None
    assert outcome.fill_price is not None and outcome.fill_price > 0.0

    # Verify store records
    orders = p_store.list_orders()
    fills = p_store.list_fills()
    positions = p_store.list_positions()

    assert len(orders) == 1
    assert len(fills) == 1
    assert len(positions) == 1
    assert orders[0].symbol_id == "BTC/USDT"
    assert fills[0].side == PaperOrderSide.BUY
    assert positions[0].symbol == "BTC/USDT"
    assert p_store.open_for_symbol("BTC/USDT") is not None


def test_t03_campaign_market_session_filtering(tmp_path: Path) -> None:
    """Test T03: PSX evaluation outside continuous trading hours is gated with SKIPPED_MARKET_CLOSED."""
    paper_dir = tmp_path / "paper_psx"
    val_dir = tmp_path / "val_psx"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="psx", quote_currency="PKR")
    v_store = FilePredictionValidationStore(base_dir=val_dir)
    engine = _make_test_engine("psx")

    # 2026-11-08 is a Sunday (closed weekend)
    eval_sunday = datetime(2026, 11, 8, 10, 0, tzinfo=UTC)
    candles = make_bullish_candles(
        count=70,
        symbol="SYS.KA",
        market="psx",
        base_price=300.0,
        end_time=eval_sunday,
    )

    report = run_forward_campaign_batch(
        market="psx",
        symbols=["SYS.KA"],
        timeframe="1h",
        available_capital=500_000.0,
        execute_paper_trades=True,
        auto_log_predictions=True,
        as_of=eval_sunday,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"SYS.KA": candles},
        engine=engine,
    )

    assert report.total_evaluated == 1
    assert report.executed_trades == 0
    assert report.skipped_trades == 1

    outcome = report.outcomes[0]
    assert outcome.symbol == "SYS.KA"
    assert outcome.market == "psx"
    assert outcome.paper_executed is False
    assert outcome.paper_status == "SKIPPED_MARKET_CLOSED"

    # Zero orders or fills recorded on weekend
    assert len(p_store.list_orders()) == 0
    assert len(p_store.list_fills()) == 0


def test_t04_campaign_pmex_fail_closed(tmp_path: Path) -> None:
    """Test T04: PMEX instruments are strictly fail-closed without broker execution."""
    paper_dir = tmp_path / "paper_pmex"
    val_dir = tmp_path / "val_pmex"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="pmex", quote_currency="PKR")
    v_store = FilePredictionValidationStore(base_dir=val_dir)

    eval_time = datetime(2026, 11, 6, 10, 0, tzinfo=UTC)

    report = run_forward_campaign_batch(
        market="pmex",
        symbols=["GOLD"],
        timeframe="1h",
        execute_paper_trades=True,
        as_of=eval_time,
        paper_store=p_store,
        validation_store=v_store,
    )

    assert report.total_evaluated == 1
    assert report.executed_trades == 0
    outcome = report.outcomes[0]
    assert outcome.market == "pmex"
    assert outcome.data_quality_ok is False
    assert any("pmex" in r.lower() for r in outcome.reasons)
    assert outcome.paper_executed is False
    assert outcome.paper_status in {"SKIPPED_PMEX_UNSUPPORTED", "SKIPPED_NON_DIRECTIONAL"}

    assert len(p_store.list_orders()) == 0


def test_t05_campaign_prediction_auto_logging_and_scorecard(tmp_path: Path) -> None:
    """Test T05: Forward execution auto-logs predictions and computes scorecard metrics when evaluated."""
    paper_dir = tmp_path / "paper_pred"
    val_dir = tmp_path / "val_pred"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")
    v_store = FilePredictionValidationStore(base_dir=val_dir)
    engine = _make_test_engine("binance_spot")

    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=70, symbol="BTCUSDT", end_time=eval_time)

    report_1 = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        execute_paper_trades=True,
        auto_log_predictions=True,
        evaluate_scorecard=False,
        as_of=eval_time,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"BTC/USDT": candles},
        engine=engine,
    )

    # Predictions logged across 1h, 4h, 24h horizons
    preds = v_store.list_predictions()
    assert len(preds) >= 1
    assert any(p.symbol_id == "BTC/USDT" for p in preds)

    # Synthesize outcome records for one of the logged predictions
    target_pred = preds[0]
    outcome_record = ValidationOutcomeRecord(
        validation_id=f"val-{target_pred.prediction_id}",
        prediction_id=target_pred.prediction_id,
        status=ValidationStatus.VALIDATED,
        actual_price=target_pred.reference_price * 1.02,
        actual_move_pct=2.0,
        is_directionally_correct=True,
        prediction_error_pct=0.5,
        validated_at=eval_time + timedelta(hours=1),
    )
    v_store.record_outcome(outcome_record)

    # Run scorecard evaluation
    report_2 = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        execute_paper_trades=False,
        evaluate_scorecard=True,
        as_of=eval_time + timedelta(hours=2),
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"BTC/USDT": candles},
        engine=engine,
    )

    assert report_2.scorecard_summary is not None
    sc = report_2.scorecard_summary
    assert sc["total_predictions"] >= 1
    assert sc["validated_count"] >= 1
    assert sc["correct_count"] >= 1
    assert sc["overall_accuracy"] is not None
    assert sc["overall_accuracy"] == 1.0


def test_t06_campaign_multi_strategy_attribution_reconciliation(tmp_path: Path) -> None:
    """Test T06: Strategy-level attribution correctly rolls up closed trades into performance tearsheet."""
    paper_dir = tmp_path / "paper_attr"
    val_dir = tmp_path / "val_attr"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")
    v_store = FilePredictionValidationStore(base_dir=val_dir)

    # Seed store with a closed position attributed to "strat_trend_pullback"
    order_req = p_store.record_order(
        PaperOrderRequest(
            request_id="req_attr_001",
            session_id="sess_attr_001",
            signal_id="sig_attr_001",
            symbol_id="ETH/USDT",
            market_id="crypto:binance",
            side=PaperOrderSide.BUY,
            decision=DecisionState.BUY,
            decision_source=DecisionSource.STATISTICAL_ONLY,
            confidence=0.85,
            reference_price=3000.0,
            quantity=2.0,
            invalidation_condition="Stop loss level breached",
            risk_exposure_impact="Low",
            prompt_version="none",
            feature_snapshot_version="1.0.0",
            metadata={
                "strategy_id": "strat_trend_pullback",
                "strategy_name": "Trend Pullback Strategy",
            },
        )
    )
    fill = p_store.record_fill(
        SimulatedFill(
            fill_id="fill_attr_001",
            trade_id="trade_attr_001",
            session_id="sess_attr_001",
            request_id="req_attr_001",
            signal_id="sig_attr_001",
            symbol_id="ETH/USDT",
            market_id="crypto:binance",
            side=PaperOrderSide.BUY,
            quantity=2.0,
            reference_price=3000.0,
            fill_price=3000.0,
            commission=12.0,
            slippage=3.0,
            spread=0.0,
            notional=6000.0,
            filled_at=datetime(2026, 11, 1, 10, 0, tzinfo=UTC),
        )
    )
    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="trade_attr_001",
            position_id="pos_attr_001",
            symbol="ETH/USDT",
            market="crypto:binance",
            realized_pnl=385.0,
            commission=12.0,
            slippage=3.0,
            running_equity=100385.0,
            drawdown=0.0,
            timestamp=datetime(2026, 11, 1, 14, 0, tzinfo=UTC),
            fill_id="fill_attr_001",
        )
    )

    # Run batch evaluation
    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    report = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["ETH/USDT"],
        execute_paper_trades=False,
        evaluate_scorecard=False,
        as_of=eval_time,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"ETH/USDT": make_bullish_candles(count=30, symbol="ETHUSDT", end_time=eval_time)},
    )

    strat_perf = report.strategy_performance
    strats = strat_perf.get("strategies", [])
    assert len(strats) == 1

    s = strats[0]
    assert s["strategy_id"] == "strat_trend_pullback"
    assert s["strategy_name"] == "Trend Pullback Strategy"
    assert s["total_trades"] == 1
    assert s["winning_trades"] == 1
    assert s["win_rate"] == 1.0
    assert s["net_realized_pnl"] == 385.0
    assert s["total_fees_and_costs"] == 15.0


def test_t07_campaign_idempotency_under_repeated_runs(tmp_path: Path) -> None:
    """Test T07: Running the forward campaign batch twice for the same timestamp is idempotent."""
    paper_dir = tmp_path / "paper_idem"
    val_dir = tmp_path / "val_idem"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")
    v_store = FilePredictionValidationStore(base_dir=val_dir)
    engine = _make_test_engine("binance_spot")

    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=70, symbol="BTCUSDT", end_time=eval_time)

    # First run: executes BUY
    report_1 = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        execute_paper_trades=True,
        as_of=eval_time,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"BTC/USDT": candles},
        engine=engine,
    )
    assert report_1.executed_trades == 1
    assert report_1.outcomes[0].paper_status == "FILLED"
    assert len(p_store.list_orders()) == 1

    # Second run: same timestamp and candles -> SKIPPED_DUPLICATE
    report_2 = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        execute_paper_trades=True,
        as_of=eval_time,
        paper_store=p_store,
        validation_store=v_store,
        candles_by_symbol={"BTC/USDT": candles},
        engine=engine,
    )
    assert report_2.executed_trades == 0
    assert report_2.skipped_trades == 1
    assert report_2.outcomes[0].paper_status == "SKIPPED_DUPLICATE"
    assert len(p_store.list_orders()) == 1


def test_campaign_tearsheet_ascii_rendering(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify ASCII terminal tearsheet prints without formatting exceptions."""
    paper_dir = tmp_path / "paper_ts"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")

    eval_time = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    candles = make_bullish_candles(count=30, symbol="BTCUSDT", end_time=eval_time)

    report = run_forward_campaign_batch(
        market="binance_spot",
        symbols=["BTC/USDT"],
        execute_paper_trades=False,
        evaluate_scorecard=False,
        as_of=eval_time,
        paper_store=p_store,
        candles_by_symbol={"BTC/USDT": candles},
    )

    print_campaign_tearsheet(report)
    captured = capsys.readouterr().out
    assert "WTSE CONTROLLED FORWARD PAPER-TRADING CAMPAIGN TEARSHEET" in captured
    assert "BATCH SUMMARY" in captured
    assert "SYMBOL EVALUATION OUTCOMES" in captured
