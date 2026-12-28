"""M3 P4 safety phase 2 regression tests.

Covers duplicate open position prevention, canonical symbol/venue matching,
read-side open position derivation, full exits, and legacy crypto close handling.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from config.settings import get_settings, reset_settings
from models.decision import DecisionSource, DecisionState
from models.risk import RiskVerdictStatus
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperDuplicateOpenPositionError,
    PaperPortfolioManager,
    PaperTradingOrchestrator,
    PositionStatus,
    SimulatedFillExecutor,
    build_paper_risk_verdict,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.contracts.fill import SimulatedFill
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.execution_scope import authorize_execution_market
from paper_trading.ledger.position_ledger import PositionLedger
from signal_engine import SignalAssembler
from tests.signal_helpers import make_assembly_request
from tests.winning_trader.test_wtse_paper_trading import _make_wtse_decision
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeStatus,
    auto_paper_trade_wtse_decision,
)

T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
TEST_CONFIG = FillConfig(
    initial_cash=100_000.0,
    slippage_bps=0.0,
    commission_bps=0.0,
    spread_bps=0.0,
    default_quantity=1.0,
)


@pytest.fixture(autouse=True)
def _isolate_state():
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    reset_settings()
    yield
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    reset_settings()


def _order(
    *,
    side: PaperOrderSide = PaperOrderSide.BUY,
    market: str = "crypto:binance",
    symbol: str = "BTC/USDT",
    quantity: float = 1.0,
    price: float = 100.0,
    request_id: str = "req-1",
) -> PaperOrderRequest:
    return PaperOrderRequest(
        request_id=request_id,
        session_id=f"sess-{request_id}",
        signal_id=f"sig-{request_id}",
        symbol_id=symbol,
        market_id=market,
        quote_currency="USDT",
        side=side,
        decision=DecisionState.BUY if side == PaperOrderSide.BUY else DecisionState.SELL,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.85,
        reference_price=price,
        quantity=quantity,
        invalidation_condition="Stop below entry",
        risk_exposure_impact="Low",
        prompt_version="1.0",
        feature_snapshot_version="1.0",
    )


def _executor(config: FillConfig | None = None) -> SimulatedFillExecutor:
    return SimulatedFillExecutor(config=config or TEST_CONFIG)


def _signal(*, decision: DecisionState, market: str = "crypto:binance", symbol: str = "BTC/USDT"):
    ts = T0
    row = {
        "symbol": symbol,
        "market_id": market,
        "signal": decision.value,
        "confidence": 0.85,
        "reference_price": 100.0,
        "latest_price": 100.0,
        "current_price": 100.0,
        "timestamp": ts.isoformat(),
        "rsi": 50.0,
    }
    from signal_engine.adapters.scanner_signal_mapper import map_scanner_dict

    return map_scanner_dict(row, default_market_id=market)


def _state_tuple(manager: PaperPortfolioManager):
    return (
        manager.cash,
        tuple(manager.position_ledger.entries()),
        tuple(manager.pnl_ledger.entries()),
        manager._peak_equity,
    )


def _seed_store_open(
    store: FilePaperTradingStore,
    suffix: str,
    *,
    symbol: str = "BTC/USDT",
    market: str = "crypto:binance",
    quantity: float = 1.0,
    price: float = 100.0,
    timestamp: datetime = T0,
) -> PositionLedgerEntry:
    order = _order(
        market=market,
        symbol=symbol,
        quantity=quantity,
        price=price,
        request_id=f"seed-{suffix}",
    )
    fill = SimulatedFill(
        fill_id=f"fill-{suffix}",
        trade_id=f"trade-{suffix}",
        session_id=order.session_id,
        request_id=order.request_id,
        signal_id=order.signal_id,
        symbol_id=symbol,
        market_id=market,
        quote_currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=quantity,
        reference_price=price,
        fill_price=price,
        slippage=0.0,
        commission=0.0,
        spread=0.0,
        notional=quantity * price,
        filled_at=timestamp,
    )
    position = PositionLedgerEntry(
        position_id=f"pos-{suffix}",
        symbol=symbol,
        market=market,
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=quantity,
        entry_price=price,
        fill_price=price,
        status=PositionStatus.OPEN,
        opened_at=timestamp,
        fill_id=fill.fill_id,
        trade_id=fill.trade_id,
    )
    pnl = PnLLedgerEntry(
        trade_id=fill.trade_id,
        position_id=position.position_id,
        symbol=symbol,
        market=market,
        currency="USDT",
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=0.0,
        slippage=0.0,
        running_equity=100_000.0,
        drawdown=0.0,
        peak_equity=100_000.0,
        timestamp=timestamp,
        fill_id=fill.fill_id,
    )
    store.record_transaction(
        order=order,
        fill=fill,
        position=position,
        pnl=pnl,
        journal_entries=(),
        transaction_id=f"txn-seed-{suffix}",
    )
    return position


# ---------------------------------------------------------------------------
# Duplicate guard: manager, executor, orchestrator, adapters, restart
# ---------------------------------------------------------------------------


def test_manager_rejects_duplicate_open_by_canonical_symbol_and_venue():
    manager = PaperPortfolioManager(config=TEST_CONFIG)
    manager.apply_open(
        position_id="p1",
        trade_id="t1",
        fill_id="f1",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100.0,
        fill_price=100.0,
        commission=0.0,
        slippage=0.0,
        timestamp=T0,
        current_price=100.0,
        currency="USDT",
    )
    before = _state_tuple(manager)
    with pytest.raises(PaperDuplicateOpenPositionError):
        manager.apply_open(
            position_id="p2",
            trade_id="t2",
            fill_id="f2",
            symbol="BTCUSDT",
            market="binance_spot",
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=100.0,
            fill_price=100.0,
            commission=0.0,
            slippage=0.0,
            timestamp=T0,
            current_price=100.0,
            currency="USDT",
        )
    assert _state_tuple(manager) == before
    assert tuple(p.position_id for p in manager.open_positions()) == ("p1",)


def test_executor_rejects_duplicate_buy_with_no_mutation():
    executor = _executor()
    manager = executor.portfolio_manager
    executor.execute(_order(request_id="buy-1"), timestamp=T0)
    before = _state_tuple(manager)
    with pytest.raises(PaperDuplicateOpenPositionError):
        executor.execute(_order(request_id="buy-2", symbol="BTCUSDT"), timestamp=T0)
    assert _state_tuple(manager) == before


def test_orchestrator_rejects_duplicate_buy_with_no_mutation():
    executor = _executor()
    orchestrator = PaperTradingOrchestrator(settings=get_settings(), fill_executor=executor)
    manager = executor.portfolio_manager
    signal1 = SignalAssembler().assemble(
        make_assembly_request(
            signal_id="sig-dup-1",
            decision=DecisionState.BUY,
            indicator_values={"rsi_14": 55.0, "reference_price": 100.0},
        )
    )
    signal2 = SignalAssembler().assemble(
        make_assembly_request(
            signal_id="sig-dup-2",
            symbol_id="BTCUSDT",
            decision=DecisionState.BUY,
            indicator_values={"rsi_14": 55.0, "reference_price": 100.0},
        )
    )
    verdict = build_paper_risk_verdict(signal1, status=RiskVerdictStatus.APPROVED)
    orchestrator.execute_simulated_fill(
        signal1,
        session_id="sess-dup-1",
        verdict=verdict,
        fill_timestamp=T0,
    )
    before = _state_tuple(manager)
    with pytest.raises(PaperDuplicateOpenPositionError):
        orchestrator.execute_simulated_fill(
            signal2,
            session_id="sess-dup-2",
            verdict=verdict,
            fill_timestamp=T0,
        )
    assert _state_tuple(manager) == before
    assert "sess-dup-2" not in orchestrator.registry.list_ids()


def test_wtse_adapter_rejects_duplicate_and_reports_clear_status(tmp_path: Path):
    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance")
    first = _make_wtse_decision(
        decision_id="dec-dup-1",
        market="crypto:binance",
        symbol="BTC/USDT",
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0,
    )
    second = _make_wtse_decision(
        decision_id="dec-dup-2",
        market="binance_spot",
        symbol="BTCUSDT",
        entry_reference=101.0,
        position_size=1.0,
        timestamp=T0 + timedelta(hours=1),
    )
    r1 = auto_paper_trade_wtse_decision(first, store=store, enabled=True)
    assert r1.status == WTSEPaperTradeStatus.FILLED
    before_positions = store.list_positions()
    r2 = auto_paper_trade_wtse_decision(second, store=store, enabled=True)
    assert r2.status == WTSEPaperTradeStatus.REJECTED_DUPLICATE_POSITION
    assert any("duplicate" in reason.lower() for reason in r2.reasons)
    assert store.list_positions() == before_positions


def test_scanner_adapter_rejects_duplicate_buy_without_order(tmp_path: Path):
    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance")
    ts1 = "2026-06-01T12:00:00Z"
    ts2 = "2026-06-01T13:00:00Z"
    row1 = {
        "symbol": "BTC/USDT",
        "market": "crypto:binance",
        "signal": "BUY",
        "confidence": 0.85,
        "current_price": 100.0,
        "reference_price": 100.0,
        "timestamp": ts1,
        "rsi": 50.0,
    }
    row2 = {**row1, "symbol": "BTCUSDT", "market": "binance_spot", "timestamp": ts2}
    results1 = auto_paper_trade_scanner_results([row1], store=store, enabled=True)
    assert len(results1) == 1
    before_orders = len(store.list_orders())
    results2 = auto_paper_trade_scanner_results([row2], store=store, enabled=True)
    assert results2 == ()
    assert len(store.list_orders()) == before_orders
    assert len(store.open_positions()) == 1


def test_restart_rejects_duplicate_then_allows_reopen_after_full_close(tmp_path: Path):
    base = tmp_path / "store"
    store1 = FilePaperTradingStore(base_dir=base, market_id="crypto:binance")
    buy1 = _make_wtse_decision(
        decision_id="dec-r-1",
        market="crypto:binance",
        symbol="BTC/USDT",
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0,
    )
    r1 = auto_paper_trade_wtse_decision(buy1, store=store1, enabled=True)
    assert r1.status == WTSEPaperTradeStatus.FILLED

    # Simulate restart with fresh in-memory state and the same durable store.
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    store2 = FilePaperTradingStore(base_dir=base, market_id="crypto:binance")
    buy2 = _make_wtse_decision(
        decision_id="dec-r-2",
        market="binance_spot",
        symbol="BTCUSDT",
        entry_reference=101.0,
        position_size=1.0,
        timestamp=T0 + timedelta(hours=1),
    )
    r2 = auto_paper_trade_wtse_decision(buy2, store=store2, enabled=True)
    assert r2.status == WTSEPaperTradeStatus.REJECTED_DUPLICATE_POSITION

    exit_dec = _make_wtse_decision(
        decision_id="dec-r-exit",
        market="crypto:binance",
        symbol="BTC/USDT",
        decision_state=DecisionState.FULL_EXIT,
        entry_reference=110.0,
        position_size=0.25,
        timestamp=T0 + timedelta(hours=2),
    )
    r_exit = auto_paper_trade_wtse_decision(exit_dec, store=store2, enabled=True)
    assert r_exit.status == WTSEPaperTradeStatus.FILLED
    assert r_exit.side == "SELL"
    assert store2.open_positions() == ()

    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    buy3 = _make_wtse_decision(
        decision_id="dec-r-3",
        market="crypto:binance",
        symbol="BTC/USDT",
        entry_reference=105.0,
        position_size=1.0,
        timestamp=T0 + timedelta(hours=3),
    )
    r3 = auto_paper_trade_wtse_decision(buy3, store=store2, enabled=True)
    assert r3.status == WTSEPaperTradeStatus.FILLED
    assert len(store2.open_positions()) == 1


# ---------------------------------------------------------------------------
# Read-side latest row per position_id and pre-existing duplicates
# ---------------------------------------------------------------------------


def test_open_positions_derives_latest_row_per_position_id_not_per_symbol():
    ledger = PositionLedger()
    p1 = PositionLedgerEntry(
        position_id="p1",
        symbol="BTC/USDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100.0,
        fill_price=100.0,
        status=PositionStatus.OPEN,
        opened_at=T0,
        fill_id="f1",
        trade_id="t1",
    )
    p2 = PositionLedgerEntry(
        position_id="p2",
        symbol="BTCUSDT",
        market="binance_spot",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=101.0,
        fill_price=101.0,
        status=PositionStatus.OPEN,
        opened_at=T0 + timedelta(hours=1),
        fill_id="f2",
        trade_id="t2",
    )
    ledger.append(p1)
    ledger.append(p2)
    assert {p.position_id for p in ledger.open_positions()} == {"p1", "p2"}


def test_preexisting_duplicates_block_open_and_refuse_exit_without_rewrite(tmp_path: Path):
    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance")
    _seed_store_open(store, "a", symbol="BTC/USDT", market="crypto:binance")
    _seed_store_open(
        store,
        "b",
        symbol="BTCUSDT",
        market="binance_spot",
        timestamp=T0 + timedelta(hours=1),
    )
    assert {p.position_id for p in store.open_positions()} == {"pos-a", "pos-b"}
    assert len(store.open_positions_for_symbol("BTC/USDT", "crypto:binance")) == 2
    before_raw = store.positions_path.read_text(encoding="utf-8")

    buy = _make_wtse_decision(
        decision_id="dec-pre-buy",
        market="crypto:binance",
        symbol="BTC/USDT",
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0 + timedelta(hours=2),
    )
    r_buy = auto_paper_trade_wtse_decision(buy, store=store, enabled=True)
    assert r_buy.status == WTSEPaperTradeStatus.REJECTED_DUPLICATE_POSITION
    assert store.positions_path.read_text(encoding="utf-8") == before_raw

    exit_dec = _make_wtse_decision(
        decision_id="dec-pre-exit",
        market="crypto:binance",
        symbol="BTC/USDT",
        decision_state=DecisionState.FULL_EXIT,
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0 + timedelta(hours=3),
    )
    r_exit = auto_paper_trade_wtse_decision(exit_dec, store=store, enabled=True)
    assert r_exit.status == WTSEPaperTradeStatus.ERROR
    assert any("multiple open positions" in reason.lower() for reason in r_exit.reasons)
    assert store.positions_path.read_text(encoding="utf-8") == before_raw
    assert {p.position_id for p in store.open_positions()} == {"pos-a", "pos-b"}


# ---------------------------------------------------------------------------
# Full exits, no-open exits, legacy crypto close, explicit Spot identity
# ---------------------------------------------------------------------------


def test_partial_buy_then_full_exit_uses_ledger_open_quantity(tmp_path: Path):
    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance")
    executor = _executor(
        FillConfig(
            initial_cash=100_000.0,
            slippage_bps=0.0,
            commission_bps=0.0,
            spread_bps=0.0,
            default_quantity=1.0,
            fill_fraction=0.5,
        )
    )
    orchestrator = PaperTradingOrchestrator(settings=get_settings(), fill_executor=executor)
    buy = _make_wtse_decision(
        decision_id="dec-part-buy",
        market="crypto:binance",
        symbol="BTC/USDT",
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0,
    )
    r_buy = auto_paper_trade_wtse_decision(
        buy, store=store, orchestrator=orchestrator, enabled=True
    )
    assert r_buy.status == WTSEPaperTradeStatus.FILLED
    assert r_buy.quantity == pytest.approx(0.5)
    open_pos = store.open_for_symbol("BTC/USDT")
    assert open_pos is not None
    assert open_pos.quantity == pytest.approx(0.5)

    # Exit decision size intentionally differs from ledger open quantity.
    exit_dec = _make_wtse_decision(
        decision_id="dec-part-exit",
        market="crypto:binance",
        symbol="BTC/USDT",
        decision_state=DecisionState.FULL_EXIT,
        entry_reference=110.0,
        position_size=2.0,
        timestamp=T0 + timedelta(hours=1),
    )
    r_exit = auto_paper_trade_wtse_decision(
        exit_dec, store=store, orchestrator=orchestrator, enabled=True
    )
    assert r_exit.status == WTSEPaperTradeStatus.FILLED
    assert r_exit.side == "SELL"
    assert r_exit.quantity == pytest.approx(0.5)
    assert store.open_positions() == ()
    closed = [p for p in store.list_positions() if p.status == PositionStatus.CLOSED]
    assert len(closed) == 1
    assert closed[0].quantity == pytest.approx(0.5)


@pytest.mark.parametrize("state", [DecisionState.SELL, DecisionState.FULL_EXIT])
def test_exit_with_no_open_position_does_nothing_and_never_shorts(
    tmp_path: Path, state: DecisionState
):
    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance")
    exit_dec = _make_wtse_decision(
        decision_id=f"dec-no-open-{state.value}",
        market="crypto:binance",
        symbol="BTC/USDT",
        decision_state=state,
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0,
    )
    result = auto_paper_trade_wtse_decision(exit_dec, store=store, enabled=True)
    assert result.status == WTSEPaperTradeStatus.SKIPPED_NO_OPEN_POSITION
    assert store.list_orders() == ()
    assert store.list_positions() == ()


def test_generic_crypto_open_is_rejected_but_legacy_record_close_succeeds(tmp_path: Path):
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto")
    _seed_store_open(store, "legacy", symbol="BTC/USDT", market="crypto")
    before_raw = store.positions_path.read_text(encoding="utf-8")

    buy = _make_wtse_decision(
        decision_id="dec-legacy-buy",
        market="crypto",
        symbol="ETH/USDT",
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0 + timedelta(hours=1),
    )
    r_buy = auto_paper_trade_wtse_decision(buy, store=store, enabled=True)
    assert r_buy.status == WTSEPaperTradeStatus.REJECTED_EXECUTION_SCOPE
    assert store.positions_path.read_text(encoding="utf-8") == before_raw

    exit_dec = _make_wtse_decision(
        decision_id="dec-legacy-exit",
        market="crypto",
        symbol="BTC/USDT",
        decision_state=DecisionState.SELL,
        entry_reference=110.0,
        position_size=0.1,
        timestamp=T0 + timedelta(hours=2),
    )
    r_exit = auto_paper_trade_wtse_decision(exit_dec, store=store, enabled=True)
    assert r_exit.status == WTSEPaperTradeStatus.FILLED
    assert r_exit.side == "SELL"
    assert r_exit.quantity == pytest.approx(1.0)
    assert store.open_positions() == ()


def test_execution_scope_rejects_generic_crypto_for_new_opens():
    with pytest.raises(Exception):
        authorize_execution_market("crypto")
    manager = PaperPortfolioManager(config=TEST_CONFIG)
    before = _state_tuple(manager)
    with pytest.raises(Exception):
        manager.apply_open(
            position_id="p-generic",
            trade_id="t-generic",
            fill_id="f-generic",
            symbol="BTC/USDT",
            market="crypto",
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=100.0,
            fill_price=100.0,
            commission=0.0,
            slippage=0.0,
            timestamp=T0,
            current_price=100.0,
            currency="USDT",
        )
    assert _state_tuple(manager) == before
