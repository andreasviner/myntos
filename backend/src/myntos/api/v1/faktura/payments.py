"""Customer payment registration, payment reversal, and credit-note refund routes."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, BackgroundTasks, Request, status

from myntos.api.deps import CurrentCompany, CurrentUser, DbSession, key_post
from myntos.domain.bilag import context as bilag_context
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura.errors import InvoiceNotFoundError, PaymentNotFoundError
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT, _MAX_PG_INT32
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.peppol import service as peppol_service
from myntos.domain.webhooks import service as webhook_service

from .helpers import _faktura_response, _settled_faktura_response
from .schemas import (
    FakturaResponse,
    RegisterCreditNoteRefundRequest,
    RegisterPaymentRequest,
)

router = APIRouter(tags=["faktura"])


def _check_document_id(document_id: int) -> None:
    if document_id < 1 or document_id > _MAX_PG_INT32:
        raise InvoiceNotFoundError("finner ikke fakturaen")


def _check_voucher_id(voucher_id: int) -> None:
    if voucher_id < 1 or voucher_id > _MAX_PG_INT32:
        raise PaymentNotFoundError("finner ikke innbetalingen på denne fakturaen")


def _check_payment_bounds(*values: Decimal | None) -> None:
    """Reject non-finite, non-positive, extreme, or sub-øre amounts before quantize_money()."""
    for value in values:
        if value is None:
            continue
        if not value.is_finite():
            raise InvalidAmountError("beløpet er ikke et gyldig tall")
        if value <= ZERO:
            raise InvalidAmountError("beløpet må være større enn null")
        if value > _MAX_MONEY_AMOUNT:
            raise InvalidAmountError("beløpet er for høyt")
        if quantize_money(value) <= ZERO:
            raise InvalidAmountError("beløpet må være større enn null")


@router.post(
    "/companies/{company_id}/faktura/{document_id}/innbetalinger",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("registrere en innbetaling på en faktura"),
)
async def register_payment(
    document_id: int,
    payload: RegisterPaymentRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Register that the customer paid an issued invoice, in full or in part.

    Posts a voucher in «Inn- og utbetalinger» debiting 1920 (bank) or 1900
    (cash) and crediting 1500 Kundefordringer with the customer and
    ``settles_document_pk``, with no VAT.

    For foreign-currency invoices, supply ``paid_nok`` (actual NOK received in
    bank) and optionally ``settled_foreign_amount`` (defaults to the remaining
    foreign balance). Realized FX differences are booked VAT-free to 8060
    Valutagevinst (Cr) or 8160 Valutatap (Dr), with exact remaining NOK on 1500
    relieved on final settlement so 1500 zeroes cleanly.

    By default, paying more than ``outstanding`` is refused (422
    ``payment_exceeds_outstanding``). Set ``allow_overpayment=true`` to settle
    1500 up to the open receivable (closing the invoice as ``betalt``) and
    credit the excess to 2900 Forskudd fra kunder with the customer's
    ``party_id``; the excess is returned in ``overpayment_amount``.

    Refusals: 409 ``not_payable`` for drafts, credit notes, credited or
    written-off invoices; 422 ``payment_in_future`` for future dates; 422
    ``payment_exceeds_outstanding`` when overpaying without
    ``allow_overpayment=true`` or on an already-paid invoice; 409
    ``closed_financial_year``; 404 ``invoice_not_found``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    _check_document_id(document_id)
    _check_payment_bounds(payload.amount, payload.paid_nok, payload.settled_foreign_amount)
    document, _ = await faktura_payments.register_payment(
        db,
        company=context.company,
        document_pk=document_id,
        paid_on=payload.paid_on,
        amount=payload.amount,
        paid_nok=payload.paid_nok,
        settled_foreign_amount=payload.settled_foreign_amount,
        allow_overpayment=payload.allow_overpayment,
        payment_method=payload.payment_method,
        created_by_user_id=user.id,
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.betalt",
        resource_type="sales_document",
        resource_id=document.id,
    )
    return await _settled_faktura_response(db, company=context.company, document=document)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/innbetalinger/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("markere en faktura som ubetalt ved å reversere innbetalinger"),
)
async def reverse_all_payments(
    document_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Mark a paid or partially paid invoice unpaid by reversing all standing payments atomically.

    Norwegian bookkeeping law (bokføringsloven § 9) forbids deleting posted
    payment vouchers. This endpoint posts an immutable mirror reversal voucher
    in the original payment period for each standing payment on the invoice
    (debiting 1500 Kundefordringer with ``settles_document_pk`` and crediting
    1920/1900, plus any 8060/8160 FX or 2900 customer advance lines), restoring
    the invoice to ``ubetalt`` in one atomic operation.

    Returns the updated invoice with recomputed ``payment_state``,
    ``outstanding``, ``overdue``, and empty ``payments``. Payments reallocated
    from an earlier invoice during ``endre-dato`` are unwound atomically
    together with their underlying original payment voucher(s) so 1500 and
    1920/1900 remain balanced. To reverse only one instalment on a partially
    paid invoice, call
    ``POST …/faktura/{document_id}/innbetalinger/{voucher_id}/reverser``.

    Refusals: 404 ``invoice_not_found``; 409 ``not_payable`` (draft, credit
    note, or no standing payments); 409 ``period_locked`` or
    ``closed_financial_year``. Requires ``ledger:write`` and scope ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    _check_document_id(document_id)
    document, _ = await faktura_payments.reverse_all_payments(
        db,
        company=context.company,
        document_pk=document_id,
        created_by_user_id=user.id,
    )
    return await _settled_faktura_response(db, company=context.company, document=document)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/innbetalinger/{voucher_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere en innbetaling på en faktura"),
)
async def reverse_payment(
    document_id: int,
    voucher_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Reverse one customer payment on an issued invoice by posting its mirror voucher.

    Posted payment vouchers cannot be edited or deleted (bokføringsloven § 9).
    This endpoint verifies that ``voucher_id`` belongs to a standing payment on
    ``document_id`` in this company, posts an immutable mirror reversal in the
    original payment's period (preserving ``settles_document_pk``), and returns
    the updated invoice with recomputed ``payment_state`` (``ubetalt`` or
    ``delvis_betalt``), ``outstanding``, ``overdue``, and remaining
    ``payments``.

    Use ``POST /api/v1/companies/{company_id}/faktura/{document_id}/innbetalinger/reverser``
    to mark an invoice completely unpaid by reversing all standing payments in
    one atomic call. For a payment reallocated during ``endre-dato``, reversing
    it unwinds both the reallocation voucher and the original bank/cash payment
    voucher(s) atomically.

    Refusals: 404 ``invoice_not_found`` or ``payment_not_found`` (voucher does
    not belong to this invoice or company); 409 ``already_reversed``,
    ``not_payable``, ``period_locked``, or ``closed_financial_year``. Requires
    ``ledger:write`` and scope ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    _check_document_id(document_id)
    _check_voucher_id(voucher_id)
    document, _ = await faktura_payments.reverse_payment(
        db,
        company=context.company,
        document_pk=document_id,
        voucher_pk=voucher_id,
        created_by_user_id=user.id,
    )
    return await _settled_faktura_response(db, company=context.company, document=document)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/refusjon",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("registrere en utbetaling av en kreditnota"),
)
async def register_credit_note_refund(
    document_id: int,
    payload: RegisterCreditNoteRefundRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Book a bank or cash refund paid back to the customer on an issued credit note.

    Posts an immutable voucher in «Inn- og utbetalinger»: Dr 1500
    Kundefordringer (with customer ``party_id`` and
    ``settles_document_pk = credit_note.id``) / Cr 1920 (bank) or 1900 (cash),
    with no VAT. For foreign-currency credit notes, supply ``paid_nok`` (actual
    NOK paid out) and optional ``settled_foreign_amount``; realized FX
    differences are booked VAT-free to 8060 Valutagevinst (Cr) or 8160
    Valutatap (Dr).

    Cumulative refunds are capped at both the credit note total and the net
    cash actually paid by the customer on the credited invoice (a credit note
    on an unpaid invoice cancels the receivable and has 0 kr to refund), and
    reversals via ``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal``
    restore the refundable balance automatically.

    Refusals: 409 ``not_refundable`` for drafts, sales invoices, or credit
    notes whose credited invoice was not paid by the customer; 422
    ``refund_exceeds_credit_note`` when exceeding ``remaining_refundable``; 422
    ``payment_in_future`` for future dates; 409 ``closed_financial_year``; 404
    ``invoice_not_found``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    _check_document_id(document_id)
    _check_payment_bounds(payload.amount, payload.paid_nok, payload.settled_foreign_amount)
    document, _ = await faktura_payments.register_credit_note_refund(
        db,
        company=context.company,
        credit_note_pk=document_id,
        refunded_on=payload.refunded_on,
        amount=payload.amount,
        paid_nok=payload.paid_nok,
        settled_foreign_amount=payload.settled_foreign_amount,
        payment_method=payload.payment_method,
        created_by_user_id=user.id,
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=document
    )
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[document.id]
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    internal_notes = await bilag_context.sales_document_internal_notes(
        db, context.company.id, [document.id]
    )
    return _faktura_response(
        document,
        sending=sent.get(document.id),
        refund_settlement=refund_settlement,
        attachments=attachments,
        internal_note=internal_notes.get(document.id),
    )
