"""Reopening closed financial years and listing year-close lifecycle history.

Split out of :mod:`myntos.domain.arsoppgjor.closing` to keep each module focused
and under the modularity limit. Both :func:`reopen_year` and :func:`list_years`
remain re-exported from :mod:`myntos.domain.arsoppgjor.closing`.
"""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.arsoppgjor._years import (
    require_financial_year as _locked_financial_year,
)
from myntos.domain.arsoppgjor.errors import (
    ReopeningReasonRequiredError,
    YearNotReopenableError,
)
from myntos.domain.arsoppgjor.models import FinancialYearEvent, YearAction
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID
from myntos.domain.ledger.models import Company, FinancialYear, Journal, Transaction


async def reopen_year(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    reason: str,
    confirmed: bool,
    created_by_user_id: int | None = None,
) -> list[Transaction]:
    """Unlock a closed year by reversing its closing under a company lock, and say who and why."""
    from myntos.domain.arsoppgjor.closing import DISPOSITION_VOUCHER_TYPE

    # Serialize close/reopen across years for this company so a concurrent close of
    # a later year cannot race with the later_closed check or reversal posting.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())

    financial_year = await _locked_financial_year(db, company, year, for_update=True)
    if financial_year.closed_at is None:
        raise YearNotReopenableError(f"regnskapsåret {year} er ikke avsluttet")
    later_closed = await db.scalar(
        select(func.min(FinancialYear.year)).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year > year,
            FinancialYear.closed_at.is_not(None),
        )
    )
    if later_closed is not None:
        raise YearNotReopenableError(
            f"regnskapsåret {int(later_closed)} er avsluttet og bygger på {year}. "
            f"Gjenåpne {int(later_closed)} først"
        )
    cleaned = reason.strip()
    if len(cleaned) < 10 or not confirmed:
        raise ReopeningReasonRequiredError(
            "gjenåpning av et avsluttet år krever en begrunnelse og en bekreftelse på at "
            "årsregnskapet ikke er fastsatt. Er det fastsatt, rettes feilen i inneværende år"
        )

    reversal = aliased(Transaction, name="closing_reversal")
    standing = list(
        await db.scalars(
            select(Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == CLOSING_JOURNAL_ID,
                Transaction.financial_year == year,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                ~select(reversal.id)
                .where(reversal.reverses_transaction_pk == Transaction.id)
                .exists(),
            )
            .order_by(
                # The disposition first, then the tax: undone in the opposite
                # order of the doing, so the voucher numbers read as a story.
                case((Transaction.voucher_type == DISPOSITION_VOUCHER_TYPE, 0), else_=1),
                Transaction.id.desc(),
            )
        )
    )
    originals = [
        await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
        for voucher_pk in standing
    ]
    for original in originals:
        await period_locks.require_period_open(db, company=company, on=original.gl_posting_date)

    financial_year.closed_at = None
    await db.flush()

    reversals: list[Transaction] = []
    for original in originals:
        undone = posting.build_reversal(
            original,
            transaction_id=await ledger_service._next_voucher_number(db, original.journal_id, year),
            gl_posting_date=original.gl_posting_date,
            period=original.period,
            financial_year=year,
            description=f"Gjenåpning {year}: reversering av {original.transaction_id}",
        )
        undone.reverses_transaction_pk = original.id
        undone.created_by_user_id = created_by_user_id
        posting.post(undone)
        db.add(undone)
        await db.flush()
        reversals.append(undone)

    db.add(
        FinancialYearEvent(
            company_id=company.id,
            financial_year=year,
            action=YearAction.GJENAPNET.value,
            user_id=created_by_user_id,
            reason=cleaned[:1000],
        )
    )
    await db.flush()
    return reversals


async def list_years(db: AsyncSession, *, company: Company) -> list[object]:
    """List every financial year for ``company`` with its close/reopen audit events."""
    from myntos.domain.arsoppgjor.closing import YearStatus

    years = list(
        await db.scalars(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id)
            .order_by(FinancialYear.year)
        )
    )
    events = list(
        await db.scalars(
            select(FinancialYearEvent)
            .where(FinancialYearEvent.company_id == company.id)
            .order_by(FinancialYearEvent.id)
        )
    )
    return [
        YearStatus(
            year=fy.year,
            start_date=fy.start_date,
            end_date=fy.end_date,
            closed_at=fy.closed_at,
            events=[e for e in events if e.financial_year == fy.year],
        )
        for fy in years
    ]
