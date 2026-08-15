"""Unit tests for configuration system."""

from __future__ import annotations

import os

import pytest
from dotenv import dotenv_values

import config.settings as settings_module
from config.loader import load_yaml_config, merge_configs
from config.settings import _ENV_PATH, AppSettings, get_settings, reset_settings
from models.common import ConfigurationError


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> None:
    reset_settings()
    yield
    reset_settings()


@pytest.mark.unit
def test_load_indicators_yaml() -> None:
    data = load_yaml_config("indicators.yaml")
    assert data["indicators"]["rsi_period"] == 14


@pytest.mark.unit
def test_load_missing_yaml_raises() -> None:
    with pytest.raises(ConfigurationError):
        load_yaml_config("nonexistent.yaml")


@pytest.mark.unit
def test_merge_configs_deep_merge() -> None:
    merged = merge_configs(
        {"risk": {"registry_enabled": True}},
        {"risk": {"max_engines": 50}},
    )
    assert merged["risk"]["registry_enabled"] is True
    assert merged["risk"]["max_engines"] == 50


@pytest.mark.unit
def test_app_settings_from_sources() -> None:
    settings = AppSettings.from_sources()
    assert settings.indicators.rsi_period == 14
    assert settings.risk.registry_enabled is True
    assert settings.risk.validation_enabled is True
    assert settings.feature_flags.signal_only is True
    assert settings.feature_flags.live_trading_enabled is False
    assert settings.schema_version == "1.0.0"


@pytest.mark.unit
def test_get_settings_is_cached() -> None:
    first = get_settings()
    second = get_settings()
    assert first is second


@pytest.mark.unit
def test_project_env_resolves_from_repository_root() -> None:
    assert _ENV_PATH.resolve() == (settings_module._PROJECT_ROOT / ".env").resolve()


@pytest.mark.unit
def test_binance_credentials_load_without_printing_values() -> None:
    settings_module.load_project_env()
    key_loaded = bool(os.getenv("BINANCE_API_KEY", "").strip())
    secret_loaded = bool(os.getenv("BINANCE_API_SECRET", "").strip())
    assert key_loaded == secret_loaded


@pytest.mark.unit
def test_feature_flags_defaults_are_safe() -> None:
    settings = get_settings()
    assert settings.feature_flags.signal_only is True
    assert settings.feature_flags.live_trading_enabled is False
    assert settings.feature_flags.pmex_enabled is False
    assert settings.feature_flags.experimental_mode is False


@pytest.mark.unit
@pytest.mark.parametrize(
    "portfolio_payload",
    [
        ConfigurationError("missing portfolio config"),
        {"portfolio_sync": {"minimum_holding_usdt": "invalid"}},
    ],
)
def test_portfolio_settings_fall_back_when_yaml_is_missing_or_invalid(
    monkeypatch: pytest.MonkeyPatch,
    portfolio_payload: Exception | dict[str, object],
) -> None:
    original_loader = settings_module.load_yaml_config

    def fake_loader(filename: str) -> dict[str, object]:
        if filename != "portfolio_sync.yaml":
            return original_loader(filename)
        if isinstance(portfolio_payload, Exception):
            raise portfolio_payload
        return portfolio_payload

    monkeypatch.setattr(settings_module, "load_yaml_config", fake_loader)
    settings = AppSettings.from_sources()
    assert settings.portfolio_sync.portfolio_sync_enabled is False
    assert settings.portfolio_sync.enabled is False
    assert settings.portfolio_sync.minimum_holding_usdt == 1.0
    assert settings.portfolio_sync.quote_asset == "USDT"
    assert settings.portfolio_sync.timeout_milliseconds == 10_000
    assert settings.portfolio_sync.api_timeout_seconds == 10.0
    assert settings.portfolio_sync.sync_timeout_seconds == 30.0
    assert settings.portfolio_sync.cache_ttl_seconds == 300.0
    assert settings.portfolio_sync.max_retries == 1
    assert settings.portfolio_sync.asset_analysis_mapping == {"BNSOL": "SOL/USDT"}


def _write_env(path, values: dict[str, str | None]) -> None:
    lines = []
    for key, value in values.items():
        if value is None:
            continue
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _configure_binance_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    *,
    preexisting: dict[str, str] | None = None,
    bia: dict[str, str | None] | None = None,
    env: dict[str, str | None] | None = None,
    env_txt: dict[str, str | None] | None = None,
) -> None:
    monkeypatch.delenv("BINANCE_API_KEY", raising=False)
    monkeypatch.delenv("BINANCE_API_SECRET", raising=False)
    monkeypatch.setattr(settings_module, "_ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(settings_module, "_ENV_TXT_PATH", tmp_path / ".env.txt")
    monkeypatch.setattr(settings_module, "_BIA_ENV_PATH", tmp_path / "bia.env")
    monkeypatch.setattr(
        settings_module,
        "_PREEXISTING_BINANCE_ENV",
        {
            "BINANCE_API_KEY": str((preexisting or {}).get("BINANCE_API_KEY") or "").strip(),
            "BINANCE_API_SECRET": str((preexisting or {}).get("BINANCE_API_SECRET") or "").strip(),
        },
    )
    _write_env(settings_module._ENV_PATH, env or {})
    _write_env(settings_module._ENV_TXT_PATH, env_txt or {})
    _write_env(settings_module._BIA_ENV_PATH, bia or {})


@pytest.mark.unit
def test_binance_credentials_prefer_bia_env_over_legacy_env_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _configure_binance_env(
        monkeypatch,
        tmp_path,
        bia={
            "BINANCE_API_KEY": "bia-key",
            "BINANCE_API_SECRET": "bia-secret",
        },
        env_txt={
            "BINANCE_API_KEY": "legacy-key",
            "BINANCE_API_SECRET": "legacy-secret",
        },
    )

    settings_module.load_project_env()

    assert os.getenv("BINANCE_API_KEY") == "bia-key"
    assert os.getenv("BINANCE_API_SECRET") == "bia-secret"


@pytest.mark.unit
def test_preexisting_process_binance_credentials_win_over_bia_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _configure_binance_env(
        monkeypatch,
        tmp_path,
        preexisting={
            "BINANCE_API_KEY": "process-key",
            "BINANCE_API_SECRET": "process-secret",
        },
        bia={
            "BINANCE_API_KEY": "bia-key",
            "BINANCE_API_SECRET": "bia-secret",
        },
        env_txt={
            "BINANCE_API_KEY": "legacy-key",
            "BINANCE_API_SECRET": "legacy-secret",
        },
    )

    settings_module.load_project_env()

    assert os.getenv("BINANCE_API_KEY") == "process-key"
    assert os.getenv("BINANCE_API_SECRET") == "process-secret"


@pytest.mark.unit
def test_legacy_env_txt_binance_credentials_remain_fallback_when_bia_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _configure_binance_env(
        monkeypatch,
        tmp_path,
        env_txt={
            "BINANCE_API_KEY": "legacy-key",
            "BINANCE_API_SECRET": "legacy-secret",
        },
    )

    settings_module.load_project_env()

    assert os.getenv("BINANCE_API_KEY") == "legacy-key"
    assert os.getenv("BINANCE_API_SECRET") == "legacy-secret"


@pytest.mark.unit
def test_blank_binance_values_do_not_override_valid_values(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _configure_binance_env(
        monkeypatch,
        tmp_path,
        bia={
            "BINANCE_API_KEY": "   ",
            "BINANCE_API_SECRET": "",
        },
        env_txt={
            "BINANCE_API_KEY": "legacy-key",
            "BINANCE_API_SECRET": "legacy-secret",
        },
    )

    settings_module.load_project_env()

    assert os.getenv("BINANCE_API_KEY") == "legacy-key"
    assert os.getenv("BINANCE_API_SECRET") == "legacy-secret"
