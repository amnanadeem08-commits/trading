"""PMEX dashboard presentation helpers."""

from __future__ import annotations

import pandas as pd

PMEX_PROXY_WARNING = (
    "PMEX analysis uses Yahoo continuous futures proxies for technical research only. "
    "PMEX contract month, expiry, lot size, and tick size remain unavailable unless "
    "verified from a real PMEX source."
)

PMEX_DASHBOARD_COLUMNS = (
    "symbol",
    "underlying",
    "provider_symbol",
    "signal",
    "confidence",
    "score",
    "latest_price",
    "volatility_status",
    "proxy_contract_status",
    "metadata_coverage",
    "provider_status",
    "reasoning",
    "evidence_summary",
)


def build_pmex_status_counts(df: pd.DataFrame) -> dict[str, int]:
    """Return compact PMEX scanner status counts for dashboard badges."""
    if df.empty or "status" not in df.columns:
        return {
            "analyzed": 0,
            "ok": 0,
            "insufficient_data": 0,
            "empty_history": 0,
            "provider_error": 0,
        }
    counts = df["status"].fillna("unknown").value_counts()
    return {
        "analyzed": int(len(df)),
        "ok": int(counts.get("ok", 0)),
        "insufficient_data": int(counts.get("insufficient_data", 0)),
        "empty_history": int(counts.get("empty_history", 0)),
        "provider_error": int(counts.get("provider_error", 0)),
    }
