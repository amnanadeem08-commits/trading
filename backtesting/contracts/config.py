"""Backtest configuration contract."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from models.common import PlatformModel


class BacktestConfig(PlatformModel):
    """Deterministic simulation parameters for a backtest run."""

    slippage_bps: float = Field(ge=0.0, default=5.0)
    commission_bps: float = Field(ge=0.0, default=10.0)
    spread_bps: float = Field(ge=0.0, default=2.0)
    initial_cash: float = Field(gt=0.0, default=100_000.0)
    default_quantity: float = Field(gt=0.0, default=1.0)
    min_bars_for_signal: int = Field(ge=1, default=35)
    stop_loss_pct: float = Field(gt=0.0, lt=1.0, default=0.02)
    take_profit_pct: float = Field(gt=0.0, lt=1.0, default=0.04)
    require_risk_approval: bool = True
    force_reject_bar_indices: frozenset[int] = Field(default_factory=frozenset)
    seed: str = Field(min_length=1, default="backtest-v1")
    fill_timing: Literal["next_bar_open", "same_bar_close"] = Field(
        default="next_bar_open",
        description="Execution timing: 'next_bar_open' fills at next candle open; 'same_bar_close' fills on same bar close.",
    )
    enforce_cash_limits: bool = Field(
        default=True,
        description="Whether to block trades when cash balance is insufficient.",
    )
    enforce_psx_session: bool = Field(
        default=True,
        description="Whether to enforce PSX session hours (09:30-15:30 PKT) and disallow naked short selling.",
    )
    enforce_gap_slippage: bool = Field(
        default=True,
        description="Whether stop-loss orders fill at candle.open if market gapped past stop price.",
    )
    max_volume_pct: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Max order size as fraction of bar volume (participation limit).",
    )
