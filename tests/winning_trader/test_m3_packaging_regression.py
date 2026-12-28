"""M3 packaging regression tests: engine regular package and WTSE config parity."""
from __future__ import annotations

from pathlib import Path

import pytest

from winning_trader import WinningTraderEngine
from winning_trader.engine import WinningTraderEngine as EngineFromPackage


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_m3_engine_is_a_regular_package_with_init() -> None:
    init_file = _repo_root() / "winning_trader" / "engine" / "__init__.py"
    assert init_file.is_file()
    assert EngineFromPackage is WinningTraderEngine


def test_m3_winning_trader_config_is_loaded_for_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo_root()
    cfg = root / "config" / "winning_trader.yaml"
    assert cfg.is_file()
    monkeypatch.chdir(root)
    engine = WinningTraderEngine()
    assert engine.risk_engine.fee_pct == pytest.approx(0.001)
    assert engine.risk_engine.slippage_pct == pytest.approx(0.001)
    assert engine.risk_engine.default_risk_pct == pytest.approx(0.01)
    assert engine.risk_engine.max_exposure_per_asset_pct == pytest.approx(0.20)
