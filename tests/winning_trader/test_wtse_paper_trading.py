"""Deterministic unit and integration tests for WTSE paper trading adapter (TASK-WTSE-006)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from api.app import wtse_analyze
from api.runtime import get_wtse_analyze_payload
from api.schemas import WTSEAnalyzeRequest
from fastapi import Response
from models.decision import DecisionState
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.engine.file_store import FilePredictionValidationStore
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeResult,
    WTSEPaperTradeStatus,
    WTSEPaperTradingAdapter,
    auto_paper_trade_wtse_decision,
    auto_paper_trade_wtse_decisions,
    is_paper_trading_enabled,
)
from winning_trader.contracts.decision import WTSEDecision
from winning_trader.regime.regime_state import MarketRegime

KARACHI_TZ = ZoneInfo("Asia/Karachi")


def _make_wtse_decision(
    *,
    decision_id: str = "dec-test-1",
    symbol: str = "BTC/USDT",
    market: str = "crypto:binance",
    decision_state: DecisionState = DecisionState.BUY,
    entry_reference: float = 50_000.0,
    stop_loss_reference: float = 48_000.0,
    take_profit_reference: float = 55_000.0,
    position_size: float = 0.5,
    confidence: float = 0.85,
    risk_verdict: str = "APPROVED",
    timestamp: datetime | None = None,
) -> WTSEDecision:
    return WTSEDecision(
        decision_id=decision_id,
        symbol=symbol,
        market=market,
        timestamp=timestamp or datetime(2026, 6, 1, 12, 0, tzinfo=UTC),
        regime=MarketRegime.BULLISH,
        strategy_id="strat_ema_cross",
        strategy_name="EMA Crossover",
        decision_state=decision_state,
        entry_reference=entry_reference,
        stop_loss_reference=stop_loss_reference,
        take_profit_reference=take_profit_reference,
        reward_to_risk=2.5,
        position_size=position_size,
        confidence=confidence,
        risk_verdict=risk_verdict,
        rejection_reasons=() if risk_verdict == "APPROVED" else ("Risk limits exceeded",),
        explanation="Synthetic WTSE test decision",
        metadata={
            "ml_prediction": {
                "status": "AVAILABLE",
                "model_name": "wtse_baseline_ml_model",
                "model_version": "1.0.0",
                "direction": "BUY" if decision_state == DecisionState.BUY else "SELL",
                "confidence": 0.85,
                "probabilities": {
                    "BUY": 0.85 if decision_state == DecisionState.BUY else 0.10,
                    "SELL": 0.85 if decision_state == DecisionState.SELL else 0.10,
                    "HOLD": 0.05,
                },
            }
        },
    )


def test_t01_feature_flag_disabled_by_default(tmp_path: Path) -> None:
    """Test T01: Paper trading is disabled by default and bypasses execution fail-closed."""
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance")
    decision = _make_wtse_decision()

    # Explicitly disabled
    res = auto_paper_trade_wtse_decision(decision, store=store, enabled=False)

    assert res.status == WTSEPaperTradeStatus.SKIPPED_DISABLED
    assert res.executed is False
    assert len(store.list_orders()) == 0
    assert len(store.list_fills()) == 0


def test_t02_directional_buy_execution_success(tmp_path: Path) -> None:
    """Test T02: Directional BUY decision executes into durable store with valid fill and position."""
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance")
    decision = _make_wtse_decision(
        decision_id="dec-buy-001",
        symbol="BTC/USDT",
        market="crypto:binance",
        decision_state=DecisionState.BUY,
        entry_reference=50_000.0,
        position_size=0.1,
    )

    res = auto_paper_trade_wtse_decision(decision, store=store, enabled=True)

    assert res.status == WTSEPaperTradeStatus.FILLED
    assert res.executed is True
    assert res.side in ("buy", "BUY")
    assert res.fill_price is not None and res.fill_price > 0.0
    assert res.quantity == 0.1

    # Verify disk persistence in FilePaperTradingStore
    orders = store.list_orders()
    fills = store.list_fills()
    positions = store.list_positions()

    assert len(orders) == 1
    assert len(fills) == 1
    assert len(positions) == 1
    assert positions[0].symbol == "BTC/USDT"
    assert positions[0].side == PaperOrderSide.BUY
    assert store.open_for_symbol("BTC/USDT") is not None


def test_t03_directional_sell_closes_open_position(tmp_path: Path) -> None:
    """Test T03: Directional SELL decision closes open BUY position and realizes PnL."""
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance")

    # Step 1: Open BUY position at 50,000
    buy_dec = _make_wtse_decision(
        decision_id="dec-buy-002",
        symbol="ETH/USDT",
        market="crypto:binance",
        decision_state=DecisionState.BUY,
        entry_reference=3_000.0,
        position_size=1.0,
        timestamp=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    buy_res = auto_paper_trade_wtse_decision(buy_dec, store=store, enabled=True)
    assert buy_res.status == WTSEPaperTradeStatus.FILLED
    assert store.open_for_symbol("ETH/USDT") is not None

    # Step 2: Execute SELL decision at higher price 3,500
    sell_dec = _make_wtse_decision(
        decision_id="dec-sell-002",
        symbol="ETH/USDT",
        market="crypto:binance",
        decision_state=DecisionState.SELL,
        entry_reference=3_500.0,
        position_size=1.0,
        timestamp=datetime(2026, 6, 1, 14, 0, tzinfo=UTC),
    )
    sell_res = auto_paper_trade_wtse_decision(sell_dec, store=store, enabled=True)

    assert sell_res.status == WTSEPaperTradeStatus.FILLED
    assert sell_res.executed is True
    assert sell_res.side in ("sell", "SELL")

    # Verify open positions is now None and PnL ledger has entries for open and close
    assert store.open_for_symbol("ETH/USDT") is None
    pnl_entries = store.list_pnl_entries()
    assert len(pnl_entries) == 2
    assert pnl_entries[-1].symbol == "ETH/USDT"
    assert pnl_entries[-1].realized_pnl > 0.0  # bought at ~3000, sold at ~3500


def test_t04_non_directional_decisions_skipped(tmp_path: Path) -> None:
    """Test T04: Non-directional WAIT and HOLD decisions are safely skipped without orders."""
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance")

    wait_dec = _make_wtse_decision(decision_id="dec-wait", decision_state=DecisionState.WAIT)
    hold_dec = _make_wtse_decision(decision_id="dec-hold", decision_state=DecisionState.HOLD)

    res_wait = auto_paper_trade_wtse_decision(wait_dec, store=store, enabled=True)
    res_hold = auto_paper_trade_wtse_decision(hold_dec, store=store, enabled=True)

    assert res_wait.status == WTSEPaperTradeStatus.SKIPPED_NON_DIRECTIONAL
    assert res_hold.status == WTSEPaperTradeStatus.SKIPPED_NON_DIRECTIONAL
    assert len(store.list_orders()) == 0


def test_t05_psx_session_gate_enforcement(tmp_path: Path) -> None:
    """Test T05: PSX market session gate strictly blocks out-of-session orders."""
    store = FilePaperTradingStore(
        base_dir=tmp_path / "psx",
        market_id="psx",
        quote_currency="PKR",
    )

    # 1. Closed: Sunday afternoon in Karachi
    sunday_ts = datetime(2026, 6, 7, 12, 0, tzinfo=KARACHI_TZ)
    dec_sunday = _make_wtse_decision(
        decision_id="dec-psx-sun",
        symbol="OGDC",
        market="psx",
        decision_state=DecisionState.BUY,
        entry_reference=120.0,
        timestamp=sunday_ts,
    )
    res_closed = auto_paper_trade_wtse_decision(dec_sunday, store=store, enabled=True)

    assert res_closed.status == WTSEPaperTradeStatus.SKIPPED_MARKET_CLOSED
    assert res_closed.executed is False
    assert len(store.list_orders()) == 0

    # 2. Open: Wednesday at 11:00 AM PKT
    wednesday_ts = datetime(2026, 6, 3, 11, 0, tzinfo=KARACHI_TZ)
    dec_wed = _make_wtse_decision(
        decision_id="dec-psx-wed",
        symbol="OGDC",
        market="psx",
        decision_state=DecisionState.BUY,
        entry_reference=120.0,
        timestamp=wednesday_ts,
    )
    res_open = auto_paper_trade_wtse_decision(dec_wed, store=store, enabled=True)

    assert res_open.status == WTSEPaperTradeStatus.REJECTED_EXECUTION_SCOPE
    assert res_open.executed is False
    assert len(store.list_orders()) == 0


def test_t06_crypto_24_7_session_eligibility(tmp_path: Path) -> None:
    """Test T06: Crypto spot markets are 24/7/365 eligible across any day and hour."""
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance")

    # Sunday 03:00 AM UTC
    sunday_midnight = datetime(2026, 6, 7, 3, 0, tzinfo=UTC)
    dec = _make_wtse_decision(
        decision_id="dec-crypto-sun",
        symbol="SOL/USDT",
        market="crypto:binance",
        decision_state=DecisionState.BUY,
        entry_reference=150.0,
        timestamp=sunday_midnight,
    )
    res = auto_paper_trade_wtse_decision(dec, store=store, enabled=True)

    assert res.status == WTSEPaperTradeStatus.FILLED
    assert res.executed is True


def test_t07_pmex_fail_closed_rejection(tmp_path: Path) -> None:
    """Test T07: PMEX market execution is rejected fail-closed as unsupported."""
    store = FilePaperTradingStore(base_dir=tmp_path / "pmex", market_id="pmex")
    dec = _make_wtse_decision(
        decision_id="dec-pmex",
        symbol="GOLD",
        market="pmex",
        decision_state=DecisionState.BUY,
    )

    res = auto_paper_trade_wtse_decision(dec, store=store, enabled=True)

    assert res.status == WTSEPaperTradeStatus.SKIPPED_PMEX_UNSUPPORTED
    assert res.executed is False
    assert len(store.list_orders()) == 0


def test_t08_deterministic_idempotency_duplicate_rejection(tmp_path: Path) -> None:
    """Test T08: Repeated ingestion of identical decision is deduplicated deterministically."""
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance")
    dec = _make_wtse_decision(decision_id="dec-idempotent-001")

    # Call 1: Success
    res1 = auto_paper_trade_wtse_decision(dec, store=store, enabled=True)
    assert res1.status == WTSEPaperTradeStatus.FILLED

    # Call 2: Duplicate rejected
    res2 = auto_paper_trade_wtse_decision(dec, store=store, enabled=True)
    assert res2.status == WTSEPaperTradeStatus.SKIPPED_DUPLICATE
    assert res2.executed is False

    # Store must contain exactly 1 order
    assert len(store.list_orders()) == 1


def test_t09_dual_prediction_validation_logging(tmp_path: Path) -> None:
    """Test T09: Dual prediction logging persists PredictionRecords to durable store when requested."""
    pt_store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance")
    pred_store = FilePredictionValidationStore(base_dir=tmp_path / "validation")

    dec = _make_wtse_decision(
        decision_id="dec-dual-log",
        symbol="BTC/USDT",
        market="crypto:binance",
        decision_state=DecisionState.BUY,
    )

    res = auto_paper_trade_wtse_decision(
        dec,
        store=pt_store,
        enabled=True,
        auto_log_predictions=True,
        prediction_store=pred_store,
    )

    assert res.status == WTSEPaperTradeStatus.FILLED
    assert res.prediction_logged is True
    assert res.predictions_count == 3  # 1h, 4h, 24h horizons

    # Verify records in prediction store
    preds = pred_store.list_predictions()
    assert len(preds) == 3
    horizons = {p.prediction_horizon_bars for p in preds}
    assert horizons == {1, 4, 24}


def test_t10_api_analyze_paper_trade_wireup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test T10: Direct API wtse_analyze invocation with paper_trade=True executes simulated trade."""
    monkeypatch.setenv("PAPER_TRADING_STORAGE_DIR", str(tmp_path / "api_paper"))
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")

    # Generate synthetic candles
    candles = []
    base_t = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    for i in range(25):
        p = 50_000.0 + i * 100.0
        candles.append({
            "timestamp": (base_t + timedelta(hours=i)).isoformat(),
            "open": p,
            "high": p + 50.0,
            "low": p - 50.0,
            "close": p + 10.0,
            "volume": 1000.0,
        })

    req = WTSEAnalyzeRequest(
        symbol="BTC/USDT",
        market="binance_spot",
        candles=candles,
        paper_trade=True,
    )
    res = Response()
    data = wtse_analyze(res, req)

    assert "decision_id" in data
    assert "paper_trade" in data
    pt_data = data["paper_trade"]
    assert pt_data is not None
    assert "status" in pt_data
    # If decision was actionable (BUY/SELL), it executed; if WAIT/HOLD, it skipped non-directional
    assert pt_data["status"] in ("FILLED", "SKIPPED_NON_DIRECTIONAL")
