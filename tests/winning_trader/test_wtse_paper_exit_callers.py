"""Caller regression tests: script and API pass ledger position into engine and handle full exits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import api.runtime as runtime
from market_data.models.candle import Candle
from models.decision import DecisionState
from paper_trading import (
    FilePaperTradingStore,
    reset_paper_journal_store,
    reset_paper_registry,
    reset_pnl_ledger,
    reset_position_ledger,
)
from prediction_validation.engine.file_store import FilePredictionValidationStore
from tests.winning_trader.test_wtse_paper_trading import _make_wtse_decision
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeStatus,
    auto_paper_trade_wtse_decision,
)

T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


class _FakeEngine:
    def __init__(self, decision):
        self.decision = decision
        self.current_positions: list[object] = []

    def analyze(self, **kwargs):
        self.current_positions.append(kwargs.get("current_position"))
        return self.decision


def _candles(count: int = 25) -> tuple[Candle, ...]:
    rows = []
    for i in range(count):
        ts = T0 + timedelta(hours=i)
        p = 100.0 + i * 0.1
        rows.append(
            Candle(
                record_id=f"c-{i}",
                dataset_id="crypto:binance",
                symbol_id="BTC/USDT",
                timestamp=ts,
                open=p,
                high=p + 1.0,
                low=p - 1.0,
                close=p,
                volume=100.0,
                sequence=i,
            )
        )
    return tuple(rows)


@pytest.fixture(autouse=True)
def _isolate_state():
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()
    yield
    reset_paper_registry()
    reset_position_ledger()
    reset_pnl_ledger()
    reset_paper_journal_store()


def test_forward_script_passes_ledger_position_and_closes_full_exit(tmp_path: Path):
    from scripts.run_wtse_forward_paper_trading import run_forward_campaign_batch

    store = FilePaperTradingStore(base_dir=tmp_path / "store", market_id="crypto:binance")
    buy = _make_wtse_decision(
        decision_id="dec-script-buy",
        market="binance_spot",
        symbol="BTC/USDT",
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0,
    )
    r_buy = auto_paper_trade_wtse_decision(buy, store=store, enabled=True)
    assert r_buy.status == WTSEPaperTradeStatus.FILLED
    open_pos = store.open_for_symbol("BTC/USDT", "binance_spot")
    assert open_pos is not None

    eval_as_of = T0 + timedelta(hours=30)
    exit_decision = _make_wtse_decision(
        decision_id="dec-script-exit",
        market="binance_spot",
        symbol="BTC/USDT",
        decision_state=DecisionState.FULL_EXIT,
        entry_reference=110.0,
        position_size=0.2,
        timestamp=eval_as_of,
    )
    fake_engine = _FakeEngine(exit_decision)
    report = run_forward_campaign_batch(
        symbols=["BTC/USDT"],
        market="binance_spot",
        timeframe="1h",
        available_capital=100_000.0,
        execute_paper_trades=True,
        auto_log_predictions=False,
        as_of=eval_as_of,
        paper_store=store,
        validation_store=FilePredictionValidationStore(base_dir=tmp_path / "validation"),
        candles_by_symbol={"BTC/USDT": _candles()},
        engine=fake_engine,
    )
    assert len(fake_engine.current_positions) == 1
    seen = fake_engine.current_positions[0]
    assert seen is not None
    assert seen.position_id == open_pos.position_id
    assert report.executed_trades == 1
    assert report.outcomes[0].paper_status == "FILLED"
    assert store.open_positions() == ()


def test_api_runtime_passes_ledger_position_and_closes_full_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("PAPER_TRADING_STORAGE_DIR", str(tmp_path))
    store = FilePaperTradingStore(
        base_dir=tmp_path / "binance_spot",
        market_id="binance_spot",
    )
    buy = _make_wtse_decision(
        decision_id="dec-api-buy",
        market="binance_spot",
        symbol="BTC/USDT",
        entry_reference=100.0,
        position_size=1.0,
        timestamp=T0,
    )
    r_buy = auto_paper_trade_wtse_decision(buy, store=store, enabled=True)
    assert r_buy.status == WTSEPaperTradeStatus.FILLED
    open_pos = store.open_for_symbol("BTC/USDT", "binance_spot")
    assert open_pos is not None

    eval_as_of = T0 + timedelta(hours=30)
    exit_decision = _make_wtse_decision(
        decision_id="dec-api-exit",
        market="binance_spot",
        symbol="BTC/USDT",
        decision_state=DecisionState.FULL_EXIT,
        entry_reference=110.0,
        position_size=0.2,
        timestamp=eval_as_of,
    )
    fake_engine = _FakeEngine(exit_decision)
    monkeypatch.setattr(runtime, "_SHARED_WTSE_ENGINE", fake_engine)
    payload = runtime.get_wtse_analyze_payload(
        {
            "symbol": "BTC/USDT",
            "market": "binance_spot",
            "timeframe": "1h",
            "as_of": eval_as_of.isoformat(),
            "paper_trade": True,
            "candles": [
                {
                    "timestamp": c.timestamp.isoformat(),
                    "open": c.open,
                    "high": c.high,
                    "low": c.low,
                    "close": c.close,
                    "volume": c.volume,
                }
                for c in _candles()
            ],
        }
    ).payload
    assert len(fake_engine.current_positions) == 1
    seen = fake_engine.current_positions[0]
    assert seen is not None
    assert seen.position_id == open_pos.position_id
    assert payload["paper_trade"]["status"] == "FILLED"
    assert payload["paper_trade"]["side"] == "SELL"
    store.reload()
    assert store.open_positions() == ()
