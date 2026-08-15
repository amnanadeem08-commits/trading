from __future__ import annotations

import pandas as pd
import pytest

import main
from core.llm_analyzer import AIRateLimitError


@pytest.fixture
def history() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": [100.0] * 30,
            "high": [101.0] * 30,
            "low": [99.0] * 30,
            "close": [100.0] * 30,
            "volume": [1_000.0] * 30,
        }
    )


def test_rate_limited_symbol_falls_back_and_scan_continues(
    monkeypatch: pytest.MonkeyPatch,
    history: pd.DataFrame,
) -> None:
    symbols = ["AAA/USDT", "BBB/USDT", "CCC/USDT"]
    fetched: list[str] = []

    def fake_get_symbols(market: str, *, symbols_override=None):
        assert market == "crypto"

        def fetch(symbol: str) -> pd.DataFrame:
            fetched.append(symbol)
            return history

        return list(symbols_override), fetch, 0.0

    def fake_analyze(symbol: str, *_args, **_kwargs):
        if symbol == "BBB/USDT":
            raise AIRateLimitError("OpenRouter rate limit after 3 attempts: 429", attempts=3)
        return {
            "symbol": symbol,
            "signal": "SELL",
            "confidence": "medium",
            "reasoning": "Model succeeded.",
            "fomo_fear_note": "Neutral.",
            "invalidation": "Break resistance.",
        }

    monkeypatch.setattr(main, "get_symbols_and_fetcher", fake_get_symbols)
    monkeypatch.setattr(main, "get_market_context", lambda _market: "neutral")
    monkeypatch.setattr(main, "analyze", fake_analyze)
    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)

    result = main.scan_market("crypto", symbols=symbols)

    assert fetched == symbols
    assert list(result["symbol"]) == symbols
    assert result["symbol"].is_unique
    fallback = result[result["symbol"] == "BBB/USDT"].iloc[0].to_dict()
    assert fallback["provider"] == "technical_rules"
    assert fallback["signal_source"] == "technical_rules"
    assert fallback["llm_status"] == "rate_limited"
    assert fallback["llm_used"] is False
    assert "temporarily unavailable" in fallback["fomo_fear_note"].lower()
    successful = result[result["symbol"] != "BBB/USDT"]
    assert set(successful["signal"]) == {"SELL"}
    assert main.SIGNAL_ONLY is True
