"""Unit tests for scanner signal mapper adapting legacy scanner results to ExplainableSignal."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta, timezone

import pytest

from models.decision import DecisionSource, DecisionState
from models.prediction import SignalDirection
from signal_engine.adapters.scanner_signal_mapper import (
    ScannerMappingError,
    map_scanner_batch,
    map_scanner_dict,
    parse_confidence,
    parse_decision,
    parse_timestamp_utc,
)
from signal_engine.validation.prediction_bridge import bridge_signal_to_predictions


# ---------------------------------------------------------------------------
# Test Fixtures & Sample Payloads
# ---------------------------------------------------------------------------


def _sample_crypto_buy_row() -> dict:
    return {
        "symbol": "BTC/USDT",
        "signal": "BUY",
        "confidence": "high",
        "current_price": 65000.0,
        "rsi": 32.5,
        "macd": 12.0,
        "macd_histogram": 5.4,
        "macd_signal": 6.6,
        "invalidation": "RSI cross back through 50 or MACD histogram flip.",
        "stop_loss": 63000.0,
        "take_profit": 70000.0,
        "reasoning": "Oversold RSI with bullish MACD histogram momentum.",
        "fomo_fear_note": "Market context is neutral; avoid chasing.",
        "provider": "technical_rules",
        "model": "rsi_macd_fallback_v2",
        "timestamp": "2026-03-15T12:00:00Z",
    }


def _sample_psx_sell_row() -> dict:
    tz_karachi = timezone(timedelta(hours=5))
    return {
        "symbol": "ENGRO.KA",
        "market_id": "psx",
        "signal": "SELL",
        "confidence": "medium",
        "latest_price": 285.5,
        "rsi": 68.2,
        "ema20": 290.0,
        "ema50": 295.0,
        "macd": -1.5,
        "macd_histogram": -0.8,
        "invalidation": "Close above EMA20 or bullish MACD crossover.",
        "stop_loss_price": 292.0,
        "target_price": 270.0,
        "reasoning": "Bearish EMA alignment and weakening MACD histogram.",
        "timestamp": datetime(2026, 3, 15, 17, 0, 0, tzinfo=tz_karachi),
    }


# ---------------------------------------------------------------------------
# Core Mapping Tests
# ---------------------------------------------------------------------------


def test_valid_crypto_buy_mapping() -> None:
    row = _sample_crypto_buy_row()
    signal = map_scanner_dict(row)

    assert signal.symbol_id == "BTC/USDT"
    assert signal.market_id == "crypto:binance"
    assert signal.decision == DecisionState.BUY
    assert signal.decision_source == DecisionSource.STATISTICAL_ONLY
    assert signal.confidence == 0.85
    assert signal.created_at == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)

    # Invalidation rule stop-loss separation
    assert signal.invalidation.condition == "RSI cross back through 50 or MACD histogram flip."
    assert signal.invalidation.price_level == 63000.0

    # Indicator values contain technicals and take profit target
    assert signal.indicator_values["reference_price"] == 65000.0
    assert signal.indicator_values["rsi"] == 32.5
    assert signal.indicator_values["macd_histogram"] == 5.4
    assert signal.indicator_values["predicted_target"] == 70000.0

    # Indicators used
    assert "rsi" in signal.indicators_used
    assert "reference_price" in signal.indicators_used


def test_valid_psx_sell_mapping_and_timezone_normalization() -> None:
    row = _sample_psx_sell_row()
    signal = map_scanner_dict(row)

    assert signal.symbol_id == "ENGRO.KA"
    assert signal.market_id == "psx"
    assert signal.decision == DecisionState.SELL
    assert signal.confidence == 0.65
    # Confirm UTC normalization (+05:00 17:00 -> 12:00 UTC)
    assert signal.created_at == datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)
    assert signal.invalidation.price_level == 292.0
    assert signal.indicator_values["reference_price"] == 285.5
    assert signal.indicator_values["predicted_target"] == 270.0


def test_valid_hold_mapping_and_low_confidence() -> None:
    row = {
        "symbol": "SOL/USDT",
        "signal": "HOLD",
        "confidence": "low",
        "current_price": 145.0,
        "rsi": 51.0,
        "timestamp": "2026-03-15T12:00:00Z",
        "reasoning": "RSI neutral, awaiting directional catalyst.",
    }
    signal = map_scanner_dict(row)

    assert signal.symbol_id == "SOL/USDT"
    assert signal.decision == DecisionState.HOLD
    assert signal.confidence == 0.40
    assert signal.invalidation.price_level is None


def test_hold_with_zero_confidence_is_permitted() -> None:
    row = {
        "symbol": "LUCK.KA",
        "market_id": "psx",
        "signal": "HOLD",
        "confidence": 0.0,
        "price": 820.0,
        "rsi": 50.0,
        "timestamp": "2026-03-15T12:00:00Z",
    }
    signal = map_scanner_dict(row)
    assert signal.decision == DecisionState.HOLD
    assert signal.confidence == 0.0


def test_directional_signal_rejects_zero_or_negative_confidence() -> None:
    base_buy = _sample_crypto_buy_row()

    # Zero confidence on BUY must fail
    row_zero = copy.deepcopy(base_buy)
    row_zero["confidence"] = 0.0
    with pytest.raises(ScannerMappingError, match="require confidence > 0.0"):
        map_scanner_dict(row_zero)

    # Negative confidence on BUY must fail
    row_neg = copy.deepcopy(base_buy)
    row_neg["confidence"] = -0.2
    with pytest.raises(ScannerMappingError, match="confidence numeric value out of bounds"):
        map_scanner_dict(row_neg)

    # Label 'n/a' (resolves to 0.0) on SELL must fail
    base_sell = _sample_psx_sell_row()
    base_sell["confidence"] = "n/a"
    with pytest.raises(ScannerMappingError, match="require confidence > 0.0"):
        map_scanner_dict(base_sell)


# ---------------------------------------------------------------------------
# Missing & Malformed Inputs Tests
# ---------------------------------------------------------------------------


def test_missing_symbol_raises() -> None:
    row = _sample_crypto_buy_row()
    del row["symbol"]
    with pytest.raises(ScannerMappingError, match="symbol is required"):
        map_scanner_dict(row)

    row["symbol"] = "   "
    with pytest.raises(ScannerMappingError, match="symbol is required"):
        map_scanner_dict(row)


def test_missing_signal_or_unsupported_signal_raises() -> None:
    row = _sample_crypto_buy_row()
    del row["signal"]
    with pytest.raises(ScannerMappingError, match="signal/direction is required"):
        map_scanner_dict(row)

    row["signal"] = "STRONG_BUY_MOON"
    with pytest.raises(ScannerMappingError, match="Unsupported signal/decision"):
        map_scanner_dict(row)


def test_missing_confidence_raises() -> None:
    row = _sample_crypto_buy_row()
    del row["confidence"]
    with pytest.raises(ScannerMappingError, match="confidence is required"):
        map_scanner_dict(row)


def test_missing_timestamp_without_fallback_raises() -> None:
    row = _sample_crypto_buy_row()
    del row["timestamp"]
    with pytest.raises(ScannerMappingError, match="timestamp is required"):
        map_scanner_dict(row)

    # But succeeds when fallback timestamp is explicitly supplied
    fb = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    signal = map_scanner_dict(row, fallback_created_at=fb)
    assert signal.created_at == fb


def test_non_dict_input_raises() -> None:
    with pytest.raises(ScannerMappingError, match="Input must be a Mapping"):
        map_scanner_dict("not-a-dict")  # type: ignore


def test_missing_technical_indicators_raises() -> None:
    row = {
        "symbol": "BTC/USDT",
        "signal": "HOLD",
        "confidence": "low",
        "timestamp": "2026-03-15T12:00:00Z",
    }
    with pytest.raises(ScannerMappingError, match="No valid technical indicators found"):
        map_scanner_dict(row)


# ---------------------------------------------------------------------------
# Price Validation & Distinction Tests
# ---------------------------------------------------------------------------


def test_directional_signal_missing_reference_price_raises() -> None:
    row = _sample_crypto_buy_row()
    del row["current_price"]
    with pytest.raises(ScannerMappingError, match="requires a positive reference price"):
        map_scanner_dict(row)


def test_malformed_and_non_positive_prices_raise() -> None:
    row_zero_price = _sample_crypto_buy_row()
    row_zero_price["current_price"] = 0.0
    with pytest.raises(ScannerMappingError, match="must be positive"):
        map_scanner_dict(row_zero_price)

    row_neg_price = _sample_crypto_buy_row()
    row_neg_price["current_price"] = -50.0
    with pytest.raises(ScannerMappingError, match="must be positive"):
        map_scanner_dict(row_neg_price)

    row_nan_price = _sample_crypto_buy_row()
    row_nan_price["current_price"] = float("nan")
    with pytest.raises(ScannerMappingError, match="Invalid price value"):
        map_scanner_dict(row_nan_price)

    row_inf_price = _sample_crypto_buy_row()
    row_inf_price["current_price"] = float("inf")
    with pytest.raises(ScannerMappingError, match="Invalid price value"):
        map_scanner_dict(row_inf_price)


def test_invalidation_versus_take_profit_separation() -> None:
    row = _sample_crypto_buy_row()
    row["stop_loss"] = 62000.0
    row["take_profit"] = 72000.0
    signal = map_scanner_dict(row)

    # Stop loss must strictly populate invalidation price level
    assert signal.invalidation.price_level == 62000.0
    assert signal.invalidation.price_level != 72000.0

    # Take profit must populate indicator_values target
    assert signal.indicator_values["predicted_target"] == 72000.0


# ---------------------------------------------------------------------------
# Confidence Parser Tests
# ---------------------------------------------------------------------------


def test_parse_confidence_formats() -> None:
    assert parse_confidence("high") == 0.85
    assert parse_confidence("medium") == 0.65
    assert parse_confidence("low") == 0.40
    assert parse_confidence("0.75") == 0.75
    assert parse_confidence(0.75) == 0.75
    assert parse_confidence("75%") == 0.75
    assert parse_confidence(85) == 0.85

    with pytest.raises(ScannerMappingError, match="cannot be None"):
        parse_confidence(None)

    with pytest.raises(ScannerMappingError, match="string cannot be empty"):
        parse_confidence("   ")

    with pytest.raises(ScannerMappingError, match="cannot be NaN or infinite"):
        parse_confidence(float("nan"))

    with pytest.raises(ScannerMappingError, match="Unsupported confidence text label"):
        parse_confidence("ultra_mega_confident")


# ---------------------------------------------------------------------------
# Pure Mapping & Immutability Tests
# ---------------------------------------------------------------------------


def test_mapping_is_deterministic() -> None:
    row = _sample_crypto_buy_row()
    sig1 = map_scanner_dict(row)
    sig2 = map_scanner_dict(row)

    assert sig1.signal_id == sig2.signal_id
    assert sig1.decision == sig2.decision
    assert sig1.confidence == sig2.confidence
    assert sig1.indicator_values == sig2.indicator_values
    assert sig1.invalidation == sig2.invalidation


def test_mapping_does_not_mutate_input() -> None:
    original = _sample_crypto_buy_row()
    snapshot = copy.deepcopy(original)

    signal = map_scanner_dict(original)
    assert signal is not None
    assert original == snapshot


# ---------------------------------------------------------------------------
# Batch Mapping Tests
# ---------------------------------------------------------------------------


def test_batch_mapping_and_skip_invalid() -> None:
    valid_1 = _sample_crypto_buy_row()
    valid_2 = _sample_psx_sell_row()
    invalid_row = {"symbol": "", "signal": "INVALID"}

    rows = [valid_1, invalid_row, valid_2]

    # Without skip_invalid -> raises
    with pytest.raises(ScannerMappingError):
        map_scanner_batch(rows, skip_invalid=False)

    # With skip_invalid=True -> skips invalid row
    signals = map_scanner_batch(rows, skip_invalid=True)
    assert len(signals) == 2
    assert signals[0].symbol_id == "BTC/USDT"
    assert signals[1].symbol_id == "ENGRO.KA"


# ---------------------------------------------------------------------------
# Bridge Interoperability Verification
# ---------------------------------------------------------------------------


def test_mapped_signal_interoperates_with_prediction_bridge() -> None:
    # Verify that an ExplainableSignal created by the scanner mapper
    # flows seamlessly into the prediction bridge to produce valid PredictionRecords.
    row = _sample_crypto_buy_row()
    signal = map_scanner_dict(row)

    predictions = bridge_signal_to_predictions(signal)
    assert len(predictions) == 3  # Default 3 horizons (1h, 4h, 24h)

    p0 = predictions[0]
    assert p0.symbol_id == "BTC/USDT"
    assert p0.market_id == "crypto:binance"
    assert p0.predicted_direction == SignalDirection.BUY
    assert p0.reference_price == 65000.0
    assert p0.predicted_target == 70000.0
    assert p0.confidence == 0.85


# ---------------------------------------------------------------------------
# Comprehensive Branch Coverage Tests
# ---------------------------------------------------------------------------


def test_parse_confidence_comprehensive_branches() -> None:
    # Numeric string with percentage
    assert parse_confidence("65.5%") == 0.655
    # Integer percentage > 1
    assert parse_confidence(75) == 0.75
    # String float > 1
    assert parse_confidence("80") == 0.8
    # Invalid confidence types
    with pytest.raises(ScannerMappingError, match="Unsupported confidence type"):
        parse_confidence([0.75])  # type: ignore

    with pytest.raises(ScannerMappingError, match="confidence numeric value out of bounds"):
        parse_confidence(150.0)

    with pytest.raises(ScannerMappingError, match="confidence numeric value out of bounds"):
        parse_confidence("150.0")

    with pytest.raises(ScannerMappingError, match="confidence cannot be NaN or infinite"):
        parse_confidence("nan")


def test_parse_decision_comprehensive_branches() -> None:
    # DecisionState direct pass
    assert parse_decision(DecisionState.BUY) == DecisionState.BUY
    assert parse_decision("long") == DecisionState.BUY
    assert parse_decision("short") == DecisionState.SELL
    assert parse_decision("neutral") == DecisionState.HOLD
    assert parse_decision("wait") == DecisionState.WAIT
    assert parse_decision("ignore") == DecisionState.IGNORE
    assert parse_decision("no_trade") == DecisionState.IGNORE

    with pytest.raises(ScannerMappingError, match="signal/decision cannot be None"):
        parse_decision(None)

    with pytest.raises(ScannerMappingError, match="Unsupported signal/decision type"):
        parse_decision(12345)  # type: ignore


def test_parse_timestamp_comprehensive_branches() -> None:
    from datetime import date
    import pandas as pd

    # Date object
    d = date(2026, 3, 15)
    assert parse_timestamp_utc(d) == datetime(2026, 3, 15, 0, 0, tzinfo=UTC)

    # Epoch ms
    ts_ms = parse_timestamp_utc(1773576000000)
    assert ts_ms == datetime(2026, 3, 15, 12, 0, tzinfo=UTC)

    # Epoch sec
    ts_s = parse_timestamp_utc(1773576000)
    assert ts_s == datetime(2026, 3, 15, 12, 0, tzinfo=UTC)

    # pandas Timestamp
    ts_pd = pd.Timestamp("2026-03-15T12:00:00Z")
    assert parse_timestamp_utc(ts_pd) == datetime(2026, 3, 15, 12, 0, tzinfo=UTC)

    with pytest.raises(ScannerMappingError, match="timestamp cannot be None"):
        parse_timestamp_utc(None)

    with pytest.raises(ScannerMappingError, match="timestamp string cannot be empty"):
        parse_timestamp_utc("   ")

    with pytest.raises(ScannerMappingError, match="Invalid numeric timestamp"):
        parse_timestamp_utc(float("nan"))

    with pytest.raises(ScannerMappingError, match="Unsupported timestamp type"):
        parse_timestamp_utc([2026, 3, 15])  # type: ignore


def test_market_id_inference_failure() -> None:
    row = {
        "symbol": "UNKNOWN_PLAIN_SYMBOL",
        "signal": "HOLD",
        "confidence": 0.5,
        "price": 100.0,
        "rsi": 50.0,
        "timestamp": "2026-03-15T12:00:00Z",
    }
    with pytest.raises(ScannerMappingError, match="market_id is required and cannot be inferred"):
        map_scanner_dict(row)


def test_nested_technicals_and_snapshots() -> None:
    row = {
        "symbol": "BTC/USDT",
        "signal": "BUY",
        "confidence": "high",
        "technicals": {
            "rsi": 28.5,
            "macd": 10.0,
            "last_close": 64000.0,
            "nan_val": float("nan"),
        },
        "timestamp": "2026-03-15T12:00:00Z",
    }
    sig = map_scanner_dict(row)
    assert sig.indicator_values["rsi"] == 28.5
    assert sig.indicator_values["reference_price"] == 64000.0
    assert "nan_val" not in sig.indicator_values


def test_default_invalidation_conditions_for_buy_sell_hold() -> None:
    # BUY without explicit invalidation string but with stop loss
    buy_row = {
        "symbol": "ETH/USDT",
        "signal": "BUY",
        "confidence": 0.8,
        "price": 3000.0,
        "stop_loss": 2800.0,
        "rsi": 35.0,
        "timestamp": "2026-03-15T12:00:00Z",
    }
    sig_buy = map_scanner_dict(buy_row)
    assert "Close below stop level 2800.0" in sig_buy.invalidation.condition

    # SELL without explicit invalidation string and without stop loss
    sell_row = {
        "symbol": "ETH/USDT",
        "signal": "SELL",
        "confidence": 0.8,
        "price": 3000.0,
        "rsi": 75.0,
        "timestamp": "2026-03-15T12:00:00Z",
    }
    sig_sell = map_scanner_dict(sell_row)
    assert "Break above resistance or bullish momentum flip" in sig_sell.invalidation.condition

    # HOLD without explicit invalidation string
    hold_row = {
        "symbol": "ETH/USDT",
        "signal": "HOLD",
        "confidence": 0.5,
        "price": 3000.0,
        "rsi": 50.0,
        "timestamp": "2026-03-15T12:00:00Z",
    }
    sig_hold = map_scanner_dict(hold_row)
    assert "Await directional momentum confirmation" in sig_hold.invalidation.condition


def test_explicit_signal_id_and_risk_variations() -> None:
    from models.risk import RiskAssessment

    custom_risk = RiskAssessment(exposure_impact="Custom impact", notes="Custom notes")
    row = {
        "signal_id": "explicit-sig-12345",
        "symbol": "BTC/USDT",
        "signal": "BUY",
        "confidence": 0.9,
        "price": 65000.0,
        "rsi": 30.0,
        "timestamp": "2026-03-15T12:00:00Z",
        "risk_assessment": custom_risk,
        "llm_used": True,
        "reasoning": "Explicit reasoning",
    }
    sig = map_scanner_dict(row)
    assert sig.signal_id == "explicit-sig-12345"
    assert sig.risk_assessment.exposure_impact == "Custom impact"
    assert sig.llm_insight is not None
    assert sig.llm_insight.reasoning == "Explicit reasoning"


def test_extract_price_candidate_skip_invalid_string() -> None:
    row = {
        "symbol": "BTC/USDT",
        "signal": "BUY",
        "confidence": 0.8,
        "reference_price": "not_a_number",  # Candidate 1 invalid -> falls back to next candidate
        "current_price": 65000.0,           # Candidate 2 valid
        "rsi": 30.0,
        "timestamp": "2026-03-15T12:00:00Z",
    }
    sig = map_scanner_dict(row)
    assert sig.indicator_values["reference_price"] == 65000.0
