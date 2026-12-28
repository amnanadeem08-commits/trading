"""Adapters for Winning Trader Strategy Engine."""

from __future__ import annotations

from winning_trader.adapters.backtesting import (
    WTSEBacktestAdapter,
    make_wtse_strategy_evaluator,
    wtse_decision_to_signal,
)
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeResult,
    WTSEPaperTradeStatus,
    WTSEPaperTradingAdapter,
    auto_paper_trade_wtse_decision,
    auto_paper_trade_wtse_decisions,
)

__all__ = [
    "WTSEBacktestAdapter",
    "WTSEPaperTradeResult",
    "WTSEPaperTradeStatus",
    "WTSEPaperTradingAdapter",
    "auto_paper_trade_wtse_decision",
    "auto_paper_trade_wtse_decisions",
    "make_wtse_strategy_evaluator",
    "wtse_decision_to_signal",
]
