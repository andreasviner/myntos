"""The bilagsjournal: every posted voucher of a year, from every journal.

The register (``…/cashflow``) lists what was registered in Myntos as a payment,
read back as its category, and leaves out on purpose what was booked by other
rules: the opening balance, the previous program's vouchers, the manual ones.
That was right for the register and left those vouchers nowhere to be seen.
The farm pilot's farmer brought a year over from Tripletex, found the accounts
in the kontoplan and the figures on the overview, and asked where the payments
were. They were posted; there was no page that listed them.

This is that page's question: which vouchers stand in the books, with every
line, whatever wrote them. Read-only, and it says nothing about categories:
an account, an amount, a text, the party and the VAT code, as the ledger has
them. It is also the first of the bokføringsspesifikasjoner bokføringsloven § 5
asks a program to produce (docs/FEATURES.md, item 5): the bilagsjournal, and,
narrowed to one account with its balance carried, the hovedbok for that account,
which for 1920 is the company's ins and outs of the bank.

**With the documents in the archive.** Each voucher lists the files the bilag
archive holds for it. The register shows a payment's receipts, but a voucher
brought over from the old program is not in the register, and when its
documents came over too (Tripletex's printout, :mod:`myntos.saft.documents`)
this was the only page that could show them.

**A balance carried, only for one account.** Narrowed to an account, each
voucher shows its movement on that account and the balance after it, opening
with what the account held before the period: for a balance-sheet account
everything before, for an income or cost account only this year's, since those
open every year at nothing (the SAF-T export reads them the same way). Without
an account the vouchers are only listed: a sum of every account is zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain._sql import escape_like, ilike_pattern
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InvalidReportPeriodError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)

ZERO = Decimal("0.00")

#: The most vouchers one page carries.
PAGE_SIZE = 100
_MAX_PG_INT32 = 2_147_483_647


@dataclass(frozen=True)
class VoucherLine:
    account_number: str
    account_description: str
    description: str | None
    debit: Decimal
    credit: Decimal
    party_name: str | None
    tax_code: str | None
    dimensions: tuple[str, ...]


@dataclass(frozen=True)
class VoucherDocument:
    """A file in the bilag archive on the voucher, downloaded by its id."""

    id: int
    filename: str
    content_type: str
    byte_size: int


@dataclass(frozen=True)
class RemovedVoucherDocument:
    """A file previously attached to the voucher and marked removed in the § 13 audit trail."""

    id: int
    filename: str
    content_type: str
    byte_size: int
    removed_at: datetime
    removed_by_name: str | None = None
    removed_reason: str | None = None


@dataclass(frozen=True)
class VoucherRow:
    id: int
    journal: str
    journal_description: str
    voucher_no: str
    on: date
    description: str
    voucher_type: str | None
    #: Where the documentation is when it is not in Myntos's archive: the old
    #: program's voucher, «Tripletex bilag 240-2026».
    source_document: str | None
    total: Decimal
    reverses_id: int | None
    reversed_by_id: int | None
    created_by_name: str | None
    lines: tuple[VoucherLine, ...]
    #: The voucher's movement on the account asked about, and the balance after
    #: it. None when no account was asked about.
    movement: Decimal | None = None
    balance: Decimal | None = None
    documents: tuple[VoucherDocument, ...] = ()
    removed_documents: tuple[RemovedVoucherDocument, ...] = ()


@dataclass(frozen=True)
class JournalCount:
    code: str
    description: str
    vouchers: int


@dataclass(frozen=True)
class VoucherPage:
    year: int
    month: int | None
    total_count: int
    offset: int
    vouchers: list[VoucherRow]
    #: Every journal with vouchers in the year, whatever the other filters.
    journals: list[JournalCount]
    account_number: str | None = None
    account_description: str | None = None
    #: What the account held before the period, and at its end.
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None


def _period(year: int, month: int | None) -> tuple[date, date]:
    if month is None:
        return date(year, 1, 1), date(year, 12, 31)
    following = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return date(year, month, 1), date.fromordinal(following.toordinal() - 1)


def _filtered(
    company: Company,
    start: date,
    end: date,
    journal: str | None,
    account: Account | None,
    search: str | None,
    with_documents: bool,
    hide_reversed: bool = False,
) -> Select[tuple[int]]:
    query = (
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date >= start,
            Transaction.transaction_date <= end,
        )
    )
    if journal is not None:
        query = query.where(Journal.journal_id == journal)
    if account is not None:
        query = query.where(
            select(TransactionLine.id)
            .where(
                TransactionLine.transaction_pk == Transaction.id,
                TransactionLine.account_id == account.id,
            )
            .exists()
        )
    if search and (cleaned_search := search.replace("\x00", "").strip()):
        pattern = ilike_pattern(cleaned_search)
        search_clauses = [
            Transaction.description.ilike(pattern, escape="\\"),
            Transaction.transaction_id.ilike(pattern, escape="\\"),
            select(TransactionLine.id)
            .where(
                TransactionLine.transaction_pk == Transaction.id,
                TransactionLine.description.ilike(pattern, escape="\\"),
            )
            .exists(),
        ]
        stripped_ref = cleaned_search
        if stripped_ref.lower().startswith("bilag "):
            stripped_ref = stripped_ref[6:].strip()
        ref_parts = stripped_ref.split(None, 1)
        if len(ref_parts) == 2 and ref_parts[0].isalnum():
            search_clauses.append(
                and_(
                    Journal.journal_id.ilike(escape_like(ref_parts[0]), escape="\\"),
                    Transaction.transaction_id.ilike(
                        ilike_pattern(ref_parts[1].strip()), escape="\\"
                    ),
                )
            )
        query = query.where(or_(*search_clauses))
    if with_documents:
        query = query.where(
            select(Attachment.id)
            .where(
                Attachment.transaction_pk == Transaction.id,
                Attachment.company_id == company.id,
                Attachment.removed_at.is_(None),
            )
            .exists()
        )
    if hide_reversed:
        rev_alias = aliased(Transaction)
        rev_journal = aliased(Journal)
        query = query.where(
            Transaction.reverses_transaction_pk.is_(None),
            ~select(rev_alias.id)
            .join(rev_journal, rev_journal.id == rev_alias.journal_id)
            .where(
                rev_journal.company_id == company.id,
                rev_alias.reverses_transaction_pk == Transaction.id,
                rev_alias.posted_at.is_not(None),
            )
            .exists(),
        )
    return query


async def _opening(db: AsyncSession, company: Company, account: Account, start: date) -> Decimal:
    query = (
        select(func.sum(TransactionLine.debit), func.sum(TransactionLine.credit))
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            TransactionLine.account_id == account.id,
            Transaction.transaction_date < start,
        )
    )
    if not account.account_type.is_balance_account:
        query = query.where(Transaction.transaction_date >= date(start.year, 1, 1))
    debit, credit = (await db.execute(query)).one()
    return (debit or ZERO) - (credit or ZERO)


def _build_voucher_row(
    transaction: Transaction,
    journal_row: Journal,
    *,
    reversed_by_id: int | None,
    created_by_name: str | None,
    attachments: list[Attachment],
    removed_by_names: dict[int, str] | None = None,
    movement: Decimal | None = None,
    balance: Decimal | None = None,
) -> VoucherRow:
    active_atts, removed_atts = bilag_service.split_active_and_removed(attachments)
    names = removed_by_names or {}
    return VoucherRow(
        id=transaction.id,
        journal=journal_row.journal_id,
        journal_description=journal_row.description,
        voucher_no=transaction.transaction_id,
        on=transaction.transaction_date,
        description=transaction.description,
        voucher_type=transaction.voucher_type,
        source_document=transaction.source_document_id,
        total=sum((line.debit for line in transaction.lines), ZERO),
        reverses_id=transaction.reverses_transaction_pk,
        reversed_by_id=reversed_by_id,
        created_by_name=created_by_name,
        lines=tuple(
            VoucherLine(
                account_number=line.account.account_number,
                account_description=line.account.description,
                description=line.description,
                debit=line.debit,
                credit=line.credit,
                party_name=line.party.name if line.party is not None else None,
                tax_code=line.tax_code.code if line.tax_code is not None else None,
                dimensions=tuple(
                    f"{allocation.dimension_value.value} {allocation.dimension_value.description}"
                    for allocation in line.analysis
                ),
            )
            for line in sorted(transaction.lines, key=lambda li: (li.record_id or "").zfill(18))
        ),
        movement=movement,
        balance=balance,
        documents=tuple(
            VoucherDocument(
                id=attachment.id,
                filename=attachment.filename,
                content_type=attachment.content_type,
                byte_size=attachment.byte_size,
            )
            for attachment in active_atts
        ),
        removed_documents=tuple(
            RemovedVoucherDocument(
                id=attachment.id,
                filename=attachment.filename,
                content_type=attachment.content_type,
                byte_size=attachment.byte_size,
                removed_at=attachment.removed_at,
                removed_by_name=(
                    names.get(attachment.removed_by_user_id)
                    if attachment.removed_by_user_id is not None
                    else None
                ),
                removed_reason=attachment.removed_reason,
            )
            for attachment in removed_atts
            if attachment.removed_at is not None
        ),
    )


async def get_voucher(db: AsyncSession, *, company: Company, voucher_pk: int) -> VoucherRow:
    """Fetch one posted voucher by id from any journal, strictly scoped to ``company``."""
    if voucher_pk < 1 or voucher_pk > _MAX_PG_INT32:
        raise VoucherNotFoundError("finner ikke bilaget")
    transaction = await db.scalar(
        ledger_service._voucher_query().where(
            Journal.company_id == company.id,
            Transaction.id == voucher_pk,
            Transaction.posted_at.is_not(None),
        )
    )
    if transaction is None:
        raise VoucherNotFoundError("finner ikke bilaget")
    journal_row = await db.get(Journal, transaction.journal_id)
    if journal_row is None or journal_row.company_id != company.id:
        raise VoucherNotFoundError("finner ikke bilaget")
    reversed_by = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.reverses_transaction_pk == transaction.id,
            Transaction.posted_at.is_not(None),
        )
    )
    authors = await ledger_service._author_names(db, [transaction.created_by_user_id])
    attached = await bilag_service.list_attachments(
        db, company=company, voucher_pks=[transaction.id], include_removed=True
    )
    tx_attachments = attached.get(transaction.id, [])
    removed_names = await bilag_service.actor_names(
        db, [a.removed_by_user_id for a in tx_attachments if a.removed_at is not None]
    )
    return _build_voucher_row(
        transaction,
        journal_row,
        reversed_by_id=int(reversed_by) if reversed_by is not None else None,
        created_by_name=(
            authors.get(transaction.created_by_user_id)
            if transaction.created_by_user_id is not None
            else None
        ),
        attachments=tx_attachments,
        removed_by_names=removed_names,
    )


async def list_vouchers(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    journal: str | None = None,
    account_number: str | None = None,
    search: str | None = None,
    with_documents: bool = False,
    hide_reversed: bool = False,
    newest_first: bool = False,
    offset: int = 0,
    limit: int = PAGE_SIZE,
) -> VoucherPage:
    """One page of the year's posted vouchers, with their lines, oldest first by default.

    ``newest_first`` turns the list around, which is how /bilag/ shows it: what
    was just posted is what a person looks for, and a year brought over from the
    old program put it hundreds of vouchers down. The balance beside each
    voucher is the account's after that voucher in date order either way, so a
    page read from the top down shows the balance going back in time, as a bank
    statement does.

    ``with_documents`` keeps the vouchers the bilag archive has a file for. A
    printout from Tripletex put 48 documents on a farm's September, and they
    were there, but on the fifth page of 596 vouchers listed from January: the
    pilot looked at the first two and reported them missing (2026-10-22).
    """
    if from_date is not None and to_date is not None and from_date > to_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")
    start, end = _period(year, month)
    if from_date is not None and from_date > start:
        start = from_date
    if to_date is not None and to_date < end:
        end = to_date
    if start > end:
        raise InvalidReportPeriodError("valgt datoperiode overlapper ikke med valgt år eller måned")
    raw_journal = journal or ""
    invalid_journal = "\x00" in raw_journal
    cleaned_journal = None if invalid_journal else (raw_journal.strip() or None)
    raw_account = account_number or ""
    if "\x00" in raw_account:
        safe_account = raw_account.replace("\x00", "").strip()
        raise AccountNotFoundError(f"kontoplanen har ingen konto {safe_account}")
    cleaned_account = raw_account.strip() or None
    account: Account | None = None
    if cleaned_account is not None:
        account = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == cleaned_account
            )
        )
        if account is None:
            raise AccountNotFoundError(f"kontoplanen har ingen konto {cleaned_account}")

    if invalid_journal:
        ids: list[int] = []
    else:
        ordered = _filtered(
            company,
            start,
            end,
            cleaned_journal,
            account,
            search,
            with_documents,
            hide_reversed,
        ).order_by(Transaction.transaction_date, Transaction.id)
        ids = list(await db.scalars(ordered))
    listed = ids[::-1] if newest_first else ids
    page_ids = listed[offset : offset + limit]

    movements: dict[int, Decimal] = {}
    after: dict[int, Decimal] = {}
    opening: Decimal | None = None
    closing: Decimal | None = None
    if account is not None:
        opening = await _opening(db, company, account, start)
        # Always compute running balances and the period's closing balance over
        # ALL posted vouchers touching ``account`` in ``[start, end]``, never
        # only the filtered ``ids`` subset. Otherwise active filters (journal,
        # search, with_documents, hide_reversed) drop offsetting vouchers and
        # double-count or distort both per-row balances and ``closing_balance``.
        running = opening
        for pk, debit, credit in await db.execute(
            select(
                TransactionLine.transaction_pk,
                func.sum(TransactionLine.debit),
                func.sum(TransactionLine.credit),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date >= start,
                Transaction.transaction_date <= end,
                TransactionLine.account_id == account.id,
            )
            .group_by(TransactionLine.transaction_pk, Transaction.transaction_date)
            .order_by(Transaction.transaction_date, TransactionLine.transaction_pk)
        ):
            tx_pk = int(pk)
            net = (debit or ZERO) - (credit or ZERO)
            movements[tx_pk] = net
            running += net
            after[tx_pk] = running
        closing = running

    transactions = (
        {
            transaction.id: transaction
            for transaction in await db.scalars(
                ledger_service._voucher_query().where(
                    Journal.company_id == company.id, Transaction.id.in_(page_ids)
                )
            )
        }
        if page_ids
        else {}
    )
    journals = {
        journal_row.id: journal_row
        for journal_row in await db.scalars(select(Journal).where(Journal.company_id == company.id))
    }
    reversals: dict[int, int] = {}
    if page_ids:
        for original, reversal in await db.execute(
            select(Transaction.reverses_transaction_pk, Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(page_ids),
                Transaction.posted_at.is_not(None),
            )
        ):
            if original is not None:
                reversals[int(original)] = int(reversal)
    authors = await ledger_service._author_names(
        db, [t.created_by_user_id for t in transactions.values()]
    )
    attached = await bilag_service.list_attachments(
        db, company=company, voucher_pks=page_ids, include_removed=True
    )
    removed_names = await bilag_service.actor_names(
        db,
        [
            a.removed_by_user_id
            for items in attached.values()
            for a in items
            if a.removed_at is not None
        ],
    )

    rows: list[VoucherRow] = []
    for pk in page_ids:
        transaction = transactions[pk]
        journal_row = journals[transaction.journal_id]
        movement = movements.get(pk) if account is not None else None
        rows.append(
            _build_voucher_row(
                transaction,
                journal_row,
                reversed_by_id=reversals.get(transaction.id),
                created_by_name=(
                    authors.get(transaction.created_by_user_id)
                    if transaction.created_by_user_id is not None
                    else None
                ),
                attachments=attached.get(transaction.id, []),
                removed_by_names=removed_names,
                movement=movement,
                balance=after.get(pk) if account is not None else None,
            )
        )

    counts = [
        JournalCount(code=code, description=description, vouchers=int(count))
        for code, description, count in await db.execute(
            select(Journal.journal_id, Journal.description, func.count(Transaction.id))
            .join(Transaction, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date >= date(year, 1, 1),
                Transaction.transaction_date <= date(year, 12, 31),
            )
            .group_by(Journal.journal_id, Journal.description)
            .order_by(Journal.journal_id)
        )
    ]
    return VoucherPage(
        year=year,
        month=month,
        total_count=len(ids),
        offset=offset,
        vouchers=rows,
        journals=counts,
        account_number=account.account_number if account is not None else None,
        account_description=account.description if account is not None else None,
        opening_balance=opening,
        closing_balance=closing,
    )
