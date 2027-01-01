"""WTSE Paper Trading Adapter & Forward Execution Bridge (TASK-WTSE-006).

Provides deterministic, fail-closed integration bridging WinningTraderEngine decisions
into the certified V1.2 paper trading subsystem and optional prediction validation auto-logging.
"""

from __future__ import annotations

import contextlib
import logging
import os
import uuid
from enum import Enum
from pathlib import Path
from typing import Any, Sequence

from pydantic import Field

from config.settings import AppSettings, get_settings
from models.common import PlatformModel, UTCDateTime, utc_now
from models.decision import DecisionState
from models.risk import RiskVerdict, RiskVerdictStatus
from models.signal import ExplainableSignal
from paper_trading.contracts.fill import FillConfig
from paper_trading.contracts.paper_fill import PaperFillResult
from paper_trading.contracts.paper_order import PaperOrderSide
from paper_trading.contracts.portfolio import PaperPortfolioState
from paper_trading.exceptions import (
    PaperDuplicateOpenPositionError,
    PaperInsufficientCashError,
    PaperIntegrityError,
    PaperMappingError,
    PaperMarketSessionClosedError,
    PaperOrchestrationError,
    PaperQuarantinePersistenceError,
    PaperRiskRejectedError,
    PaperTransactionError,
    PaperTransactionQuarantineError,
    TransactionOutcome,
)
from paper_trading.execution_scope import (
    EXECUTION_SCOPE_MARKET,
    canonical_position_key,
    is_execution_market_allowed,
    resolve_execution_market,
    resolve_paper_storage_dir,
)
from paper_trading.fill.executor import SimulatedFillExecutor
from paper_trading.ledger.pnl_ledger import PnLLedger
from paper_trading.ledger.position_ledger import PositionLedger, PositionLedgerEntry
from paper_trading.market_session import (
    is_crypto_market,
    is_psx_market,
    validate_market_session,
)
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.portfolio import PaperPortfolioManager
from paper_trading.risk.gate import build_paper_risk_verdict
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.file_store import FilePredictionValidationStore
from signal_engine.validation.prediction_bridge import (
    DEFAULT_VALIDATION_HORIZONS,
    HorizonConfig,
    bridge_signal_to_predictions,
)
from winning_trader.adapters.backtesting import wtse_decision_to_signal
from winning_trader.contracts.decision import WTSEDecision
from winning_trader.reporting.prediction_logging import log_wtse_directional_predictions

logger = logging.getLogger(__name__)


class WTSEPaperTradeStatus(str, Enum):
    """Categorical execution status for WTSE paper trade attempts."""

    FILLED = "FILLED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    SKIPPED_DISABLED = "SKIPPED_DISABLED"
    SKIPPED_NON_DIRECTIONAL = "SKIPPED_NON_DIRECTIONAL"
    SKIPPED_DUPLICATE = "SKIPPED_DUPLICATE"
    SKIPPED_MARKET_CLOSED = "SKIPPED_MARKET_CLOSED"
    SKIPPED_PMEX_UNSUPPORTED = "SKIPPED_PMEX_UNSUPPORTED"
    SKIPPED_NO_OPEN_POSITION = "SKIPPED_NO_OPEN_POSITION"
    REJECTED_DUPLICATE_POSITION = "REJECTED_DUPLICATE_POSITION"
    REJECTED_EXECUTION_SCOPE = "REJECTED_EXECUTION_SCOPE"
    REJECTED_RISK = "REJECTED_RISK"
    REJECTED_INSUFFICIENT_CASH = "REJECTED_INSUFFICIENT_CASH"
    REJECTED_MAPPING = "REJECTED_MAPPING"
    ERROR = "ERROR"


class WTSEPaperTradeResult(PlatformModel):
    """Structured, immutable outcome report for WTSE paper trading execution."""

    decision_id: str
    symbol: str
    market: str
    status: WTSEPaperTradeStatus
    executed: bool = False
    side: str | None = None
    order_id: str | None = None
    fill_id: str | None = None
    fill_price: float | None = None
    quantity: float | None = None
    notional: float | None = None
    commission: float | None = None
    reasons: tuple[str, ...] = Field(default_factory=tuple)
    prediction_logged: bool = False
    predictions_count: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize outcome into a JSON-serializable dictionary."""
        return {
            "decision_id": self.decision_id,
            "symbol": self.symbol,
            "market": self.market,
            "status": self.status.value,
            "executed": self.executed,
            "side": self.side,
            "order_id": self.order_id,
            "fill_id": self.fill_id,
            "fill_price": self.fill_price,
            "quantity": self.quantity,
            "notional": self.notional,
            "commission": self.commission,
            "reasons": list(self.reasons),
            "prediction_logged": self.prediction_logged,
            "predictions_count": self.predictions_count,
            "metadata": self.metadata,
        }


def is_paper_trading_enabled(
    settings: AppSettings | None = None,
    *,
    override: bool | None = None,
) -> bool:
    """Check if paper trading is enabled via flag, environment variable, or explicit override.

    Safe default: False (disabled unless explicitly turned on).
    """
    if override is not None:
        return bool(override)

    for env_key in ("PAPER_TRADING_ENABLED", "FEATURE_FLAGS__PAPER_TRADING_ENABLED"):
        env_val = os.getenv(env_key, "").strip().lower()
        if env_val in {"1", "true", "yes", "on", "enabled"}:
            return True
        if env_val in {"0", "false", "no", "off", "disabled"}:
            return False

    cfg = settings or get_settings()
    return getattr(cfg.feature_flags, "paper_trading_enabled", False)


def auto_paper_trade_wtse_decision(
    decision: WTSEDecision,
    *,
    store: FilePaperTradingStore | None = None,
    orchestrator: PaperTradingOrchestrator | None = None,
    settings: AppSettings | None = None,
    enabled: bool | None = None,
    auto_log_predictions: bool = False,
    prediction_store: FilePredictionValidationStore | None = None,
    prediction_horizons: Sequence[HorizonConfig] = DEFAULT_VALIDATION_HORIZONS,
) -> WTSEPaperTradeResult:
    """Execute simulated forward paper trade for a WTSEDecision.

    Features:
    - Feature-flag gated: bypassed if paper trading is disabled (default: False).
    - Session-gated: validates market session hours for PSX and 24/7 for crypto.
    - Fail-closed on PMEX: PMEX paper trading is unsupported.
    - Idempotent: deterministically deduplicated by decision_id.
    - Pre-fill risk gate: verifies WTSE risk approval before fill.
    - Transactional: acquires cross-process advisory lock on FilePaperTradingStore.
    - Optional prediction auto-logging: persists PredictionRecords to durable validation store.
    - Fail-safe isolation: catches errors without crashing upstream callers.
    """
    app_settings = settings or get_settings()
    symbol = decision.symbol.strip()
    market = decision.market.strip().lower()

    # 1. Feature-flag verification
    if not is_paper_trading_enabled(app_settings, override=enabled):
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.SKIPPED_DISABLED,
            reasons=("Paper trading is disabled (feature_flags.paper_trading_enabled=False).",),
        )

    # 2. PMEX Unsupported Gate
    if market == "pmex":
        logger.info(
            "PMEX paper trading is disabled for WTSE decision %s (unsupported).",
            decision.decision_id,
        )
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.SKIPPED_PMEX_UNSUPPORTED,
            reasons=("PMEX paper trading is unsupported in spot execution.",),
        )

    is_exit_decision = decision.decision_state in {
        DecisionState.SELL,
        DecisionState.FULL_EXIT,
    }

    # 3. Directional Eligibility Check
    if decision.decision_state == DecisionState.PARTIAL_EXIT:
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.SKIPPED_NON_DIRECTIONAL,
            reasons=("PARTIAL_EXIT is unsupported; use a full exit from the ledger open quantity.",),
        )
    if decision.decision_state not in {
        DecisionState.BUY,
        DecisionState.SELL,
        DecisionState.FULL_EXIT,
    }:
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.SKIPPED_NON_DIRECTIONAL,
            reasons=(f"Decision state {decision.decision_state.value} is non-directional.",),
        )

    # 4. Market Session Gate
    session_result = validate_market_session(market, timestamp=decision.timestamp)
    if not session_result.is_open:
        logger.info(
            "Market session gate rejected trade for symbol %s (%s): %s",
            symbol,
            market,
            session_result.reason,
        )
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.SKIPPED_MARKET_CLOSED,
            reasons=(
                f"Market session closed for '{market}': {session_result.reason} ({session_result.message})",
            ),
        )

    # 4b. Binance Spot-only execution scope (enabled=True cannot bypass)
    # Generic "crypto" is accepted only on an exit path for a legacy record.
    scope_ok = is_execution_market_allowed(market) or (
        is_exit_decision
        and is_execution_market_allowed(market, allow_generic_crypto=True)
    )
    if not scope_ok:
        logger.info(
            "Paper execution scope rejected market '%s' for WTSE decision %s.",
            market,
            decision.decision_id,
        )
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.REJECTED_EXECUTION_SCOPE,
            reasons=(
                f"Paper execution is restricted to Binance Spot ({EXECUTION_SCOPE_MARKET}); "
                f"market '{market}' is not authorized.",
            ),
        )

    # 5. Resolve Durable Store
    if store is not None:
        resolved_store = store
    else:
        try:
            storage_dir = resolve_paper_storage_dir(market)
            quote_cur = "PKR" if is_psx_market(market) else "USDT"
            resolved_store = FilePaperTradingStore(
                base_dir=storage_dir,
                market_id=market,
                quote_currency=quote_cur,
            )
        except Exception as exc:
            logger.error("Failed to initialize FilePaperTradingStore for WTSE: %s", exc)
            return WTSEPaperTradeResult(
                decision_id=decision.decision_id,
                symbol=symbol,
                market=market,
                status=WTSEPaperTradeStatus.ERROR,
                reasons=(f"Store initialization failed: {exc}",),
            )

    # 6. Resolve Orchestrator & Ledgers
    if orchestrator is not None:
        resolved_orch = orchestrator
        portfolio_mgr = getattr(resolved_orch.fill_executor, "portfolio_manager", None)
        pos_ledger = getattr(portfolio_mgr, "position_ledger", None) if portfolio_mgr else None
        pnl_ledger = getattr(portfolio_mgr, "pnl_ledger", None) if portfolio_mgr else None
    else:
        pos_ledger = PositionLedger()
        pnl_ledger = PnLLedger()
        fill_cfg = FillConfig(
            slippage_bps=app_settings.paper_trading.fill_slippage_bps,
            commission_bps=app_settings.paper_trading.fill_commission_bps,
            spread_bps=app_settings.paper_trading.fill_spread_bps,
            fill_fraction=app_settings.paper_trading.fill_fraction,
            initial_cash=app_settings.paper_trading.initial_cash,
            default_quantity=app_settings.paper_trading.default_quantity,
            price_freshness_psx_seconds=app_settings.paper_trading.price_freshness_psx_seconds,
            price_freshness_crypto_seconds=app_settings.paper_trading.price_freshness_crypto_seconds,
            price_freshness_default_seconds=app_settings.paper_trading.price_freshness_default_seconds,
        )
        portfolio_mgr = PaperPortfolioManager(
            config=fill_cfg,
            position_ledger=pos_ledger,
            pnl_ledger=pnl_ledger,
            market_id=market,
            quote_currency=resolved_store.quote_currency or ("PKR" if is_psx_market(market) else "USDT"),
        )
        fill_executor = SimulatedFillExecutor(
            config=fill_cfg,
            portfolio_manager=portfolio_mgr,
            position_ledger=pos_ledger,
        )
        resolved_orch = PaperTradingOrchestrator(
            settings=app_settings,
            fill_executor=fill_executor,
        )

    # 7. Signal Translation
    signal_source_decision = (
        decision.model_copy(update={"decision_state": DecisionState.SELL})
        if decision.decision_state == DecisionState.FULL_EXIT
        else decision
    )
    signal = wtse_decision_to_signal(
        signal_source_decision,
        bar_index=0,
        market_id=market,
        symbol_id=symbol,
    )
    if signal is None:
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.SKIPPED_NON_DIRECTIONAL,
            reasons=("wtse_decision_to_signal returned None",),
        )

    signal_id = signal.signal_id
    session_id = f"sess_paper_wtse_{decision.decision_id}"
    request_id = f"req_paper_wtse_{decision.decision_id}"

    # 8. Transactional Execution under Cross-Process Advisory Lock
    try:
        _manager_lock = portfolio_mgr._lock if portfolio_mgr is not None else contextlib.nullcontext()
        with _manager_lock, resolved_store.transaction():
            if (
                resolved_store.unresolved_transaction_ids
                or resolved_orch.has_pending_unknown_transactions
            ):
                logger.critical(
                    "WTSE paper trading portfolio is quarantined by unresolved transaction(s) %s; refusing new trades until explicit reconciliation.",
                    resolved_store.unresolved_transaction_ids
                    or resolved_orch.pending_unknown_transaction_ids,
                )
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.ERROR,
                    reasons=(
                        "Portfolio is quarantined by unresolved transactions; reconcile before new trades.",
                    ),
                )

            # Synchronize in-memory ledgers with disk under lock
            if pos_ledger is not None and pnl_ledger is not None and portfolio_mgr is not None:
                existing_pos_keys = {
                    (p.position_id, p.fill_id, p.status) for p in pos_ledger.entries()
                }
                for stored_pos in resolved_store.list_positions():
                    pos_key = (stored_pos.position_id, stored_pos.fill_id, stored_pos.status)
                    if pos_key not in existing_pos_keys:
                        pos_ledger.append(stored_pos)
                        existing_pos_keys.add(pos_key)

                existing_pnl_ids = {p.trade_id for p in pnl_ledger.entries()}
                for stored_pnl in resolved_store.list_pnl_entries():
                    if stored_pnl.trade_id not in existing_pnl_ids:
                        pnl_ledger.append(stored_pnl)
                        existing_pnl_ids.add(stored_pnl.trade_id)

                portfolio_mgr._cash = portfolio_mgr._recompute_cash()
                portfolio_mgr.bind_state_store(resolved_store)
                portfolio_mgr.restore_high_water_from_store(resolved_store)

            # Register current market price for mark-to-market valuation
            if decision.entry_reference and decision.entry_reference > 0:
                is_closing = bool(
                    is_psx_market(market)
                    and not validate_market_session(market, decision.timestamp).is_open
                )
                if portfolio_mgr is not None:
                    portfolio_mgr.set_market_price(
                        symbol,
                        decision.entry_reference,
                        timestamp=decision.timestamp,
                        is_closing_price=is_closing,
                    )
                if hasattr(resolved_store, "set_market_price"):
                    resolved_store.set_market_price(
                        symbol,
                        decision.entry_reference,
                        timestamp=decision.timestamp,
                        is_closing_price=is_closing,
                    )

            # Early deterministic deduplication: repeated decisions must not be
            # re-reported as duplicate open positions or missing exits.
            if resolved_store.has_order_for_signal(signal_id):
                logger.debug("Signal %s already executed in durable paper store; skipping.", signal_id)
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.SKIPPED_DUPLICATE,
                    reasons=(f"Decision/Signal '{decision.decision_id}' already executed in store.",),
                )

            if session_id in resolved_orch.registry.list_ids():
                logger.debug("Session %s already in paper registry; skipping duplicate.", session_id)
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.SKIPPED_DUPLICATE,
                    reasons=(f"Session '{session_id}' already registered in paper registry.",),
                )

            # Check existing open positions by canonical symbol and venue.
            open_pos_for_exit: PositionLedgerEntry | None = None
            open_rows = resolved_store.open_positions_for_symbol(symbol, market)
            if is_exit_decision:
                if len(open_rows) > 1:
                    ids = tuple(row.position_id for row in open_rows)
                    logger.error(
                        "Refusing automatic exit for %s (%s): multiple open positions %s "
                        "exist; repair requires separate approval.",
                        symbol,
                        market,
                        ids,
                    )
                    return WTSEPaperTradeResult(
                        decision_id=decision.decision_id,
                        symbol=symbol,
                        market=market,
                        status=WTSEPaperTradeStatus.ERROR,
                        reasons=(
                            f"Refusing automatic exit: multiple open positions {ids} exist "
                            f"for '{symbol}'; repair requires separate approval.",
                        ),
                    )
                if open_rows:
                    open_pos_for_exit = open_rows[-1]
                if open_pos_for_exit is None or open_pos_for_exit.side != PaperOrderSide.BUY:
                    logger.debug("No open BUY position found for exit decision on %s; skipping.", symbol)
                    return WTSEPaperTradeResult(
                        decision_id=decision.decision_id,
                        symbol=symbol,
                        market=market,
                        status=WTSEPaperTradeStatus.SKIPPED_NO_OPEN_POSITION,
                        reasons=(f"No open long position found to close for symbol '{symbol}'.",),
                    )
                try:
                    same_identity = canonical_position_key(
                        open_pos_for_exit.market, open_pos_for_exit.symbol
                    ) == canonical_position_key(market, symbol)
                except ValueError:
                    same_identity = False
                if not same_identity:
                    return WTSEPaperTradeResult(
                        decision_id=decision.decision_id,
                        symbol=symbol,
                        market=market,
                        status=WTSEPaperTradeStatus.SKIPPED_NO_OPEN_POSITION,
                        reasons=(f"No open long position found in the same market for '{symbol}'.",),
                    )
            elif open_rows:
                ids = tuple(row.position_id for row in open_rows)
                logger.warning(
                    "Duplicate open position rejected for %s (%s): open position(s) %s already exist.",
                    symbol,
                    market,
                    ids,
                )
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.REJECTED_DUPLICATE_POSITION,
                    reasons=(
                        f"Duplicate open position rejected for '{symbol}' in market "
                        f"'{market}': open position(s) {ids} already exist.",
                    ),
                )

            # Risk Gate Authorization
            is_risk_rejected = (
                str(decision.risk_verdict).upper() == "REJECTED"
                or bool(decision.rejection_reasons and any("risk" in r.lower() for r in decision.rejection_reasons))
            )
            if is_risk_rejected:
                risk_status = RiskVerdictStatus.REJECTED
                rejection_msg = (
                    "; ".join(decision.rejection_reasons)
                    if decision.rejection_reasons
                    else "Risk engine rejected decision."
                )
            else:
                risk_status = RiskVerdictStatus.APPROVED
                rejection_msg = None

            risk_verdict = build_paper_risk_verdict(
                signal,
                status=risk_status,
                rejection_reason=rejection_msg,
            )

            # Determine position sizing quantity. Exits always use ledger open quantity.
            if is_exit_decision and open_pos_for_exit is not None:
                pos_qty = float(open_pos_for_exit.quantity)
            else:
                pos_qty = (
                    float(decision.position_size)
                    if decision.position_size is not None and decision.position_size > 0
                    else None
                )

            # Map order request
            try:
                order_req = resolved_orch.map_signal(
                    signal,
                    session_id=session_id,
                    request_id=request_id,
                    quantity=pos_qty,
                )
            except PaperMappingError as exc:
                logger.warning("Paper order mapping rejected for symbol %s: %s", symbol, exc)
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.REJECTED_MAPPING,
                    reasons=(str(exc),),
                )

            old_cash = portfolio_mgr.cash if portfolio_mgr is not None else 0.0
            old_peak = portfolio_mgr._peak_equity if portfolio_mgr is not None else 0.0
            old_max_drawdown = portfolio_mgr._max_drawdown if portfolio_mgr is not None else 0.0
            old_price = portfolio_mgr.get_market_price(symbol) if portfolio_mgr is not None else None
            old_meta = portfolio_mgr.get_market_price_metadata(symbol) if portfolio_mgr is not None else None
            had_price = old_price is not None
            had_meta = old_meta is not None
            txn_id = uuid.uuid4().hex

            # Execute simulated fill
            try:
                fill_result = resolved_orch.execute_simulated_fill(
                    signal,
                    session_id=session_id,
                    verdict=risk_verdict,
                    quantity=pos_qty,
                    fill_timestamp=decision.timestamp,
                    fill_fraction=1.0 if is_exit_decision else None,
                    transaction_id=txn_id,
                    defer_lifecycle=True,
                )
            except PaperMarketSessionClosedError as exc:
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.SKIPPED_MARKET_CLOSED,
                    reasons=(str(exc),),
                )
            except PaperDuplicateOpenPositionError as exc:
                logger.warning("Paper trading duplicate open position rejected for %s: %s", symbol, exc)
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=(
                        WTSEPaperTradeStatus.ERROR
                        if is_exit_decision
                        else WTSEPaperTradeStatus.REJECTED_DUPLICATE_POSITION
                    ),
                    reasons=(str(exc),),
                )
            except PaperInsufficientCashError as exc:
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.REJECTED_INSUFFICIENT_CASH,
                    reasons=(str(exc),),
                )
            except PaperRiskRejectedError as exc:
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.REJECTED_RISK,
                    reasons=(str(exc),),
                )
            except (PaperOrchestrationError, Exception) as exc:
                logger.error("Paper trading simulated fill failed for %s: %s", symbol, exc)
                return WTSEPaperTradeResult(
                    decision_id=decision.decision_id,
                    symbol=symbol,
                    market=market,
                    status=WTSEPaperTradeStatus.ERROR,
                    reasons=(f"Simulated fill error: {exc}",),
                )

            # Persist transactions atomically
            journal_entries = tuple(resolved_orch._journal.get_by_session(session_id))
            existing_meta = dict(getattr(order_req, "metadata", {}) or {})
            if decision.strategy_id:
                existing_meta["strategy_id"] = decision.strategy_id
            if decision.strategy_name:
                existing_meta["strategy_name"] = decision.strategy_name
            order_to_record = order_req.model_copy(
                update={
                    "request_id": fill_result.fill.request_id,
                    "metadata": existing_meta,
                }
            )
            existing_order_before = resolved_store.get_order(order_to_record.request_id)
            existing_fill_before = resolved_store.get_fill(fill_result.fill.fill_id)
            existing_journal_ids_before = {
                j.journal_id
                for j in journal_entries
                if resolved_store.get_journal_entry(j.journal_id) is not None
            }
            txn_records = {
                "orders": (
                    [order_to_record.request_id] if existing_order_before is None else []
                ),
                "fills": (
                    [fill_result.fill.fill_id] if existing_fill_before is None else []
                ),
                "positions": [fill_result.position_entry.position_id],
                "pnl": [fill_result.pnl_entry.fill_id],
                "journals": [
                    j.journal_id
                    for j in journal_entries
                    if j.journal_id not in existing_journal_ids_before
                ],
            }
            record_identity = {
                "orders": list(txn_records["orders"]),
                "fills": list(txn_records["fills"]),
                "positions": [
                    [
                        fill_result.position_entry.position_id,
                        fill_result.position_entry.fill_id,
                    ]
                ],
                "pnl": list(txn_records["pnl"]),
                "journals": list(txn_records["journals"]),
            }
            try:
                resolved_store.record_transaction(
                    order=order_to_record,
                    fill=fill_result.fill,
                    position=fill_result.position_entry,
                    pnl=fill_result.pnl_entry,
                    journal_entries=journal_entries,
                    transaction_id=txn_id,
                )
                resolved_orch.confirm_simulated_fill(
                    signal=signal,
                    result=fill_result,
                    transaction_id=txn_id,
                )
            except Exception as exc:
                if isinstance(exc, PaperTransactionQuarantineError):
                    outcome = TransactionOutcome.UNKNOWN
                elif isinstance(exc, PaperTransactionError):
                    outcome = exc.outcome
                else:
                    outcome = TransactionOutcome.NOT_COMMITTED
                if outcome == TransactionOutcome.UNKNOWN:
                    outcome = resolved_store.reconcile_transaction_outcome(
                        order_request_id=order_to_record.request_id,
                        fill_id=fill_result.fill.fill_id,
                        position_id=fill_result.position_entry.position_id,
                        pnl_fill_id=fill_result.pnl_entry.fill_id,
                        journal_ids=tuple(j.journal_id for j in journal_entries),
                        transaction_id=txn_id,
                    )
                if outcome == TransactionOutcome.COMMITTED:
                    logger.error(
                        "Paper trading transaction for decision %s (symbol=%s) committed despite write error; keeping manager state: %s",
                        decision.decision_id,
                        symbol,
                        exc,
                    )
                    resolved_orch.confirm_simulated_fill(
                        signal=signal,
                        result=fill_result,
                        transaction_id=txn_id,
                    )
                elif outcome == TransactionOutcome.UNKNOWN:
                    try:
                        resolved_store.quarantine_transaction(
                            transaction_id=txn_id,
                            records=txn_records,
                            record_identity=record_identity,
                            reason=str(exc),
                        )
                    except PaperQuarantinePersistenceError as quarantine_exc:
                        logger.critical(
                            "WTSE paper trading quarantine persistence failed for decision %s (symbol=%s); keeping transaction %s quarantined in memory: %s",
                            decision.decision_id,
                            symbol,
                            txn_id,
                            quarantine_exc,
                        )
                    resolved_orch.mark_simulated_fill_unknown(
                        signal=signal,
                        result=fill_result,
                        transaction_id=txn_id,
                        reason=str(exc),
                        old_cash=old_cash,
                        old_peak=old_peak,
                        had_price=had_price,
                        old_price=old_price,
                        had_meta=had_meta,
                        old_meta=old_meta,
                    )
                    logger.critical(
                        "Paper trading transaction outcome UNKNOWN for decision %s (symbol=%s); portfolio quarantined until explicit reconciliation: %s",
                        decision.decision_id,
                        symbol,
                        exc,
                    )
                    return WTSEPaperTradeResult(
                        decision_id=decision.decision_id,
                        symbol=symbol,
                        market=market,
                        status=WTSEPaperTradeStatus.ERROR,
                        reasons=(
                            f"Transaction outcome unknown; portfolio quarantined until explicit reconciliation: {exc}",
                        ),
                    )
                else:
                    if portfolio_mgr is not None and fill_result is not None:
                        from paper_trading.contracts.ledger import PositionStatus

                        if fill_result.position_entry.status == PositionStatus.CLOSED:
                            portfolio_mgr.rollback_close(
                                fill_result.position_entry,
                                fill_result.pnl_entry,
                                old_cash=old_cash,
                                old_peak=old_peak,
                                old_max_drawdown=old_max_drawdown,
                            )
                        else:
                            portfolio_mgr.rollback_open(
                                fill_result.position_entry,
                                fill_result.pnl_entry,
                                old_cash=old_cash,
                                old_peak=old_peak,
                                old_max_drawdown=old_max_drawdown,
                                had_price=had_price,
                                old_price=old_price,
                                had_meta=had_meta,
                                old_meta=old_meta,
                            )
                    resolved_orch.rollback_simulated_fill(
                        session_id=session_id,
                        signal_id=signal_id,
                        fill_id=fill_result.fill.fill_id,
                        transaction_id=txn_id,
                    )
                    resolved_orch.fail_simulated_fill(
                        signal=signal,
                        result=fill_result,
                        transaction_id=txn_id,
                        reason=str(exc),
                    )
                    logger.error(
                        "Paper trading store write failed for decision %s (symbol=%s): %s",
                        decision.decision_id,
                        symbol,
                        exc,
                    )
                    return WTSEPaperTradeResult(
                        decision_id=decision.decision_id,
                        symbol=symbol,
                        market=market,
                        status=WTSEPaperTradeStatus.ERROR,
                        reasons=(f"Store write failed: {exc}",),
                    )

    except PaperIntegrityError as exc:
        logger.error("Paper trading transaction blocked by storage integrity failure: %s", exc)
        return WTSEPaperTradeResult(
            decision_id=decision.decision_id,
            symbol=symbol,
            market=market,
            status=WTSEPaperTradeStatus.ERROR,
            reasons=(f"Storage integrity failure: {exc}",),
        )

    # 9. Optional Prediction Validation Logging
    logged_preds_count = 0
    prediction_logged = False
    if auto_log_predictions:
        try:
            if prediction_store is not None:
                val_store = prediction_store
            else:
                v_base_dir = Path(
                    os.getenv("PREDICTION_VALIDATION_STORAGE_DIR", "data/prediction_validation")
                ).resolve()
                val_store = FilePredictionValidationStore(base_dir=v_base_dir)
            log_res = log_wtse_directional_predictions(
                decision,
                store=val_store,
                horizons=prediction_horizons,
                reference_price=float(fill_result.fill.fill_price),
            )
            prediction_logged = log_res.logged
            logged_preds_count = len(log_res.prediction_ids)
        except Exception as exc:
            logger.warning("Failed to auto-log prediction for WTSE decision %s: %s", decision.decision_id, exc)

    return WTSEPaperTradeResult(
        decision_id=decision.decision_id,
        symbol=symbol,
        market=market,
        status=WTSEPaperTradeStatus.FILLED,
        executed=True,
        side=fill_result.fill.side.value,
        order_id=fill_result.fill.request_id,
        fill_id=fill_result.fill.fill_id,
        fill_price=round(fill_result.fill.fill_price, 4),
        quantity=round(fill_result.fill.quantity, 4),
        notional=round(fill_result.fill.notional, 4),
        commission=round(fill_result.fill.commission, 4),
        reasons=(),
        prediction_logged=prediction_logged,
        predictions_count=logged_preds_count,
        metadata={
            "session_id": session_id,
            "regime": decision.regime.value,
            "strategy_id": decision.strategy_id,
            "strategy_name": decision.strategy_name,
            "slippage": round(fill_result.fill.slippage, 4),
            "spread": round(fill_result.fill.spread, 4),
        },
    )


def _paper_storage_dir_for_market(market: str) -> Path:
    return resolve_paper_storage_dir(market)


def load_current_position_for_engine(
    symbol: str,
    market: str,
    *,
    store: FilePaperTradingStore | None = None,
) -> PositionLedgerEntry | None:
    """Read the single open ledger position for engine context.

    Returns None when no store exists, no position exists, or duplicate rows exist.
    Duplicate exits are refused explicitly by the adapters.
    """
    try:
        if store is None:
            storage_dir = _paper_storage_dir_for_market(market.strip().lower())
            if not storage_dir.exists():
                return None
            quote_cur = "PKR" if is_psx_market(market) else "USDT"
            store = FilePaperTradingStore(
                base_dir=storage_dir,
                market_id=market.strip().lower(),
                quote_currency=quote_cur,
            )
        rows = store.open_positions_for_symbol(symbol, market)
        return rows[-1] if len(rows) == 1 else None
    except Exception as exc:
        logger.warning("Could not load current paper position for engine context: %s", exc)
        return None


def auto_paper_trade_wtse_decisions(
    decisions: Sequence[WTSEDecision],
    *,
    store: FilePaperTradingStore | None = None,
    orchestrator: PaperTradingOrchestrator | None = None,
    settings: AppSettings | None = None,
    enabled: bool | None = None,
    auto_log_predictions: bool = False,
    prediction_store: FilePredictionValidationStore | None = None,
    prediction_horizons: Sequence[HorizonConfig] = DEFAULT_VALIDATION_HORIZONS,
) -> tuple[WTSEPaperTradeResult, ...]:
    """Execute simulated paper trades across a sequence of WTSEDecision objects."""
    results: list[WTSEPaperTradeResult] = []
    for d in decisions:
        res = auto_paper_trade_wtse_decision(
            d,
            store=store,
            orchestrator=orchestrator,
            settings=settings,
            enabled=enabled,
            auto_log_predictions=auto_log_predictions,
            prediction_store=prediction_store,
            prediction_horizons=prediction_horizons,
        )
        results.append(res)
    return tuple(results)


class WTSEPaperTradingAdapter:
    """High-level service orchestrator managing WTSE paper trading simulations."""

    def __init__(
        self,
        *,
        settings: AppSettings | None = None,
        base_dir: Path | str | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._base_dir = Path(base_dir or os.getenv("PAPER_TRADING_STORAGE_DIR", "data/paper_trading")).resolve()
        self._stores: dict[str, FilePaperTradingStore] = {}

    def get_store(self, market_id: str) -> FilePaperTradingStore:
        """Get or initialize market-isolated FilePaperTradingStore."""
        m_id = market_id.strip().lower()
        if m_id not in self._stores:
            m_dir = resolve_paper_storage_dir(m_id, base_dir=self._base_dir)
            quote_cur = "PKR" if is_psx_market(m_id) else "USDT"
            self._stores[m_id] = FilePaperTradingStore(
                base_dir=m_dir,
                market_id=m_id,
                quote_currency=quote_cur,
            )
        return self._stores[m_id]

    def execute(
        self,
        decision: WTSEDecision,
        *,
        enabled: bool | None = None,
        auto_log_predictions: bool = False,
    ) -> WTSEPaperTradeResult:
        """Execute paper trade for a single WTSEDecision."""
        # Avoid creating a store directory for out-of-scope markets.
        store = (
            self.get_store(decision.market)
            if is_execution_market_allowed(decision.market)
            else None
        )
        return auto_paper_trade_wtse_decision(
            decision,
            store=store,
            settings=self._settings,
            enabled=enabled,
            auto_log_predictions=auto_log_predictions,
        )

    def execute_batch(
        self,
        decisions: Sequence[WTSEDecision],
        *,
        enabled: bool | None = None,
        auto_log_predictions: bool = False,
    ) -> tuple[WTSEPaperTradeResult, ...]:
        """Execute paper trades across a batch of WTSEDecision objects."""
        return auto_paper_trade_wtse_decisions(
            decisions,
            settings=self._settings,
            enabled=enabled,
            auto_log_predictions=auto_log_predictions,
        )

    def list_open_positions(self, market_id: str) -> tuple[PositionLedgerEntry, ...]:
        """List open paper positions for a given market."""
        store = self.get_store(market_id)
        from paper_trading.contracts.ledger import PositionStatus

        return tuple(p for p in store.list_positions() if p.status == PositionStatus.OPEN)
