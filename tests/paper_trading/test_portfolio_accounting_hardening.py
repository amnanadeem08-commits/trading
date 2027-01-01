"""M3 P4 portfolio accounting and drawdown hardening regression tests.

Covers the canonical durable portfolio high-water contract:
- Mark-to-market peak equity, current drawdown and maximum drawdown.
- Durable high-water state across restart and manager reload.
- Manager / FileStore consistency for the same valuation observation.
- Incomplete, stale and invalid valuations never advance the peak.
- Negative drawdown is impossible.
- Legacy PnL rows remain readable.
- Missing and corrupted high-water state is handled safely.
- Multiple market stores stay isolated.
- Journal metrics reflect the canonical maximum drawdown.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from config.settings import get_settings, reset_settings
from models.common import utc_now
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperPortfolioManager,
    PaperTradingOrchestrator,
    PaperValuationError,
    SimulatedFillExecutor,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.journal.service import set_default_paper_journal_service
from paper_trading.registry.paper_registry import PaperSessionRegistry
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.contracts.portfolio import PaperPortfolioState
from paper_trading.exceptions import PaperStorageError
from paper_trading.journal.metrics import compute_performance_metrics
from paper_trading.journal.service import PaperJournalService
from paper_trading.ledger import PnLLedger, PositionLedger

T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

CFG = FillConfig(
    initial_cash=100_000.0,
    commission_bps=0.0,
    slippage_bps=0.0,
    spread_bps=0.0,
    price_freshness_crypto_seconds=300.0,
)


@pytest.fixture(autouse=True)
def _clean_env():
    reset_settings()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    reset_paper_registry()
    set_default_paper_journal_service(None)
    yield
    reset_settings()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    reset_paper_registry()
    set_default_paper_journal_service(None)


def _new_manager(
    store: FilePaperTradingStore | None = None,
    *,
    config: FillConfig = CFG,
) -> PaperPortfolioManager:
    return PaperPortfolioManager(
        config=config,
        market_id="crypto:binance",
        quote_currency="USDT",
        state_store=store,
    )


def _open_100k(mgr: PaperPortfolioManager):
    return mgr.apply_open(
        position_id="pos-1",
        trade_id="tr-1",
        fill_id="fill-1",
        symbol="BTC/USDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100_000.0,
        fill_price=100_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=T0,
        current_price=100_000.0,
    )


def _store_for(tmp_path: Path, name: str = "crypto") -> FilePaperTradingStore:
    return FilePaperTradingStore(
        base_dir=tmp_path / name,
        market_id="crypto:binance",
        quote_currency="USDT",
    )


def _reload_manager(mgr: PaperPortfolioManager, store: FilePaperTradingStore | None = None):
    pl, nl = PositionLedger(), PnLLedger()
    for p in mgr.position_ledger.entries():
        pl.append(p)
    for p in mgr.pnl_ledger.entries():
        nl.append(p)
    reloaded = PaperPortfolioManager(
        config=CFG,
        position_ledger=pl,
        pnl_ledger=nl,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    if store is not None:
        reloaded.bind_state_store(store)
        reloaded.restore_high_water_from_store(store)
    return reloaded


def _legacy_pnl_row(
    *,
    market: str = "crypto:binance",
    running_equity: float = 99_990.0,
    drawdown: float = 10.0,
    peak_equity: float | None = None,
    trade_id: str = "legacy-1",
) -> PnLLedgerEntry:
    return PnLLedgerEntry(
        trade_id=trade_id,
        position_id=f"pos-{trade_id}",
        symbol="BTC/USDT",
        market=market,
        currency="USDT",
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=0.0,
        slippage=0.0,
        running_equity=running_equity,
        drawdown=drawdown,
        peak_equity=peak_equity,
        timestamp=T0,
        fill_id=f"fill-{trade_id}",
    )


@pytest.mark.unit
def test_canonical_peak_drawdown_sequence_manager_and_store_identical(tmp_path: Path) -> None:
    """Equity 100k -> 105k -> 102k -> 95k keeps the 105k peak and matching drawdowns."""
    store = _store_for(tmp_path)
    mgr = _new_manager(store)
    pos, pnl, initial = _open_100k(mgr)
    store.record_position(pos)
    store.record_pnl(pnl)

    # 1. Initial equity 100,000.
    assert initial.equity == pytest.approx(100_000.0)
    assert initial.peak_equity == pytest.approx(100_000.0)
    assert initial.current_drawdown == pytest.approx(0.0)
    assert initial.max_drawdown == pytest.approx(0.0)

    # 2. Equity rises to 105,000.
    t_high = T0 + timedelta(minutes=1)
    prices_high = {"BTC/USDT": (105_000.0, t_high)}
    snap_high = mgr.snapshot(t_high, current_prices=prices_high, strict=True)
    state_high = store.compute_portfolio_state(
        CFG, current_prices=prices_high, strict=True, as_of=t_high
    )
    assert snap_high.equity == pytest.approx(105_000.0)
    assert snap_high.peak_equity == pytest.approx(105_000.0)
    assert snap_high.current_drawdown == pytest.approx(0.0)
    assert snap_high.max_drawdown == pytest.approx(0.0)

    # 3-5. Equity falls to 102,000. Peak remains 105,000. Drawdown becomes 3,000.
    t_fall = T0 + timedelta(minutes=2)
    prices_fall = {"BTC/USDT": (102_000.0, t_fall)}
    snap_fall = mgr.snapshot(t_fall, current_prices=prices_fall, strict=True)
    state_fall = store.compute_portfolio_state(
        CFG, current_prices=prices_fall, strict=True, as_of=t_fall
    )
    assert snap_fall.equity == pytest.approx(102_000.0)
    assert snap_fall.peak_equity == pytest.approx(105_000.0)
    assert snap_fall.current_drawdown == pytest.approx(3_000.0)
    assert snap_fall.max_drawdown == pytest.approx(3_000.0)
    assert state_fall.equity == pytest.approx(snap_fall.equity)
    assert state_fall.peak_equity == pytest.approx(snap_fall.peak_equity)
    assert state_fall.current_drawdown == pytest.approx(snap_fall.current_drawdown)
    assert state_fall.max_drawdown == pytest.approx(snap_fall.max_drawdown)

    # 6-7. Equity falls to 95,000. Current and maximum drawdown become 10,000.
    t_deep = T0 + timedelta(minutes=3)
    prices_deep = {"BTC/USDT": (95_000.0, t_deep)}
    snap_deep = mgr.snapshot(t_deep, current_prices=prices_deep, strict=True)
    state_deep = store.compute_portfolio_state(
        CFG, current_prices=prices_deep, strict=True, as_of=t_deep
    )
    assert snap_deep.equity == pytest.approx(95_000.0)
    assert snap_deep.peak_equity == pytest.approx(105_000.0)
    assert snap_deep.current_drawdown == pytest.approx(10_000.0)
    assert snap_deep.max_drawdown == pytest.approx(10_000.0)
    assert state_deep.equity == pytest.approx(snap_deep.equity)
    assert state_deep.peak_equity == pytest.approx(snap_deep.peak_equity)
    assert state_deep.current_drawdown == pytest.approx(snap_deep.current_drawdown)
    assert state_deep.max_drawdown == pytest.approx(snap_deep.max_drawdown)

    # Identical manager/store results for the high point too.
    assert state_high.equity == pytest.approx(snap_high.equity)
    assert state_high.peak_equity == pytest.approx(snap_high.peak_equity)


@pytest.mark.unit
def test_restart_preserves_mark_to_market_peak_equity_and_max_drawdown(tmp_path: Path) -> None:
    store = _store_for(tmp_path)
    mgr = _new_manager(store)
    pos, pnl, _ = _open_100k(mgr)
    store.record_position(pos)
    store.record_pnl(pnl)

    t_high = T0 + timedelta(minutes=1)
    mgr.snapshot(t_high, current_prices={"BTC/USDT": (105_000.0, t_high)}, strict=True)

    # State file exists and holds the unrealized high-water mark.
    assert store.high_water_state_path.exists()
    persisted = store.get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(105_000.0)

    # Repeated identical valuation observation is idempotent (no file rewrite).
    before_bytes = store.high_water_state_path.read_bytes()
    again = store.record_valuation_observation(
        105_000.0, t_high, valuation_status="marked_to_market", config=CFG
    )
    assert again[0] == pytest.approx(105_000.0)
    assert again[1] == pytest.approx(0.0)
    assert store.high_water_state_path.read_bytes() == before_bytes

    # Simulated restart: fresh store and fresh manager from the same directory.
    store2 = _store_for(tmp_path)
    pl2, nl2 = PositionLedger(), PnLLedger()
    for p in store2.list_positions():
        pl2.append(p)
    for p in store2.list_pnl_entries():
        nl2.append(p)
    mgr2 = PaperPortfolioManager(
        config=CFG,
        position_ledger=pl2,
        pnl_ledger=nl2,
        market_id="crypto:binance",
        quote_currency="USDT",
        state_store=store2,
    )
    mgr2.restore_high_water_from_store(store2)

    t_fall = T0 + timedelta(minutes=2)
    prices_fall = {"BTC/USDT": (95_000.0, t_fall)}
    snap = mgr2.snapshot(t_fall, current_prices=prices_fall, strict=True)
    state = store2.compute_portfolio_state(
        CFG, current_prices=prices_fall, strict=True, as_of=t_fall
    )
    assert snap.peak_equity == pytest.approx(105_000.0)
    assert snap.current_drawdown == pytest.approx(10_000.0)
    assert snap.max_drawdown == pytest.approx(10_000.0)
    assert state.peak_equity == pytest.approx(105_000.0)
    assert state.current_drawdown == pytest.approx(10_000.0)
    assert state.max_drawdown == pytest.approx(10_000.0)


@pytest.mark.unit
def test_manager_reload_preserves_persisted_peak_equity(tmp_path: Path) -> None:
    store = _store_for(tmp_path)
    mgr = _new_manager(store)
    pos, pnl, _ = _open_100k(mgr)
    store.record_position(pos)
    store.record_pnl(pnl)

    t_high = T0 + timedelta(minutes=1)
    mgr.snapshot(t_high, current_prices={"BTC/USDT": (108_000.0, t_high)}, strict=True)

    reloaded = _reload_manager(mgr, store)
    assert reloaded._peak_equity == pytest.approx(108_000.0)
    snap = reloaded.snapshot(
        t_high, current_prices={"BTC/USDT": (100_000.0, t_high)}, strict=True
    )
    assert snap.peak_equity == pytest.approx(108_000.0)
    assert snap.current_drawdown == pytest.approx(8_000.0)


@pytest.mark.unit
def test_incomplete_valuation_does_not_advance_peak(tmp_path: Path) -> None:
    store = _store_for(tmp_path)
    mgr = _new_manager(store)
    pos, pnl, _ = _open_100k(mgr)
    store.record_position(pos)
    store.record_pnl(pnl)

    t_high = T0 + timedelta(minutes=1)
    mgr.snapshot(t_high, current_prices={"BTC/USDT": (105_000.0, t_high)}, strict=True)

    # Missing price at a much later time: incomplete valuation.
    t_missing = T0 + timedelta(minutes=20)
    snap = mgr.snapshot(t_missing, current_prices={}, strict=False)
    assert snap.valuation_status == "incomplete"
    assert snap.peak_equity == pytest.approx(105_000.0)
    assert snap.current_drawdown is None
    assert snap.max_drawdown == pytest.approx(0.0)

    # Explicit incomplete observation on the store never advances peak.
    peak, max_dd = store.record_valuation_observation(
        90_000.0,
        t_missing,
        valuation_status="incomplete",
        config=CFG,
    )
    assert peak == pytest.approx(105_000.0)
    assert max_dd == pytest.approx(0.0)

    state = store.compute_portfolio_state(
        CFG, current_prices={}, strict=False, as_of=t_missing
    )
    assert state.valuation_status == "incomplete"
    assert state.peak_equity == pytest.approx(105_000.0)
    assert state.current_drawdown is None
    assert state.max_drawdown == pytest.approx(0.0)


@pytest.mark.unit
def test_stale_and_invalid_valuation_do_not_advance_peak(tmp_path: Path) -> None:
    store = _store_for(tmp_path)
    mgr = _new_manager(store)
    pos, pnl, _ = _open_100k(mgr)
    store.record_position(pos)
    store.record_pnl(pnl)

    # Stale quote with a much higher price must never advance the peak.
    t_stale = T0 + timedelta(seconds=400)
    stale_prices = {"BTC/USDT": (200_000.0, T0)}
    snap = mgr.snapshot(t_stale, current_prices=stale_prices, strict=False)
    assert snap.valuation_status == "incomplete"
    assert snap.unpriced_reasons.get("BTC/USDT") == "stale_price"
    assert snap.current_drawdown is None
    assert snap.peak_equity == pytest.approx(100_000.0)
    assert mgr._peak_equity == pytest.approx(100_000.0)

    state = store.compute_portfolio_state(
        CFG, current_prices=stale_prices, strict=False, as_of=t_stale
    )
    assert state.valuation_status == "incomplete"
    assert state.peak_equity == pytest.approx(100_000.0)
    stored = store.get_high_water_state()
    assert stored is None or stored["peak_equity"] == pytest.approx(100_000.0)

    # Invalid stored price fails closed and does not advance the peak.
    with pytest.raises(PaperValuationError):
        mgr.set_market_price("BTC/USDT", -1.0, timestamp=t_stale)
    with pytest.raises(PaperValuationError):
        store.record_valuation_observation(float("nan"), t_stale)


@pytest.mark.unit
def test_negative_drawdown_is_impossible() -> None:
    mgr = _new_manager()
    _open_100k(mgr)
    t1 = T0 + timedelta(minutes=1)
    snap = mgr.snapshot(t1, current_prices={"BTC/USDT": (120_000.0, t1)}, strict=True)
    assert snap.equity == pytest.approx(120_000.0)
    assert snap.peak_equity == pytest.approx(120_000.0)
    assert snap.current_drawdown == pytest.approx(0.0)
    assert snap.max_drawdown == pytest.approx(0.0)
    assert snap.current_drawdown >= 0.0
    assert snap.max_drawdown >= 0.0

    with pytest.raises(ValidationError):
        PaperPortfolioState(
            cash=0.0,
            equity=100.0,
            margin_used=0.0,
            free_margin=100.0,
            peak_equity=100.0,
            current_drawdown=-1.0,
        )
    with pytest.raises(ValidationError):
        PaperPortfolioState(
            cash=0.0,
            equity=100.0,
            margin_used=0.0,
            free_margin=100.0,
            peak_equity=100.0,
            max_drawdown=-1.0,
        )


@pytest.mark.unit
def test_legacy_ledger_rows_remain_readable_and_missing_state_is_safe(tmp_path: Path) -> None:
    store = _store_for(tmp_path)
    assert not store.high_water_state_path.exists()
    assert store.get_high_water_state() is None

    legacy = _legacy_pnl_row(running_equity=99_990.0, drawdown=10.0, peak_equity=None)
    store.record_pnl(legacy)
    state = store.compute_portfolio_state(FillConfig(initial_cash=100_000.0))
    assert state.valuation_status == "cash_only"
    assert state.peak_equity == pytest.approx(100_000.0)
    assert state.current_drawdown == pytest.approx(0.0)
    assert state.max_drawdown == pytest.approx(10.0)
    # Legacy PnL row unchanged and readable.
    assert store.list_pnl_entries()[0].peak_equity is None

    nl = PnLLedger()
    nl.append(legacy)
    nl.append(_legacy_pnl_row(running_equity=100_500.0, drawdown=150.0, trade_id="legacy-2"))
    mgr = PaperPortfolioManager(
        config=FillConfig(initial_cash=100_000.0),
        pnl_ledger=nl,
        market_id="crypto:binance",
    )
    snap = mgr.snapshot(T0)
    assert snap.peak_equity == pytest.approx(100_650.0)
    # The complete cash-only observation at 100,000 shows 650 drawdown from the
    # authoritative 100,650 peak; max drawdown is the largest observed drawdown.
    assert snap.current_drawdown == pytest.approx(650.0)
    assert snap.max_drawdown == pytest.approx(650.0)


@pytest.mark.unit
def test_corrupted_high_water_state_fails_closed_without_reset(tmp_path: Path) -> None:
    store = _store_for(tmp_path)
    store.record_valuation_observation(105_000.0, T0, config=CFG)
    state_path = store.high_water_state_path
    state_path.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(PaperStorageError, match="Corrupted high-water state"):
        FilePaperTradingStore(
            base_dir=tmp_path / "crypto",
            market_id="crypto:binance",
            quote_currency="USDT",
        )
    # Corrupted file is not overwritten with a silently reset state.
    assert state_path.read_text(encoding="utf-8") == "{not valid json"

    # Structurally invalid state is also rejected.
    state_path.write_text(
        '{"version": 1, "scopes": {"crypto:binance|USDT": {"peak_equity": -5}}}',
        encoding="utf-8",
    )
    with pytest.raises(PaperStorageError):
        FilePaperTradingStore(
            base_dir=tmp_path / "crypto",
            market_id="crypto:binance",
            quote_currency="USDT",
        )


@pytest.mark.unit
def test_multiple_market_stores_remain_isolated(tmp_path: Path) -> None:
    crypto_store = _store_for(tmp_path, "crypto")
    psx_store = FilePaperTradingStore(
        base_dir=tmp_path / "psx", market_id="psx", quote_currency="PKR"
    )

    peak_crypto, max_dd_crypto = crypto_store.record_valuation_observation(
        105_000.0, T0, config=FillConfig(initial_cash=100_000.0)
    )
    peak_psx, max_dd_psx = psx_store.record_valuation_observation(
        50_000.0, T0, config=FillConfig(initial_cash=50_000.0)
    )
    assert peak_crypto == pytest.approx(105_000.0)
    assert max_dd_crypto == pytest.approx(0.0)
    assert peak_psx == pytest.approx(50_000.0)
    assert max_dd_psx == pytest.approx(0.0)

    # Higher PSX observation must not leak into crypto's persisted state.
    psx_store.record_valuation_observation(
        900_000.0, T0 + timedelta(minutes=1), config=FillConfig(initial_cash=50_000.0)
    )
    assert crypto_store.get_high_water_state()["peak_equity"] == pytest.approx(105_000.0)
    assert psx_store.get_high_water_state()["peak_equity"] == pytest.approx(900_000.0)
    assert crypto_store.high_water_state_path != psx_store.high_water_state_path

    # Two market scopes sharing one directory also keep separate state entries.
    shared = tmp_path / "shared"
    shared_crypto = FilePaperTradingStore(
        base_dir=shared, market_id="crypto:binance", quote_currency="USDT"
    )
    shared_psx = FilePaperTradingStore(
        base_dir=shared, market_id="psx", quote_currency="PKR"
    )
    shared_crypto.record_valuation_observation(110_000.0, T0, config=CFG)
    shared_psx.record_valuation_observation(60_000.0, T0, config=FillConfig(initial_cash=50_000.0))
    assert shared_crypto.get_high_water_state()["peak_equity"] == pytest.approx(110_000.0)
    assert shared_psx.get_high_water_state()["peak_equity"] == pytest.approx(60_000.0)


@pytest.mark.unit
def test_journal_metrics_reflect_canonical_max_drawdown() -> None:
    pnl_rows = (
        _legacy_pnl_row(running_equity=97_000.0, drawdown=3_000.0, trade_id="t1"),
    )
    metrics = compute_performance_metrics((), pnl_entries=pnl_rows)
    assert metrics.max_drawdown == pytest.approx(3_000.0)

    metrics_with_portfolio = compute_performance_metrics(
        (),
        pnl_entries=pnl_rows,
        portfolio_max_drawdown=10_000.0,
    )
    assert metrics_with_portfolio.max_drawdown == pytest.approx(10_000.0)
    assert metrics_with_portfolio.max_drawdown >= 0.0

    # Trade-transition rows alone never hide a larger mark-to-market drawdown.
    lower = compute_performance_metrics((), pnl_entries=(), portfolio_max_drawdown=10_000.0)
    assert lower.max_drawdown == pytest.approx(10_000.0)

    # Negative inputs are clamped, never reported negative.
    clamped = compute_performance_metrics((), pnl_entries=(), portfolio_max_drawdown=-50.0)
    assert clamped.max_drawdown == pytest.approx(0.0)

    empty = compute_performance_metrics(())
    assert empty.max_drawdown is None

    service = PaperJournalService()
    service_metrics = service.performance_metrics(
        pnl_ledger=PnLLedger(), portfolio_max_drawdown=10_000.0
    )
    assert service_metrics.max_drawdown == pytest.approx(10_000.0)
    assert service_metrics.portfolio_drawdown_available is True
    assert service_metrics.portfolio_max_drawdown == pytest.approx(10_000.0)

    service_unavailable = service.performance_metrics(pnl_ledger=PnLLedger())
    assert service_unavailable.portfolio_drawdown_available is False
    assert service_unavailable.portfolio_max_drawdown is None
    assert service_unavailable.max_drawdown is None

    service_zero = service.performance_metrics(
        pnl_ledger=PnLLedger(), portfolio_max_drawdown=0.0
    )
    assert service_zero.portfolio_drawdown_available is True
    assert service_zero.portfolio_max_drawdown == pytest.approx(0.0)
    assert service_zero.max_drawdown == pytest.approx(0.0)


@contextmanager
def _fail_append(target_name: str, occurrence: int = 1):
    """Inject one OSError on the Nth append open of a store JSONL file."""
    orig_open = Path.open
    counts = {"n": 0}

    def mock_open(self: Path, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if "a" in str(mode) and Path(self).name == target_name:
            counts["n"] += 1
            if counts["n"] == occurrence:
                raise OSError(f"simulated append failure on {target_name}")
        return orig_open(self, *args, **kwargs)

    with patch.object(Path, "open", mock_open):
        yield


def _dir_fingerprints(directory: Path) -> dict[str, tuple[int, str]]:
    return {
        path.name: (
            path.stat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for path in directory.iterdir()
        if path.is_file()
    }


def _seed_open_position(store: FilePaperTradingStore) -> None:
    mgr = _new_manager()
    pos, pnl, _ = _open_100k(mgr)
    store.record_position(pos)
    store.record_pnl(pnl)


@pytest.mark.unit
def test_dashboard_loader_does_not_write_high_water_state(tmp_path: Path) -> None:
    """The read-only dashboard loader must never create or change any storage file."""
    from dashboard import load_paper_journal_data

    store = _store_for(tmp_path)
    # Cash-only state: compute_portfolio_state would persist a state file by default.
    store.record_pnl(_legacy_pnl_row())
    state_path = store.high_water_state_path
    assert not state_path.exists()

    before_load = _dir_fingerprints(tmp_path / "crypto")
    data = load_paper_journal_data(tmp_path / "crypto")
    assert data["exists"] is True
    assert not state_path.exists()
    assert _dir_fingerprints(tmp_path / "crypto") == before_load

    # Explicit read-only flag also never writes state.
    store.compute_portfolio_state(CFG, persist_high_water=False)
    assert not state_path.exists()

    # The default persistent path still writes when explicitly requested.
    store.compute_portfolio_state(CFG)
    assert state_path.exists()

    before_load = _dir_fingerprints(tmp_path / "crypto")
    state_hash_before = hashlib.sha256(state_path.read_bytes()).hexdigest()
    state_mtime_before = state_path.stat().st_mtime_ns
    load_paper_journal_data(tmp_path / "crypto")
    assert _dir_fingerprints(tmp_path / "crypto") == before_load
    assert hashlib.sha256(state_path.read_bytes()).hexdigest() == state_hash_before
    assert state_path.stat().st_mtime_ns == state_mtime_before


@pytest.mark.unit
def test_rollback_open_discards_deferred_high_water(tmp_path: Path) -> None:
    """A failed open leaves no uncommitted high-water history in durable state."""
    cfg = FillConfig(
        initial_cash=200_000.0,
        commission_bps=0.0,
        slippage_bps=0.0,
        spread_bps=0.0,
        price_freshness_crypto_seconds=300.0,
    )
    # Seed a committed open position.
    seed_mgr = PaperPortfolioManager(
        config=cfg, market_id="crypto:binance", quote_currency="USDT"
    )
    seed_pos, seed_pnl, _ = seed_mgr.apply_open(
        position_id="pos-btc",
        trade_id="tr-btc",
        fill_id="fill-btc",
        symbol="BTC/USDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100_000.0,
        fill_price=100_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=T0,
        current_price=100_000.0,
    )
    store = _store_for(tmp_path)
    store.record_position(seed_pos)
    store.record_pnl(seed_pnl)

    pl, nl = PositionLedger(), PnLLedger()
    for p in store.list_positions():
        pl.append(p)
    for p in store.list_pnl_entries():
        nl.append(p)
    mgr = PaperPortfolioManager(
        config=cfg,
        position_ledger=pl,
        pnl_ledger=nl,
        market_id="crypto:binance",
        quote_currency="USDT",
        state_store=store,
    )
    mgr.restore_high_water_from_store(store)
    t_high = T0 + timedelta(minutes=1)
    mgr.set_market_price("BTC/USDT", 110_000.0, timestamp=t_high)
    mgr.snapshot(t_high, strict=True)
    assert store.get_high_water_state()["peak_equity"] == pytest.approx(210_000.0)

    old_cash = mgr.cash
    old_peak = mgr._peak_equity
    old_max_dd = mgr._max_drawdown
    t_new = T0 + timedelta(minutes=2)
    pos, pnl, state = mgr.apply_open(
        position_id="pos-eth",
        trade_id="tr-eth",
        fill_id="fill-eth",
        symbol="ETH/USDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=10.0,
        entry_price=2_000.0,
        fill_price=2_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=t_new,
        current_price=3_500.0,
    )
    assert state.peak_equity == pytest.approx(225_000.0)
    # Uncommitted observation is not durable yet.
    assert store.get_high_water_state()["peak_equity"] == pytest.approx(210_000.0)
    assert "fill-eth" in store._pending_high_water

    mgr.rollback_open(
        pos,
        pnl,
        old_cash=old_cash,
        old_peak=old_peak,
        old_max_drawdown=old_max_dd,
        had_price=False,
        old_price=None,
        had_meta=False,
        old_meta=None,
    )
    assert mgr._peak_equity == pytest.approx(210_000.0)
    assert "fill-eth" not in store._pending_high_water
    assert store.get_high_water_state()["peak_equity"] == pytest.approx(210_000.0)
    fresh = _store_for(tmp_path)
    assert fresh.get_high_water_state()["peak_equity"] == pytest.approx(210_000.0)
    assert mgr.open_positions_for_symbol("ETH/USDT") == ()


@pytest.mark.unit
def test_rollback_close_discards_deferred_high_water_and_restart(tmp_path: Path) -> None:
    """A failed close leaves no uncommitted history and restart keeps the old peak."""
    seed = _store_for(tmp_path)
    _seed_open_position(seed)
    store = _store_for(tmp_path)
    pl, nl = PositionLedger(), PnLLedger()
    for p in store.list_positions():
        pl.append(p)
    for p in store.list_pnl_entries():
        nl.append(p)
    mgr = PaperPortfolioManager(
        config=CFG,
        position_ledger=pl,
        pnl_ledger=nl,
        market_id="crypto:binance",
        quote_currency="USDT",
        state_store=store,
    )
    mgr.restore_high_water_from_store(store)
    pos = mgr.open_positions()[0]
    t_high = T0 + timedelta(minutes=1)
    mgr.snapshot(t_high, current_prices={"BTC/USDT": (105_000.0, t_high)}, strict=True)
    assert store.get_high_water_state()["peak_equity"] == pytest.approx(105_000.0)

    old_cash = mgr.cash
    old_peak = mgr._peak_equity
    old_max_dd = mgr._max_drawdown
    t_close = T0 + timedelta(minutes=2)
    closed, close_pnl, state = mgr.apply_close(
        pos,
        trade_id="tr-close",
        fill_id="fill-close",
        fill_price=110_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=t_close,
    )
    assert state.peak_equity == pytest.approx(110_000.0)
    # Uncommitted close did not change durable state.
    assert store.get_high_water_state()["peak_equity"] == pytest.approx(105_000.0)
    assert "fill-close" in store._pending_high_water

    mgr.rollback_close(
        closed,
        close_pnl,
        old_cash=old_cash,
        old_peak=old_peak,
        old_max_drawdown=old_max_dd,
    )
    assert mgr._peak_equity == pytest.approx(105_000.0)
    assert "fill-close" not in store._pending_high_water
    assert store.get_high_water_state()["peak_equity"] == pytest.approx(105_000.0)
    fresh = _store_for(tmp_path)
    assert fresh.get_high_water_state()["peak_equity"] == pytest.approx(105_000.0)
    restarted = _reload_manager(mgr, fresh)
    assert restarted._peak_equity == pytest.approx(105_000.0)
    # The rolled-back position/PnL state is intact (position is open again).
    assert len(mgr.open_positions()) == 1
    assert mgr.closed_positions() == ()


@pytest.mark.unit
def test_failed_commit_removes_new_high_water_state_file(tmp_path: Path) -> None:
    """End-to-end store write failure must roll back the high-water state file."""
    store = _store_for(tmp_path)
    settings = get_settings()
    fill_cfg = FillConfig(initial_cash=100_000.0, commission_bps=0.0, slippage_bps=0.0)
    orch = PaperTradingOrchestrator(
        registry=PaperSessionRegistry(),
        settings=settings,
        fill_executor=SimulatedFillExecutor(config=fill_cfg),
    )
    manager = orch.fill_executor.portfolio_manager
    row = {
        "symbol": "BTCUSDT",
        "market": "crypto:binance",
        "signal": "buy",
        "price": 50_000.0,
        "confidence": 0.9,
        "timestamp": utc_now(),
    }
    before_cash = manager.cash

    with _fail_append("positions.jsonl"):
        results = auto_paper_trade_scanner_results(
            [row],
            default_market_id="crypto:binance",
            store=store,
            orchestrator=orch,
            enabled=True,
        )
    assert results == ()
    assert manager.cash == pytest.approx(before_cash)
    assert manager.open_positions() == ()
    assert store._pending_high_water == {}
    assert not store.high_water_state_path.exists()
    assert _store_for(tmp_path).get_high_water_state() is None
    # Restart after the rolled-back failure remains clean.
    restarted = _store_for(tmp_path)
    assert restarted.list_positions() == ()
    assert restarted.list_pnl_entries() == ()
    assert restarted.get_high_water_state() is None


@pytest.mark.unit
def test_successful_commit_flushes_high_water_state(tmp_path: Path) -> None:
    """A committed transaction persists its high-water observation."""
    store = _store_for(tmp_path)
    orch = PaperTradingOrchestrator(
        registry=PaperSessionRegistry(),
        settings=get_settings(),
        fill_executor=SimulatedFillExecutor(
            config=FillConfig(initial_cash=100_000.0, commission_bps=0.0, slippage_bps=0.0)
        ),
    )
    manager = orch.fill_executor.portfolio_manager
    buy = {
        "symbol": "BTCUSDT",
        "market": "crypto:binance",
        "signal": "buy",
        "price": 50_000.0,
        "confidence": 0.9,
        "timestamp": utc_now(),
    }
    results = auto_paper_trade_scanner_results(
        [buy],
        default_market_id="crypto:binance",
        store=store,
        orchestrator=orch,
        enabled=True,
    )
    assert len(results) == 1
    assert store.high_water_state_path.exists()
    assert store._pending_high_water == {}
    persisted = store.get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(manager._peak_equity)
    assert persisted["max_drawdown"] == pytest.approx(manager._max_drawdown)

    sell = dict(buy, signal="sell", price=51_000.0, timestamp=utc_now())
    closed = auto_paper_trade_scanner_results(
        [sell],
        default_market_id="crypto:binance",
        store=store,
        orchestrator=orch,
        enabled=True,
    )
    assert len(closed) == 1
    assert store._pending_high_water == {}
    persisted_closed = store.get_high_water_state()
    assert persisted_closed is not None
    assert persisted_closed["peak_equity"] == pytest.approx(manager._peak_equity)
    assert persisted_closed["max_drawdown"] == pytest.approx(manager._max_drawdown)


@pytest.mark.unit
def test_commit_marker_failure_keeps_committed_high_water(tmp_path: Path) -> None:
    """A committed transaction whose marker write fails still flushes high-water."""
    store = _store_for(tmp_path)
    orch = PaperTradingOrchestrator(
        registry=PaperSessionRegistry(),
        settings=get_settings(),
        fill_executor=SimulatedFillExecutor(
            config=FillConfig(initial_cash=100_000.0, commission_bps=0.0, slippage_bps=0.0)
        ),
    )
    manager = orch.fill_executor.portfolio_manager
    row = {
        "symbol": "BTCUSDT",
        "market": "crypto:binance",
        "signal": "buy",
        "price": 50_000.0,
        "confidence": 0.9,
        "timestamp": utc_now(),
    }
    # Second append to transactions.jsonl is the commit marker.
    with _fail_append("transactions.jsonl", occurrence=2):
        results = auto_paper_trade_scanner_results(
            [row],
            default_market_id="crypto:binance",
            store=store,
            orchestrator=orch,
            enabled=True,
        )
    assert len(results) == 1
    assert store._pending_high_water == {}
    persisted = store.get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(manager._peak_equity)


@pytest.mark.unit
def test_transaction_start_failure_does_not_persist_high_water(tmp_path: Path) -> None:
    """A transaction that fails before any durable write leaves no high-water state."""
    store = _store_for(tmp_path)
    orch = PaperTradingOrchestrator(
        registry=PaperSessionRegistry(),
        settings=get_settings(),
        fill_executor=SimulatedFillExecutor(
            config=FillConfig(initial_cash=100_000.0, commission_bps=0.0, slippage_bps=0.0)
        ),
    )
    row = {
        "symbol": "BTCUSDT",
        "market": "crypto:binance",
        "signal": "buy",
        "price": 50_000.0,
        "confidence": 0.9,
        "timestamp": utc_now(),
    }
    with _fail_append("transactions.jsonl", occurrence=1):
        results = auto_paper_trade_scanner_results(
            [row],
            default_market_id="crypto:binance",
            store=store,
            orchestrator=orch,
            enabled=True,
        )
    assert results == ()
    assert store._pending_high_water == {}
    assert not store.high_water_state_path.exists()
    assert _store_for(tmp_path).get_high_water_state() is None


@pytest.mark.unit
def test_stale_store_instance_cannot_lower_persisted_peak(tmp_path: Path) -> None:
    """A stale instance must merge with persisted state before writing."""
    seed = _store_for(tmp_path)
    _seed_open_position(seed)
    store_a = _store_for(tmp_path)
    store_b = _store_for(tmp_path)  # loaded before any high-water write

    t_high = T0 + timedelta(minutes=1)
    state_a = store_a.compute_portfolio_state(
        CFG, current_prices={"BTC/USDT": (110_000.0, t_high)}, strict=True, as_of=t_high
    )
    assert state_a.peak_equity == pytest.approx(110_000.0)

    t_fall = T0 + timedelta(minutes=2)
    state_b = store_b.compute_portfolio_state(
        CFG, current_prices={"BTC/USDT": (102_000.0, t_fall)}, strict=True, as_of=t_fall
    )
    assert state_b.peak_equity == pytest.approx(110_000.0)
    assert state_b.current_drawdown == pytest.approx(8_000.0)
    assert state_b.max_drawdown == pytest.approx(8_000.0)

    persisted = _store_for(tmp_path).get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(110_000.0)
    assert persisted["max_drawdown"] == pytest.approx(8_000.0)


@pytest.mark.unit
def test_concurrent_compute_portfolio_state_keeps_highest_peak(tmp_path: Path) -> None:
    """Concurrent store instances never lower the persisted peak equity."""
    seed = _store_for(tmp_path)
    _seed_open_position(seed)
    store_hi = _store_for(tmp_path)
    store_lo = _store_for(tmp_path)
    t_obs = T0 + timedelta(minutes=1)
    barrier = Barrier(2)

    def run(store: FilePaperTradingStore, price: float) -> None:
        for _ in range(8):
            barrier.wait(timeout=15)
            state = store.compute_portfolio_state(
                CFG,
                current_prices={"BTC/USDT": (price, t_obs)},
                strict=True,
                as_of=t_obs,
            )
            assert state.peak_equity >= price
            assert state.max_drawdown >= 0.0
            barrier.wait(timeout=15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(run, store_hi, 115_000.0),
            pool.submit(run, store_lo, 103_000.0),
        ]
        for future in futures:
            future.result()

    persisted = _store_for(tmp_path).get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(115_000.0)
    assert persisted["max_drawdown"] == pytest.approx(12_000.0)


@pytest.mark.unit
def test_incomplete_valuation_contract_and_serialization(tmp_path: Path) -> None:
    """Incomplete valuations cannot masquerade as zero drawdown."""
    store = _store_for(tmp_path)
    mgr = _new_manager(store)
    pos, pnl, _ = _open_100k(mgr)
    store.record_position(pos)
    store.record_pnl(pnl)

    t_high = T0 + timedelta(minutes=1)
    t_fall = T0 + timedelta(minutes=2)
    mgr.snapshot(t_high, current_prices={"BTC/USDT": (105_000.0, t_high)}, strict=True)
    mgr.snapshot(t_fall, current_prices={"BTC/USDT": (95_000.0, t_fall)}, strict=True)

    t_missing = T0 + timedelta(minutes=20)
    snap = mgr.snapshot(t_missing, current_prices={}, strict=False)
    assert snap.valuation_status == "incomplete"
    assert snap.unpriced_reasons == {"BTC/USDT": "missing_price"}
    assert snap.unpriced_symbols == ("BTC/USDT",)
    assert snap.current_drawdown is None
    assert snap.max_drawdown == pytest.approx(10_000.0)
    assert snap.peak_equity == pytest.approx(105_000.0)
    dumped = snap.model_dump()
    assert dumped["current_drawdown"] is None
    assert dumped["valuation_status"] == "incomplete"
    assert dumped["max_drawdown"] == pytest.approx(10_000.0)
    assert '"current_drawdown":null' in snap.model_dump_json()

    state = store.compute_portfolio_state(
        CFG, current_prices={}, strict=False, as_of=t_missing
    )
    assert state.valuation_status == "incomplete"
    assert state.current_drawdown is None
    assert state.max_drawdown == pytest.approx(10_000.0)
    assert state.unpriced_reasons == {"BTC/USDT": "missing_price"}


@pytest.mark.unit
def test_journal_report_distinguishes_unavailable_from_zero_drawdown(tmp_path: Path) -> None:
    """Journal reports separate unavailable accounting data from complete zero drawdown."""
    from dashboard import load_paper_journal_data

    # Unavailable: no PnL rows and no high-water state.
    empty_dir = tmp_path / "empty"
    FilePaperTradingStore(
        base_dir=empty_dir, market_id="crypto:binance", quote_currency="USDT"
    )
    empty_data = load_paper_journal_data(empty_dir)
    empty_metrics = empty_data["performance_metrics"]
    assert empty_metrics.portfolio_drawdown_available is False
    assert empty_metrics.portfolio_max_drawdown is None
    assert empty_metrics.max_drawdown is None

    # Complete zero: durable high-water state exists with zero drawdown.
    zero_dir = tmp_path / "zero"
    zero_store = FilePaperTradingStore(
        base_dir=zero_dir, market_id="crypto:binance", quote_currency="USDT"
    )
    zero_store.record_valuation_observation(100_000.0, T0, config=CFG)
    zero_data = load_paper_journal_data(zero_dir)
    zero_metrics = zero_data["performance_metrics"]
    assert zero_metrics.portfolio_drawdown_available is True
    assert zero_metrics.portfolio_max_drawdown == pytest.approx(0.0)
    assert zero_metrics.max_drawdown == pytest.approx(0.0)


@pytest.mark.unit
def test_dashboard_journal_report_uses_scoped_canonical_drawdown(tmp_path: Path) -> None:
    """Dashboard reporting uses the matching market/quote scope high-water state."""
    from dashboard import load_paper_journal_data

    shared = tmp_path / "shared"
    crypto = FilePaperTradingStore(
        base_dir=shared, market_id="crypto:binance", quote_currency="USDT"
    )
    mgr = _new_manager()
    pos, pnl, _ = _open_100k(mgr)
    crypto.record_position(pos)
    crypto.record_pnl(pnl)
    crypto.record_valuation_observation(105_000.0, T0, config=CFG)
    crypto.record_valuation_observation(95_000.0, T0 + timedelta(minutes=1), config=CFG)

    psx = FilePaperTradingStore(
        base_dir=shared, market_id="psx", quote_currency="PKR"
    )
    psx.record_valuation_observation(
        900_000.0, T0, config=FillConfig(initial_cash=100_000.0)
    )

    data = load_paper_journal_data(shared)
    metrics = data["performance_metrics"]
    assert data["drawdown_scope"] == "crypto:binance|USDT"
    assert metrics.portfolio_drawdown_available is True
    assert metrics.portfolio_max_drawdown == pytest.approx(10_000.0)
    assert metrics.max_drawdown == pytest.approx(10_000.0)

    # Metrics also distinguish the PSX scope when only PSX records are present.
    psx_only = tmp_path / "psx_only"
    psx_store = FilePaperTradingStore(
        base_dir=psx_only, market_id="psx", quote_currency="PKR"
    )
    psx_store.record_valuation_observation(
        60_000.0, T0, config=FillConfig(initial_cash=50_000.0)
    )
    psx_store.record_valuation_observation(
        50_000.0,
        T0 + timedelta(minutes=1),
        config=FillConfig(initial_cash=50_000.0),
    )
    psx_data = load_paper_journal_data(psx_only)
    psx_metrics = psx_data["performance_metrics"]
    assert psx_metrics.portfolio_drawdown_available is True
    assert psx_metrics.portfolio_max_drawdown == pytest.approx(10_000.0)


@pytest.mark.unit
def test_cross_process_observations_keep_monotonic_high_water(tmp_path: Path) -> None:
    """Peak-not-yet-observed race: drawdown uses only previously observed equity."""
    base = tmp_path / "proc"
    store = FilePaperTradingStore(
        base_dir=base, market_id="crypto:binance", quote_currency="USDT"
    )
    assert store.get_high_water_state() is None
    go_file = tmp_path / "go"
    worker = (
        "import sys, time\n"
        "from datetime import datetime, timezone\n"
        "from pathlib import Path\n"
        "from paper_trading import FilePaperTradingStore, FillConfig\n"
        "base, equity, ready, go = sys.argv[1:5]\n"
        "store = FilePaperTradingStore(base_dir=base, market_id='crypto:binance', quote_currency='USDT')\n"
        "Path(ready).write_text('ready')\n"
        "deadline = time.monotonic() + 20\n"
        "while not Path(go).exists():\n"
        "    if time.monotonic() > deadline:\n"
        "        raise SystemExit('go file timeout')\n"
        "    time.sleep(0.01)\n"
        "peak, dd = store.record_valuation_observation(\n"
        "    float(equity),\n"
        "    datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc),\n"
        "    config=FillConfig(initial_cash=100_000.0),\n"
        ")\n"
        "assert peak >= float(equity), (peak, equity)\n"
        "assert dd >= 0.0\n"
    )
    root = Path(__file__).resolve().parents[2]
    specs = [("hi", 130_000.0), ("lo", 90_000.0)]
    procs = []
    for name, equity in specs:
        ready = tmp_path / f"ready-{name}"
        log_path = tmp_path / f"worker-{name}.log"
        # Write worker output to files, not pipes. A full stderr pipe can block
        # the child on import warnings before it creates the ready file.
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    worker,
                    str(base),
                    str(equity),
                    str(ready),
                    str(go_file),
                ],
                cwd=str(root),
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
            )
        procs.append((proc, ready, log_path))
    for _ in range(600):
        if all(ready.exists() for _, ready, _ in procs):
            break
        if any(proc.poll() is not None for proc, _, _ in procs):
            break
        import time

        time.sleep(0.05)
    logs = {log_path: log_path.read_text(encoding="utf-8") for _, _, log_path in procs}
    assert all(ready.exists() for _, ready, _ in procs), logs
    go_file.write_text("go")
    for proc, _, log_path in procs:
        proc.communicate(timeout=30)
        assert proc.returncode == 0, (proc.returncode, log_path.read_text(encoding="utf-8"))

    persisted = FilePaperTradingStore(
        base_dir=base, market_id="crypto:binance", quote_currency="USDT"
    ).get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(130_000.0)
    # The 130k peak was not established before the processes started. The low
    # observation can land first (10k below the 100k base) or after the 130k
    # peak (40k); either way the persisted state is monotonic and non-negative.
    assert persisted["max_drawdown"] >= 10_000.0
    assert persisted["max_drawdown"] <= 40_000.0


@pytest.mark.unit
@pytest.mark.parametrize(
    ("first_equity", "second_equity"),
    [(120_000.0, 90_000.0), (90_000.0, 120_000.0)],
    ids=["120k-then-90k", "90k-then-120k"],
)
def test_established_peak_max_drawdown_is_order_independent(
    tmp_path: Path, first_equity: float, second_equity: float
) -> None:
    """Established 130k peak: 120k and 90k give 40k drawdown in either order."""
    cfg = FillConfig(initial_cash=100_000.0)
    scope_dir = "established"

    # 1. Persist the authoritative 130,000 peak before any worker store starts.
    seed = _store_for(tmp_path, scope_dir)
    peak, max_dd = seed.record_valuation_observation(130_000.0, T0, config=cfg)
    assert peak == pytest.approx(130_000.0)
    assert max_dd == pytest.approx(0.0)
    assert seed.get_high_water_state()["peak_equity"] == pytest.approx(130_000.0)

    # 2. Two independent store instances on the same market scope.
    store_a = _store_for(tmp_path, scope_dir)
    store_b = _store_for(tmp_path, scope_dir)
    assert store_a is not store_b

    # 3. Observe 120k and 90k in one fixed order (no scheduler timing).
    t_first = T0 + timedelta(minutes=1)
    t_second = T0 + timedelta(minutes=2)
    peak_a, dd_a = store_a.record_valuation_observation(
        first_equity, t_first, config=cfg
    )
    peak_b, dd_b = store_b.record_valuation_observation(
        second_equity, t_second, config=cfg
    )
    assert peak_a == pytest.approx(130_000.0)
    assert peak_b == pytest.approx(130_000.0)
    assert dd_a >= 0.0
    assert dd_b == pytest.approx(40_000.0)

    # 4-5. Final persisted peak and maximum drawdown are exact.
    persisted = _store_for(tmp_path, scope_dir).get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(130_000.0)
    assert persisted["max_drawdown"] == pytest.approx(40_000.0)

    # 6. A fresh restart reads the same values again.
    restarted = _store_for(tmp_path, scope_dir).get_high_water_state()
    assert restarted is not None
    assert restarted["peak_equity"] == pytest.approx(130_000.0)
    assert restarted["max_drawdown"] == pytest.approx(40_000.0)


@pytest.mark.unit
def test_unobserved_peak_drawdown_uses_only_previously_observed_equity(
    tmp_path: Path,
) -> None:
    """Before 130k is observed, a 90k observation draws down only from 100k."""
    cfg = FillConfig(initial_cash=100_000.0)
    store = _store_for(tmp_path, "unobserved")

    # Observed base equity is 100k; the 130k peak has not been observed yet.
    peak, max_dd = store.record_valuation_observation(100_000.0, T0, config=cfg)
    assert peak == pytest.approx(100_000.0)
    assert max_dd == pytest.approx(0.0)

    # 90k arrives first: drawdown is 10k from observed 100k, not 40k from 130k.
    peak, max_dd = store.record_valuation_observation(
        90_000.0, T0 + timedelta(minutes=1), config=cfg
    )
    assert peak == pytest.approx(100_000.0)
    assert max_dd == pytest.approx(10_000.0)

    # A later 130k observation advances the peak but keeps the actual 10k drawdown.
    peak, max_dd = store.record_valuation_observation(
        130_000.0, T0 + timedelta(minutes=2), config=cfg
    )
    assert peak == pytest.approx(130_000.0)
    assert max_dd == pytest.approx(10_000.0)

    persisted = _store_for(tmp_path, "unobserved").get_high_water_state()
    assert persisted is not None
    assert persisted["peak_equity"] == pytest.approx(130_000.0)
    assert persisted["max_drawdown"] == pytest.approx(10_000.0)
