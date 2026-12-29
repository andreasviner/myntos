"""Database locking, Journal creation, duplicate guards, and voucher posting for tax bookings."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Protocol

from sqlalchemy import exists, not_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    TAX_JOURNAL_DESCRIPTION,
    TAX_JOURNAL_ID,
    TAX_JOURNAL_TYPE,
)
from myntos.domain.ledger.errors import CompanyNotFoundError, InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)


class _PlannedLineLike(Protocol):
    @property
    def account_number(self) -> str: ...
    @property
    def description(self) -> str: ...
    @property
    def debit(self) -> Decimal: ...
    @property
    def credit(self) -> Decimal: ...


async def _tax_journal(db: AsyncSession, company: Company, *, for_update: bool = False) -> Journal:
    """Return ``company``'s ``BILAG`` journal, creating it inside a savepoint on first use."""
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == TAX_JOURNAL_ID
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    journal = await db.scalar(stmt)
    if journal is not None:
        return journal
    journal = Journal(
        company_id=company.id,
        journal_id=TAX_JOURNAL_ID,
        description=TAX_JOURNAL_DESCRIPTION,
        journal_type=TAX_JOURNAL_TYPE,
    )
    try:
        async with db.begin_nested():
            db.add(journal)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(stmt)
        if existing is not None:
            return existing
        raise
    if for_update:
        locked = await db.scalar(stmt)
        if locked is not None:
            return locked
    return journal


def _forskuddsskatt_source_document_id(
    *, income_year: int, payment_date: date, amount: Decimal, term: int | None
) -> str:
    if term is not None:
        return f"FORSKUDDSSKATT-{income_year}-T{term}"
    return f"FORSKUDDSSKATT-{income_year}-{payment_date.isoformat()}-{amount:.2f}"


def _skatteoppgjor_source_document_id(income_year: int) -> str:
    return f"SKATTEOPPGJOR-{income_year}"


def _duplicate_forskuddsskatt_message(
    *, income_year: int, term: int | None, voucher_no: str
) -> str:
    if term is not None:
        return (
            f"Forskuddsskatt for {income_year} ({term}. termin) er allerede bokført "
            f"(bilag {voucher_no}). Reverser bilaget først dersom du skal bokføre på nytt."
        )
    return (
        f"Denne betalingen av forskuddsskatt for {income_year} er allerede bokført "
        f"(bilag {voucher_no}). Reverser bilaget først dersom du skal bokføre på nytt."
    )


def _duplicate_skatteoppgjor_message(*, income_year: int, voucher_no: str) -> str:
    return (
        f"Skatteoppgjør for {income_year} er allerede bokført (bilag {voucher_no}). "
        "Reverser bilaget først dersom du skal bokføre på nytt."
    )


async def _find_standing_tax_voucher(
    db: AsyncSession,
    *,
    company: Company,
    voucher_type: str,
    source_document_id: str,
) -> Transaction | None:
    """Return an unreversed posted tax voucher matching ``(company, voucher_type, source_id)``."""
    rev = aliased(Transaction)
    rev_journal = aliased(Journal)
    stmt = (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            Transaction.voucher_type == voucher_type,
            Transaction.source_document_id == source_document_id,
            not_(
                exists(
                    select(rev.id)
                    .join(rev_journal, rev_journal.id == rev.journal_id)
                    .where(
                        rev_journal.company_id == company.id,
                        rev.reverses_transaction_pk == Transaction.id,
                        rev.posted_at.is_not(None),
                    )
                )
            ),
        )
        .order_by(Transaction.id.desc())
        .limit(1)
    )
    found: Transaction | None = await db.scalar(stmt)
    return found


async def _ensure_active_accounts(
    db: AsyncSession, company: Company, numbers: set[str]
) -> dict[str, Account]:
    resolved: dict[str, Account] = {}
    for number in sorted(numbers):
        account = await kontoplan.ensure_seeded_account(db, company=company, number=number)
        if not account.is_active:
            raise InactiveAccountError(
                f"konto {account.account_number} ({account.description}) er deaktivert. "
                "Aktiver kontoen under Kontoplan før du bokfører."
            )
        resolved[number] = account
    return resolved


async def _lock_and_prepare_tax_posting(
    db: AsyncSession,
    *,
    company: Company,
    posting_date: date,
) -> tuple[Company, FinancialYear, Journal]:
    """Acquire ``Company -> FinancialYear -> Journal(BILAG)`` in canonical lock order."""
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    year = await ledger_service.ensure_financial_year(
        db, company, posting_date.year, on=posting_date
    )
    journal = await _tax_journal(db, company, for_update=True)
    return company, year, journal


async def _post_tax_voucher(
    db: AsyncSession,
    *,
    company: Company,
    journal: Journal,
    year: FinancialYear,
    posting_date: date,
    description: str,
    voucher_type: str,
    source_document_id: str,
    lines: tuple[_PlannedLineLike, ...],
    created_by_user_id: int | None,
) -> Transaction:
    accounts = await _ensure_active_accounts(db, company, {line.account_number for line in lines})
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, year.year),
        financial_year=year.year,
        period=posting_date.month,
        transaction_date=posting_date,
        gl_posting_date=posting_date,
        description=description[:255],
        voucher_type=voucher_type,
        source_document_id=source_document_id,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = [
        TransactionLine(
            record_id=str(index),
            account=accounts[line.account_number],
            description=line.description[:255],
            debit=line.debit,
            credit=line.credit,
        )
        for index, line in enumerate(lines, start=1)
    ]
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction
