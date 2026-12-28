"""Scanner signal mapper adapting legacy scanner result dictionaries to ExplainableSignal."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
import hashlib
import math
from typing import Any

from models.common import ReproducibilityKey, VersionInfo, utc_now
from models.decision import DecisionSource, DecisionState
from models.prediction import LLMInsight
from models.risk import RiskAssessment
from models.signal import ExplainableSignal, InvalidationRule, Provenance
from signal_engine.exceptions import ScannerMappingError

_TEXT_CONFIDENCE_MAP: dict[str, float] = {
    "high": 0.85,
    "medium": 0.65,
    "med": 0.65,
    "low": 0.40,
    "n/a": 0.0,
    "none": 0.0,
    "zero": 0.0,
}

_DECISION_MAP: dict[str, DecisionState] = {
    "buy": DecisionState.BUY,
    "long": DecisionState.BUY,
    "sell": DecisionState.SELL,
    "short": DecisionState.SELL,
    "hold": DecisionState.HOLD,
    "neutral": DecisionState.HOLD,
    "wait": DecisionState.WAIT,
    "ignore": DecisionState.IGNORE,
    "no_trade": DecisionState.IGNORE,
}

_KNOWN_TECHNICAL_INDICATORS: tuple[str, ...] = (
    "rsi",
    "macd",
    "macd_histogram",
    "macd_signal",
    "macd_crossover",
    "macd_state",
    "ema20",
    "ema50",
    "atr14",
    "volume_sma20",
    "volume_ratio",
    "volatility_pct",
    "price_change_24_candles_pct",
    "score",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "latest_price",
    "current_price",
    "last_close",
)

_REFERENCE_PRICE_CANDIDATES: tuple[str, ...] = (
    "reference_price",
    "latest_price",
    "current_price",
    "last_close",
    "close",
    "price",
    "entry_price",
)

_TARGET_PRICE_CANDIDATES: tuple[str, ...] = (
    "predicted_target",
    "target_price",
    "take_profit",
    "tp",
    "target",
)

_STOP_LOSS_PRICE_CANDIDATES: tuple[str, ...] = (
    "invalidation_price",
    "stop_loss",
    "stop_price",
    "sl",
    "stop_loss_price",
)

_EXPECTED_MOVE_CANDIDATES: tuple[str, ...] = (
    "expected_move_pct",
    "expected_move",
    "target_move_pct",
)


def parse_confidence(val: Any) -> float:
    """Parse confidence from numeric or text representation into a float in [0.0, 1.0]."""
    if val is None:
        raise ScannerMappingError("confidence value cannot be None")

    if isinstance(val, (int, float)):
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            raise ScannerMappingError(f"confidence cannot be NaN or infinite: {val}")
        if 0.0 <= num <= 1.0:
            return round(num, 4)
        if 1.0 < num <= 100.0:
            return round(num / 100.0, 4)
        raise ScannerMappingError(f"confidence numeric value out of bounds: {val}")

    if isinstance(val, str):
        cleaned = val.strip().lower()
        if not cleaned:
            raise ScannerMappingError("confidence string cannot be empty")
        if cleaned.endswith("%"):
            cleaned = cleaned[:-1].strip()
        try:
            num = float(cleaned)
            if math.isnan(num) or math.isinf(num):
                raise ScannerMappingError(f"confidence cannot be NaN or infinite: {val}")
            if 0.0 <= num <= 1.0:
                return round(num, 4)
            if 1.0 < num <= 100.0:
                return round(num / 100.0, 4)
            raise ScannerMappingError(f"confidence numeric value out of bounds: {val}")
        except ValueError:
            if cleaned in _TEXT_CONFIDENCE_MAP:
                return _TEXT_CONFIDENCE_MAP[cleaned]
            raise ScannerMappingError(f"Unsupported confidence text label: {val!r}")

    raise ScannerMappingError(f"Unsupported confidence type {type(val).__name__}: {val!r}")


def parse_decision(val: Any) -> DecisionState:
    """Parse decision/signal state into a DecisionState enum."""
    if val is None:
        raise ScannerMappingError("signal/decision cannot be None")
    if isinstance(val, DecisionState):
        return val
    if isinstance(val, str):
        cleaned = val.strip().lower()
        if cleaned in _DECISION_MAP:
            return _DECISION_MAP[cleaned]
        raise ScannerMappingError(f"Unsupported signal/decision value: {val!r}")
    raise ScannerMappingError(f"Unsupported signal/decision type {type(val).__name__}: {val!r}")


def parse_timestamp_utc(val: Any) -> datetime:
    """Parse timestamp into a strictly timezone-aware UTC datetime."""
    if val is None:
        raise ScannerMappingError("timestamp cannot be None")
    if isinstance(val, datetime):
        return val.replace(tzinfo=UTC) if val.tzinfo is None else val.astimezone(UTC)
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day, tzinfo=UTC)
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            raise ScannerMappingError(f"Invalid numeric timestamp: {val}")
        sec = val / 1000.0 if abs(val) >= 1e11 else float(val)
        return datetime.fromtimestamp(sec, tz=UTC)
    if isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            raise ScannerMappingError("timestamp string cannot be empty")
        try:
            dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
            return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        except ValueError:
            import pandas as pd
            parsed = pd.to_datetime(cleaned, utc=True)
            if pd.isna(parsed):
                raise ScannerMappingError(f"Failed to parse timestamp string: {val}")
            return parsed.to_pydatetime()
    if hasattr(val, "to_pydatetime"):
        dt = val.to_pydatetime()
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)

    raise ScannerMappingError(f"Unsupported timestamp type {type(val).__name__}: {val!r}")


def _extract_price(row: Mapping[str, Any], candidates: Sequence[str]) -> float | None:
    """Extract a positive price from candidate keys in row or nested technical mappings."""
    # Check top-level keys
    for key in candidates:
        if key in row and row[key] is not None:
            val = row[key]
            try:
                price = float(val)
                if math.isnan(price) or math.isinf(price):
                    raise ScannerMappingError(f"Invalid price value '{key}': {val}")
                if price <= 0.0:
                    raise ScannerMappingError(f"Price '{key}' must be positive: {price}")
                return price
            except (ValueError, TypeError) as exc:
                if isinstance(exc, ScannerMappingError):
                    raise
                continue

    # Check nested technical mappings
    for nested_key in ("technicals", "indicatorSnapshot", "indicators"):
        if nested_key in row and isinstance(row[nested_key], Mapping):
            nested = row[nested_key]
            for key in candidates:
                if key in nested and nested[key] is not None:
                    val = nested[key]
                    try:
                        price = float(val)
                        if math.isnan(price) or math.isinf(price):
                            raise ScannerMappingError(f"Invalid price value '{key}': {val}")
                        if price <= 0.0:
                            raise ScannerMappingError(f"Price '{key}' must be positive: {price}")
                        return price
                    except (ValueError, TypeError) as exc:
                        if isinstance(exc, ScannerMappingError):
                            raise
                        continue
    return None


def map_scanner_dict(
    row: Mapping[str, Any],
    *,
    default_market_id: str | None = None,
    fallback_created_at: datetime | None = None,
) -> ExplainableSignal:
    """Map a single legacy scanner result dictionary into an ExplainableSignal.

    Guarantees:
    - Pure function with zero mutation of the input row.
    - Deterministic output for identical input.
    - Never invents prices, confidence, direction, timestamps, or risk values.
    - Rejects missing, zero, negative, NaN, or out-of-bounds required values.
    - Preserves distinction between stop-loss/invalidation levels and take-profit targets.
    - Adheres to domain rule: directional BUY/SELL signals require confidence > 0.
    """
    if not isinstance(row, Mapping):
        raise ScannerMappingError(f"Input must be a Mapping, got {type(row).__name__}")

    # 1. Symbol
    raw_symbol = row.get("symbol") or row.get("symbol_id") or row.get("ticker") or row.get("instrument")
    if not raw_symbol or not str(raw_symbol).strip():
        raise ScannerMappingError("symbol is required and cannot be empty")
    symbol_id = str(raw_symbol).strip()

    # 2. Market ID
    raw_market = row.get("market_id") or row.get("market") or row.get("exchange") or default_market_id
    if not raw_market or not str(raw_market).strip():
        # Fallback heuristic based on symbol
        if symbol_id.endswith(".KA") or ".KA" in symbol_id:
            raw_market = "psx"
        elif "/" in symbol_id or symbol_id.endswith("USDT"):
            raw_market = "crypto:binance"
        else:
            raise ScannerMappingError("market_id is required and cannot be inferred")
    market_id = str(raw_market).strip()

    # 3. Decision / Direction
    raw_signal = row.get("signal") or row.get("decision") or row.get("direction")
    if raw_signal is None:
        raise ScannerMappingError("signal/direction is required")
    decision = parse_decision(raw_signal)

    # 4. Confidence
    raw_confidence = row.get("confidence")
    if raw_confidence is None:
        raw_confidence = row.get("confidence_score") or row.get("score")
    if raw_confidence is None:
        raise ScannerMappingError("confidence is required")
    confidence = parse_confidence(raw_confidence)

    # Validate directional confidence rule
    if decision in {DecisionState.BUY, DecisionState.SELL} and confidence <= 0.0:
        raise ScannerMappingError(
            f"Directional {decision.value} signals require confidence > 0.0, got {confidence}"
        )

    # 5. Reference Price
    reference_price = _extract_price(row, _REFERENCE_PRICE_CANDIDATES)
    if decision in {DecisionState.BUY, DecisionState.SELL} and reference_price is None:
        raise ScannerMappingError(
            f"Directional {decision.value} signal requires a positive reference price"
        )

    # 6. Timestamp
    raw_ts = (
        row.get("timestamp")
        or row.get("generated_at")
        or row.get("generatedAt")
        or row.get("created_at")
        or row.get("time")
        or row.get("date")
    )
    if raw_ts is None:
        if fallback_created_at is not None:
            created_at = parse_timestamp_utc(fallback_created_at)
        else:
            raise ScannerMappingError("timestamp is required in scanner row")
    else:
        created_at = parse_timestamp_utc(raw_ts)

    # 7. Invalidation and Stop Loss
    stop_loss_price = _extract_price(row, _STOP_LOSS_PRICE_CANDIDATES)
    raw_invalidation = row.get("invalidation") or row.get("invalidation_rule")
    if raw_invalidation and str(raw_invalidation).strip():
        invalidation_condition = str(raw_invalidation).strip()
    else:
        if decision == DecisionState.BUY:
            invalidation_condition = (
                f"Close below stop level {stop_loss_price} or momentum reversal"
                if stop_loss_price is not None
                else "Break below support or bearish momentum flip"
            )
        elif decision == DecisionState.SELL:
            invalidation_condition = (
                f"Close above stop level {stop_loss_price} or momentum reversal"
                if stop_loss_price is not None
                else "Break above resistance or bullish momentum flip"
            )
        else:
            invalidation_condition = "Await directional momentum confirmation"

    invalidation_rule = InvalidationRule(
        condition=invalidation_condition,
        price_level=stop_loss_price,
    )

    # 8. Indicators Used & Indicator Values
    indicator_values: dict[str, float | str | int | bool] = {}

    # Extract known technical indicators
    for ind in _KNOWN_TECHNICAL_INDICATORS:
        if ind in row and row[ind] is not None:
            val = row[ind]
            if isinstance(val, (int, float, bool, str)):
                if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                    continue
                indicator_values[ind] = val

    # Unpack nested technical dicts if present (e.g. indicatorSnapshot or technicals)
    for nested_key in ("indicatorSnapshot", "technicals", "indicators"):
        if nested_key in row and isinstance(row[nested_key], Mapping):
            for sub_k, sub_v in row[nested_key].items():
                if sub_v is not None and isinstance(sub_v, (int, float, bool, str)):
                    if isinstance(sub_v, float) and (math.isnan(sub_v) or math.isinf(sub_v)):
                        continue
                    indicator_values[str(sub_k)] = sub_v

    # Guarantee reference price in indicators if found
    if reference_price is not None:
        indicator_values["reference_price"] = reference_price
        if "close" not in indicator_values:
            indicator_values["close"] = reference_price

    # Take-profit targets (distinct from stop loss)
    target_price = _extract_price(row, _TARGET_PRICE_CANDIDATES)
    if target_price is not None:
        indicator_values["predicted_target"] = target_price

    # Expected move pct
    expected_move = _extract_price(row, _EXPECTED_MOVE_CANDIDATES)
    if expected_move is not None:
        indicator_values["expected_move_pct"] = expected_move

    if not indicator_values:
        raise ScannerMappingError("No valid technical indicators found in scanner row")

    indicators_used = tuple(sorted(indicator_values.keys()))

    # 9. Reasoning & Alternative Scenario
    raw_reasoning = row.get("reasoning")
    reasoning_text = (
        str(raw_reasoning).strip()
        if raw_reasoning and str(raw_reasoning).strip()
        else f"Scanner {decision.value} recommendation for {symbol_id}."
    )

    raw_alt = row.get("alternative_scenario")
    if raw_alt and str(raw_alt).strip():
        alternative_scenario = str(raw_alt).strip()
    else:
        fear_note = row.get("fomo_fear_note")
        if fear_note and str(fear_note).strip() and str(fear_note).strip().lower() != "n/a":
            alternative_scenario = f"Alternative: {str(fear_note).strip()}"
        else:
            alternative_scenario = f"Adverse move breaching {invalidation_condition}."

    # 10. Risk Assessment
    raw_risk = row.get("risk_assessment")
    if isinstance(raw_risk, RiskAssessment):
        risk_assessment = raw_risk
    elif isinstance(raw_risk, Mapping):
        risk_assessment = RiskAssessment(
            exposure_impact=str(raw_risk.get("exposure_impact") or "Standard scanner allocation"),
            margin_impact=str(raw_risk.get("margin_impact")) if raw_risk.get("margin_impact") else None,
            notes=str(raw_risk.get("notes")) if raw_risk.get("notes") else None,
        )
    else:
        exposure = str(row.get("exposure_impact") or "Standard scanner allocation")
        notes = str(row.get("fomo_fear_note") or row.get("risk_notes") or "")
        risk_assessment = RiskAssessment(
            exposure_impact=exposure,
            notes=notes if notes else None,
        )

    # 11. Provenance and Reproducibility
    provider_name = str(row.get("provider") or row.get("signal_source") or "scanner")
    model_name = str(row.get("model") or row.get("model_version") or "scanner_rules_v1")
    strategy_ver = str(row.get("strategy_version") or "1.0.0")
    prompt_ver = str(row.get("prompt_version") or "v1.0.0")
    snapshot_ver = str(row.get("feature_snapshot_version") or "snap_v1")
    schema_ver = str(row.get("schema_version") or "1.0.0")
    cfg_hash = str(row.get("config_hash") or "scanner_default_config")

    provenance = Provenance(
        market_id=market_id,
        connector_version=str(row.get("connector_version") or "1.0.0"),
        model_versions={provider_name: model_name},
        prompt_version=prompt_ver,
        strategy_version=strategy_ver,
        provider=provider_name,
        feature_snapshot_version=snapshot_ver,
    )

    reproducibility = ReproducibilityKey(
        feature_snapshot_version=snapshot_ver,
        model_version=model_name,
        prompt_version=prompt_ver,
        strategy_version=strategy_ver,
        schema_version=schema_ver,
        config_hash=cfg_hash,
    )

    # 12. Optional LLM Insight
    llm_insight = None
    if row.get("llm_used") is True or provider_name in {"anthropic", "gemini", "openrouter"}:
        fear_note = str(row.get("fomo_fear_note") or "Market context neutral.").strip()
        llm_insight = LLMInsight(
            reasoning=reasoning_text,
            alternative_scenario=alternative_scenario,
            fomo_fear_note=fear_note if fear_note else "None",
            provider=provider_name,
            model_name=model_name,
            prompt_version=VersionInfo(version_id=prompt_ver),
        )

    # 13. Deterministic Signal ID
    raw_id = row.get("signal_id") or row.get("id")
    if raw_id and str(raw_id).strip():
        signal_id = str(raw_id).strip()
    else:
        seed = f"{market_id}:{symbol_id}:{created_at.strftime('%Y%m%dT%H%M%SZ')}:{decision.value}"
        digest = hashlib.sha256(seed.encode()).hexdigest()[:16]
        clean_market = market_id.replace(":", "_").replace("/", "_")
        clean_sym = symbol_id.replace(":", "_").replace("/", "_")
        signal_id = f"sig_{clean_market}_{clean_sym}_{digest}"

    # 14. Decision Source
    decision_source = DecisionSource.STATISTICAL_ONLY

    return ExplainableSignal(
        signal_id=signal_id,
        symbol_id=symbol_id,
        market_id=market_id,
        decision=decision,
        decision_source=decision_source,
        indicators_used=indicators_used,
        indicator_values=indicator_values,
        ml_prediction=None,
        llm_insight=llm_insight,
        confidence=confidence,
        risk_assessment=risk_assessment,
        invalidation=invalidation_rule,
        alternative_scenario=alternative_scenario,
        provenance=provenance,
        reproducibility=reproducibility,
        created_at=created_at,
    )


def map_scanner_batch(
    rows: Iterable[Mapping[str, Any]],
    *,
    default_market_id: str | None = None,
    fallback_created_at: datetime | None = None,
    skip_invalid: bool = False,
) -> tuple[ExplainableSignal, ...]:
    """Map an iterable of scanner result dictionaries into ExplainableSignals.

    If skip_invalid is True, malformed rows are skipped rather than raising ScannerMappingError.
    """
    signals: list[ExplainableSignal] = []
    for row in rows:
        try:
            signal = map_scanner_dict(
                row,
                default_market_id=default_market_id,
                fallback_created_at=fallback_created_at,
            )
            signals.append(signal)
        except ScannerMappingError:
            if skip_invalid:
                continue
            raise
    return tuple(signals)
