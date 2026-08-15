from __future__ import annotations

import time

import pytest

import api.runtime as runtime
from api.snapshot_cache import SnapshotEnvelope


@pytest.fixture(autouse=True)
def reset_runtime_cache() -> None:
    runtime.reset_runtime_state()


@pytest.mark.unit
def test_binance_portfolio_snapshot_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_compute() -> dict[str, object]:
        calls["count"] += 1
        return {"status": "CONNECTED", "holdings": [], "warnings": [], "diagnostics": {}, "baseCurrency": "USDT", "snapshotAt": "2026-08-15T00:00:00+00:00", "totalValueUsdt": 1.0, "reserveUsdt": 0.0}

    monkeypatch.setattr(runtime, "_compute_binance_portfolio_snapshot", fake_compute)
    first = runtime.get_binance_portfolio_snapshot()
    second = runtime.get_binance_portfolio_snapshot()

    assert isinstance(first, SnapshotEnvelope)
    assert first.metadata.cached is False
    assert second.metadata.cached is True
    assert calls["count"] == 1


@pytest.mark.unit
def test_binance_signals_and_scanner_share_one_scan_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_scan(*, symbols=None, timeframe=None):
        calls["count"] += 1
        return {
            "timeframe": timeframe or "4h",
            "generatedAt": "2026-08-15T00:00:00+00:00",
            "rows": [
                {
                    "symbol": "BTC/USDT",
                    "signal": "BUY",
                    "confidence": "medium",
                    "reasoning": "Reason",
                    "invalidation": "Note",
                    "rsi": 55.0,
                    "macd_histogram": 1.0,
                    "atr14": 2.0,
                    "current_price": 60000.0,
                    "signal_source": "scanner",
                }
            ],
        }

    monkeypatch.setattr(runtime, "_compute_crypto_scan_snapshot", fake_scan)
    signals = runtime.get_binance_signals_payload()
    scanner = runtime.get_binance_scanner_payload()

    assert calls["count"] == 1
    assert signals.payload["signals"][0]["signal"] == "BUY"
    assert scanner.payload["results"][0]["symbol"] == "BTCUSDT"


@pytest.mark.unit
def test_psx_scanner_snapshot_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_compute(*, symbols=None):
        calls["count"] += 1
        return {"generatedAt": "2026-08-15T00:00:00+00:00", "results": [{"symbol": "MEBL", "status": "ok"}]}

    monkeypatch.setattr(runtime, "_compute_psx_scanner_payload", fake_compute)
    runtime.get_psx_scanner_payload()
    runtime.get_psx_scanner_payload()

    assert calls["count"] == 1


@pytest.mark.unit
def test_psx_fundamentals_snapshot_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_compute(*, symbols=None):
        calls["count"] += 1
        return {"generatedAt": "2026-08-15T00:00:00+00:00", "results": [{"symbol": "MEBL", "fundamental_classification": "strong"}]}

    monkeypatch.setattr(runtime, "_compute_psx_fundamentals_payload", fake_compute)
    runtime.get_psx_fundamentals_payload()
    runtime.get_psx_fundamentals_payload()

    assert calls["count"] == 1


@pytest.mark.unit
def test_psx_dividend_snapshot_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_compute(symbol: str):
        calls["count"] += 1
        return {"generatedAt": "2026-08-15T00:00:00+00:00", "symbol": symbol, "metrics": {"history_available": True}, "history": []}

    monkeypatch.setattr(runtime, "_compute_psx_dividend_payload", fake_compute)
    runtime.get_psx_dividend_payload("MEBL")
    runtime.get_psx_dividend_payload("MEBL")

    assert calls["count"] == 1


@pytest.mark.unit
def test_pmex_scanner_snapshot_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_compute(*, symbols=None):
        calls["count"] += 1
        return {"generatedAt": "2026-08-15T00:00:00+00:00", "results": [{"symbol": "GOLD", "metadata_coverage": "PROXY_ONLY"}]}

    monkeypatch.setattr(runtime, "_compute_pmex_scanner_payload", fake_compute)
    runtime.get_pmex_scanner_payload()
    runtime.get_pmex_scanner_payload()

    assert calls["count"] == 1


@pytest.mark.unit
def test_compound_reuses_cached_observed_context_but_recalculates(monkeypatch: pytest.MonkeyPatch) -> None:
    context_calls = {"count": 0}
    calc_calls = {"count": 0}

    class DummyObserved:
        def __init__(self) -> None:
            self.symbol = "MEBL"

    class DummyContext:
        def __init__(self) -> None:
            self.observed_data = DummyObserved()

    class DummyComparison:
        def model_dump(self, mode: str = "python") -> dict[str, object]:
            return {"kind": "comparison"}

    class DummyBundle:
        def __init__(self, sequence: int) -> None:
            self.sequence = sequence
        def model_dump(self, mode: str = "python") -> dict[str, object]:
            return {
                "symbol": "MEBL",
                "observed_data": {"symbol": "MEBL"},
                "scenario_results": [{"sequence": self.sequence}],
                "reinvestment_comparisons": [],
                "historical_simulation_available": False,
                "historical_simulation_note": "deferred",
            }

    def fake_context(symbol: str):
        context_calls["count"] += 1
        return DummyContext()

    def fake_bundle(request, *, context, technical_signal=None):
        calc_calls["count"] += 1
        return DummyBundle(calc_calls["count"])

    monkeypatch.setattr(runtime, "_compute_psx_compound_context", fake_context)
    monkeypatch.setattr(runtime, "analyze_psx_compound_bundle", fake_bundle)

    payload = {"symbol": "MEBL", "initialInvestmentPkr": 100000, "horizonYears": 5, "reinvestDividends": True}
    first = runtime.get_psx_compound_payload(payload)
    second = runtime.get_psx_compound_payload(payload)

    assert context_calls["count"] == 1
    assert calc_calls["count"] == 2
    assert first.metadata.cached is False
    assert second.metadata.cached is True
    assert first.payload["scenario_results"][0]["sequence"] == 1
    assert second.payload["scenario_results"][0]["sequence"] == 2
