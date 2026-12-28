"""Read-only Binance Spot portfolio synchronization and signal projection."""

from portfolio_sync.contracts import (
    PortfolioAuthenticationStatus,
    PortfolioHolding,
    PortfolioSignalRow,
    PortfolioSyncDiagnostics,
    PortfolioSyncResult,
    PortfolioWarning,
    PortfolioWarningCode,
)
from portfolio_sync.projection import (
    portfolio_rows_for_display,
    project_portfolio_signals,
)
from portfolio_sync.service import (
    PortfolioGateway,
    PortfolioSyncService,
    portfolio_stage_message,
    unavailable_result,
)
from portfolio_sync.tearsheet import (
    generate_portfolio_tearsheet_html,
    generate_portfolio_tearsheet_markdown,
)
from portfolio_sync.universe import stable_unique_symbols

__all__ = [
    "PortfolioAuthenticationStatus",
    "PortfolioGateway",
    "PortfolioHolding",
    "PortfolioSignalRow",
    "PortfolioSyncDiagnostics",
    "PortfolioSyncResult",
    "PortfolioSyncService",
    "PortfolioWarning",
    "PortfolioWarningCode",
    "generate_portfolio_tearsheet_html",
    "generate_portfolio_tearsheet_markdown",
    "portfolio_rows_for_display",
    "portfolio_stage_message",
    "project_portfolio_signals",
    "stable_unique_symbols",
    "unavailable_result",
]
