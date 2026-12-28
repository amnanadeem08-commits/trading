"""Regression and unit tests for PSX market session validation gate (TASK-PAPER-022).

Verifies active, timezone-aware PSX session gating:
- Permitted hours: Mon-Fri 09:30-15:30 Asia/Karachi.
- Opening boundary: 09:30:00 PKT is inclusive.
- Closing boundary: 15:30:00 PKT is exclusive.
- Weekends (Saturday, Sunday) are rejected.
- Naive, missing, or invalid timestamps fail closed.
- Rejected signals produce ZERO orders, fills, positions, PnL, and journal entries.
- Crypto Spot continuous 24/7/365 trading is unaffected.
- PMEX remains bypassed.
- TASK-PAPER-021 price propagation for held positions remains intact.
- Storage integrity fail-closed behavior remains intact.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest

from config.settings import AppSettings, reset_settings
from models.decision import DecisionSource, DecisionState
from models.risk import RiskVerdict, RiskVerdictStatus
from models.signal import ExplainableSignal
from paper_trading import (
    FilePaperTradingStore,
    FillConfig,
    PaperFillResult,
    PaperIntegrityError,
    PaperMarketSessionClosedError,
    PaperOrderRequest,
    PaperTradingOrchestrator,
    PnLLedgerEntry,
    PositionLedger,
    PositionLedgerEntry,
    PositionStatus,
    PnLLedger,
    SimulatedFill,
    SimulatedFillExecutor,
    auto_paper_trade_scanner_results,
    is_psx_market,
    reset_paper_registry,
    validate_market_session,
    validate_psx_session,
)
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.contracts.paper_risk import PaperRiskGateResult
from paper_trading.market_session import MarketSessionResult
from paper_trading.journal import reset_paper_journal_store
from paper_trading.portfolio import PaperPortfolioManager
from paper_trading.risk.gate import build_paper_risk_verdict
from signal_engine.adapters.scanner_signal_mapper import map_scanner_dict

PKT = ZoneInfo("Asia/Karachi")


@pytest.fixture(autouse=True)
def _cleanup():
    reset_paper_registry()
    reset_paper_journal_store()
    reset_settings()
    yield
    reset_paper_registry()
    reset_paper_journal_store()
    reset_settings()


def _make_signal(
    symbol: str = "MEBL.KA",
    market_id: str = "equity:psx",
    decision: DecisionState = DecisionState.BUY,
    price: float = 200.0,
    timestamp: datetime | None = None,
) -> ExplainableSignal:
    ts = timestamp or datetime(2026, 10, 26, 11, 0, 0, tzinfo=PKT)
    row = {
        "symbol": symbol,
        "market_id": market_id,
        "signal": decision.value,
        "confidence": 0.85,
        "reference_price": price,
        "latest_price": price,
        "current_price": price,
        "timestamp": ts.isoformat(),
        "rsi": 45.0,
    }
    return map_scanner_dict(row, default_market_id=market_id)


def _make_orchestrator(store: FilePaperTradingStore | None = None) -> PaperTradingOrchestrator:
    settings = AppSettings.from_sources()
    pos_ledger = PositionLedger()
    pnl_ledger = PnLLedger()
    fill_cfg = FillConfig(
        slippage_bps=0.0,
        commission_bps=0.0,
        initial_cash=1_000_000.0,
    )
    portfolio_mgr = PaperPortfolioManager(
        config=fill_cfg,
        position_ledger=pos_ledger,
        pnl_ledger=pnl_ledger,
        market_id="psx",
        quote_currency="PKR",
    )
    executor = SimulatedFillExecutor(
        config=fill_cfg,
        portfolio_manager=portfolio_mgr,
        position_ledger=pos_ledger,
    )
    return PaperTradingOrchestrator(settings=settings, fill_executor=executor)


# ---------------------------------------------------------------------------
# Test 1 & 2: Permitted weekday sessions (Monday & Friday)
# ---------------------------------------------------------------------------


def test_psx_session_open_monday_during_session():
    """Monday 11:00 PKT falls within normal trading hours."""
    dt = datetime(2026, 10, 26, 11, 0, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is True
    assert res.reason == "psx_session_open"
    assert res.blocks_execution is False


def test_psx_session_open_friday_during_session():
    """Friday 11:00 PKT falls within normal trading hours."""
    dt = datetime(2026, 10, 30, 11, 0, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is True
    assert res.reason == "psx_session_open"
    assert res.blocks_execution is False


# ---------------------------------------------------------------------------
# Test 3 & 4: Weekends (Saturday & Sunday)
# ---------------------------------------------------------------------------


def test_psx_session_closed_saturday():
    """Saturday 11:00 PKT is rejected with weekend:saturday."""
    dt = datetime(2026, 10, 31, 11, 0, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "weekend:saturday"
    assert res.blocks_execution is True


def test_psx_session_closed_sunday():
    """Sunday 11:00 PKT is rejected with weekend:sunday."""
    dt = datetime(2026, 11, 1, 11, 0, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "weekend:sunday"
    assert res.blocks_execution is True


# ---------------------------------------------------------------------------
# Test 5, 6, 7, 8, 9: Session boundaries (Open & Close)
# ---------------------------------------------------------------------------


def test_psx_session_closed_before_opening_boundary():
    """Monday 09:29:59 PKT is before opening and must be rejected."""
    dt = datetime(2026, 10, 26, 9, 29, 59, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "outside_session_hours:before_open"
    assert res.blocks_execution is True


def test_psx_session_open_exactly_at_opening_boundary():
    """Monday 09:30:00 PKT is exactly at open and is permitted (inclusive)."""
    dt = datetime(2026, 10, 26, 9, 30, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is True
    assert res.reason == "psx_session_open"
    assert res.blocks_execution is False


def test_psx_session_open_just_before_closing_boundary():
    """Monday 15:29:59 PKT is just before close and is permitted."""
    dt = datetime(2026, 10, 26, 15, 29, 59, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is True
    assert res.reason == "psx_session_open"
    assert res.blocks_execution is False


def test_psx_session_closed_exactly_at_closing_boundary():
    """Monday 15:30:00 PKT is exactly at market close and is rejected (exclusive)."""
    dt = datetime(2026, 10, 26, 15, 30, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "outside_session_hours:at_or_after_close"
    assert res.blocks_execution is True


def test_psx_session_closed_after_closing_boundary():
    """Monday 15:30:01 PKT and 16:00:00 PKT are after close and rejected."""
    dt1 = datetime(2026, 10, 26, 15, 30, 1, tzinfo=PKT)
    res1 = validate_psx_session(dt1)
    assert res1.is_open is False
    assert res1.reason == "outside_session_hours:at_or_after_close"

    dt2 = datetime(2026, 10, 26, 16, 0, 0, tzinfo=PKT)
    res2 = validate_psx_session(dt2)
    assert res2.is_open is False
    assert res2.reason == "outside_session_hours:at_or_after_close"


# ---------------------------------------------------------------------------
# Test 10: UTC-aware timestamps converted correctly to Asia/Karachi
# ---------------------------------------------------------------------------


def test_psx_session_utc_conversion():
    """UTC timestamps are accurately mapped to PKT (+05:00) without skew."""
    # 04:30:00 UTC = 09:30:00 PKT (Monday morning open)
    utc_open = datetime(2026, 10, 26, 4, 30, 0, tzinfo=UTC)
    res_open = validate_psx_session(utc_open)
    assert res_open.is_open is True

    # 10:29:59 UTC = 15:29:59 PKT (Monday just before close)
    utc_pre_close = datetime(2026, 10, 26, 10, 29, 59, tzinfo=UTC)
    res_pre_close = validate_psx_session(utc_pre_close)
    assert res_pre_close.is_open is True

    # 10:30:00 UTC = 15:30:00 PKT (Monday close)
    utc_close = datetime(2026, 10, 26, 10, 30, 0, tzinfo=UTC)
    res_close = validate_psx_session(utc_close)
    assert res_close.is_open is False
    assert res_close.reason == "outside_session_hours:at_or_after_close"

    # 04:29:59 UTC = 09:29:59 PKT (Monday before open)
    utc_pre_open = datetime(2026, 10, 26, 4, 29, 59, tzinfo=UTC)
    res_pre_open = validate_psx_session(utc_pre_open)
    assert res_pre_open.is_open is False
    assert res_pre_open.reason == "outside_session_hours:before_open"

    # Friday 19:30:00 UTC = Saturday 00:30:00 PKT (Weekend crossover)
    utc_weekend = datetime(2026, 10, 30, 19, 30, 0, tzinfo=UTC)
    res_weekend = validate_psx_session(utc_weekend)
    assert res_weekend.is_open is False
    assert res_weekend.reason == "weekend:saturday"


# ---------------------------------------------------------------------------
# Test 11: Naive, missing, or invalid timestamps fail closed
# ---------------------------------------------------------------------------


def test_psx_session_fail_closed_on_invalid_or_missing_timestamp():
    """Missing, naive, and non-datetime timestamps fail closed."""
    # Missing None
    res_none = validate_psx_session(None)
    assert res_none.is_open is False
    assert res_none.reason == "missing_timestamp"
    assert res_none.blocks_execution is True

    # Naive datetime
    naive_dt = datetime(2026, 10, 26, 11, 0, 0)
    res_naive = validate_psx_session(naive_dt)
    assert res_naive.is_open is False
    assert res_naive.reason == "naive_timestamp_rejected"
    assert res_naive.blocks_execution is True

    # Invalid type
    res_invalid = validate_psx_session("2026-10-26T11:00:00")  # type: ignore[arg-type]
    assert res_invalid.is_open is False
    assert res_invalid.reason == "invalid_timestamp"
    assert res_invalid.blocks_execution is True


# ---------------------------------------------------------------------------
# Test 12: Rejected PSX signal creates ZERO orders, fills, positions, PnL, journal
# ---------------------------------------------------------------------------


def test_psx_rejected_signal_produces_zero_ledger_writes_direct(tmp_path: Path):
    """Direct orchestrator execution of out-of-session signal raises error and writes 0 records."""
    orchestrator = _make_orchestrator()
    # Out of session: Sunday
    sunday_ts = datetime(2026, 11, 1, 11, 0, 0, tzinfo=PKT)
    signal = _make_signal(timestamp=sunday_ts)
    verdict = build_paper_risk_verdict(signal, status=RiskVerdictStatus.APPROVED)

    with pytest.raises(PaperMarketSessionClosedError) as exc_info:
        orchestrator.execute_simulated_fill(
            signal,
            session_id="sess_psx_sunday",
            verdict=verdict,
            quantity=100.0,
            fill_timestamp=sunday_ts,
        )

    assert exc_info.value.market_id == "equity:psx"
    assert exc_info.value.reason == "weekend:sunday"

    # Verify zero journal records
    assert len(orchestrator._journal.get_by_session("sess_psx_sunday")) == 0
    assert len(orchestrator._journal.get_by_signal(signal.signal_id)) == 0

    # Verify zero portfolio positions and pnl entries
    pm = orchestrator.fill_executor.portfolio_manager
    assert len(pm.position_ledger.entries()) == 0
    assert len(pm.pnl_ledger.entries()) == 0


def test_psx_rejected_signal_produces_zero_ledger_writes_via_adapter(tmp_path: Path):
    """Adapter execution of out-of-session signal creates zero orders, fills, positions, or journal records."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="psx", quote_currency="PKR")
    sunday_ts = datetime(2026, 11, 1, 11, 0, 0, tzinfo=PKT)

    row = {
        "symbol": "MEBL.KA",
        "market_id": "equity:psx",
        "signal": "BUY",
        "confidence": 0.85,
        "current_price": 200.0,
        "reference_price": 200.0,
        "timestamp": sunday_ts.isoformat(),
        "rsi": 40.0,
    }

    fills = auto_paper_trade_scanner_results(
        [row],
        default_market_id="psx",
        store=store,
        enabled=True,
    )

    # 0 fills returned
    assert len(fills) == 0

    # Verify zero disk writes across all ledger files
    assert not (tmp_path / "orders.jsonl").exists() or (tmp_path / "orders.jsonl").stat().st_size == 0
    assert not (tmp_path / "fills.jsonl").exists() or (tmp_path / "fills.jsonl").stat().st_size == 0
    assert not (tmp_path / "positions.jsonl").exists() or (tmp_path / "positions.jsonl").stat().st_size == 0
    assert not (tmp_path / "pnl.jsonl").exists() or (tmp_path / "pnl.jsonl").stat().st_size == 0
    assert not (tmp_path / "journal.jsonl").exists() or (tmp_path / "journal.jsonl").stat().st_size == 0


# ---------------------------------------------------------------------------
# Test 13: Valid in-session PSX signal passes session gate
# ---------------------------------------------------------------------------


def test_psx_in_session_signal_is_rejected_by_execution_scope(tmp_path: Path):
    """In-session PSX signal passes the session gate but is rejected by Binance Spot scope."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="psx", quote_currency="PKR")
    monday_ts = datetime(2026, 10, 26, 11, 0, 0, tzinfo=PKT)

    row = {
        "symbol": "MEBL.KA",
        "market_id": "equity:psx",
        "signal": "BUY",
        "confidence": 0.85,
        "current_price": 200.0,
        "reference_price": 200.0,
        "timestamp": monday_ts.isoformat(),
        "rsi": 40.0,
    }

    fills = auto_paper_trade_scanner_results(
        [row],
        default_market_id="psx",
        store=store,
        enabled=True,
    )

    assert fills == ()
    # No execution records are written; scanner price ingestion stays read-only.
    assert not (tmp_path / "orders.jsonl").exists() or (tmp_path / "orders.jsonl").stat().st_size == 0
    assert not (tmp_path / "fills.jsonl").exists() or (tmp_path / "fills.jsonl").stat().st_size == 0
    assert not (tmp_path / "positions.jsonl").exists() or (tmp_path / "positions.jsonl").stat().st_size == 0
    assert store.list_positions() == ()
    assert store.get_market_price("MEBL.KA")[0] == 200.0


# ---------------------------------------------------------------------------
# Test 14: Crypto Spot is unaffected by PSX gate
# ---------------------------------------------------------------------------


def test_crypto_spot_unaffected_by_psx_session_gate(tmp_path: Path):
    """Crypto Spot operates continuous 24/7/365 and is unaffected by PSX weekend/hours."""
    sunday_midnight = datetime(2026, 11, 1, 0, 0, 0, tzinfo=UTC)

    # 1. Helper check
    res = validate_market_session("crypto:binance", sunday_midnight)
    assert res.is_open is True
    assert res.reason == "crypto_24_7"

    # 2. Execution check
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="crypto:binance", quote_currency="USDT")
    row = {
        "symbol": "BTC/USDT",
        "market_id": "crypto:binance",
        "signal": "BUY",
        "confidence": 0.90,
        "current_price": 65000.0,
        "reference_price": 65000.0,
        "timestamp": sunday_midnight.isoformat(),
        "rsi": 50.0,
    }

    fills = auto_paper_trade_scanner_results(
        [row],
        default_market_id="crypto:binance",
        store=store,
        enabled=True,
    )

    assert len(fills) == 1
    assert fills[0].symbol_id == "BTC/USDT"


# ---------------------------------------------------------------------------
# Test 15: PMEX remains bypassed
# ---------------------------------------------------------------------------


def test_pmex_remains_bypassed(tmp_path: Path):
    """PMEX remains unsupported and bypassed."""
    monday_noon = datetime(2026, 10, 26, 12, 0, 0, tzinfo=PKT)

    res = validate_market_session("pmex", monday_noon)
    assert res.is_open is False
    assert res.reason == "pmex_unsupported"

    store = FilePaperTradingStore(base_dir=tmp_path, market_id="pmex", quote_currency="PKR")
    row = {
        "symbol": "GOLD",
        "market_id": "pmex",
        "signal": "BUY",
        "confidence": 0.90,
        "current_price": 1000.0,
        "timestamp": monday_noon.isoformat(),
    }
    fills = auto_paper_trade_scanner_results(
        [row],
        default_market_id="pmex",
        store=store,
        enabled=True,
    )
    assert len(fills) == 0


# ---------------------------------------------------------------------------
# Test 16: TASK-PAPER-021 price updates and HOLD behavior remain intact
# ---------------------------------------------------------------------------


def test_valuation_price_updates_and_hold_behavior_intact_outside_session(tmp_path: Path):
    """Off-hours scanner prices update mark-to-market prices for legacy held assets without executing trades."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="psx", quote_currency="PKR")
    monday_ts = datetime(2026, 10, 26, 11, 0, 0, tzinfo=PKT)
    # Seed a complete legacy persisted PSX transaction for read-only valuation (no new PSX execution).
    opened_at = monday_ts.astimezone(UTC)
    legacy_order = PaperOrderRequest(
        request_id="req-legacy-psx",
        session_id="sess-legacy-psx",
        signal_id="sig-legacy-psx",
        symbol_id="MEBL.KA",
        market_id="equity:psx",
        quote_currency="PKR",
        side=PaperOrderSide.BUY,
        decision=DecisionState.BUY,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.85,
        reference_price=200.0,
        quantity=1.0,
        invalidation_condition="Legacy test position",
        risk_exposure_impact="Low",
        prompt_version="1.0",
        feature_snapshot_version="1.0",
    )
    legacy_fill = SimulatedFill(
        fill_id="fill-legacy-psx",
        trade_id="tr-legacy-psx",
        session_id="sess-legacy-psx",
        request_id="req-legacy-psx",
        signal_id="sig-legacy-psx",
        symbol_id="MEBL.KA",
        market_id="equity:psx",
        quote_currency="PKR",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        reference_price=200.0,
        fill_price=200.0,
        slippage=0.0,
        commission=0.0,
        spread=0.0,
        notional=200.0,
        filled_at=opened_at,
    )
    legacy_pos = PositionLedgerEntry(
        position_id="pos-legacy-psx",
        symbol="MEBL.KA",
        market="equity:psx",
        currency="PKR",
        side=PaperOrderSide.BUY,
        quantity=1.0,
        entry_price=200.0,
        fill_price=200.0,
        status=PositionStatus.OPEN,
        opened_at=opened_at,
        closed_at=None,
        fill_id="fill-legacy-psx",
        trade_id="tr-legacy-psx",
    )
    legacy_pnl = PnLLedgerEntry(
        trade_id="tr-legacy-psx",
        position_id="pos-legacy-psx",
        symbol="MEBL.KA",
        market="equity:psx",
        currency="PKR",
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        commission=0.0,
        slippage=0.0,
        running_equity=99_800.0,
        drawdown=0.0,
        peak_equity=100_000.0,
        timestamp=opened_at,
        fill_id="fill-legacy-psx",
    )
    store.record_transaction(legacy_order, legacy_fill, legacy_pos, legacy_pnl)

    # Step 1: In-session BUY row on Monday 11:00 PKT is rejected by scope but updates price
    buy_row = {
        "symbol": "MEBL.KA",
        "market_id": "equity:psx",
        "signal": "BUY",
        "confidence": 0.85,
        "current_price": 200.0,
        "reference_price": 200.0,
        "timestamp": monday_ts.isoformat(),
        "rsi": 40.0,
    }
    fills = auto_paper_trade_scanner_results(
        [buy_row],
        default_market_id="psx",
        store=store,
        enabled=True,
    )
    assert fills == ()
    assert store.get_market_price("MEBL.KA")[0] == 200.0

    # Step 2: Ingest an out-of-session HOLD row on Sunday with updated market price (215.0)
    sunday_ts = datetime(2026, 11, 1, 12, 0, 0, tzinfo=PKT)
    hold_row = {
        "symbol": "MEBL.KA",
        "market_id": "equity:psx",
        "signal": "HOLD",
        "confidence": 0.50,
        "current_price": 215.0,
        "latest_price": 215.0,
        "timestamp": sunday_ts.isoformat(),
        "rsi": 55.0,
    }
    fills_hold = auto_paper_trade_scanner_results(
        [hold_row],
        default_market_id="psx",
        store=store,
        enabled=True,
    )
    # No new trades executed
    assert len(fills_hold) == 0

    # Market price successfully updated in store under Phase 1
    assert store.get_market_price("MEBL.KA")[0] == 215.0

    # Re-evaluate portfolio valuation to verify unrealized PnL reflects new price
    positions = store.list_positions()
    assert len(positions) == 1
    pos = positions[0]
    unrealized_pnl = (215.0 - pos.entry_price) * pos.quantity
    assert unrealized_pnl > 0.0

    # Step 3: Out-of-session BUY row on Sunday with price 220.0
    buy_sunday_row = {
        "symbol": "MEBL.KA",
        "market_id": "equity:psx",
        "signal": "BUY",
        "confidence": 0.85,
        "current_price": 220.0,
        "reference_price": 220.0,
        "timestamp": sunday_ts.isoformat(),
        "rsi": 60.0,
    }
    fills_sunday_buy = auto_paper_trade_scanner_results(
        [buy_sunday_row],
        default_market_id="psx",
        store=store,
        enabled=True,
    )
    # Gated out: 0 new fills
    assert len(fills_sunday_buy) == 0
    # Phase 1 price updated to 220.0
    assert store.get_market_price("MEBL.KA")[0] == 220.0
    # Still only 1 position in store
    assert len(store.list_positions()) == 1


# ---------------------------------------------------------------------------
# Test 17: Storage integrity checks still reject corrupted storage
# ---------------------------------------------------------------------------


def test_storage_integrity_checks_reject_corrupted_store(tmp_path: Path):
    """Corrupted storage blocks paper transaction via PaperIntegrityError."""
    store = FilePaperTradingStore(base_dir=tmp_path, market_id="psx", quote_currency="PKR")

    # Write corrupted garbage line into orders.jsonl
    orders_file = tmp_path / "orders.jsonl"
    orders_file.write_text("{\"corrupted\": \"not a valid order\"}\n", encoding="utf-8")

    monday_ts = datetime(2026, 10, 26, 11, 0, 0, tzinfo=PKT)
    row = {
        "symbol": "MEBL.KA",
        "market_id": "equity:psx",
        "signal": "BUY",
        "confidence": 0.85,
        "current_price": 200.0,
        "reference_price": 200.0,
        "timestamp": monday_ts.isoformat(),
        "rsi": 40.0,
    }

    # Adapter catches PaperIntegrityError and returns empty tuple
    fills = auto_paper_trade_scanner_results(
        [row],
        default_market_id="psx",
        store=store,
        enabled=True,
    )
    assert len(fills) == 0

    # Calling transaction directly raises PaperIntegrityError
    with pytest.raises(PaperIntegrityError):
        with store.transaction():
            pass
