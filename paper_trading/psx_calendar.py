"""Authoritative and versioned PSX exchange calendar and holiday registry.

Citations & Authoritative Sources:
- Pakistan Stock Exchange (PSX) Annual Trading & Clearing Holidays Circulars:
  - Notice PSX/N-1345, PSX/N-1398, PSX/N-401 (Annual Exchange Holidays).
- Federal Government of Pakistan, Cabinet Division Public Holidays Notifications:
  - Notification No. 10-01/2024-Min-II (Gazetting May 28 as Youm-e-Takbeer public holiday).
- State Bank of Pakistan (SBP) Banking Policy & Regulations Department (BPRD)
  Annual Bank Holiday Notices (January 1, July 1 accounts closures).
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import Field

from models.common import PlatformModel

PSX_CALENDAR_VERSION: str = "2026.1"
SUPPORTED_CALENDAR_YEARS: frozenset[int] = frozenset({2024, 2025, 2026})


class HolidayStatus(StrEnum):
    """Classification of exchange holiday certainty."""

    CONFIRMED_GAZETTED = "confirmed_gazetted"
    TENTATIVE_LUNAR = "tentative_lunar"
    SPECIAL_CLOSURE = "special_closure"


class PSXHolidayEntry(PlatformModel):
    """Structured record for a PSX trading holiday or scheduled closure."""

    date: date
    name: str = Field(min_length=1)
    status: HolidayStatus
    gazetted_ref: str = Field(min_length=1)
    notes: str = ""


# Fixed Gregorian statutory holidays and bank closures observed every year
_FIXED_ANNUAL_HOLIDAYS: tuple[tuple[int, int, str, str], ...] = (
    (1, 1, "Bank Holiday", "SBP BPRD Circular / Annual Accounts Closing"),
    (2, 5, "Kashmir Solidarity Day", "Federal Cabinet Division Gazetted Holiday"),
    (3, 23, "Pakistan Day", "Federal Cabinet Division Gazetted Holiday"),
    (5, 1, "Labour Day", "Federal Cabinet Division Gazetted Holiday"),
    (
        5,
        28,
        "Youm-e-Takbeer",
        "Federal Cabinet Division Notification No. 10-01/2024-Min-II / PSX Circular",
    ),
    (7, 1, "Bank Holiday", "SBP BPRD Circular / Half-Yearly Accounts Closing"),
    (8, 14, "Independence Day", "Federal Cabinet Division Gazetted Holiday"),
    (9, 6, "Defence Day", "Federal Cabinet Division Special Commemoration"),
    (11, 9, "Iqbal Day", "Federal Cabinet Division Gazetted Holiday"),
    (12, 25, "Quaid-e-Azam Day / Christmas", "Federal Cabinet Division Gazetted Holiday"),
)

# Year-specific variable and lunar holidays (Subject to Moon Sighting / Ruet-e-Hilal)
_YEARLY_VARIABLE_HOLIDAYS: dict[int, tuple[PSXHolidayEntry, ...]] = {
    2024: (
        PSXHolidayEntry(
            date=date(2024, 2, 8),
            name="General Elections",
            status=HolidayStatus.SPECIAL_CLOSURE,
            gazetted_ref="PSX Notice Ref No. PSX/N-142",
            notes="General Elections nationwide holiday",
        ),
        PSXHolidayEntry(
            date=date(2024, 4, 10),
            name="Eid-ul-Fitr",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-401",
        ),
        PSXHolidayEntry(
            date=date(2024, 4, 11),
            name="Eid-ul-Fitr",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-401",
        ),
        PSXHolidayEntry(
            date=date(2024, 4, 12),
            name="Eid-ul-Fitr",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-401",
        ),
        PSXHolidayEntry(
            date=date(2024, 6, 17),
            name="Eid-ul-Adha",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-682",
        ),
        PSXHolidayEntry(
            date=date(2024, 6, 18),
            name="Eid-ul-Adha",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-682",
        ),
        PSXHolidayEntry(
            date=date(2024, 6, 19),
            name="Eid-ul-Adha",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-682",
        ),
        PSXHolidayEntry(
            date=date(2024, 7, 16),
            name="Ashura (9th Moharram)",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-788",
        ),
        PSXHolidayEntry(
            date=date(2024, 7, 17),
            name="Ashura (10th Moharram)",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-788",
        ),
        PSXHolidayEntry(
            date=date(2024, 9, 17),
            name="Eid Milad-un-Nabi",
            status=HolidayStatus.CONFIRMED_GAZETTED,
            gazetted_ref="PSX Notice Ref No. PSX/N-1021",
        ),
    ),
    2025: (
        PSXHolidayEntry(
            date=date(2025, 3, 28),
            name="Juma-Tul-Wida",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 3, 31),
            name="Eid-ul-Fitr",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 4, 1),
            name="Eid-ul-Fitr",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 4, 2),
            name="Eid-ul-Fitr",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 6, 6),
            name="Eid-ul-Adha",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 6, 7),
            name="Eid-ul-Adha",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 6, 8),
            name="Eid-ul-Adha",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 7, 5),
            name="Ashura (9th Moharram)",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 7, 6),
            name="Ashura (10th Moharram)",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2025, 9, 5),
            name="Eid Milad-un-Nabi",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Tentative Calendar 2025",
            notes="Subject to crescent sighting",
        ),
    ),
    2026: (
        PSXHolidayEntry(
            date=date(2026, 3, 20),
            name="Juma-Tul-Wida",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2026, 3, 21),
            name="Eid-ul-Fitr",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2026, 3, 22),
            name="Eid-ul-Fitr",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2026, 3, 23),
            name="Eid-ul-Fitr (Day 3 / Pakistan Day)",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Overlaps with Pakistan Day",
        ),
        PSXHolidayEntry(
            date=date(2026, 5, 27),
            name="Eid-ul-Adha",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2026, 5, 28),
            name="Eid-ul-Adha (Youm-e-Takbeer overlap)",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Overlaps with Youm-e-Takbeer",
        ),
        PSXHolidayEntry(
            date=date(2026, 5, 29),
            name="Eid-ul-Adha",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2026, 6, 25),
            name="Ashura (9th Moharram)",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2026, 6, 26),
            name="Ashura (10th Moharram)",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
        PSXHolidayEntry(
            date=date(2026, 8, 25),
            name="Eid Milad-un-Nabi",
            status=HolidayStatus.TENTATIVE_LUNAR,
            gazetted_ref="PSX Calendar Forecast 2026",
            notes="Subject to Ruet-e-Hilal crescent sighting",
        ),
    ),
}


def is_verified_calendar_year(year: int) -> bool:
    """Return True if year is within supported, verified calendar manifests."""
    return year in SUPPORTED_CALENDAR_YEARS


def get_psx_holiday(target_date: date) -> PSXHolidayEntry | None:
    """Return PSXHolidayEntry if target_date is an observed PSX holiday, else None."""
    month = target_date.month
    day = target_date.day

    # 1. Check fixed annual statutory holidays
    for f_month, f_day, name, ref in _FIXED_ANNUAL_HOLIDAYS:
        if month == f_month and day == f_day:
            return PSXHolidayEntry(
                date=target_date,
                name=name,
                status=HolidayStatus.CONFIRMED_GAZETTED,
                gazetted_ref=ref,
            )

    # 2. Check year-specific variable and lunar holidays
    year_entries = _YEARLY_VARIABLE_HOLIDAYS.get(target_date.year, ())
    for entry in year_entries:
        if entry.date == target_date:
            return entry

    return None


def list_psx_holidays(year: int) -> tuple[PSXHolidayEntry, ...]:
    """Return all known PSX holidays for given year in chronological order."""
    result: list[PSXHolidayEntry] = []

    # Add fixed annual
    for f_month, f_day, name, ref in _FIXED_ANNUAL_HOLIDAYS:
        try:
            d = date(year, f_month, f_day)
            result.append(
                PSXHolidayEntry(
                    date=d,
                    name=name,
                    status=HolidayStatus.CONFIRMED_GAZETTED,
                    gazetted_ref=ref,
                )
            )
        except ValueError:
            continue

    # Add variable
    result.extend(_YEARLY_VARIABLE_HOLIDAYS.get(year, ()))

    # Deduplicate by date (keep entry with more specific notes if overlap)
    unique_by_date: dict[date, PSXHolidayEntry] = {}
    for entry in result:
        if entry.date not in unique_by_date:
            unique_by_date[entry.date] = entry
        else:
            # Prefer tentative lunar over fixed if overlapping or combine name
            existing = unique_by_date[entry.date]
            combined_name = f"{existing.name} / {entry.name}" if existing.name != entry.name else existing.name
            unique_by_date[entry.date] = PSXHolidayEntry(
                date=entry.date,
                name=combined_name,
                status=existing.status,
                gazetted_ref=f"{existing.gazetted_ref}; {entry.gazetted_ref}",
                notes=existing.notes or entry.notes,
            )

    return tuple(sorted(unique_by_date.values(), key=lambda e: e.date))
