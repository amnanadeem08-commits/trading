"""Deterministic decision traceability and audit trail service for WTSE (Sprint-012).

Cross-references WTSE multi-factor decision outcomes with:
- Backtesting / execution signals (ExplainableSignal)
- Simulated forward paper orders (PaperOrderRequest)
- Fills (SimulatedFill)
- Collision-free positions (PositionLedgerEntry)
- Realized / mark-to-market PnL (PnLLedgerEntry)
- Journal entries (PaperJournalEntry)
- Prediction validation outcomes (PredictionRecord & ValidationOutcomeRecord)
"""

from __future__ import annotations

from datetime import datetime
import hashlib
from typing import Any

from pydantic import Field

from models.common import PlatformModel
from models.decision import DecisionState
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.engine.file_store import FilePredictionValidationStore
from winning_trader.contracts import WTSEDecision


class WTSETraceabilityRecord(PlatformModel):
    """Unified audit trail record linking a WTSE decision to all execution artifacts."""

    decision_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    market: str = Field(min_length=1)
    decision_state: str = Field(min_length=1)
    regime: str = "UNKNOWN"
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    strategy_id: str | None = None
    strategy_name: str | None = None
    signal_id: str | None = None
    session_id: str | None = None
    client_order_id: str | None = None
    order_status: str | None = None
    fill_id: str | None = None
    fill_price: float | None = None
    fill_quantity: float | None = None
    position_id: str | None = None
    position_status: str | None = None
    realized_pnl: float | None = None
    unrealized_pnl: float | None = None
    journal_id: str | None = None
    journal_state: str | None = None
    risk_gate_passed: bool | None = None
    prediction_ids: tuple[str, ...] = ()
    predictions_summary: tuple[dict[str, Any], ...] = ()
    explanation: str = ""
    timestamp: datetime | None = None


def derive_stable_signal_id(
    decision_id: str,
    symbol: str,
    bar_index: int = 0,
    decision_state: str = "BUY",
    entry_price: float = 0.0,
) -> str:
    """Generate deterministic, persistent signal ID using SHA-256 digest (zero Python hash)."""
    raw_key = f"{decision_id}|{symbol}|{bar_index}|{decision_state}|{entry_price}"
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
    return f"sig-wtse-{digest}"


def derive_stable_position_id(
    market: str,
    symbol: str,
    side: str,
    fill_id: str,
) -> str:
    """Generate collision-proof position ID incorporating market, symbol, side, and fill ID."""
    clean_sym = symbol.replace("/", "_").replace(":", "_")
    return f"pos_{market}_{clean_sym}_{side.lower()}_{fill_id}"


def get_wtse_traceability_record(
    decision_id: str,
    store: FilePaperTradingStore | None = None,
    validation_store: FilePredictionValidationStore | None = None,
    decision: WTSEDecision | None = None,
) -> WTSETraceabilityRecord:
    """Reconstruct complete deterministic lineage from decision_id across all stores."""
    session_id = f"sess_paper_wtse_{decision_id}"
    client_order_id = f"req_paper_wtse_{decision_id}"

    # Extract base decision properties
    symbol = decision.symbol if decision else "UNKNOWN"
    market = decision.market if decision else "UNKNOWN"
    decision_state = decision.decision_state.value if decision else "WAIT"
    regime = decision.regime.value if decision else "UNKNOWN"
    confidence = float(decision.confidence) if decision else 0.0
    strategy_id = getattr(decision, "strategy_id", None) if decision else None
    strategy_name = getattr(decision, "strategy_name", None) if decision else None
    explanation = decision.explanation if decision else ""
    dt = decision.timestamp if decision else None

    # Derive stable signal ID if decision is actionable
    signal_id = None
    if decision and decision.decision_state in {DecisionState.BUY, DecisionState.SELL}:
        signal_id = derive_stable_signal_id(
            decision_id=decision_id,
            symbol=symbol,
            decision_state=decision_state,
            entry_price=decision.entry_reference,
        )

    order_status = None
    fill_id = None
    fill_price = None
    fill_quantity = None
    position_id = None
    position_status = None
    realized_pnl = None
    unrealized_pnl = None
    journal_id = None
    journal_state = None
    risk_gate_passed = None

    if store is not None:
        try:
            # 1. Match Journal Entry
            for j in store.list_journal_entries():
                if j.session_id == session_id or (signal_id and j.signal_id == signal_id):
                    journal_id = j.journal_id
                    journal_state = j.trade_state.value
                    risk_gate_passed = j.risk_gate_passed
                    realized_pnl = j.realized_pnl
                    unrealized_pnl = j.unrealized_pnl
                    if not signal_id:
                        signal_id = j.signal_id
                    if j.position_id and not position_id:
                        position_id = j.position_id
                    if j.fill_id:
                        fill_id = j.fill_id
                    if j.symbol_id and symbol == "UNKNOWN":
                        symbol = j.symbol_id
                    if j.market_id and market == "UNKNOWN":
                        market = j.market_id
                    break

            # 2. Match Order Request
            for order in store.list_orders():
                if (
                    order.request_id == client_order_id
                    or getattr(order, "client_order_id", None) == client_order_id
                    or order.session_id == session_id
                ):
                    order_status = "SUBMITTED"
                    if order.signal_id and not signal_id:
                        signal_id = order.signal_id
                    sym = getattr(order, "symbol_id", getattr(order, "symbol", None))
                    if sym and symbol == "UNKNOWN":
                        symbol = sym
                    meta = getattr(order, "metadata", {}) or {}
                    if not strategy_id and "strategy_id" in meta:
                        strategy_id = meta["strategy_id"]
                    if not strategy_name and "strategy_name" in meta:
                        strategy_name = meta["strategy_name"]
                    break

            # 3. Match Fill
            for fill in store.list_fills():
                if (
                    fill.request_id == client_order_id
                    or getattr(fill, "client_order_id", None) == client_order_id
                    or fill.session_id == session_id
                    or (fill_id and fill.fill_id == fill_id)
                ):
                    fill_id = fill.fill_id
                    fill_price = getattr(fill, "fill_price", getattr(fill, "price", None))
                    fill_quantity = fill.quantity
                    order_status = "FILLED"
                    sym = getattr(fill, "symbol_id", getattr(fill, "symbol", None))
                    if sym and symbol == "UNKNOWN":
                        symbol = sym
                    break

            # 4. Match Position
            for pos in store.list_positions():
                pos_fill = getattr(pos, "fill_id", None)
                open_fills = getattr(pos, "open_fills", ())
                if (
                    (fill_id and (pos_fill == fill_id or fill_id in open_fills))
                    or (position_id and pos.position_id == position_id)
                ):
                    position_id = pos.position_id
                    status_raw = pos.status.value if hasattr(pos.status, "value") else str(pos.status)
                    position_status = status_raw.upper()
                    unrealized_pnl = getattr(pos, "unrealized_pnl", None)
                    break
                elif symbol != "UNKNOWN" and pos.symbol == symbol:
                    position_id = pos.position_id
                    status_raw = pos.status.value if hasattr(pos.status, "value") else str(pos.status)
                    position_status = status_raw.upper()
                    unrealized_pnl = getattr(pos, "unrealized_pnl", None)

            # 5. Match PnL Entry
            for pnl in store.list_pnl_entries():
                pnl_fill = getattr(pnl, "fill_id", None)
                if (fill_id and pnl_fill == fill_id) or (
                    position_id and pnl.position_id == position_id
                ):
                    realized_pnl = pnl.realized_pnl
                    break
        except Exception:
            pass

    # 6. Match Predictions and Outcomes
    pred_ids: list[str] = []
    pred_summaries: list[dict[str, Any]] = []
    if validation_store is not None and signal_id:
        try:
            for pred in validation_store.list_predictions():
                if pred.signal_id == signal_id:
                    pred_ids.append(pred.prediction_id)
                    pred_summaries.append(
                        {
                            "prediction_id": pred.prediction_id,
                            "horizon_bars": pred.prediction_horizon_bars,
                            "direction": pred.predicted_direction.value,
                            "confidence": pred.confidence,
                            "reference_price": pred.reference_price,
                            "due_at": pred.validation_due_at.isoformat(),
                        }
                    )
        except Exception:
            pass

    return WTSETraceabilityRecord(
        decision_id=decision_id,
        symbol=symbol,
        market=market,
        decision_state=decision_state,
        regime=regime,
        confidence=confidence,
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        signal_id=signal_id,
        session_id=session_id,
        client_order_id=client_order_id,
        order_status=order_status,
        fill_id=fill_id,
        fill_price=fill_price,
        fill_quantity=fill_quantity,
        position_id=position_id,
        position_status=position_status,
        realized_pnl=realized_pnl,
        unrealized_pnl=unrealized_pnl,
        journal_id=journal_id,
        journal_state=journal_state,
        risk_gate_passed=risk_gate_passed,
        prediction_ids=tuple(pred_ids),
        predictions_summary=tuple(pred_summaries),
        explanation=explanation,
        timestamp=dt,
    )


def list_wtse_traceability_records(
    store: FilePaperTradingStore | None = None,
    validation_store: FilePredictionValidationStore | None = None,
    limit: int = 50,
) -> tuple[WTSETraceabilityRecord, ...]:
    """List recent WTSE traceability records from journal entries in store."""
    if store is None:
        return ()

    records: list[WTSETraceabilityRecord] = []
    try:
        entries = store.list_journal_entries()
        # Sort descending by recorded_at
        sorted_entries = sorted(entries, key=lambda e: e.recorded_at, reverse=True)
        for j in sorted_entries[:limit]:
            # Extract decision_id from session_id: f"sess_paper_wtse_{decision_id}"
            dec_id = j.session_id.replace("sess_paper_wtse_", "")
            rec = get_wtse_traceability_record(
                decision_id=dec_id,
                store=store,
                validation_store=validation_store,
            )
            records.append(rec)
    except Exception:
        return ()

    return tuple(records)
