"""Invoice lifecycle routes: issuing, credit notes, date changes, and due-date edits."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Body, Request, status
from sqlalchemy import and_, or_, select

from myntos.api.deps import (
    FAKTURA_INTEGRATION,
    KEY_PREVIEW,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_write,
)
from myntos.api.psd2_gate import parse_int_path_param
from myntos.core.clock import utc_now
from myntos.domain.bilag import context as bilag_context
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.portal_errors import InvalidAutoPurringPlanError
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.models import AgentApproval, AgentApprovalStatus
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.notifications import mva_threshold as mva_threshold_notifications
from myntos.domain.peppol import service as peppol_service
from myntos.domain.webhooks import service as webhook_service

from .helpers import (
    _call_oslo_today,
    _faktura_response,
    _peppol_setup_required,
    _violation_response,
)
from .schemas import (
    ChangeDueDateRequest,
    ChangeInvoiceDatePreviewResponse,
    ChangeInvoiceDateRequest,
    ChangeInvoiceDateResponse,
    CreditNoteRequest,
    FakturaResponse,
    IssueFakturaRequest,
    discount_percent_to_rate,
)

router = APIRouter(tags=["faktura"])

_AGENT_AUTO_PURRING_DUE_DATE_GUARD_MSG = (
    "en API-nøkkel kan ikke endre forfallsdato på en faktura mens automatisk "
    "e-postutsending for purreplan er aktivert eller en purrekjøring pågår; "
    "gjør endringen selv i Myntos"
)


def _is_purreplan_run_path(raw_path: str, *, company_id: int) -> bool:
    """Return True when ``raw_path`` targets ``POST .../utsendelse/purreplan/kjor``."""
    parts = [p for p in raw_path.strip("/").split("/") if p]
    if len(parts) >= 2 and parts[0] == "api" and parts[1] == "v1":
        parts = parts[2:]
    return (
        len(parts) == 5
        and parts[0] == "companies"
        and parse_int_path_param(parts[1]) == company_id
        and parts[2:] == ["utsendelse", "purreplan", "kjor"]
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/utsted",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("utstede en faktura") | FAKTURA_INTEGRATION,
)
async def issue_faktura(
    document_id: int,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: Annotated[IssueFakturaRequest | None, Body()] = None,
) -> FakturaResponse:
    """Issue the draft: number it, post it, freeze its EHF, file its PDF.

    Irreversible. After this the document is history and is corrected only by a
    kreditnota. See :func:`credit_faktura` (or :func:`change_faktura_date` for
    an atomic date change). Optionally pass ``{"issue_date": "YYYY-MM-DD"}``
    (or set ``issue_date`` on the draft beforehand) to specify the invoice date;
    otherwise today's date is stamped. When this Myntos has a Peppol access
    point configured, issuing a business invoice (``buyer_is_business: true``)
    requires the company to be registered for e-invoicing first (422
    ``invoice_not_compliant``, ``field: "peppol_registration"``).
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    setup_required = await _peppol_setup_required(db, context.company)
    document = await faktura_service.issue(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        user_id=user.id,
        today=payload.issue_date if payload is not None else None,
        peppol_setup_required=setup_required,
    )
    # Unpaid, and said so, rather than null like a draft.
    summaries = await faktura_service.credit_summaries(
        db, [document.id], company_id=context.company.id
    )
    settlement = await faktura_payments.settlement_of(
        db, company=context.company, document=document
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.utstedt",
        resource_type="sales_document",
        resource_id=document.id,
    )
    await mva_threshold_notifications.schedule_mva_threshold_push(
        db, request, background, company=context.company
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    internal_notes = await bilag_context.sales_document_internal_notes(
        db, context.company.id, [document.id]
    )
    return _faktura_response(
        document,
        credit_summary=summaries.get(document.id),
        settlement=settlement,
        attachments=attachments,
        internal_note=internal_notes.get(document.id),
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/kreditnota",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("lage en kreditnota"),
)
async def credit_faktura(
    document_id: int,
    payload: CreditNoteRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FakturaResponse:
    """Credit an issued faktura in full or in part with a kreditnota (§ 5-2-7).

    Omit ``lines`` for a 1-click full credit note mirroring the invoice. Pass
    custom ``lines`` (and optional ``document_discount_percent`` or
    ``document_discount_amount``) to issue a partial credit note as long as the
    cumulative gross credited across all credit notes for this invoice never
    exceeds the original invoice's total.

    Issued immediately rather than left as a draft: a correction the seller has
    already agreed to, sitting unissued, leaves the books showing revenue that
    is not owed. Refusals: 409 ``already_credited`` when nothing remains
    creditable; 422 ``credit_exceeds_invoice`` when the requested credit exceeds
    ``remaining_creditable``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    document = await faktura_service.credit_note(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        note=payload.note,
        lines=None if payload.lines is None else [line.to_input() for line in payload.lines],
        document_discount_rate=(
            None
            if payload.document_discount_percent is None
            else discount_percent_to_rate(payload.document_discount_percent, is_document=True)
        ),
        document_discount_amount=payload.document_discount_amount,
        user_id=user.id,
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=document
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.kreditert",
        resource_type="sales_document",
        resource_id=document.id,
    )
    return _faktura_response(document, refund_settlement=refund_settlement)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/endre-dato/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_change_faktura_date(
    document_id: int,
    payload: ChangeInvoiceDateRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ChangeInvoiceDatePreviewResponse:
    """Preview an atomic invoice date change without posting or consuming document numbers.

    Issued Norwegian sales invoices (faktura) cannot be edited in place
    (bokføringsforskriften § 5-2-7). Moving an issued invoice to a new
    ``issue_date`` atomically issues a full credit note (kreditnota) dated today
    (per GBS 1), issues a replacement invoice on ``issue_date`` with shifted
    ``due_date`` (or the supplied ``due_date`` / ``delivery_date``), and
    transfers any standing customer payments via a balanced 1500 reallocation
    voucher without touching 1920/1900 bank reconciliation.

    Call this read-only preview first and show the returned ``warnings``
    (including bokføringsforskriften § 5-1-3 backdating warnings, filed MVA
    period warnings, GBS 1 credit-note period notes, and already-sent notices)
    and ``blocking`` findings to the user before calling ``POST …/endre-dato``.

    Refusals: 404 ``invoice_not_found``; 409 ``invoice_date_change_not_allowed``
    when the document is a draft, credit note, already credited, written off, or
    has posted reminder fees; 422 ``invalid_invoice_date`` when out of range.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    setup_required = await _peppol_setup_required(db, context.company)
    preview = await faktura_service.preview_change_issue_date(
        db,
        company=context.company,
        document_pk=document_id,
        new_issue_date=payload.issue_date,
        new_due_date=payload.due_date,
        new_delivery_date=payload.delivery_date,
        today=_call_oslo_today(),
        peppol_setup_required=setup_required,
    )
    return ChangeInvoiceDatePreviewResponse(
        original_document_number=preview.original_document_number,
        original_issue_date=preview.original_issue_date,
        new_issue_date=preview.new_issue_date,
        new_due_date=preview.new_due_date,
        new_delivery_date=preview.new_delivery_date,
        credit_note_date=preview.credit_note_date,
        credit_note_same_period=preview.credit_note_same_period,
        previous_month_end_lawful_date=preview.previous_month_end_lawful_date,
        next_credit_note_number=preview.next_credit_note_number,
        next_invoice_number=preview.next_invoice_number,
        was_sent_to_customer=preview.was_sent_to_customer,
        sent_channels=list(preview.sent_channels),
        payments_to_transfer_count=preview.payments_to_transfer_count,
        payments_to_transfer_amount=preview.payments_to_transfer_amount,
        payments_to_transfer_nok=preview.payments_to_transfer_nok,
        payment_transfer_date=preview.payment_transfer_date,
        currency_code=preview.currency_code,
        warnings=[_violation_response(v) for v in preview.warnings],
        blocking=[_violation_response(v) for v in preview.blocking],
        can_proceed=preview.can_proceed,
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/endre-dato",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("endre fakturadato på en utstedt faktura"),
)
async def change_faktura_date(
    document_id: int,
    payload: ChangeInvoiceDateRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> ChangeInvoiceDateResponse:
    """Change the invoice date (fakturadato) of an issued sales invoice atomically.

    Irreversible posting. Preserves full Norwegian bookkeeping immutability
    (bokføringsloven / bokføringsforskriften § 5-2-7 & GBS 1) by running up to
    three balanced ledger postings in one transaction:
    1. Issues a full ``kreditnota`` dated today reversing the original invoice.
    2. Issues a replacement ``faktura`` copied from the original with the new
       ``issue_date`` (plus shifted ``due_date`` and optional ``delivery_date``),
       fresh document number, KID, frozen EHF XML, archived PDF, and ``SALG``
       voucher on ``issue_date``.
    3. When the original invoice had standing customer payments, posts a
       balanced 1500 Kundefordringer reallocation voucher transferring the
       settlement onto the replacement invoice without altering bank/cash
       vouchers or bank reconciliation.

    Call ``POST …/faktura/{document_id}/endre-dato/forhandsvis`` first and show
    any warnings (including bokføringsforskriften § 5-1-3 backdating warnings
    and already-sent customer notices) before calling this endpoint.

    Refusals: 404 ``invoice_not_found``; 409 ``invoice_date_change_not_allowed``
    (draft, credit note, already credited, written off, or reminder fees),
    ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_invoice_date`` or ``invoice_not_compliant``. Needs
    ``ledger:write`` (and ``post`` scope for keys).
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    setup_required = await _peppol_setup_required(db, context.company)
    result = await faktura_service.change_issue_date(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        new_issue_date=payload.issue_date,
        new_due_date=payload.due_date,
        new_delivery_date=payload.delivery_date,
        note=payload.note,
        user_id=user.id,
        today=_call_oslo_today(),
        peppol_setup_required=setup_required,
    )

    docs = [result.original, result.credit_note, result.replacement]
    summaries = await faktura_service.credit_summaries(
        db, [d.id for d in docs], company_id=context.company.id
    )
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[d.id for d in docs]
    )
    settled = await faktura_payments.settlements(
        db,
        company=context.company,
        documents=docs,
        credited_amounts={doc_id: s.credited_amount for doc_id, s in summaries.items()},
        credited_nok_amounts={doc_id: s.credited_amount_nok for doc_id, s in summaries.items()},
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=result.credit_note
    )
    orig_attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=result.original.id
    )
    repl_attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=result.replacement.id
    )
    internal_notes = await bilag_context.sales_document_internal_notes(
        db, context.company.id, [d.id for d in docs]
    )

    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.kreditert",
        resource_type="sales_document",
        resource_id=result.credit_note.id,
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.utstedt",
        resource_type="sales_document",
        resource_id=result.replacement.id,
    )

    return ChangeInvoiceDateResponse(
        original=_faktura_response(
            result.original,
            credit_summary=summaries.get(result.original.id),
            sending=sent.get(result.original.id),
            settlement=settled.get(result.original.id),
            attachments=orig_attachments,
            internal_note=internal_notes.get(result.original.id),
        ),
        credit_note=_faktura_response(
            result.credit_note,
            sending=sent.get(result.credit_note.id),
            refund_settlement=refund_settlement,
            internal_note=internal_notes.get(result.credit_note.id),
        ),
        replacement=_faktura_response(
            result.replacement,
            credit_summary=summaries.get(result.replacement.id),
            sending=sent.get(result.replacement.id),
            settlement=settled.get(result.replacement.id),
            attachments=repl_attachments,
            internal_note=internal_notes.get(result.replacement.id),
        ),
        payment_transfer_voucher_id=(
            result.payment_transfer_voucher.id
            if result.payment_transfer_voucher is not None
            else None
        ),
        payment_transfer_voucher_no=(
            result.payment_transfer_voucher.transaction_id
            if result.payment_transfer_voucher is not None
            else None
        ),
        transferred_payment_amount=result.transferred_payment_amount,
        transferred_payment_nok=result.transferred_payment_nok,
        credit_note_date=result.credit_note_date,
        credit_note_same_period=result.credit_note_same_period,
        was_sent_to_customer=result.was_sent_to_customer,
        sent_channels=list(result.sent_channels),
        warnings=[_violation_response(v) for v in result.warnings],
    )


@router.patch(
    "/companies/{company_id}/faktura/{document_id}/forfallsdato",
    openapi_extra=key_write("endre forfallsdato på en ubetalt faktura"),
)
async def change_faktura_due_date(
    document_id: int,
    payload: ChangeDueDateRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FakturaResponse:
    """Update the payment due date (forfallsdato) on an unpaid or partially paid issued invoice.

    Undoable metadata update: adjusts only ``due_date`` (and thereby overdue
    status, reminder eligibility, and cash-flow forecast dates) without issuing
    a credit note or modifying any posted ledger voucher, frozen EHF XML, or
    archived original bilag PDF.

    Refusals: 404 ``invoice_not_found``; 409 ``invoice_date_change_not_allowed``
    (draft, credit note, paid, credited, or written-off invoice); 422
    ``invalid_invoice_date`` (before ``issue_date``, unchanged, or invalid year);
    422 ``invalid_auto_purring_plan`` when an API key attempts to alter due dates
    while automatic purring email delivery is enabled or a reminder run approval
    is pending/running.
    Requires ``ledger:write`` (and ``write`` scope for keys).
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    if context.agent_key is not None:
        # Canonical lock order: Company (FOR NO KEY UPDATE) -> AutoPurringPlan ->
        # SalesDocument (locked inside faktura_service.change_due_date). Using
        # key_share=True avoids deadlocking with PostgreSQL FOR KEY SHARE locks
        # from concurrent INSERTs into child tables referencing company.id, while
        # still serialising with AutoPurringPlan writers and sweepers.
        locked_company_id = await db.scalar(
            select(Company.id)
            .where(Company.id == context.company.id, Company.closed_at.is_(None))
            .with_for_update(key_share=True)
        )
        if locked_company_id is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        auto_purring_plan = await db.scalar(
            select(AutoPurringPlan)
            .where(AutoPurringPlan.company_id == context.company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if auto_purring_plan is not None and auto_purring_plan.auto_email_via_eea:
            raise InvalidAutoPurringPlanError(_AGENT_AUTO_PURRING_DUE_DATE_GUARD_MSG)
        active_paths = await db.scalars(
            select(AgentApproval.path).where(
                AgentApproval.company_id == context.company.id,
                or_(
                    AgentApproval.status == AgentApprovalStatus.RUNNING,
                    and_(
                        AgentApproval.status == AgentApprovalStatus.PENDING,
                        AgentApproval.expires_at > utc_now(),
                    ),
                ),
            )
        )
        if any(
            _is_purreplan_run_path(raw_path, company_id=context.company.id)
            for raw_path in active_paths
        ):
            raise InvalidAutoPurringPlanError(_AGENT_AUTO_PURRING_DUE_DATE_GUARD_MSG)
    document = await faktura_service.change_due_date(
        db,
        company=context.company,
        document_pk=document_id,
        new_due_date=payload.due_date,
    )
    summaries = await faktura_service.credit_summaries(
        db, [document.id], company_id=context.company.id
    )
    summary = summaries.get(document.id)
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[document.id]
    )
    settled = await faktura_payments.settlements(
        db,
        company=context.company,
        documents=[document],
        credited_amounts={document.id: summary.credited_amount} if summary is not None else None,
        credited_nok_amounts=(
            {document.id: summary.credited_amount_nok} if summary is not None else None
        ),
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    internal_notes = await bilag_context.sales_document_internal_notes(
        db, context.company.id, [document.id]
    )
    return _faktura_response(
        document,
        credit_summary=summary,
        sending=sent.get(document.id),
        settlement=settled.get(document.id),
        attachments=attachments,
        internal_note=internal_notes.get(document.id),
    )
