from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthServices(BaseModel):
    api: Literal["ok", "error"]
    crypto: Literal["available", "unavailable"]
    psx: Literal["available", "unavailable"]
    pmex: Literal["available", "unavailable"]


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded", "error"]
    version: str
    timestamp: str
    services: HealthServices
    signal_only: bool
    live_trading_enabled: bool


class ErrorResponse(BaseModel):
    detail: str


class PortfolioWarningSchema(BaseModel):
    code: str
    message: str
    asset: str | None = None


class PortfolioHoldingSchema(BaseModel):
    asset: str
    normalizedAsset: str
    analysisSymbol: str
    quantity: float
    currentPrice: float
    currentValueUsdt: float
    holdingType: str
    isStableBalance: bool
    analysisExplanation: str | None = None


class PortfolioDiagnosticsSchema(BaseModel):
    credentialsConfigured: bool
    fetchBalanceExecuted: bool
    fetchBalanceSuccess: bool
    authenticationStatus: str
    nonZeroBalanceCount: int
    mappedAssetCount: int
    validMarketCount: int
    successfullyValuedCount: int
    aboveThresholdCount: int
    finalHoldingCount: int
    minimumHoldingUsdt: float


class BinancePortfolioResponse(BaseModel):
    status: Literal["CONNECTED", "NOT_CONFIGURED", "NO_HOLDINGS", "API_ERROR", "PARTIAL_VALUATION"]
    baseCurrency: Literal["USDT"] = "USDT"
    snapshotAt: str
    totalValueUsdt: float
    reserveUsdt: float
    holdings: list[PortfolioHoldingSchema] = Field(default_factory=list)
    warnings: list[PortfolioWarningSchema] = Field(default_factory=list)
    diagnostics: PortfolioDiagnosticsSchema


class IndicatorSnapshotSchema(BaseModel):
    rsi14: float | None = None
    macdHistogram: float | None = None
    atr14: float | None = None
    lastClose: float | None = None


class SignalEvidenceSchema(BaseModel):
    indicator: str
    timeframe: str
    value: float | None = None
    valueJson: dict[str, Any] | None = None
    isBullish: bool | None = None
    note: str


class BinanceSignalViewSchema(BaseModel):
    symbol: str
    timeframe: str
    status: str
    signal: str
    confidence: float
    generatedAt: str
    currentPrice: float | None = None
    reasons: list[str] = Field(default_factory=list)
    evidence: list[SignalEvidenceSchema] = Field(default_factory=list)
    indicatorSnapshot: IndicatorSnapshotSchema = Field(default_factory=IndicatorSnapshotSchema)
    insufficientDataReason: str | None = None
    isProxy: bool = False
    proxySymbol: str | None = None
    isStale: bool = False
    source: str


class BinanceSignalsResponse(BaseModel):
    timeframe: str
    generatedAt: str
    signals: list[BinanceSignalViewSchema] = Field(default_factory=list)


class BinanceSignalResponse(BaseModel):
    timeframe: str
    generatedAt: str
    signal: BinanceSignalViewSchema


class StrategySummarySchema(BaseModel):
    id: str
    code: str
    name: str
    enabled: bool = True


class ScannerResultSchema(BaseModel):
    symbol: str
    timeframe: str
    strategyId: str
    strategyCode: str
    strategyName: str
    signal: str
    confidence: float
    indicatorSummary: IndicatorSnapshotSchema = Field(default_factory=IndicatorSnapshotSchema)
    riskVerdict: str | None = None
    riskReasons: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    timestamp: str
    dataStatus: str
    isOpportunity: bool
    rankScore: float
    isProxy: bool = False
    proxySymbol: str | None = None


class BinanceScannerResponse(BaseModel):
    timeframe: str
    strategy: StrategySummarySchema
    supportedUniverse: list[str]
    scannedSymbols: list[str]
    generatedAt: str
    results: list[ScannerResultSchema] = Field(default_factory=list)


class PMEXBacktestRequestSchema(BaseModel):
    symbol: str
    lookbackDays: int = Field(default=365, ge=30, le=5000)


class PMEXInstrumentsResponse(BaseModel):
    instruments: list[dict[str, Any]] = Field(default_factory=list)
    issues: list[dict[str, Any]] = Field(default_factory=list)


class PMEXScannerResponse(BaseModel):
    generatedAt: str
    results: list[dict[str, Any]] = Field(default_factory=list)


class PSXScannerResponse(BaseModel):
    generatedAt: str
    results: list[dict[str, Any]] = Field(default_factory=list)


class PSXFundamentalsResponse(BaseModel):
    generatedAt: str
    results: list[dict[str, Any]] = Field(default_factory=list)


class PSXDividendResponse(BaseModel):
    generatedAt: str
    symbol: str
    metrics: dict[str, Any]
    history: list[dict[str, Any]] = Field(default_factory=list)


class PSXCompoundRequestBody(BaseModel):
    symbol: str
    initialInvestmentPkr: float = Field(gt=0)
    horizonYears: int = Field(ge=1, le=50)
    reinvestDividends: bool = True
    priceGrowthRate: float | None = None
    dividendGrowthRate: float | None = None
    annualAdditionalInvestmentPkr: float = Field(default=0.0, ge=0)
    contributionTiming: str = "end_of_year"
    dividendTaxRate: float | None = Field(default=None, ge=0, le=1)
    transactionCostRate: float | None = Field(default=None, ge=0, le=1)
    shareMode: str = "whole"
    scenarioName: str | None = None


class WTSEAnalyzeRequest(BaseModel):
    symbol: str
    market: str = "binance_spot"
    timeframe: str = "1h"
    available_capital: float = 100_000.0
    headlines: list[str] | None = None
    candles: list[dict[str, Any]] | None = None
    as_of: str | None = None
    paper_trade: bool = False
    auto_log_predictions: bool = False


class WTSERankedCandidateSchema(BaseModel):
    rank: int
    strategy_id: str
    strategy_name: str
    composite_score: float
    components: dict[str, float] = Field(default_factory=dict)
    outcome: str
    is_approved: bool
    rejection_reason: str | None = None


class WTSEDecisionResponse(BaseModel):
    decision_id: str
    symbol: str
    market: str
    timestamp: str
    regime: str
    decision_state: str
    strategy_id: str | None = None
    strategy_name: str | None = None
    entry_price: float | None = None
    stop_loss_reference: float | None = None
    take_profit_reference: float | None = None
    reward_to_risk: float | None = None
    position_size: float | None = None
    confidence: float
    risk_verdict: str
    rejection_reasons: list[str] = Field(default_factory=list)
    ml_status: str
    nlp_status: str
    explanation: str
    data_quality_ok: bool
    ranked_candidates: list[WTSERankedCandidateSchema] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    paper_trade: dict[str, Any] | None = None


class WTSEStrategyItemSchema(BaseModel):
    strategy_id: str
    name: str
    version: str
    market: str
    supported_timeframes: list[str] = Field(default_factory=list)
    regime_tags: list[str] = Field(default_factory=list)


class WTSEStrategiesResponse(BaseModel):
    generatedAt: str
    count: int
    strategies: list[WTSEStrategyItemSchema] = Field(default_factory=list)


class WTSEStatusResponse(BaseModel):
    status: str
    engine: str
    version: str
    registered_strategies_count: int
    ml_provider_status: str
    nlp_provider_status: str
    default_risk_limits: dict[str, Any] = Field(default_factory=dict)

