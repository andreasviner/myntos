"""Date scheduling and dynamic period placeholders for recurring invoices.

Placeholders let a template's line descriptions, free-text note, references,
and custom email subject/body adapt automatically to each billing period (for
example ``Driftsavtale for {periode}`` -> ``Driftsavtale for desember 2026``).
Expansion is purely deterministic and unknown ``{tokens}`` stay untouched so a
user's own curly braces never break invoice generation.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from myntos.domain.faktura.models import RecurringInterval

_MONTHS_PER_INTERVAL: Final[dict[RecurringInterval, int]] = {
    RecurringInterval.MAANEDLIG: 1,
    RecurringInterval.KVARTALSVIS: 3,
    RecurringInterval.HALVAARLIG: 6,
    RecurringInterval.AARLIG: 12,
}

_MONTH_NAMES_NB: Final[tuple[str, ...]] = (
    "januar",
    "februar",
    "mars",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "desember",
)

_MONTH_NAMES_EN: Final[tuple[str, ...]] = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\{([A-Za-zÆØÅæøå_]+)\}")


@dataclass(frozen=True)
class UpcomingRun:
    """One predicted upcoming billing date for a recurring invoice template."""

    issue_date: date
    due_date: date
    period_label: str
    is_final: bool


def advance_date(current: date, interval: RecurringInterval) -> date:
    """Advance ``current`` by one ``interval``, clamping end-of-month dates safely."""
    months = _MONTHS_PER_INTERVAL[interval]
    total_months = (current.year * 12 + (current.month - 1)) + months
    year, month_zero = divmod(total_months, 12)
    if year > date.max.year:
        return date.max
    month = month_zero + 1
    day = min(current.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def format_period_label(
    issue_date: date,
    interval: RecurringInterval,
    *,
    language: str = "nb",
) -> str:
    """Human-readable period label matching ``interval`` and ``language``."""
    en = language.strip().lower() == "en"
    if interval is RecurringInterval.MAANEDLIG:
        month_name = (
            _MONTH_NAMES_EN[issue_date.month - 1] if en else _MONTH_NAMES_NB[issue_date.month - 1]
        )
        return f"{month_name} {issue_date.year}"
    if interval is RecurringInterval.KVARTALSVIS:
        quarter = ((issue_date.month - 1) // 3) + 1
        return f"Q{quarter} {issue_date.year}"
    if interval is RecurringInterval.HALVAARLIG:
        half = 1 if issue_date.month <= 6 else 2
        return f"H{half} {issue_date.year}" if en else f"{half}. halvår {issue_date.year}"
    return str(issue_date.year)


def placeholder_values(
    *,
    issue_date: date,
    due_date: date,
    interval: RecurringInterval,
    language: str = "nb",
) -> dict[str, str]:
    """Return the case-folded placeholder substitution map for one billing date."""
    en = language.strip().lower() == "en"
    month_name = (
        _MONTH_NAMES_EN[issue_date.month - 1] if en else _MONTH_NAMES_NB[issue_date.month - 1]
    )
    quarter = f"Q{((issue_date.month - 1) // 3) + 1}"
    period = format_period_label(issue_date, interval, language=language)
    due_str = (
        due_date.isoformat() if en else f"{due_date.day:02d}.{due_date.month:02d}.{due_date.year}"
    )
    month_num = f"{issue_date.month:02d}"
    year_str = str(issue_date.year)
    return {
        "måned": month_name,
        "maaned": month_name,
        "month": month_name,
        "måned_nr": month_num,
        "maaned_nr": month_num,
        "month_num": month_num,
        "år": year_str,
        "aar": year_str,
        "year": year_str,
        "kvartal": quarter,
        "quarter": quarter,
        "periode": period,
        "period": period,
        "forfall": due_str,
        "due_date": due_str,
    }


def render_placeholders(
    text: str | None,
    *,
    issue_date: date,
    due_date: date,
    interval: RecurringInterval,
    language: str = "nb",
) -> str | None:
    """Substitute supported ``{placeholder}`` tokens in ``text``."""
    if text is None or "{" not in text:
        return text
    values = placeholder_values(
        issue_date=issue_date,
        due_date=due_date,
        interval=interval,
        language=language,
    )

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        return values.get(key, match.group(0))

    return _TOKEN_RE.sub(_replace, text)


def upcoming_schedule(
    *,
    start_date: date,
    interval: RecurringInterval,
    payment_terms_days: int,
    end_date: date | None = None,
    language: str = "nb",
    count: int = 4,
) -> list[UpcomingRun]:
    """Return up to ``count`` upcoming billing runs starting from ``start_date``."""
    if count <= 0:
        return []
    runs: list[UpcomingRun] = []
    current = start_date
    for _ in range(count):
        if end_date is not None and current > end_date:
            break
        nxt = advance_date(current, interval)
        is_final = end_date is not None and nxt > end_date
        runs.append(
            UpcomingRun(
                issue_date=current,
                due_date=current + timedelta(days=payment_terms_days),
                period_label=format_period_label(current, interval, language=language),
                is_final=is_final,
            )
        )
        current = nxt
    return runs
