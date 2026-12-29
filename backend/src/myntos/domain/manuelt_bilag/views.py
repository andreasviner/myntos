"""Data shapes and read-back queries for manual vouchers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.arsoppgjor.findings import Finding, blocking
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.ledger import dimensions
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    MANUAL_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.manuelt_bilag.errors import ManualVoucherNotFoundError

ZERO = Decimal("0.00")
_VAT_ACCOUNTS = frozenset({OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT})
_MAX_PG_INT32 = 2_147_483_647


# --- Shapes --------------------------------------------------------------------------


@dataclass(frozen=True)
class LineInput:
    """One line as a person typed it.

    ``debit`` or ``credit`` is the amount **with VAT included** when
    ``tax_code`` is set (the package docstring says why), and the amount itself
    when it is not. ``dimension_value_ids`` (avdeling, prosjekt, driftsgren)
    are given for the line as typed and land on the basis line the VAT split
    leaves behind, never on the VAT line: VAT is a balance-sheet movement no
    result per avdeling reads, and the register allocates the same way.
    """

    account_number: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str | None = None
    party_pk: int | None = None
    tax_code: str | None = None
    dimension_value_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class VoucherInput:
    occurred_on: date
    # The bilagstekst: short, on the voucher and in the SAF-T file.
    description: str
    # Why it is posted (bokføringsforskriften § 5-12). Kept beside the voucher.
    explanation: str
    lines: Sequence[LineInput]


@dataclass(frozen=True)
class VoucherLine:
    """One ledger line, planned or posted.

    ``from_line`` is the typed line it came from, counted from one. ``generated``
    marks the VAT lines added automatically; nobody typed those, and the page says so.
    ``vat_amount`` is the VAT carried in the line's tax information, on the
    basis line only.
    """

    from_line: int
    account_number: str
    account_description: str | None
    description: str
    debit: Decimal
    credit: Decimal
    party_pk: int | None
    party_name: str | None
    tax_code: str | None
    vat_amount: Decimal | None
    generated: bool
    dimension_value_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class ManualReview:
    year: int
    occurred_on: date
    description: str
    explanation: str
    lines: list[VoucherLine]
    total_debit: Decimal
    total_credit: Decimal
    findings: list[Finding]
    corrects_pk: int | None

    @property
    def difference(self) -> Decimal:
        return self.total_debit - self.total_credit

    @property
    def postable(self) -> bool:
        return not blocking(self.findings)


@dataclass(frozen=True)
class ManualVoucher:
    """A posted manual voucher, read back with what documents it and what it is linked to."""

    id: int
    voucher_no: str
    occurred_on: date
    posted_at: datetime | None
    description: str
    # None only for a voucher posted in this journal by something other than
    # this module, which nothing does today.
    explanation: str | None
    lines: list[VoucherLine]
    # The lines as they would be typed again: what a correction starts from.
    input_lines: list[LineInput]
    total: Decimal
    is_reversal: bool
    reverses_pk: int | None
    reversed_by_pk: int | None
    corrects_pk: int | None
    corrected_by_pk: int | None
    created_by_id: int | None
    created_by_name: str | None = None
    created_via: str | None = None


# --- Reading back --------------------------------------------------------------------


async def _manual(db: AsyncSession, company: Company, voucher_pk: int) -> Transaction:
    """A manual voucher of this company's, or 404.

    Through the company and the journal both: another company's voucher and a
    payment of this company's are equally unknown here, so the routes of one
    journal cannot be used on another's.
    """
    if voucher_pk < 1 or voucher_pk > _MAX_PG_INT32:
        raise ManualVoucherNotFoundError("finner ikke det manuelle bilaget")
    found = await db.scalar(
        ledger_service._voucher_query().where(
            Transaction.id == voucher_pk,
            Transaction.posted_at.is_not(None),
            Journal.company_id == company.id,
            Journal.journal_id == MANUAL_JOURNAL_ID,
        )
    )
    if found is None:
        raise ManualVoucherNotFoundError("finner ikke det manuelle bilaget")
    return found


def _record_id_sort_key(line: TransactionLine) -> tuple[int, int | str]:
    raw = (line.record_id or "").strip()
    if raw.isascii() and raw.isdigit():
        return (0, int(raw))
    return (1, raw)


def _ledger_lines(transaction: Transaction) -> list[TransactionLine]:
    return sorted(transaction.lines, key=_record_id_sort_key)


def _lines(transaction: Transaction) -> tuple[list[VoucherLine], list[LineInput]]:
    """The posted lines, and the typed lines they were made from.

    Exact, because of what the review refuses: in this journal a line on 2700
    or 2710 can only be an automatically generated VAT line, and every code
    that would add any other line is left to the register. So a basis line's
    typed amount is its amount plus its VAT, or its amount alone for reverse
    charge, and the VAT lines are dropped.
    """
    posted: list[VoucherLine] = []
    typed: list[LineInput] = []
    index = 0
    for line in _ledger_lines(transaction):
        # Automatically generated VAT lines live on 2700/2710/2711 with no
        # tax_code; a vat-only basis line (codes 14/15, e.g. from private_outlay)
        # sits on 2710 WITH a tax_code and must stay in input_lines.
        generated = line.account.account_number in _VAT_ACCOUNTS and line.tax_code is None
        debit = line.debit or ZERO
        credit = line.credit or ZERO
        code = line.tax_code.code if line.tax_code is not None else None
        vat = (
            (line.debit_tax_amount or ZERO) + (line.credit_tax_amount or ZERO)
            if code is not None
            else None
        )
        if not generated:
            index += 1
            seed = TAX_CODES_BY_CODE.get(code) if code is not None else None
            extra = (
                vat
                if vat is not None
                and not (seed is not None and (seed.reverse_charge or seed.vat_only))
                else ZERO
            )
            typed.append(
                LineInput(
                    account_number=line.account.account_number,
                    debit=debit + extra if debit > ZERO else ZERO,
                    credit=credit + extra if credit > ZERO else ZERO,
                    description=line.description,
                    party_pk=line.party.id if line.party is not None else None,
                    tax_code=code,
                    dimension_value_ids=dimensions.allocated_ids(line),
                )
            )
        posted.append(
            VoucherLine(
                from_line=max(index, 1),
                account_number=line.account.account_number,
                account_description=line.account.description,
                description=line.description,
                debit=debit,
                credit=credit,
                party_pk=line.party.id if line.party is not None else None,
                party_name=line.party.name if line.party is not None else None,
                tax_code=code,
                vat_amount=vat,
                generated=generated,
                dimension_value_ids=dimensions.allocated_ids(line),
            )
        )
    return posted, typed


async def _views(
    db: AsyncSession, company: Company, transactions: list[Transaction]
) -> list[ManualVoucher]:
    pks = [t.id for t in transactions]
    if not pks:
        return []
    reversals = await ledger_service._reversal_map(db, pks, company_id=company.id)
    corrections = {
        original: replacement
        for original, replacement in await db.execute(
            select(Transaction.corrects_transaction_pk, Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.corrects_transaction_pk.in_(pks),
                Transaction.posted_at.is_not(None),
            )
        )
        if original is not None
    }
    explanations = {
        row.transaction_pk: row.text
        for row in await db.scalars(
            select(VoucherExplanation).where(
                VoucherExplanation.company_id == company.id,
                VoucherExplanation.transaction_pk.in_(pks),
            )
        )
    }
    authors = await ledger_service._author_names(db, [t.created_by_user_id for t in transactions])
    keys = await ledger_service._key_names(db, [t.created_via_agent_key_id for t in transactions])
    views: list[ManualVoucher] = []
    for transaction in transactions:
        posted, typed = _lines(transaction)
        views.append(
            ManualVoucher(
                id=transaction.id,
                voucher_no=transaction.transaction_id,
                occurred_on=transaction.transaction_date,
                posted_at=transaction.posted_at,
                description=transaction.description,
                explanation=explanations.get(transaction.id),
                lines=posted,
                input_lines=typed,
                total=sum((line.debit for line in posted), ZERO),
                is_reversal=transaction.reverses_transaction_pk is not None,
                reverses_pk=transaction.reverses_transaction_pk,
                reversed_by_pk=reversals.get(transaction.id),
                corrects_pk=transaction.corrects_transaction_pk,
                corrected_by_pk=corrections.get(transaction.id),
                created_by_id=transaction.created_by_user_id,
                created_by_name=(
                    None
                    if transaction.created_by_user_id is None
                    else authors.get(transaction.created_by_user_id)
                ),
                created_via=(
                    None
                    if transaction.created_via_agent_key_id is None
                    else keys.get(transaction.created_via_agent_key_id)
                ),
            )
        )
    return views


async def get(db: AsyncSession, *, company: Company, voucher_pk: int) -> ManualVoucher:
    """One manual voucher of this company's, read back whole."""
    transaction = await _manual(db, company, voucher_pk)
    return (await _views(db, company, [transaction]))[0]


async def list_vouchers(db: AsyncSession, *, company: Company, year: int) -> list[ManualVoucher]:
    """The year's manual vouchers, newest first, reversals and corrections included."""
    transactions = list(
        await db.scalars(
            ledger_service._voucher_query()
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == MANUAL_JOURNAL_ID,
                Transaction.financial_year == year,
                Transaction.posted_at.is_not(None),
            )
            .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
        )
    )
    return await _views(db, company, transactions)
