"""Tests for WTSE Dashboard Integration (TASK-WTSE-003).

Follows the AST/source-based testing precedent in
tests/portfolio_sync/test_dashboard_layout.py to verify dashboard integration
without triggering optional connector dependencies (e.g. ccxt).
"""

from __future__ import annotations

import ast
from pathlib import Path
import pytest


def test_t08_dashboard_wtse_page_registered() -> None:
    """Test T08: PAGE_WTSE is defined and present in dashboard PAGES tuple."""
    source_path = Path("dashboard.py")
    assert source_path.exists(), "dashboard.py must exist in project root"
    source = source_path.read_text(encoding="utf-8")

    # Verify PAGE_WTSE declaration
    assert 'PAGE_WTSE = "Winning Trader Engine"' in source
    assert "PAGE_WTSE" in source

    # Verify render_wtse_page definition
    assert "def render_wtse_page() -> None:" in source

    # Parse AST to ensure clean syntax and structural integrity
    tree = ast.parse(source, filename="dashboard.py")
    defined_funcs = {
        node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
    }
    assert "render_wtse_page" in defined_funcs

    # Verify page navigation routing
    assert "elif active_page == PAGE_WTSE:" in source
    assert "render_wtse_page()" in source


def test_t09_dashboard_wtse_status_runtime_payload() -> None:
    """Test T09: Runtime payload used by dashboard conforms to expected status structure."""
    import api.runtime as api_runtime

    envelope = api_runtime.get_wtse_status_payload()
    payload = envelope.payload

    assert payload["status"] == "ready"
    assert payload["engine"] == "WinningTraderEngine"
    assert payload["registered_strategies_count"] >= 1
    assert payload["ml_provider_status"] in ("AVAILABLE", "UNAVAILABLE", "DISABLED")
    assert payload["nlp_provider_status"] in ("AVAILABLE", "NO_NEWS", "UNAVAILABLE")
    assert "default_risk_limits" in payload
