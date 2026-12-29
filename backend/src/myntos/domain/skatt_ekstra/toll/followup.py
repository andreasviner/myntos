"""What a person should know about a declaration before they reverse it or book it again.

Read from the ledger, the period locks and the VAT returns every time, and nothing is
said unless those can tell. Two mistakes in vouchers booked before 2026-12-25 are looked
for. Duty and freight on 2400 without a supplier is on the voucher itself. Import VAT on
a basis without duty is not: those declarations have one mixed amount, and only a person
knows whether any of it is duty, so ``vat_basis_source`` says how the basis was made and
nothing here calls the VAT wrong.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.ledger.chart import PAYABLES_ACCOUNT
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    PeriodLock,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva import naering
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.skatt_ekstra._common import ZERO
from myntos.domain.skatt_ekstra.models import CustomsDeclaration

#: Where booking puts the VAT basis when nobody names another account. Decides which of a
#: farm's two VAT returns a declaration without a voucher will be in.
DEFAULT_COST_ACCOUNT = "4000"

ReversalBlock = Literal["aar_avsluttet", "periode_laast"]


@dataclass(frozen=True)
class FollowUp:
    """The facts beside one declaration."""

    # Duty and freight its voucher left on 2400 without a supplier.
    without_supplier: Decimal | None = None
    # The VAT return for the declaration's period is filed, from here or elsewhere.
    vat_return_filed: bool = False
    # Why the voucher cannot be reversed as things stand.
    reversal_blocked_by: ReversalBlock | None = None


@dataclass
class _Voucher:
    cost_account: str = DEFAULT_COST_ACCOUNT
    without_supplier: Decimal = ZERO


async def follow_ups(
    db: AsyncSession, *, company: Company, rows: Sequence[CustomsDeclaration]
) -> dict[int, FollowUp]:
    """:class:`FollowUp` for each of ``rows``, keyed by declaration id."""
    if not rows:
        return {}
    booked = [row for row in rows if row.status == "bokfort" and row.transaction_pk is not None]
    vouchers = await _vouchers(db, company, [row.transaction_pk for row in booked])
    last_settled = (
        await _last_payment_without_supplier(db, company)
        if any(voucher.without_supplier > ZERO for voucher in vouchers.values())
        else None
    )
    blocks = await _blocked_months(db, company) if booked else _Blocks()
    closed_terms = await naering.closed_terms(db, company)
    setup = await naering.load(db, company)

    found: dict[int, FollowUp] = {}
    for row in rows:
        day = row.declaration_date
        voucher = vouchers.get(row.transaction_pk or 0, _Voucher())
        # A payment on 2400 without a supplier may have settled this amount. Nothing links
        # the two, so after one of those the voucher alone does not say what is still wrong.
        open_since_booking = last_settled is None or last_settled < day
        found[row.id] = FollowUp(
            without_supplier=(
                voucher.without_supplier
                if voucher.without_supplier > ZERO and open_since_booking
                else None
            ),
            vat_return_filed=any(
                termin.contains(day)
                and category != Meldingskategori.OMVENDT_AVGIFTSPLIKT.value
                and (
                    not setup.is_split or category == setup.of_line(day, voucher.cost_account).value
                )
                for category, termin in closed_terms
            ),
            reversal_blocked_by=blocks.on(day) if row.status == "bokfort" else None,
        )
    return found


async def _vouchers(
    db: AsyncSession, company: Company, voucher_pks: Sequence[int | None]
) -> dict[int, _Voucher]:
    if not voucher_pks:
        return {}
    lines = await db.execute(
        select(
            TransactionLine.transaction_pk,
            Account.account_number,
            TransactionLine.party_id,
            TransactionLine.tax_code_id,
            TransactionLine.credit,
        )
        .join(Account, Account.id == TransactionLine.account_id)
        .where(Account.company_id == company.id, TransactionLine.transaction_pk.in_(voucher_pks))
    )
    found: dict[int, _Voucher] = {}
    for voucher_pk, account_number, party_pk, tax_code_pk, credit in lines:
        voucher = found.setdefault(int(voucher_pk), _Voucher())
        if tax_code_pk is not None:
            voucher.cost_account = str(account_number)
        if account_number == PAYABLES_ACCOUNT and party_pk is None:
            voucher.without_supplier += credit
    return found


async def _last_payment_without_supplier(db: AsyncSession, company: Company) -> date | None:
    """The last standing debit on 2400 with no supplier, reversals and reversed ones apart."""
    reversal = aliased(Transaction)
    latest: date | None = await db.scalar(
        select(func.max(Transaction.gl_posting_date))
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .join(Account, Account.id == TransactionLine.account_id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id)
            .where(
                reversal.reverses_transaction_pk == Transaction.id,
                reversal.posted_at.is_not(None),
            )
            .exists(),
            Account.account_number == PAYABLES_ACCOUNT,
            TransactionLine.party_id.is_(None),
            TransactionLine.debit > ZERO,
        )
    )
    return latest


@dataclass(frozen=True)
class _Blocks:
    closed_years: frozenset[int] = frozenset()
    locked_months: frozenset[tuple[int, int]] = frozenset()

    def on(self, day: date) -> ReversalBlock | None:
        if day.year in self.closed_years:
            return "aar_avsluttet"
        return "periode_laast" if (day.year, day.month) in self.locked_months else None


async def _blocked_months(db: AsyncSession, company: Company) -> _Blocks:
    closed = await db.scalars(
        select(FinancialYear.year).where(
            FinancialYear.company_id == company.id, FinancialYear.closed_at.is_not(None)
        )
    )
    locked = await db.execute(
        select(PeriodLock.year, PeriodLock.month).where(
            PeriodLock.company_id == company.id, PeriodLock.locked_at.is_not(None)
        )
    )
    return _Blocks(
        closed_years=frozenset(closed),
        locked_months=frozenset((year, month) for year, month in locked),
    )
