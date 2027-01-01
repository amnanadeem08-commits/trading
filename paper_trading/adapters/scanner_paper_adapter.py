"""Production paper trading adapter wiring scanner results to the certified paper engine."""

from __future__ import annotations

import contextlib
import logging
import math
import os
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _is_same_market(m1: str, m2: str) -> bool:
    if is_psx_market(m1) and is_psx_market(m2):
        return True
    if is_crypto_market(m1) and is_crypto_market(m2):
        return True
    return m1.strip().lower().split(":")[0] == m2.strip().lower().split(":")[0]


_SCANNER_PRICE_FIELDS: tuple[str, ...] = (
    "current_price",
    "latest_price",
    "last_close",
    "close",
    "price",
    "reference_price",
)


def extract_scanner_price(row: Mapping[str, Any]) -> float | None:
    """Extract a valid positive finite market price from a scanner result row."""
    for field in _SCANNER_PRICE_FIELDS:
        if field in row and row[field] is not None:
            val = row[field]
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                num = float(val)
                if num > 0.0 and not (math.isnan(num) or math.isinf(num)):
                    return num
            elif isinstance(val, str) and val.strip():
                try:
                    num = float(val.strip())
                    if num > 0.0 and not (math.isnan(num) or math.isinf(num)):
                        return num
                except (ValueError, TypeError):
                    continue
    return None


def extract_scanner_timestamp(row: Mapping[str, Any]) -> datetime | None:
    """Extract UTC timestamp from scanner row if present."""
    for ts_field in (
        "quote_timestamp",
        "price_timestamp",
        "bar_timestamp",
        "as_of",
        "timestamp",
        "generated_at",
        "generatedAt",
        "created_at",
        "time",
        "date",
    ):
        if ts_field in row and row[ts_field] is not None:
            val = row[ts_field]
            try:
                if isinstance(val, datetime):
                    return val if val.tzinfo is not None else val.replace(tzinfo=UTC)
                if isinstance(val, str) and val.strip():
                    dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
                    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
            except Exception:
                continue
    return None

from config.settings import AppSettings, get_settings
from models.common import utc_now
from models.decision import DecisionState
from models.risk import RiskVerdict, RiskVerdictStatus
from paper_trading.contracts.fill import FillConfig
from paper_trading.contracts.ledger import PositionStatus
from paper_trading.contracts.paper_fill import PaperFillResult
from paper_trading.contracts.paper_order import PaperOrderSide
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
from paper_trading.ledger import get_pnl_ledger, get_position_ledger
from paper_trading.market_session import (
    is_crypto_market,
    is_psx_market,
    validate_market_session,
)
from paper_trading.orchestration.orchestrator import PaperTradingOrchestrator
from paper_trading.portfolio import PaperPortfolioManager
from paper_trading.risk.gate import build_paper_risk_verdict
from paper_trading.storage.file_store import FilePaperTradingStore
from signal_engine.adapters.scanner_signal_mapper import map_scanner_dict
from signal_engine.exceptions import ScannerMappingError

logger = logging.getLogger(__name__)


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


def auto_paper_trade_scanner_results(
    scanner_results: Any,
    *,
    default_market_id: str = "crypto:binance",
    store: FilePaperTradingStore | None = None,
    orchestrator: PaperTradingOrchestrator | None = None,
    settings: AppSettings | None = None,
    enabled: bool | None = None,
    quantity: float | None = None,
    verdict: RiskVerdict | None = None,
) -> tuple[PaperFillResult, ...]:
    """Ingest scanner results and execute simulated paper trades for eligible directional signals.

    Features:
    - Feature-flag gated: bypassed if paper trading is disabled (default).
    - Mapped to ExplainableSignal via map_scanner_dict without mutating inputs.
    - Idempotent deduplication: orders/sessions deterministically keyed by signal ID.
    - Pre-fill risk gate verification via PaperRiskGate.
    - Durable persistence to FilePaperTradingStore (orders, fills, positions, pnl, journal).
    - Fail-safe isolation: catches and logs errors without raising to the caller.
    """
    app_settings = settings or get_settings()
    if not is_paper_trading_enabled(app_settings, override=enabled):
        return ()

    # Fail-closed execution scope. enabled=True never bypasses this gate.
    m_id = default_market_id.strip().lower()
    execution_scope_allowed = is_execution_market_allowed(m_id)
    if not execution_scope_allowed:
        logger.info(
            "Paper execution scope rejected market '%s': only Binance Spot (%s) is authorized. "
            "No trades will execute for this market.",
            m_id,
            EXECUTION_SCOPE_MARKET,
        )
        # Preserve PMEX and unknown-market behavior before store resolution.
        # PSX keeps read-only price ingestion for legacy valuation; execution stays blocked.
        # Legacy generic crypto may only reach an exit check for an existing record.
        if not is_psx_market(m_id) and m_id != "crypto":
            return ()

    if scanner_results is None:
        return ()

    # Handle pandas DataFrame
    if hasattr(scanner_results, "to_dict"):
        try:
            if getattr(scanner_results, "empty", False):
                return ()
            row_items: Sequence[Any] = scanner_results.to_dict(orient="records")
        except Exception as exc:
            logger.warning("Failed to convert scanner DataFrame to records: %s", exc)
            return ()
    elif isinstance(scanner_results, Sequence) and not isinstance(scanner_results, (str, bytes)):
        row_items = scanner_results
    else:
        logger.warning(
            "auto_paper_trade_scanner_results received unsupported records type: %s",
            type(scanner_results).__name__,
        )
        return ()

    if not row_items:
        return ()

    # PMEX remains unsupported and disabled for paper trading
    if m_id == "pmex":
        logger.info(
            "PMEX paper trading is disabled (PMEX futures short positions and contract multipliers are unsupported)."
        )
        return ()

    # Resolve durable store with market isolation
    if store is not None:
        resolved_store = store
    else:
        try:
            storage_dir = resolve_paper_storage_dir(m_id)
            quote_cur = "PKR" if is_psx_market(m_id) else "USDT"
            resolved_store = FilePaperTradingStore(
                base_dir=storage_dir,
                market_id=m_id,
                quote_currency=quote_cur,
            )
        except Exception as exc:
            logger.warning("Failed to initialize FilePaperTradingStore: %s", exc)
            return ()

    # Resolve orchestrator and market-isolated ledgers
    if orchestrator is not None:
        resolved_orch = orchestrator
        portfolio_mgr = getattr(resolved_orch.fill_executor, "portfolio_manager", None)
        pos_ledger = getattr(portfolio_mgr, "position_ledger", None) if portfolio_mgr else None
        pnl_ledger = getattr(portfolio_mgr, "pnl_ledger", None) if portfolio_mgr else None
    else:
        from paper_trading.ledger.pnl_ledger import PnLLedger
        from paper_trading.ledger.position_ledger import PositionLedger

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
            market_id=m_id,
            quote_currency=resolved_store.quote_currency or ("PKR" if is_psx_market(m_id) else "USDT"),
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

    results: list[PaperFillResult] = []

    # Lock boundary: hold both the manager lock and the store lock for the batch
    # so in-process and cross-process writers cannot interleave. The per-trade
    # transaction covers fill execution plus record_transaction(); on failure,
    # only that trade's ledger, cash, and peak changes are rolled back.
    manager_lock = portfolio_mgr._lock if portfolio_mgr is not None else contextlib.nullcontext()
    try:
        with manager_lock, resolved_store.transaction():
            if (
                resolved_store.unresolved_transaction_ids
                or resolved_orch.has_pending_unknown_transactions
            ):
                logger.critical(
                    "Paper trading portfolio is quarantined by unresolved transaction(s) %s; refusing new trades until explicit reconciliation.",
                    resolved_store.unresolved_transaction_ids
                    or resolved_orch.pending_unknown_transaction_ids,
                )
                return ()

            # Re-sync in-memory ledgers with fresh disk state under lock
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

            # Phase 1: Ingest current market prices for ALL rows (including HOLD, NEUTRAL, BUY, SELL)
            for row in row_items:
                if not isinstance(row, Mapping):
                    continue
                raw_mkt = str(row.get("market") or row.get("market_id") or m_id).strip().lower()
                if execution_scope_allowed:
                    if not is_execution_market_allowed(raw_mkt):
                        continue
                    if resolve_execution_market(raw_mkt) != resolve_execution_market(m_id):
                        continue
                else:
                    if raw_mkt == "pmex":
                        continue
                    if m_id is not None and not _is_same_market(m_id, raw_mkt):
                        continue
                raw_sym = str(row.get("symbol") or row.get("symbol_id") or row.get("ticker") or "").strip()
                if not raw_sym:
                    continue
                price = extract_scanner_price(row)
                if price is not None:
                    row_ts = extract_scanner_timestamp(row)
                    is_closing = bool(
                        row.get("is_closing_price")
                        or row.get("is_close")
                        or (is_psx_market(m_id) and not validate_market_session(m_id, row_ts or utc_now()).is_open)
                    )
                    if portfolio_mgr is not None:
                        portfolio_mgr.set_market_price(raw_sym, price, timestamp=row_ts, is_closing_price=is_closing)
                    if hasattr(resolved_store, "set_market_price"):
                        resolved_store.set_market_price(raw_sym, price, timestamp=row_ts, is_closing_price=is_closing)

            # Phase 2: Directional trade execution (BUY/SELL only)
            for row in row_items:
                if not isinstance(row, Mapping):
                    continue

                raw_mkt = str(row.get("market") or row.get("market_id") or m_id).strip().lower()
                if not execution_scope_allowed or not is_execution_market_allowed(raw_mkt):
                    logger.info(
                        "Skipping paper execution for market '%s': execution scope is Binance Spot only.",
                        raw_mkt,
                    )
                    continue

                # Quick pre-filter: ignore non-directional HOLD/NEUTRAL rows before mapping
                raw_sig = (
                    str(row.get("signal") or row.get("decision") or row.get("direction") or "")
                    .strip()
                    .lower()
                )
                if raw_sig in {"hold", "neutral", "wait", "ignore", "no_trade", ""}:
                    continue

                try:
                    signal = map_scanner_dict(row, default_market_id=default_market_id)
                except ScannerMappingError as exc:
                    logger.warning(
                        "Paper trading auto-wireup skipped invalid scanner row (symbol=%s): %s",
                        row.get("symbol"),
                        exc,
                    )
                    continue
                except Exception as exc:
                    logger.warning(
                        "Paper trading auto-wireup encountered error mapping row (symbol=%s): %s",
                        row.get("symbol"),
                        exc,
                    )
                    continue

                # Non-directional signals are not actionable for paper trading
                if signal.decision not in {DecisionState.BUY, DecisionState.SELL}:
                    continue

                is_exit_signal = signal.decision == DecisionState.SELL
                if is_exit_signal:
                    exit_market = resolve_execution_market(
                        signal.market_id, allow_generic_crypto=True
                    )
                    if exit_market is None:
                        logger.info(
                            "Skipping SELL signal %s: market '%s' is outside Binance Spot execution scope.",
                            signal.signal_id,
                            signal.market_id,
                        )
                        continue
                elif not is_execution_market_allowed(signal.market_id):
                    logger.info(
                        "Skipping signal %s: market '%s' is outside Binance Spot execution scope.",
                        signal.signal_id,
                        signal.market_id,
                    )
                    continue

                # Active market session gate: reject out-of-session directional trades
                session_result = validate_market_session(signal.market_id, timestamp=signal.created_at)
                if not session_result.is_open:
                    logger.info(
                        "Market session gate rejected directional trade for symbol %s (%s): %s",
                        signal.symbol_id,
                        signal.market_id,
                        session_result.reason,
                    )
                    continue

                signal_id = signal.signal_id
                session_id = f"sess_paper_{signal_id}"
                request_id = f"req_paper_{signal_id}"

                # Deterministic Deduplication: check both durable store and in-memory registry
                # before open-position checks so replays are skipped as duplicates.
                if resolved_store.has_order_for_signal(signal_id):
                    logger.debug(
                        "Signal %s already executed in durable paper store; skipping duplicate.",
                        signal_id,
                    )
                    continue

                if session_id in resolved_orch.registry.list_ids():
                    logger.debug(
                        "Session %s already in paper registry; skipping duplicate.",
                        session_id,
                    )
                    continue

                open_pos: object | None = None
                if is_exit_signal:
                    open_rows = resolved_store.open_positions_for_symbol(
                        signal.symbol_id, signal.market_id
                    )
                    if len(open_rows) > 1:
                        logger.error(
                            "Refusing automatic exit for %s (%s): multiple open positions %s exist; repair requires separate approval.",
                            signal.symbol_id,
                            signal.market_id,
                            tuple(row.position_id for row in open_rows),
                        )
                        continue
                    if open_rows:
                        open_pos = open_rows[-1]
                    if open_pos is None or open_pos.side != PaperOrderSide.BUY:
                        logger.debug(
                            "No open BUY position in a permitted market found for SELL signal on %s; skipping.",
                            signal.symbol_id,
                        )
                        continue
                    try:
                        if canonical_position_key(open_pos.market, open_pos.symbol) != canonical_position_key(
                            signal.market_id, signal.symbol_id
                        ):
                            continue
                    except ValueError:
                        continue
                elif resolved_store.open_positions_for_symbol(signal.symbol_id, signal.market_id):
                    logger.warning(
                        "Duplicate open position rejected for %s (%s): an open position already exists.",
                        signal.symbol_id,
                        signal.market_id,
                    )
                    continue

                # Risk Gate: create approved verdict if none supplied
                risk_verdict = verdict or build_paper_risk_verdict(
                    signal, status=RiskVerdictStatus.APPROVED
                )

                # Pre-validate map_signal to capture order request
                try:
                    effective_quantity = open_pos.quantity if is_exit_signal else quantity
                    order_req = resolved_orch.map_signal(
                        signal,
                        session_id=session_id,
                        request_id=request_id,
                        quantity=effective_quantity,
                    )
                except PaperMappingError as exc:
                    logger.warning(
                        "Paper order mapping rejected for symbol %s: %s",
                        signal.symbol_id,
                        exc,
                    )
                    continue
                except Exception as exc:
                    logger.warning(
                        "Unexpected mapping failure for symbol %s: %s",
                        signal.symbol_id,
                        exc,
                    )
                    continue

                portfolio_manager = resolved_orch.fill_executor.portfolio_manager

                fill_result = None
                opened = False
                txn_id = uuid.uuid4().hex
                try:
                    with portfolio_manager._lock:
                        with resolved_store._lock, resolved_store._process_lock:
                            old_cash = portfolio_manager.cash
                            old_peak = portfolio_manager._peak_equity
                            old_max_drawdown = portfolio_manager._max_drawdown
                            old_price = portfolio_manager.get_market_price(signal.symbol_id)
                            old_meta = portfolio_manager.get_market_price_metadata(signal.symbol_id)
                            had_price = old_price is not None
                            had_meta = old_meta is not None
                            session_journal_ids_before = {
                                entry.journal_id
                                for entry in resolved_orch._journal.get_by_session(session_id)
                            }

                            fill_result = resolved_orch.execute_simulated_fill(
                                signal,
                                session_id=session_id,
                                verdict=risk_verdict,
                                quantity=effective_quantity,
                                fill_timestamp=signal.created_at,
                                fill_fraction=1.0 if is_exit_signal else None,
                                transaction_id=txn_id,
                                defer_lifecycle=True,
                            )
                            opened = True

                            journal_entries = ()
                            order_to_record = order_req
                            txn_records: dict[str, list[str]] = {}
                            record_identity: dict[str, list[object]] = {}
                            try:
                                journal_entries = tuple(
                                    entry
                                    for entry in resolved_orch._journal.get_by_session(session_id)
                                    if entry.journal_id not in session_journal_ids_before
                                )
                                order_to_record = (
                                    order_req.model_copy(
                                        update={"request_id": fill_result.fill.request_id}
                                    )
                                    if order_req.request_id != fill_result.fill.request_id
                                    else order_req
                                )
                                existing_order_before = resolved_store.get_order(
                                    order_to_record.request_id
                                )
                                existing_fill_before = resolved_store.get_fill(
                                    fill_result.fill.fill_id
                                )
                                existing_journal_ids_before = {
                                    j.journal_id
                                    for j in journal_entries
                                    if resolved_store.get_journal_entry(j.journal_id) is not None
                                }
                                txn_records = {
                                    "orders": (
                                        [order_to_record.request_id]
                                        if existing_order_before is None
                                        else []
                                    ),
                                    "fills": (
                                        [fill_result.fill.fill_id]
                                        if existing_fill_before is None
                                        else []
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
                                results.append(fill_result)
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
                                        "Paper trading transaction for session %s (symbol=%s) committed despite write error; keeping manager state: %s",
                                        session_id,
                                        signal.symbol_id,
                                        exc,
                                    )
                                    resolved_orch.confirm_simulated_fill(
                                        signal=signal,
                                        result=fill_result,
                                        transaction_id=txn_id,
                                    )
                                    results.append(fill_result)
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
                                            "Paper trading quarantine persistence failed for session %s (symbol=%s); keeping transaction %s quarantined in memory: %s",
                                            session_id,
                                            signal.symbol_id,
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
                                        "Paper trading transaction outcome UNKNOWN for session %s (symbol=%s); portfolio quarantined until explicit reconciliation: %s",
                                        session_id,
                                        signal.symbol_id,
                                        exc,
                                    )
                                    break
                                else:
                                    if opened and fill_result is not None:
                                        if fill_result.position_entry.status == PositionStatus.CLOSED:
                                            portfolio_manager.rollback_close(
                                                fill_result.position_entry,
                                                fill_result.pnl_entry,
                                                old_cash=old_cash,
                                                old_peak=old_peak,
                                                old_max_drawdown=old_max_drawdown,
                                            )
                                        else:
                                            portfolio_manager.rollback_open(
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
                                    if fill_result is not None:
                                        resolved_orch.rollback_simulated_fill(
                                            session_id=session_id,
                                            signal_id=fill_result.signal_id,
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
                                        "Paper trading store write failed for session %s (symbol=%s): %s",
                                        session_id,
                                        signal.symbol_id,
                                        exc,
                                    )
                except PaperMarketSessionClosedError as exc:
                    logger.info(
                        "Paper trading market session closed for %s (%s): %s",
                        signal.symbol_id,
                        signal.market_id,
                        exc,
                    )
                    continue
                except PaperDuplicateOpenPositionError as exc:
                    logger.warning(
                        "Paper trading duplicate open position rejected for symbol %s: %s",
                        signal.symbol_id,
                        exc,
                    )
                    continue
                except PaperInsufficientCashError as exc:
                    logger.warning(
                        "Paper trading order rejected for symbol %s due to insufficient cash: %s",
                        signal.symbol_id,
                        exc,
                    )
                    continue
                except PaperRiskRejectedError as exc:
                    logger.info(
                        "Paper trading risk gate rejected simulated fill for symbol %s: %s",
                        signal.symbol_id,
                        exc,
                    )
                    continue
                except (PaperOrchestrationError, Exception) as exc:
                    logger.warning(
                        "Paper trading simulated fill failed for symbol %s: %s",
                        signal.symbol_id,
                        exc,
                    )
                    continue

    except PaperIntegrityError as exc:
        logger.error("Paper trading transaction blocked by storage integrity failure: %s", exc)
        return ()
    return tuple(results)
