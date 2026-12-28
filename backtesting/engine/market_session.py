"""Market session validation for backtest replay.

Enforces active, timezone-aware trading hours per market:
- PSX (Pakistan Stock Exchange): Mon-Fri 09:30-15:30 Asia/Karachi.
  - Opening boundary: 09:30:00 is inclusive (allowed).
  - Closing boundary: 15:30:00 is exclusive (closed).
  - Weekends (Saturday, Sunday) are closed.
  - Naive, missing, or invalid timestamps fail closed.
- Crypto Spot: 24/7/365 continuous trading (always open).
- Architecture constraint (TD-BT-01): isolated from paper_trading.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

PSX_TIMEZONE = "Asia/Karachi"
PSX_SESSION_OPEN_TIME = time(9, 30, 0)
PSX_SESSION_CLOSE_TIME = time(15, 30, 0)
KARACHI_TZ = ZoneInfo(PSX_TIMEZONE)


@dataclass(frozen=True, slots=True)
class MarketSessionResult:
    """Diagnostic result of backtesting market session validation."""

    is_open: bool
    market_id: str
    reason: str
    message: str = ""

    @property
    def blocks_execution(self) -> bool:
        """True when execution is forbidden outside market hours."""
        return not self.is_open


def is_psx_market(market_id: str | None) -> bool:
    """Return True if market_id identifies the Pakistan Stock Exchange."""
    if not market_id:
        return False
    mid = market_id.strip().lower()
    return (
        mid == "psx"
        or "psx" in mid.split(":")
        or mid.startswith("psx")
        or mid.endswith("psx")
        or "equity:psx" in mid
    )


def validate_psx_session(
    timestamp: datetime | None,
    *,
    market_id: str = "equity:psx",
    inclusive_close: bool = False,
) -> MarketSessionResult:
    """Validate whether timestamp falls within permitted PSX trading session.

    Session Rules:
    - Timezone: Asia/Karachi (UTC+5).
    - Permitted Weekdays: Monday (0) through Friday (4).
    - Weekends: Saturday (5) -> weekend:saturday, Sunday (6) -> weekend:sunday.
    - Session Hours: 09:30:00 to 15:30:00 PKT.
    - Naive / missing timestamps fail closed.
    """
    if timestamp is None:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="missing_timestamp",
            message="PSX session rejected: missing timestamp (fail closed)",
        )

    if not isinstance(timestamp, datetime):
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="invalid_timestamp",
            message=f"PSX session rejected: timestamp must be a datetime, got {type(timestamp).__name__}",
        )

    if timestamp.tzinfo is None or timestamp.tzinfo.utcoffset(timestamp) is None:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="naive_timestamp_rejected",
            message="PSX session rejected: naive timestamp without timezone is not permitted (fail closed)",
        )

    local_dt = timestamp.astimezone(KARACHI_TZ)
    weekday = local_dt.weekday()

    if weekday == 5:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="weekend:saturday",
            message=f"PSX session closed on Saturday ({local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')})",
        )
    if weekday == 6:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="weekend:sunday",
            message=f"PSX session closed on Sunday ({local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')})",
        )

    local_time = local_dt.time()

    if local_time < PSX_SESSION_OPEN_TIME:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="outside_session_hours:before_open",
            message=f"PSX session closed before open ({local_dt.strftime('%H:%M:%S')} < 09:30:00 PKT)",
        )

    if inclusive_close:
        if local_time > PSX_SESSION_CLOSE_TIME:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="outside_session_hours:after_close",
                message=f"PSX session closed after close ({local_dt.strftime('%H:%M:%S')} > 15:30:00 PKT)",
            )
    else:
        if local_time >= PSX_SESSION_CLOSE_TIME:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="outside_session_hours:at_or_after_close",
                message=f"PSX session closed at or after close ({local_dt.strftime('%H:%M:%S')} >= 15:30:00 PKT)",
            )

    return MarketSessionResult(
        is_open=True,
        market_id=market_id,
        reason="psx_session_open",
        message=f"PSX session open at {local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')}",
    )
