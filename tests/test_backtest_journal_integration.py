"""Tests for Backtester and Trade Journal functional integration (TASK-PROD-001C)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dashboard import (
    AVAILABLE_BACKTEST_DATASETS,
    load_paper_journal_data,
    resolve_strategy_definition,
    run_backtest_simulation,
)
from models.decision import DecisionSource, DecisionState
from paper_trading.contracts.fill import SimulatedFill
from paper_trading.contracts.journal import PaperJournalEntry, PaperJournalTradeState
from paper_trading.contracts.ledger import PnLLedgerEntry, PositionLedgerEntry, PositionStatus
from paper_trading.contracts.paper_order import PaperOrderRequest, PaperOrderSide
from paper_trading.contracts.paper_request import PaperSessionStatus
from paper_trading.storage.file_store import FilePaperTradingStore

if TYPE_CHECKING:
    from pathlib import Path


def test_available_backtest_datasets_configuration() -> None:
    """Verify supported backtest dataset definitions."""
    assert "BTC/USDT (Crypto Spot 1h)" in AVAILABLE_BACKTEST_DATASETS
    assert "ETH/USDT (Crypto Spot 1h)" in AVAILABLE_BACKTEST_DATASETS
    assert "SYS (PSX Equities)" in AVAILABLE_BACKTEST_DATASETS
    assert AVAILABLE_BACKTEST_DATASETS["BTC/USDT (Crypto Spot 1h)"]["path"].exists()
    assert AVAILABLE_BACKTEST_DATASETS["ETH/USDT (Crypto Spot 1h)"]["path"].exists()


def test_resolve_strategy_definitions() -> None:
    """Verify strategy resolver returns valid definitions and versions."""
    strat_none, ver = resolve_strategy_definition("RSI + MACD Baseline")
    assert strat_none is None
    assert ver == "1.0.0"

    strat_ema, ver = resolve_strategy_definition("EMA Crossover with RSI Confirmation")
    assert strat_ema is not None
    assert ver == "1.0.0"

    strat_bb, ver = resolve_strategy_definition("Bollinger Mean Reversion")
    assert strat_bb is not None
    assert ver == "1.0.0"

    strat_macd, ver = resolve_strategy_definition("MACD with Volume Confirmation")
    assert strat_macd is not None
    assert ver == "1.0.0"


def test_run_backtest_simulation_with_real_btc_dataset() -> None:
    """Verify BacktestRunner executes deterministically on real BTC/USDT historical data."""
    result, error = run_backtest_simulation(
        "BTC/USDT (Crypto Spot 1h)",
        "RSI + MACD Baseline",
        initial_cash=100_000.0,
        default_quantity=0.1,
    )
    assert error is None
    assert result is not None
    assert result.symbol_id == "BTC/USDT"
    assert result.summary.candles_processed == 2160
    assert result.summary.total_trades > 0
    assert len(result.trades) == result.summary.total_trades
    assert len(result.equity_curve) > 0
    assert result.summary.final_equity > 0


def test_run_backtest_simulation_with_strategies() -> None:
    """Verify BacktestRunner executes with custom StrategyDefinition profiles."""
    for strategy_name in (
        "EMA Crossover with RSI Confirmation",
        "Bollinger Mean Reversion",
        "MACD with Volume Confirmation",
    ):
        result, error = run_backtest_simulation(
            "BTC/USDT (Crypto Spot 1h)",
            strategy_name,
            initial_cash=100_000.0,
            default_quantity=0.1,
        )
        assert error is None
        assert result is not None
        assert result.summary.candles_processed == 2160


def test_run_backtest_simulation_missing_dataset_error() -> None:
    """Verify missing PSX dataset produces an informative, clear error message."""
    result, error = run_backtest_simulation(
        "SYS (PSX Equities)",
        "RSI + MACD Baseline",
    )
    assert result is None
    assert error is not None
    assert "Missing Historical Dataset" in error
    assert "SYS" in error


def test_run_backtest_simulation_invalid_dataset_key() -> None:
    """Verify unknown instrument key produces validation error."""
    result, error = run_backtest_simulation(
        "UNKNOWN/PAIR (NonExistent)",
        "RSI + MACD Baseline",
    )
    assert result is None
    assert error is not None
    assert "Unknown instrument dataset key" in error


def test_run_backtest_simulation_insufficient_bars() -> None:
    """Verify insufficient candle bars (< 35) produces a clean error without crashing."""
    result, error = run_backtest_simulation(
        "BTC/USDT (Crypto Spot 1h)",
        "RSI + MACD Baseline",
        max_bars=20,
    )
    assert result is None
    assert error is not None
    assert "Insufficient Data" in error


def test_load_paper_journal_data_non_existent_path(tmp_path: Path) -> None:
    """Verify load_paper_journal_data handles non-existent paths gracefully."""
    missing_dir = tmp_path / "does_not_exist"
    data = load_paper_journal_data(missing_dir)
    assert data["exists"] is False
    assert data["is_clean"] is True
    assert len(data["positions"]) == 0
    assert len(data["journal_entries"]) == 0
    assert not missing_dir.exists()  # Read-only: does not create directory


def test_load_paper_journal_data_empty_directory(tmp_path: Path) -> None:
    """Verify load_paper_journal_data handles empty existing directory."""
    empty_dir = tmp_path / "empty_paper"
    empty_dir.mkdir()
    data = load_paper_journal_data(empty_dir)
    assert data["exists"] is True
    assert data["is_clean"] is True
    assert len(data["positions"]) == 0
    assert len(data["open_positions"]) == 0
    assert len(data["pnl_entries"]) == 0
    assert len(data["journal_entries"]) == 0


def test_load_paper_journal_data_with_corrupt_records(tmp_path: Path) -> None:
    """Verify load_paper_journal_data captures corrupted records without crashing."""
    store_dir = tmp_path / "corrupt_store"
    store_dir.mkdir()
    journal_file = store_dir / "journal.jsonl"
    journal_file.write_text('{"bad_json": true\n', encoding="utf-8")

    data = load_paper_journal_data(store_dir)
    assert data["exists"] is True
    assert data["is_clean"] is False
    assert len(data["corrupted_records"]) == 1
    assert data["corrupted_records"][0].line_number == 1
    assert data["corrupted_records"][0].file_path.name == "journal.jsonl"


def test_load_paper_journal_data_with_valid_records(tmp_path: Path) -> None:
    """Verify load_paper_journal_data reads recorded positions and transactions."""
    store_dir = tmp_path / "valid_store"
    store = FilePaperTradingStore(base_dir=store_dir)

    now = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)
    order = PaperOrderRequest(
        request_id="ord-001",
        session_id="sess-001",
        signal_id="sig-001",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        quote_currency="USDT",
        side=PaperOrderSide.BUY,
        decision=DecisionState.BUY,
        decision_source=DecisionSource.STATISTICAL_ONLY,
        confidence=0.8,
        reference_price=64000.0,
        quantity=0.1,
        invalidation_condition="price_below_support",
        risk_exposure_impact="standard",
        prompt_version="1.0",
        feature_snapshot_version="1.0",
    )
    fill = SimulatedFill(
        fill_id="fill-001",
        trade_id="trade-001",
        session_id="sess-001",
        request_id="ord-001",
        signal_id="sig-001",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        quote_currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=0.1,
        reference_price=64000.0,
        fill_price=64000.0,
        slippage=0.0,
        commission=6.4,
        spread=0.0,
        notional=6400.0,
        filled_at=now,
    )
    position = PositionLedgerEntry(
        position_id="pos-001",
        symbol="BTC/USDT",
        market="crypto:binance",
        currency="USDT",
        side=PaperOrderSide.BUY,
        quantity=0.1,
        entry_price=64000.0,
        fill_price=64000.0,
        status=PositionStatus.OPEN,
        opened_at=now,
        fill_id="fill-001",
        trade_id="trade-001",
    )
    pnl = PnLLedgerEntry(
        trade_id="trade-001",
        position_id="pos-001",
        symbol="BTC/USDT",
        market="crypto:binance",
        currency="USDT",
        realized_pnl=-6.4,
        unrealized_pnl=0.0,
        commission=6.4,
        slippage=0.0,
        running_equity=99993.6,
        drawdown=0.0,
        timestamp=now,
        fill_id="fill-001",
    )
    journal = PaperJournalEntry(
        journal_id="j-001",
        session_id="sess-001",
        signal_id="sig-001",
        fill_id="fill-001",
        position_id="pos-001",
        trade_id="trade-001",
        symbol_id="BTC/USDT",
        market_id="crypto:binance",
        currency="USDT",
        timeframe="1h",
        direction=DecisionState.BUY,
        side=PaperOrderSide.BUY,
        trade_state=PaperJournalTradeState.OPEN,
        lifecycle_status="open",
        session_status=PaperSessionStatus.FILLED,
        risk_decision=DecisionState.BUY,
        recorded_at=now,
    )

    store.record_transaction(order, fill, position, pnl, [journal])

    # Now read with load_paper_journal_data
    data = load_paper_journal_data(store_dir)
    assert data["exists"] is True
    assert data["is_clean"] is True
    assert len(data["positions"]) == 1
    assert len(data["open_positions"]) == 1
    assert len(data["pnl_entries"]) == 1
    assert len(data["journal_entries"]) == 1
    assert data["positions"][0].symbol == "BTC/USDT"
    assert data["total_realized_pnl"] == -6.4
