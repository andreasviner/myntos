"""Posted GL cumulative and year-to-date balance queries for reconciliation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ORE, ZERO


async def _cumulative_balances(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    account_numbers: tuple[str, ...],
    journal_id: str | None = None,
    use_gl_posting_date: bool = False,
) -> dict[str, tuple[Decimal, Decimal]]:
    """Cumulative posted ``(debit, credit)`` per account number up to ``as_of``."""
    date_column = (
        Transaction.gl_posting_date if use_gl_posting_date else Transaction.transaction_date
    )
    query = (
        select(
            Account.account_number,
            func.coalesce(func.sum(TransactionLine.debit), ZERO),
            func.coalesce(func.sum(TransactionLine.credit), ZERO),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            date_column <= as_of,
            Account.account_number.in_(account_numbers),
        )
        .group_by(Account.account_number)
    )
    if journal_id is not None:
        query = query.where(Journal.journal_id == journal_id)
    rows = (await db.execute(query)).all()
    return {
        str(num): (Decimal(str(dr)).quantize(ORE), Decimal(str(cr)).quantize(ORE))
        for num, dr, cr in rows
    }


async def _year_period_balances(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    month_to: int,
    account_numbers: tuple[str, ...],
) -> dict[str, tuple[Decimal, Decimal]]:
    """Posted ``(debit, credit)`` for financial year ``year``, periods ``1..month_to``.

    Matches :func:`myntos.amelding.reconcile.ledger_payroll_totals` so YTD wage
    accounts reconcile apples-to-apples against monthly A-melding/A07 totals
    even when reconciling mid-month before a posted run's payday.
    """
    rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.financial_year == year,
                Transaction.period >= 1,
                Transaction.period <= month_to,
                Transaction.posted_at.is_not(None),
                Account.account_number.in_(account_numbers),
            )
            .group_by(Account.account_number)
        )
    ).all()
    return {
        str(num): (Decimal(str(dr)).quantize(ORE), Decimal(str(cr)).quantize(ORE))
        for num, dr, cr in rows
    }
