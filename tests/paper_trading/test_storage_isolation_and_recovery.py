"""Focused regression tests for storage isolation, multi-process consistency & partial-write recovery (TASK-PAPER-014)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from models.decision import DecisionSource, DecisionState
from models.risk import RiskVerdictStatus
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    IntegrityReport,
    PaperCurrencyMismatchError,
    PaperInsufficientCashError,
    PaperJournalEntry,
    PaperJournalTradeState,
    PaperMarketMismatchError,
    PaperOrderRequest,
    PaperOrderSide,
    PaperPortfolioManager,
    PaperSessionStatus,
    PnLLedgerEntry,
    PositionLedgerEntry,
    PositionStatus,
    SimulatedFill,
    auto_paper_trade_scanner_results,
    build_paper_risk_verdict,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from paper_trading.fill.executor import SimulatedFillExecutor
from paper_trading.ledger.pnl_ledger import PnLLedger
from paper_trading.ledger.position_ledger import PositionLedger
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator


@pytest.fixture(autouse=True)
def _clean_state() -> None:
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    yield
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()


def _make_order(
    req_id: str,
    symbol: str,
    market: str,
    side: PaperOrderSide = PaperOrderSide.BUY,
    price: float = 100.0,
    quote_currency: str | None = None,
    quantity: float = 1.0,
) -> PaperOrderRequest:
    return PaperOrderRequest(
        request_id=req_id,
        session_id=f"sess_{req_id}",
        signal_id=f"sig_{req_id}",
        symbol_id=symbol,
        market_id=market,
        quote_currency=quote_currency,
        side=side,
        decision=DecisionState.BUY if side == PaperOrderSide.BUY else DecisionState.SELL,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.9,
        reference_price=price,
        quantity=quantity,
        invalidation_condition="Stop below price",
        risk_exposure_impact="Low",
        prompt_version="1.0",
        feature_snapshot_version="1.0",
    )


def _make_fill(
    fill_id: str,
    order: PaperOrderRequest,
    fill_price: float = 100.0,
    commission: float = 0.1,
) -> SimulatedFill:
    return SimulatedFill(
        fill_id=fill_id,
        trade_id=f"trade_{fill_id}",
        session_id=order.session_id,
        request_id=order.request_id,
        signal_id=order.signal_id,
        symbol_id=order.symbol_id,
        market_id=order.market_id,
        quote_currency=order.quote_currency,
        side=order.side,
        quantity=1.0,
        reference_price=fill_price,
        fill_price=fill_price,
        slippage=0.0,
        commission=commission,
        spread=0.0,
        notional=fill_price * 1.0,
        filled_at=datetime.now(UTC),
    )


def _make_position(
    pos_id: str,
    fill: SimulatedFill,
    status: PositionStatus = PositionStatus.OPEN,
) -> PositionLedgerEntry:
    return PositionLedgerEntry(
        position_id=pos_id,
        symbol=fill.symbol_id,
        market=fill.market_id,
        currency=fill.quote_currency,
        side=fill.side,
        quantity=fill.quantity,
        entry_price=fill.fill_price,
        fill_price=fill.fill_price,
        status=status,
        opened_at=fill.filled_at,
        closed_at=fill.filled_at if status == PositionStatus.CLOSED else None,
        fill_id=fill.fill_id,
        trade_id=fill.trade_id,
    )


def _make_pnl(
    fill: SimulatedFill,
    pos_id: str,
    realized_pnl: float = 0.0,
    running_equity: float = 100_000.0,
) -> PnLLedgerEntry:
    return PnLLedgerEntry(
        trade_id=fill.trade_id,
        position_id=pos_id,
        symbol=fill.symbol_id,
        market=fill.market_id,
        currency=fill.quote_currency,
        realized_pnl=realized_pnl,
        unrealized_pnl=0.0,
        commission=fill.commission,
        slippage=fill.slippage,
        running_equity=running_equity,
        drawdown=0.0,
        timestamp=fill.filled_at,
        fill_id=fill.fill_id,
    )


# ===========================================================================
# Test 1: Crypto (USDT) and PSX (PKR) storage and cash isolation
# ===========================================================================


def test_crypto_and_psx_storage_and_cash_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAPER_TRADING_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")

    # 1. Execute BUY in Crypto (BTC/USDT @ 50,000)
    crypto_row = {
        "symbol": "BTC/USDT",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 50_000.0,
        "stop_loss": 48_000.0,
        "predicted_target": 55_000.0,
        "rsi": 45.0,
        "macd": 1.2,
        "timestamp": "2026-10-24T00:00:00Z",
    }
    crypto_res = auto_paper_trade_scanner_results([crypto_row], default_market_id="crypto:binance")
    assert len(crypto_res) == 1

    # 2. Execute BUY in PSX (OGDC @ 150 PKR)
    psx_row = {
        "symbol": "OGDC",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 150.0,
        "stop_loss": 140.0,
        "predicted_target": 170.0,
        "rsi": 40.0,
        "macd": 0.5,
        "timestamp": "2026-10-26T06:00:00Z",  # Monday 11:00 PKT (in-session)
    }
    psx_res = auto_paper_trade_scanner_results([psx_row], default_market_id="psx")
    # PSX execution is rejected by the Binance Spot-only scope; price ingestion stays read-only.
    assert psx_res == ()

    # 3. Verify files are isolated in respective directories
    crypto_dir = tmp_path / "crypto"
    psx_dir = tmp_path / "psx"
    assert (crypto_dir / "orders.jsonl").exists()
    assert not (psx_dir / "orders.jsonl").exists() or (psx_dir / "orders.jsonl").stat().st_size == 0

    # 4. Check Crypto portfolio state
    crypto_store = FilePaperTradingStore(base_dir=crypto_dir, market_id="crypto:binance", quote_currency="USDT")
    crypto_state = crypto_store.compute_portfolio_state(FillConfig(initial_cash=100_000.0))
    # Notional = 50,000 * 1.0005 = 50,025. Comm = 50.025. Total cash deducted ~ 50,075.025
    assert crypto_state.cash < 100_000.0
    assert crypto_state.cash > 49_000.0
    assert len(crypto_state.open_positions) == 1
    assert crypto_state.open_positions[0].symbol == "BTC/USDT"

    # 5. Check PSX portfolio state using a legacy persisted PSX position (read-only recovery)
    psx_store = FilePaperTradingStore(base_dir=psx_dir, market_id="psx", quote_currency="PKR")
    psx_store.record_position(
        PositionLedgerEntry(
            position_id="pos-legacy-psx",
            symbol="OGDC",
            market="psx",
            currency="PKR",
            side=PaperOrderSide.BUY,
            quantity=10.0,
            entry_price=150.0,
            fill_price=150.075,
            status=PositionStatus.OPEN,
            opened_at=datetime(2026, 10, 26, 6, 0, tzinfo=UTC),
            closed_at=None,
            fill_id="fill-legacy-psx",
            trade_id="tr-legacy-psx",
        )
    )
    psx_state = psx_store.compute_portfolio_state(FillConfig(initial_cash=100_000.0))
    # Legacy open position deducted 10 * 150.075 = 1,500.75 from PSX cash.
    assert psx_state.cash < 100_000.0
    assert psx_state.cash > 98_000.0
    assert len(psx_state.open_positions) == 1
    assert psx_state.open_positions[0].symbol == "OGDC"

    # Crucial: PSX cash is NOT decremented by Crypto 50,000 USDT!
    assert psx_state.cash != crypto_state.cash


# ===========================================================================
# Test 2: Market and Currency Mismatch Rejection
# ===========================================================================


def test_market_and_currency_mismatch_rejection(tmp_path: Path) -> None:
    store = FilePaperTradingStore(
        base_dir=tmp_path,
        market_id="crypto:binance",
        quote_currency="USDT",
    )

    # 1. Market mismatch on store
    psx_order = _make_order("req_psx", "OGDC", "psx", quote_currency="PKR")
    with pytest.raises(PaperMarketMismatchError) as exc_info:
        store.record_order(psx_order)
    assert exc_info.value.expected == "crypto:binance"
    assert exc_info.value.actual == "psx"

    # 2. Currency mismatch on store
    eur_order = _make_order("req_eur", "BTC/EUR", "crypto:binance", quote_currency="EUR")
    with pytest.raises(PaperCurrencyMismatchError) as exc_info:
        store.record_order(eur_order)
    assert exc_info.value.expected == "USDT"
    assert exc_info.value.actual == "EUR"

    # 3. Market mismatch on PaperPortfolioManager
    pos_ledger = PositionLedger()
    pnl_ledger = PnLLedger()
    mgr = PaperPortfolioManager(
        config=FillConfig(initial_cash=10_000.0),
        position_ledger=pos_ledger,
        pnl_ledger=pnl_ledger,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    with pytest.raises(PaperMarketMismatchError):
        mgr.apply_open(
            position_id="pos_1",
            trade_id="trade_1",
            fill_id="fill_1",
            symbol="OGDC",
            market="psx",
            side=PaperOrderSide.BUY,
            quantity=10.0,
            entry_price=150.0,
            fill_price=150.0,
            commission=1.5,
            slippage=0.0,
            timestamp=datetime.now(UTC),
            currency="PKR",
        )

    # 4. Currency mismatch on PaperPortfolioManager
    with pytest.raises(PaperCurrencyMismatchError):
        mgr.apply_open(
            position_id="pos_2",
            trade_id="trade_2",
            fill_id="fill_2",
            symbol="BTC/GBP",
            market="crypto:binance",
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=40_000.0,
            fill_price=40_000.0,
            commission=40.0,
            slippage=0.0,
            timestamp=datetime.now(UTC),
            currency="GBP",
        )


# ===========================================================================
# Test 3: Mixed markets in single store fails closed
# ===========================================================================


def test_mixed_markets_in_single_store_fails_closed(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    # Record crypto position
    order_crypto = _make_order("req_c", "BTC/USDT", "crypto", quote_currency="USDT")
    fill_crypto = _make_fill("fill_c", order_crypto, fill_price=50_000.0)
    pos_crypto = _make_position("pos_c", fill_crypto)
    pnl_crypto = _make_pnl(fill_crypto, "pos_c")
    store.record_transaction(order_crypto, fill_crypto, pos_crypto, pnl_crypto)

    # Record psx position in same store
    order_psx = _make_order("req_p", "OGDC", "psx", quote_currency="PKR")
    fill_psx = _make_fill("fill_p", order_psx, fill_price=150.0)
    pos_psx = _make_position("pos_p", fill_psx)
    pnl_psx = _make_pnl(fill_psx, "pos_p")
    store.record_transaction(order_psx, fill_psx, pos_psx, pnl_psx)

    # Calling compute_portfolio_state on a mixed unseparated store must fail closed
    with pytest.raises(PaperMarketMismatchError) as exc_info:
        store.compute_portfolio_state(FillConfig(initial_cash=100_000.0))
    assert "mixed markets" in str(exc_info.value)


# ===========================================================================
# Test 4: Concurrent BUY attempts against limited cash
# ===========================================================================


def test_concurrent_buy_attempts_against_limited_cash(tmp_path: Path) -> None:
    # Setup store with initial cash of $10,000
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    cfg = FillConfig(initial_cash=10_000.0)

    # Simulate Process 1 BUY of 0.15 BTC @ $60,000 = $9,000 notional (+ comm ~ $9 = $9,009)
    order1 = _make_order("req_1", "BTC/USDT", "crypto", price=60_000.0, quote_currency="USDT", quantity=0.15)
    fill1 = _make_fill("fill_1", order1, fill_price=60_000.0, commission=9.0)
    fill1 = fill1.model_copy(update={"quantity": 0.15, "notional": 9_000.0})
    pos1 = _make_position("pos_1", fill1)
    pnl1 = _make_pnl(fill1, "pos_1", running_equity=9_991.0)

    with store.transaction():
        store.record_transaction(order1, fill1, pos1, pnl1)

    # Process 2 opens the store and reloads fresh state from disk
    store2 = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    state = store2.compute_portfolio_state(cfg)
    assert state.cash < 1_000.0  # Cash is now ~$991

    # Process 2 attempts another BUY of $5,000 notional
    pos_ledger = PositionLedger()
    for p in store2.list_positions():
        pos_ledger.append(p)
    pnl_ledger = PnLLedger()
    for p in store2.list_pnl_entries():
        pnl_ledger.append(p)

    mgr = PaperPortfolioManager(
        config=cfg,
        position_ledger=pos_ledger,
        pnl_ledger=pnl_ledger,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    with pytest.raises(PaperInsufficientCashError) as exc_info:
        mgr.apply_open(
            position_id="pos_2",
            trade_id="trade_2",
            fill_id="fill_2",
            symbol="ETH/USDT",
            market="crypto:binance",
            side=PaperOrderSide.BUY,
            quantity=2.0,
            entry_price=2_500.0,
            fill_price=2_500.0,
            commission=5.0,
            slippage=0.0,
            timestamp=datetime.now(UTC),
            currency="USDT",
        )
    assert exc_info.value.available < 1_000.0


# ===========================================================================
# Test 5: Concurrent duplicate signals and position closes
# ===========================================================================


def test_concurrent_duplicate_signals_and_position_closes(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    cfg = FillConfig(initial_cash=10_000.0)

    # 1. Open BUY position
    order_b = _make_order("req_b", "BTC/USDT", "crypto", price=50_000.0, quote_currency="USDT")
    fill_b = _make_fill("fill_b", order_b, fill_price=50_000.0, commission=50.0)
    pos_b = _make_position("pos_b", fill_b, status=PositionStatus.OPEN)
    pnl_b = _make_pnl(fill_b, "pos_b")
    store.record_transaction(order_b, fill_b, pos_b, pnl_b)

    # 2. First SELL arrives and closes the position
    open_pos = store.open_for_symbol("BTC/USDT")
    assert open_pos is not None

    order_s1 = _make_order("req_s1", "BTC/USDT", "crypto", side=PaperOrderSide.SELL, price=55_000.0, quote_currency="USDT")
    fill_s1 = _make_fill("fill_s1", order_s1, fill_price=55_000.0, commission=55.0)
    pos_s1 = PositionLedgerEntry(
        position_id="pos_b",
        symbol=pos_b.symbol,
        market=pos_b.market,
        currency=pos_b.currency,
        side=PaperOrderSide.BUY,
        quantity=pos_b.quantity,
        entry_price=pos_b.entry_price,
        fill_price=55_000.0,
        status=PositionStatus.CLOSED,
        opened_at=pos_b.opened_at,
        closed_at=fill_s1.filled_at,
        fill_id=fill_s1.fill_id,
        trade_id=fill_s1.trade_id,
    )
    pnl_s1 = _make_pnl(fill_s1, "pos_b", realized_pnl=4_895.0)
    store.record_transaction(order_s1, fill_s1, pos_s1, pnl_s1)

    # 3. Second SELL arrives concurrently from another process or repeated signal
    # It must check open_for_symbol and see that position is already CLOSED!
    open_pos_after = store.open_for_symbol("BTC/USDT")
    assert open_pos_after is None  # Position is closed!

    # Verify realized PnL was recorded exactly once
    pnl_records = [p for p in store.list_pnl_entries() if p.realized_pnl > 0]
    assert len(pnl_records) == 1
    assert pnl_records[0].realized_pnl == 4_895.0


# ===========================================================================
# Test 6: Restart and replay with commissions included in cash reconstruction
# ===========================================================================


def test_restart_and_replay_with_commissions_included(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    cfg = FillConfig(initial_cash=10_000.0)

    # Buy 1 BTC @ 5,000. Comm = 5.0. Cash = 10,000 - 5,000 - 5 = 4,995
    order_b = _make_order("req_b", "BTC/USDT", "crypto", price=5_000.0, quote_currency="USDT")
    fill_b = _make_fill("fill_b", order_b, fill_price=5_000.0, commission=5.0)
    pos_b = _make_position("pos_b", fill_b, status=PositionStatus.OPEN)
    pnl_b = _make_pnl(fill_b, "pos_b")
    store.record_transaction(order_b, fill_b, pos_b, pnl_b)

    # Sell 1 BTC @ 6,000. Comm = 6.0. Realized PnL = 1,000 - 11 = 989. Cash = 4,995 + 6,000 - 6 = 10,989
    order_s = _make_order("req_s", "BTC/USDT", "crypto", side=PaperOrderSide.SELL, price=6_000.0, quote_currency="USDT")
    fill_s = _make_fill("fill_s", order_s, fill_price=6_000.0, commission=6.0)
    # The closed record inherits the side of the original position (BUY)
    pos_s = PositionLedgerEntry(
        position_id="pos_b",
        symbol=pos_b.symbol,
        market=pos_b.market,
        currency=pos_b.currency,
        side=PaperOrderSide.BUY,
        quantity=pos_b.quantity,
        entry_price=pos_b.entry_price,
        fill_price=6_000.0,
        status=PositionStatus.CLOSED,
        opened_at=pos_b.opened_at,
        closed_at=fill_s.filled_at,
        fill_id=fill_s.fill_id,
        trade_id=fill_s.trade_id,
    )
    pnl_s = _make_pnl(fill_s, "pos_b", realized_pnl=989.0)
    store.record_transaction(order_s, fill_s, pos_s, pnl_s)

    # Restart: instantiate fresh store from disk
    store_restarted = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    state = store_restarted.compute_portfolio_state(cfg)

    # Verify cash reconstructed matches exact net cash including both commissions
    assert state.cash == 10_989.0
    assert state.equity == 10_989.0
    assert len(state.open_positions) == 0
    assert len(state.closed_positions) == 1


# ===========================================================================
# Test 7: Injected partial write recovery and integrity report
# ===========================================================================


def test_injected_partial_write_recovery_and_integrity_check(tmp_path: Path) -> None:
    orders_file = tmp_path / "orders.jsonl"
    fills_file = tmp_path / "fills.jsonl"
    positions_file = tmp_path / "positions.jsonl"
    pnl_file = tmp_path / "pnl.jsonl"

    # Inject 1 valid complete transaction
    order1 = _make_order("req_1", "BTC/USDT", "crypto", quote_currency="USDT")
    fill1 = _make_fill("fill_1", order1)
    pos1 = _make_position("pos_1", fill1)
    pnl1 = _make_pnl(fill1, "pos_1")

    orders_file.write_text(order1.model_dump_json() + "\n", encoding="utf-8")
    fills_file.write_text(fill1.model_dump_json() + "\n", encoding="utf-8")
    positions_file.write_text(pos1.model_dump_json() + "\n", encoding="utf-8")
    pnl_file.write_text(pnl1.model_dump_json() + "\n", encoding="utf-8")

    # Inject an orphaned order (write to orders.jsonl only)
    order_orphan = _make_order("req_orphan", "ETH/USDT", "crypto", quote_currency="USDT")
    with orders_file.open("a", encoding="utf-8") as f:
        f.write(order_orphan.model_dump_json() + "\n")

    # Inject an incomplete fill (write to fills.jsonl only)
    fill_incomplete = SimulatedFill(
        fill_id="fill_incomplete",
        trade_id="trade_incomplete",
        session_id="sess_inc",
        request_id="req_orphan",
        signal_id="sig_inc",
        symbol_id="ETH/USDT",
        market_id="crypto:binance",
        quote_currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        reference_price=3_000.0,
        fill_price=3_000.0,
        slippage=0.0,
        commission=3.0,
        spread=0.0,
        notional=3_000.0,
        filled_at=datetime.now(UTC),
    )
    with fills_file.open("a", encoding="utf-8") as f:
        f.write(fill_incomplete.model_dump_json() + "\n")

    # Load store and verify integrity
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    report = store.verify_integrity()

    assert report.is_clean is False
    assert "fill_incomplete" in report.incomplete_fills
    assert "fill_incomplete" in report.missing_pnl_entries
    assert report.total_orders == 2
    assert report.total_fills == 2
    assert report.total_positions == 1  # Incomplete fill has no position record

    # Portfolio state calculation must not fail and must only count valid positions
    state = store.compute_portfolio_state(FillConfig(initial_cash=100_000.0))
    assert len(state.open_positions) == 1
    assert state.open_positions[0].symbol == "BTC/USDT"


# ===========================================================================
# Test 8: Backward compatibility reading legacy records without currency
# ===========================================================================


def test_backward_compatibility_reading_legacy_records_without_currency(tmp_path: Path) -> None:
    # Construct legacy JSON strings without quote_currency or currency fields
    legacy_order_json = json.dumps({
        "request_id": "req_legacy",
        "session_id": "sess_legacy",
        "signal_id": "sig_legacy",
        "symbol_id": "BTC/USDT",
        "market_id": "crypto",
        "side": "BUY",
        "decision": "BUY",
        "decision_source": "statistical_only",
        "confidence": 0.85,
        "reference_price": 50000.0,
        "quantity": 1.0,
        "invalidation_condition": "Close below 48000",
        "risk_exposure_impact": "Low",
        "prompt_version": "1.0",
        "feature_snapshot_version": "1.0",
        "adapter_payload": {},
        "metadata": {},
    })

    legacy_fill_json = json.dumps({
        "fill_id": "fill_legacy",
        "trade_id": "trade_legacy",
        "session_id": "sess_legacy",
        "request_id": "req_legacy",
        "signal_id": "sig_legacy",
        "symbol_id": "BTC/USDT",
        "market_id": "crypto",
        "side": "BUY",
        "quantity": 1.0,
        "reference_price": 50000.0,
        "fill_price": 50000.0,
        "slippage": 0.0,
        "commission": 50.0,
        "spread": 0.0,
        "notional": 50000.0,
        "filled_at": "2026-10-24T00:00:00Z",
        "deterministic": True,
        "llm_used": False,
        "signal_source": "technical_rules",
    })

    (tmp_path / "orders.jsonl").write_text(legacy_order_json + "\n", encoding="utf-8")
    (tmp_path / "fills.jsonl").write_text(legacy_fill_json + "\n", encoding="utf-8")

    # Load store
    store = FilePaperTradingStore(base_dir=tmp_path)
    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1

    loaded_order = store.list_orders()[0]
    loaded_fill = store.list_fills()[0]
    assert loaded_order.quote_currency is None
    assert loaded_fill.quote_currency is None


# ===========================================================================
# Test 9: PMEX disabled at adapter creates zero orders and fills
# ===========================================================================


def test_pmex_disabled_at_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAPER_TRADING_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")

    pmex_row = {
        "symbol": "CRUDEOIL",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 75.0,
        "stop_loss": 72.0,
        "predicted_target": 80.0,
        "rsi": 42.0,
        "macd": 0.8,
        "timestamp": "2026-10-24T00:00:00Z",
        "market": "pmex",
    }

    results = auto_paper_trade_scanner_results([pmex_row], default_market_id="pmex")
    assert results == ()

    # Verify zero files or records created for PMEX
    pmex_dir = tmp_path / "pmex"
    assert not (pmex_dir / "orders.jsonl").exists()
    assert not (pmex_dir / "fills.jsonl").exists()


# ===========================================================================
# Test 10: Atomic record_transaction persists all records
# ===========================================================================


def test_atomic_record_transaction_persists_all_records(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")

    order = _make_order("req_atom", "BTC/USDT", "crypto", quote_currency="USDT")
    fill = _make_fill("fill_atom", order)
    pos = _make_position("pos_atom", fill)
    pnl = _make_pnl(fill, "pos_atom")
    journal = PaperJournalEntry(
        journal_id="jour_atom",
        session_id=order.session_id,
        signal_id=order.signal_id,
        fill_id=fill.fill_id,
        position_id=pos.position_id,
        trade_id=fill.trade_id,
        symbol_id=order.symbol_id,
        market_id=order.market_id,
        currency="USDT",
        timeframe="1h",
        direction=DecisionState.BUY,
        side=PaperOrderSide.BUY,
        trade_state=PaperJournalTradeState.OPEN,
        lifecycle_status="filled",
        session_status=PaperSessionStatus.FILLED,
        risk_decision=DecisionState.BUY,
        recorded_at=datetime.now(UTC),
    )

    rec_order, rec_fill, rec_pos, rec_pnl, rec_j = store.record_transaction(
        order=order,
        fill=fill,
        position=pos,
        pnl=pnl,
        journal_entries=(journal,),
    )

    assert rec_order.request_id == "req_atom"
    assert rec_fill.fill_id == "fill_atom"
    assert rec_pos.position_id == "pos_atom"
    assert rec_pnl.trade_id == fill.trade_id
    assert len(rec_j) == 1

    # Verify files on disk
    assert (tmp_path / "orders.jsonl").exists()
    assert (tmp_path / "fills.jsonl").exists()
    assert (tmp_path / "positions.jsonl").exists()
    assert (tmp_path / "pnl.jsonl").exists()
    assert (tmp_path / "journal.jsonl").exists()

    report = store.verify_integrity()
    assert report.is_clean is True
    assert report.total_orders == 1
    assert report.total_fills == 1
    assert report.total_positions == 1
    assert report.total_pnl_entries == 1
    assert report.total_journal_entries == 1
