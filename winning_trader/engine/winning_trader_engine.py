"""Central orchestrator for the Winning Trader Strategy Engine."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import hashlib
import logging
from typing import Any
import uuid

import pandas as pd

from market_data.models.candle import Candle
from models.common import utc_now
from models.decision import DecisionState
from models.market import normalize_market_id
from models.prediction import SignalDirection
from prediction_validation.contracts.prediction import PredictionRecord
from strategy_builder.contracts import PositionContext, ProtectionKind, StrategyDefinition, StrategyOutcome
from strategy_builder.evaluation.evaluator import StrategyEvaluator
from winning_trader.contracts.decision import WTSEDecision
from winning_trader.exceptions import WinningTraderError
from winning_trader.ml.ml_provider_stub import MLProviderStub
from winning_trader.nlp.nlp_provider_stub import NLPProviderStub
from winning_trader.ranking.ranked_strategy import RankedStrategy
from winning_trader.ranking.ranker import StrategyRanker
from winning_trader.regime.detector import RegimeDetector
from winning_trader.regime.regime_state import MarketRegime
from winning_trader.reporting.prediction_logging import log_wtse_directional_predictions
from winning_trader.risk.wtse_risk_engine import WTSERiskEngine
from winning_trader.routing.regime_router import RegimeRouter

logger = logging.getLogger(__name__)


def _normalize_candles(
    raw_candles: Sequence[Candle | dict[str, Any]] | pd.DataFrame,
    symbol_id: str,
    market_id: str,
) -> tuple[Candle, ...]:
    """Convert input candles into an ordered sequence of Candle objects."""
    if isinstance(raw_candles, pd.DataFrame):
        from market_data.adapters.connector_candle_adapter import dataframe_to_candles

        return dataframe_to_candles(raw_candles, symbol_id=symbol_id, market_id=market_id)

    candles: list[Candle] = []
    for c in raw_candles:
        if isinstance(c, Candle):
            candles.append(c)
        elif isinstance(c, dict):
            ts = c.get("timestamp")
            if isinstance(ts, str):
                ts = datetime.fromisoformat(ts)
            elif ts is None:
                ts = datetime.now(UTC)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)

            candles.append(
                Candle(
                    record_id=f"{market_id}:{symbol_id}:{ts.strftime('%Y%m%dT%H%M%SZ')}:{len(candles)}",
                    dataset_id=market_id,
                    symbol_id=symbol_id,
                    timestamp=ts,
                    open=float(c.get("open", c.get("close", 0.0))),
                    high=float(c.get("high", c.get("close", 0.0))),
                    low=float(c.get("low", c.get("close", 0.0))),
                    close=float(c.get("close", 0.0)),
                    volume=float(c.get("volume", 0.0)),
                )
            )
    candles.sort(key=lambda x: x.timestamp)
    return tuple(candles)


class WinningTraderEngine:
    """Production orchestrator combining regime detection, strategy routing, risk gates, and ranking."""

    def __init__(
        self,
        *,
        regime_detector: RegimeDetector | None = None,
        regime_router: RegimeRouter | None = None,
        risk_engine: WTSERiskEngine | None = None,
        ranker: StrategyRanker | None = None,
        ml_provider: Any | None = None,
        nlp_provider: Any | None = None,
        prediction_store: Any | None = None,
        strategies: Sequence[StrategyDefinition] | None = None,
    ) -> None:
        self.regime_detector = regime_detector or RegimeDetector()
        self.regime_router = regime_router or RegimeRouter()
        self.risk_engine = risk_engine or WTSERiskEngine()
        self.ranker = ranker or StrategyRanker()
        self.ml_provider = ml_provider or MLProviderStub()
        self.nlp_provider = nlp_provider or NLPProviderStub()
        self.prediction_store = prediction_store
        self.evaluator = StrategyEvaluator()

        self._strategies: dict[str, StrategyDefinition] = {}
        if strategies:
            for s in strategies:
                self.register_strategy(s)

    def register_strategy(
        self,
        strategy: StrategyDefinition,
        regimes: Sequence[MarketRegime | str] | None = None,
    ) -> None:
        """Register a strategy and its suitable regimes."""
        self._strategies[strategy.strategy_id] = strategy
        if regimes:
            self.regime_router.register_suitability(strategy.strategy_id, regimes)
            self.regime_router.register_suitability(strategy.name, regimes)

    @property
    def strategies(self) -> tuple[StrategyDefinition, ...]:
        """Return registered strategies as an immutable tuple."""
        return tuple(self._strategies.values())

    def analyze(
        self,
        *,
        symbol: str,
        market: str,
        candles: Sequence[Candle | dict[str, Any]] | pd.DataFrame,
        timeframe: str = "1h",
        as_of: datetime | None = None,
        headlines: Sequence[str] | None = None,
        available_capital: float = 10000.0,
        portfolio_value: float | None = None,
        existing_exposure: float = 0.0,
        current_position: Any | None = None,
        fee_pct: float | None = None,
        slippage_pct: float | None = None,
        spread_pct: float | None = None,
        all_in_risk: bool = True,
    ) -> WTSEDecision:
        """Execute end-to-end strategy evaluation, risk validation, and decision emission."""
        try:
            return self._execute_analysis(
                symbol=symbol,
                market=market,
                candles=candles,
                timeframe=timeframe,
                as_of=as_of,
                headlines=headlines,
                available_capital=available_capital,
                portfolio_value=portfolio_value,
                existing_exposure=existing_exposure,
                current_position=current_position,
                fee_pct=fee_pct,
                slippage_pct=slippage_pct,
                spread_pct=spread_pct,
                all_in_risk=all_in_risk,
            )
        except Exception as exc:
            logger.exception("WinningTraderEngine encountered unhandled exception: %s", exc)
            return WTSEDecision(
                symbol=symbol,
                market=market,
                regime=MarketRegime.UNCERTAIN,
                decision_state=DecisionState.WAIT,
                explanation=f"Fail-closed decision due to engine exception: {exc}",
                data_quality_ok=False,
                confidence=0.0,
            )

    def _execute_analysis(
        self,
        *,
        symbol: str,
        market: str,
        candles: Sequence[Candle | dict[str, Any]] | pd.DataFrame,
        timeframe: str,
        as_of: datetime | None,
        headlines: Sequence[str] | None = None,
        available_capital: float,
        portfolio_value: float | None,
        existing_exposure: float,
        current_position: Any | None,
        fee_pct: float | None = None,
        slippage_pct: float | None = None,
        spread_pct: float | None = None,
        all_in_risk: bool = True,
    ) -> WTSEDecision:
        # Step 1: Normalize and validate input candles
        parsed_candles = _normalize_candles(candles, symbol_id=symbol, market_id=market)

        # Step 2: Detect Market Regime
        regime_assessment = self.regime_detector.detect(parsed_candles, as_of=as_of)
        ml_payload = self.ml_provider.predict(
            symbol=symbol,
            market=market,
            candles=parsed_candles,
            as_of=as_of,
        )
        nlp_payload = self.nlp_provider.analyze_sentiment(
            symbol=symbol,
            market=market,
            headlines=headlines,
            as_of=as_of,
        )

        if len(parsed_candles) < self.regime_detector.min_candles:
            return WTSEDecision(
                symbol=symbol,
                market=market,
                regime=regime_assessment.regime,
                decision_state=DecisionState.WAIT,
                explanation=regime_assessment.details,
                data_quality_ok=False,
                confidence=0.0,
                ml_status=ml_payload.status,
                nlp_status=nlp_payload.status,
                metadata={
                    "ml_prediction": ml_payload.model_dump(),
                    "nlp_sentiment": nlp_payload.model_dump(),
                },
            )

        current_price = float(parsed_candles[-1].close)
        current_bar_ts = parsed_candles[-1].timestamp

        # Step 3: Filter strategies eligible for the detected regime
        all_registered = list(self._strategies.values())
        eligible_strategies = self.regime_router.filter_eligible(
            all_registered, regime_assessment.regime
        )

        if not eligible_strategies:
            return WTSEDecision(
                symbol=symbol,
                market=market,
                timestamp=current_bar_ts,
                regime=regime_assessment.regime,
                decision_state=DecisionState.WAIT,
                explanation=(
                    f"No strategies registered or eligible for detected regime {regime_assessment.regime.value}. "
                    f"Registered count: {len(all_registered)}"
                ),
                data_quality_ok=True,
                confidence=0.0,
                ml_status=ml_payload.status,
                nlp_status=nlp_payload.status,
                metadata={
                    "ml_prediction": ml_payload.model_dump(),
                    "nlp_sentiment": nlp_payload.model_dump(),
                },
            )

        # Step 4: Evaluate each eligible strategy and prepare candidates
        candidates_to_rank: list[dict[str, Any]] = []
        eval_lookup: dict[str, Any] = {}
        risk_lookup: dict[str, Any] = {}

        for strategy in eligible_strategies:
            # Map position context if provided
            pos_context: PositionContext | None = None
            if current_position is not None:
                if isinstance(current_position, PositionContext):
                    pos_context = current_position
                else:
                    pos_context = PositionContext(
                        entry_price=float(getattr(current_position, "entry_price", current_price)),
                        quantity=float(getattr(current_position, "quantity", 1.0)),
                        highest_price=float(getattr(current_position, "highest_price", current_price)),
                    )

            # Evaluate strategy rules
            eval_res = self.evaluator.evaluate(
                strategy=strategy,
                candles=parsed_candles,
                market=market,
                timeframe=timeframe,
                position=pos_context,
            )
            eval_lookup[strategy.strategy_id] = eval_res

            # Calculate SL and TP distances from strategy protection rules
            sl_distance = self._calculate_sl_distance(strategy, current_price, eval_res.indicator_values)
            tp_distance = self._calculate_tp_distance(strategy, current_price, eval_res.indicator_values)

            # Determine prices based on outcome
            if eval_res.outcome == StrategyOutcome.BUY:
                sl_price = current_price - sl_distance
                tp_price = current_price + tp_distance
                is_directional = True
            elif eval_res.outcome == StrategyOutcome.SELL:
                sl_price = current_price + sl_distance
                tp_price = current_price - tp_distance
                is_directional = True
            else:
                sl_price = current_price - sl_distance
                tp_price = current_price + tp_distance
                is_directional = False

            # Run Risk Management
            if is_directional:
                risk_eval = self.risk_engine.evaluate_trade(
                    available_capital=available_capital,
                    entry_price=current_price,
                    stop_loss_price=sl_price,
                    take_profit_price=tp_price,
                    portfolio_value=portfolio_value,
                    existing_exposure=existing_exposure,
                    fee_pct=fee_pct,
                    slippage_pct=slippage_pct,
                    spread_pct=spread_pct,
                    all_in_risk=all_in_risk,
                )
            else:
                risk_eval = None

            risk_lookup[strategy.strategy_id] = risk_eval

            candidates_to_rank.append(
                {
                    "strategy_id": strategy.strategy_id,
                    "strategy_name": strategy.name,
                    "regime_compatible": True,
                    "reward_to_risk": risk_eval.reward_to_risk if risk_eval else 1.5,
                    "signal_confidence": 0.85 if (is_directional or eval_res.outcome == StrategyOutcome.EXIT) else 0.5,
                    "risk_approved": risk_eval.is_approved if risk_eval else True,
                    "risk_score": risk_eval.risk_score if risk_eval else 1.0,
                    "strategy_outcome": eval_res.outcome.value,
                    "ml_payload": ml_payload,
                    "nlp_payload": nlp_payload,
                    "metadata": {
                        "outcome": eval_res.outcome.value,
                        "triggered_rule_ids": list(eval_res.triggered_rule_ids),
                        "sl_price": sl_price,
                        "tp_price": tp_price,
                        "rejection_reasons": list(risk_eval.rejection_reasons) if risk_eval else [],
                    },
                }
            )

        # Step 5: Rank candidates
        ranked_candidates = self.ranker.rank(candidates_to_rank)

        # Step 6: Select the winning strategy
        winning_candidate: RankedStrategy | None = None
        for candidate in ranked_candidates:
            if candidate.is_approved:
                winning_candidate = candidate
                break

        if winning_candidate is None:
            # All candidates were rejected or below threshold
            top = ranked_candidates[0] if ranked_candidates else None
            top_reasons = (top.rejection_reason,) if top and top.rejection_reason else ()
            return WTSEDecision(
                symbol=symbol,
                market=market,
                timestamp=current_bar_ts,
                regime=regime_assessment.regime,
                decision_state=DecisionState.WAIT,
                risk_verdict="rejected",
                rejection_reasons=top_reasons,
                explanation=f"All eligible strategies were rejected or ranked below threshold. Top candidate: {top.strategy_name if top else 'None'}",
                data_quality_ok=True,
                ranked_candidates=ranked_candidates,
                ml_status=ml_payload.status,
                nlp_status=nlp_payload.status,
                metadata={
                    "ml_prediction": ml_payload.model_dump(),
                    "nlp_sentiment": nlp_payload.model_dump(),
                },
            )

        winning_eval = eval_lookup[winning_candidate.strategy_id]
        winning_risk = risk_lookup[winning_candidate.strategy_id]
        meta = winning_candidate.metadata

        # Map StrategyOutcome to DecisionState
        if winning_eval.outcome == StrategyOutcome.BUY:
            final_state = DecisionState.BUY
            explanation = f"Approved BUY recommendation from {winning_candidate.strategy_name} in {regime_assessment.regime.value} regime"
        elif winning_eval.outcome == StrategyOutcome.SELL:
            # Per safety rules: SELL signal = exit of existing position, NEVER short selling!
            if current_position is not None:
                final_state = DecisionState.SELL
                explanation = f"Approved SELL/EXIT recommendation from {winning_candidate.strategy_name} in {regime_assessment.regime.value} regime"
            else:
                final_state = DecisionState.HOLD
                explanation = f"SELL signal from {winning_candidate.strategy_name} bypassed: no active position to exit (short selling disabled)"
        elif winning_eval.outcome == StrategyOutcome.EXIT:
            final_state = DecisionState.FULL_EXIT
            explanation = f"Exit rule triggered by {winning_candidate.strategy_name}"
        else:
            final_state = DecisionState.HOLD
            explanation = f"Eligible strategy {winning_candidate.strategy_name} recommends HOLD under {regime_assessment.regime.value} regime"

        ts_str = current_bar_ts.isoformat() if current_bar_ts else "now"
        dec_seed = f"{market}|{symbol}|{ts_str}|{winning_candidate.strategy_id}"
        det_dec_id = f"wtse-{hashlib.sha256(dec_seed.encode()).hexdigest()[:12]}"

        decision = WTSEDecision(
            decision_id=det_dec_id,
            symbol=symbol,
            market=market,
            timestamp=current_bar_ts,
            regime=regime_assessment.regime,
            strategy_id=winning_candidate.strategy_id,
            strategy_name=winning_candidate.strategy_name,
            decision_state=final_state,
            entry_reference=current_price if final_state in {DecisionState.BUY, DecisionState.SELL, DecisionState.FULL_EXIT} else None,
            stop_loss_reference=meta.get("sl_price") if final_state in {DecisionState.BUY, DecisionState.SELL} else None,
            take_profit_reference=meta.get("tp_price") if final_state in {DecisionState.BUY, DecisionState.SELL} else None,
            reward_to_risk=winning_risk.reward_to_risk if winning_risk else None,
            position_size=winning_risk.position_size if winning_risk else None,
            confidence=winning_candidate.composite_score,
            risk_verdict="approved" if (winning_risk and winning_risk.is_approved) else "n/a",
            rejection_reasons=(),
            ml_status=ml_payload.status,
            nlp_status=nlp_payload.status,
            explanation=explanation,
            data_quality_ok=True,
            ranked_candidates=ranked_candidates,
            metadata={
                "regime_details": regime_assessment.details,
                "strategy_outcome": winning_eval.outcome.value,
                "triggered_rule_ids": list(winning_eval.triggered_rule_ids),
                "ml_prediction": ml_payload.model_dump(),
                "nlp_sentiment": nlp_payload.model_dump(),
            },
        )

        # Step 7: Record prediction to PredictionValidationStore if available
        if self.prediction_store is not None and final_state in {DecisionState.BUY, DecisionState.SELL}:
            self._record_to_prediction_store(decision, current_price, current_bar_ts, timeframe)

        return decision

    def _calculate_sl_distance(
        self,
        strategy: StrategyDefinition,
        current_price: float,
        indicator_values: dict[str, float],
    ) -> float:
        """Calculate stop-loss distance according to strategy protection rule."""
        rule = strategy.stop_loss_rule
        if rule.kind == ProtectionKind.PERCENTAGE:
            return current_price * rule.value
        if rule.kind == ProtectionKind.ATR_MULTIPLE and rule.indicator_id:
            atr = indicator_values.get(rule.indicator_id, current_price * 0.02)
            return atr * rule.value
        return current_price * 0.02

    def _calculate_tp_distance(
        self,
        strategy: StrategyDefinition,
        current_price: float,
        indicator_values: dict[str, float],
    ) -> float:
        """Calculate take-profit distance according to strategy protection rule."""
        rule = strategy.take_profit_rule
        if rule.kind == ProtectionKind.PERCENTAGE:
            return current_price * rule.value
        if rule.kind == ProtectionKind.ATR_MULTIPLE and rule.indicator_id:
            atr = indicator_values.get(rule.indicator_id, current_price * 0.02)
            return atr * rule.value
        return current_price * 0.04

    def _record_to_prediction_store(
        self,
        decision: WTSEDecision,
        current_price: float,
        predicted_at: datetime,
        timeframe: str,
    ) -> None:
        """Record directional decision into the prediction validation store."""
        if self.prediction_store is None:
            return
        try:
            log_wtse_directional_predictions(
                decision,
                store=self.prediction_store,
                timeframe=timeframe,
                reference_price=current_price,
            )
        except Exception as exc:
            logger.warning("Could not record WTSE prediction to store: %s", exc)
