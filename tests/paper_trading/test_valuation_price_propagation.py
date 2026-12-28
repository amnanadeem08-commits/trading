"""Regression tests for paper-trading valuation price propagation (TASK-PAPER-021).

Verifies that market prices from scanners propagate cleanly through the adapter,
orchestrator, fill executor, and portfolio manager to the file store and valuation
layer without weakening storage integrity, cash guards, or market isolation.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from config.settings import reset_settings
from models.common import utc_now
from models.decision import DecisionSource, DecisionState
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperFillResult,
    PaperOrderRequest,
    PaperOrderSide,
    PaperPortfolioManager,
    PaperSessionStatus,
    PaperValuationError,
    SimulatedFillExecutor,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from paper_trading.adapters.scanner_paper_adapter import (
    auto_paper_trade_scanner_results,
    extract_scanner_price,
)


@pytest.fixture(autouse=True)
def _clean_paper_state() -> None:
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


def _valid_crypto_buy_row(
    symbol: str = "BTCUSDT",
    price: float = 50_000.0,
    ts: str = "2026-10-24T00:00:00Z",
) -> dict:
    return {
        "symbol": symbol,
        "signal": "BUY",
        "confidence": "high",
        "current_price": price,
        "stop_loss": price * 0.95,
        "predicted_target": price * 1.10,
        "rsi": 45.0,
        "macd": 1.2,
        "timestamp": ts,
        "market": "crypto:binance",
    }


def _valid_psx_buy_row(
    symbol: str = "OGDC",
    price: float = 150.0,
    ts: str = "2026-10-26T06:00:00Z",  # Monday 11:00 PKT (in-session)
) -> dict:
    return {
        "symbol": symbol,
        "signal": "BUY",
        "confidence": "high",
        "latest_price": price,
        "stop_loss": price * 0.95,
        "predicted_target": price * 1.10,
        "rsi": 45.0,
        "macd": 1.2,
        "timestamp": ts,
        "market": "psx",
    }


def _make_order_request(
    symbol: str = "BTCUSDT",
    price: float = 50_000.0,
    quantity: float = 1.0,
    side: PaperOrderSide = PaperOrderSide.BUY,
    market: str = "crypto:binance",
    quote_currency: str = "USDT",
    request_id: str = "req-1",
    session_id: str = "sess-1",
    signal_id: str = "sig-1",
) -> PaperOrderRequest:
    return PaperOrderRequest(
        request_id=request_id,
        session_id=session_id,
        signal_id=signal_id,
        symbol_id=symbol,
        market_id=market,
        quote_currency=quote_currency,
        side=side,
        quantity=quantity,
        reference_price=price,
        decision=DecisionState.BUY if side == PaperOrderSide.BUY else DecisionState.SELL,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.85,
        invalidation_condition="SL hit",
        risk_exposure_impact="Low",
        prompt_version="1.0",
        feature_snapshot_version="1.0",
    )


def test_scanner_current_price_reaches_portfolio_valuation_layer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Requirement 1: Scanner current_price reaches the portfolio valuation layer."""
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance", quote_currency="USDT")
    records = [_valid_crypto_buy_row(symbol="BTCUSDT", price=50_000.0)]

    results = auto_paper_trade_scanner_results(
        records,
        default_market_id="crypto:binance",
        store=store,
        quantity=1.0,
    )

    assert len(results) == 1
    assert results[0].status == PaperSessionStatus.FILLED

    # Price reached the store
    cached_price = store.get_market_price("BTCUSDT")
    assert cached_price is not None
    assert cached_price[0] == 50_000.0

    # Portfolio state reflects the price
    state = store.compute_portfolio_state()
    assert state.valuation_status == "marked_to_market"
    assert len(state.open_positions) == 1
    pos = state.open_positions[0]
    assert pos.symbol == "BTCUSDT"

    # Fill price includes slippage and spread, market value uses current_price
    market_val = 1.0 * 50_000.0
    assert state.cash < 100_000.0
    assert state.equity == pytest.approx(state.cash + market_val, abs=1e-4)


def test_supported_latest_price_alias_for_psx(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Requirement 2: Any supported latest_price alias follows the documented schema."""
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    store = FilePaperTradingStore(base_dir=tmp_path / "psx", market_id="psx", quote_currency="PKR")
    records = [_valid_psx_buy_row(symbol="OGDC", price=150.0)]

    results = auto_paper_trade_scanner_results(
        records,
        default_market_id="psx",
        store=store,
        quantity=100.0,
    )

    # PSX execution is rejected by the Binance Spot-only scope; price alias ingestion stays read-only.
    assert results == ()
    assert store.list_positions() == ()

    cached_price = store.get_market_price("OGDC")
    assert cached_price is not None
    assert cached_price[0] == 150.0

    assert store.quote_currency == "PKR"
    state = store.compute_portfolio_state()
    assert state.open_positions == ()

    # Test helper extraction of other aliases
    assert extract_scanner_price({"last_close": 123.4}) == 123.4
    assert extract_scanner_price({"close": 124.5}) == 124.5
    assert extract_scanner_price({"price": 125.6}) == 125.6
    assert extract_scanner_price({"reference_price": 126.7}) == 126.7


def test_hold_row_refreshes_open_position_price_without_creating_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Requirement 3: A HOLD row refreshes an open position's price without creating an order or position."""
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance", quote_currency="USDT")
    buy_records = [_valid_crypto_buy_row(symbol="BTCUSDT", price=50_000.0)]

    auto_paper_trade_scanner_results(
        buy_records,
        default_market_id="crypto:binance",
        store=store,
        quantity=1.0,
    )

    initial_orders = len(store.list_orders())
    initial_fills = len(store.list_fills())
    initial_positions = len(store.list_positions())
    assert initial_orders == 1
    assert initial_fills == 1
    assert initial_positions == 1

    initial_state = store.compute_portfolio_state()
    initial_equity = initial_state.equity

    # Now feed a non-directional HOLD row with a higher price
    hold_records = [
        {
            "symbol": "BTCUSDT",
            "signal": "HOLD",
            "current_price": 55_000.0,
            "timestamp": "2026-10-24T01:00:00Z",
            "market": "crypto:binance",
        }
    ]

    hold_results = auto_paper_trade_scanner_results(
        hold_records,
        default_market_id="crypto:binance",
        store=store,
        quantity=1.0,
    )

    # No new orders or fills were executed
    assert len(hold_results) == 0
    assert len(store.list_orders()) == initial_orders
    assert len(store.list_fills()) == initial_fills
    assert len(store.list_positions()) == initial_positions

    # Price was updated in store
    new_price = store.get_market_price("BTCUSDT")
    assert new_price is not None
    assert new_price[0] == 55_000.0

    # Equity increased by 5,000 (1.0 * (55000 - 50000))
    updated_state = store.compute_portfolio_state()
    assert updated_state.valuation_status == "marked_to_market"
    assert updated_state.equity == pytest.approx(initial_equity + 5_000.0, abs=1e-4)
    assert updated_state.unrealized_pnl > initial_state.unrealized_pnl


def test_opening_position_produces_correct_market_value_equity_and_unrealized_pnl(tmp_path: Path) -> None:
    """Requirement 4: Opening a position with a valid price produces correct market value, equity, and unrealized PnL."""
    cfg = FillConfig(spread_bps=5.0, slippage_bps=2.0, initial_cash=100_000.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")
    executor = SimulatedFillExecutor(portfolio_manager=mgr, config=cfg)

    now = utc_now()
    req = _make_order_request(price=50_000.0, quantity=1.0)
    res = executor.execute(req, timestamp=now)

    # Fill price includes spread and slippage
    # reference: 50,000; spread=5bps (25.0), slippage=2bps on after_spread (10.005) -> fill_price = 50,035.005
    assert res.fill.fill_price == pytest.approx(50_035.005, abs=1e-4)
    assert res.fill.notional == pytest.approx(50_035.005, abs=1e-4)
    # commission 10bps on 50,035 = 50.035
    assert res.fill.commission == pytest.approx(50.035, abs=1e-4)

    expected_cash = 100_000.0 - res.fill.notional - res.fill.commission
    assert mgr.cash == pytest.approx(expected_cash, abs=1e-4)

    # Position opening valuation uses reference_price (50,000.0)
    snap = mgr.snapshot(now)
    assert snap.valuation_status == "marked_to_market"
    assert len(snap.open_positions) == 1
    # Market value = 1.0 * 50,000 = 50,000
    # Equity = expected_cash + 50,000 = 100,000 - 35 (slippage/spread) - 50.035 (commission) = 99,914.965
    assert snap.equity == pytest.approx(expected_cash + 50_000.0, abs=1e-4)
    assert snap.unrealized_pnl == pytest.approx(50_000.0 - res.fill.fill_price, abs=1e-4)

    # Drawdown reflects execution friction, NOT 100% notional
    drawdown = snap.peak_equity - snap.equity
    assert drawdown == pytest.approx(100_000.0 - snap.equity, abs=1e-4)
    assert drawdown < 100.0  # Around $85, definitely not $50,000


def test_price_change_updates_market_value_and_unrealized_pnl(tmp_path: Path) -> None:
    """Requirement 5: A price change updates market value and unrealized PnL."""
    cfg = FillConfig(spread_bps=0.0, slippage_bps=0.0, commission_bps=0.0, initial_cash=100_000.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")
    executor = SimulatedFillExecutor(portfolio_manager=mgr, config=cfg)

    now = utc_now()
    req = _make_order_request(price=50_000.0, quantity=1.0)
    executor.execute(req, timestamp=now)

    # Initial state at 50,000
    snap_initial = mgr.snapshot(now)
    assert snap_initial.equity == 100_000.0
    assert snap_initial.unrealized_pnl == 0.0

    # Upward price move to 55,000
    mgr.set_market_price("BTCUSDT", 55_000.0, timestamp=now + timedelta(minutes=5))
    snap_up = mgr.snapshot(now + timedelta(minutes=5))
    assert snap_up.unrealized_pnl == 5_000.0
    assert snap_up.equity == 105_000.0
    # A complete valuation raises the high-water mark; drawdown is not negative.
    assert snap_up.peak_equity == 105_000.0
    assert (snap_up.peak_equity - snap_up.equity) == 0.0

    # Downward price move to 45,000
    mgr.set_market_price("BTCUSDT", 45_000.0, timestamp=now + timedelta(minutes=10))
    snap_down = mgr.snapshot(now + timedelta(minutes=10))
    assert snap_down.unrealized_pnl == -5_000.0
    assert snap_down.equity == 95_000.0
    # Peak stays at the 105,000 unrealized high-water mark; drawdown is 10,000.
    assert snap_down.peak_equity == 105_000.0
    assert (snap_down.peak_equity - snap_down.equity) == 10_000.0


def test_missing_or_invalid_price_never_silently_falls_back_to_entry_price(tmp_path: Path) -> None:
    """Requirement 6: Missing or invalid price never silently falls back to entry price."""
    cfg = FillConfig(initial_cash=100_000.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")
    now = utc_now()

    # Apply open without a current_price
    mgr.apply_open(
        position_id="pos-1",
        trade_id="trade-1",
        fill_id="fill-1",
        symbol="BTCUSDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50_000.0,
        fill_price=50_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=now,
        current_price=None,  # explicitly missing
    )

    # Non-strict snapshot: valuation is incomplete, never assumes 50,000
    snap = mgr.snapshot(now, strict=False)
    assert snap.valuation_status == "incomplete"
    assert "BTCUSDT" in snap.unpriced_symbols
    # Equity only reflects cash, unpriced asset is 0.0, NOT entry price
    assert snap.equity == 50_000.0  # 100k - 50k cash spent
    assert snap.unrealized_pnl == 0.0

    # Strict snapshot fails closed
    with pytest.raises(PaperValuationError, match="missing_price"):
        mgr.snapshot(now, strict=True)

    # Invalid prices are rejected
    with pytest.raises(PaperValuationError, match="positive finite number"):
        mgr.set_market_price("BTCUSDT", -10.0)

    with pytest.raises(PaperValuationError, match="positive finite number"):
        mgr.set_market_price("BTCUSDT", 0.0)

    with pytest.raises(PaperValuationError, match="positive finite number"):
        mgr.set_market_price("BTCUSDT", float("nan"))

    with pytest.raises(PaperValuationError, match="positive finite number"):
        mgr.set_market_price("BTCUSDT", float("inf"))


def test_missing_price_strict_and_incomplete_contract(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Requirement 7: Missing price follows the existing strict/incomplete valuation contract."""
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance", quote_currency="USDT")
    buy_records = [_valid_crypto_buy_row(symbol="BTCUSDT", price=50_000.0)]

    auto_paper_trade_scanner_results(
        buy_records,
        default_market_id="crypto:binance",
        store=store,
        quantity=1.0,
    )

    # Clear cached market prices in store to simulate missing prices
    store._market_prices.clear()

    # FileStore compute_portfolio_state with strict=False
    state = store.compute_portfolio_state(strict=False)
    assert state.valuation_status == "incomplete"
    assert "BTCUSDT" in state.unpriced_symbols

    # FileStore compute_portfolio_state with strict=True
    with pytest.raises(PaperValuationError, match="missing_price"):
        store.compute_portfolio_state(strict=True)


def test_multiple_positions_valued_correctly_when_all_prices_available(tmp_path: Path) -> None:
    """Requirement 8: Multiple positions are valued correctly when all required prices are available."""
    cfg = FillConfig(initial_cash=100_000.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")
    now = utc_now()

    mgr.apply_open(
        position_id="pos-btc",
        trade_id="trade-btc",
        fill_id="fill-btc",
        symbol="BTCUSDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=0.5,
        entry_price=50_000.0,
        fill_price=50_000.0,
        commission=25.0,
        slippage=0.0,
        timestamp=now,
        current_price=50_000.0,
    )
    mgr.apply_open(
        position_id="pos-eth",
        trade_id="trade-eth",
        fill_id="fill-eth",
        symbol="ETHUSDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=5.0,
        entry_price=3_000.0,
        fill_price=3_000.0,
        commission=15.0,
        slippage=0.0,
        timestamp=now,
        current_price=3_000.0,
    )

    # Cash spent: (0.5 * 50k + 25) + (5.0 * 3k + 15) = 25025 + 15015 = 40040. Cash left = 59960.
    assert mgr.cash == pytest.approx(59_960.0, abs=1e-4)

    # Now update prices: BTC -> 52,000, ETH -> 3,200
    mgr.update_market_prices({
        "BTCUSDT": 52_000.0,
        "ETHUSDT": 3_200.0,
    })

    snap = mgr.snapshot(now, strict=True)
    assert snap.valuation_status == "marked_to_market"
    assert snap.unpriced_symbols == ()

    expected_market_val = (0.5 * 52_000.0) + (5.0 * 3_200.0)  # 26,000 + 16,000 = 42,000
    assert snap.equity == pytest.approx(59_960.0 + 42_000.0, abs=1e-4)

    # Unrealized PnL: BTC unrealized = 0.5 * (52k - 50k) = 1,000. ETH unrealized = 5.0 * (3.2k - 3k) = 1,000.
    assert snap.unrealized_pnl == pytest.approx(2_000.0, abs=1e-4)


def test_missing_price_for_one_position_marks_portfolio_incomplete(tmp_path: Path) -> None:
    """Requirement 9: Missing price for one position cannot silently produce a complete but incorrect portfolio equity."""
    cfg = FillConfig(initial_cash=100_000.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")
    now = utc_now()

    mgr.apply_open(
        position_id="pos-btc",
        trade_id="trade-btc",
        fill_id="fill-btc",
        symbol="BTCUSDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=50_000.0,
        fill_price=50_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=now,
        current_price=50_000.0,
    )
    mgr.apply_open(
        position_id="pos-eth",
        trade_id="trade-eth",
        fill_id="fill-eth",
        symbol="ETHUSDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=10.0,
        entry_price=3_000.0,
        fill_price=3_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=now,
        current_price=None,  # ETH missing
    )

    # Non-strict snapshot
    snap = mgr.snapshot(now, strict=False)
    assert snap.valuation_status == "incomplete"
    assert "ETHUSDT" in snap.unpriced_symbols
    assert "BTCUSDT" not in snap.unpriced_symbols

    # Strict snapshot
    with pytest.raises(PaperValuationError, match="missing_price"):
        mgr.snapshot(now, strict=True)


def test_crypto_spot_usdt_and_psx_pkr_market_and_price_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Requirement 10: Crypto Spot USDT and PSX PKR stores and prices remain isolated."""
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    crypto_store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance", quote_currency="USDT")
    psx_store = FilePaperTradingStore(base_dir=tmp_path / "psx", market_id="psx", quote_currency="PKR")

    crypto_row = _valid_crypto_buy_row(symbol="BTCUSDT", price=50_000.0)
    psx_row = _valid_psx_buy_row(symbol="OGDC", price=150.0)

    auto_paper_trade_scanner_results(
        [crypto_row],
        default_market_id="crypto:binance",
        store=crypto_store,
        quantity=1.0,
    )
    auto_paper_trade_scanner_results(
        [psx_row],
        default_market_id="psx",
        store=psx_store,
        quantity=100.0,
    )

    # Crypto store only has BTCUSDT
    assert crypto_store.get_market_price("BTCUSDT") is not None
    assert crypto_store.get_market_price("OGDC") is None
    assert crypto_store.quote_currency == "USDT"

    # PSX store only has OGDC
    assert psx_store.get_market_price("OGDC") is not None
    assert psx_store.get_market_price("BTCUSDT") is None
    assert psx_store.quote_currency == "PKR"

    # Feeding PSX row into Crypto adapter must NOT cross-pollinate prices
    auto_paper_trade_scanner_results(
        [psx_row],
        default_market_id="crypto:binance",
        store=crypto_store,
        quantity=10.0,
    )

    assert crypto_store.get_market_price("OGDC") is None


def test_integration_real_adapter_to_portfolio_production_chain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Integration test exercising the real adapter-to-portfolio production chain."""
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance", quote_currency="USDT")

    # Step 1: BUY scan row
    buy_row = _valid_crypto_buy_row(symbol="BTCUSDT", price=50_000.0, ts="2026-10-24T00:00:00Z")
    res1 = auto_paper_trade_scanner_results(
        [buy_row],
        default_market_id="crypto:binance",
        store=store,
        quantity=1.0,
    )
    assert len(res1) == 1
    assert res1[0].status == PaperSessionStatus.FILLED

    # Check persisted records
    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1
    assert len(store.list_positions()) == 1
    assert len(store.list_pnl_entries()) == 1

    state1 = store.compute_portfolio_state()
    assert state1.valuation_status == "marked_to_market"
    assert (state1.peak_equity - state1.equity) < 100.0  # No 100% notional collapse

    # Step 2: HOLD scan row with higher market price
    hold_row = {
        "symbol": "BTCUSDT",
        "signal": "HOLD",
        "current_price": 54_000.0,
        "timestamp": "2026-10-24T01:00:00Z",
        "market": "crypto:binance",
    }
    res2 = auto_paper_trade_scanner_results(
        [hold_row],
        default_market_id="crypto:binance",
        store=store,
        quantity=1.0,
    )
    assert len(res2) == 0

    state2 = store.compute_portfolio_state()
    assert state2.valuation_status == "marked_to_market"
    assert state2.equity == pytest.approx(state1.equity + 4_000.0, abs=1e-4)

    # Step 3: Reload store from disk and ensure market price cache and state remain valid
    new_store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance", quote_currency="USDT")
    new_store.reload()
    assert len(new_store.list_positions()) == 1
    new_store.set_market_price("BTCUSDT", 54_000.0)
    state3 = new_store.compute_portfolio_state()
    assert state3.equity == pytest.approx(state2.equity, abs=1e-4)


def test_non_directional_rows_neutral_wait_refresh_prices_without_trading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify NEUTRAL and WAIT rows refresh market prices without trading."""
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance", quote_currency="USDT")

    records = [
        {
            "symbol": "ETHUSDT",
            "signal": "NEUTRAL",
            "current_price": 3_100.0,
            "timestamp": "2026-10-24T00:00:00Z",
            "market": "crypto:binance",
        },
        {
            "symbol": "SOLUSDT",
            "signal": "WAIT",
            "current_price": 180.0,
            "timestamp": "2026-10-24T00:00:00Z",
            "market": "crypto:binance",
        },
    ]

    result = auto_paper_trade_scanner_results(
        records,
        default_market_id="crypto:binance",
        store=store,
    )

    assert len(result) == 0
    assert len(store.list_orders()) == 0
    assert len(store.list_positions()) == 0

    # Both prices were ingested
    eth_p = store.get_market_price("ETHUSDT")
    sol_p = store.get_market_price("SOLUSDT")
    assert eth_p is not None and eth_p[0] == 3_100.0
    assert sol_p is not None and sol_p[0] == 180.0
