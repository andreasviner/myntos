"""Official Norwegian public holidays (lov om helligdager og helligdagsfred).

Used to shift statutory filing and payment deadlines (MVA-melding,
skattemelding, aksjonærregisteroppgave, årsregnskap, forskuddsskatt) off
weekends and public holidays onto the next Norwegian business day
(skatteforvaltningsloven / domstolloven § 149 / skattebetalingsloven § 10-2).

Pure standard-library date arithmetic with zero I/O or external dependencies:

- Fixed public holidays (lov om helligdager og helligdagsfred § 2 and lov om
  1 og 17 mai som høgtidsdager):
  1 January, 1 May, 17 May, 25 December, 26 December.
- Movable Christian holidays derived from Gregorian Easter Sunday via the
  Anonymous Gregorian algorithm (Meeus/Jones/Butcher):
  Skjærtorsdag (-3), Langfredag (-2), 1. påskedag (0), 2. påskedag (+1),
  Kristi himmelfartsdag (+39), 1. pinsedag (+49), 2. pinsedag (+50).

Julaften (24 Dec) and nyttårsaften (31 Dec) are not statutory public holidays
before afternoon and are deliberately not treated as full-day holidays here.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from types import MappingProxyType


def easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday (1. påskedag) for ``year``.

    Uses the Anonymous Gregorian algorithm (Meeus/Jones/Butcher), which is
    exact for every year in the Gregorian calendar (1583 onwards).
    """
    if year < 1583:
        raise ValueError(f"Gregorian Easter is only defined from 1583 onwards, got {year}")
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month, day = divmod(h + weekday_offset - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=256)
def norwegian_public_holidays(year: int) -> MappingProxyType[date, str]:
    """Return a read-only mapping of ``date -> Norwegian name`` for ``year``.

    When a movable holiday coincides with a fixed holiday (for example,
    Kristi himmelfartsdag or 2. pinsedag falling on 17 May, or 1. pinsedag
    falling on 17 May), both names are joined so callers inspecting the map
    never silently lose either holiday.
    """
    easter = easter_sunday(year)
    entries: list[tuple[date, str]] = [
        (date(year, 1, 1), "Første nyttårsdag"),
        (easter - timedelta(days=3), "Skjærtorsdag"),
        (easter - timedelta(days=2), "Langfredag"),
        (easter, "Første påskedag"),
        (easter + timedelta(days=1), "Andre påskedag"),
        (date(year, 5, 1), "Arbeidernes dag"),
        (date(year, 5, 17), "Grunnlovsdagen"),
        (easter + timedelta(days=39), "Kristi himmelfartsdag"),
        (easter + timedelta(days=49), "Første pinsedag"),
        (easter + timedelta(days=50), "Andre pinsedag"),
        (date(year, 12, 25), "Første juledag"),
        (date(year, 12, 26), "Andre juledag"),
    ]
    holidays: dict[date, str] = {}
    for day, name in sorted(entries, key=lambda pair: pair[0]):
        if day in holidays:
            holidays[day] = f"{holidays[day]} / {name}"
        else:
            holidays[day] = name
    return MappingProxyType(holidays)


def is_norwegian_public_holiday(day: date) -> bool:
    """Return True if ``day`` is an official Norwegian public holiday."""
    return day in norwegian_public_holidays(day.year)


def is_norwegian_business_day(day: date) -> bool:
    """Return True if ``day`` is a weekday (Mon-Fri) and not a Norwegian public holiday."""
    return day.weekday() < 5 and not is_norwegian_public_holiday(day)


def next_norwegian_business_day(day: date) -> date:
    """Return ``day`` if it is a Norwegian business day, else the next one.

    Skips Saturdays, Sundays, and all fixed and movable Norwegian public
    holidays, rolling cleanly across month and year boundaries (for instance
    31 December or 1 January).
    """
    current = day
    while not is_norwegian_business_day(current):
        current += timedelta(days=1)
    return current
