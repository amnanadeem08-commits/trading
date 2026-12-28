"""M3 regression tests: paper-trading short equity, atomic opens, peak restoration,
read-only snapshots, bare-float freshness, and related accounting."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperPortfolioManager,
    PaperValuationError,
)
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.ledger import PnLLedger, PositionLedger

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _open(mgr, *, side=PaperOrderSide.BUY, qty=1.0, entry=100.0, fill=100.0,
          comm=0.0, ts=T0, pid="pos-1", current_price=None):
    return mgr.apply_open(
        position_id=pid, trade_id="tr-" + pid, fill_id="fill-" + pid,
        symbol="BTC/USDT", market="crypto:binance", side=side, quantity=qty,
        entry_price=entry, fill_price=fill, commission=comm, slippage=0.0,
        timestamp=ts, current_price=current_price,
    )


def _reload(cfg, mgr, *, market_id=None):
    pl, nl = PositionLedger(), PnLLedger()
    for p in mgr.position_ledger.entries():
        pl.append(p)
    for p in mgr.pnl_ledger.entries():
        nl.append(p)
    return PaperPortfolioManager(
        config=cfg, position_ledger=pl, pnl_ledger=nl, market_id=market_id
    )


def _pnl_row(*, market="crypto:binance", running_equity=1000.0, drawdown=0.0,
             peak_equity=None, trade_id="trade-1"):
    return PnLLedgerEntry(
        trade_id=trade_id,
        position_id="pos-" + trade_id,
        symbol="SYM",
        market=market,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=0.0,
        slippage=0.0,
        running_equity=running_equity,
        drawdown=drawdown,
        peak_equity=peak_equity,
        timestamp=T0,
        fill_id="fill-" + trade_id,
    )


def _legacy_short_manager(cfg):
    """Build a manager from legacy persisted SELL rows for read-only recovery checks."""
    initial = cfg.initial_cash
    pl = PositionLedger()
    pl.append(
        PositionLedgerEntry(
            position_id="pos-legacy-short",
            symbol="BTC/USDT",
            market="crypto:binance",
            currency="USDT",
            side=PaperOrderSide.SELL,
            quantity=1.0,
            entry_price=100.0,
            fill_price=100.0,
            status=PositionStatus.OPEN,
            opened_at=T0,
            closed_at=None,
            fill_id="fill-legacy-short",
            trade_id="tr-legacy-short",
        )
    )
    nl = PnLLedger()
    nl.append(
        PnLLedgerEntry(
            trade_id="tr-legacy-short",
            position_id="pos-legacy-short",
            symbol="BTC/USDT",
            market="crypto:binance",
            currency="USDT",
            realized_pnl=0.0,
            unrealized_pnl=0.0,
            commission=1.0,
            slippage=0.0,
            running_equity=initial + 99.0,
            drawdown=0.0,
            peak_equity=initial,
            timestamp=T0,
            fill_id="fill-legacy-short",
        )
    )
    return PaperPortfolioManager(
        config=cfg,
        position_ledger=pl,
        pnl_ledger=nl,
        market_id="crypto:binance",
        quote_currency="USDT",
    )


def test_m3_legacy_short_row_equity_is_read_only():
    mgr = _legacy_short_manager(FillConfig(initial_cash=100_000.0))
    # Legacy persisted short row: cash = 100,000 + 100 - 1 = 100,099.
    assert mgr.cash == pytest.approx(100_099.0)
    # At price 90: liability 90, unrealized gain 10 -> equity = 100,099 - 90 = 100,009.
    st = mgr.snapshot(T0, current_prices={"BTC/USDT": (90.0, T0)}, strict=True)
    assert st.valuation_status == "marked_to_market"
    assert st.equity == pytest.approx(100_009.0)
    assert st.unrealized_pnl == pytest.approx(10.0)
    # Read-only recovery does not append new ledger rows.
    assert len(mgr.position_ledger.entries()) == 1
    assert len(mgr.pnl_ledger.entries()) == 1


def test_m3_legacy_short_row_equity_at_loss_is_read_only():
    mgr = _legacy_short_manager(FillConfig(initial_cash=100_000.0))
    # At price 110: liability 110, unrealized loss 10 -> equity = 100,099 - 110 = 99,989.
    st = mgr.snapshot(T0, current_prices={"BTC/USDT": (110.0, T0)}, strict=True)
    assert st.equity == pytest.approx(99_989.0)
    assert st.unrealized_pnl == pytest.approx(-10.0)
    assert len(mgr.position_ledger.entries()) == 1
    assert len(mgr.pnl_ledger.entries()) == 1


def test_m3_failed_validation_does_not_change_cash_or_ledgers():
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    with pytest.raises(PaperValuationError):
        _open(mgr, comm=0.1, current_price=-100.0)
    assert mgr.cash == pytest.approx(1000.0)
    assert len(mgr.position_ledger.entries()) == 0
    assert len(mgr.pnl_ledger.entries()) == 0
    assert mgr.get_market_price("BTC/USDT") is None

    # Invalid position fields also fail before any price or ledger mutation.
    with pytest.raises(ValidationError):
        _open(mgr, qty=0.0, current_price=100.0)
    assert mgr.cash == pytest.approx(1000.0)
    assert len(mgr.position_ledger.entries()) == 0
    assert len(mgr.pnl_ledger.entries()) == 0
    assert mgr.get_market_price("BTC/USDT") is None


def test_m3_failed_open_with_naive_timestamp_does_not_change_cash():
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    naive = datetime(2026, 1, 1, 12, 0)
    with pytest.raises(PaperValuationError):
        _open(mgr, comm=0.1, ts=naive, current_price=100.0)
    assert mgr.cash == pytest.approx(1000.0)
    assert len(mgr.position_ledger.entries()) == 0
    assert mgr.get_market_price("BTC/USDT") is None


def test_m3_failed_position_ledger_append_is_atomic(monkeypatch):
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    original_append = mgr.position_ledger.append

    def append_then_fail(entry):
        original_append(entry)
        raise RuntimeError("position append failed")

    monkeypatch.setattr(mgr.position_ledger, "append", append_then_fail)
    with pytest.raises(RuntimeError, match="position append failed"):
        _open(mgr, comm=0.1, current_price=100.0)
    assert mgr.cash == pytest.approx(1000.0)
    assert mgr.position_ledger.entries() == ()
    assert mgr.pnl_ledger.entries() == ()
    assert mgr.get_market_price("BTC/USDT") is None
    assert mgr.snapshot(T0).peak_equity == pytest.approx(1000.0)


def test_m3_failed_pnl_ledger_append_is_atomic(monkeypatch):
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    original_append = mgr.pnl_ledger.append

    def append_then_fail(entry):
        original_append(entry)
        raise RuntimeError("pnl append failed")

    monkeypatch.setattr(mgr.pnl_ledger, "append", append_then_fail)
    with pytest.raises(RuntimeError, match="pnl append failed"):
        _open(mgr, comm=0.1, current_price=100.0)
    assert mgr.cash == pytest.approx(1000.0)
    assert mgr.position_ledger.entries() == ()
    assert mgr.pnl_ledger.entries() == ()
    assert mgr.get_market_price("BTC/USDT") is None
    assert mgr.snapshot(T0).peak_equity == pytest.approx(1000.0)


def test_m3_peak_equity_survives_restart():
    cfg = FillConfig(initial_cash=1000.0)
    mgr = PaperPortfolioManager(config=cfg)
    # Open at fill 100 with a current price of 200 -> equity 1100, peak 1100.
    pos, _, state = _open(mgr, current_price=200.0)
    assert state.peak_equity == pytest.approx(1100.0)
    # Close at 100 -> cash 1000; historical peak 1100, drawdown 100.
    closed_pos, closed_pnl, closed = mgr.apply_close(
        pos, trade_id="tr-close", fill_id="fill-close", fill_price=100.0,
        commission=0.0, slippage=0.0, timestamp=T0,
    )
    assert closed_pos.status == PositionStatus.CLOSED
    assert mgr.cash == pytest.approx(1000.0)
    assert closed.peak_equity == pytest.approx(1100.0)
    assert closed_pnl.peak_equity == pytest.approx(1100.0)
    assert closed_pnl.drawdown == pytest.approx(100.0)

    mgr2 = _reload(cfg, mgr)
    state2 = mgr2.snapshot(T0)
    assert state2.peak_equity == pytest.approx(1100.0)


def test_m3_peak_restore_uses_max_of_multiple_pnl_entries():
    cfg = FillConfig(initial_cash=1000.0)
    mgr = PaperPortfolioManager(config=cfg)
    pos1, _, _ = _open(mgr, pid="p1", current_price=200.0)
    assert mgr._peak_equity == pytest.approx(1100.0)
    mgr.apply_close(
        pos1, trade_id="tr-c1", fill_id="f-c1", fill_price=100.0,
        commission=0.0, slippage=0.0, timestamp=T0,
    )
    _open(mgr, pid="p2", ts=T0 + timedelta(seconds=1), current_price=300.0)
    assert mgr._peak_equity == pytest.approx(1200.0)
    assert len(mgr.pnl_ledger.entries()) == 3

    mgr2 = _reload(cfg, mgr)
    assert mgr2.snapshot(T0 + timedelta(seconds=2)).peak_equity == pytest.approx(1200.0)


def test_m3_peak_restore_filters_by_market_and_handles_legacy_rows():
    cfg = FillConfig(initial_cash=1000.0)
    pl, nl = PositionLedger(), PnLLedger()
    # Legacy row: drawdown is an absolute currency amount (990 + 10 = 1000).
    nl.append(_pnl_row(market="crypto:binance", running_equity=990.0, drawdown=10.0, trade_id="c1"))
    # Explicit authoritative peak for crypto.
    nl.append(_pnl_row(market="crypto:binance", peak_equity=1100.0, trade_id="c2"))
    # High peak from another market must not leak into the crypto manager.
    nl.append(_pnl_row(market="equity:psx", peak_equity=9000.0, trade_id="p1"))

    crypto_mgr = PaperPortfolioManager(
        config=cfg, position_ledger=pl, pnl_ledger=nl, market_id="crypto:binance"
    )
    assert crypto_mgr.snapshot(T0).peak_equity == pytest.approx(1100.0)

    psx_mgr = PaperPortfolioManager(
        config=cfg, position_ledger=pl, pnl_ledger=nl, market_id="equity:psx"
    )
    assert psx_mgr.snapshot(T0).peak_equity == pytest.approx(9000.0)


def test_m3_peak_restore_legacy_formula_is_absolute_amount():
    cfg = FillConfig(initial_cash=100_000.0)
    nl = PnLLedger()
    # Known legacy example: running 99,990 with drawdown 10 implies peak 100,000.
    nl.append(_pnl_row(running_equity=99_990.0, drawdown=10.0, trade_id="t1"))
    nl.append(_pnl_row(running_equity=100_500.0, drawdown=150.0, trade_id="t2"))
    mgr = PaperPortfolioManager(config=cfg, pnl_ledger=nl, market_id="crypto:binance")
    # Drawdown is absolute: 100,500 + 150 = 100,650 (not a percentage).
    assert mgr.snapshot(T0).peak_equity == pytest.approx(100_650.0)


def test_m3_incomplete_legacy_short_row_restores_authoritative_peak():
    cfg = FillConfig(initial_cash=100_000.0)
    mgr = _legacy_short_manager(cfg)
    pnl = mgr.pnl_ledger.entries()[0]
    assert pnl.running_equity == pytest.approx(100_099.0)
    assert pnl.drawdown == pytest.approx(0.0)
    # Legacy formula on this incomplete row would wrongly give 100,099.
    assert pnl.peak_equity == pytest.approx(100_000.0)
    mgr2 = _reload(cfg, mgr)
    st = mgr2.snapshot(T0)
    assert st.valuation_status == "incomplete"
    assert st.equity == pytest.approx(100_099.0)
    assert st.peak_equity == pytest.approx(100_000.0)


def test_m3_snapshot_cached_price_is_read_only():
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    _open(mgr, current_price=100.0)
    assert mgr._peak_equity == pytest.approx(1000.0)
    assert mgr.set_market_price("BTC/USDT", 110.0, T0 + timedelta(seconds=10)) is True
    t1 = T0 + timedelta(seconds=10)
    snap1 = mgr.snapshot(t1, strict=True)
    snap2 = mgr.snapshot(t1, strict=True)
    assert snap1.equity == pytest.approx(1010.0)
    # Complete valuation advances the high-water mark; cash and ledgers stay unchanged.
    assert snap1.peak_equity == pytest.approx(1010.0)
    assert snap2.peak_equity == pytest.approx(1010.0)
    assert mgr._peak_equity == pytest.approx(1010.0)
    assert mgr.cash == pytest.approx(900.0)
    assert len(mgr.position_ledger.entries()) == 1
    assert len(mgr.pnl_ledger.entries()) == 1


def test_m3_snapshot_explicit_price_is_read_only():
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    _open(mgr, current_price=100.0)
    high = mgr.snapshot(T0, current_prices={"BTC/USDT": (200.0, T0)}, strict=True)
    assert high.equity == pytest.approx(1100.0)
    assert high.peak_equity == pytest.approx(1100.0)
    repeat = mgr.snapshot(T0, current_prices={"BTC/USDT": (200.0, T0)}, strict=True)
    normal = mgr.snapshot(T0, current_prices={"BTC/USDT": (100.0, T0)}, strict=True)
    assert repeat.peak_equity == pytest.approx(1100.0)
    # High-water mark is kept after the fall back to 1000 equity.
    assert normal.peak_equity == pytest.approx(1100.0)
    assert mgr._peak_equity == pytest.approx(1100.0)
    assert mgr.cash == pytest.approx(900.0)
    assert len(mgr.position_ledger.entries()) == 1
    assert len(mgr.pnl_ledger.entries()) == 1
    assert mgr.get_market_price("BTC/USDT") == (100.0, T0)


def test_m3_bare_float_missing_timestamp_is_rejected():
    mgr = PaperPortfolioManager(
        config=FillConfig(initial_cash=1000.0, price_freshness_crypto_seconds=60.0)
    )
    _open(mgr)
    with pytest.raises(PaperValuationError) as exc:
        mgr.snapshot(T0, current_prices={"BTC/USDT": 110.0}, strict=True, max_age_seconds=60.0)
    assert exc.value.reason == "timestamp_unknown"
    st = mgr.snapshot(T0, current_prices={"BTC/USDT": 110.0}, strict=False, max_age_seconds=60.0)
    assert st.valuation_status == "incomplete"
    assert st.unpriced_reasons.get("BTC/USDT") == "timestamp_unknown"


def test_m3_tuple_quote_with_missing_timestamp_is_rejected():
    mgr = PaperPortfolioManager(
        config=FillConfig(initial_cash=1000.0, price_freshness_crypto_seconds=60.0)
    )
    _open(mgr)
    with pytest.raises(PaperValuationError) as exc:
        mgr.snapshot(
            T0, current_prices={"BTC/USDT": (110.0, None)}, strict=True, max_age_seconds=60.0
        )
    assert exc.value.reason == "timestamp_unknown"


def test_m3_stale_timestamped_quote_is_rejected():
    mgr = PaperPortfolioManager(
        config=FillConfig(initial_cash=1000.0, price_freshness_crypto_seconds=60.0)
    )
    _open(mgr)
    later = T0 + timedelta(seconds=3600)
    with pytest.raises(PaperValuationError) as exc:
        mgr.snapshot(
            later, current_prices={"BTC/USDT": (110.0, T0)}, strict=True, max_age_seconds=60.0
        )
    assert exc.value.reason == "stale_price"
    st = mgr.snapshot(
        later, current_prices={"BTC/USDT": (110.0, T0)}, strict=False, max_age_seconds=60.0
    )
    assert st.valuation_status == "incomplete"
    assert st.unpriced_reasons.get("BTC/USDT") == "stale_price"


def test_m3_fresh_timestamped_quote_is_accepted():
    mgr = PaperPortfolioManager(
        config=FillConfig(initial_cash=1000.0, price_freshness_crypto_seconds=60.0)
    )
    _open(mgr)
    t1 = T0 + timedelta(seconds=30)
    st = mgr.snapshot(
        t1, current_prices={"BTC/USDT": (110.0, T0)}, strict=True, max_age_seconds=60.0
    )
    assert st.valuation_status == "marked_to_market"
    assert st.equity == pytest.approx(1010.0)
    assert st.peak_equity == pytest.approx(1010.0)


def test_m3_file_store_bare_float_missing_timestamp_is_rejected(tmp_path):
    store = FilePaperTradingStore(
        base_dir=tmp_path / "store", market_id="crypto:binance", quote_currency="USDT"
    )
    store.record_position(
        PositionLedgerEntry(
            position_id="pos-store", symbol="BTC/USDT", market="crypto:binance", currency="USDT",
            side=PaperOrderSide.BUY, quantity=1.0, entry_price=100.0, fill_price=100.0,
            status=PositionStatus.OPEN, opened_at=T0, closed_at=None,
            fill_id="fill-store", trade_id="tr-store",
        )
    )
    cfg = FillConfig(initial_cash=1000.0, price_freshness_crypto_seconds=60.0)
    with pytest.raises(PaperValuationError) as exc:
        store.compute_portfolio_state(
            cfg, current_prices={"BTC/USDT": 110.0}, strict=True,
            max_age_seconds=60.0, as_of=T0,
        )
    assert exc.value.reason == "timestamp_unknown"
    state = store.compute_portfolio_state(
        cfg, current_prices={"BTC/USDT": (110.0, T0)}, strict=True,
        max_age_seconds=60.0, as_of=T0,
    )
    assert state.valuation_status == "marked_to_market"
    assert state.equity == pytest.approx(1010.0)


def test_m3_missing_timestamp_actual_behaviour_is_documented():
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    assert mgr.set_market_price("BTC/USDT", 100.0, T0) is True
    result = mgr.set_market_price("BTC/USDT", 101.0, None)
    price, ts = mgr.get_market_price("BTC/USDT")
    # Current code accepts the quote and keeps the old timestamp. A rule change needs approval.
    assert result is True
    assert price == pytest.approx(101.0)
    assert ts == T0


def test_m3_out_of_order_quote_is_rejected():
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    assert mgr.set_market_price("BTC/USDT", 100.0, T0) is True
    assert mgr.set_market_price("BTC/USDT", 101.0, T0 - timedelta(seconds=1)) is False
    price, _ = mgr.get_market_price("BTC/USDT")
    assert price == pytest.approx(100.0)


def test_m3_realized_pnl_vs_cash_delta_diagnostic():
    mgr = PaperPortfolioManager(config=FillConfig(initial_cash=1000.0))
    pos, _, _ = _open(mgr, entry=100.0, fill=100.5, comm=0.1)
    _, pnl, _ = mgr.apply_close(
        pos, trade_id="tr-close", fill_id="fill-close", fill_price=110.0,
        commission=0.1, slippage=0.0, timestamp=T0,
    )
    cash_delta = mgr.cash - 1000.0
    assert cash_delta == pytest.approx(9.3)
    assert pnl.realized_pnl == pytest.approx(9.9)
    assert pnl.realized_pnl - cash_delta == pytest.approx(0.6)


def test_m3_legacy_short_close_cash_and_realized_diagnostic():
    mgr = _legacy_short_manager(FillConfig(initial_cash=1000.0))
    pos = mgr.position_ledger.entries()[0]
    assert mgr.cash == pytest.approx(1099.0)
    _, pnl, _ = mgr.apply_close(
        pos, trade_id="tr-close", fill_id="fill-close", fill_price=90.0,
        commission=1.0, slippage=0.0, timestamp=T0,
    )
    assert mgr.cash == pytest.approx(1008.0)
    assert pnl.realized_pnl == pytest.approx(9.0)
    assert mgr.cash - 1000.0 == pytest.approx(8.0)


def test_m3_restart_close_then_reopen_same_symbol():
    cfg = FillConfig(initial_cash=1000.0)
    mgr = PaperPortfolioManager(config=cfg)
    pos, _, _ = _open(mgr, pid="p1")
    mgr.apply_close(pos, trade_id="tr-c1", fill_id="f-c1", fill_price=101.0,
                    commission=0.0, slippage=0.0, timestamp=T0)
    mgr2 = _reload(cfg, mgr)
    assert mgr2.position_ledger.open_for_symbol("BTC/USDT") is None
    _open(mgr2, pid="p2", ts=T0 + timedelta(seconds=1))
    latest = mgr2.position_ledger.open_for_symbol("BTC/USDT")
    assert latest is not None and latest.position_id == "p2"
    assert [p.position_id for p in mgr2.open_positions()] == ["p2"]
    assert mgr2.cash == pytest.approx(901.0)


def _manager_and_store_with_open_100k(tmp_path):
    cfg = FillConfig(initial_cash=100_000.0)
    mgr = PaperPortfolioManager(
        config=cfg, market_id="crypto:binance", quote_currency="USDT"
    )
    pos, pnl, _ = _open(
        mgr, entry=100_000.0, fill=100_000.0, current_price=100_000.0, qty=1.0
    )
    store = FilePaperTradingStore(
        base_dir=tmp_path / "store", market_id="crypto:binance", quote_currency="USDT"
    )
    store.record_position(pos)
    store.record_pnl(pnl)
    return cfg, mgr, store


def test_m3_peak_equity_not_stale_at_105k_above_100k_peak(tmp_path):
    """Equity 105k with a stored 100k peak must show peak 105k, not negative drawdown."""
    cfg, mgr, store = _manager_and_store_with_open_100k(tmp_path)
    ts = T0 + timedelta(minutes=1)
    prices = {"BTC/USDT": (105_000.0, ts)}

    snap = mgr.snapshot(ts, current_prices=prices, strict=True)
    state = store.compute_portfolio_state(
        cfg, current_prices=prices, strict=True, as_of=ts
    )

    assert snap.equity == pytest.approx(105_000.0)
    assert snap.peak_equity == pytest.approx(105_000.0)
    assert snap.peak_equity - snap.equity == pytest.approx(0.0)
    assert state.equity == pytest.approx(snap.equity)
    assert state.peak_equity == pytest.approx(snap.peak_equity)
    assert state.peak_equity - state.equity == pytest.approx(0.0)


def test_m3_peak_equity_100k_with_95k_equity_shows_5k_drawdown(tmp_path):
    """Equity 95k against a true 100k high-water mark shows a 5k drawdown in both views."""
    cfg, mgr, store = _manager_and_store_with_open_100k(tmp_path)
    ts = T0 + timedelta(minutes=1)
    prices = {"BTC/USDT": (95_000.0, ts)}

    snap = mgr.snapshot(ts, current_prices=prices, strict=True)
    state = store.compute_portfolio_state(
        cfg, current_prices=prices, strict=True, as_of=ts
    )

    assert snap.equity == pytest.approx(95_000.0)
    assert snap.peak_equity == pytest.approx(100_000.0)
    assert snap.peak_equity - snap.equity == pytest.approx(5_000.0)
    assert state.equity == pytest.approx(snap.equity)
    assert state.peak_equity == pytest.approx(snap.peak_equity)
    assert state.peak_equity - state.equity == pytest.approx(5_000.0)


def test_m3_drawdown_after_fall_from_unrealized_high_water_mark(tmp_path):
    """A fall after an unrealized 105k high must keep a 105k peak and show the 3k drawdown."""
    cfg, mgr, store = _manager_and_store_with_open_100k(tmp_path)
    t_high = T0 + timedelta(minutes=1)
    high_prices = {"BTC/USDT": (105_000.0, t_high)}

    high_snap = mgr.snapshot(t_high, current_prices=high_prices, strict=True)
    high_state = store.compute_portfolio_state(
        cfg, current_prices=high_prices, strict=True, as_of=t_high
    )
    assert high_snap.peak_equity == pytest.approx(105_000.0)
    assert high_state.peak_equity == pytest.approx(105_000.0)

    t_fall = T0 + timedelta(minutes=2)
    fall_prices = {"BTC/USDT": (102_000.0, t_fall)}
    snap = mgr.snapshot(t_fall, current_prices=fall_prices, strict=True)
    state = store.compute_portfolio_state(
        cfg, current_prices=fall_prices, strict=True, as_of=t_fall
    )

    assert snap.equity == pytest.approx(102_000.0)
    assert snap.peak_equity == pytest.approx(105_000.0)
    assert snap.peak_equity - snap.equity == pytest.approx(3_000.0)
    assert state.equity == pytest.approx(snap.equity)
    assert state.peak_equity == pytest.approx(snap.peak_equity)
    assert state.peak_equity - state.equity == pytest.approx(3_000.0)
