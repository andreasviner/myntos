"""MVA payment recognition on account 2740 and financial-year status helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    CLOSING_JOURNAL_ID,
    OPENING_JOURNAL_ID,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import Termin, parse_period_type

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Payment:
    """The voucher that paid what a filed melding owed, or took its refund in."""

    voucher_pk: int
    voucher_no: str
    date: date


@dataclass(frozen=True)
class Settlement:
    """What the books have paid of a term's latest filed melding.

    ``unpaid`` is what is still to pay, signed as a melding is (negative: a
    refund still to come in), and zero once it is settled. ``paid_by`` is the
    voucher that settled it, set only then.
    """

    unpaid: Decimal
    paid_by: Payment | None


def termin_of_filing(filing: MvaFiling) -> Termin:
    return Termin(parse_period_type(filing.period_type), filing.year, filing.period_index)


def _payable_amount(filing: MvaFiling) -> Decimal | None:
    """Expected payment on 2740 for ``filing`` (positive owed, negative refund), or None.

    A Myntos filing always owes its rounded ``fastsatt_merverdiavgift``. An
    ``annet_program`` statement owes ``elsewhere.amount`` when recorded; when
    omitted, it owes the rounded melding sum only if Myntos posted a settlement
    voucher onto 2740 for it (otherwise nothing was moved onto 2740 and no
    expected payment amount is known).
    """
    if FilingStatus(filing.status).is_filed:
        return filing.fastsatt_merverdiavgift
    if filing.status == FilingStatus.ANNET_PROGRAM.value and filing.elsewhere is not None:
        if filing.elsewhere.amount is not None:
            return filing.elsewhere.amount
        if filing.settlement_transaction_pk is not None:
            total = ZERO
            for line in filing.lines or ():
                raw = line.get("merverdiavgift")
                if raw is not None:
                    total += Decimal(str(raw))
            return total.quantize(Decimal("0.01"))
    return None


async def financial_year_closed_at(
    db: AsyncSession, company: Company, year: int
) -> datetime | None:
    """When ``year`` was locked (closed), or ``None`` when open or not yet opened."""
    closed_at: datetime | None = await db.scalar(
        select(FinancialYear.closed_at).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year,
        )
    )
    return closed_at


async def settlement_account_balance(db: AsyncSession, company: Company) -> Decimal:
    """Cumulative posted balance on 2740 Oppgjørskonto mva (credit - debit; positive = owed)."""
    row = (
        await db.execute(
            select(func.sum(TransactionLine.debit), func.sum(TransactionLine.credit))
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number == VAT_SETTLEMENT_ACCOUNT,
                Transaction.posted_at.is_not(None),
            )
        )
    ).one()
    debit = row[0] if isinstance(row[0], Decimal) else Decimal(str(row[0] or ZERO))
    credit = row[1] if isinstance(row[1], Decimal) else Decimal(str(row[1] or ZERO))
    return (credit - debit).quantize(Decimal("0.01"))


async def payments(
    db: AsyncSession, company: Company, filed: Sequence[MvaFiling]
) -> dict[int, Settlement]:
    """``{filing id: what the books have paid of it}`` for the filed meldinger given.

    Nothing links a payment to the melding it pays. It is booked like any other
    payment («Oppgjør av mva-melding til Skatteetaten» in the register), on the
    day the money left, or arrives from a bank import or the previous
    program's books. So it is recognised by what it does: a voucher outside
    the settlement itself that moves an expected amount on 2740 the right way
    (debit for a payment, credit for a refund), dated after the term ended,
    neither reversed nor a reversal. Each voucher is used once, the earliest
    term first, so two terms with the same figure are not both paid by one
    payment.

    The expected amount follows the term's filed meldinger in the order they
    were sent. A correction replaces the melding, not the payment already
    made: a term filed at 10 000, paid, and corrected to 12 000 owes 2 000,
    and a correction down to 8 000 has 2 000 coming back. Matched against the
    latest figure alone, the paid first melding stopped counting the moment
    the correction went in, and «Før betalingen» came back offering the whole
    12 000 a second time.

    Terms marked ``annet_program`` are included when they carry a known payable
    amount (either recorded on ``elsewhere.amount`` or settled onto 2740 via
    ``settlement_transaction_pk``), so users who filed outside Myntos still get
    «Før betalingen» and automatic payment recognition on 2740.

    Only the latest filed melding of a term gets an answer; one a correction
    replaced has none, since what it owed is now the latest's to say. Pass any
    filed melding of the terms wanted: the ones before it are fetched here.
    Built 2026-11-02, so that the button goes away once the payment is in the
    books rather than inviting a second one. A payment split in two that
    matches neither step is not recognised, and the page goes on offering it.
    """
    if not filed:
        return {}
    wanted = {(f.year, f.period_type, f.period_index, f.category) for f in filed}
    max_wanted_year = max(key[0] for key in wanted)
    trackable_statuses = [s.value for s in FilingStatus if s.is_filed] + [
        FilingStatus.ANNET_PROGRAM.value
    ]
    # Load every trackable filing up through ``max_wanted_year`` so earlier terms
    # consume their own (including late) 2740 payments before later requested
    # terms are matched.
    every = await db.scalars(
        select(MvaFiling)
        .options(selectinload(MvaFiling.elsewhere))
        .where(
            MvaFiling.company_id == company.id,
            MvaFiling.year <= max_wanted_year,
            MvaFiling.status.in_(trackable_statuses),
        )
        .order_by(MvaFiling.id)
    )
    chains: dict[tuple[int, str, int, str], list[MvaFiling]] = {}
    for filing in every:
        key = (filing.year, filing.period_type, filing.period_index, filing.category)
        if _payable_amount(filing) is not None:
            chains.setdefault(key, []).append(filing)
    if not any(key in chains for key in wanted):
        return {}
    terms = sorted(
        chains.items(),
        key=lambda item: (termin_of_filing(item[1][0]).end, item[1][0].id),
    )
    if not terms:
        return {}
    earliest_end = termin_of_filing(terms[0][1][0]).end
    reversed_ = (
        select(Transaction.reverses_transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_not(None),
        )
    )
    # Aggregate per voucher rather than per line so an imported payment voucher
    # that hits 2740 on more than one line still matches as one net payment.
    rows = await db.execute(
        select(
            Transaction.id,
            Transaction.transaction_id,
            Transaction.transaction_date,
            func.sum(TransactionLine.debit),
            func.sum(TransactionLine.credit),
        )
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .join(Account, Account.id == TransactionLine.account_id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
            Account.company_id == company.id,
            Account.account_number == VAT_SETTLEMENT_ACCOUNT,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date > earliest_end,
            Transaction.reverses_transaction_pk.is_(None),
            Transaction.id.not_in(reversed_),
            *ledger_service.not_a_settlement(),
        )
        .group_by(Transaction.id, Transaction.transaction_id, Transaction.transaction_date)
        .order_by(Transaction.transaction_date, Transaction.id)
    )
    # Signed as a melding is: a debit on 2740 pays what is owed (positive), a
    # credit takes a refund in (negative).
    moved = [
        (
            pk,
            no,
            day,
            (
                (debit if isinstance(debit, Decimal) else Decimal(str(debit or ZERO)))
                - (credit if isinstance(credit, Decimal) else Decimal(str(credit or ZERO)))
            ).quantize(Decimal("0.01")),
        )
        for pk, no, day, debit, credit in rows
    ]
    found: dict[int, Settlement] = {}
    used: set[int] = set()
    for key, chain in terms:
        end = termin_of_filing(chain[0]).end
        paid = ZERO
        last: Payment | None = None
        for filing in chain:
            target = _payable_amount(filing)
            if target is None:
                continue
            due = target - paid
            if due == ZERO:
                continue
            for pk, no, day, amount in moved:
                if pk not in used and day > end and amount == due:
                    used.add(pk)
                    paid += amount
                    last = Payment(voucher_pk=pk, voucher_no=no, date=day)
                    break
        if key not in wanted:
            continue
        latest = chain[-1]
        latest_target = _payable_amount(latest)
        if latest_target is None:
            continue
        unpaid = latest_target - paid
        found[latest.id] = Settlement(unpaid=unpaid, paid_by=last if unpaid == ZERO else None)
    return found
