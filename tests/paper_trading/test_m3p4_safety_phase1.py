"""M3 P4 safety phase 1 regression tests.

Covers strict long-only paper execution and the Binance Spot-only execution scope.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from config.settings import AppSettings, get_settings, reset_settings
from models.decision import DecisionSource, DecisionState
from models.risk import RiskVerdictStatus
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperCloseQuantityMismatchError,
    PaperExecutionScopeError,
    PaperPortfolioManager,
    PaperShortSellRejectedError,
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
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.execution_scope import (
    authorize_execution_market,
    is_execution_market_allowed,
)
from signal_engine.adapters.scanner_signal_mapper import map_scanner_dict
from tests.winning_trader.test_wtse_paper_trading import _make_wtse_decision
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeStatus,
    auto_paper_trade_wtse_decision,
)

if TYPE_CHECKING:
    from pathlib import Path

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


def _executor() -> SimulatedFillExecutor:
    return SimulatedFillExecutor(config=TEST_CONFIG)


def _signal(*, decision: DecisionState, market: str = "crypto:binance", symbol: str = "BTC/USDT"):
    ts = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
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
    return map_scanner_dict(row, default_market_id=market)


def _state_tuple(manager: PaperPortfolioManager):
    return (
        manager.cash,
        tuple(manager.position_ledger.entries()),
        tuple(manager.pnl_ledger.entries()),
        manager._peak_equity,
    )


# ---------------------------------------------------------------------------
# Long-only enforcement
# ---------------------------------------------------------------------------


def test_executor_sell_without_open_buy_is_rejected_with_no_mutation():
    executor = _executor()
    manager = executor.portfolio_manager
    before = _state_tuple(manager)

    with pytest.raises(PaperShortSellRejectedError):
        executor.execute(_order(side=PaperOrderSide.SELL), timestamp=T0)

    assert _state_tuple(manager) == before
    assert manager.get_market_price("BTC/USDT") is None


def test_direct_orchestrator_sell_without_open_buy_is_rejected_with_no_mutation():
    executor = _executor()
    orchestrator = PaperTradingOrchestrator(settings=get_settings(), fill_executor=executor)
    manager = executor.portfolio_manager
    before = _state_tuple(manager)
    signal = _signal(decision=DecisionState.SELL)
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)

    with pytest.raises(PaperShortSellRejectedError):
        orchestrator.execute_simulated_fill(
            signal,
            session_id="sess-direct-sell",
            verdict=verdict,
            fill_timestamp=T0,
        )

    assert _state_tuple(manager) == before
    assert manager.get_market_price("BTC/USDT") is None
    assert "sess-direct-sell" not in orchestrator.registry.list_ids()


def test_direct_manager_sell_open_is_rejected_with_no_mutation():
    manager = PaperPortfolioManager(config=TEST_CONFIG)
    before = _state_tuple(manager)

    with pytest.raises(PaperShortSellRejectedError):
        manager.apply_open(
            position_id="pos-short",
            trade_id="trade-short",
            fill_id="fill-short",
            symbol="BTC/USDT",
            market="crypto:binance",
            side=PaperOrderSide.SELL,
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
    assert manager.get_market_price("BTC/USDT") is None


def test_executor_sell_quantity_mismatch_is_rejected_with_no_mutation():
    executor = _executor()
    manager = executor.portfolio_manager
    executor.execute(_order(quantity=2.0, request_id="buy-2"), timestamp=T0)
    before = _state_tuple(manager)
    before_price = manager.get_market_price("BTC/USDT")

    with pytest.raises(PaperCloseQuantityMismatchError):
        executor.execute(
            _order(side=PaperOrderSide.SELL, quantity=1.0, request_id="sell-partial"),
            timestamp=T0,
        )

    assert _state_tuple(manager) == before
    assert manager.get_market_price("BTC/USDT") == before_price
    open_pos = manager.position_ledger.open_for_symbol("BTC/USDT")
    assert open_pos is not None
    assert open_pos.status == PositionStatus.OPEN
    assert open_pos.quantity == pytest.approx(2.0)


def test_executor_partial_sell_fill_fraction_is_rejected_with_no_mutation():
    executor = _executor()
    manager = executor.portfolio_manager
    executor.execute(_order(quantity=2.0, request_id="buy-2"), timestamp=T0)
    before = _state_tuple(manager)

    with pytest.raises(PaperCloseQuantityMismatchError):
        executor.execute(
            _order(side=PaperOrderSide.SELL, quantity=2.0, request_id="sell-fraction"),
            timestamp=T0,
            fill_fraction=0.5,
        )

    assert _state_tuple(manager) == before


def test_full_position_buy_sell_lifecycle_closes_long_and_realizes_pnl():
    executor = _executor()
    manager = executor.portfolio_manager
    buy = executor.execute(_order(quantity=2.0, request_id="buy-full"), timestamp=T0)
    assert buy.position_entry.side == PaperOrderSide.BUY
    assert buy.position_entry.status == PositionStatus.OPEN
    assert manager.cash == pytest.approx(100_000.0 - 200.0)

    sell = executor.execute(
        _order(side=PaperOrderSide.SELL, quantity=2.0, price=110.0, request_id="sell-full"),
        timestamp=T0,
    )
    assert sell.position_entry.status == PositionStatus.CLOSED
    assert sell.pnl_entry.realized_pnl == pytest.approx(20.0)
    assert manager.position_ledger.open_for_symbol("BTC/USDT") is None
    assert manager.cash == pytest.approx(100_020.0)


def test_partial_buy_fill_is_supported_and_sell_must_match_filled_quantity():
    executor = _executor()
    manager = executor.portfolio_manager
    partial = executor.execute(
        _order(quantity=2.0, request_id="buy-partial"),
        timestamp=T0,
        fill_fraction=0.5,
    )
    assert partial.fill.quantity == pytest.approx(1.0)
    assert partial.position_entry.quantity == pytest.approx(1.0)
    assert manager.cash == pytest.approx(99_900.0)

    # Selling the original requested 2.0 does not match the filled 1.0 position.
    with pytest.raises(PaperCloseQuantityMismatchError):
        executor.execute(
            _order(side=PaperOrderSide.SELL, quantity=2.0, request_id="sell-too-much"),
            timestamp=T0,
        )

    closed = executor.execute(
        _order(side=PaperOrderSide.SELL, quantity=1.0, price=105.0, request_id="sell-match"),
        timestamp=T0,
    )
    assert closed.position_entry.status == PositionStatus.CLOSED
    assert closed.pnl_entry.realized_pnl == pytest.approx(5.0)
    assert manager.position_ledger.open_for_symbol("BTC/USDT") is None


# ---------------------------------------------------------------------------
# Binance Spot-only execution scope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "market",
    ["crypto:binance", "binance_spot", "binance"],
)
def test_binance_spot_market_aliases_are_allowed(market: str):
    assert authorize_execution_market(market) == "crypto:binance"
    executor = _executor()
    result = executor.execute(_order(market=market), timestamp=T0)
    assert result.fill.market_id == market
    assert result.position_entry.market == market
    assert executor.portfolio_manager.position_ledger.open_for_symbol("BTC/USDT") is not None


@pytest.mark.parametrize(
    "market",
    [
        "psx",
        "PSX",
        "psx:equity",
        "equity:psx",
        "psx_regular",
        "psx_future",
    ],
)
def test_psx_and_psx_aliases_are_rejected_by_executor_and_manager(market: str):
    assert not is_execution_market_allowed(market)
    with pytest.raises(PaperExecutionScopeError):
        authorize_execution_market(market)

    executor = _executor()
    manager = executor.portfolio_manager
    before = _state_tuple(manager)
    with pytest.raises(PaperExecutionScopeError):
        executor.execute(_order(market=market), timestamp=T0)
    assert _state_tuple(manager) == before

    with pytest.raises(PaperExecutionScopeError):
        manager.apply_open(
            position_id="pos-psx",
            trade_id="trade-psx",
            fill_id="fill-psx",
            symbol="OGDC",
            market=market,
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=100.0,
            fill_price=100.0,
            commission=0.0,
            slippage=0.0,
            timestamp=T0,
            current_price=100.0,
        )
    assert _state_tuple(manager) == before


@pytest.mark.parametrize(
    "market",
    [
        "pmex",
        "PMEX",
        "pmex:commodity",
        "commodity:pmex",
        "pmex_futures",
    ],
)
def test_pmex_and_pmex_aliases_are_rejected(market: str):
    assert not is_execution_market_allowed(market)
    executor = _executor()
    with pytest.raises(PaperExecutionScopeError):
        executor.execute(_order(market=market), timestamp=T0)
    assert executor.portfolio_manager.position_ledger.entries() == ()


@pytest.mark.parametrize(
    "market",
    [
        "unknown",
        "kraken",
        "crypto:other",
        "spot",
        "btc",
        "",
        "   ",
    ],
)
def test_unknown_and_generic_crypto_markets_are_rejected(market: str):
    # Generic crypto classification must not equate to Binance venue authorization.
    assert not is_execution_market_allowed(market)
    executor = _executor()
    manager = executor.portfolio_manager
    before = _state_tuple(manager)

    with pytest.raises(PaperExecutionScopeError):
        executor.execute(_order(market=market or " "), timestamp=T0)
    assert _state_tuple(manager) == before


def test_manager_configured_for_psx_cannot_open_positions():
    manager = PaperPortfolioManager(
        config=TEST_CONFIG,
        market_id="psx",
        quote_currency="PKR",
    )
    before = _state_tuple(manager)
    with pytest.raises(PaperExecutionScopeError):
        manager.apply_open(
            position_id="pos-psx",
            trade_id="trade-psx",
            fill_id="fill-psx",
            symbol="OGDC",
            market="psx",
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=100.0,
            fill_price=100.0,
            commission=0.0,
            slippage=0.0,
            timestamp=T0,
            current_price=100.0,
            currency="PKR",
        )
    assert _state_tuple(manager) == before


def test_direct_orchestrator_psx_signal_is_rejected_with_no_mutation():
    executor = _executor()
    orchestrator = PaperTradingOrchestrator(settings=get_settings(), fill_executor=executor)
    manager = executor.portfolio_manager
    before = _state_tuple(manager)
    # Monday 11:00 PKT (06:00 UTC): PSX session is open, so only the execution scope blocks it.
    psx_ts = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
    row = {
        "symbol": "OGDC",
        "market_id": "psx",
        "signal": "BUY",
        "confidence": 0.85,
        "reference_price": 100.0,
        "current_price": 100.0,
        "timestamp": psx_ts.isoformat(),
        "rsi": 50.0,
    }
    signal = map_scanner_dict(row, default_market_id="psx")
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)

    with pytest.raises(PaperExecutionScopeError):
        orchestrator.execute_simulated_fill(
            signal,
            session_id="sess-psx-direct",
            verdict=verdict,
            fill_timestamp=psx_ts,
        )

    assert _state_tuple(manager) == before
    assert "sess-psx-direct" not in orchestrator.registry.list_ids()


def test_scanner_adapter_enabled_true_cannot_bypass_scope(tmp_path: Path):
    for market in ("psx", "equity:psx", "pmex", "pmex:commodity", "unknown"):
        store = FilePaperTradingStore(base_dir=tmp_path / market.replace(":", "_"))
        row = {
            "symbol": "OGDC" if "psx" in market else "GOLD",
            "market": market,
            "signal": "BUY",
            "confidence": 0.85,
            "current_price": 100.0,
            "reference_price": 100.0,
            "timestamp": datetime(2026, 6, 1, 6, 0, tzinfo=UTC).isoformat(),
            "rsi": 50.0,
        }
        results = auto_paper_trade_scanner_results(
            [row],
            default_market_id=market,
            store=store,
            enabled=True,
        )
        assert results == ()
        assert store.list_orders() == ()
        assert store.list_fills() == ()
        assert store.list_positions() == ()


def test_wtse_adapter_enabled_true_cannot_bypass_scope(tmp_path: Path):
    for market in ("psx", "equity:psx", "pmex", "unknown"):
        store = FilePaperTradingStore(base_dir=tmp_path / market.replace(":", "_"))
        decision = _make_wtse_decision(
            decision_id=f"dec-scope-{market}",
            symbol="OGDC" if "psx" in market else "GOLD",
            market=market,
            timestamp=datetime(2026, 6, 3, 6, 0, tzinfo=UTC),
        )
        result = auto_paper_trade_wtse_decision(decision, store=store, enabled=True)
        assert result.executed is False
        if "psx" in market:
            assert result.status == WTSEPaperTradeStatus.REJECTED_EXECUTION_SCOPE
        else:
            assert result.status in {
                WTSEPaperTradeStatus.REJECTED_EXECUTION_SCOPE,
                WTSEPaperTradeStatus.SKIPPED_PMEX_UNSUPPORTED,
                WTSEPaperTradeStatus.SKIPPED_MARKET_CLOSED,
            }
        assert store.list_orders() == ()
        assert store.list_fills() == ()


def test_live_trading_flag_remains_disabled():
    settings = AppSettings.from_sources()
    assert settings.feature_flags.live_trading_enabled is False
