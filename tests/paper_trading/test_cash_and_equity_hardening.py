"""Regression tests for paper-trading cash protection and equity hardening (TASK-PAPER-013)."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from models.common import utc_now
from models.decision import DecisionState
from models.risk import RiskVerdictStatus
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperInsufficientCashError,
    PaperOrderSide,
    PaperPortfolioManager,
    PaperTradingOrchestrator,
    PaperValuationError,
    PositionStatus,
    SimulatedFillExecutor,
    build_paper_risk_verdict,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.mapping.signal_mapper import paper_order_from_signal
from signal_engine import SignalAssembler
from tests.signal_helpers import make_assembly_request

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _reset() -> None:
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    yield
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()


def _make_buy_signal(
    signal_id: str = "sig-cash-buy",
    symbol: str = "BTC/USDT",
    price: float = 100.0,
):
    return SignalAssembler().assemble(
        make_assembly_request(
            signal_id=signal_id,
            symbol_id=symbol,
            decision=DecisionState.BUY,
            confidence=0.75,
            indicator_values={"rsi_14": 40.0, "close": price, "reference_price": price},
        )
    )


def _make_sell_signal(
    signal_id: str = "sig-cash-sell",
    symbol: str = "BTC/USDT",
    price: float = 120.0,
):
    return SignalAssembler().assemble(
        make_assembly_request(
            signal_id=signal_id,
            symbol_id=symbol,
            decision=DecisionState.SELL,
            confidence=0.75,
            indicator_values={"rsi_14": 65.0, "close": price, "reference_price": price},
        )
    )


# =============================================================================
# Scope 1: Cash Protection Tests
# =============================================================================


@pytest.mark.unit
def test_buy_with_sufficient_cash() -> None:
    cfg = FillConfig(initial_cash=1000.0, commission_bps=10.0, slippage_bps=5.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    pos, _pnl, state = mgr.apply_open(
        position_id="pos-1",
        trade_id="tr-1",
        fill_id="fill-1",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=2.0,
        entry_price=100.0,
        fill_price=100.05,
        commission=0.20,
        slippage=0.10,
        timestamp=ts,
    )

    assert pos.status == PositionStatus.OPEN
    # Required cash: 2.0 * 100.05 + 0.20 = 200.30
    assert mgr.cash == pytest.approx(1000.0 - 200.30, abs=1e-4)
    assert state.cash == mgr.cash
    assert len(state.open_positions) == 1


@pytest.mark.unit
def test_buy_with_insufficient_cash() -> None:
    cfg = FillConfig(initial_cash=100.0, commission_bps=10.0, slippage_bps=5.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    # Attempt to buy 2 units at 100.05 (required ~ 200.30 > 100.0 available)
    with pytest.raises(PaperInsufficientCashError) as exc_info:
        mgr.apply_open(
            position_id="pos-1",
            trade_id="tr-1",
            fill_id="fill-1",
            symbol="BTC/USDT",
            market="crypto:binance",
            side=PaperOrderSide.BUY,
            quantity=2.0,
            entry_price=100.0,
            fill_price=100.05,
            commission=0.20,
            slippage=0.10,
            timestamp=ts,
        )

    assert exc_info.value.required > 100.0
    assert exc_info.value.available == 100.0
    # Available cash must remain completely untouched
    assert mgr.cash == 100.0
    # Ledgers must have zero entries
    assert len(mgr.position_ledger.entries()) == 0
    assert len(mgr.pnl_ledger.entries()) == 0


@pytest.mark.unit
def test_commission_causing_insufficient_available_cash() -> None:
    # Notional: 99.50. Commission: 1.00. Total required: 100.50. Available: 100.00.
    # Available cash covers notional alone (99.50 < 100.00), but NOT notional + commission.
    cfg = FillConfig(initial_cash=100.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    with pytest.raises(PaperInsufficientCashError) as exc_info:
        mgr.apply_open(
            position_id="pos-comm",
            trade_id="tr-comm",
            fill_id="fill-comm",
            symbol="BTC/USDT",
            market="crypto:binance",
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=99.50,
            fill_price=99.50,
            commission=1.00,
            slippage=0.0,
            timestamp=ts,
        )

    assert exc_info.value.required == pytest.approx(100.50)
    assert exc_info.value.available == 100.0
    assert mgr.cash == 100.0
    assert len(mgr.position_ledger.entries()) == 0


@pytest.mark.unit
def test_executor_pre_checks_insufficient_cash() -> None:
    cfg = FillConfig(initial_cash=50.0, default_quantity=1.0)
    executor = SimulatedFillExecutor(config=cfg)
    signal = _make_buy_signal("sig-precheck-1", price=100.0)
    order = paper_order_from_signal(signal, session_id="sess-precheck", quantity=1.0)

    with pytest.raises(PaperInsufficientCashError) as exc_info:
        executor.execute(order)

    assert exc_info.value.available == 50.0
    assert executor.portfolio_manager.cash == 50.0
    assert len(executor.portfolio_manager.position_ledger.entries()) == 0


@pytest.mark.integration
def test_rejected_buy_produces_no_fill_position_or_journal_entry() -> None:
    cfg = FillConfig(initial_cash=50.0)
    executor = SimulatedFillExecutor(config=cfg)
    orchestrator = PaperTradingOrchestrator(fill_executor=executor)
    signal = _make_buy_signal("sig-reject-test", price=100.0)
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)

    initial_journal_count = len(orchestrator._journal.list_entries())
    initial_registry_count = len(orchestrator.registry.list_ids())

    with pytest.raises(PaperInsufficientCashError):
        orchestrator.execute_simulated_fill(
            signal, session_id="sess-rej", verdict=verdict, quantity=1.0
        )

    # Verify zero fills, positions, and journal entries were created
    assert len(orchestrator.fill_executor.portfolio_manager.position_ledger.entries()) == 0
    assert len(orchestrator.fill_executor.portfolio_manager.pnl_ledger.entries()) == 0
    assert len(orchestrator._journal.list_entries()) == initial_journal_count
    assert len(orchestrator.registry.list_ids()) == initial_registry_count


@pytest.mark.integration
def test_scanner_adapter_handles_insufficient_cash_fail_safe(tmp_path: Path) -> None:
    storage_dir = tmp_path / "paper_store_cash_test"
    store = FilePaperTradingStore(base_dir=storage_dir)

    # Create orchestrator with low cash ($50)
    cfg = FillConfig(initial_cash=50.0)
    executor = SimulatedFillExecutor(config=cfg)
    orchestrator = PaperTradingOrchestrator(fill_executor=executor)

    scanner_rows = [
        {
            "symbol": "BTC/USDT",
            "signal": "BUY",
            "confidence": "high",
            "current_price": 100.0,
            "timestamp": "2026-03-15T12:00:00Z",
            "market_id": "crypto",
            "reasoning": "High-conviction signal",
            "invalidation": "Stop below 90",
        }
    ]

    results = auto_paper_trade_scanner_results(
        scanner_rows,
        default_market_id="crypto:binance",
        store=store,
        orchestrator=orchestrator,
        enabled=True,
    )

    # Rejected order produces 0 results and 0 store writes
    assert len(results) == 0
    assert len(store.list_orders()) == 0
    assert len(store.list_fills()) == 0
    assert len(store.list_positions()) == 0
    assert len(store.list_pnl_entries()) == 0
    assert len(store.list_journal_entries()) == 0


# =============================================================================
# Scope 2: Mark-to-Market Equity Tests
# =============================================================================


@pytest.mark.unit
def test_open_position_valuation_at_higher_current_price() -> None:
    cfg = FillConfig(initial_cash=1000.0, commission_bps=10.0, slippage_bps=5.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    # Buy 1 BTC at fill_price 100.05, commission 0.10. Cash = 1000 - 100.15 = 899.85
    mgr.apply_open(
        position_id="pos-up",
        trade_id="tr-up",
        fill_id="fill-up",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100.0,
        fill_price=100.05,
        commission=0.10,
        slippage=0.05,
        timestamp=ts,
    )

    # Market price moves up to 150.00
    state = mgr.snapshot(ts, current_prices={"BTC/USDT": (150.0, ts)}, strict=True)

    expected_unrealized = 1.0 * (150.0 - 100.05)  # +49.95
    expected_equity = mgr.cash + (1.0 * 150.0)     # 899.85 + 150.00 = 1049.85

    assert state.unrealized_pnl == pytest.approx(expected_unrealized, abs=1e-4)
    assert state.equity == pytest.approx(expected_equity, abs=1e-4)
    assert state.valuation_status == "marked_to_market"
    assert state.unpriced_symbols == ()
    # Equity is higher than initial cash minus commission
    assert state.equity > (1000.0 - 0.10)


@pytest.mark.unit
def test_open_position_valuation_at_lower_current_price() -> None:
    cfg = FillConfig(initial_cash=1000.0, commission_bps=10.0, slippage_bps=5.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    # Buy 1 BTC at fill_price 100.05, commission 0.10. Cash = 899.85
    mgr.apply_open(
        position_id="pos-down",
        trade_id="tr-down",
        fill_id="fill-down",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100.0,
        fill_price=100.05,
        commission=0.10,
        slippage=0.05,
        timestamp=ts,
    )

    # Market price moves down to 70.00
    state = mgr.snapshot(ts, current_prices={"BTC/USDT": (70.0, ts)}, strict=True)

    expected_unrealized = 1.0 * (70.0 - 100.05)  # -30.05
    expected_equity = mgr.cash + (1.0 * 70.0)     # 899.85 + 70.00 = 969.85

    assert state.unrealized_pnl == pytest.approx(expected_unrealized, abs=1e-4)
    assert state.equity == pytest.approx(expected_equity, abs=1e-4)
    assert state.valuation_status == "marked_to_market"
    assert state.unpriced_symbols == ()
    # Equity is lower than initial cash minus commission
    assert state.equity < (1000.0 - 0.10)


@pytest.mark.unit
def test_missing_price_handling_strict_and_incomplete() -> None:
    cfg = FillConfig(initial_cash=5000.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    mgr.apply_open(
        position_id="pos-miss",
        trade_id="tr-miss",
        fill_id="fill-miss",
        symbol="ETH/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=2000.0,
        fill_price=2000.0,
        commission=2.0,
        slippage=0.0,
        timestamp=ts,
    )

    # 1. Strict mode with missing price raises PaperValuationError
    with pytest.raises(PaperValuationError) as exc_info:
        mgr.snapshot(ts, current_prices={"BTC/USDT": (60000.0, ts)}, strict=True)
    assert exc_info.value.symbol == "ETH/USDT"
    assert "missing" in exc_info.value.reason

    # 2. Non-strict mode flags unpriced symbols explicitly without assuming entry price
    state = mgr.snapshot(ts, current_prices={"BTC/USDT": (60000.0, ts)}, strict=False)
    assert state.valuation_status == "incomplete"
    assert state.unpriced_symbols == ("ETH/USDT",)
    assert state.unrealized_pnl == 0.0


@pytest.mark.unit
def test_stale_and_invalid_price_handling() -> None:
    cfg = FillConfig(initial_cash=1000.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    mgr.apply_open(
        position_id="pos-stale",
        trade_id="tr-stale",
        fill_id="fill-stale",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100.0,
        fill_price=100.0,
        commission=0.1,
        slippage=0.0,
        timestamp=ts,
    )

    # Stale quote: timestamp 300 seconds ago, max allowed 60s
    old_ts = ts - timedelta(seconds=300)
    stale_prices = {"BTC/USDT": (110.0, old_ts)}

    with pytest.raises(PaperValuationError) as exc_info:
        mgr.snapshot(ts, current_prices=stale_prices, strict=True, max_age_seconds=60.0)
    assert exc_info.value.symbol == "BTC/USDT"
    assert exc_info.value.reason == "stale_price"

    # Invalid negative price
    invalid_prices = {"BTC/USDT": (-100.0, ts)}
    with pytest.raises(PaperValuationError) as exc_info_inv:
        mgr.snapshot(ts, current_prices=invalid_prices, strict=True)
    assert exc_info_inv.value.symbol == "BTC/USDT"
    assert exc_info_inv.value.reason == "invalid_price"


@pytest.mark.unit
def test_closing_position_realizes_pnl_once_and_clears_unrealized() -> None:
    cfg = FillConfig(initial_cash=1000.0, commission_bps=10.0, slippage_bps=0.0)
    mgr = PaperPortfolioManager(config=cfg)
    ts = utc_now()

    # 1. Buy 1 unit at 100.0. Notional 100.0, commission 0.10. Cash = 899.90
    pos, _, _ = mgr.apply_open(
        position_id="pos-cycle",
        trade_id="tr-1",
        fill_id="fill-1",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100.0,
        fill_price=100.0,
        commission=0.10,
        slippage=0.0,
        timestamp=ts,
    )

    # Floating mark-to-market at 120.0 (unrealized PnL = +20.00)
    open_state = mgr.snapshot(ts, current_prices={"BTC/USDT": (120.0, ts)}, strict=True)
    assert open_state.unrealized_pnl == pytest.approx(20.0)

    # 2. Close position at 120.0. Realized: (120 - 100) * 1 - 0.12 (comm) = 19.88.
    # Cash credit: 1.0 * 120 - 0.12 = 119.88.
    # New cash: 899.90 + 119.88 = 1019.78.
    closed_pos, pnl_entry, _closed_state = mgr.apply_close(
        pos,
        trade_id="tr-2",
        fill_id="fill-2",
        fill_price=120.0,
        commission=0.12,
        slippage=0.0,
        timestamp=ts,
    )

    assert closed_pos.status == PositionStatus.CLOSED
    assert pnl_entry.realized_pnl == pytest.approx(19.88, abs=1e-4)
    assert pnl_entry.unrealized_pnl == 0.0
    assert mgr.cash == pytest.approx(1019.78, abs=1e-4)

    # 3. Post-close snapshot: unrealized PnL must be strictly 0.0, equity equals cash
    post_state = mgr.snapshot(ts, current_prices={"BTC/USDT": (140.0, ts)}, strict=True)
    assert post_state.unrealized_pnl == 0.0
    assert post_state.equity == pytest.approx(1019.78, abs=1e-4)
    assert post_state.valuation_status == "cash_only"
    assert len(post_state.open_positions) == 0


@pytest.mark.integration
def test_restart_replay_preserves_cash_accounting(tmp_path: Path) -> None:
    storage_dir = tmp_path / "paper_restart_cash_test"
    store = FilePaperTradingStore(base_dir=storage_dir)

    cfg = FillConfig(initial_cash=1000.0, commission_bps=10.0, slippage_bps=0.0)

    # Run BUY 1 unit at 400.0
    mgr = PaperPortfolioManager(config=cfg)
    pos, pnl, _ = mgr.apply_open(
        position_id="pos-rst",
        trade_id="tr-rst",
        fill_id="fill-rst",
        symbol="BTC/USDT",
        market="crypto:binance",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=400.0,
        fill_price=400.0,
        commission=0.40,
        slippage=0.0,
        timestamp=utc_now(),
    )
    store.record_position(pos)
    store.record_pnl(pnl)

    # Re-open fresh store from disk
    store2 = FilePaperTradingStore(base_dir=storage_dir)
    assert len(store2.list_positions()) == 1
    assert store2.open_for_symbol("BTC/USDT") is not None

    # Compute portfolio state from disk store: remaining cash must be 1000 - 400.40 = 599.60
    state2 = store2.compute_portfolio_state(
        cfg, current_prices={"BTC/USDT": (450.0, utc_now())}, strict=True
    )
    assert state2.cash == pytest.approx(599.60, abs=1e-4)
    assert state2.unrealized_pnl == pytest.approx(50.0, abs=1e-4)
    assert state2.equity == pytest.approx(599.60 + 450.0, abs=1e-4)
    assert state2.valuation_status == "marked_to_market"

    # A new PaperPortfolioManager initialized with the existing ledgers preserves cash
    from paper_trading.ledger import PnLLedger, PositionLedger
    pos_ledger2 = PositionLedger()
    for p in store2.list_positions():
        pos_ledger2.append(p)
    pnl_ledger2 = PnLLedger()
    for p in store2.list_pnl_entries():
        pnl_ledger2.append(p)
    mgr2 = PaperPortfolioManager(config=cfg, position_ledger=pos_ledger2, pnl_ledger=pnl_ledger2)
    assert mgr2.cash == pytest.approx(599.60, abs=1e-4)

    # An attempt to BUY exceeding remaining cash (e.g. 700.0 > 599.60) fails closed
    with pytest.raises(PaperInsufficientCashError):
        mgr2.apply_open(
            position_id="pos-rst-fail",
            trade_id="tr-rst-fail",
            fill_id="fill-rst-fail",
            symbol="ETH/USDT",
            market="crypto:binance",
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=700.0,
            fill_price=700.0,
            commission=0.70,
            slippage=0.0,
            timestamp=utc_now(),
        )
    assert mgr2.cash == pytest.approx(599.60, abs=1e-4)
