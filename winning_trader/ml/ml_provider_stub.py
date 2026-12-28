"""Explicit ML provider stub for TASK-WTSE-001."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from models.common import PlatformModel


class MLStatus(StrEnum):
    """Status of the machine learning inference provider."""

    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    DISABLED = "DISABLED"
    STALE = "STALE"


class MLPredictionPayload(PlatformModel):
    """Payload representing ML prediction outcome or unavailability."""

    status: MLStatus = MLStatus.UNAVAILABLE
    model_name: str = "stub_ml_provider"
    model_version: str = "0.0.0"
    direction: str | None = None
    confidence: float | None = None
    probabilities: dict[str, float] = Field(default_factory=dict)
    details: str = "Production ML inference wire-up is deferred to TASK-WTSE-002"
    latency_ms: float = 0.0


class MLProviderStub:
    """Safe fail-closed stub that returns UNAVAILABLE without fabricating predictions."""

    def __init__(self, *, status: MLStatus = MLStatus.UNAVAILABLE) -> None:
        self._status = status

    def predict(self, **_kwargs: Any) -> MLPredictionPayload:
        """Return safe unavailable prediction payload; never fabricate confidence scores."""
        return MLPredictionPayload(
            status=self._status,
            model_name="stub_ml_provider",
            model_version="0.0.0",
            direction=None,
            confidence=None,
            probabilities={},
            details="Production ML inference wire-up is deferred to TASK-WTSE-002",
        )
