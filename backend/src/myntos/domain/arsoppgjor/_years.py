"""Shared financial-year lookups for årsoppgjør and agricultural modules."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.arsoppgjor.errors import FinancialYearNotFoundError
from myntos.domain.ledger.models import Company, FinancialYear


async def find_financial_year(
    db: AsyncSession, company: Company, year: int
) -> FinancialYear | None:
    """Return ``company``'s :class:`FinancialYear` row for ``year``, or ``None``."""
    found: FinancialYear | None = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id, FinancialYear.year == year
        )
    )
    return found


async def require_financial_year(db: AsyncSession, company: Company, year: int) -> FinancialYear:
    """Return ``company``'s :class:`FinancialYear` row for ``year`` or raise 404."""
    found = await find_financial_year(db, company, year)
    if found is None:
        raise FinancialYearNotFoundError(f"selskapet har ikke noe regnskapsår {year} i Myntos")
    return found
