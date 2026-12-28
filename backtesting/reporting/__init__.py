"""Backtest reporting and acceptance output."""

from __future__ import annotations

from backtesting.reporting.builder import build_backtest_report
from backtesting.reporting.serializer import (
    deserialize_backtest_report,
    serialize_backtest_report,
)
from backtesting.reporting.summary_text import format_backtest_summary_text
from backtesting.reporting.tearsheet import (
    generate_backtest_tearsheet_html,
    generate_backtest_tearsheet_markdown,
)

__all__ = [
    "build_backtest_report",
    "deserialize_backtest_report",
    "format_backtest_summary_text",
    "generate_backtest_tearsheet_html",
    "generate_backtest_tearsheet_markdown",
    "serialize_backtest_report",
]
