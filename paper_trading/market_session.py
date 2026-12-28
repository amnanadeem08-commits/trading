"""Market session validation gate for paper trading.

Enforces active, timezone-aware trading hours per market:
- PSX (Pakistan Stock Exchange): Mon-Fri 09:30-15:30 Asia/Karachi.
  - Opening boundary: 09:30:00 is inclusive (allowed).
  - Closing boundary: 15:30:00 is exclusive (closed).
  - Weekends (Saturday, Sunday) are closed.
  - Naive, missing, or invalid timestamps fail closed.
  - Exchange holidays and Friday prayer split sessions are currently
    unsupported due to lack of holiday calendar data in the repository.
- Crypto Spot: 24/7/365 continuous trading (always open).
- PMEX: Unsupported / bypassed.
"""

from __future__ import annotations

from datetime import datetime, time
import logging
from zoneinfo import ZoneInfo

from pydantic import Field

from connectors.psx_foundation import (
    PSX_SESSION_CLOSE_TIME,
    PSX_SESSION_OPEN_TIME,
    PSX_TIMEZONE,
)
from models.common import PlatformModel
from paper_trading.psx_calendar import (
    get_psx_holiday,
    is_verified_calendar_year,
)

logger = logging.getLogger(__name__)

KARACHI_TZ = ZoneInfo(PSX_TIMEZONE)

# Friday Regular Market Timings (PKT) based on PSX KATS/JASDEC Operating Procedures
FRIDAY_MORNING_PRE_OPEN_START = time(9, 0, 0)
FRIDAY_MORNING_PRE_OPEN_END = time(9, 15, 0)
FRIDAY_MORNING_MATCHING_END = time(9, 17, 0)
FRIDAY_MORNING_CONTINUOUS_END = time(12, 0, 0)
FRIDAY_PRAYER_BREAK_END = time(14, 15, 0)
FRIDAY_AFTERNOON_PRE_OPEN_END = time(14, 30, 0)
FRIDAY_AFTERNOON_MATCHING_END = time(14, 32, 0)
FRIDAY_AFTERNOON_CONTINUOUS_END = time(16, 30, 0)


class MarketSessionResult(PlatformModel):
    """Structured diagnostic result of market session validation."""

    is_open: bool
    market_id: str
    reason: str
    local_time: datetime | None = None
    session_open: str = "09:30"
    session_close: str = "15:30"
    timezone: str = PSX_TIMEZONE
    message: str = Field(default="")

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


def is_crypto_market(market_id: str | None) -> bool:
    """Return True if market_id identifies a crypto spot/futures market."""
    if not market_id:
        return False
    mid = market_id.strip().lower()
    parts = set(mid.split(":"))
    return bool(
        parts.intersection({"crypto", "binance", "spot", "btc"})
        or "crypto" in mid
        or "binance" in mid
        or mid == "spot"
    )


def is_pmex_market(market_id: str | None) -> bool:
    """Return True if market_id identifies PMEX."""
    if not market_id:
        return False
    mid = market_id.strip().lower()
    return mid == "pmex" or "pmex" in mid.split(":")


def validate_psx_session(
    timestamp: datetime | None,
    *,
    market_id: str = "equity:psx",
    inclusive_close: bool = False,
) -> MarketSessionResult:
    """Validate whether timestamp falls within permitted PSX trading session.

    Session Contract:
    - Timezone: Asia/Karachi (UTC+5, no DST).
    - Permitted Weekdays: Monday (0) through Friday (4).
    - Weekends: Saturday (5) -> weekend:saturday, Sunday (6) -> weekend:sunday.
    - Session Hours: 09:30:00 to 15:30:00 PKT.
      - Before open (< 09:30:00) -> outside_session_hours:before_open
      - At open (== 09:30:00) -> psx_session_open (inclusive)
      - During session (09:30:00 <= t < 15:30:00) -> psx_session_open
      - At or after close (>= 15:30:00) -> outside_session_hours:at_or_after_close (exclusive)
    - Naive timestamps (tzinfo is None) -> naive_timestamp_rejected (fail closed)
    - Missing timestamp (None) -> missing_timestamp (fail closed)
    - Invalid timestamp type -> invalid_timestamp (fail closed)

    Limitations:
    - Exchange holidays, Friday prayer split sessions, and special Ramadan
      trading schedules are not implemented (no holiday calendar in repo).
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

    # Convert timezone-aware datetime to Asia/Karachi
    local_dt = timestamp.astimezone(KARACHI_TZ)
    weekday = local_dt.weekday()

    # 1. Calendar year verification (fail closed for unverified schedules)
    if not is_verified_calendar_year(local_dt.year):
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="unverified_exchange_schedule",
            local_time=local_dt,
            message=f"PSX session rejected: calendar year {local_dt.year} is unverified in exchange schedule registry (fail closed)",
        )

    # 2. Observed exchange holidays
    holiday = get_psx_holiday(local_dt.date())
    if holiday is not None:
        clean_name = (
            holiday.name.lower()
            .replace(" ", "_")
            .replace("/", "_")
            .replace("(", "")
            .replace(")", "")
            .strip("_")
        )
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason=f"exchange_holiday:{clean_name}",
            local_time=local_dt,
            message=f"PSX closed for exchange holiday: {holiday.name} ({holiday.gazetted_ref})",
        )

    # 3. Weekends (Saturday / Sunday)
    if weekday == 5:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="weekend:saturday",
            local_time=local_dt,
            message=f"PSX session closed on Saturday ({local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')})",
        )
    if weekday == 6:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="weekend:sunday",
            local_time=local_dt,
            message=f"PSX session closed on Sunday ({local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')})",
        )

    local_time = local_dt.time()

    # 3. Friday Multi-Phase Schedule (KATS / JASDEC Regular Market)
    if weekday == 4:
        if local_time < FRIDAY_MORNING_PRE_OPEN_START:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="outside_session_hours:before_open",
                local_time=local_dt,
                session_open="09:17",
                session_close="16:30",
                message=f"PSX Friday session closed before open ({local_dt.strftime('%H:%M:%S')} < 09:00:00 PKT)",
            )
        if local_time < FRIDAY_MORNING_PRE_OPEN_END:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="psx_pre_open",
                local_time=local_dt,
                session_open="09:17",
                session_close="16:30",
                message="PSX Friday morning session in pre-open (order entry only; continuous matching closed)",
            )
        if local_time < FRIDAY_MORNING_MATCHING_END:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="psx_order_matching",
                local_time=local_dt,
                session_open="09:17",
                session_close="16:30",
                message="PSX Friday morning session in order matching uncross (continuous trading closed)",
            )
        if local_time < FRIDAY_MORNING_CONTINUOUS_END:
            return MarketSessionResult(
                is_open=True,
                market_id=market_id,
                reason="psx_session_open",
                local_time=local_dt,
                session_open="09:17",
                session_close="12:00",
                message=f"PSX Friday morning continuous trading open at {local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')}",
            )
        if local_time < FRIDAY_PRAYER_BREAK_END:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="friday_prayer_break",
                local_time=local_dt,
                session_open="14:32",
                session_close="16:30",
                message=f"PSX closed for Friday Juma prayer break ({local_dt.strftime('%H:%M:%S')} in 12:00-14:15 PKT)",
            )
        if local_time < FRIDAY_AFTERNOON_PRE_OPEN_END:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="psx_pre_open",
                local_time=local_dt,
                session_open="14:32",
                session_close="16:30",
                message="PSX Friday afternoon session in pre-open (order entry only; continuous matching closed)",
            )
        if local_time < FRIDAY_AFTERNOON_MATCHING_END:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="psx_order_matching",
                local_time=local_dt,
                session_open="14:32",
                session_close="16:30",
                message="PSX Friday afternoon session in order matching uncross (continuous trading closed)",
            )
        if local_time < FRIDAY_AFTERNOON_CONTINUOUS_END:
            return MarketSessionResult(
                is_open=True,
                market_id=market_id,
                reason="psx_session_open",
                local_time=local_dt,
                session_open="14:32",
                session_close="16:30",
                message=f"PSX Friday afternoon continuous trading open at {local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')}",
            )
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="outside_session_hours:at_or_after_close",
            local_time=local_dt,
            session_open="09:17",
            session_close="16:30",
            message=f"PSX Friday session closed after close ({local_dt.strftime('%H:%M:%S')} >= 16:30:00 PKT)",
        )

    # 4. Monday through Thursday Standard Schedule
    if local_time < PSX_SESSION_OPEN_TIME:
        return MarketSessionResult(
            is_open=False,
            market_id=market_id,
            reason="outside_session_hours:before_open",
            local_time=local_dt,
            message=f"PSX session closed before open ({local_dt.strftime('%H:%M:%S')} < 09:30:00 PKT)",
        )

    if inclusive_close:
        if local_time > PSX_SESSION_CLOSE_TIME:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="outside_session_hours:after_close",
                local_time=local_dt,
                message=f"PSX session closed after close ({local_dt.strftime('%H:%M:%S')} > 15:30:00 PKT)",
            )
    else:
        if local_time >= PSX_SESSION_CLOSE_TIME:
            return MarketSessionResult(
                is_open=False,
                market_id=market_id,
                reason="outside_session_hours:at_or_after_close",
                local_time=local_dt,
                message=f"PSX session closed at or after close ({local_dt.strftime('%H:%M:%S')} >= 15:30:00 PKT)",
            )

    return MarketSessionResult(
        is_open=True,
        market_id=market_id,
        reason="psx_session_open",
        local_time=local_dt,
        message=f"PSX session open at {local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')}",
    )


def validate_market_session(
    market_id: str | None,
    timestamp: datetime | None,
    *,
    inclusive_close: bool = False,
) -> MarketSessionResult:
    """Validate market session for a given market_id and timestamp.

    - PSX: Enforces Mon-Fri 09:30-15:30 Asia/Karachi session hours.
    - Crypto Spot: Continuous 24/7/365 trading (always open).
    - PMEX: Unsupported / bypassed (fail closed).
    - Unknown markets: Fail closed with unknown_market_rejected reason.
    """
    if is_psx_market(market_id):
        return validate_psx_session(
            timestamp,
            market_id=market_id or "equity:psx",
            inclusive_close=inclusive_close,
        )
    if is_pmex_market(market_id):
        return MarketSessionResult(
            is_open=False,
            market_id=market_id or "pmex",
            reason="pmex_unsupported",
            message="PMEX market is unsupported and bypassed",
        )
    if is_crypto_market(market_id):
        return MarketSessionResult(
            is_open=True,
            market_id=market_id or "crypto:binance",
            reason="crypto_24_7",
            message="Crypto Spot market is open 24/7/365",
        )
    return MarketSessionResult(
        is_open=False,
        market_id=market_id or "unknown",
        reason="unknown_market_rejected",
        message=f"Market session rejected for unknown market: {market_id}",
    )


def is_valid_closing_mark_off_hours(
    market_id: str | None,
    quote_time: datetime | None,
    as_of: datetime | None = None,
    *,
    max_off_hours_window_seconds: float = 259_200.0,  # 72 hours (standard weekend duration)
) -> bool:
    """Return True if quote_time represents a valid off-hours closing mark for market_id.

    Contract:
    - PSX equity: When the market session is closed at as_of (night or weekend),
      the most recent closing quote observed at or prior to session close is valid
      for valuation until the next session open, provided it is within 72 hours.
    - Crypto Spot: Continuous 24/7 trading; there are no market closures, so
      closing marks do not apply (standard active TTL always applies).
    - Other/None: Fail closed (returns False).
    """
    if quote_time is None:
        return False
    if is_crypto_market(market_id):
        return False
    if not is_psx_market(market_id):
        return False

    ref_time = as_of or datetime.now(KARACHI_TZ)
    if ref_time.tzinfo is None or quote_time.tzinfo is None:
        return False

    session = validate_psx_session(ref_time, market_id=market_id or "equity:psx")
    if session.is_open:
        # Market is actively open; regular session TTL must be enforced!
        return False

    elapsed = (ref_time - quote_time).total_seconds()
    if elapsed < 0:
        return False
    return elapsed <= max_off_hours_window_seconds
