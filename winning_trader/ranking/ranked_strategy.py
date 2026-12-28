"""Ranked strategy candidate DTO."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from models.common import PlatformModel


class RankedStrategy(PlatformModel):
    """Ranked strategy candidate with multi-factor scoring breakdown."""

    strategy_id: str = Field(min_length=1)
    strategy_name: str = Field(min_length=1)
    composite_score: float = Field(ge=0.0, le=1.0)
    component_scores: dict[str, float] = Field(default_factory=dict)
    is_approved: bool = True
    rejection_reason: str | None = None
    rank: int = 1
    metadata: dict[str, Any] = Field(default_factory=dict)
