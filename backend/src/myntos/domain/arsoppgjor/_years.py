"""Shared financial-year lookups and pure validation helpers for årsoppgjør modules."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.arsoppgjor.errors import FinancialYearNotFoundError
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import AlreadyReversedError
from myntos.domain.ledger.models import Company, FinancialYear, Journal, Transaction

_MAX_ARSOPPGJOR_AMOUNT = Decimal("999999999999.99")


def decimal_problem(value: Decimal, step: Decimal, what: str) -> str | None:
    """Validate that ``value`` is finite, non-negative, bounded, and matches ``step``."""
    if not value.is_finite():
        return f"{what} må være et gyldig tall"
    if value < 0:
        return f"{what} kan ikke være negativ"
    if value > _MAX_ARSOPPGJOR_AMOUNT:
        return f"{what} er for stort"
    try:
        quantized = value.quantize(step)
    except InvalidOperation:
        return f"{what} er for stort"
    if value != quantized:
        return f"{what} har for mange desimaler"
    return None


def income_year_last_day(company: Company, year: int) -> date:
    """The income year's last day: 31 December, or a wound-up company's last day."""
    wound_up = company.wound_up_on
    if wound_up is not None and wound_up.year == year:
        return wound_up
    return date(year, 12, 31)


async def find_financial_year(
    db: AsyncSession, company: Company, year: int, *, for_update: bool = False
) -> FinancialYear | None:
    """Return ``company``'s :class:`FinancialYear` row for ``year``, or ``None``."""
    query = select(FinancialYear).where(
        FinancialYear.company_id == company.id, FinancialYear.year == year
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    found: FinancialYear | None = await db.scalar(query)
    return found


async def require_financial_year(
    db: AsyncSession, company: Company, year: int, *, for_update: bool = False
) -> FinancialYear:
    """Return ``company``'s :class:`FinancialYear` row for ``year`` or raise 404."""
    found = await find_financial_year(db, company, year, for_update=for_update)
    if found is None:
        raise FinancialYearNotFoundError(f"selskapet har ikke noe regnskapsår {year} i Myntos")
    return found


async def reverse_standing_voucher(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pk: int,
    description_prefix: str,
    created_by_user_id: int | None,
) -> Transaction:
    """Post a mirror reversal for an annual/standing voucher inside an open year and period.

    Verifies the financial year and posting period are open via
    :func:`ledger_service.ensure_financial_year`, locks the voucher's journal
    ``FOR UPDATE`` before checking for an existing reversal (returning 409
    :class:`AlreadyReversedError` instead of an integrity error on races), and
    appends the immutable mirror voucher.
    """
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
    await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    await period_locks.require_period_open(db, company=company, on=original.gl_posting_date)
    await db.execute(
        select(Journal.id)
        .where(Journal.id == original.journal_id, Journal.company_id == company.id)
        .with_for_update()
    )
    already_reversed = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already_reversed is not None:
        raise AlreadyReversedError("bilaget er allerede reversert")
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, original.financial_year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=original.financial_year,
        description=f"{description_prefix} {original.transaction_id}",
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()
    return reversal
