"""Time helpers.

Everything the application stores is UTC. The only reason this module exists
is :func:`as_utc`: PostgreSQL returns ``TIMESTAMPTZ`` as an aware datetime,
SQLite (used by the test suite) silently drops the offset and returns a naive
one. Comparing the two raises ``TypeError``, so every datetime that comes back
out of the database goes through :func:`as_utc` before it is compared with
:func:`utc_now`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import overload
from zoneinfo import ZoneInfo

# Norwegian business days, deadlines, and ZIP timestamps follow Europe/Oslo.
OSLO = ZoneInfo("Europe/Oslo")


def utc_now() -> datetime:
    """The current instant, timezone-aware, in UTC."""
    return datetime.now(UTC)


def oslo_today() -> date:
    """Today's calendar date in Norway (Europe/Oslo)."""
    return utc_now().astimezone(OSLO).date()


@overload
def add_years(moment: datetime, years: int) -> datetime: ...


@overload
def add_years(moment: date, years: int) -> date: ...


def add_years(moment: date | datetime, years: int) -> date | datetime:
    """Add ``years`` calendar years, clamping 29 February to 28 February on non-leap years."""
    try:
        return moment.replace(year=moment.year + years)
    except ValueError:
        return moment.replace(year=moment.year + years, day=28)


def zip_datetime(moment: datetime) -> tuple[int, int, int, int, int, int]:
    """Convert ``moment`` to a ZIP-compatible local timestamp tuple (year >= 1980)."""
    local = as_utc(moment).astimezone(OSLO)
    return (max(1980, local.year), local.month, local.day, local.hour, local.minute, local.second)


def as_utc(moment: datetime) -> datetime:
    """Interpret a datetime read from the database as UTC.

    A naive value can only have come from a backend that discarded the offset
    on write, and every value we write is UTC, so attaching UTC is a
    restoration, not a guess.
    """
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
