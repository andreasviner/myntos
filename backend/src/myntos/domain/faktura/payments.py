"""Customer payments, foreign-currency settlement (agio/disagio), overpayments,
and credit-note refunds on 1500 Kundefordringer.

An issued invoice is revenue and a debit on 1500 (kundefordringer) the day it
is issued (:func:`myntos.domain.faktura.service.issue`). The money arriving is
a second event, booked as its own voucher in the cash journal: bank/cash
debited, 1500 credited with the customer and ``settles_document_pk``.

**Foreign-currency settlement:** The receivable on 1500 is carried at the
locked issue-date NOK value. When the customer pays, the actual NOK received
hits 1920/1900, the carrying NOK (exact remaining NOK on final settlement so
1500 zeroes cleanly) is credited off 1500, and the difference is booked VAT-free
to 8060 Valutagevinst (Cr) or 8160 Valutatap (Dr).

**Overpayments (Tier 1 #6):** By default, paying more than is owed is refused
(:class:`PaymentExceedsOutstandingError`). When the caller explicitly sets
``allow_overpayment=True``, 1500 is credited up to the open receivable (closing
the invoice as ``betalt``) and the excess is credited to 2900 Forskudd fra
kunder with the customer's ``party_id``.

**Credit-note refunds (Tier 1 #6):** When an issued credit note is paid back to
the customer out of the bank, :func:`register_credit_note_refund` posts an
immutable voucher debiting 1500 (``settles_document_pk = credit_note.id``, with
customer ``party_id``) and crediting 1920/1900, capped at the credit note total.

**The link lives on the ledger line.** Every payment, write-off, reminder, and
credit-note refund reads its state straight off ``TransactionLine.settles_document_pk``
and nets reversals automatically, so nothing can drift out of sync with the GL.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.faktura.errors import (
    NotPayableError,
    NotRefundableError,
    PaymentExceedsOutstandingError,
    PaymentInFutureError,
    PaymentNotFoundError,
    RefundExceedsCreditNoteError,
)
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service import credit_summaries, get_document
from myntos.domain.faktura.totals import effective_exchange_rate, nok_restatement, totals
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BAD_DEBT_VOUCHER_TYPE,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    CUSTOMER_ADVANCE_ACCOUNT,
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    PAYMENT_REALLOCATION_VOUCHER_TYPE,
    RECEIVABLES_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
    SALES_JOURNAL_DESCRIPTION,
    SALES_JOURNAL_ID,
    SALES_JOURNAL_TYPE,
)
from myntos.domain.ledger.errors import (
    CannotReverseHereError,
    ChartIncompleteError,
    InvalidAmountError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PAYMENT_ACCOUNTS, PaymentMethod

# The day a payment or refund may be dated up to is the day in Norway. In UTC a
# payment typed in just after midnight on the day it came would look future-dated.
_OSLO = ZoneInfo("Europe/Oslo")

# A voucher's description column is 255 characters; a long buyer name must not
# turn a payment or refund into a database error.
_DESCRIPTION_LENGTH = 255


class PaymentState(enum.StrEnum):
    """Where an issued invoice stands, read off its payments and settlements."""

    UBETALT = "ubetalt"
    DELVIS_BETALT = "delvis_betalt"
    BETALT = "betalt"
    # Cancelled by a kreditnota. Nothing is owed on it whatever was paid; what
    # was paid before the credit is owed back to the customer.
    KREDITERT = "kreditert"
    # Written off as an uncollectible bad debt (tap på fordring, 7830).
    # Account 1500 is closed; reversing the write-off voucher reopens the invoice.
    TAPSFORT = "tapsfort"


@dataclass(frozen=True)
class InvoicePayment:
    """One payment of an invoice that still stands (neither reversed nor a reversal)."""

    voucher_id: int
    voucher_no: str
    paid_on: date
    # Amount settled in the invoice's currency (NOK for NOK invoices, foreign for FX).
    amount: Decimal
    # 1920 for the bank, 1900 for cash.
    payment_account: str
    # Actual NOK received on 1920/1900.
    paid_nok: Decimal = ZERO
    # Carrying NOK relieved off 1500 Kundefordringer.
    settled_nok: Decimal = ZERO
    # Realized FX difference in NOK: > 0 = gain (Cr 8060), < 0 = loss (Dr 8160).
    fx_gain_loss: Decimal = ZERO
    # Excess NOK credited to 2900 Forskudd fra kunder when allow_overpayment=True.
    overpayment_amount: Decimal = ZERO


@dataclass(frozen=True)
class Settlement:
    """What an issued invoice has been paid, charged, written off, and what is left."""

    paid: Decimal
    outstanding: Decimal
    state: PaymentState
    payments: tuple[InvoicePayment, ...]
    reminder_charges: Decimal = ZERO
    written_off: Decimal = ZERO
    credited: Decimal = ZERO
    write_off_voucher_id: int | None = None
    write_off_voucher_no: str | None = None
    write_off_date: date | None = None
    paid_nok: Decimal = ZERO
    outstanding_nok: Decimal = ZERO
    credited_nok: Decimal = ZERO
    overpayment_total: Decimal = ZERO


@dataclass(frozen=True)
class CreditNoteRefund:
    """One standing bank/cash refund paid back to the customer on a credit note."""

    voucher_id: int
    voucher_no: str
    refunded_on: date
    # Refunded amount in the credit note's currency.
    amount: Decimal
    # 1920 for bank, 1900 for cash.
    payment_account: str
    # Actual NOK paid out from 1920/1900.
    paid_nok: Decimal = ZERO
    # Carrying NOK debited on 1500.
    settled_nok: Decimal = ZERO
    # Realized FX difference in NOK: > 0 = gain (Cr 8060), < 0 = loss (Dr 8160).
    fx_gain_loss: Decimal = ZERO


@dataclass(frozen=True)
class RefundSettlement:
    """How much of an issued credit note has been refunded to the customer."""

    refunded: Decimal
    remaining_refundable: Decimal
    refunded_nok: Decimal
    remaining_refundable_nok: Decimal
    refunds: tuple[CreditNoteRefund, ...]


@dataclass
class _VoucherBreakdown:
    payment_account: str = ""
    paid_nok: Decimal = ZERO
    fx_gain_loss: Decimal = ZERO
    overpayment_amount: Decimal = ZERO


def today_in_norway() -> date:
    return datetime.now(_OSLO).date()


def _is_payable_kind(document: SalesDocument) -> bool:
    return document.is_issued and not document.is_credit_note


def _is_refundable_kind(document: SalesDocument) -> bool:
    return document.is_issued and document.is_credit_note


def _signed_doc_amount(
    document: SalesDocument,
    *,
    debit: Decimal,
    credit: Decimal,
    currency_code: str | None,
    currency_amount: Decimal | None,
    credit_is_positive: bool,
) -> Decimal:
    """Resolve signed settlement amount in ``document.currency_code`` (reversal-safe)."""
    nok_signed = (credit - debit) if credit_is_positive else (debit - credit)
    if document.currency_code == "NOK":
        return nok_signed
    if currency_amount is not None and currency_code == document.currency_code:
        positive = (credit > debit) if credit_is_positive else (debit > credit)
        return currency_amount if positive else -currency_amount
    rate = effective_exchange_rate(document) or Decimal("1")
    return quantize_money(nok_signed / rate)


async def _voucher_breakdowns(
    db: AsyncSession, voucher_pks: Sequence[int]
) -> dict[int, _VoucherBreakdown]:
    """Read bank/cash account, actual NOK cash movement, FX gain/loss, and 2900 advance."""
    if not voucher_pks:
        return {}
    rows = await db.execute(
        select(
            TransactionLine.transaction_pk,
            Account.account_number,
            TransactionLine.debit,
            TransactionLine.credit,
        )
        .join(Account, Account.id == TransactionLine.account_id)
        .where(TransactionLine.transaction_pk.in_(list(voucher_pks)))
    )
    found: dict[int, _VoucherBreakdown] = {}
    for voucher_pk, account_number, raw_debit, raw_credit in rows.all():
        debit = raw_debit or ZERO
        credit = raw_credit or ZERO
        entry = found.setdefault(voucher_pk, _VoucherBreakdown())
        if account_number in PAYMENT_ACCOUNTS:
            entry.payment_account = account_number
            entry.paid_nok = debit if debit > ZERO else credit
        elif account_number == FX_GAIN_ACCOUNT:
            entry.fx_gain_loss += credit - debit
        elif account_number == FX_LOSS_ACCOUNT:
            entry.fx_gain_loss -= debit - credit
        elif account_number == CUSTOMER_ADVANCE_ACCOUNT:
            entry.overpayment_amount += credit - debit
    return found


async def settlements(
    db: AsyncSession,
    *,
    company: Company,
    documents: Sequence[SalesDocument],
    credited: Mapping[int, int] | None = None,
    credited_amounts: Mapping[int, Decimal] | None = None,
    credited_nok_amounts: Mapping[int, Decimal] | None = None,
) -> dict[int, Settlement]:
    """``{invoice id: Settlement}`` for the issued fakturaer given.

    Drafts and kreditnotaer get no entry: neither is owed anything. Partial
    credit notes reduce ``outstanding`` directly, while full crediting (single
    or cumulative) marks the invoice ``kreditert``.
    """
    payable = [document for document in documents if _is_payable_kind(document)]
    if not payable:
        return {}
    doc_by_id = {document.id: document for document in payable}
    ids = list(doc_by_id)
    resolved_credited: dict[int, Decimal]
    resolved_credited_nok: dict[int, Decimal]
    if credited_amounts is not None:
        resolved_credited = dict(credited_amounts)
        if credited_nok_amounts is not None:
            resolved_credited_nok = dict(credited_nok_amounts)
        else:
            resolved_credited_nok = {}
            for doc in payable:
                amt = resolved_credited.get(doc.id, ZERO)
                if doc.currency_code == "NOK":
                    resolved_credited_nok[doc.id] = amt
                else:
                    rate = effective_exchange_rate(doc) or Decimal("1")
                    resolved_credited_nok[doc.id] = quantize_money(amt * rate)
    else:
        summaries = await credit_summaries(db, ids)
        resolved_credited = {
            doc_id: summary.credited_amount for doc_id, summary in summaries.items()
        }
        resolved_credited_nok = {
            doc_id: summary.credited_amount_nok for doc_id, summary in summaries.items()
        }
        if credited is not None:
            for doc in payable:
                if doc.id in credited and doc.id not in resolved_credited:
                    resolved_credited[doc.id] = totals(doc).payable
                    nok = nok_restatement(doc)
                    resolved_credited_nok[doc.id] = (
                        nok.payable_nok if nok is not None else totals(doc).payable
                    )
    rows = (
        await db.execute(
            select(
                TransactionLine.settles_document_pk,
                Transaction.id,
                Transaction.transaction_id,
                Transaction.transaction_date,
                Transaction.reverses_transaction_pk,
                Transaction.voucher_type,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            # Through the company's journals as well as through the invoice:
            # the invoices are this company's already, and a line in another
            # company's books naming one of them would be a bug this keeps out
            # of the figures rather than a payment.
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.settles_document_pk.in_(ids),
            )
            .order_by(Transaction.transaction_date, Transaction.id)
        )
    ).all()
    reversed_ = {row.reverses_transaction_pk for row in rows if row.reverses_transaction_pk}
    standing = [
        row for row in rows if row.reverses_transaction_pk is None and row.id not in reversed_
    ]
    standing_payments = [
        row
        for row in standing
        if row.voucher_type
        not in {REMINDER_VOUCHER_TYPE, BAD_DEBT_VOUCHER_TYPE, CREDIT_NOTE_REFUND_VOUCHER_TYPE}
    ]
    breakdowns = await _voucher_breakdowns(db, [row.id for row in standing_payments])

    paid: dict[int, Decimal] = {}
    paid_nok_map: dict[int, Decimal] = {}
    reminder_charges: dict[int, Decimal] = {}
    reminder_charges_nok: dict[int, Decimal] = {}
    written_off: dict[int, Decimal] = {}
    written_off_nok: dict[int, Decimal] = {}

    for row in rows:
        doc_pk = row.settles_document_pk
        doc = doc_by_id[doc_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        if row.voucher_type == REMINDER_VOUCHER_TYPE:
            # Reminder vouchers debit 1500 to add fees/interest; a reversal
            # credits 1500, netting the pair back to zero automatically.
            reminder_charges_nok[doc_pk] = reminder_charges_nok.get(doc_pk, ZERO) + (debit - credit)
            reminder_charges[doc_pk] = reminder_charges.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=False,
            )
        elif row.voucher_type == BAD_DEBT_VOUCHER_TYPE:
            # Bad-debt write-offs credit 1500; a reversal debits 1500 and
            # reopens the invoice automatically.
            written_off_nok[doc_pk] = written_off_nok.get(doc_pk, ZERO) + (credit - debit)
            written_off[doc_pk] = written_off.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=True,
            )
        elif row.voucher_type == CREDIT_NOTE_REFUND_VOUCHER_TYPE:
            continue
        else:
            paid_nok_map[doc_pk] = paid_nok_map.get(doc_pk, ZERO) + (credit - debit)
            paid[doc_pk] = paid.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=True,
            )

    listed: dict[int, list[InvoicePayment]] = {}
    for row in standing_payments:
        doc = doc_by_id[row.settles_document_pk]
        settled_nok = (row.credit or ZERO) - (row.debit or ZERO)
        settled_doc = _signed_doc_amount(
            doc,
            debit=row.debit or ZERO,
            credit=row.credit or ZERO,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
            credit_is_positive=True,
        )
        detail = breakdowns.get(row.id)
        is_realloc = row.voucher_type == PAYMENT_REALLOCATION_VOUCHER_TYPE
        listed.setdefault(row.settles_document_pk, []).append(
            InvoicePayment(
                voucher_id=row.id,
                voucher_no=row.transaction_id,
                paid_on=row.transaction_date,
                amount=settled_doc,
                payment_account=(
                    RECEIVABLES_ACCOUNT
                    if is_realloc
                    else (detail.payment_account if detail is not None else "")
                ),
                paid_nok=(
                    settled_nok
                    if is_realloc
                    else (detail.paid_nok if detail is not None else settled_nok)
                ),
                settled_nok=settled_nok,
                fx_gain_loss=(
                    ZERO
                    if is_realloc and settled_nok < ZERO
                    else (detail.fx_gain_loss if detail is not None else ZERO)
                ),
                overpayment_amount=detail.overpayment_amount if detail is not None else ZERO,
            )
        )

    write_off_meta: dict[int, tuple[int, str, date]] = {}
    for row in standing:
        if row.voucher_type == BAD_DEBT_VOUCHER_TYPE:
            write_off_meta[row.settles_document_pk] = (
                row.id,
                row.transaction_id,
                row.transaction_date,
            )

    found: dict[int, Settlement] = {}
    for document in payable:
        computed = totals(document)
        total = computed.payable
        nok = nok_restatement(document, computed)
        total_nok = nok.payable_nok if nok is not None else total

        charges = reminder_charges.get(document.id, ZERO)
        charges_nok = reminder_charges_nok.get(document.id, ZERO)
        received = paid.get(document.id, ZERO)
        received_nok = paid_nok_map.get(document.id, ZERO)
        loss = written_off.get(document.id, ZERO)
        loss_nok = written_off_nok.get(document.id, ZERO)
        credited_amt = resolved_credited.get(document.id, ZERO)
        credited_nok = resolved_credited_nok.get(document.id, ZERO)
        meta = write_off_meta.get(document.id)
        doc_payments = tuple(listed.get(document.id, ()))
        overpay_total = sum((p.overpayment_amount for p in doc_payments), start=ZERO)

        if credited_amt >= total > ZERO:
            state = PaymentState.KREDITERT
            outstanding = -received
            outstanding_nok = -received_nok
        else:
            outstanding = total - credited_amt + charges - received - loss
            outstanding_nok = total_nok - credited_nok + charges_nok - received_nok - loss_nok
            if loss > ZERO and outstanding <= ZERO:
                state = PaymentState.TAPSFORT
            elif outstanding <= ZERO:
                state = PaymentState.BETALT
            elif received == ZERO and loss == ZERO:
                state = PaymentState.UBETALT
            else:
                state = PaymentState.DELVIS_BETALT
        found[document.id] = Settlement(
            paid=received,
            outstanding=outstanding,
            state=state,
            payments=doc_payments,
            reminder_charges=charges,
            written_off=loss,
            credited=credited_amt,
            write_off_voucher_id=meta[0] if meta is not None else None,
            write_off_voucher_no=meta[1] if meta is not None else None,
            write_off_date=meta[2] if meta is not None else None,
            paid_nok=received_nok,
            outstanding_nok=outstanding_nok,
            credited_nok=credited_nok,
            overpayment_total=overpay_total,
        )
    return found


async def settlement_of(
    db: AsyncSession, *, company: Company, document: SalesDocument
) -> Settlement | None:
    """:func:`settlements` for one document; ``None`` for a draft or a kreditnota."""
    return (await settlements(db, company=company, documents=[document])).get(document.id)


async def refund_settlements(
    db: AsyncSession,
    *,
    company: Company,
    documents: Sequence[SalesDocument],
) -> dict[int, RefundSettlement]:
    """``{credit_note_id: RefundSettlement}`` for issued credit notes."""
    refundable = [document for document in documents if _is_refundable_kind(document)]
    if not refundable:
        return {}
    doc_by_id = {document.id: document for document in refundable}
    ids = list(doc_by_id)
    rows = (
        await db.execute(
            select(
                TransactionLine.settles_document_pk,
                Transaction.id,
                Transaction.transaction_id,
                Transaction.transaction_date,
                Transaction.reverses_transaction_pk,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.voucher_type == CREDIT_NOTE_REFUND_VOUCHER_TYPE,
                TransactionLine.settles_document_pk.in_(ids),
            )
            .order_by(Transaction.transaction_date, Transaction.id)
        )
    ).all()
    reversed_ = {row.reverses_transaction_pk for row in rows if row.reverses_transaction_pk}
    standing = [
        row for row in rows if row.reverses_transaction_pk is None and row.id not in reversed_
    ]
    breakdowns = await _voucher_breakdowns(db, [row.id for row in standing])

    refunded_doc: dict[int, Decimal] = {}
    refunded_nok: dict[int, Decimal] = {}
    for row in rows:
        doc_pk = row.settles_document_pk
        doc = doc_by_id[doc_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        # Refund debits 1500; reversal credits 1500.
        refunded_nok[doc_pk] = refunded_nok.get(doc_pk, ZERO) + (debit - credit)
        refunded_doc[doc_pk] = refunded_doc.get(doc_pk, ZERO) + _signed_doc_amount(
            doc,
            debit=debit,
            credit=credit,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
            credit_is_positive=False,
        )

    listed: dict[int, list[CreditNoteRefund]] = {}
    for row in standing:
        doc = doc_by_id[row.settles_document_pk]
        settled_nok = (row.debit or ZERO) - (row.credit or ZERO)
        settled_doc = _signed_doc_amount(
            doc,
            debit=row.debit or ZERO,
            credit=row.credit or ZERO,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
            credit_is_positive=False,
        )
        detail = breakdowns.get(row.id)
        listed.setdefault(row.settles_document_pk, []).append(
            CreditNoteRefund(
                voucher_id=row.id,
                voucher_no=row.transaction_id,
                refunded_on=row.transaction_date,
                amount=settled_doc,
                payment_account=detail.payment_account if detail is not None else "",
                paid_nok=detail.paid_nok if detail is not None else settled_nok,
                settled_nok=settled_nok,
                fx_gain_loss=detail.fx_gain_loss if detail is not None else ZERO,
            )
        )

    found: dict[int, RefundSettlement] = {}
    for document in refundable:
        computed = totals(document)
        total_doc = computed.payable
        nok = nok_restatement(document, computed)
        total_nok = nok.payable_nok if nok is not None else total_doc
        done_doc = refunded_doc.get(document.id, ZERO)
        done_nok = refunded_nok.get(document.id, ZERO)
        found[document.id] = RefundSettlement(
            refunded=done_doc,
            remaining_refundable=max(ZERO, total_doc - done_doc),
            refunded_nok=done_nok,
            remaining_refundable_nok=max(ZERO, total_nok - done_nok),
            refunds=tuple(listed.get(document.id, ())),
        )
    return found


async def refund_settlement_of(
    db: AsyncSession, *, company: Company, document: SalesDocument
) -> RefundSettlement | None:
    """:func:`refund_settlements` for one credit note; ``None`` for drafts/invoices."""
    return (await refund_settlements(db, company=company, documents=[document])).get(document.id)


def _format_money(currency_code: str, value: Decimal) -> str:
    if currency_code == "NOK":
        return f"{_kroner(value)} kr"
    return f"{currency_code} {_kroner(value)}"


async def register_payment(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    paid_on: date,
    amount: Decimal | None = None,
    paid_nok: Decimal | None = None,
    settled_foreign_amount: Decimal | None = None,
    allow_overpayment: bool = False,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> tuple[SalesDocument, Transaction]:
    """Book a customer's payment on an issued invoice (NOK or foreign currency).

    For NOK invoices, ``amount`` (or ``paid_nok``) is the NOK received. When
    ``allow_overpayment=True`` and the customer paid more than ``outstanding``,
    1500 is settled up to ``outstanding`` (closing the invoice) and the excess
    is credited to 2900 Forskudd fra kunder with the customer's ``party_id``.

    For foreign-currency invoices, ``paid_nok`` (or ``amount`` when ``paid_nok``
    is omitted) is the actual NOK received in the bank, and
    ``settled_foreign_amount`` is the foreign amount settled (defaulting to the
    remaining foreign balance). On final settlement, exact remaining NOK on 1500
    is relieved so 1500 zeroes cleanly, and ``paid_nok - settled_receivable_nok``
    is booked VAT-free to 8060 Valutagevinst (Cr) or 8160 Valutatap (Dr).
    """
    # Locked first, so two payments of the same invoice sent at once are
    # checked against each other rather than both against the same balance.
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    if document.is_credit_note:
        raise NotPayableError(
            "en kreditnota betales ikke inn: det er selskapet som skylder kunden pengene"
        )
    if not document.is_issued:
        raise NotPayableError("fakturaen er ikke utstedt ennå, så kunden skylder ingenting på den")
    if paid_on > (today or today_in_norway()):
        raise PaymentInFutureError(
            f"datoen {paid_on:%d.%m.%Y} er fram i tid. Registrer innbetalingen på dagen "
            "pengene kom, slik kontoutskriften viser det"
        )
    settlement = await settlement_of(db, company=company, document=document)
    assert settlement is not None  # noqa: S101 - an issued faktura always has one
    if settlement.state is PaymentState.KREDITERT:
        raise NotPayableError(
            f"faktura {document.document_number} er kreditert, så kunden skylder ingenting på den"
        )
    if settlement.state is PaymentState.TAPSFORT:
        raise NotPayableError(
            f"faktura {document.document_number} er tapsført. Reverser tapsføringen dersom "
            "kunden likevel har betalt"
        )
    if settlement.outstanding <= ZERO:
        raise PaymentExceedsOutstandingError(
            f"faktura {document.document_number} er allerede betalt"
        )

    description = f"Innbetaling faktura {document.document_number}, {document.buyer_name}"

    if document.currency_code == "NOK":
        actual_paid = paid_nok if paid_nok is not None else amount
        if actual_paid is None or actual_paid <= ZERO:
            raise InvalidAmountError("innbetalt beløp må være større enn null")
        if paid_nok is not None and amount is not None and paid_nok != amount:
            raise InvalidAmountError("beløp og betalt i NOK må være like for en faktura i NOK")
        actual_paid_nok = quantize_money(actual_paid)

        if actual_paid_nok > settlement.outstanding:
            if not allow_overpayment:
                raise PaymentExceedsOutstandingError(
                    f"det står {_kroner(settlement.outstanding)} kr igjen på faktura "
                    f"{document.document_number}, og innbetalingen er på "
                    f"{_kroner(actual_paid_nok)} kr. Det som er betalt for mye, er ikke "
                    "en betaling av denne fakturaen"
                )
            settled_nok = settlement.outstanding
            overpayment_nok = actual_paid_nok - settled_nok
        else:
            settled_nok = actual_paid_nok
            overpayment_nok = ZERO

        transaction = await ledger_service.record_invoice_payment(
            db,
            company=company,
            document_pk=document.id,
            party_pk=document.party_id,
            occurred_on=paid_on,
            amount=actual_paid_nok,
            settled_receivable_nok=settled_nok,
            overpayment_nok=overpayment_nok,
            fx_gain_loss_nok=ZERO,
            description=description[:_DESCRIPTION_LENGTH],
            payment_method=payment_method,
            created_by_user_id=created_by_user_id,
        )
        return document, transaction

    # Foreign-currency invoice settlement with agio (8060) / disagio (8160).
    rate = effective_exchange_rate(document)
    if rate is None or rate <= ZERO:  # pragma: no cover - issued FX invoice always has a rate
        raise InvalidAmountError(f"faktura {document.document_number} mangler valutakurs")

    if paid_nok is not None:
        actual_paid_nok_raw = paid_nok
        requested_foreign_raw = (
            settled_foreign_amount
            if settled_foreign_amount is not None
            else (amount if amount is not None else settlement.outstanding)
        )
    else:
        if amount is None:
            raise InvalidAmountError("oppgi innbetalt beløp i NOK")
        actual_paid_nok_raw = amount
        requested_foreign_raw = (
            settled_foreign_amount if settled_foreign_amount is not None else settlement.outstanding
        )

    if actual_paid_nok_raw <= ZERO:
        raise InvalidAmountError("innbetalt beløp i NOK må være større enn null")
    if requested_foreign_raw <= ZERO:
        raise InvalidAmountError(
            f"avregnet beløp i {document.currency_code} må være større enn null"
        )

    actual_paid_nok = quantize_money(actual_paid_nok_raw)
    requested_foreign = quantize_money(requested_foreign_raw)

    if requested_foreign > settlement.outstanding:
        if not allow_overpayment:
            raise PaymentExceedsOutstandingError(
                f"det står {_format_money(document.currency_code, settlement.outstanding)} igjen "
                f"på faktura {document.document_number}, og avregnet beløp er "
                f"{_format_money(document.currency_code, requested_foreign)}. Det som er betalt "
                "for mye, er ikke en betaling av denne fakturaen"
            )
        settled_foreign = settlement.outstanding
        overpayment_foreign = requested_foreign - settled_foreign
        overpayment_nok = quantize_money(actual_paid_nok * overpayment_foreign / requested_foreign)
        paid_for_invoice_nok = actual_paid_nok - overpayment_nok
        settled_nok = settlement.outstanding_nok
        fx_gain_loss_nok = paid_for_invoice_nok - settled_nok
    else:
        settled_foreign = requested_foreign
        overpayment_nok = ZERO
        if settled_foreign == settlement.outstanding:
            # Final settlement uses exact remaining NOK on 1500 so rounding
            # differences from earlier partial settlements never leave dust.
            settled_nok = settlement.outstanding_nok
        else:
            # Reserve at least 1 øre on 1500 while foreign balance remains so a
            # partial payment cannot exhaust NOK carrying value and strand the
            # final settlement with settled_nok == 0.
            max_partial_nok = (
                settlement.outstanding_nok - Decimal("0.01")
                if settlement.outstanding_nok > Decimal("0.01")
                else settlement.outstanding_nok
            )
            settled_nok = min(quantize_money(settled_foreign * rate), max_partial_nok)
            if settled_nok <= ZERO and settlement.outstanding_nok > ZERO:
                settled_nok = min(Decimal("0.01"), settlement.outstanding_nok)
        fx_gain_loss_nok = actual_paid_nok - settled_nok

    transaction = await ledger_service.record_invoice_payment(
        db,
        company=company,
        document_pk=document.id,
        party_pk=document.party_id,
        occurred_on=paid_on,
        amount=actual_paid_nok,
        settled_receivable_nok=settled_nok,
        overpayment_nok=overpayment_nok,
        fx_gain_loss_nok=fx_gain_loss_nok,
        currency_code=document.currency_code,
        currency_amount=settled_foreign,
        exchange_rate=rate,
        description=description[:_DESCRIPTION_LENGTH],
        payment_method=payment_method,
        created_by_user_id=created_by_user_id,
    )
    return document, transaction


_NON_PAYMENT_VOUCHER_TYPES: frozenset[str] = frozenset(
    {REMINDER_VOUCHER_TYPE, BAD_DEBT_VOUCHER_TYPE, CREDIT_NOTE_REFUND_VOUCHER_TYPE}
)

_REALLOCATION_REVERSAL_MSG = (
    "innbetalinger som er omført ved datoendring kan ikke reverseres direkte her: "
    "reverser det opprinnelige betalingsbilaget under Betaling i stedet"
)


async def reverse_payment(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    voucher_pk: int,
    created_by_user_id: int | None = None,
) -> tuple[SalesDocument, Transaction]:
    """Undo one customer payment on an issued invoice by posting its mirror reversal.

    Posted payment vouchers are immutable under Norwegian bookkeeping law
    (bokføringsloven § 9), so undoing a payment always posts an offsetting
    reversal voucher in the original payment's period carrying the same
    ``settles_document_pk``. The invoice's balance and status recalculate
    immediately off the ledger.
    """
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    # Look up the voucher scoped to both company and document before inspecting
    # document state so a caller cannot probe another company's voucher ids
    # through a draft or credit note of their own.
    original = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .where(
            Journal.company_id == company.id,
            Transaction.id == voucher_pk,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            TransactionLine.settles_document_pk == document.id,
            or_(
                Transaction.voucher_type.is_(None),
                Transaction.voucher_type.not_in(_NON_PAYMENT_VOUCHER_TYPES),
            ),
        )
        .limit(1)
    )
    if original is None:
        raise PaymentNotFoundError("finner ikke denne innbetalingen på fakturaen")
    if document.is_credit_note:
        raise NotPayableError(
            "en kreditnota har ingen innbetalinger å reversere: "
            "reverser eventuelle utbetalinger i stedet"
        )
    if not document.is_issued:
        raise NotPayableError(
            "fakturaen er ikke utstedt ennå og har ingen innbetalinger å reversere"
        )
    if original.voucher_type == PAYMENT_REALLOCATION_VOUCHER_TYPE:
        raise CannotReverseHereError(_REALLOCATION_REVERSAL_MSG)

    reversal = await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=original.id,
        created_by_user_id=created_by_user_id,
    )
    return document, reversal


async def reverse_all_payments(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    created_by_user_id: int | None = None,
) -> tuple[SalesDocument, list[Transaction]]:
    """Mark a paid or partially paid invoice unpaid by reversing all standing payments atomically.

    Posts one immutable mirror reversal voucher per standing payment inside the
    same database transaction, so a locked period or closed financial year on
    any payment rolls back the entire operation cleanly.
    """
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    if document.is_credit_note:
        raise NotPayableError(
            "en kreditnota har ingen innbetalinger å reversere: "
            "reverser eventuelle utbetalinger i stedet"
        )
    if not document.is_issued:
        raise NotPayableError(
            "fakturaen er ikke utstedt ennå og har ingen innbetalinger å reversere"
        )

    settlement = await settlement_of(db, company=company, document=document)
    assert settlement is not None  # noqa: S101 - an issued faktura always has one
    if not settlement.payments:
        raise NotPayableError(
            f"faktura {document.document_number} har ingen registrerte innbetalinger å reversere"
        )
    if any(payment.payment_account == RECEIVABLES_ACCOUNT for payment in settlement.payments):
        raise CannotReverseHereError(_REALLOCATION_REVERSAL_MSG)

    reversals: list[Transaction] = []
    for payment in settlement.payments:
        reversal = await ledger_service.reverse_cash_flow(
            db,
            company=company,
            voucher_pk=payment.voucher_id,
            created_by_user_id=created_by_user_id,
        )
        reversals.append(reversal)
    return document, reversals


async def register_credit_note_refund(
    db: AsyncSession,
    *,
    company: Company,
    credit_note_pk: int,
    refunded_on: date,
    amount: Decimal | None = None,
    paid_nok: Decimal | None = None,
    settled_foreign_amount: Decimal | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> tuple[SalesDocument, Transaction]:
    """Book a bank/cash refund paid back to a customer against an issued credit note.

    Posts an immutable voucher: Dr 1500 Kundefordringer (with customer ``party_id``
    and ``settles_document_pk = credit_note.id``) / Cr 1920 or 1900, plus
    realized agio (Cr 8060) or disagio (Dr 8160) for foreign-currency credit notes.
    Cumulative refunds cannot exceed the credit note total.
    """
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == credit_note_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=credit_note_pk)
    if not document.is_credit_note:
        raise NotRefundableError(
            "bare en utstedt kreditnota kan utbetales som refusjon. Opprett en kreditnota først"
        )
    if not document.is_issued:
        raise NotRefundableError("kreditnotaen er ikke utstedt ennå og kan ikke utbetales")
    if refunded_on > (today or today_in_norway()):
        raise PaymentInFutureError(
            f"datoen {refunded_on:%d.%m.%Y} er fram i tid. Registrer utbetalingen på dagen "
            "pengene ble overført, slik kontoutskriften viser det"
        )

    refund_state = await refund_settlement_of(db, company=company, document=document)
    assert refund_state is not None  # noqa: S101 - issued credit note always has one
    if refund_state.remaining_refundable <= ZERO:
        raise RefundExceedsCreditNoteError(
            f"kreditnota {document.document_number} er allerede utbetalt i sin helhet"
        )

    description = f"Utbetaling kreditnota {document.document_number}, {document.buyer_name}"

    if document.currency_code == "NOK":
        actual_paid = paid_nok if paid_nok is not None else amount
        if actual_paid is None or actual_paid <= ZERO:
            raise InvalidAmountError("utbetalt beløp må være større enn null")
        if paid_nok is not None and amount is not None and paid_nok != amount:
            raise InvalidAmountError("beløp og utbetalt i NOK må være like for en kreditnota i NOK")
        actual_paid_nok = quantize_money(actual_paid)
        if actual_paid_nok > refund_state.remaining_refundable:
            raise RefundExceedsCreditNoteError(
                f"det står {_kroner(refund_state.remaining_refundable)} kr igjen å utbetale på "
                f"kreditnota {document.document_number}, og forespurt utbetaling er på "
                f"{_kroner(actual_paid_nok)} kr"
            )
        transaction = await ledger_service.record_credit_note_refund(
            db,
            company=company,
            credit_note_pk=document.id,
            party_pk=document.party_id,
            occurred_on=refunded_on,
            paid_nok=actual_paid_nok,
            settled_credit_nok=actual_paid_nok,
            fx_gain_loss_nok=ZERO,
            description=description[:_DESCRIPTION_LENGTH],
            payment_method=payment_method,
            created_by_user_id=created_by_user_id,
        )
        return document, transaction

    # Foreign-currency credit note refund with agio (8060) / disagio (8160).
    rate = effective_exchange_rate(document)
    if rate is None or rate <= ZERO:  # pragma: no cover - issued FX credit note always has a rate
        raise InvalidAmountError(f"kreditnota {document.document_number} mangler valutakurs")

    if paid_nok is not None:
        actual_paid_nok_raw = paid_nok
        requested_foreign_raw = (
            settled_foreign_amount
            if settled_foreign_amount is not None
            else (amount if amount is not None else refund_state.remaining_refundable)
        )
    else:
        if amount is None:
            raise InvalidAmountError("oppgi utbetalt beløp i NOK")
        actual_paid_nok_raw = amount
        requested_foreign_raw = (
            settled_foreign_amount
            if settled_foreign_amount is not None
            else refund_state.remaining_refundable
        )

    if actual_paid_nok_raw <= ZERO:
        raise InvalidAmountError("utbetalt beløp i NOK må være større enn null")
    if requested_foreign_raw <= ZERO:
        raise InvalidAmountError(
            f"avregnet beløp i {document.currency_code} må være større enn null"
        )

    actual_paid_nok = quantize_money(actual_paid_nok_raw)
    requested_foreign = quantize_money(requested_foreign_raw)

    if requested_foreign > refund_state.remaining_refundable:
        raise RefundExceedsCreditNoteError(
            f"det står {_format_money(document.currency_code, refund_state.remaining_refundable)} "
            f"igjen å utbetale på kreditnota {document.document_number}, og forespurt beløp er "
            f"{_format_money(document.currency_code, requested_foreign)}"
        )

    if requested_foreign == refund_state.remaining_refundable:
        settled_credit_nok = refund_state.remaining_refundable_nok
    else:
        settled_credit_nok = min(
            quantize_money(requested_foreign * rate),
            refund_state.remaining_refundable_nok,
        )
    # Outgoing cash: paying less NOK than carried on 1500 is an FX gain (8060 Cr);
    # paying more NOK than carried is an FX loss (8160 Dr).
    fx_gain_loss_nok = settled_credit_nok - actual_paid_nok

    transaction = await ledger_service.record_credit_note_refund(
        db,
        company=company,
        credit_note_pk=document.id,
        party_pk=document.party_id,
        occurred_on=refunded_on,
        paid_nok=actual_paid_nok,
        settled_credit_nok=settled_credit_nok,
        fx_gain_loss_nok=fx_gain_loss_nok,
        currency_code=document.currency_code,
        currency_amount=requested_foreign,
        exchange_rate=rate,
        description=description[:_DESCRIPTION_LENGTH],
        payment_method=payment_method,
        created_by_user_id=created_by_user_id,
    )
    return document, transaction


async def transfer_payments_between_invoices(
    db: AsyncSession,
    *,
    company: Company,
    original: SalesDocument,
    replacement: SalesDocument,
    settlement: Settlement,
    transfer_date: date,
    user_id: int | None = None,
    now: datetime | None = None,
) -> tuple[Transaction, Decimal, Decimal]:
    """Reallocate standing customer payments from a credited invoice onto its replacement.

    Posts one balanced, immutable voucher in the ``SALG`` journal:
    - Dr 1500 Kundefordringer (``settles_document_pk = original.id``) for the
      standing carrying NOK relieved off the credited invoice.
    - Cr 1500 Kundefordringer (``settles_document_pk = replacement.id``) for the
      carrying NOK applied to the replacement invoice.
    - For foreign-currency invoices whose issue-date exchange rate changed, any
      carrying NOK difference is booked to 8060 Valutagevinst (Cr) or 8160
      Valutatap (Dr) so total P&L + realized FX equals exact cash received.

    Bank/cash accounts (1920/1900) and existing bank-statement matches stay
    untouched. Returns ``(voucher, transferred_amount, transferred_nok)``.
    """
    old_paid = quantize_money(settlement.paid)
    old_paid_nok = quantize_money(settlement.paid_nok)
    if old_paid <= ZERO or old_paid_nok <= ZERO:
        raise InvalidAmountError("det finnes ingen innbetalinger å overføre")

    financial_year = await ledger_service.ensure_financial_year(
        db, company, transfer_date.year, on=transfer_date
    )
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == SALES_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=SALES_JOURNAL_ID,
            description=SALES_JOURNAL_DESCRIPTION,
            journal_type=SALES_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()

    is_foreign = replacement.currency_code != "NOK"
    if not is_foreign:
        new_paid_nok = old_paid_nok
    else:
        repl_tot = totals(replacement)
        repl_nok = nok_restatement(replacement, repl_tot)
        repl_rate = effective_exchange_rate(replacement) or Decimal("1")
        if old_paid >= repl_tot.payable and repl_nok is not None:
            new_paid_nok = repl_nok.payable_nok
        else:
            new_paid_nok = quantize_money(old_paid * repl_rate)

    # Positive fx_diff means the replacement carries higher NOK on 1500 than the
    # original did -> debit 8160 (disagio) to balance Cr new_paid_nok against Dr old_paid_nok.
    fx_diff = new_paid_nok - old_paid_nok
    if fx_diff > ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)
    elif fx_diff < ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)

    needed_numbers = {RECEIVABLES_ACCOUNT}
    if fx_diff > ZERO:
        needed_numbers.add(FX_LOSS_ACCOUNT)
    elif fx_diff < ZERO:
        needed_numbers.add(FX_GAIN_ACCOUNT)
    found_accounts = {
        acc.account_number: acc
        for acc in await db.scalars(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number.in_(needed_numbers),
            )
        )
    }
    for number in needed_numbers:
        if number not in found_accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")

    payment_refs = ", ".join(p.voucher_no for p in settlement.payments if p.voucher_no)
    ref_suffix = f" ({payment_refs})" if payment_refs else ""
    description = (
        f"Omføring av innbetaling fra faktura {original.document_number} til "
        f"{replacement.document_number}, {replacement.buyer_name}{ref_suffix}"
    )[:_DESCRIPTION_LENGTH]

    orig_rate = effective_exchange_rate(original) if is_foreign else None
    repl_rate_val = effective_exchange_rate(replacement) if is_foreign else None

    lines: list[TransactionLine] = [
        TransactionLine(
            account=found_accounts[RECEIVABLES_ACCOUNT],
            party_id=original.party_id,
            description=description,
            debit=old_paid_nok,
            credit=ZERO,
            settles_document_pk=original.id,
            currency_code=original.currency_code if is_foreign else "NOK",
            currency_amount=old_paid if is_foreign else None,
            exchange_rate=orig_rate,
        ),
        TransactionLine(
            account=found_accounts[RECEIVABLES_ACCOUNT],
            party_id=replacement.party_id,
            description=description,
            debit=ZERO,
            credit=new_paid_nok,
            settles_document_pk=replacement.id,
            currency_code=replacement.currency_code if is_foreign else "NOK",
            currency_amount=old_paid if is_foreign else None,
            exchange_rate=repl_rate_val,
        ),
    ]
    if fx_diff > ZERO:
        lines.append(
            TransactionLine(
                account=found_accounts[FX_LOSS_ACCOUNT],
                description=f"Valutatap ved datoendring av faktura {original.document_number}"[
                    :_DESCRIPTION_LENGTH
                ],
                debit=fx_diff,
                credit=ZERO,
            )
        )
    elif fx_diff < ZERO:
        lines.append(
            TransactionLine(
                account=found_accounts[FX_GAIN_ACCOUNT],
                description=f"Valutagevinst ved datoendring av faktura {original.document_number}"[
                    :_DESCRIPTION_LENGTH
                ],
                debit=ZERO,
                credit=-fx_diff,
            )
        )

    voucher_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year.year,
        period=transfer_date.month,
        transaction_date=transfer_date,
        gl_posting_date=transfer_date,
        description=description,
        voucher_type=PAYMENT_REALLOCATION_VOUCHER_TYPE,
        created_by_user_id=user_id,
    )
    voucher.lines = ledger_service._numbered(lines)
    posting.post(voucher, now=now)
    db.add(voucher)
    await db.flush()
    return voucher, old_paid, new_paid_nok
