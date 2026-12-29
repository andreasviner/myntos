"""Invoice reminders (purring, inkassovarsel), statutory default interest, and
bad-debt write-offs (tap på fordring).

Dedicated router mounted beside :mod:`myntos.api.v1.faktura` under
``/companies/{company_id}/faktura/{document_id}/...`` so every sales-invoice
sub-resource shares one consistent URL hierarchy.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
)
from myntos.api.files import file_response
from myntos.core.error_messages_en import localize_list, localize_text
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura.models import ReminderKind
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["faktura"])

_MAX_PG_INT32 = 2_147_483_647
PgIdPath = Annotated[int, Path(ge=1, le=_MAX_PG_INT32)]


# --- Response and request models --------------------------------------------------------


class ReminderResponse(BaseModel):
    id: int
    sales_document_id: int
    kind: ReminderKind
    sequence_no: int
    sent_date: date
    new_due_date: date
    principal_amount: Decimal
    fee_amount: Decimal
    interest_amount: Decimal
    interest_rate: Decimal
    total_amount: Decimal
    voucher_id: int | None
    voucher_no: str | None
    voucher_reversed: bool
    pdf_sha256: str
    created_at: datetime


class ReminderEligibilityResponse(BaseModel):
    can_remind: bool
    reason_not_eligible: str | None
    payment_state: PaymentState
    invoice_total: Decimal
    paid: Decimal
    reminder_charges: Decimal
    written_off: Decimal
    remaining_principal: Decimal
    outstanding: Decimal
    due_date: date | None
    as_of_date: date
    days_overdue: int
    inkassosats: Decimal
    inkassosats_is_provisional: bool = False
    max_legal_fee: Decimal
    fee_allowed: bool
    fee_reason: str | None
    inkassovarsel_allowed: bool
    inkassovarsel_reason: str | None
    statutory_interest_rate: Decimal
    interest_days: int
    suggested_interest: Decimal
    fee_bearing_notices_sent: int
    can_write_off: bool
    write_off_voucher_id: int | None
    write_off_voucher_no: str | None
    write_off_date: date | None


class ReminderOverviewResponse(BaseModel):
    document_id: int
    document_number: str | None
    buyer_name: str
    eligibility: ReminderEligibilityResponse
    reminders: list[ReminderResponse]


class ReminderPreviewRequest(BaseModel):
    kind: ReminderKind
    sent_date: date | None = None
    new_due_date: date | None = None
    fee_amount: Decimal | None = None
    include_interest: bool = False
    interest_rate_override: Decimal | None = None


class ReminderPreviewResponse(BaseModel):
    kind: ReminderKind
    sequence_no: int
    sent_date: date
    new_due_date: date
    days_overdue: int
    invoice_total: Decimal
    previously_paid: Decimal
    prior_charges: Decimal
    principal_amount: Decimal
    max_legal_fee: Decimal
    fee_amount: Decimal
    interest_days: int
    interest_rate: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    will_post_voucher: bool
    statutory_notice: str | None
    warnings: list[str]
    allowed: bool
    blocking_reason: str | None
    inkassosats_is_provisional: bool = False


class CreateReminderRequest(BaseModel):
    kind: ReminderKind
    sent_date: date | None = None
    new_due_date: date | None = None
    fee_amount: Decimal | None = None
    include_interest: bool = False
    interest_rate_override: Decimal | None = None
    note: str | None = Field(default=None, max_length=500)


class WriteOffRequest(BaseModel):
    written_off_on: date | None = None
    reclaim_vat: bool = True
    reason: str | None = Field(default=None, max_length=1000)


class WriteOffVatLineResponse(BaseModel):
    input_tax_code: str
    rate: Decimal
    net_amount: Decimal
    vat_amount: Decimal


class WriteOffResponse(BaseModel):
    document_id: int
    document_number: str | None
    voucher_id: int
    voucher_no: str
    written_off_on: date
    gross_written_off: Decimal
    net_loss: Decimal
    vat_reclaimed: Decimal
    vat_lines: list[WriteOffVatLineResponse]
    payment_state: PaymentState


def _reminder_response(record: reminder_service.ReminderRecord) -> ReminderResponse:
    rem = record.reminder
    return ReminderResponse(
        id=rem.id,
        sales_document_id=rem.sales_document_id,
        kind=rem.kind,
        sequence_no=rem.sequence_no,
        sent_date=rem.sent_date,
        new_due_date=rem.new_due_date,
        principal_amount=rem.principal_amount,
        fee_amount=rem.fee_amount,
        interest_amount=rem.interest_amount,
        interest_rate=rem.interest_rate,
        total_amount=rem.total_amount,
        voucher_id=rem.transaction_pk,
        voucher_no=record.voucher_no,
        voucher_reversed=record.voucher_reversed,
        pdf_sha256=rem.pdf_sha256,
        created_at=rem.created_at,
    )


def _eligibility_response(
    info: reminder_service.ReminderEligibility,
) -> ReminderEligibilityResponse:
    return ReminderEligibilityResponse(
        can_remind=info.can_remind,
        reason_not_eligible=(
            localize_text(info.reason_not_eligible) if info.reason_not_eligible else None
        ),
        payment_state=info.payment_state,
        invoice_total=info.invoice_total,
        paid=info.paid,
        reminder_charges=info.reminder_charges,
        written_off=info.written_off,
        remaining_principal=info.remaining_principal,
        outstanding=info.outstanding,
        due_date=info.due_date,
        as_of_date=info.as_of_date,
        days_overdue=info.days_overdue,
        inkassosats=info.inkassosats,
        inkassosats_is_provisional=info.inkassosats_is_provisional,
        max_legal_fee=info.max_legal_fee,
        fee_allowed=info.fee_allowed,
        fee_reason=localize_text(info.fee_reason) if info.fee_reason else None,
        inkassovarsel_allowed=info.inkassovarsel_allowed,
        inkassovarsel_reason=(
            localize_text(info.inkassovarsel_reason) if info.inkassovarsel_reason else None
        ),
        statutory_interest_rate=info.statutory_interest_rate,
        interest_days=info.interest_days,
        suggested_interest=info.suggested_interest,
        fee_bearing_notices_sent=info.fee_bearing_notices_sent,
        can_write_off=info.can_write_off,
        write_off_voucher_id=info.write_off_voucher_id,
        write_off_voucher_no=info.write_off_voucher_no,
        write_off_date=info.write_off_date,
    )


def _preview_response(preview: reminder_service.ReminderPreview) -> ReminderPreviewResponse:
    return ReminderPreviewResponse(
        kind=preview.kind,
        sequence_no=preview.sequence_no,
        sent_date=preview.sent_date,
        new_due_date=preview.new_due_date,
        days_overdue=preview.days_overdue,
        invoice_total=preview.invoice_total,
        previously_paid=preview.previously_paid,
        prior_charges=preview.prior_charges,
        principal_amount=preview.principal_amount,
        max_legal_fee=preview.max_legal_fee,
        fee_amount=preview.fee_amount,
        interest_days=preview.interest_days,
        interest_rate=preview.interest_rate,
        interest_amount=preview.interest_amount,
        total_amount=preview.total_amount,
        will_post_voucher=preview.will_post_voucher,
        statutory_notice=(
            localize_text(preview.statutory_notice) if preview.statutory_notice else None
        ),
        warnings=localize_list(preview.warnings),
        allowed=preview.allowed,
        blocking_reason=(
            localize_text(preview.blocking_reason) if preview.blocking_reason else None
        ),
        inkassosats_is_provisional=preview.inkassosats_is_provisional,
    )


# --- Routes -----------------------------------------------------------------------------


@router.get(
    "/companies/{company_id}/faktura/{document_id}/purringer",
    openapi_extra=KEY_READ,
)
async def list_invoice_reminders(
    context: CurrentCompany,
    db: DbSession,
    document_id: PgIdPath,
    dato: Annotated[date | None, Query()] = None,
) -> ReminderOverviewResponse:
    """List sent reminders and statutory reminder/write-off eligibility for one sales invoice.

    Returns every payment reminder (``betalingspaminnelse``), formal fee-bearing
    reminder (``purring``), and debt-collection warning (``inkassovarsel``) issued on
    the invoice, together with live Norwegian statutory eligibility computed as of
    ``dato`` (default: today in Norway): days overdue, current ``inkassosats``,
    maximum legal reminder fee (``purregebyr``, capped at 1/20 of ``inkassosats``
    from 14 days after the original due date under inkassoforskriften § 1-2, max two
    fee-bearing notices under § 1-3), whether an ``inkassovarsel`` is permitted
    (inkassoloven § 9), suggested statutory default interest (``forsinkelsesrente``,
    forsinkelsesrenteloven § 3, calculated daily on unpaid invoice principal without
    compounding), and whether the invoice can be written off as bad debt
    (``tap på fordring``).

    Returns 404 when the invoice does not belong to this company.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    document, records, eligibility = await reminder_service.list_reminders_and_eligibility(
        db, company=context.company, document_pk=document_id, today=dato
    )
    return ReminderOverviewResponse(
        document_id=document.id,
        document_number=document.document_number,
        buyer_name=document.buyer_name,
        eligibility=_eligibility_response(eligibility),
        reminders=[_reminder_response(record) for record in records],
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/purringer/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_invoice_reminder(
    context: CurrentCompany,
    db: DbSession,
    document_id: PgIdPath,
    payload: ReminderPreviewRequest,
) -> ReminderPreviewResponse:
    """Preview a payment reminder, purring, or inkassovarsel without storing or posting anything.

    Safe to call repeatedly while choosing reminder type (``kind``:
    ``betalingspaminnelse``, ``purring``, or ``inkassovarsel``), ``sent_date``,
    ``new_due_date``, ``fee_amount``, and ``include_interest``. Returns exact decimal
    figures, maximum legal fee under inkassoforskriften §§ 1-2 and 1-3, calculated
    statutory interest (``forsinkelsesrente``), the mandatory Norwegian collection
    notice when ``kind`` is ``inkassovarsel`` (inkassoloven § 9), statutory warnings,
    and whether the notice is allowed (``allowed`` / ``blocking_reason``).

    Refuses with 409 if the document is a draft, credit note, paid, credited,
    written off, or not yet overdue, and 422 if ``sent_date`` is in the future or
    earlier than a previous reminder.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    preview = await reminder_service.preview_reminder(
        db,
        company=context.company,
        document_pk=document_id,
        kind=payload.kind,
        sent_date=payload.sent_date,
        new_due_date=payload.new_due_date,
        fee_amount=payload.fee_amount,
        include_interest=payload.include_interest,
        interest_rate_override=payload.interest_rate_override,
    )
    return _preview_response(preview)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/purringer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("opprette en purring eller inkassovarsel"),
)
async def create_invoice_reminder(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    document_id: PgIdPath,
    payload: CreateReminderRequest,
) -> ReminderResponse:
    """Issue a payment reminder (``betalingspaminnelse``), ``purring``, or ``inkassovarsel``.

    Enforces Norwegian statutory rules strictly before persisting:
    - Only overdue, unpaid or partially paid issued sales invoices are eligible (409 otherwise).
    - ``betalingspaminnelse``: allowed any time after due date, fee must be ``0.00`` (422 if > 0).
    - ``purring``: minimum 14-day payment deadline (``new_due_date``); fee allowed only when sent
      >= 14 days after original due date and >= 14 days after any prior fee-bearing notice,
      capped at 1/20 of the effective ``inkassosats`` (35 kr in 2020-2025, 38 kr from 2026) and
      at most two fee-bearing notices per invoice.
    - ``inkassovarsel`` (inkassoloven § 9): allowed >= 14 days after original due date, mandatory
      >= 14-day payment deadline, and includes the statutory warning wording in the PDF.

    Always generates and archives an immutable Norwegian PDF in append-only storage
    (bokføringsloven § 13). When ``fee_amount > 0`` or ``interest_amount > 0``, also posts
    an immutable balanced VAT-exempt ledger voucher in journal ``SALG`` debiting ``1500``
    (with customer party and invoice link so future payments include the charges) and
    crediting ``3900`` (fee) / ``8050`` (interest), attaching the PDF as primary bilag.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    record = await reminder_service.create_reminder(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        kind=payload.kind,
        sent_date=payload.sent_date,
        new_due_date=payload.new_due_date,
        fee_amount=payload.fee_amount,
        include_interest=payload.include_interest,
        interest_rate_override=payload.interest_rate_override,
        note=payload.note,
        created_by_user_id=user.id,
    )
    await db.commit()
    return _reminder_response(record)


@router.get(
    "/companies/{company_id}/faktura/{document_id}/purringer/{reminder_id}/pdf",
    openapi_extra=KEY_READ,
)
async def download_reminder_pdf(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    document_id: PgIdPath,
    reminder_id: PgIdPath,
) -> Response:
    """Download the archived printable Norwegian PDF for an issued reminder or inkassovarsel.

    Serves the exact PDF bytes stored in append-only document storage when the reminder
    was issued (matching ``pdf_sha256``), scoped to both the company and the parent invoice.
    Returns 404 if either the invoice or reminder does not belong to this company.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    content, filename = await reminder_service.get_reminder_pdf(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        reminder_id=reminder_id,
    )
    return file_response(
        content,
        media_type="application/pdf",
        filename=filename,
        disposition="attachment",
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/tapsfor",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("tapsføre en ubetalt faktura"),
)
async def write_off_unpaid_invoice(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    document_id: PgIdPath,
    payload: WriteOffRequest,
) -> WriteOffResponse:
    """Write off the remaining open balance of an unpaid invoice as bad debt (``tap på fordring``).

    Posts an immutable balanced ledger voucher in journal ``SALG`` (``voucher_type =
    tap_pa_fordring``):
    - Credits ``1500 Kundefordringer`` for the full open receivable (linked to customer
      party and ``sales_document_id``), moving the invoice's ``payment_state`` to
      ``tapsfort`` and removing it from open customer receivables.
    - Debits ``7830 Tap på fordringer`` for the net loss (including any VAT-exempt
      reminder fees or default interest).
    - When ``reclaim_vat`` is ``true`` (default) and the company is VAT-registered on
      ``written_off_on``, reclaims output VAT proportionately on ``2710 Inngående mva``
      and marks the standard-rated ``7830`` basis line(s) with ``vat_specification =
      tapPåKrav`` (codes ``1``/``11``/``12``/``13``, merverdiavgiftsloven § 4-7) so the
      MVA-melding reports the deduction automatically without double-booking under
      ``/mva-justeringer/``.

    If the customer later pays, reverse the posted write-off voucher via
    ``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal`` to reopen the
    invoice and cancel the VAT deduction. Refuses drafts, credit notes, paid, credited,
    or already written-off invoices with 409.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await reminder_service.write_off_invoice(
        db,
        company=context.company,
        document_pk=document_id,
        written_off_on=payload.written_off_on,
        reclaim_vat=payload.reclaim_vat,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    await db.commit()
    return WriteOffResponse(
        document_id=result.document.id,
        document_number=result.document.document_number,
        voucher_id=result.voucher_id,
        voucher_no=result.voucher_no,
        written_off_on=result.written_off_on,
        gross_written_off=result.gross_written_off,
        net_loss=result.net_loss,
        vat_reclaimed=result.vat_reclaimed,
        vat_lines=[
            WriteOffVatLineResponse(
                input_tax_code=line.input_tax_code,
                rate=line.rate,
                net_amount=line.net_amount,
                vat_amount=line.vat_amount,
            )
            for line in result.vat_lines
        ],
        payment_state=result.payment_state,
    )
