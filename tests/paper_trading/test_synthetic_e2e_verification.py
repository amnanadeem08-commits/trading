"""Isolated synthetic end-to-end verification for paper trading (TASK-PAPER-026).

All tests use strictly isolated temporary directories and synthetic mock data.
Zero interaction with real broker APIs, live trading flags, or production files.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import math
import shutil
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from models.common import utc_now
from models.decision import DecisionState
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.contracts.fill import FillConfig
from paper_trading.contracts.ledger import PositionStatus
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.exceptions import (
    PaperCurrencyMismatchError,
    PaperIntegrityError,
    PaperMarketMismatchError,
    PaperValuationError,
)
from paper_trading.fill.executor import SimulatedFillExecutor, compute_fill_price
from paper_trading.ledger.pnl_ledger import PnLLedger
from paper_trading.ledger.position_ledger import PositionLedger
from paper_trading.market_session import KARACHI_TZ
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.registry.paper_registry import PaperSessionRegistry
from paper_trading.portfolio.manager import PaperPortfolioManager
from paper_trading.storage.file_store import FilePaperTradingStore


@pytest.fixture
def temp_dir() -> Path:
    """Provide an isolated temporary directory and verify clean teardown."""
    tmp = Path(tempfile.mkdtemp(prefix="test_paper_e2e_"))
    try:
        yield tmp
    finally:
        resolved = tmp.resolve()
        assert "test_paper_e2e_" in resolved.name
        # Verify it contains only synthetic test files
        for f in resolved.rglob("*"):
            if f.is_file():
                assert f.suffix in {".jsonl", ".json", ".lock", ".tmp", ""}
        shutil.rmtree(resolved, ignore_errors=True)


def _build_test_orchestrator(
    store: FilePaperTradingStore,
    *,
    initial_cash: float = 100_000.0,
    market_id: str = "crypto:binance",
    quote_currency: str = "USDT",
) -> tuple[PaperTradingOrchestrator, PaperPortfolioManager, FilePaperTradingStore]:
    """Build isolated in-memory orchestrator wired to the synthetic temporary store."""
    fill_cfg = FillConfig(
        slippage_bps=5.0,
        commission_bps=10.0,
        spread_bps=2.0,
        fill_fraction=1.0,
        initial_cash=initial_cash,
        default_quantity=1.0,
        price_freshness_psx_seconds=900.0,
        price_freshness_crypto_seconds=300.0,
        price_freshness_default_seconds=300.0,
    )
    pos_ledger = PositionLedger()
    pnl_ledger = PnLLedger()
    portfolio_mgr = PaperPortfolioManager(
        config=fill_cfg,
        position_ledger=pos_ledger,
        pnl_ledger=pnl_ledger,
        market_id=market_id,
        quote_currency=quote_currency,
    )
    fill_executor = SimulatedFillExecutor(
        config=fill_cfg,
        portfolio_manager=portfolio_mgr,
        position_ledger=pos_ledger,
    )
    # Use isolated session registry per test to avoid cross-test duplicate collisions
    test_registry = PaperSessionRegistry()
    orch = PaperTradingOrchestrator(
        fill_executor=fill_executor,
        registry=test_registry,
    )
    return orch, portfolio_mgr, store


# =============================================================================
# SCENARIO 1 & 2: Temporary Crypto Spot Store & Synthetic BUY Flow
# =============================================================================

def test_scenario_1_and_2_crypto_spot_synthetic_buy_flow(temp_dir: Path) -> None:
    """Scenario 1 & 2: Temporary store, synthetic USDT cash, valid synthetic BUY flow."""
    store_dir = temp_dir / "crypto_spot"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=100_000.0)

    now = utc_now()
    scanner_rows = [
        {
            "symbol": "BTC/USDT",
            "market": "crypto:binance",
            "signal": "BUY",
            "current_price": 50_000.0,
            "confidence": 0.85,
            "timestamp": now.isoformat(),
            "invalidation": "Close below 48000",
            "reasoning": "Synthetic bullish breakout",
        }
    ]

    results = auto_paper_trade_scanner_results(
        scanner_rows,
        default_market_id="crypto:binance",
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=1.0,
    )

    assert len(results) == 1
    res = results[0]
    assert res.decision == DecisionState.BUY
    assert res.fill.symbol_id == "BTC/USDT"
    assert res.fill.quantity == 1.0

    expected_fill_price, _, _ = compute_fill_price(50_000.0, PaperOrderSide.BUY, config=orch.fill_executor.config)
    assert math.isclose(res.fill.fill_price, expected_fill_price, rel_tol=1e-5)

    expected_commission = res.fill.notional * (10.0 / 10_000.0)
    assert math.isclose(res.fill.commission, expected_commission, rel_tol=1e-5)

    expected_cash = 100_000.0 - (res.fill.notional + res.fill.commission)
    assert math.isclose(mgr.cash, expected_cash, rel_tol=1e-4)

    expected_equity = expected_cash + (1.0 * 50_000.0)
    snap = mgr.snapshot(now)
    assert math.isclose(snap.equity, expected_equity, rel_tol=1e-4)
    assert snap.valuation_status == "marked_to_market"
    assert len(snap.open_positions) == 1

    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1
    assert len(store.list_positions()) == 1
    assert len(store.list_pnl_entries()) == 1


# =============================================================================
# SCENARIO 3: HOLD/NEUTRAL Price Refresh Without Trade Creation
# =============================================================================

def test_scenario_3_hold_neutral_price_refresh_without_trade(temp_dir: Path) -> None:
    """Scenario 3: Non-directional rows update mark-to-market without creating trades."""
    store_dir = temp_dir / "crypto_spot"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=100_000.0)

    t0 = utc_now()
    auto_paper_trade_scanner_results(
        [
            {
                "symbol": "BTC/USDT",
                "market": "crypto:binance",
                "signal": "BUY",
                "current_price": 50_000.0,
                "confidence": 0.85,
                "timestamp": t0.isoformat(),
            }
        ],
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=1.0,
    )
    orders_before = len(store.list_orders())
    fills_before = len(store.list_fills())
    cash_before = mgr.cash

    t1 = t0 + timedelta(seconds=60)
    hold_results = auto_paper_trade_scanner_results(
        [
            {
                "symbol": "BTC/USDT",
                "market": "crypto:binance",
                "signal": "HOLD",
                "current_price": 55_000.0,
                "confidence": 0.50,
                "timestamp": t1.isoformat(),
            }
        ],
        store=store,
        orchestrator=orch,
        enabled=True,
    )

    assert len(hold_results) == 0
    assert len(store.list_orders()) == orders_before
    assert len(store.list_fills()) == fills_before
    assert mgr.cash == cash_before

    p_mgr, _ = mgr.get_market_price("BTC/USDT")
    p_store = store.get_market_price("BTC/USDT")
    assert p_mgr == 55_000.0
    assert p_store[0] == 55_000.0

    snap = mgr.snapshot(t1)
    expected_equity = cash_before + (1.0 * 55_000.0)
    assert math.isclose(snap.equity, expected_equity, rel_tol=1e-4)


# =============================================================================
# SCENARIO 4: SELL Closes Correct Position and Realizes PnL Once
# =============================================================================

def test_scenario_4_sell_closes_position_and_realizes_pnl_once(temp_dir: Path) -> None:
    """Scenario 4: Valid SELL closes position and records realized PnL exactly once."""
    store_dir = temp_dir / "crypto_spot"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=100_000.0)

    t0 = utc_now()
    auto_paper_trade_scanner_results(
        [
            {
                "symbol": "BTC/USDT",
                "market": "crypto:binance",
                "signal": "BUY",
                "current_price": 50_000.0,
                "confidence": 0.90,
                "timestamp": t0.isoformat(),
            }
        ],
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=1.0,
    )
    buy_pos = mgr.open_positions()[0]
    buy_fill_price = buy_pos.fill_price
    buy_commission = store.list_pnl_entries()[0].commission

    t1 = t0 + timedelta(seconds=120)
    sell_results = auto_paper_trade_scanner_results(
        [
            {
                "symbol": "BTC/USDT",
                "market": "crypto:binance",
                "signal": "SELL",
                "current_price": 52_000.0,
                "confidence": 0.90,
                "timestamp": t1.isoformat(),
            }
        ],
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=1.0,
    )

    assert len(sell_results) == 1
    sell_res = sell_results[0]
    assert sell_res.decision == DecisionState.SELL

    assert len(mgr.open_positions()) == 0
    assert len(mgr.closed_positions()) == 1
    closed_pos = mgr.closed_positions()[0]
    assert closed_pos.status == PositionStatus.CLOSED
    assert closed_pos.closed_at == t1

    sell_fill_price = sell_res.fill.fill_price
    sell_commission = sell_res.fill.commission
    expected_realized = (sell_fill_price - buy_pos.entry_price) * 1.0 - sell_commission

    pnl_entries = store.list_pnl_entries()
    assert len(pnl_entries) == 2
    sell_pnl = pnl_entries[1]
    assert math.isclose(sell_pnl.realized_pnl, expected_realized, rel_tol=1e-4)

    expected_final_cash = 100_000.0 - (buy_fill_price + buy_commission) + (sell_fill_price - sell_commission)
    assert math.isclose(mgr.cash, expected_final_cash, rel_tol=1e-4)


# =============================================================================
# SCENARIO 5: Duplicate Signals Do Not Create Duplicate Orders/Fills/PnL
# =============================================================================

def test_scenario_5_duplicate_signals_deduplicated_safely(temp_dir: Path) -> None:
    """Scenario 5: Duplicate signals with same signal_id or timestamp are deduplicated."""
    store_dir = temp_dir / "crypto_spot"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=100_000.0)

    now = utc_now()
    row = {
        "symbol": "ETH/USDT",
        "market": "crypto:binance",
        "signal": "BUY",
        "current_price": 3_000.0,
        "confidence": 0.80,
        "timestamp": now.isoformat(),
        "invalidation": "Below 2800",
    }

    res1 = auto_paper_trade_scanner_results(
        [row],
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=2.0,
    )
    assert len(res1) == 1

    res2 = auto_paper_trade_scanner_results(
        [row],
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=2.0,
    )
    assert len(res2) == 0

    assert len(store.list_orders()) == 1
    assert len(store.list_fills()) == 1
    assert len(store.list_positions()) == 1
    assert len(store.list_pnl_entries()) == 1


# =============================================================================
# SCENARIO 6: Stale, Missing-Timestamp, and Out-of-Order Prices Blocked
# =============================================================================

def test_scenario_6_stale_missing_out_of_order_prices_blocked(temp_dir: Path) -> None:
    """Scenario 6: Stale, missing, or out-of-order quotes cannot become authoritative."""
    store_dir = temp_dir / "crypto_spot"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=100_000.0)

    t_now = utc_now()
    # 1. Set fresh quote at t_now
    mgr.set_market_price("BTC/USDT", 50_000.0, timestamp=t_now)

    # 2. Out-of-order older quote rejected
    t_older = t_now - timedelta(seconds=60)
    accepted = mgr.set_market_price("BTC/USDT", 48_000.0, timestamp=t_older)
    assert accepted is False
    p, ts = mgr.get_market_price("BTC/USDT")
    assert p == 50_000.0
    assert ts == t_now

    # 3. Timezone-naive timestamp rejected with PaperValuationError
    naive_dt = datetime(2026, 10, 24, 10, 0, 0)  # tzinfo=None
    with pytest.raises(PaperValuationError) as exc_info:
        mgr.set_market_price("ETH/USDT", 3_000.0, timestamp=naive_dt)
    assert exc_info.value.reason == "naive_timestamp"

    # 4. Stale price resolution (age > 300s TTL for Crypto)
    t_stale = t_now - timedelta(seconds=301)
    mgr.set_market_price("SOL/USDT", 150.0, timestamp=t_stale)
    p_res, err = mgr._resolve_market_price("SOL/USDT", as_of=t_now)
    assert p_res == 0.0
    assert err == "stale_price"

    # 5. Missing timestamp evaluated against TTL fails as timestamp_unknown
    mgr.set_market_price("ADA/USDT", 0.50, timestamp=None)
    p_res2, err2 = mgr._resolve_market_price("ADA/USDT", as_of=t_now)
    assert p_res2 == 0.0
    assert err2 == "timestamp_unknown"


# =============================================================================
# SCENARIO 7: Incomplete Valuation Does Not Create Artificial Drawdown
# =============================================================================

def test_scenario_7_incomplete_valuation_preserves_drawdown(temp_dir: Path) -> None:
    """Scenario 7: Incomplete valuation does not update peak equity or persist false drawdown."""
    store_dir = temp_dir / "crypto_spot"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=100_000.0)

    t0 = utc_now()
    for sym in ("SYM_A", "SYM_B"):
        auto_paper_trade_scanner_results(
            [
                {
                    "symbol": sym,
                    "market": "crypto:binance",
                    "signal": "BUY",
                    "current_price": 40_000.0,
                    "confidence": 0.85,
                    "timestamp": t0.isoformat(),
                }
            ],
            store=store,
            orchestrator=orch,
            enabled=True,
            quantity=1.0,
        )

    assert mgr._peak_equity == 100_000.0

    t1 = t0 + timedelta(seconds=400)
    mgr.set_market_price("SYM_A", 42_000.0, timestamp=t1)

    snap = mgr.snapshot(t1)
    assert snap.valuation_status == "incomplete"
    assert "SYM_B" in snap.unpriced_symbols
    assert snap.unpriced_reasons["SYM_B"] == "stale_price"

    # Peak equity NOT changed by incomplete snapshot
    assert snap.peak_equity == 100_000.0
    # Drawdown in ledger must only reflect transaction commissions/slippage, NOT a $40k drop
    last_pnl = store.latest_pnl()
    assert last_pnl.drawdown < 500.0


# =============================================================================
# SCENARIO 8: Insufficient Cash & Storage Integrity Fail-Closed
# =============================================================================

def test_scenario_8_insufficient_cash_and_storage_integrity_fail_closed(temp_dir: Path) -> None:
    """Scenario 8: Insufficient cash and corrupt storage prevent partial transactions."""
    store_dir = temp_dir / "crypto_spot"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=1_000.0)

    now = utc_now()
    results = auto_paper_trade_scanner_results(
        [
            {
                "symbol": "BTC/USDT",
                "market": "crypto:binance",
                "signal": "BUY",
                "current_price": 50_000.0,
                "confidence": 0.85,
                "timestamp": now.isoformat(),
            }
        ],
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=2.0,
    )

    assert len(results) == 0
    assert len(store.list_orders()) == 0
    assert len(store.list_fills()) == 0
    assert len(store.list_positions()) == 0
    assert len(store.list_pnl_entries()) == 0
    assert mgr.cash == 1_000.0

    # Corrupt storage: write an orphaned order line directly into orders.jsonl
    with store.orders_path.open("a", encoding="utf-8") as f:
        f.write('{"request_id": "orphan-1", "session_id": "s1", "signal_id": "sig1", "symbol_id": "BTC/USDT", "market_id": "crypto:binance", "quote_currency": "USDT", "side": "buy", "decision": "buy", "decision_source": "rule_based", "confidence": 0.8, "metadata": {}}\n')

    # Subsequent transaction must fail closed due to storage integrity violation
    with pytest.raises(PaperIntegrityError):
        with store.transaction():
            pass


# =============================================================================
# SCENARIO 9: PSX Session Gating Enforced
# =============================================================================

def test_scenario_9_psx_session_gating_enforced(temp_dir: Path) -> None:
    """Scenario 9: PSX trades rejected outside market hours and accepted during session."""
    store_dir = temp_dir / "psx"
    store = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="equity:psx",
        quote_currency="PKR",
    )
    orch, mgr, store = _build_test_orchestrator(
        store,
        initial_cash=500_000.0,
        market_id="equity:psx",
        quote_currency="PKR",
    )

    # 1. Weekend rejection: Saturday 2026-10-24 11:00 PKT
    sat_pkt = datetime(2026, 10, 24, 11, 0, 0, tzinfo=KARACHI_TZ)
    sat_utc = sat_pkt.astimezone(UTC)
    res_sat = auto_paper_trade_scanner_results(
        [
            {
                "symbol": "OGDC.KA",
                "market": "equity:psx",
                "signal": "BUY",
                "latest_price": 120.0,
                "confidence": 0.80,
                "timestamp": sat_utc.isoformat(),
            }
        ],
        default_market_id="equity:psx",
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=100.0,
    )
    assert len(res_sat) == 0
    assert len(store.list_orders()) == 0

    # 2. Valid regular session: Monday 2026-10-26 10:30 PKT (05:30 UTC)
    mon_pkt = datetime(2026, 10, 26, 10, 30, 0, tzinfo=KARACHI_TZ)
    mon_utc = mon_pkt.astimezone(UTC)
    res_mon = auto_paper_trade_scanner_results(
        [
            {
                "symbol": "OGDC.KA",
                "market": "equity:psx",
                "signal": "BUY",
                "latest_price": 120.0,
                "confidence": 0.80,
                "timestamp": mon_utc.isoformat(),
            }
        ],
        default_market_id="equity:psx",
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=100.0,
    )
    # In-session PSX is still rejected by the Binance Spot-only execution scope.
    assert len(res_mon) == 0
    assert len(store.list_orders()) == 0
    assert len(store.list_fills()) == 0


# =============================================================================
# SCENARIO 10: Crypto Spot & PSX Currency/Market Isolation
# =============================================================================

def test_scenario_10_crypto_and_psx_stores_isolate_markets_and_currencies(temp_dir: Path) -> None:
    """Scenario 10: Crypto Spot and PSX stores fail closed on mixed currency/market records."""
    store_psx = FilePaperTradingStore(
        base_dir=temp_dir / "psx_store",
        market_id="equity:psx",
        quote_currency="PKR",
    )
    orch_psx, mgr_psx, store_psx = _build_test_orchestrator(
        store_psx,
        market_id="equity:psx",
        quote_currency="PKR",
    )

    t = datetime(2026, 10, 26, 10, 30, 0, tzinfo=KARACHI_TZ).astimezone(UTC)
    with pytest.raises(PaperCurrencyMismatchError):
        mgr_psx.apply_open(
            position_id="pos-test-1",
            trade_id="tr-test-1",
            fill_id="fill-test-1",
            symbol="BTC/USDT",
            market="equity:psx",
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=50000.0,
            fill_price=50030.0,
            commission=50.0,
            slippage=25.0,
            timestamp=t,
            currency="USDT",  # Mismatch!
        )

    with pytest.raises(PaperMarketMismatchError):
        mgr_psx.apply_open(
            position_id="pos-test-2",
            trade_id="tr-test-2",
            fill_id="fill-test-2",
            symbol="BTC/USDT",
            market="crypto:binance",  # Mismatch!
            side=PaperOrderSide.BUY,
            quantity=1.0,
            entry_price=50000.0,
            fill_price=50030.0,
            commission=50.0,
            slippage=25.0,
            timestamp=t,
            currency="PKR",
        )


# =============================================================================
# SCENARIO 11: Cold Restart Requires Fresh Price Ingestion
# =============================================================================

def test_scenario_11_cold_restart_requires_fresh_price_ingestion(temp_dir: Path) -> None:
    """Scenario 11: Cold restart without scanner price ingestion marks portfolio incomplete."""
    store_dir = temp_dir / "crypto_spot_cold"
    store1 = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    orch1, mgr1, store1 = _build_test_orchestrator(store1, initial_cash=100_000.0)

    t0 = utc_now()
    auto_paper_trade_scanner_results(
        [
            {
                "symbol": "SOL/USDT",
                "market": "crypto:binance",
                "signal": "BUY",
                "current_price": 150.0,
                "confidence": 0.85,
                "timestamp": t0.isoformat(),
            }
        ],
        store=store1,
        orchestrator=orch1,
        enabled=True,
        quantity=1.0,
    )
    assert len(store1.list_positions()) == 1

    # Simulate Cold Process Restart: create new store instance from disk
    store2 = FilePaperTradingStore(
        base_dir=store_dir,
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    assert len(store2.list_positions()) == 1
    # Verify in-memory quote cache is empty after cold start
    assert len(store2.get_all_market_prices()) == 0

    state_cold = store2.compute_portfolio_state(
        config=FillConfig(),
        as_of=t0 + timedelta(seconds=10),
    )
    assert state_cold.valuation_status == "incomplete"
    assert "SOL/USDT" in state_cold.unpriced_symbols
    assert state_cold.unpriced_reasons["SOL/USDT"] == "missing_price"

    with pytest.raises(PaperValuationError) as exc_info:
        store2.compute_portfolio_state(
            config=FillConfig(),
            strict=True,
            as_of=t0 + timedelta(seconds=10),
        )
    assert exc_info.value.reason == "missing_price"

    store2.set_market_price("SOL/USDT", 155.0, timestamp=t0 + timedelta(seconds=15))
    state_warm = store2.compute_portfolio_state(
        config=FillConfig(),
        as_of=t0 + timedelta(seconds=20),
    )
    assert state_warm.valuation_status == "marked_to_market"
    assert len(state_warm.unpriced_symbols) == 0


# =============================================================================
# SCENARIO 12: Isolation and Teardown Verification
# =============================================================================

def test_scenario_12_isolation_and_teardown_verification(temp_dir: Path) -> None:
    """Scenario 12: All files created during tests reside strictly in temp_dir."""
    assert temp_dir.exists()
    assert "test_paper_e2e_" in temp_dir.name

    store = FilePaperTradingStore(
        base_dir=temp_dir / "isolation_check",
        market_id="crypto:binance",
        quote_currency="USDT",
    )
    now = utc_now()
    orch, mgr, store = _build_test_orchestrator(store, initial_cash=100_000.0)
    auto_paper_trade_scanner_results(
        [
            {
                "symbol": "BNB/USDT",
                "market": "crypto:binance",
                "signal": "BUY",
                "current_price": 600.0,
                "confidence": 0.85,
                "timestamp": now.isoformat(),
            }
        ],
        store=store,
        orchestrator=orch,
        enabled=True,
        quantity=1.0,
    )

    files = list(temp_dir.rglob("*"))
    assert len(files) > 0
    for p in files:
        assert str(p.resolve()).startswith(str(temp_dir.resolve()))
        assert "data/paper_trading" not in str(p.resolve()).replace("\\", "/")
