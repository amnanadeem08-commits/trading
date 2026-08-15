from __future__ import annotations

from types import SimpleNamespace

import pytest

from core import llm_analyzer as ai


class FakeRateLimitError(Exception):
    def __init__(self, *, retry_after: float | None = None):
        self.status_code = 429
        headers = {}
        if retry_after is not None:
            headers["Retry-After"] = str(retry_after)
        self.response = SimpleNamespace(status_code=429, headers=headers)
        self.message = "429 rate limit"

    def __str__(self) -> str:
        return self.message


class _Completions:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.calls = 0

    def create(self, **_kwargs):
        outcome = self.outcomes[self.calls]
        self.calls += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _Client:
    def __init__(self, outcomes):
        self.chat = SimpleNamespace(completions=_Completions(outcomes))


def _response(signal: str = "BUY"):
    content = (
        '{"signal":"%s","confidence":"medium","reasoning":"Momentum setup.",' % signal
        + '"fomo_fear_note":"Neutral.","invalidation":"Break support."}'
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        model="openai/gpt-oss-20b:free",
    )


@pytest.fixture
def _openrouter_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")


def test_openrouter_rate_limit_retries_with_retry_after_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
    _openrouter_env,
) -> None:
    sleeps: list[float] = []
    client = _Client([FakeRateLimitError(retry_after=7), _response("SELL")])
    monkeypatch.setattr(ai, "create_openrouter_client", lambda: client)
    monkeypatch.setattr(ai.time, "sleep", lambda seconds: sleeps.append(seconds))

    result = ai.analyze_with_openrouter("prompt")

    assert result["signal"] == "SELL"
    assert client.chat.completions.calls == 2
    assert sleeps == [7.0]


def test_openrouter_rate_limit_retries_are_bounded_then_raise_safe_error(
    monkeypatch: pytest.MonkeyPatch,
    _openrouter_env,
) -> None:
    sleeps: list[float] = []
    client = _Client([FakeRateLimitError(), FakeRateLimitError(), FakeRateLimitError()])
    monkeypatch.setattr(ai, "create_openrouter_client", lambda: client)
    monkeypatch.setattr(ai.time, "sleep", lambda seconds: sleeps.append(seconds))

    with pytest.raises(ai.AIRateLimitError) as exc_info:
        ai.analyze_with_openrouter("prompt")

    assert exc_info.value.attempts == ai.RATE_LIMIT_MAX_ATTEMPTS
    assert client.chat.completions.calls == ai.RATE_LIMIT_MAX_ATTEMPTS
    assert sleeps == [1.0, 2.0]
