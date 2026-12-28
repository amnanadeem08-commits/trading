"""Decoupled prediction logging and calibrated probability attribution for WTSE.

TASK-WTSE-012:
- Separates directional prediction generation and validation persistence from paper execution.
- Extracts calibrated directional probabilities strictly from underlying forecast providers.
- Strictly forbids relabeling WTSEDecision.confidence or strategy composite scores as probabilities.
- Never fabricates predictions for WAIT decisions, UNCERTAIN regimes, or missing forecasts.
- Enforces multi-horizon determinism (1h, 4h, 24h) with immutable IDs: pred_wtse_{decision_id}_{horizon}.
- Guarantees store idempotency without duplicate historical entries.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any

from models.common import utc_now
from models.decision import DecisionState
from models.prediction import SignalDirection
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.store import PredictionValidationStore
from signal_engine.validation.prediction_bridge import (
    DEFAULT_VALIDATION_HORIZONS,
    HorizonConfig,
    parse_timeframe_to_timedelta,
)
from winning_trader.contracts.decision import WTSEDecision
from winning_trader.regime.regime_state import MarketRegime

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PredictionLoggingResult:
    """Structured report returned by log_wtse_directional_predictions."""

    decision_id: str
    symbol: str
    market: str
    decision_state: str
    logged: bool
    reason: str
    prediction_ids: tuple[str, ...] = ()
    calibrated_probability: float | None = None
    probability_provenance: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "symbol": self.symbol,
            "market": self.market,
            "decision_state": self.decision_state,
            "logged": self.logged,
            "reason": self.reason,
            "prediction_ids": list(self.prediction_ids),
            "calibrated_probability": self.calibrated_probability,
            "probability_provenance": self.probability_provenance,
        }


def extract_calibrated_probability(
    decision: WTSEDecision,
) -> tuple[float | None, str | None]:
    """Extract genuine calibrated directional probability and its provenance.

    Strict Safety Invariants:
    - NEVER fall back to WTSEDecision.confidence or strategy composite score.
    - Requires underlying ML prediction payload with status == AVAILABLE.
    - Direction must match decision_state (BUY -> BUY, SELL -> SELL).
    - Probability must be a valid float in [0.0, 1.0].
    - Returns (probability, provenance_string) if verified, else (None, rejection_reason).
    """
    if decision.decision_state not in {DecisionState.BUY, DecisionState.SELL}:
        return None, f"non_directional_state_{decision.decision_state.value}"

    ml_data = decision.metadata.get("ml_prediction")
    if ml_data is None:
        return None, "missing_ml_prediction_payload"

    # Handle dictionary representation or object
    if isinstance(ml_data, dict):
        status = ml_data.get("status")
        probs = ml_data.get("probabilities", {})
        model_name = ml_data.get("model_name", "unknown_model")
        model_version = ml_data.get("model_version", "0.0.0")
    else:
        status = getattr(ml_data, "status", None)
        if hasattr(status, "value"):
            status = status.value
        probs = getattr(ml_data, "probabilities", {})
        model_name = getattr(ml_data, "model_name", "unknown_model")
        model_version = getattr(ml_data, "model_version", "0.0.0")

    if str(status).upper() != "AVAILABLE":
        return None, f"ml_status_{status}"

    if not isinstance(probs, dict) or not probs:
        return None, "empty_probabilities_payload"

    target_key = "BUY" if decision.decision_state == DecisionState.BUY else "SELL"
    raw_prob = probs.get(target_key)
    if raw_prob is None:
        return None, f"missing_directional_probability_{target_key}"

    try:
        prob = float(raw_prob)
    except (ValueError, TypeError):
        return None, f"invalid_probability_type_{type(raw_prob).__name__}"

    if not (0.0 <= prob <= 1.0):
        return None, f"probability_out_of_range_{prob}"

    provenance = f"{model_name}:{model_version}:{target_key}"
    return prob, provenance


def log_wtse_directional_predictions(
    decision: WTSEDecision,
    *,
    store: PredictionValidationStore,
    horizons: Sequence[HorizonConfig] = DEFAULT_VALIDATION_HORIZONS,
    timeframe: str = "1h",
    reference_price: float | None = None,
) -> PredictionLoggingResult:
    """Record multi-horizon directional predictions to durable validation store.

    Guarantees:
    - Decoupled from paper-trade execution: logs even if execution is disabled, skipped, or rejected.
    - Zero fabrication: never logs predictions for WAIT or UNCERTAIN states.
    - Non-directional safety: never logs HOLD as BUY or SELL.
    - Calibrated probability discipline: consumes verified probabilities; rejects composite scores.
    - Multi-horizon determinism: emits 1h, 4h, 24h predictions with deterministic IDs.
    - Idempotency: re-running on the same decision is safe and does not produce duplicate records.
    """
    symbol = decision.symbol.strip()
    market = decision.market.strip().lower()

    # 1. Non-Fabrication Gate for WAIT or UNCERTAIN
    if decision.regime == MarketRegime.UNCERTAIN or decision.decision_state == DecisionState.WAIT:
        return PredictionLoggingResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            decision_state=decision.decision_state.value,
            logged=False,
            reason="SKIPPED_UNCERTAIN_OR_WAIT",
        )

    # 2. Directional Eligibility Gate (HOLD / EXIT are non-directional)
    if decision.decision_state not in {DecisionState.BUY, DecisionState.SELL}:
        return PredictionLoggingResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            decision_state=decision.decision_state.value,
            logged=False,
            reason=f"SKIPPED_NON_DIRECTIONAL_{decision.decision_state.value}",
        )

    # 3. Calibrated Directional Probability Extraction
    prob, provenance = extract_calibrated_probability(decision)
    if prob is None:
        logger.warning(
            "Rejected prediction logging for WTSE decision %s: %s",
            decision.decision_id,
            provenance,
        )
        return PredictionLoggingResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            decision_state=decision.decision_state.value,
            logged=False,
            reason=f"REJECTED_UNVERIFIED_PROBABILITY: {provenance}",
            probability_provenance=provenance,
        )

    # 4. Reference Price Extraction
    ref_price = reference_price if reference_price is not None else decision.entry_reference
    if ref_price is None or ref_price <= 0.0:
        logger.warning(
            "Rejected prediction logging for WTSE decision %s: missing positive reference price",
            decision.decision_id,
        )
        return PredictionLoggingResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            decision_state=decision.decision_state.value,
            logged=False,
            reason="REJECTED_MISSING_REFERENCE_PRICE",
            calibrated_probability=prob,
            probability_provenance=provenance,
        )

    direction = (
        SignalDirection.BUY if decision.decision_state == DecisionState.BUY else SignalDirection.SELL
    )

    bar_interval = parse_timeframe_to_timedelta(timeframe) or timedelta(hours=1)
    bar_seconds = bar_interval.total_seconds()

    target_price = (
        float(decision.take_profit_reference)
        if decision.take_profit_reference is not None and decision.take_profit_reference > 0
        else None
    )
    expected_move = (
        round((target_price - ref_price) / ref_price * 100.0, 4)
        if target_price is not None
        else None
    )

    model_ref = f"strategy_{decision.strategy_id}:{provenance}"

    logged_ids: list[str] = []

    for horizon in horizons:
        horizon_seconds = horizon.duration.total_seconds()
        bars = max(1, round(horizon_seconds / bar_seconds))
        validation_due_at = decision.timestamp + (bar_interval * bars)

        pred_id = f"pred_wtse_{decision.decision_id}_{horizon.tag}"

        # Idempotency check: if already recorded in store, preserve without re-appending
        try:
            existing = store.get_prediction(pred_id)
            if existing is not None:
                logged_ids.append(pred_id)
                continue
        except Exception:
            pass

        record = PredictionRecord(
            prediction_id=pred_id,
            signal_id=decision.decision_id,
            symbol_id=symbol,
            market_id=market,
            timeframe=timeframe,
            predicted_at=decision.timestamp,
            prediction_horizon_bars=bars,
            validation_due_at=validation_due_at,
            predicted_direction=direction,
            predicted_target=target_price,
            expected_move_pct=expected_move,
            confidence=prob,
            model_reference=model_ref,
            reference_price=ref_price,
            recorded_at=decision.timestamp,
        )

        try:
            store.record_prediction(record)
            logged_ids.append(pred_id)
        except Exception as exc:
            logger.error("Failed to append PredictionRecord %s to store: %s", pred_id, exc)

    return PredictionLoggingResult(
        decision_id=decision.decision_id,
        symbol=symbol,
        market=market,
        decision_state=decision.decision_state.value,
        logged=len(logged_ids) > 0,
        reason="LOGGED_DIRECTIONAL" if len(logged_ids) > 0 else "STORE_APPEND_ERROR",
        prediction_ids=tuple(logged_ids),
        calibrated_probability=prob,
        probability_provenance=provenance,
    )
