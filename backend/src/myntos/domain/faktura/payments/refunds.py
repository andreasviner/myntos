"""Credit-note refund derivation and bank/cash refund booking on 1500 Kundefordringer."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.faktura.errors import (
    NotRefundableError,
    PaymentInFutureError,
    RefundExceedsCreditNoteError,
)
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.service import get_document
from myntos.domain.faktura.totals import effective_exchange_rate, nok_restatement, totals
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import CREDIT_NOTE_REFUND_VOUCHER_TYPE
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod

from .settlements import settlements
from .types import (
    _DESCRIPTION_LENGTH,
    CreditNoteRefund,
    RefundSettlement,
    _format_money,
    _is_refundable_kind,
    _signed_doc_amount,
    _voucher_breakdowns,
    today_in_norway,
)


@dataclass(frozen=True)
class _OriginalRefundCap:
    """Net refundable cash paid by the customer on the credited invoice."""

    original_document_number: str
    paid: Decimal
    net_paid_excess: Decimal
    remaining: Decimal
    remaining_nok: Decimal


async def _original_invoice_refund_caps(
    db: AsyncSession,
    *,
    company: Company,
    credit_notes: Sequence[SalesDocument],
) -> dict[int, _OriginalRefundCap]:
    """Compute remaining refundable cash per credited original invoice.

    A credit note on an unpaid invoice merely cancels the open receivable on
    1500: the customer paid nothing, so nothing may be refunded out of bank.
    When the customer paid in full or in part, the maximum cash refundable
    across all credit notes for that invoice is:

        max(0, paid + total_credited - (invoice_total + reminder_charges))
        minus refunds already paid across all credit notes of that invoice,

    never exceeding ``paid`` itself.
    """
    orig_ids = sorted(
        {doc.credits_document_pk for doc in credit_notes if doc.credits_document_pk is not None}
    )
    if not orig_ids:
        return {}

    originals = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.id.in_(orig_ids),
            )
        )
    )
    if not originals:
        return {}
    orig_by_id = {doc.id: doc for doc in originals}
    orig_settlements = await settlements(db, company=company, documents=originals)

    # Load all issued credit notes pointing to these originals so sibling
    # refunds are counted against the original invoice's net paid excess.
    sibling_cns = list(
        await db.scalars(
            select(SalesDocument).where(
                SalesDocument.company_id == company.id,
                SalesDocument.credits_document_pk.in_(list(orig_by_id)),
                SalesDocument.document_type == DocumentType.KREDITNOTA,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
            )
        )
    )
    cn_to_orig: dict[int, int] = {
        cn.id: cn.credits_document_pk for cn in sibling_cns if cn.credits_document_pk is not None
    }
    cn_by_id: dict[int, SalesDocument] = {cn.id: cn for cn in sibling_cns}

    refunded_per_orig: dict[int, Decimal] = {}
    refunded_nok_per_orig: dict[int, Decimal] = {}
    if cn_to_orig:
        refund_rows = (
            await db.execute(
                select(
                    TransactionLine.settles_document_pk,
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
                    TransactionLine.settles_document_pk.in_(list(cn_to_orig)),
                )
            )
        ).all()
        for row in refund_rows:
            cn = cn_by_id[row.settles_document_pk]
            orig_id = cn_to_orig[cn.id]
            debit = row.debit or ZERO
            credit = row.credit or ZERO
            refunded_nok_per_orig[orig_id] = refunded_nok_per_orig.get(orig_id, ZERO) + (
                debit - credit
            )
            refunded_per_orig[orig_id] = refunded_per_orig.get(orig_id, ZERO) + _signed_doc_amount(
                cn,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=False,
            )

    caps: dict[int, _OriginalRefundCap] = {}
    for orig in originals:
        orig_settlement = orig_settlements.get(orig.id)
        if orig_settlement is None:
            continue
        computed = totals(orig)
        orig_total = computed.payable
        nok = nok_restatement(orig, computed)
        orig_total_nok = nok.payable_nok if nok is not None else orig_total

        charges = orig_settlement.reminder_charges
        if orig.currency_code == "NOK":
            charges_nok = charges
        else:
            rate = effective_exchange_rate(orig) or Decimal("1")
            charges_nok = quantize_money(charges * rate)

        net_paid_excess = min(
            max(ZERO, orig_settlement.paid),
            max(ZERO, orig_settlement.paid + orig_settlement.credited - (orig_total + charges)),
        )
        net_paid_excess_nok = min(
            max(ZERO, orig_settlement.paid_nok),
            max(
                ZERO,
                orig_settlement.paid_nok
                + orig_settlement.credited_nok
                - (orig_total_nok + charges_nok),
            ),
        )
        already_refunded = refunded_per_orig.get(orig.id, ZERO)
        already_refunded_nok = refunded_nok_per_orig.get(orig.id, ZERO)
        caps[orig.id] = _OriginalRefundCap(
            original_document_number=orig.document_number or str(orig.id),
            paid=orig_settlement.paid,
            net_paid_excess=net_paid_excess,
            remaining=max(ZERO, net_paid_excess - already_refunded),
            remaining_nok=max(ZERO, net_paid_excess_nok - already_refunded_nok),
        )
    return caps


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
    original_caps = await _original_invoice_refund_caps(
        db, company=company, credit_notes=refundable
    )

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
        cn_remaining = max(ZERO, total_doc - done_doc)
        cn_remaining_nok = max(ZERO, total_nok - done_nok)

        orig_cap = (
            original_caps.get(document.credits_document_pk)
            if document.credits_document_pk is not None
            else None
        )
        if orig_cap is not None:
            remaining_doc = min(cn_remaining, orig_cap.remaining)
            remaining_nok = min(cn_remaining_nok, orig_cap.remaining_nok)
        else:
            remaining_doc = cn_remaining
            remaining_nok = cn_remaining_nok

        found[document.id] = RefundSettlement(
            refunded=done_doc,
            remaining_refundable=remaining_doc,
            refunded_nok=done_nok,
            remaining_refundable_nok=remaining_nok,
            refunds=tuple(listed.get(document.id, ())),
        )
    return found


async def refund_settlement_of(
    db: AsyncSession, *, company: Company, document: SalesDocument
) -> RefundSettlement | None:
    """:func:`refund_settlements` for one credit note; ``None`` for drafts/invoices."""
    return (await refund_settlements(db, company=company, documents=[document])).get(document.id)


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

    Cumulative refunds cannot exceed the credit note total OR the net cash
    actually paid by the customer on the credited invoice (a credit note on an
    unpaid invoice cancels the receivable and has 0 kr to refund).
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

    if document.credits_document_pk is not None:
        # Serialize concurrent refunds against sibling credit notes of the same invoice.
        await db.execute(
            select(SalesDocument.id)
            .where(
                SalesDocument.id == document.credits_document_pk,
                SalesDocument.company_id == company.id,
            )
            .with_for_update()
        )
        orig_caps = await _original_invoice_refund_caps(
            db, company=company, credit_notes=[document]
        )
        orig_cap = orig_caps.get(document.credits_document_pk)
        if orig_cap is not None:
            if orig_cap.paid <= ZERO:
                raise NotRefundableError(
                    f"faktura {orig_cap.original_document_number} er ikke betalt av kunden, "
                    f"så kreditnota {document.document_number} har intet innbetalt beløp å "
                    "utbetale som refusjon"
                )
            if orig_cap.net_paid_excess <= ZERO:
                raise NotRefundableError(
                    f"kunden har ikke betalt mer enn det som gjenstår på faktura "
                    f"{orig_cap.original_document_number}, så kreditnota "
                    f"{document.document_number} utligner kundefordringen og har intet beløp "
                    "til utbetaling"
                )

    refund_state = await refund_settlement_of(db, company=company, document=document)
    assert refund_state is not None  # noqa: S101 - issued credit note always has one
    if refund_state.remaining_refundable <= ZERO:
        if refund_state.refunded >= totals(document).payable:
            raise RefundExceedsCreditNoteError(
                f"kreditnota {document.document_number} er allerede utbetalt i sin helhet"
            )
        raise RefundExceedsCreditNoteError(
            f"hele det innbetalte beløpet som kan refunderes på kreditnota "
            f"{document.document_number}, er allerede utbetalt"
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
