"""Paper trading package exceptions."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from models.common import PlatformError


class TransactionOutcome(str, Enum):
    """Explicit durable outcome classification for a paper trading transaction."""

    COMMITTED = "committed"
    NOT_COMMITTED = "not_committed"
    UNKNOWN = "unknown"


class PaperTradingError(PlatformError):
    """Base error for the paper trading package."""

    def __init__(self, message: str, *, code: str = "paper_trading_error") -> None:
        super().__init__(message, code=code)


class PaperOrchestrationError(PaperTradingError):
    """Raised when paper orchestration cannot proceed."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="paper_orchestration_error")


class PaperExecutionScopeError(PaperOrchestrationError):
    """Raised when paper execution is requested outside the approved Binance Spot scope."""

    def __init__(
        self,
        message: str,
        *,
        market_id: str = "",
        allowed: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.market_id = market_id
        self.allowed = allowed


class PaperShortSellRejectedError(PaperOrchestrationError):
    """Raised when a SELL has no open long position to close (shorts are forbidden)."""

    def __init__(self, message: str, *, symbol: str = "") -> None:
        super().__init__(message)
        self.symbol = symbol


class PaperDuplicateOpenPositionError(PaperOrchestrationError):
    """Raised when a duplicate open position would be created or exited ambiguously."""

    def __init__(
        self,
        message: str,
        *,
        symbol: str = "",
        market: str = "",
        position_ids: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.symbol = symbol
        self.market = market
        self.position_ids = position_ids


class PaperCloseQuantityMismatchError(PaperOrchestrationError):
    """Raised when a SELL quantity does not exactly match the open long position."""

    def __init__(
        self,
        message: str,
        *,
        symbol: str = "",
        expected_quantity: float = 0.0,
        actual_quantity: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.symbol = symbol
        self.expected_quantity = expected_quantity
        self.actual_quantity = actual_quantity


class PaperRegistrationError(PaperTradingError):
    """Raised when paper session registry registration fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="paper_registration_error")


class PaperSessionNotFoundError(PaperTradingError):
    """Raised when a paper session cannot be found."""

    def __init__(self, session_id: str) -> None:
        super().__init__(
            f"Paper session not found: {session_id}",
            code="paper_session_not_found",
        )
        self.session_id = session_id


class PaperLiveTradingDisabledError(PaperTradingError):
    """Raised when live trading is enabled — paper path refuses to continue."""

    def __init__(self) -> None:
        super().__init__(
            "Live trading is enabled; paper trading path refuses to run "
            "(broker automation remains gated)",
            code="paper_live_trading_refused",
        )


class PaperMappingError(PaperTradingError):
    """Raised when a signal cannot be mapped to a paper order request."""

    def __init__(self, message: str, *, reasons: tuple[str, ...] = ()) -> None:
        detail = message if not reasons else f"{message}: {'; '.join(reasons)}"
        super().__init__(detail, code="paper_mapping_error")
        self.reasons = reasons


class PaperRiskRejectedError(PaperTradingError):
    """Raised when the pre-fill risk gate rejects (fail closed)."""

    def __init__(self, message: str, *, reasons: tuple[str, ...] = ()) -> None:
        detail = message if not reasons else f"{message}: {'; '.join(reasons)}"
        super().__init__(detail, code="paper_risk_rejected")
        self.reasons = reasons


class PaperJournalNotFoundError(PaperTradingError):
    """Raised when a journal entry cannot be found."""

    def __init__(self, journal_id: str) -> None:
        super().__init__(
            f"Paper journal entry not found: {journal_id}",
            code="paper_journal_not_found",
        )
        self.journal_id = journal_id


class PaperStorageError(PaperTradingError):
    """Raised when durable paper trading file persistence fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="paper_storage_error")


class PaperTransactionError(PaperStorageError):
    """Raised when a transaction write fails; carries identity and outcome."""

    def __init__(
        self,
        message: str,
        *,
        outcome: TransactionOutcome,
        transaction_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.outcome = outcome
        self.transaction_id = transaction_id


class PaperQuarantinePersistenceError(PaperTransactionError):
    """Raised when a durable unresolved/quarantine marker cannot be persisted."""

    def __init__(
        self,
        message: str,
        *,
        transaction_id: str | None = None,
    ) -> None:
        super().__init__(
            message,
            outcome=TransactionOutcome.UNKNOWN,
            transaction_id=transaction_id,
        )


class PaperTransactionQuarantineError(PaperStorageError):
    """Raised when a portfolio is quarantined by unresolved transactions."""

    def __init__(self, transaction_ids: tuple[str, ...]) -> None:
        joined = ", ".join(transaction_ids)
        super().__init__(
            f"Portfolio is quarantined by unresolved transaction(s): {joined}. "
            "Reconcile the transaction outcome before new trades."
        )
        self.transaction_ids = transaction_ids


class PaperStorageLockError(PaperStorageError):
    """Raised when durable paper trading cross-process lock acquisition fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class PaperRecordImmutableError(PaperStorageError):
    """Raised when an existing paper record is overwritten with differing data."""

    def __init__(self, record_id: str) -> None:
        super().__init__(f"Paper record is immutable and cannot be overwritten: {record_id}")
        self.record_id = record_id


class PaperInsufficientCashError(PaperOrchestrationError):
    """Raised when available cash cannot cover required notional plus commission for a BUY."""

    def __init__(self, message: str, *, required: float, available: float) -> None:
        super().__init__(message)
        self.required = required
        self.available = available


class PaperValuationError(PaperOrchestrationError):
    """Raised when portfolio mark-to-market valuation fails due to missing, invalid, or stale price."""

    def __init__(self, message: str, *, symbol: str, reason: str) -> None:
        super().__init__(message)
        self.symbol = symbol
        self.reason = reason

class PaperMarketMismatchError(PaperStorageError):
    """Raised when a record or operation market does not match the configured store or portfolio market."""

    def __init__(self, message: str, *, expected: str, actual: str) -> None:
        super().__init__(message)
        self.expected = expected
        self.actual = actual


class PaperCurrencyMismatchError(PaperStorageError):
    """Raised when a record or transaction quote currency conflicts with the expected currency."""

    def __init__(self, message: str, *, expected: str, actual: str) -> None:
        super().__init__(message)
        self.expected = expected
        self.actual = actual


class PaperIntegrityError(PaperStorageError):
    """Raised when an integrity check finds corrupted records, orphaned orders, or incomplete transactions."""

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.details = details or {}


class PaperConcurrencyError(PaperStorageError):
    """Raised when concurrent operations violate consistency or lock constraints."""

    def __init__(self, message: str) -> None:
        super().__init__(message)

class PaperMarketSessionClosedError(PaperTradingError):
    """Raised when market session validation rejects simulated execution outside permitted hours."""

    def __init__(
        self,
        message: str,
        *,
        market_id: str,
        reason: str,
        timestamp: datetime | None = None,
    ) -> None:
        super().__init__(message, code="paper_market_session_closed")
        self.market_id = market_id
        self.reason = reason
        self.timestamp = timestamp
