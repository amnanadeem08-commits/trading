"""Structured decision output contract for Winning Trader Strategy Engine."""

from __future__ import annotations

from typing import Any
import uuid

from pydantic import Field

from models.common import PlatformModel, UTCDateTime, utc_now
from models.decision import DecisionState
from winning_trader.ml.ml_provider_stub import MLStatus
from winning_trader.nlp.nlp_provider_stub import NLPStatus
from winning_trader.ranking.ranked_strategy import RankedStrategy
from winning_trader.regime.regime_state import MarketRegime


class WTSEDecision(PlatformModel):
    """Immutable, explainable, structured decision emitted by WinningTraderEngine."""

    decision_id: str = Field(default_factory=lambda: f"wtse-{uuid.uuid4().hex[:12]}")
    symbol: str = Field(min_length=1)
    market: str = Field(min_length=1)
    timestamp: UTCDateTime = Field(default_factory=utc_now)
    regime: MarketRegime
    strategy_id: str | None = None
    strategy_name: str | None = None
    decision_state: DecisionState
    entry_reference: float | None = None
    stop_loss_reference: float | None = None
    take_profit_reference: float | None = None
    reward_to_risk: float | None = None
    position_size: float | None = None
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    risk_verdict: str = "n/a"
    rejection_reasons: tuple[str, ...] = Field(default_factory=tuple)
    ml_status: MLStatus = MLStatus.UNAVAILABLE
    nlp_status: NLPStatus = NLPStatus.UNAVAILABLE
    explanation: str = Field(min_length=1)
    data_quality_ok: bool = True
    ranked_candidates: tuple[RankedStrategy, ...] = Field(default_factory=tuple)
    metadata: dict[str, Any] = Field(default_factory=dict)
