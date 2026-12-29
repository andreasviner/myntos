"""Shared logger, match constants, query helpers, and bank statement readers."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.base import ExecutableOption
from sqlalchemy.sql.elements import ColumnElement

from myntos.domain.bank.errors import BankLineNotFoundError, BankStatementNotFoundError
from myntos.domain.bank.models import (
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatement,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import BankVoucherSplitLine
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import DocumentType, SalesDocument
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT
from myntos.domain.ledger.models import Company, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO

logger = logging.getLogger("myntos.domain.bank.service")

XML_CONTENT_TYPE = "application/xml"
CSV_CONTENT_TYPE = "text/csv"
_FALLBACK_FILENAME = "kontoutskrift.xml"
_CSV_FALLBACK_FILENAME = "kontoutskrift.csv"
CSV_CAMT_VERSION = "csv-v1"
_CSV_PREVIEW_SAMPLE_LIMIT = 15

MATCH_CONFIRMED = "bekreftet"
MATCH_CREATED = "opprettet"
MATCH_MULTI_VOUCHER = "flere_bilag"
MATCH_SPLIT_VOUCHER = "splittet_bilag"
MATCH_INTERNAL_TRANSFER = "overforing"
MAX_MULTI_VOUCHER_MATCHES = 100
_MAX_PG_INT32 = 2_147_483_647
_ORE = Decimal("0.01")


def is_line_matched_clause() -> ColumnElement[bool]:
    """SQL predicate matching lines reconciled via voucher, multi-voucher, split, or transfer."""
    return or_(
        BankStatementLine.transaction_pk.is_not(None),
        select(BankLineVoucherMatch.id)
        .where(BankLineVoucherMatch.bank_line_id == BankStatementLine.id)
        .exists(),
        select(BankVoucherSplitLine.id)
        .where(BankVoucherSplitLine.bank_line_id == BankStatementLine.id)
        .exists(),
        select(BankLineTransferPair.id)
        .where(
            or_(
                BankLineTransferPair.from_line_id == BankStatementLine.id,
                BankLineTransferPair.to_line_id == BankStatementLine.id,
            )
        )
        .exists(),
    )


def bank_movement(voucher: Transaction) -> Decimal | None:
    """Signed net bank-account movement of ``voucher`` (positive = inn, negative = ut).

    Counts lines booked against ``1920`` (:data:`BANK_ACCOUNT`) or any account
    marked ``is_bank_account`` in the company's chart of accounts. Returns
    ``None`` when the voucher has no bank-account lines or their net movement
    cancels to zero.
    """
    has_bank_line = False
    net = ZERO
    for tx_line in voucher.lines:
        if tx_line.account.account_number == BANK_ACCOUNT or tx_line.account.is_bank_account:
            has_bank_line = True
            net += tx_line.debit - tx_line.credit
    if not has_bank_line or net == ZERO:
        return None
    return net.quantize(_ORE)


def _line_load_options() -> tuple[ExecutableOption, ...]:
    return (
        selectinload(BankStatementLine.transaction),
        selectinload(BankStatementLine.voucher_matches)
        .selectinload(BankLineVoucherMatch.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.account),
    )


@dataclass(frozen=True)
class UnmatchedBankVoucher:
    """An existing posted bank voucher not yet reconciled to any bank statement line."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    description: str
    amount: Decimal
    direction: CashFlowDirection
    bank_account: str
    party_name: str | None


# --- Reading -----------------------------------------------------------------------


async def list_statements(
    db: AsyncSession, *, company: Company, limit: int = 100, offset: int = 0
) -> list[BankStatement]:
    """Imported statements, the most recent period first."""
    if offset > _MAX_PG_INT32:
        return []
    rows = await db.scalars(
        select(BankStatement)
        .where(BankStatement.company_id == company.id)
        .options(selectinload(BankStatement.file), selectinload(BankStatement.bank_account))
        .order_by(BankStatement.to_date.desc(), BankStatement.id.desc())
        .limit(limit)
        .offset(max(0, offset))
    )
    return list(rows)


async def get_statement(db: AsyncSession, *, company: Company, statement_pk: int) -> BankStatement:
    if statement_pk < 1 or statement_pk > _MAX_PG_INT32:
        raise BankStatementNotFoundError("finner ikke kontoutskriften")
    statement = await db.scalar(
        select(BankStatement)
        .where(BankStatement.id == statement_pk, BankStatement.company_id == company.id)
        .options(selectinload(BankStatement.file), selectinload(BankStatement.bank_account))
    )
    if statement is None:
        raise BankStatementNotFoundError("finner ikke kontoutskriften")
    return statement


async def get_line(
    db: AsyncSession, *, company: Company, line_pk: int, for_update: bool = False
) -> BankStatementLine:
    """One of this company's bank lines, or :class:`BankLineNotFoundError`."""
    if line_pk < 1 or line_pk > _MAX_PG_INT32:
        raise BankLineNotFoundError("finner ikke banklinjen")
    stmt = (
        select(BankStatementLine)
        .where(BankStatementLine.id == line_pk, BankStatementLine.company_id == company.id)
        .options(*_line_load_options())
    )
    if for_update:
        # Refresh the SQLAlchemy identity map from the newly locked row so callers
        # never observe stale pre-lock attributes or match collections.
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    line = await db.scalar(stmt)
    if line is None:
        raise BankLineNotFoundError("finner ikke banklinjen")
    return line


async def list_lines(
    db: AsyncSession,
    *,
    company: Company,
    matched: bool | None = None,
    statement_pk: int | None = None,
    bank_account_id: int | None = None,
    fra: date | None = None,
    til: date | None = None,
    sok: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[BankStatementLine]:
    """Bank lines, newest booking first. ``matched`` narrows to one side."""
    if offset > _MAX_PG_INT32:
        return []
    if statement_pk is not None and (statement_pk < 1 or statement_pk > _MAX_PG_INT32):
        return []
    if bank_account_id is not None and (bank_account_id < 1 or bank_account_id > _MAX_PG_INT32):
        return []
    if sok is not None and "\x00" in sok:
        return []
    query = (
        select(BankStatementLine)
        .where(BankStatementLine.company_id == company.id)
        .options(*_line_load_options())
    )
    if matched is True:
        query = query.where(is_line_matched_clause())
    elif matched is False:
        query = query.where(~is_line_matched_clause())
    if statement_pk is not None:
        query = query.where(BankStatementLine.statement_id == statement_pk)
    if bank_account_id is not None:
        query = query.where(BankStatementLine.bank_account_id == bank_account_id)
    if fra is not None:
        query = query.where(BankStatementLine.booking_date >= fra)
    if til is not None:
        query = query.where(BankStatementLine.booking_date <= til)
    if sok is not None and sok.strip():
        escaped = sok.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.where(
            or_(
                BankStatementLine.counterparty_name.ilike(pattern, escape="\\"),
                BankStatementLine.remittance.ilike(pattern, escape="\\"),
                BankStatementLine.kid.ilike(pattern, escape="\\"),
                BankStatementLine.end_to_end_id.ilike(pattern, escape="\\"),
                BankStatementLine.bank_reference.ilike(pattern, escape="\\"),
                BankStatementLine.additional_info.ilike(pattern, escape="\\"),
            )
        )
    rows = await db.scalars(
        query.order_by(BankStatementLine.booking_date.desc(), BankStatementLine.id.desc())
        .limit(limit)
        .offset(max(0, offset))
    )
    return list(rows)


async def reversed_vouchers(db: AsyncSession, voucher_pks: Sequence[int]) -> set[int]:
    """Which of ``voucher_pks`` have been reversed since.

    A line matched to a voucher that was later reversed is no longer explained
    by anything that stands, and the page has to be able to say so. The link is
    left in place rather than cleared behind the person's back: it was true when
    it was made, and the reversal is the event worth showing.
    """
    if not voucher_pks:
        return set()
    rows = await db.scalars(
        select(Transaction.reverses_transaction_pk).where(
            Transaction.reverses_transaction_pk.in_(list(set(voucher_pks)))
        )
    )
    return {pk for pk in rows if pk is not None}


@dataclass(frozen=True)
class InvoiceHint:
    """An issued invoice whose KID a bank line carries, and what is left on it."""

    document_id: int
    document_number: str | None
    buyer_name: str
    # What the customer still owes, so the page offers to register the line as
    # a payment only while there is something to pay.
    outstanding: Decimal
    state: faktura_payments.PaymentState


async def invoices_by_kid(
    db: AsyncSession, *, company: Company, kids: Sequence[str]
) -> dict[str, InvoiceHint]:
    """Issued invoices this company holds, keyed by the KID they were issued with.

    A KID is the one piece of a bank line that identifies a document rather
    than resembling one, so when an incoming payment carries an invoice's KID
    the page says which invoice, and offers to register the line as its
    payment (:func:`settle_invoice_from_line`). A pointer, not a posting: the
    person presses the button, because a KID typed by hand can be on two
    invoices and a customer can pay the wrong one.
    """
    wanted = sorted({kid for kid in kids if kid})
    if not wanted:
        return {}
    documents = list(
        await db.scalars(
            select(SalesDocument)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.payment_reference.in_(wanted),
                SalesDocument.document_number.is_not(None),
                SalesDocument.document_type == DocumentType.FAKTURA,
            )
            .options(selectinload(SalesDocument.lines))
            .order_by(SalesDocument.id.asc())
        )
    )
    settled = await faktura_payments.settlements(db, company=company, documents=documents)
    open_states = {
        faktura_payments.PaymentState.UBETALT,
        faktura_payments.PaymentState.DELVIS_BETALT,
    }
    hints: dict[str, InvoiceHint] = {}
    for doc in documents:
        settlement = settled.get(doc.id)
        if doc.payment_reference is None or settlement is None:
            continue
        existing_hint = hints.get(doc.payment_reference)
        if (
            existing_hint is not None
            and existing_hint.state in open_states
            and settlement.state not in open_states
        ):
            continue
        hints[doc.payment_reference] = InvoiceHint(
            document_id=doc.id,
            document_number=doc.document_number,
            buyer_name=doc.buyer_name,
            outstanding=settlement.outstanding,
            state=settlement.state,
        )
    return hints
