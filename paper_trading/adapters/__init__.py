"""Paper trading adapters package."""

from __future__ import annotations

from paper_trading.adapters.scanner_paper_adapter import (
    auto_paper_trade_scanner_results,
    is_paper_trading_enabled,
)

__all__ = [
    "auto_paper_trade_scanner_results",
    "is_paper_trading_enabled",
]
