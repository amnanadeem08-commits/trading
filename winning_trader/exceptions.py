"""Exceptions for the Winning Trader Strategy Engine."""

from __future__ import annotations


class WinningTraderError(Exception):
    """Base exception for all Winning Trader Strategy Engine errors."""


class RegimeDetectionError(WinningTraderError):
    """Raised when regime detection fails unexpectedly."""


class RiskAssessmentError(WinningTraderError):
    """Raised when risk assessment cannot be computed."""


class StrategyRankingError(WinningTraderError):
    """Raised when strategy ranking encounters invalid configuration or scoring."""


class RoutingError(WinningTraderError):
    """Raised when strategy regime routing fails."""


class OrchestrationError(WinningTraderError):
    """Raised when top-level engine orchestration encounters an unrecoverable error."""
