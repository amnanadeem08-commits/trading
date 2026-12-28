"""Dedicated test suite for WTSE Live Candle Adapter & Strategy Performance Attribution (Sprint-013 / TASK-WTSE-008).

Verifies:
- T01: ConnectorCandleAdapter supplies >= 20 valid chronological UTC candles to WTSE analyze flow.
- T02: Feeds with fewer than 20 candles fail closed with DecisionState.WAIT and diagnostic explanation.
- T03: Stale candle feeds exceeding threshold fail closed.
- T04: Deterministic 1:1 join between WTSE traceability/order metadata and PnL ledger rows.
- T05: Multi-strategy attribution metrics (win rate, profit factor, net PnL, fee drag, drawdowns).
- T06: Legacy / unattributed trades are transparently grouped into UNATTRIBUTED without crash.
- T07: Dashboard AST compliance and strictly read-only execution safety.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
import pandas as pd
import pytest

from api.runtime import get_wtse_analyze_payload, resolve_wtse_candles
from market_data.adapters.connector_candle_adapter import dataframe_to_candles
from models.decision import DecisionSource, DecisionState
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
from winning_trader.reporting.strategy_performance import (
    MultiStrategyPerformanceReport,
    StrategyPerformanceSummary,
    compute_strategy_performance_summary,
)


def _make_order(
    request_id: str,
    session_id: str,
    signal_id: str,
    symbol_id: str = "BTC/USDT",
    market_id: str = "crypto",
    quantity: float = 1.0,
    reference_price: float = 50000.0,
    metadata: dict[str, Any] | None = None,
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
        confidence=0.85,
        reference_price=reference_price,
        quantity=quantity,
        invalidation_condition="Stop loss level breached",
        risk_exposure_impact="Low",
        prompt_version="none",
        feature_snapshot_version="1.0.0",
        metadata=metadata or {},
    )


def _make_fill(
    fill_id: str,
    trade_id: str,
    session_id: str,
    request_id: str,
    signal_id: str,
    symbol_id: str = "BTC/USDT",
    market_id: str = "crypto",
    quantity: float = 1.0,
    price: float = 50000.0,
    commission: float = 5.0,
    slippage: float = 0.0,
    spread: float = 0.0,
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
        quantity=quantity,
        reference_price=price,
        fill_price=price,
        commission=commission,
        slippage=slippage,
        spread=spread,
        notional=quantity * price,
        filled_at=datetime.now(UTC),
    )


def _generate_synthetic_candle_dicts(
    count: int = 25,
    start_time: datetime | None = None,
    step_minutes: int = 60,
    base_price: float = 100.0,
) -> list[dict[str, Any]]:
    """Helper to generate chronological OHLCV candle dictionaries."""
    start = start_time or (datetime.now(UTC) - timedelta(minutes=count * step_minutes))
    candles = []
    for i in range(count):
        ts = start + timedelta(minutes=i * step_minutes)
        p = base_price + i * 0.5
        candles.append(
            {
                "timestamp": ts.isoformat(),
                "open": p - 0.2,
                "high": p + 0.8,
                "low": p - 0.5,
                "close": p,
                "volume": 1000.0 + i * 10,
            }
        )
    return candles


# ---------------------------------------------------------------------------
# T01: ConnectorCandleAdapter supplies valid candles to WTSE
# ---------------------------------------------------------------------------


def test_t01_connector_candle_adapter_supplies_valid_candles_to_wtse():
    """ConnectorCandleAdapter produces chronological UTC candles accepted by analyze payload."""
    raw = _generate_synthetic_candle_dicts(count=60, base_price=50000.0)
    df = pd.DataFrame(raw)

    candles = dataframe_to_candles(df, symbol_id="BTC/USDT", dataset_id="binance_spot")
    assert len(candles) == 60
    for c in candles:
        assert c.timestamp.tzinfo is not None
        assert c.high >= c.low
        assert c.high >= c.open
        assert c.high >= c.close
        assert c.low <= c.close
        assert c.volume >= 0

    envelope = get_wtse_analyze_payload({
        "symbol": "BTC/USDT",
        "market": "binance_spot",
        "timeframe": "1h",
        "candles": raw,
    })
    payload = envelope.payload
    assert payload["symbol"] == "BTC/USDT"
    assert payload["data_quality_ok"] is True
    assert "insufficient_candles" not in payload.get("rejection_reasons", [])


# ---------------------------------------------------------------------------
# T02: Insufficient candles fail closed
# ---------------------------------------------------------------------------


def test_t02_insufficient_candles_fails_closed():
    """Feeds with fewer than 20 valid candles fail closed with DecisionState.WAIT."""
    raw_10 = _generate_synthetic_candle_dicts(count=10)
    envelope = get_wtse_analyze_payload({
        "symbol": "BTC/USDT",
        "market": "binance_spot",
        "timeframe": "1h",
        "candles": raw_10,
    })
    payload = envelope.payload
    assert payload["decision_state"] == "WAIT"
    assert payload["data_quality_ok"] is False
    assert any("insufficient_candles" in r for r in payload["rejection_reasons"])
    assert "minimum 20 required" in payload["explanation"]


# ---------------------------------------------------------------------------
# T03: Stale candle feed fails closed
# ---------------------------------------------------------------------------


def test_t03_stale_candle_feed_fails_closed():
    """Data older than configured stale threshold fails closed with WAIT."""
    ancient_time = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
    raw_stale = _generate_synthetic_candle_dicts(count=25, start_time=ancient_time)
    eval_as_of = datetime(2025, 1, 10, 0, 0, tzinfo=UTC)

    envelope = get_wtse_analyze_payload({
        "symbol": "BTC/USDT",
        "market": "binance_spot",
        "timeframe": "1h",
        "candles": raw_stale,
        "as_of": eval_as_of.isoformat(),
        "stale_threshold_seconds": 3600.0,
    })
    payload = envelope.payload
    assert payload["decision_state"] == "WAIT"
    assert payload["data_quality_ok"] is False
    assert any("stale_candle_data" in r for r in payload["rejection_reasons"])


# ---------------------------------------------------------------------------
# T04: Deterministic Traceability to PnL join
# ---------------------------------------------------------------------------


def test_t04_deterministic_traceability_pnl_join(tmp_path: Path):
    """WTSETraceabilityRecord / order metadata deterministically joins with PnLLedgerEntry."""
    p_store = FilePaperTradingStore(base_dir=tmp_path / "paper_store_t04")

    # Record order with strategy metadata
    p_store.record_order(
        _make_order(
            request_id="req_t04",
            session_id="sess_t04",
            signal_id="sig_t04",
            symbol_id="BTC/USDT",
            market_id="crypto:binance",
            quantity=1.0,
            reference_price=50000.0,
            metadata={
                "strategy_id": "strat_ema_rsi",
                "strategy_name": "EMA Crossover RSI",
            },
        )
    )

    # Record fill
    fill = p_store.record_fill(
        _make_fill(
            fill_id="fill_t04",
            trade_id="trd_t04",
            session_id="sess_t04",
            request_id="req_t04",
            signal_id="sig_t04",
            symbol_id="BTC/USDT",
            market_id="crypto:binance",
            quantity=1.0,
            price=50000.0,
            commission=5.0,
            slippage=2.0,
        )
    )

    # Record closing PnL
    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="trd_t04",
            position_id="pos_t04",
            symbol="BTC/USDT",
            market="crypto:binance",
            realized_pnl=750.0,
            commission=5.0,
            slippage=2.0,
            running_equity=100750.0,
            drawdown=0.0,
            timestamp=datetime.now(UTC),
            fill_id="fill_t04",
        )
    )

    report = compute_strategy_performance_summary(p_store)

    assert len(report.strategies) == 1
    strat = report.strategies[0]
    assert strat.strategy_id == "strat_ema_rsi"
    assert strat.strategy_name == "EMA Crossover RSI"
    assert strat.total_trades == 1
    assert strat.winning_trades == 1
    assert strat.net_realized_pnl == 750.0
    assert strat.profit_factor == 999.99
    assert strat.total_fees_and_costs == 7.0


# ---------------------------------------------------------------------------
# T05: Multi-Strategy Attribution Metrics
# ---------------------------------------------------------------------------


def test_t05_multi_strategy_attribution_metrics(tmp_path: Path):
    """Accurately attributes win rates, profit factor, net PnL, and fees across distinct strategies."""
    p_store = FilePaperTradingStore(base_dir=tmp_path / "paper_store_t05")

    # Strategy 1: "EMA Crossover RSI" (2 wins: +$400, +$600, 1 loss: -$200 => WinRate: 66.7%, Net: $800, PF: 5.0)
    for i, (pnl, fee) in enumerate([(400.0, 5.0), (600.0, 5.0), (-200.0, 5.0)]):
        req_id = f"req_ema_{i}"
        fill_id = f"fill_ema_{i}"
        p_store.record_order(
            _make_order(
                request_id=req_id,
                session_id=f"sess_ema_{i}",
                signal_id=f"sig_ema_{i}",
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                quantity=1.0,
                reference_price=50000.0,
                metadata={"strategy_id": "strat_ema", "strategy_name": "EMA Crossover RSI"},
            )
        )
        p_store.record_fill(
            _make_fill(
                fill_id=fill_id,
                trade_id=f"trd_ema_{i}",
                session_id=f"sess_ema_{i}",
                request_id=req_id,
                signal_id=f"sig_ema_{i}",
                symbol_id="BTC/USDT",
                market_id="crypto:binance",
                quantity=1.0,
                price=50000.0,
                commission=fee,
                slippage=0.0,
            )
        )
        p_store.record_pnl(
            PnLLedgerEntry(
                trade_id=f"trd_ema_{i}",
                position_id=f"pos_ema_{i}",
                symbol="BTC/USDT",
                market="crypto:binance",
                realized_pnl=pnl,
                commission=fee,
                slippage=0.0,
                running_equity=100000.0 + pnl,
                drawdown=200.0 if pnl < 0 else 0.0,
                timestamp=datetime.now(UTC),
                fill_id=fill_id,
            )
        )

    # Strategy 2: "Bollinger Mean Reversion" (1 win: +$300, 1 loss: -$300 => WinRate: 50.0%, Net: $0, PF: 1.0)
    for i, (pnl, fee) in enumerate([(300.0, 10.0), (-300.0, 10.0)]):
        req_id = f"req_bb_{i}"
        fill_id = f"fill_bb_{i}"
        p_store.record_order(
            _make_order(
                request_id=req_id,
                session_id=f"sess_bb_{i}",
                signal_id=f"sig_bb_{i}",
                symbol_id="ETH/USDT",
                market_id="crypto:binance",
                quantity=10.0,
                reference_price=3000.0,
                metadata={"strategy_id": "strat_bb", "strategy_name": "Bollinger Mean Reversion"},
            )
        )
        p_store.record_fill(
            _make_fill(
                fill_id=fill_id,
                trade_id=f"trd_bb_{i}",
                session_id=f"sess_bb_{i}",
                request_id=req_id,
                signal_id=f"sig_bb_{i}",
                symbol_id="ETH/USDT",
                market_id="crypto:binance",
                quantity=10.0,
                price=3000.0,
                commission=fee,
                slippage=0.0,
            )
        )
        p_store.record_pnl(
            PnLLedgerEntry(
                trade_id=f"trd_bb_{i}",
                position_id=f"pos_bb_{i}",
                symbol="ETH/USDT",
                market="crypto:binance",
                realized_pnl=pnl,
                commission=fee,
                slippage=0.0,
                running_equity=100000.0 + pnl,
                drawdown=300.0 if pnl < 0 else 0.0,
                timestamp=datetime.now(UTC),
                fill_id=fill_id,
            )
        )

    report = compute_strategy_performance_summary(p_store)

    assert len(report.strategies) == 2
    strat_map = {s.strategy_name: s for s in report.strategies}

    ema = strat_map["EMA Crossover RSI"]
    assert ema.total_trades == 3
    assert ema.winning_trades == 2
    assert ema.losing_trades == 1
    assert pytest.approx(ema.win_rate, 0.01) == 0.67
    assert ema.gross_profit == 1000.0
    assert ema.gross_loss == 200.0
    assert ema.net_realized_pnl == 800.0
    assert ema.profit_factor == 5.0
    assert ema.total_fees_and_costs == 15.0

    bb = strat_map["Bollinger Mean Reversion"]
    assert bb.total_trades == 2
    assert bb.winning_trades == 1
    assert bb.losing_trades == 1
    assert pytest.approx(bb.win_rate, 0.01) == 0.50
    assert bb.gross_profit == 300.0
    assert bb.gross_loss == 300.0
    assert bb.net_realized_pnl == 0.0
    assert bb.profit_factor == 1.0
    assert bb.total_fees_and_costs == 20.0

    assert report.total_trades == 5
    assert report.net_realized_pnl == 800.0
    assert report.total_fees_and_costs == 35.0


# ---------------------------------------------------------------------------
# T06: Unattributed Trades Handled Transparently
# ---------------------------------------------------------------------------


def test_t06_unattributed_trades_handled_transparently(tmp_path: Path):
    """Legacy or manual trades without strategy linkage are grouped under UNATTRIBUTED."""
    p_store = FilePaperTradingStore(base_dir=tmp_path / "paper_store_t06")

    # Order without strategy metadata
    p_store.record_order(
        _make_order(
            request_id="req_legacy",
            session_id="sess_legacy",
            signal_id="sig_legacy",
            symbol_id="SYS.KA",
            market_id="psx",
            quantity=100.0,
            reference_price=400.0,
            metadata={},  # No strategy metadata
        )
    )

    p_store.record_fill(
        _make_fill(
            fill_id="fill_legacy",
            trade_id="trd_legacy",
            session_id="sess_legacy",
            request_id="req_legacy",
            signal_id="sig_legacy",
            symbol_id="SYS.KA",
            market_id="psx",
            quantity=100.0,
            price=400.0,
            commission=12.0,
            slippage=0.0,
        )
    )

    p_store.record_pnl(
        PnLLedgerEntry(
            trade_id="trd_legacy",
            position_id="pos_legacy",
            symbol="SYS.KA",
            market="psx",
            realized_pnl=1500.0,
            commission=12.0,
            slippage=0.0,
            running_equity=101500.0,
            drawdown=0.0,
            timestamp=datetime.now(UTC),
            fill_id="fill_legacy",
        )
    )

    report = compute_strategy_performance_summary(p_store)

    assert len(report.strategies) == 0
    assert report.unattributed is not None
    assert report.unattributed.strategy_name == "UNATTRIBUTED"
    assert report.unattributed.total_trades == 1
    assert report.unattributed.net_realized_pnl == 1500.0
    assert report.unattributed.total_fees_and_costs == 12.0
    assert report.total_trades == 1
    assert report.net_realized_pnl == 1500.0


# ---------------------------------------------------------------------------
# T07: Dashboard AST & Read-Only Safety
# ---------------------------------------------------------------------------


def test_t07_dashboard_ast_and_read_only_safety():
    """Verify dashboard.py renders the Strategy Attribution tab in read-only mode."""
    dash_path = Path("dashboard.py")
    assert dash_path.exists()
    content = dash_path.read_text(encoding="utf-8")

    tree = ast.parse(content, filename="dashboard.py")
    assert tree is not None

    # Check tab existence
    assert "Strategy Performance Attribution" in content
    assert "compute_strategy_performance_summary" in content

    # Verify no mutating calls in dashboard WTSE page
    # Ensure no store write methods are called in dashboard.py
    for forbidden in ["record_order", "record_fill", "record_position", "record_pnl", "record_journal_entry"]:
        assert forbidden not in content, f"Mutating call {forbidden} found in dashboard.py"
