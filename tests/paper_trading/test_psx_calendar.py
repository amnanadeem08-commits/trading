"""Dedicated tests for PSX Exchange Calendar and Friday Session Hardening (TASK-WTSE-007).

Verifies:
- Official PSX Friday session phases (pre-open, order matching, continuous trading, prayer break).
- Gazetted holiday closures (Youm-e-Takbeer, statutory national days, bank closures, lunar Eid/Ashura).
- Versioned calendar verification and fail-closed handling of unverified years.
- Crypto spot 24/7 continuous trading immunity.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo
import pytest

from paper_trading.market_session import validate_psx_session, validate_market_session
from paper_trading.psx_calendar import (
    HolidayStatus,
    get_psx_holiday,
    is_verified_calendar_year,
    list_psx_holidays,
)

PKT = ZoneInfo("Asia/Karachi")


# ---------------------------------------------------------------------------
# 1. Friday Session Phase Tests (KATS / JASDEC Regular Market)
# ---------------------------------------------------------------------------


def test_t01_friday_morning_pre_open_rejected():
    """Friday 09:10:00 PKT falls into morning pre-open (order entry only)."""
    dt = datetime(2026, 10, 30, 9, 10, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "psx_pre_open"
    assert res.blocks_execution is True


def test_t02_friday_morning_order_matching_rejected():
    """Friday 09:16:00 PKT falls into morning order matching uncross."""
    dt = datetime(2026, 10, 30, 9, 16, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "psx_order_matching"
    assert res.blocks_execution is True


def test_t03_friday_morning_continuous_trading_open():
    """Friday 10:30:00 PKT is in active morning continuous trading."""
    dt = datetime(2026, 10, 30, 10, 30, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is True
    assert res.reason == "psx_session_open"
    assert res.blocks_execution is False


def test_t04_friday_prayer_break_rejected():
    """Friday 12:45:00 PKT is during Friday Juma prayer break."""
    dt = datetime(2026, 10, 30, 12, 45, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "friday_prayer_break"
    assert res.blocks_execution is True


def test_t05_friday_afternoon_pre_open_rejected():
    """Friday 14:20:00 PKT is in afternoon pre-open."""
    dt = datetime(2026, 10, 30, 14, 20, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "psx_pre_open"
    assert res.blocks_execution is True


def test_t06_friday_afternoon_order_matching_rejected():
    """Friday 14:31:00 PKT is in afternoon order matching."""
    dt = datetime(2026, 10, 30, 14, 31, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "psx_order_matching"
    assert res.blocks_execution is True


def test_t07_friday_afternoon_continuous_trading_open():
    """Friday 15:15:00 PKT is in active afternoon continuous trading."""
    dt = datetime(2026, 10, 30, 15, 15, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is True
    assert res.reason == "psx_session_open"
    assert res.blocks_execution is False


def test_t08_friday_after_close_rejected():
    """Friday 16:35:00 PKT is after afternoon market close (16:30 PKT)."""
    dt = datetime(2026, 10, 30, 16, 35, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "outside_session_hours:at_or_after_close"
    assert res.blocks_execution is True


# ---------------------------------------------------------------------------
# 2. Gazetted Exchange Holiday Tests
# ---------------------------------------------------------------------------


def test_t09_psx_holiday_youm_e_takbeer_rejected():
    """May 28 (Youm-e-Takbeer) is an official public/exchange holiday."""
    # May 28, 2025 is a Wednesday
    dt = datetime(2025, 5, 28, 11, 0, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert "youm-e-takbeer" in res.reason
    assert res.blocks_execution is True


def test_t10_psx_fixed_national_holidays_rejected():
    """Fixed Gregorian gazetted holidays reject execution fail-closed."""
    holidays_to_test = [
        (datetime(2025, 2, 5, 11, 0, 0, tzinfo=PKT), "kashmir_solidarity_day"),
        (datetime(2025, 3, 23, 11, 0, 0, tzinfo=PKT), "pakistan_day"),  # Sunday but holiday
        (datetime(2025, 5, 1, 11, 0, 0, tzinfo=PKT), "labour_day"),
        (datetime(2025, 8, 14, 11, 0, 0, tzinfo=PKT), "independence_day"),
        (datetime(2025, 11, 9, 11, 0, 0, tzinfo=PKT), "iqbal_day"),
        (datetime(2025, 12, 25, 11, 0, 0, tzinfo=PKT), "quaid-e-azam_day___christmas"),
        (datetime(2025, 1, 1, 11, 0, 0, tzinfo=PKT), "bank_holiday"),
        (datetime(2025, 7, 1, 11, 0, 0, tzinfo=PKT), "bank_holiday"),
    ]
    for dt, expected_reason in holidays_to_test:
        res = validate_psx_session(dt)
        assert res.is_open is False
        assert expected_reason in res.reason, f"Failed for {dt}: got {res.reason}"


def test_t11_psx_lunar_variable_holidays_rejected():
    """Gazetted lunar Eid and Ashura holidays reject execution fail-closed."""
    # 2024 Eid-ul-Fitr (April 10, 2024 Wednesday)
    dt = datetime(2024, 4, 10, 11, 0, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert "eid-ul-fitr" in res.reason


# ---------------------------------------------------------------------------
# 3. Versioned Registry & Unverified Year Fail-Closed Tests
# ---------------------------------------------------------------------------


def test_t12_unverified_calendar_year_fails_closed():
    """Years outside verified calendar manifests fail closed."""
    # Year 2035 is outside verified manifests (2024-2026)
    dt = datetime(2035, 6, 15, 11, 0, 0, tzinfo=PKT)
    res = validate_psx_session(dt)
    assert res.is_open is False
    assert res.reason == "unverified_exchange_schedule"
    assert res.blocks_execution is True


def test_t13_calendar_registry_metadata():
    """Verify registry versioning, holiday listing, and status classification."""
    assert is_verified_calendar_year(2024) is True
    assert is_verified_calendar_year(2025) is True
    assert is_verified_calendar_year(2026) is True
    assert is_verified_calendar_year(2030) is False

    h_list = list_psx_holidays(2025)
    assert len(h_list) >= 10
    names = {h.name for h in h_list}
    assert "Youm-e-Takbeer" in names
    assert "Kashmir Solidarity Day" in names


# ---------------------------------------------------------------------------
# 4. Crypto 24/7 Immunity
# ---------------------------------------------------------------------------


def test_t14_crypto_spot_continuous_trading_on_psx_holidays():
    """Crypto spot markets trade continuously 24/7 regardless of PSX holidays."""
    # May 28, 2025 (PSX Holiday)
    dt = datetime(2025, 5, 28, 11, 0, 0, tzinfo=PKT)
    res = validate_market_session("crypto:binance", dt)
    assert res.is_open is True
    assert res.reason == "crypto_24_7"
    assert res.blocks_execution is False

    # Friday prayer break window for crypto
    dt_prayer = datetime(2026, 10, 30, 12, 45, 0, tzinfo=PKT)
    res_prayer = validate_market_session("crypto:binance", dt_prayer)
    assert res_prayer.is_open is True
    assert res_prayer.reason == "crypto_24_7"
