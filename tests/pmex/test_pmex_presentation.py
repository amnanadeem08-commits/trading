from __future__ import annotations

import pandas as pd

from pmex.presentation import PMEX_DASHBOARD_COLUMNS, PMEX_PROXY_WARNING, build_pmex_status_counts


def test_pmex_proxy_warning_and_dashboard_columns_stay_analysis_only() -> None:
    assert "technical research only" in PMEX_PROXY_WARNING
    assert "portfolio" not in " ".join(PMEX_DASHBOARD_COLUMNS).lower()
    assert "order" not in " ".join(PMEX_DASHBOARD_COLUMNS).lower()


def test_pmex_status_counts_are_dashboard_friendly() -> None:
    counts = build_pmex_status_counts(
        pd.DataFrame(
            [
                {"status": "ok"},
                {"status": "ok"},
                {"status": "provider_error"},
                {"status": "insufficient_data"},
                {"status": "empty_history"},
            ]
        )
    )

    assert counts == {
        "analyzed": 5,
        "ok": 2,
        "insufficient_data": 1,
        "empty_history": 1,
        "provider_error": 1,
    }
