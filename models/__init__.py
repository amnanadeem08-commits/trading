"""Shared typed domain contracts. Market-agnostic. No business logic."""

from models.common import PlatformError, ReproducibilityKey, UTCDateTime, VersionInfo
from models.decision import DecisionState, TradingDecision
from models.events import (
    AuditRecord,
    DecisionCreatedEvent,
    DomainEvent,
    OutcomeCapturedEvent,
    PredictionCreatedEvent,
    RiskEvaluatedEvent,
    ValidationCompletedEvent,
)
from models.features import FeatureSet, FeatureSnapshot, IndicatorSnapshot, TechnicalProfile
from models.market import (
    CANONICAL_MARKET_CRYPTO_BINANCE,
    CANONICAL_MARKET_PMEX,
    CANONICAL_MARKET_PSX,
    CANONICAL_MARKETS,
    AssetClass,
    HealthStatus,
    MarketMetadata,
    NormalizedBar,
    NormalizedTicker,
    RawMarketRecord,
    Symbol,
    SymbolFilter,
    is_market_compatible,
    normalize_market_id,
)
from models.order import NormalizedOrder, OrderRequest, OrderSide, OrderStatus, OrderType
from models.portfolio import PortfolioState
from models.position import NormalizedAccount, NormalizedPosition
from models.prediction import LLMInsight, MLPrediction, StatisticalSignal
from models.risk import RiskAssessment, RiskVerdict, RiskVerdictStatus
from models.signal import ExplainableSignal, InvalidationRule, Provenance
from models.validation import ValidationOutcome

__all__ = [
    "CANONICAL_MARKET_CRYPTO_BINANCE",
    "CANONICAL_MARKET_PMEX",
    "CANONICAL_MARKET_PSX",
    "CANONICAL_MARKETS",
    "AssetClass",
    "AuditRecord",
    "DecisionCreatedEvent",
    "DecisionState",
    "DomainEvent",
    "ExplainableSignal",
    "FeatureSet",
    "FeatureSnapshot",
    "HealthStatus",
    "IndicatorSnapshot",
    "InvalidationRule",
    "LLMInsight",
    "MLPrediction",
    "MarketMetadata",
    "NormalizedAccount",
    "NormalizedBar",
    "NormalizedOrder",
    "NormalizedPosition",
    "NormalizedTicker",
    "OrderRequest",
    "OrderSide",
    "OrderStatus",
    "OrderType",
    "OutcomeCapturedEvent",
    "PlatformError",
    "PortfolioState",
    "PredictionCreatedEvent",
    "Provenance",
    "RawMarketRecord",
    "ReproducibilityKey",
    "RiskAssessment",
    "RiskEvaluatedEvent",
    "RiskVerdict",
    "RiskVerdictStatus",
    "StatisticalSignal",
    "Symbol",
    "SymbolFilter",
    "TechnicalProfile",
    "TradingDecision",
    "UTCDateTime",
    "ValidationCompletedEvent",
    "ValidationOutcome",
    "VersionInfo",
    "is_market_compatible",
    "normalize_market_id",
]
