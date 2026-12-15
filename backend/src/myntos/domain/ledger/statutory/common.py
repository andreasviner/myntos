"""Shared period resolution, clock, and decimal helpers for statutory reports."""

from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger.errors import InvalidReportPeriodError
from myntos.domain.ledger.models import Company, FinancialYear

ZERO = Decimal("0.00")
_OSLO = ZoneInfo("Europe/Oslo")


def today_in_norway() -> date:
    """Current calendar date in Europe/Oslo."""
    return utc_now().astimezone(_OSLO).date()


def _today_in_norway() -> date:
    """Resolve ``today_in_norway`` via the package so test monkeypatches apply."""
    pkg = sys.modules.get("myntos.domain.ledger.statutory")
    fn = getattr(pkg, "today_in_norway", today_in_norway)
    return fn()


def _to_decimal(value: object) -> Decimal:
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return value.quantize(ZERO)
    return Decimal(str(value)).quantize(ZERO)


def _record_sort_key(record_id: str | None) -> tuple[int, str]:
    raw = record_id or ""
    if raw.isdigit():
        return (int(raw), raw)
    return (0, raw.zfill(18))


async def default_period(db: AsyncSession, company: Company) -> tuple[date, date]:
    """The latest financial year of ``company``, or the current calendar year if none exists."""
    latest = await db.scalar(
        select(FinancialYear)
        .where(FinancialYear.company_id == company.id)
        .order_by(FinancialYear.year.desc())
        .limit(1)
    )
    if latest is not None:
        return latest.start_date, latest.end_date
    year = _today_in_norway().year
    return date(year, 1, 1), date(year, 12, 31)


async def resolve_period(
    db: AsyncSession,
    company: Company,
    start_date: date | None,
    end_date: date | None,
) -> tuple[date, date]:
    """Validate an optional ``(fra, til)`` pair, defaulting to the company's latest year."""
    if start_date is None and end_date is None:
        return await default_period(db, company)
    if start_date is None or end_date is None:
        raise InvalidReportPeriodError("oppgi både fra-dato og til-dato for perioden")
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")
    return start_date, end_date
