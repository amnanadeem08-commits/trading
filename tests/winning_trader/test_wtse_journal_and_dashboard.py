"""Unit, traceability, and AST tests for WTSE Decision Journaling & Dashboard (TASK-WTSE-007).

Verifies:
- Stable SHA-256 signal digest (zero reliance on process-salted Python hash()).
- Collision-free position IDs across re-entries of identical symbol and side.
- End-to-end decision-to-ledger traceability reconstruction.
- Read-only paper performance aggregation without store mutation.
- Dashboard AST and layout compliance (opt-in default False, feature-flag check, simulation disclaimer).
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path
import pytest

from models.decision import DecisionSource, DecisionState
from models.prediction import SignalDirection
from paper_trading.contracts import (
    PaperJournalEntry,
    PaperJournalTradeState,
    PaperOrderRequest,
    PaperOrderSide,
    PaperSessionStatus,
    SimulatedFill,
)
from paper_trading.contracts.ledger import (
    PnLLedgerEntry,
    PositionLedgerEntry,
    PositionStatus,
)
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.file_store import FilePredictionValidationStore
from winning_trader.contracts import WTSEDecision
from winning_trader.reporting import (
    compute_paper_performance_summary,
    derive_stable_position_id,
    derive_stable_signal_id,
    get_wtse_traceability_record,
    list_wtse_traceability_records,
)


# ---------------------------------------------------------------------------
# 1. Deterministic Identifier Tests
# ---------------------------------------------------------------------------


def test_t01_stable_sha256_signal_id_derivation():
    """derive_stable_signal_id produces deterministic, repeatable IDs without Python hash()."""
    id1 = derive_stable_signal_id("wtse_dec_123", "BTC/USDT", 0, "BUY", 50000.0)
    id2 = derive_stable_signal_id("wtse_dec_123", "BTC/USDT", 0, "BUY", 50000.0)
    assert id1 == id2
    assert id1.startswith("sig-wtse-")
    assert len(id1) == len("sig-wtse-") + 16

    # Divergent parameters produce distinct IDs
    id3 = derive_stable_signal_id("wtse_dec_124", "BTC/USDT", 0, "BUY", 50000.0)
    assert id1 != id3


def test_t02_collision_free_position_id_derivation():
    """derive_stable_position_id guarantees uniqueness across re-entries of identical symbol and side."""
    pos1 = derive_stable_position_id("crypto", "BTC/USDT", "BUY", "fill_001")
    pos2 = derive_stable_position_id("crypto", "BTC/USDT", "BUY", "fill_002")
    assert pos1 != pos2
    assert "fill_001" in pos1
    assert "fill_002" in pos2
    assert pos1 == "pos_crypto_BTC_USDT_buy_fill_001"


# ---------------------------------------------------------------------------
# 2. Decision Traceability & Audit Trail Tests
# ---------------------------------------------------------------------------


def test_t03_traceability_resolution_with_populated_stores(tmp_path: Path):
    """get_wtse_traceability_record correctly links decision across all paper & validation stores."""
    paper_dir = tmp_path / "paper_data"
    val_dir = tmp_path / "val_data"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")
    v_store = FilePredictionValidationStore(base_dir=val_dir)

    dec_id = "test_dec_trace_001"
    sess_id = f"sess_paper_wtse_{dec_id}"
    req_id = f"req_paper_wtse_{dec_id}"
    fill_id = f"fill_{req_id}_1"
    sig_id = derive_stable_signal_id(dec_id, "BTC/USDT", 0, "BUY", 65000.0)
    pos_id = derive_stable_position_id("crypto", "BTC/USDT", "BUY", fill_id)

    # 1. Record Order
    order = PaperOrderRequest(
        request_id=req_id,
        session_id=sess_id,
        signal_id=sig_id,
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        side=PaperOrderSide.BUY,
        decision=DecisionState.BUY,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.85,
        reference_price=65000.0,
        quantity=0.1,
        invalidation_condition="Stop loss level breached",
        risk_exposure_impact="Low",
        prompt_version="none",
        feature_snapshot_version="1.0.0",
    )
    p_store.record_order(order)

    # 2. Record Fill
    fill = SimulatedFill(
        fill_id=fill_id,
        trade_id=f"trd_{req_id}",
        session_id=sess_id,
        request_id=req_id,
        signal_id=sig_id,
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=0.1,
        reference_price=65000.0,
        fill_price=65000.0,
        slippage=0.0,
        commission=6.5,
        spread=0.0,
        notional=6500.0,
        filled_at=datetime.now(UTC),
    )
    p_store.record_fill(fill)

    # 3. Record Position
    pos = PositionLedgerEntry(
        position_id=pos_id,
        trade_id=f"trd_{req_id}",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=0.1,
        entry_price=65000.0,
        fill_price=65000.0,
        status=PositionStatus.OPEN,
        opened_at=datetime.now(UTC),
        fill_id=fill_id,
    )
    p_store.record_position(pos)

    # 4. Record PnL
    pnl = PnLLedgerEntry(
        trade_id=f"trd_{req_id}",
        position_id=pos_id,
        symbol="BTC/USDT",
        market="crypto:binance",
        realized_pnl=120.0,
        unrealized_pnl=250.0,
        commission=6.5,
        slippage=0.0,
        running_equity=100363.5,
        drawdown=0.0,
        timestamp=datetime.now(UTC),
        fill_id=fill_id,
    )
    p_store.record_pnl(pnl)

    # 5. Record Journal Entry
    jrn = PaperJournalEntry(
        journal_id=f"jrn_{sess_id}",
        session_id=sess_id,
        signal_id=sig_id,
        fill_id=fill_id,
        position_id=pos_id,
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        direction=DecisionState.BUY,
        trade_state=PaperJournalTradeState.OPEN,
        lifecycle_status="filled",
        session_status=PaperSessionStatus.FILLED,
        risk_decision=DecisionState.BUY,
        risk_gate_passed=True,
        recorded_at=datetime.now(UTC),
        entry_price=65000.0,
        realized_pnl=120.0,
        unrealized_pnl=250.0,
    )
    p_store.record_journal_entry(jrn)

    # 6. Record Prediction
    pred = PredictionRecord(
        prediction_id=f"pred_{sig_id}_h1",
        signal_id=sig_id,
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        timeframe="1h",
        predicted_at=datetime.now(UTC),
        prediction_horizon_bars=1,
        validation_due_at=datetime.now(UTC),
        predicted_direction=SignalDirection.BUY,
        confidence=0.82,
        model_reference="wtse_v1",
        reference_price=65000.0,
    )
    v_store.record_prediction(pred)

    # Reconstruct Traceability Record
    rec = get_wtse_traceability_record(
        decision_id=dec_id,
        store=p_store,
        validation_store=v_store,
    )

    assert rec.decision_id == dec_id
    assert rec.signal_id == sig_id
    assert rec.session_id == sess_id
    assert rec.client_order_id == req_id
    assert rec.order_status == "FILLED"
    assert rec.fill_id == fill_id
    assert rec.fill_price == 65000.0
    assert rec.position_id == pos_id
    assert rec.position_status == "OPEN"
    assert rec.realized_pnl == 120.0
    assert rec.journal_id == f"jrn_{sess_id}"
    assert rec.journal_state == "open"
    assert rec.risk_gate_passed is True
    assert len(rec.prediction_ids) == 1
    assert rec.prediction_ids[0] == f"pred_{sig_id}_h1"


def test_t04_traceability_graceful_handling_empty_stores():
    """get_wtse_traceability_record gracefully handles uninitialized or None stores."""
    rec = get_wtse_traceability_record(
        decision_id="dec_empty_001",
        store=None,
        validation_store=None,
    )
    assert rec.decision_id == "dec_empty_001"
    assert rec.signal_id is None
    assert rec.fill_id is None
    assert rec.realized_pnl is None
    assert rec.prediction_ids == ()


# ---------------------------------------------------------------------------
# 3. Paper Performance Aggregator Tests
# ---------------------------------------------------------------------------


def test_t05_paper_performance_summary_computation(tmp_path: Path):
    """compute_paper_performance_summary aggregates trades, win rate, and equity points without store mutation."""
    paper_dir = tmp_path / "paper_perf"
    p_store = FilePaperTradingStore(base_dir=paper_dir, market_id="crypto:binance")

    # Seed 3 PnL records (2 wins, 1 loss)
    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="trd_1",
            position_id="pos_1",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=500.0,
            commission=5.0,
            slippage=0.0,
            running_equity=100500.0,
            drawdown=0.0,
            timestamp=datetime.now(UTC),
            fill_id="fill_1",
        )
    )
    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="trd_2",
            position_id="pos_2",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=-200.0,
            commission=5.0,
            slippage=0.0,
            running_equity=100300.0,
            drawdown=200.0,
            timestamp=datetime.now(UTC),
            fill_id="fill_2",
        )
    )
    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="trd_3",
            position_id="pos_3",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=300.0,
            commission=5.0,
            slippage=0.0,
            running_equity=100600.0,
            drawdown=0.0,
            timestamp=datetime.now(UTC),
            fill_id="fill_3",
        )
    )

    summary = compute_paper_performance_summary(p_store, initial_equity=100_000.0)

    assert summary.total_trades == 3
    assert summary.winning_trades == 2
    assert summary.losing_trades == 1
    assert pytest.approx(summary.win_rate, 0.01) == 0.67
    assert summary.gross_profit == 800.0
    assert summary.gross_loss == 200.0
    assert summary.net_realized_pnl == 600.0
    assert summary.profit_factor == 4.0
    assert len(summary.equity_curve) == 4  # 1 initial anchor + 3 trades
    assert summary.equity_curve[-1].equity == 100_600.0


# ---------------------------------------------------------------------------
# 4. Dashboard AST & Safety Controls Verification
# ---------------------------------------------------------------------------


def test_t06_dashboard_ast_and_paper_safety_controls():
    """Verify dashboard.py syntax, opt-in default False, feature-flag check, and disclaimers."""
    source_path = Path("dashboard.py")
    assert source_path.exists(), "dashboard.py must exist in repository root"
    source = source_path.read_text(encoding="utf-8")

    # 1. Structural AST parse
    tree = ast.parse(source, filename="dashboard.py")
    funcs = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert "render_wtse_page" in funcs

    # 2. Checkbox default False and key
    assert 'key="wtse_paper_trade_toggle"' in source
    assert "value=False" in source

    # 3. Feature flag check
    assert "is_paper_trading_enabled" in source

    # 4. Simulation disclaimers
    assert "SIMULATED PAPER TRADING ACTIVE" in source
    assert "SIMULATED PERFORMANCE DISCLAIMER" in source

    # 5. Inspection tabs
    assert "Decision Audit Trail & Journal" in source
    assert "Open Positions & Portfolio" in source
    assert "Simulated Equity & Metrics" in source
