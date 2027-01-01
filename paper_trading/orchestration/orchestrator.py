"""Paper trading orchestrator — risk gate + deterministic simulated fill."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import uuid4

from config.settings import AppSettings, get_settings
from models.common import UTCDateTime, utc_now
from models.decision import DecisionState
from models.risk import RiskVerdict
from models.signal import ExplainableSignal
from paper_trading.contracts.fill import FillConfig
from paper_trading.contracts.ledger import PositionStatus
from paper_trading.contracts.paper_fill import PaperFillResult
from paper_trading.contracts.paper_order import PaperOrderRequest
from paper_trading.contracts.paper_request import (
    PaperOrchestrationRequest,
    PaperOrchestrationResult,
    PaperSessionStatus,
)
from paper_trading.contracts.paper_risk import PaperRiskGateResult
from paper_trading.contracts.portfolio import PaperPortfolioState
from paper_trading.exceptions import (
    PaperInsufficientCashError,
    PaperLiveTradingDisabledError,
    PaperMappingError,
    PaperMarketSessionClosedError,
    PaperOrchestrationError,
    PaperRegistrationError,
    PaperRiskRejectedError,
    TransactionOutcome,
)
from paper_trading.execution_scope import authorize_execution_market
from paper_trading.fill.executor import SimulatedFillExecutor
from paper_trading.journal import get_default_paper_journal_service
from paper_trading.lifecycle import get_default_paper_lifecycle_service
from paper_trading.mapping.signal_mapper import paper_order_from_signal
from paper_trading.market_session import validate_market_session
from paper_trading.registry.paper_record import PaperSessionRecord
from paper_trading.registry.paper_registry import (
    PaperSessionRegistry,
    get_paper_registry,
)
from paper_trading.risk.gate import evaluate_paper_risk_gate
from risk.engine.risk_result import RiskResult


def _fill_config_from_settings(settings: AppSettings) -> FillConfig:
    pt = settings.paper_trading
    return FillConfig(
        slippage_bps=pt.fill_slippage_bps,
        commission_bps=pt.fill_commission_bps,
        spread_bps=pt.fill_spread_bps,
        fill_fraction=pt.fill_fraction,
        initial_cash=pt.initial_cash,
        default_quantity=pt.default_quantity,
        price_freshness_psx_seconds=pt.price_freshness_psx_seconds,
        price_freshness_crypto_seconds=pt.price_freshness_crypto_seconds,
        price_freshness_default_seconds=pt.price_freshness_default_seconds,
    )


class PaperTradingOrchestrator:
    """Coordinates signal → risk gate → deterministic simulated fill.

    PAPER-003: ``authorize_fill`` / ``prepare_with_risk_gate`` fail closed on reject.
    PAPER-004: ``execute_simulated_fill`` runs fill only after risk authorization.
    """

    def __init__(
        self,
        *,
        registry: PaperSessionRegistry | None = None,
        settings: AppSettings | None = None,
        paper_adapter: object | None = None,
        fill_executor: SimulatedFillExecutor | None = None,
    ) -> None:
        self._registry = registry if registry is not None else get_paper_registry()
        self._settings = settings if settings is not None else get_settings()
        self._paper_adapter = paper_adapter
        self._fill_executor = fill_executor or SimulatedFillExecutor(
            config=_fill_config_from_settings(self._settings)
        )
        self._lifecycle = get_default_paper_lifecycle_service()
        self._journal = get_default_paper_journal_service()
        self._pending_fill_artifacts: dict[tuple[str, str], dict[str, object]] = {}
        self._pending_unknown: dict[str, dict[str, object]] = {}

    @property
    def registry(self) -> PaperSessionRegistry:
        return self._registry

    @property
    def paper_adapter(self) -> object | None:
        """Injected paper adapter reference (optional; fill uses SimulatedFillExecutor)."""
        return self._paper_adapter

    @property
    def fill_executor(self) -> SimulatedFillExecutor:
        return self._fill_executor

    @property
    def has_pending_unknown_transactions(self) -> bool:
        return bool(self._pending_unknown)

    def pending_unknown_transaction_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._pending_unknown))

    def get_portfolio_snapshot(
        self,
        *,
        current_prices: Mapping[str, float | tuple[float, UTCDateTime | None]] | None = None,
        strict: bool = False,
        timestamp: UTCDateTime | None = None,
    ) -> PaperPortfolioState:
        """Capture current portfolio state with mark-to-market valuation."""
        ts = timestamp or utc_now()
        return self._fill_executor.portfolio_manager.snapshot(
            ts,
            current_prices=current_prices,
            strict=strict,
        )

    def set_market_price(
        self,
        symbol: str,
        price: float,
        timestamp: UTCDateTime | None = None,
    ) -> None:
        """Register or update a valid market price in portfolio manager."""
        self._fill_executor.portfolio_manager.set_market_price(symbol, price, timestamp=timestamp)

    def update_market_prices(
        self,
        prices: Mapping[str, float | tuple[float, UTCDateTime | None]],
    ) -> None:
        """Batch update market prices in portfolio manager."""
        self._fill_executor.portfolio_manager.update_market_prices(prices)

    def assert_paper_safe(self) -> None:
        """Refuse to run when live trading is enabled."""
        if self._settings.feature_flags.live_trading_enabled:
            raise PaperLiveTradingDisabledError()

    def map_signal(
        self,
        signal: ExplainableSignal,
        *,
        session_id: str,
        request_id: str | None = None,
        quantity: float | None = None,
        require_reference_price_for_directional: bool = True,
    ) -> PaperOrderRequest:
        """Map signal → paper order request (raises PaperMappingError on reject)."""
        self.assert_paper_safe()
        return paper_order_from_signal(
            signal,
            session_id=session_id,
            request_id=request_id,
            quantity=quantity,
            require_reference_price_for_directional=require_reference_price_for_directional,
        )

    def evaluate_risk_gate(
        self,
        signal: ExplainableSignal,
        *,
        verdict: RiskVerdict | None = None,
        risk_result: RiskResult | None = None,
    ) -> PaperRiskGateResult:
        """Evaluate the pre-fill risk gate (does not fill)."""
        self.assert_paper_safe()
        if self._settings.paper_trading.risk_gate_required_before_fill and (
            verdict is None and risk_result is None
        ):
            return evaluate_paper_risk_gate(signal, verdict=None, risk_result=None)
        return evaluate_paper_risk_gate(signal, verdict=verdict, risk_result=risk_result)

    def authorize_fill(
        self,
        signal: ExplainableSignal,
        *,
        verdict: RiskVerdict | None = None,
        risk_result: RiskResult | None = None,
    ) -> PaperRiskGateResult:
        """Authorize continuation toward a simulated fill; fail closed on reject."""
        gate = self.evaluate_risk_gate(signal, verdict=verdict, risk_result=risk_result)
        if gate.blocks_fill:
            raise PaperRiskRejectedError(
                "Risk gate rejected; simulated fill is forbidden",
                reasons=gate.reasons,
            )
        return gate

    def execute_simulated_fill(
        self,
        signal: ExplainableSignal,
        *,
        session_id: str,
        verdict: RiskVerdict | None = None,
        risk_result: RiskResult | None = None,
        quantity: float | None = None,
        fill_timestamp: UTCDateTime | None = None,
        fill_fraction: float | None = None,
        require_reference_price_for_directional: bool = True,
        transaction_id: str | None = None,
        defer_lifecycle: bool = False,
    ) -> PaperFillResult:
        """Signal → risk gate → deterministic fill → ledgers → portfolio."""
        occurred_at = fill_timestamp or signal.created_at
        session_result = validate_market_session(signal.market_id, timestamp=occurred_at)
        if not session_result.is_open:
            raise PaperMarketSessionClosedError(
                f"Market session closed for market '{signal.market_id}': "
                f"{session_result.reason} ({session_result.message})",
                market_id=signal.market_id,
                reason=session_result.reason,
                timestamp=occurred_at,
            )
        # Binance Spot-only execution scope (defense in depth before any artifacts).
        # Generic "crypto" is accepted only on a SELL exit path; executor enforces
        # that an existing legacy long position exists and closes fully.
        if signal.decision == DecisionState.SELL:
            authorize_execution_market(signal.market_id, allow_generic_crypto=True)
        else:
            authorize_execution_market(signal.market_id)
        gate: PaperRiskGateResult | None = None
        try:
            gate = self.authorize_fill(signal, verdict=verdict, risk_result=risk_result)
            order = self.map_signal(
                signal,
                session_id=session_id,
                quantity=quantity,
                require_reference_price_for_directional=require_reference_price_for_directional,
            )
            if session_id in self._registry.list_ids():
                raise PaperRegistrationError(
                    f"Paper session already registered: {session_id}"
                )
            manager = getattr(self._fill_executor, "portfolio_manager", None)
            pre_cash = manager.cash if manager is not None else 0.0
            pre_peak = manager._peak_equity if manager is not None else 0.0
            pre_max_drawdown = manager._max_drawdown if manager is not None else 0.0
            pre_price = manager.get_market_price(order.symbol_id) if manager is not None else None
            pre_meta = (
                manager.get_market_price_metadata(order.symbol_id) if manager is not None else None
            )
            had_pre_price = pre_price is not None
            had_pre_meta = pre_meta is not None
            execution = None
            session_record = None
            journal_entry = None
            journal_created = False
            artifact_key: tuple[str, str] | None = None
            artifact_stored = False
            try:
                execution = self._fill_executor.execute(
                    order,
                    timestamp=fill_timestamp,
                    fill_fraction=fill_fraction,
                )
                status = (
                    PaperSessionStatus.PARTIALLY_FILLED
                    if fill_fraction is not None and fill_fraction < 1.0
                    else PaperSessionStatus.FILLED
                )
                result = PaperFillResult(
                    session_id=session_id,
                    signal_id=signal.signal_id,
                    symbol_id=signal.symbol_id,
                    market_id=signal.market_id,
                    decision=signal.decision,
                    status=status,
                    message="Simulated fill recorded (not financial advice; no live broker)",
                    fill=execution.fill,
                    position_entry=execution.position_entry,
                    pnl_entry=execution.pnl_entry,
                    portfolio=execution.portfolio,
                )
                orch = PaperOrchestrationResult(
                    session_id=session_id,
                    signal_id=signal.signal_id,
                    symbol_id=signal.symbol_id,
                    market_id=signal.market_id,
                    decision=signal.decision,
                    status=status,
                    message=result.message,
                )
                txn_id = transaction_id or uuid4().hex
                session_record = self._registry.register(orch)
                if hasattr(self._journal, "record_fill_accepted_tracked"):
                    journal_entry, journal_created = self._journal.record_fill_accepted_tracked(
                        signal=signal,
                        result=result,
                        gate=gate,
                    )
                else:
                    self._journal.record_fill_accepted(signal=signal, result=result, gate=gate)
                artifact_key = (session_id, result.fill.fill_id)
                self._pending_fill_artifacts[artifact_key] = {
                    "transaction_id": txn_id,
                    "session_record": session_record,
                    "journal_entry": journal_entry if journal_created else None,
                    "result": result,
                    "signal": signal,
                }
                artifact_stored = True
                if defer_lifecycle:
                    self._lifecycle.emit_fill_provisional(
                        signal=signal,
                        result=result,
                        transaction_id=txn_id,
                    )
                else:
                    confirmed = self.confirm_simulated_fill(
                        signal=signal,
                        result=result,
                        transaction_id=txn_id,
                    )
                    if not confirmed:
                        raise PaperOrchestrationError(
                            "Failed to confirm simulated fill lifecycle state"
                        )
                return result
            except BaseException:
                self._rollback_failed_execution(
                    manager=manager,
                    execution=execution,
                    session_id=session_id,
                    signal=signal,
                    pre_cash=pre_cash,
                    pre_peak=pre_peak,
                    pre_max_drawdown=pre_max_drawdown,
                    had_pre_price=had_pre_price,
                    pre_price=pre_price,
                    had_pre_meta=had_pre_meta,
                    pre_meta=pre_meta,
                    session_record=session_record,
                    journal_entry=journal_entry if journal_created else None,
                    artifact_key=artifact_key,
                    artifact_stored=artifact_stored,
                )
                raise
        except PaperRiskRejectedError as exc:
            gate = self.evaluate_risk_gate(signal, verdict=verdict, risk_result=risk_result)
            self._lifecycle.emit_fill_rejected(
                signal=signal,
                session_id=session_id,
                reason=str(exc),
                risk_reasons=exc.reasons,
                occurred_at=occurred_at,
            )
            self._journal.record_fill_rejected(
                signal=signal,
                session_id=session_id,
                reason=str(exc),
                risk_reasons=exc.reasons,
                gate=gate,
                occurred_at=occurred_at,
            )
            raise
        except (PaperMappingError, PaperOrchestrationError) as exc:
            self._lifecycle.emit_fill_rejected(
                signal=signal,
                session_id=session_id,
                reason=str(exc),
                risk_reasons=(),
                occurred_at=occurred_at,
            )
            if not isinstance(exc, PaperInsufficientCashError):
                self._journal.record_fill_rejected(
                    signal=signal,
                    session_id=session_id,
                    reason=str(exc),
                    risk_reasons=(),
                    gate=gate,
                    occurred_at=occurred_at,
                )
            raise

    def _rollback_failed_execution(
        self,
        *,
        manager: object | None,
        execution: object | None,
        session_id: str,
        signal: ExplainableSignal,
        pre_cash: float,
        pre_peak: float,
        pre_max_drawdown: float = 0.0,
        had_pre_price: bool = False,
        pre_price: tuple[float, UTCDateTime | None] | None,
        had_pre_meta: bool,
        pre_meta: dict[str, object] | None,
        session_record: PaperSessionRecord | None,
        journal_entry: object | None,
        artifact_key: tuple[str, str] | None,
        artifact_stored: bool,
    ) -> None:
        """Undo in-memory mutations when execution fails before/after artifact registration."""
        if execution is not None and manager is not None:
            position = getattr(execution, "position_entry", None)
            pnl = getattr(execution, "pnl_entry", None)
            if position is not None and pnl is not None:
                with manager._lock:
                    if position.status == PositionStatus.CLOSED:
                        manager.rollback_close(
                            position,
                            pnl,
                            old_cash=pre_cash,
                            old_peak=pre_peak,
                            old_max_drawdown=pre_max_drawdown,
                        )
                    else:
                        manager.rollback_open(
                            position,
                            pnl,
                            old_cash=pre_cash,
                            old_peak=pre_peak,
                            old_max_drawdown=pre_max_drawdown,
                            had_price=had_pre_price,
                            old_price=pre_price,
                            had_meta=had_pre_meta,
                            old_meta=pre_meta,
                        )
        if session_record is not None:
            self._registry._rollback_register(
                session_id,
                signal_id=signal.signal_id,
                expected_record=session_record,
            )
        if journal_entry is not None and hasattr(self._journal, "rollback_entry"):
            self._journal.rollback_entry(journal_entry)
        if artifact_stored and artifact_key is not None:
            self._pending_fill_artifacts.pop(artifact_key, None)

    def _validate_pending_fill_artifact(
        self,
        *,
        signal: ExplainableSignal,
        result: PaperFillResult,
        transaction_id: str,
    ) -> dict[str, object] | None:
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            return None
        key = (result.session_id, result.fill.fill_id)
        artifact = self._pending_fill_artifacts.get(key)
        if artifact is None:
            return None
        if artifact.get("transaction_id") != transaction_id:
            return None
        stored_signal = artifact.get("signal")
        stored_result = artifact.get("result")
        if stored_signal is not signal and stored_signal != signal:
            return None
        if stored_result is not result and stored_result != result:
            return None
        return artifact

    def _validate_pending_unknown_entry(
        self,
        transaction_id: str,
    ) -> tuple[dict[str, object], ExplainableSignal, PaperFillResult, dict[str, object]] | None:
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            return None
        entry = self._pending_unknown.get(transaction_id)
        if not isinstance(entry, dict):
            return None
        signal = entry.get("signal")
        result = entry.get("result")
        if not isinstance(signal, ExplainableSignal) or not isinstance(result, PaperFillResult):
            return None
        for field_name in ("old_cash", "old_peak"):
            value = entry.get(field_name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
        if not isinstance(entry.get("had_price"), bool) or not isinstance(
            entry.get("had_meta"), bool
        ):
            return None
        artifact = self._validate_pending_fill_artifact(
            signal=signal,
            result=result,
            transaction_id=transaction_id,
        )
        if artifact is None:
            return None
        return entry, signal, result, artifact

    def confirm_simulated_fill(
        self,
        *,
        signal: ExplainableSignal,
        result: PaperFillResult,
        transaction_id: str | None = None,
    ) -> bool:
        """Publish committed lifecycle events only for a verified pending fill."""
        if transaction_id is None:
            return False
        artifact = self._validate_pending_fill_artifact(
            signal=signal,
            result=result,
            transaction_id=transaction_id,
        )
        if artifact is None:
            return False
        if artifact.get("rolled_back"):
            return False
        if transaction_id in self._pending_unknown:
            return False
        key = (result.session_id, result.fill.fill_id)
        self._pending_fill_artifacts.pop(key, None)
        self._lifecycle.emit_fill_accepted(
            signal=signal,
            result=result,
            transaction_id=transaction_id,
        )
        return True

    def fail_simulated_fill(
        self,
        *,
        signal: ExplainableSignal,
        result: PaperFillResult,
        transaction_id: str | None = None,
        reason: str = "Transaction not committed",
    ) -> bool:
        """Publish NOT_COMMITTED lifecycle events only for a verified pending fill."""
        if transaction_id is None or not transaction_id.strip():
            return False
        artifact = self._validate_pending_fill_artifact(
            signal=signal,
            result=result,
            transaction_id=transaction_id,
        )
        unknown_entry = self._pending_unknown.get(transaction_id)
        unknown_matches = False
        if isinstance(unknown_entry, dict):
            stored_signal = unknown_entry.get("signal")
            stored_result = unknown_entry.get("result")
            unknown_matches = (
                (stored_signal is signal or stored_signal == signal)
                and (stored_result is result or stored_result == result)
            )
        if artifact is None and not unknown_matches:
            return False
        key = (result.session_id, result.fill.fill_id)
        if artifact is not None:
            self._pending_fill_artifacts.pop(key, None)
        if unknown_matches:
            self._pending_unknown.pop(transaction_id, None)
        self._lifecycle.emit_fill_failed(
            signal=signal,
            result=result,
            transaction_id=transaction_id,
            reason=reason,
        )
        return True

    def mark_simulated_fill_unknown(
        self,
        *,
        signal: ExplainableSignal,
        result: PaperFillResult,
        transaction_id: str,
        reason: str,
        old_cash: float,
        old_peak: float,
        had_price: bool,
        old_price: tuple[float, UTCDateTime | None] | None,
        had_meta: bool,
        old_meta: dict[str, object] | None,
    ) -> None:
        """Keep manager state untouched and mark transaction UNKNOWN/unresolved."""
        self._pending_unknown[transaction_id] = {
            "signal": signal,
            "result": result,
            "reason": reason,
            "old_cash": old_cash,
            "old_peak": old_peak,
            "had_price": had_price,
            "old_price": old_price,
            "had_meta": had_meta,
            "old_meta": old_meta,
        }
        self._lifecycle.emit_fill_unresolved(
            signal=signal,
            result=result,
            transaction_id=transaction_id,
            reason=reason,
        )

    def reconcile_pending_fill(
        self,
        transaction_id: str,
        outcome: TransactionOutcome,
    ) -> bool:
        """Apply an explicit durable reconciliation to a pending UNKNOWN fill."""
        if outcome == TransactionOutcome.UNKNOWN:
            return False
        validated = self._validate_pending_unknown_entry(transaction_id)
        if validated is None:
            return False
        entry, signal, result, artifact = validated
        reason = str(entry.get("reason") or "Transaction outcome reconciled")
        if outcome == TransactionOutcome.COMMITTED:
            if artifact.get("rolled_back"):
                return False
            self._pending_unknown.pop(transaction_id, None)
            confirmed = self.confirm_simulated_fill(
                signal=signal,
                result=result,
                transaction_id=transaction_id,
            )
            if not confirmed:
                self._pending_unknown[transaction_id] = entry
                return False
            return True
        manager = self._fill_executor.portfolio_manager
        with manager._lock:
            if result.position_entry.status == PositionStatus.CLOSED:
                manager.rollback_close(
                    result.position_entry,
                    result.pnl_entry,
                    old_cash=float(entry["old_cash"]),
                    old_peak=float(entry["old_peak"]),
                )
            else:
                manager.rollback_open(
                    result.position_entry,
                    result.pnl_entry,
                    old_cash=float(entry["old_cash"]),
                    old_peak=float(entry["old_peak"]),
                    had_price=bool(entry["had_price"]),
                    old_price=entry["old_price"],
                    had_meta=bool(entry["had_meta"]),
                    old_meta=entry["old_meta"],
                )
        self.rollback_simulated_fill(
            session_id=result.session_id,
            signal_id=result.signal_id,
            fill_id=result.fill.fill_id,
            transaction_id=transaction_id,
        )
        return self.fail_simulated_fill(
            signal=signal,
            result=result,
            transaction_id=transaction_id,
            reason=reason,
        )

    def reconcile_pending_transactions(self, store: object) -> dict[str, TransactionOutcome]:
        """Reconcile quarantined store transactions and apply outcomes locally."""
        reconcile = getattr(store, "reconcile_unresolved_transactions", None)
        if reconcile is None:
            outcomes: dict[str, TransactionOutcome] = {}
        else:
            outcomes = dict(reconcile())
        get_outcome = getattr(store, "get_transaction_outcome", None)
        for txn_id in list(self._pending_unknown):
            if txn_id in outcomes:
                continue
            store_outcome: TransactionOutcome | None = None
            if get_outcome is not None:
                try:
                    store_outcome = get_outcome(txn_id)
                except Exception:
                    store_outcome = None
            outcomes[txn_id] = (
                store_outcome if store_outcome is not None else TransactionOutcome.UNKNOWN
            )
        for txn_id, outcome in outcomes.items():
            if txn_id in self._pending_unknown and outcome in (
                TransactionOutcome.COMMITTED,
                TransactionOutcome.NOT_COMMITTED,
            ):
                self.reconcile_pending_fill(txn_id, outcome)
        return outcomes

    def rollback_simulated_fill(
        self,
        *,
        session_id: str,
        signal_id: str,
        fill_id: str,
        transaction_id: str | None = None,
    ) -> bool:
        """Undo only the exact session and journal entry created by this fill.

        Earlier successful sessions/journal entries with matching identifiers stay
        intact when no pending artifact belongs to this failed operation.
        """
        key = (session_id, fill_id)
        artifact = self._pending_fill_artifacts.get(key)
        if artifact is None:
            return False
        if transaction_id is not None and artifact.get("transaction_id") != transaction_id:
            return False
        if artifact.get("rolled_back"):
            return False
        artifact["rolled_back"] = True
        expected_record = artifact.get("session_record")
        self._registry._rollback_register(
            session_id,
            signal_id=signal_id,
            expected_record=expected_record if isinstance(expected_record, PaperSessionRecord) else None,
        )
        journal_entry = artifact.get("journal_entry")
        if journal_entry is not None and hasattr(self._journal, "rollback_entry"):
            self._journal.rollback_entry(journal_entry)
        return True

    def prepare(self, request: PaperOrchestrationRequest) -> PaperOrchestrationResult:
        """Validate safety flags and register a prepared paper session."""
        self.assert_paper_safe()
        signal = request.signal
        if not request.session_id.strip():
            raise PaperOrchestrationError("session_id must not be empty")
        if signal.signal_id.strip() == "":
            raise PaperOrchestrationError("signal.signal_id must not be empty")
        result = PaperOrchestrationResult(
            session_id=request.session_id,
            signal_id=signal.signal_id,
            symbol_id=signal.symbol_id,
            market_id=signal.market_id,
            decision=signal.decision,
            status=PaperSessionStatus.PREPARED,
            message=("Paper session prepared (simulated PnL is not a profit guarantee)"),
        )
        self._registry.register(result)
        return result

    def prepare_with_risk_gate(
        self,
        signal: ExplainableSignal,
        *,
        session_id: str,
        notes: str = "",
        verdict: RiskVerdict | None = None,
        risk_result: RiskResult | None = None,
        map_order: bool = False,
        require_reference_price_for_directional: bool = True,
    ) -> PaperOrchestrationResult:
        """Prepare a session after evaluating the risk gate (no fill)."""
        if map_order:
            self.map_signal(
                signal,
                session_id=session_id,
                require_reference_price_for_directional=require_reference_price_for_directional,
            )
        gate = self.evaluate_risk_gate(signal, verdict=verdict, risk_result=risk_result)
        if gate.blocks_fill:
            result = PaperOrchestrationResult(
                session_id=session_id,
                signal_id=signal.signal_id,
                symbol_id=signal.symbol_id,
                market_id=signal.market_id,
                decision=signal.decision,
                status=PaperSessionStatus.RISK_REJECTED,
                message=gate.message,
                risk_gate_reasons=gate.reasons,
            )
            self._registry.register(result)
            self._journal.record_risk_rejected(
                signal=signal,
                session_id=session_id,
                gate=gate,
                occurred_at=signal.created_at,
            )
            return result

        self.assert_paper_safe()
        if not session_id.strip():
            raise PaperOrchestrationError("session_id must not be empty")
        approved = PaperOrchestrationResult(
            session_id=session_id,
            signal_id=signal.signal_id,
            symbol_id=signal.symbol_id,
            market_id=signal.market_id,
            decision=signal.decision,
            status=PaperSessionStatus.RISK_APPROVED,
            message=gate.message,
            risk_gate_reasons=(),
        )
        self._registry.register(approved)
        return approved

    def prepare_from_signal(
        self,
        signal: ExplainableSignal,
        *,
        session_id: str,
        notes: str = "",
        map_order: bool = False,
        require_reference_price_for_directional: bool = True,
    ) -> PaperOrchestrationResult:
        """Prepare a session; optionally validate signal→paper mapping first."""
        if map_order:
            self.map_signal(
                signal,
                session_id=session_id,
                require_reference_price_for_directional=require_reference_price_for_directional,
            )
        return self.prepare(
            PaperOrchestrationRequest(
                session_id=session_id,
                signal=signal,
                notes=notes,
            )
        )

    def get_session(self, session_id: str) -> PaperSessionRecord:
        """Return a registered paper session."""
        return self._registry.get(session_id)

    def cancel_session_from_signal(
        self,
        *,
        signal: ExplainableSignal,
        session_id: str,
        reason: str = "cancelled",
        cancelled_at: UTCDateTime | None = None,
    ) -> PaperOrchestrationResult:
        """Cancel a prepared/risk-approved paper session (PAPER-005)."""
        self.assert_paper_safe()
        record = self._registry.get(session_id)
        if record.status in {PaperSessionStatus.FILLED, PaperSessionStatus.PARTIALLY_FILLED}:
            raise PaperOrchestrationError("Cannot cancel an already-filled paper session")
        updated = self._registry.update_status(
            session_id,
            status=PaperSessionStatus.CANCELLED,
            message=reason,
            risk_gate_reasons=(),
        )
        self._lifecycle.emit_cancellation(
            signal=signal,
            session_id=session_id,
            reason=reason,
            occurred_at=cancelled_at or signal.created_at,
        )
        self._journal.record_cancellation(
            signal=signal,
            session_id=session_id,
            reason=reason,
            occurred_at=cancelled_at or signal.created_at,
        )
        return updated.result
