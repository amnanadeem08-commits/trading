"""Regression tests for runtime names fixed in M3-P2."""
from __future__ import annotations

from typing import TYPE_CHECKING

from paper_trading.adapters.scanner_paper_adapter import auto_paper_trade_scanner_results
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.storage.file_store import FilePaperTradingStore

if TYPE_CHECKING:
    from pathlib import Path


def test_orchestrator_snapshot_default_timestamp_does_not_raise_name_error() -> None:
    orchestrator = PaperTradingOrchestrator()
    snapshot = orchestrator.get_portfolio_snapshot()
    assert snapshot.updated_at is not None


def test_scanner_psx_off_hours_branch_with_missing_timestamp(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path / "psx", market_id="psx", quote_currency="PKR")
    rows = [
        {
            "symbol": "OGDC",
            "market": "psx",
            "signal": "buy",
            "price": 100.0,
            "timestamp": None,
        }
    ]

    # The call must evaluate the PSX off-hours branch without NameError.
    result = auto_paper_trade_scanner_results(
        rows,
        default_market_id="psx",
        store=store,
        enabled=True,
    )
    assert isinstance(result, tuple)
