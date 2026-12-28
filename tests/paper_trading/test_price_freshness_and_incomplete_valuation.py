"""Tests for TASK-PAPER-024: Safe price freshness and incomplete valuation.

Covers:
- Fresh quote acceptance.
- Quote older than configured TTL marked stale or rejected according to contract.
- Exact TTL boundary behavior (inclusive fresh <= TTL, stale > TTL).
- Monotonic sequence: older timestamp cannot overwrite a newer quote.
- Missing timestamp cannot bypass freshness validation.
- Invalid and timezone-naive timestamps fail closed.
- PSX and Crypto Spot use independent freshness settings.
- Friday closing mark retains original observation time outside session hours.
- TASK-PAPER-022 still rejects off-session PSX execution.
- HOLD price updates still work without creating trades.
- Stale price in a multi-position portfolio produces incomplete/degraded valuation.
- Strict mode raises the expected PaperValuationError.
- Incomplete valuation does not persist an authoritative false drawdown.
- A later valid quote restores complete valuation.
- End-to-end integration through adapter, orchestrator, and storage.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from config.settings import get_settings, reset_settings
from models.common import utc_now
from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.contracts.fill import FillConfig
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.exceptions import PaperMarketSessionClosedError, PaperValuationError
from paper_trading.fill.executor import SimulatedFillExecutor
from paper_trading.market_session import KARACHI_TZ, is_valid_closing_mark_off_hours
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.portfolio.manager import PaperPortfolioManager
from paper_trading.storage.file_store import FilePaperTradingStore


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_settings()
    monkeypatch.setenv("PAPER_TRADING_ENABLED", "true")
    yield
    reset_settings()


# ---------------------------------------------------------------------------
# Test 1: Fresh quote accepted
# ---------------------------------------------------------------------------


def test_fresh_quote_accepted_for_valuation(tmp_path: Path) -> None:
    """Fresh quote within configured TTL is accepted and marked to market."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, price_freshness_crypto_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    mgr.apply_open(
        position_id="pos-fresh",
        trade_id="tr-fresh",
        fill_id="fill-fresh",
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

    # Price updated 60s later (age = 60s <= TTL 300s)
    t_fresh = now + timedelta(seconds=60)
    mgr.set_market_price("BTCUSDT", 52_000.0, timestamp=t_fresh)

    snap = mgr.snapshot(t_fresh, strict=True)
    assert snap.valuation_status == "marked_to_market"
    assert snap.unpriced_symbols == ()
    assert snap.equity == pytest.approx(50_000.0 + 52_000.0, abs=1e-4)
    assert snap.unrealized_pnl == 2_000.0


# ---------------------------------------------------------------------------
# Test 2: Quote older than configured TTL marked stale
# ---------------------------------------------------------------------------


def test_quote_older_than_configured_ttl_marked_stale(tmp_path: Path) -> None:
    """Quote older than TTL raises in strict mode and marks incomplete in non-strict mode."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, price_freshness_crypto_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    mgr.apply_open(
        position_id="pos-stale",
        trade_id="tr-stale",
        fill_id="fill-stale",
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

    # Evaluation time is 301 seconds later (age = 301s > TTL 300s)
    as_of = now + timedelta(seconds=301)

    # Strict mode fails closed with PaperValuationError
    with pytest.raises(PaperValuationError) as exc_info:
        mgr.snapshot(as_of, strict=True)
    assert exc_info.value.symbol == "BTCUSDT"
    assert exc_info.value.reason == "stale_price"

    # Non-strict mode returns incomplete status with unpriced reason
    snap = mgr.snapshot(as_of, strict=False)
    assert snap.valuation_status == "incomplete"
    assert snap.unpriced_symbols == ("BTCUSDT",)
    assert snap.unpriced_reasons.get("BTCUSDT") == "stale_price"
    assert snap.equity == 50_000.0  # Cash only


# ---------------------------------------------------------------------------
# Test 3: Exact TTL boundary behavior
# ---------------------------------------------------------------------------


def test_exact_ttl_boundary_behavior() -> None:
    """Exact TTL boundary: age <= TTL is fresh; age > TTL is stale."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, max_age_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    # 1. Age == 299s (< 300s) -> Fresh
    mgr.set_market_price("SYM1", 100.0, timestamp=now - timedelta(seconds=299))
    price, err = mgr._resolve_market_price("SYM1", as_of=now)
    assert err is None
    assert price == 100.0

    # 2. Age == 300.0s (== 300s exactly, inclusive boundary) -> Fresh
    mgr.set_market_price("SYM2", 100.0, timestamp=now - timedelta(seconds=300))
    price, err = mgr._resolve_market_price("SYM2", as_of=now)
    assert err is None
    assert price == 100.0

    # 3. Age == 300.001s (> 300s) -> Stale
    mgr.set_market_price("SYM3", 100.0, timestamp=now - timedelta(seconds=300, microseconds=1000))
    price, err = mgr._resolve_market_price("SYM3", as_of=now)
    assert err == "stale_price"
    assert price == 0.0

    # 4. Age == 301s (> 300s) -> Stale
    mgr.set_market_price("SYM4", 100.0, timestamp=now - timedelta(seconds=301))
    price, err = mgr._resolve_market_price("SYM4", as_of=now)
    assert err == "stale_price"
    assert price == 0.0


# ---------------------------------------------------------------------------
# Test 4: Older timestamp cannot overwrite a newer quote
# ---------------------------------------------------------------------------


def test_older_timestamp_cannot_overwrite_newer_quote() -> None:
    """Out-of-order quote with older timestamp is rejected and does not overwrite cache."""
    now = utc_now()
    t1 = now
    t0 = now - timedelta(minutes=5)

    cfg = FillConfig(initial_cash=100_000.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    # Store price at T1 (12:00)
    assert mgr.set_market_price("BTCUSDT", 50_000.0, timestamp=t1) is True
    assert mgr.get_market_price("BTCUSDT") == (50_000.0, t1)

    # Delayed arrival from T0 (11:55) must be rejected
    rejected = mgr.set_market_price("BTCUSDT", 48_000.0, timestamp=t0)
    assert rejected is False

    # Cache retains T1 quote
    assert mgr.get_market_price("BTCUSDT") == (50_000.0, t1)

    # Newer arrival from T2 (12:05) is accepted
    t2 = now + timedelta(minutes=5)
    accepted = mgr.set_market_price("BTCUSDT", 52_000.0, timestamp=t2)
    assert accepted is True
    assert mgr.get_market_price("BTCUSDT") == (52_000.0, t2)


# ---------------------------------------------------------------------------
# Test 5: Missing timestamp cannot bypass freshness validation
# ---------------------------------------------------------------------------


def test_missing_timestamp_cannot_bypass_freshness_validation() -> None:
    """Quotes with timestamp=None fail closed with timestamp_unknown when TTL is configured."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, max_age_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    # Set price without timestamp
    mgr.set_market_price("BTCUSDT", 50_000.0, timestamp=None)

    # Freshness evaluation detects timestamp_unknown
    price, err = mgr._resolve_market_price("BTCUSDT", as_of=now)
    assert err == "timestamp_unknown"
    assert price == 0.0

    # In strict mode
    mgr.apply_open(
        position_id="pos-notime",
        trade_id="tr-notime",
        fill_id="fill-notime",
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
        current_price=None,
    )
    # Re-set timestamp=None
    mgr._market_prices["BTCUSDT"] = (50_000.0, None)

    with pytest.raises(PaperValuationError) as exc_info:
        mgr.snapshot(now, strict=True)
    assert exc_info.value.reason == "timestamp_unknown"


# ---------------------------------------------------------------------------
# Test 6: Invalid and timezone-naive timestamps fail closed
# ---------------------------------------------------------------------------


def test_invalid_and_timezone_naive_timestamps_fail_closed(tmp_path: Path) -> None:
    """Naive datetimes and non-datetime timestamps are rejected with PaperValuationError."""
    cfg = FillConfig(initial_cash=100_000.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")
    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance", quote_currency="USDT")

    naive_ts = datetime(2026, 10, 24, 12, 0, 0)  # tzinfo=None

    # Naive timestamp in manager
    with pytest.raises(PaperValuationError) as exc_mgr_naive:
        mgr.set_market_price("BTCUSDT", 50_000.0, timestamp=naive_ts)
    assert exc_mgr_naive.value.reason == "naive_timestamp"

    # Naive timestamp in file store
    with pytest.raises(PaperValuationError) as exc_store_naive:
        store.set_market_price("BTCUSDT", 50_000.0, timestamp=naive_ts)
    assert exc_store_naive.value.reason == "naive_timestamp"

    # Non-datetime timestamp string in manager
    with pytest.raises(PaperValuationError) as exc_mgr_str:
        mgr.set_market_price("BTCUSDT", 50_000.0, timestamp="2026-10-24T12:00:00Z")  # type: ignore[arg-type]
    assert exc_mgr_str.value.reason == "invalid_timestamp"


# ---------------------------------------------------------------------------
# Test 7: PSX and Crypto Spot use independent freshness settings
# ---------------------------------------------------------------------------


def test_psx_and_crypto_spot_use_independent_freshness_settings() -> None:
    """PSX TTL (900s) and Crypto TTL (300s) operate independently per market."""
    now = utc_now()
    cfg = FillConfig(
        price_freshness_psx_seconds=900.0,
        price_freshness_crypto_seconds=300.0,
    )
    assert cfg.get_max_age_seconds("psx") == 900.0
    assert cfg.get_max_age_seconds("equity:psx") == 900.0
    assert cfg.get_max_age_seconds("crypto") == 300.0
    assert cfg.get_max_age_seconds("binance:spot") == 300.0

    psx_mgr = PaperPortfolioManager(config=cfg, market_id="equity:psx", quote_currency="PKR")
    crypto_mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    # Quote age = 400 seconds
    quote_ts = now - timedelta(seconds=400)
    psx_mgr.set_market_price("MEBL.KA", 200.0, timestamp=quote_ts)
    crypto_mgr.set_market_price("BTCUSDT", 50_000.0, timestamp=quote_ts)

    # 400s is FRESH for PSX (400 <= 900)
    psx_p, psx_err = psx_mgr._resolve_market_price("MEBL.KA", as_of=now)
    assert psx_err is None
    assert psx_p == 200.0

    # 400s is STALE for Crypto (400 > 300)
    crypto_p, crypto_err = crypto_mgr._resolve_market_price("BTCUSDT", as_of=now)
    assert crypto_err == "stale_price"
    assert crypto_p == 0.0


# ---------------------------------------------------------------------------
# Test 8: Friday closing mark retains original observation time outside session hours
# ---------------------------------------------------------------------------


def test_friday_closing_mark_retains_original_observation_time_off_hours() -> None:
    """Authoritative Friday close retains observation time and is accepted for off-hours valuation."""
    # Friday 2026-10-23 15:30:00 PKT (10:30:00 UTC)
    friday_close_pkt = datetime(2026, 10, 23, 15, 30, tzinfo=ZoneInfo("Asia/Karachi"))
    friday_close_utc = friday_close_pkt.astimezone(timezone.utc)

    # Sunday 2026-10-25 12:00:00 PKT (07:00:00 UTC)
    sunday_pkt = datetime(2026, 10, 25, 12, 0, tzinfo=ZoneInfo("Asia/Karachi"))
    sunday_utc = sunday_pkt.astimezone(timezone.utc)

    cfg = FillConfig(price_freshness_psx_seconds=900.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="equity:psx", quote_currency="PKR")

    # Register Friday closing price with explicit closing flag
    mgr.set_market_price("ENGRO.KA", 320.0, timestamp=friday_close_utc, is_closing_price=True)

    # Observation time retained (NOT changed to Sunday)
    assert mgr.get_market_price("ENGRO.KA") == (320.0, friday_close_utc)
    meta = mgr.get_market_price_metadata("ENGRO.KA")
    assert meta is not None
    assert meta["is_closing_price"] is True
    assert meta["source_time"] == friday_close_utc

    # Valid off-hours closing mark helper
    assert is_valid_closing_mark_off_hours("equity:psx", friday_close_utc, as_of=sunday_utc) is True

    # Resolved for Sunday valuation successfully
    price, err = mgr._resolve_market_price("ENGRO.KA", as_of=sunday_utc)
    assert err is None
    assert price == 320.0


# ---------------------------------------------------------------------------
# Test 9: TASK-PAPER-022 still rejects off-session PSX execution
# ---------------------------------------------------------------------------


def test_task_paper_022_still_rejects_off_session_psx_execution(tmp_path: Path) -> None:
    """Out-of-session PSX signal raises PaperMarketSessionClosedError and produces zero ledger writes."""
    sunday_pkt = datetime(2026, 10, 25, 12, 0, tzinfo=ZoneInfo("Asia/Karachi"))
    store = FilePaperTradingStore(base_dir=tmp_path / "psx", market_id="equity:psx", quote_currency="PKR")

    records = [
        {
            "symbol": "MEBL.KA",
            "market_id": "equity:psx",
            "signal": "BUY",
            "confidence": 0.90,
            "current_price": 220.0,
            "reference_price": 220.0,
            "timestamp": sunday_pkt.isoformat(),
        }
    ]

    fills = auto_paper_trade_scanner_results(
        records,
        default_market_id="equity:psx",
        store=store,
    )
    # Execution gated out
    assert len(fills) == 0
    assert len(store.list_positions()) == 0
    assert len(store.list_pnl_entries()) == 0


# ---------------------------------------------------------------------------
# Test 10: HOLD price updates still work without creating trades
# ---------------------------------------------------------------------------


def test_hold_price_updates_work_without_creating_trades(tmp_path: Path) -> None:
    """Non-directional HOLD rows update price cache without creating simulated orders or fills."""
    now = utc_now()
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance", quote_currency="USDT")

    records = [
        {
            "symbol": "BTCUSDT",
            "signal": "HOLD",
            "current_price": 60_000.0,
            "timestamp": now.isoformat(),
            "market": "crypto:binance",
        }
    ]

    fills = auto_paper_trade_scanner_results(records, default_market_id="crypto:binance", store=store)
    assert len(fills) == 0
    assert store.get_market_price("BTCUSDT")[0] == 60_000.0
    assert len(store.list_positions()) == 0


# ---------------------------------------------------------------------------
# Test 11: Stale price in multi-position portfolio produces incomplete valuation
# ---------------------------------------------------------------------------


def test_stale_price_in_multi_position_portfolio_produces_incomplete_valuation() -> None:
    """When one position is stale, portfolio valuation status is incomplete with details."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, price_freshness_crypto_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    # Open Position A and Position B ($40k each)
    mgr.apply_open(
        position_id="pos-a",
        trade_id="tr-a",
        fill_id="f-a",
        symbol="SYM_A",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=40_000.0,
        fill_price=40_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=now,
        current_price=40_000.0,
    )
    mgr.apply_open(
        position_id="pos-b",
        trade_id="tr-b",
        fill_id="f-b",
        symbol="SYM_B",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=40_000.0,
        fill_price=40_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=now,
        current_price=40_000.0,
    )
    # Cash left = 20,000

    # At now + 400s: SYM_A has fresh quote, SYM_B quote is stale (not updated since now)
    t_eval = now + timedelta(seconds=400)
    mgr.set_market_price("SYM_A", 42_000.0, timestamp=t_eval)

    snap = mgr.snapshot(t_eval, strict=False)
    assert snap.valuation_status == "incomplete"
    assert snap.unpriced_symbols == ("SYM_B",)
    assert snap.unpriced_reasons.get("SYM_B") == "stale_price"

    # Equity reflects cash ($20k) + priced position A ($42k) = $62,000
    assert snap.equity == 62_000.0
    # Estimated cost-basis equity reflects cash + priced A + cost of B ($40k) = $102,000
    assert snap.estimated_equity == 102_000.0


# ---------------------------------------------------------------------------
# Test 12: Strict mode raises expected valuation error
# ---------------------------------------------------------------------------


def test_strict_mode_raises_expected_valuation_error() -> None:
    """Strict mode raises PaperValuationError when any position is stale."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, price_freshness_crypto_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    mgr.apply_open(
        position_id="pos-1",
        trade_id="tr-1",
        fill_id="f-1",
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

    t_eval = now + timedelta(seconds=350)
    with pytest.raises(PaperValuationError) as exc_info:
        mgr.snapshot(t_eval, strict=True)
    assert exc_info.value.symbol == "BTCUSDT"
    assert exc_info.value.reason == "stale_price"


# ---------------------------------------------------------------------------
# Test 13: Incomplete valuation does not persist authoritative false drawdown
# ---------------------------------------------------------------------------


def test_incomplete_valuation_does_not_persist_authoritative_false_drawdown() -> None:
    """Incomplete valuation preserves prior authoritative drawdown rather than persisting 50% false drop."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, price_freshness_crypto_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    # Step 1: Buy A ($40k) and B ($40k) under full price marks. Cash left = $20,000.
    mgr.apply_open(
        position_id="pos-a",
        trade_id="tr-a",
        fill_id="f-a",
        symbol="SYM_A",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=40_000.0,
        fill_price=40_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=now,
        current_price=40_000.0,
    )
    _, pnl_b, snap_b = mgr.apply_open(
        position_id="pos-b",
        trade_id="tr-b",
        fill_id="f-b",
        symbol="SYM_B",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=40_000.0,
        fill_price=40_000.0,
        commission=0.0,
        slippage=0.0,
        timestamp=now,
        current_price=40_000.0,
    )
    assert pnl_b.drawdown == 0.0
    assert snap_b.peak_equity == 100_000.0

    # Step 2: At now + 400s, SYM_B is stale. Execute small trade on SYM_C ($100)
    t_stale = now + timedelta(seconds=400)
    mgr.set_market_price("SYM_A", 40_000.0, timestamp=t_stale)
    # SYM_B is NOT updated, so age is 400s > TTL 300s

    _, pnl_c, _ = mgr.apply_open(
        position_id="pos-c",
        trade_id="tr-c",
        fill_id="f-c",
        symbol="SYM_C",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=100.0,
        fill_price=100.0,
        commission=0.0,
        slippage=0.0,
        timestamp=t_stale,
        current_price=100.0,
    )

    # Crucial assertion: Drawdown must NOT be calculated as 100k - 59.9k = ~40,000 false drawdown!
    assert pnl_c.drawdown == 0.0
    # Peak equity remains protected
    assert mgr._peak_equity == 100_000.0


# ---------------------------------------------------------------------------
# Test 14: Later valid quote restores complete valuation
# ---------------------------------------------------------------------------


def test_later_valid_quote_restores_complete_valuation() -> None:
    """When a fresh quote arrives for an unpriced symbol, complete valuation resumes."""
    now = utc_now()
    cfg = FillConfig(initial_cash=100_000.0, price_freshness_crypto_seconds=300.0)
    mgr = PaperPortfolioManager(config=cfg, market_id="crypto:binance", quote_currency="USDT")

    mgr.apply_open(
        position_id="pos-1",
        trade_id="tr-1",
        fill_id="f-1",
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

    # Incomplete at T + 400s
    t_stale = now + timedelta(seconds=400)
    snap_stale = mgr.snapshot(t_stale, strict=False)
    assert snap_stale.valuation_status == "incomplete"

    # Restored at T + 450s with fresh quote
    t_fresh = now + timedelta(seconds=450)
    mgr.set_market_price("BTCUSDT", 54_000.0, timestamp=t_fresh)

    snap_restored = mgr.snapshot(t_fresh, strict=True)
    assert snap_restored.valuation_status == "marked_to_market"
    assert snap_restored.unpriced_symbols == ()
    assert snap_restored.equity == 104_000.0
    # Complete valuation advances the high-water mark to 104,000 (no stale peak).
    assert snap_restored.peak_equity == 104_000.0


# ---------------------------------------------------------------------------
# Test 15: End-to-end integration through production adapter
# ---------------------------------------------------------------------------


def test_integration_end_to_end_freshness_through_production_adapter(
    tmp_path: Path,
) -> None:
    """Production auto_paper_trade_scanner_results wires freshness through adapter and storage."""
    now = utc_now()
    store = FilePaperTradingStore(base_dir=tmp_path / "crypto", market_id="crypto:binance", quote_currency="USDT")

    # Step 1: Ingest BUY row with fresh timestamp
    buy_records = [
        {
            "symbol": "BTCUSDT",
            "signal": "BUY",
            "current_price": 50_000.0,
            "reference_price": 50_000.0,
            "timestamp": now.isoformat(),
            "market": "crypto:binance",
            "confidence": 0.85,
        }
    ]
    fills = auto_paper_trade_scanner_results(
        buy_records,
        default_market_id="crypto:binance",
        store=store,
        quantity=1.0,
    )
    assert len(fills) == 1

    # Step 2: Store compute_portfolio_state with config enforces freshness
    cfg = FillConfig(price_freshness_crypto_seconds=300.0)
    state_fresh = store.compute_portfolio_state(config=cfg, as_of=now)
    assert state_fresh.valuation_status == "marked_to_market"

    # Step 3: Evaluated 400s later without new quotes -> incomplete
    state_stale = store.compute_portfolio_state(config=cfg, as_of=now + timedelta(seconds=400), strict=False)
    assert state_stale.valuation_status == "incomplete"
    assert "BTCUSDT" in state_stale.unpriced_symbols
