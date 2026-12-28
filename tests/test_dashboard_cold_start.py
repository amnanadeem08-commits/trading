"""Automated tests for Dashboard Cold-Start Recovery and Workspace Navigation (TASK-PROD-001B)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

from dashboard import (
    PAGE_BACKTESTER,
    PAGE_JOURNAL,
    PAGE_PORTFOLIO,
    PAGE_RISK,
    PAGE_SCREENER,
    PAGE_WTSE,
    PAGES,
    configured_portfolio_diagnostics,
    latest_workbook,
    load_workbook,
    render_backtester_page,
    render_journal_page,
    render_portfolio_page,
    render_risk_page,
    render_screener_empty_state,
)


def test_navigation_constants_and_pages() -> None:
    """Verify that all six required workspaces are defined and distinct."""
    assert PAGE_SCREENER == "Market Screener"
    assert PAGE_PORTFOLIO == "Portfolio"
    assert PAGE_BACKTESTER == "Strategy Backtester"
    assert PAGE_JOURNAL == "Trade Journal"
    assert PAGE_RISK == "Volatility & Risk Intelligence"
    assert PAGE_WTSE == "Winning Trader Engine"
    assert PAGES == (
        PAGE_SCREENER,
        PAGE_PORTFOLIO,
        PAGE_BACKTESTER,
        PAGE_JOURNAL,
        PAGE_RISK,
        PAGE_WTSE,
    )
    assert len(set(PAGES)) == 6


def test_no_fatal_st_stop_in_dashboard_source() -> None:
    """Verify that fatal st.stop() calls have been eliminated from dashboard.py."""
    source = Path("dashboard.py").read_text(encoding="utf-8")
    assert "st.stop()" not in source, "dashboard.py should not use fatal st.stop() for flow control"


def test_cold_start_empty_directory_returns_none() -> None:
    """Verify latest_workbook returns None when outputs directory is empty."""
    with patch("dashboard.list_production_workbooks", return_value=[]):
        assert latest_workbook() is None
    # Also verify against actual repo state (which currently has empty outputs/production)
    assert latest_workbook() is None


def test_load_workbook_non_existent_file(tmp_path: Path) -> None:
    """Verify load_workbook returns empty dict without crashing on missing file."""
    res = load_workbook(tmp_path / "non_existent.xlsx")
    assert res == {}


def test_load_workbook_corrupted_file(tmp_path: Path) -> None:
    """Verify load_workbook fails gracefully on corrupted/zero-byte excel files."""
    corrupted_file = tmp_path / "corrupted.xlsx"
    corrupted_file.write_bytes(b"NOT_A_VALID_ZIP_OR_EXCEL_STREAM")
    res = load_workbook(corrupted_file)
    assert res == {}


def test_load_workbook_valid_excel(tmp_path: Path) -> None:
    """Verify load_workbook successfully loads valid sheets matching MARKET_SHEETS."""
    valid_file = tmp_path / "scan_valid.xlsx"
    with pd.ExcelWriter(valid_file, engine="openpyxl") as writer:
        pd.DataFrame([{"symbol": "BTC/USDT", "signal": "BUY"}]).to_excel(
            writer, sheet_name="Crypto", index=False
        )
        pd.DataFrame([{"symbol": "SYS", "signal": "HOLD"}]).to_excel(
            writer, sheet_name="PSX", index=False
        )
    loaded = load_workbook(valid_file)
    assert "crypto" in loaded
    assert "psx" in loaded
    assert len(loaded["crypto"]) == 1
    assert loaded["crypto"].iloc[0]["symbol"] == "BTC/USDT"


@patch("dashboard.st")
def test_render_screener_empty_state_executes(mock_st: MagicMock) -> None:
    """Verify that render_screener_empty_state renders guidance without halting."""
    mock_st.columns.side_effect = lambda spec: [
        MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))
    ]
    mock_st.expander.return_value.__enter__ = MagicMock()
    mock_st.expander.return_value.__exit__ = MagicMock()

    render_screener_empty_state()

    assert mock_st.markdown.called


@patch("dashboard.st")
def test_render_portfolio_page_executes(mock_st: MagicMock) -> None:
    """Verify that render_portfolio_page executes without errors."""
    mock_st.columns.side_effect = lambda spec: [
        MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))
    ]
    mock_st.expander.return_value.__enter__ = MagicMock()
    mock_st.expander.return_value.__exit__ = MagicMock()
    mock_st.button.return_value = False

    diag = configured_portfolio_diagnostics()
    render_portfolio_page(
        holdings=(),
        warnings=(),
        diagnostics=diag,
        rows=(),
        from_cache=False,
    )

    assert mock_st.markdown.called


@patch("dashboard.st")
def test_render_backtester_page_executes(mock_st: MagicMock) -> None:
    """Verify that render_backtester_page executes cleanly with UI controls."""
    mock_st.columns.side_effect = lambda spec: [
        MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))
    ]
    mock_st.expander.return_value.__enter__ = MagicMock()
    mock_st.expander.return_value.__exit__ = MagicMock()
    mock_st.button.return_value = False

    render_backtester_page()

    assert mock_st.markdown.called
    assert mock_st.info.called
    assert mock_st.selectbox.called


@patch("dashboard.st")
def test_render_journal_page_executes(mock_st: MagicMock) -> None:
    """Verify that render_journal_page executes cleanly with virtual portfolio metrics."""
    mock_st.columns.side_effect = lambda spec: [
        MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))
    ]
    mock_st.tabs.side_effect = lambda spec: [MagicMock() for _ in range(len(spec))]
    mock_st.expander.return_value.__enter__ = MagicMock()
    mock_st.expander.return_value.__exit__ = MagicMock()
    mock_st.button.return_value = False

    render_journal_page()

    assert mock_st.markdown.called
    assert mock_st.info.called


@patch("dashboard.st")
def test_render_risk_page_executes(mock_st: MagicMock) -> None:
    """Verify that render_risk_page executes cleanly with research metrics."""
    mock_st.columns.side_effect = lambda spec: [
        MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))
    ]
    mock_st.selectbox.return_value = "BTC/USDT"

    render_risk_page()

    assert mock_st.markdown.called
    assert mock_st.info.called
