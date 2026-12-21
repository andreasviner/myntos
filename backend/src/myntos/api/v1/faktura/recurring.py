"""Recurring invoice template (faste fakturaer / abonnement) routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from sqlalchemy import select

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCaller,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.psd2_gate import parse_int_path_param
from myntos.core.clock import utc_now
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import InvalidRecurringInvoiceError
from myntos.domain.faktura.models import (
    RecurringAutomationMode,
    RecurringRunTrigger,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.models import AgentApproval, AgentApprovalStatus
from myntos.domain.peppol import service as peppol_service
from myntos.domain.webhooks import service as webhook_service

from .helpers import (
    _faktura_response,
    _peppol_setup_required,
    _recurring_preview_response,
    _recurring_response,
    _recurring_run_response,
)
from .recurring_schemas import (
    CreateRecurringInvoiceRequest,
    ExecuteRecurringResponse,
    GenerateRecurringResponse,
    RecurringAutomationRequest,
    RecurringInvoiceResponse,
    RecurringPreviewRequest,
    RecurringPreviewResponse,
    RecurringRunResponse,
    UpdateRecurringInvoiceRequest,
)

router = APIRouter(tags=["faktura"])

_AGENT_AUTO_SEND_GUARD_MSG = (
    "en API-nøkkel kan ikke aktivere eller endre en fast faktura med automatisk utsending "
    "uten godkjenning; bruk PUT …/faste-fakturaer/{recurring_id}/automatisering i stedet"
)
_AGENT_PENDING_SEND_GUARD_MSG = (
    "en API-nøkkel kan ikke endre den faste fakturaen mens en godkjenning for automatisk "
    "utsending eller kjøring venter på /godkjenning/"
)


async def _pending_send_approval_template_ids(db: DbSession, *, company_id: int) -> frozenset[int]:
    """Return recurring template IDs that currently have a pending ``key_send`` approval.

    Parses the path segment via :func:`parse_int_path_param` so non-canonical integer
    segments (``042``, ``+42``) cannot bypass TOCTOU checks.
    """
    prefix = f"/api/v1/companies/{company_id}/faste-fakturaer/"
    paths = await db.scalars(
        select(AgentApproval.path).where(
            AgentApproval.company_id == company_id,
            AgentApproval.status == AgentApprovalStatus.PENDING,
            AgentApproval.expires_at > utc_now(),
            AgentApproval.path.startswith(prefix),
        )
    )
    pending_ids: set[int] = set()
    for raw_path in paths:
        tail = raw_path.removeprefix(prefix).strip("/")
        parts = tail.split("/")
        if len(parts) == 2 and parts[1] in {"automatisering", "kjor"}:
            tid = parse_int_path_param(parts[0])
            if tid is not None:
                pending_ids.add(tid)
    return frozenset(pending_ids)


async def _guard_agent_recurring_mutation(
    db: DbSession,
    *,
    context: CurrentCompany,
    caller: CurrentCaller,
    recurring_id: int,
    pausing_only: bool = False,
    enabling_auto_send: bool = False,
) -> None:
    """Block agent keys from altering, deleting, or advancing approved auto_send schedules."""
    if caller.key is None:
        return
    # Lock the template row so a concurrent PUT .../automatisering approval
    # replay cannot race with this mutation and switch automation_mode mid-flight.
    existing = await recurring_service.get_recurring(
        db, company=context.company, recurring_id=recurring_id, for_update=True
    )
    mutating_auto_send = (
        existing.automation_mode == RecurringAutomationMode.AUTO_SEND.value and not pausing_only
    )
    if enabling_auto_send or mutating_auto_send:
        raise InvalidRecurringInvoiceError(_AGENT_AUTO_SEND_GUARD_MSG)
    if not pausing_only:
        pending_ids = await _pending_send_approval_template_ids(db, company_id=context.company.id)
        if recurring_id in pending_ids:
            raise InvalidRecurringInvoiceError(_AGENT_PENDING_SEND_GUARD_MSG)


def _preview_spec_from_request(
    payload: RecurringPreviewRequest,
) -> recurring_service.RecurringPreviewSpec:
    return recurring_service.RecurringPreviewSpec(
        party_id=payload.party_id,
        title=payload.title,
        interval=payload.interval,
        next_issue_date=payload.next_issue_date,
        lines=tuple(line.to_input() for line in payload.lines),
        end_date=payload.end_date,
        payment_terms_days=payload.payment_terms_days,
        language=payload.language,
        pdf_style=payload.pdf_style,
        currency_code=payload.currency_code,
        bank_account_id=payload.bank_account_id,
        payment_reference_auto=payload.payment_reference_auto,
        buyer_is_business=payload.buyer_is_business,
        reverse_charge=payload.reverse_charge,
        delivery_place=payload.delivery_place,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        project_reference=payload.project_reference,
        note=payload.note,
        document_discount_rate=payload.document_discount_percent / 100,
        document_discount_amount=payload.document_discount_amount,
        automation_mode=payload.automation_mode.value,
        delivery_channel=payload.delivery_channel.value,
        recipient_email=payload.recipient_email,
        bcc_email=payload.bcc_email,
        email_subject=payload.email_subject,
        email_message=payload.email_message,
        include_share_link=payload.include_share_link,
    )


@router.get("/companies/{company_id}/faste-fakturaer", openapi_extra=KEY_READ)
async def list_faste_fakturaer(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> list[RecurringInvoiceResponse]:
    """List the company's recurring invoice templates (faste fakturaer / abonnement).

    Active templates sort first by ``next_issue_date`` so upcoming billing runs
    appear at the top. Each row includes its customization settings (PDF style,
    currency, bank account, KID, discounts), automation mode (``manuell``,
    ``auto_utkast``, or ``auto_send``), delivery channel, and last execution
    status.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    templates = await recurring_service.list_recurring(
        db, company=context.company, active_only=active_only
    )
    return [_recurring_response(item) for item in templates]


@router.post(
    "/companies/{company_id}/faste-fakturaer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette en fast faktura"),
)
async def create_fast_faktura(
    payload: CreateRecurringInvoiceRequest,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> RecurringInvoiceResponse:
    """Create a recurring invoice template for a registered customer.

    Supports all custom-invoice options (``pdf_style``, ``currency_code``,
    ``bank_account_id``, ``payment_reference_auto``, ``buyer_is_business``,
    ``reverse_charge``, ``project_reference``, document discounts, and dynamic
    period placeholders such as ``{periode}``, ``{måned}``, ``{år}``, and
    ``{kvartal}``) plus optional scheduled automation (``automation_mode``).

    For AI agent keys, ``automation_mode="auto_send"`` is refused on this route
    so nothing can leave Myntos without explicit human approval: create the
    template as ``manuell`` or ``auto_utkast`` first, then call
    ``PUT …/faste-fakturaer/{recurring_id}/automatisering`` (``key_send``).

    Requires company recurring invoice prerequisites to be completed first
    (check ``GET …/faste-fakturaer/oppsett`` and complete them via
    ``PUT …/faste-fakturaer/oppsett`` or ``Faktura -> Innstillinger``).

    Refusals: 404 ``party_not_found`` when ``party_id`` is not in this company;
    422 ``invalid_recurring_setup`` when recurring invoice setup is not yet
    completed, or ``not_a_customer``, ``invalid_recurring_invoice``,
    ``invalid_line``, ``invalid_discount``, ``invalid_language``,
    ``invalid_pdf_style``, or ``unsupported_currency``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if caller.key is not None and payload.automation_mode is RecurringAutomationMode.AUTO_SEND:
        raise InvalidRecurringInvoiceError(_AGENT_AUTO_SEND_GUARD_MSG)

    template = await recurring_service.create_recurring(
        db,
        company=context.company,
        party_id=payload.party_id,
        title=payload.title,
        interval=payload.interval,
        next_issue_date=payload.next_issue_date,
        end_date=payload.end_date,
        payment_terms_days=payload.payment_terms_days,
        language=payload.language,
        pdf_style=payload.pdf_style,
        currency_code=payload.currency_code,
        bank_account_id=payload.bank_account_id,
        payment_reference_auto=payload.payment_reference_auto,
        buyer_is_business=payload.buyer_is_business,
        reverse_charge=payload.reverse_charge,
        delivery_place=payload.delivery_place,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        project_reference=payload.project_reference,
        note=payload.note,
        document_discount_rate=payload.document_discount_percent / 100,
        document_discount_amount=payload.document_discount_amount,
        lines=[line.to_input() for line in payload.lines],
        automation_mode=payload.automation_mode,
        delivery_channel=payload.delivery_channel,
        recipient_email=payload.recipient_email,
        bcc_email=payload.bcc_email,
        email_subject=payload.email_subject,
        email_message=payload.email_message,
        include_share_link=payload.include_share_link,
        active=payload.active,
        created_by_user_id=user.id,
    )
    return _recurring_response(template)


@router.post(
    "/companies/{company_id}/faste-fakturaer/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_fast_faktura_payload(
    payload: RecurringPreviewRequest,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> RecurringPreviewResponse:
    """Preview an unsaved recurring invoice template without storing anything.

    Expands dynamic placeholders (``{periode}``, ``{måned}``, ``{år}``,
    ``{kvartal}``, ``{forfall}``) for ``next_issue_date``, calculates exact
    totals, runs Norwegian § 5-1 compliance checks, checks Peppol SMP reception
    and EEA email readiness, renders the exact email subject and body preview,
    and lists the next four scheduled invoice dates. Consumes no invoice number.

    Refusals: 404 ``party_not_found`` when ``party_id`` is not in this company;
    422 on invalid customer, lines, discount, language, currency, or email.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    preview = await recurring_service.preview_recurring(
        db,
        company=context.company,
        spec=_preview_spec_from_request(payload),
        storage=storage,
    )
    return _recurring_preview_response(preview)


@router.post(
    "/companies/{company_id}/faste-fakturaer/forhandsvis-pdf",
    openapi_extra=KEY_PREVIEW,
)
async def preview_fast_faktura_payload_pdf(
    payload: RecurringPreviewRequest,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    inline: Annotated[bool, Query()] = True,
) -> Response:
    """Render a live A4 preview PDF for an unsaved recurring invoice template.

    Uses the company's real seller details, uploaded logo and logo layout,
    chosen ``pdf_style``, chosen bank account, KID preview, and expanded period
    placeholders so the user sees the exact invoice PDF the customer will
    receive. Stores nothing and takes no number from the invoice series.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await recurring_service.render_preview_pdf(
        db,
        storage,
        company=context.company,
        spec=_preview_spec_from_request(payload),
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        disposition="inline" if inline else "attachment",
        fallback="fast-faktura-forhandsvisning.pdf",
    )


@router.post(
    "/companies/{company_id}/faste-fakturaer/generer-forfalte",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast for forfalte faste fakturaer"),
)
async def generate_due_faste_fakturaer(
    context: CurrentCompany,
    caller: CurrentCaller,
    db: DbSession,
) -> list[GenerateRecurringResponse]:
    """Create draft invoices for every active recurring template due on or before today.

    Registered before ``/faste-fakturaer/{recurring_id}`` so the literal segment
    never collides with the integer id parameter. Each generated document is an
    ordinary editable ``utkast`` (never auto-issued or transmitted over Peppol),
    and each template's ``next_issue_date`` advances by one interval (auto-pausing
    when the new date passes ``end_date``).

    Returns an empty list when no active templates are due today. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    excluded_ids = (
        await _pending_send_approval_template_ids(db, company_id=context.company.id)
        if caller.key is not None
        else frozenset()
    )
    generated = await recurring_service.generate_due_drafts(
        db,
        company=context.company,
        exclude_auto_send=caller.key is not None,
        excluded_template_ids=excluded_ids,
    )
    setup_required = await _peppol_setup_required(db, context.company)
    return [
        GenerateRecurringResponse(
            draft=_faktura_response(
                draft,
                peppol_setup_required=setup_required,
                seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                    draft, context.company
                ),
                seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                    draft, context.company
                ),
            ),
            template=_recurring_response(template),
        )
        for draft, template in generated
    ]


@router.get(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/forhandsvis",
    openapi_extra=KEY_READ,
)
async def preview_fast_faktura(
    recurring_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> RecurringPreviewResponse:
    """Preview what the next scheduled run of a saved recurring template will produce.

    Returns expanded lines, totals, § 5-1 compliance findings, live Peppol SMP
    and EEA email delivery prediction, exact email text preview, and the next
    four upcoming invoice dates without creating any draft or invoice.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    template = await recurring_service.get_recurring(
        db, company=context.company, recurring_id=recurring_id
    )
    preview = await recurring_service.preview_recurring(
        db,
        company=context.company,
        spec=recurring_service.RecurringPreviewSpec.from_template(template),
        storage=storage,
    )
    return _recurring_preview_response(preview)


@router.get(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/forhandsvis-pdf",
    openapi_extra=KEY_READ,
)
async def preview_fast_faktura_pdf(
    recurring_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    inline: Annotated[bool, Query()] = False,
) -> Response:
    """Download or view an A4 preview PDF for a saved recurring invoice template.

    Renders the exact PDF layout, logo, style, KID preview, and expanded
    placeholders for ``next_issue_date`` without saving a draft or consuming an
    invoice number. Pass ``?inline=1`` for inline browser framing.

    Refusals: 404 ``recurring_invoice_not_found``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    template = await recurring_service.get_recurring(
        db, company=context.company, recurring_id=recurring_id
    )
    pdf_bytes, filename = await recurring_service.render_preview_pdf(
        db,
        storage,
        company=context.company,
        spec=recurring_service.RecurringPreviewSpec.from_template(template),
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        disposition="inline" if inline else "attachment",
        fallback="fast-faktura-forhandsvisning.pdf",
    )


@router.get(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/historikk",
    openapi_extra=KEY_READ,
)
async def list_fast_faktura_historikk(
    recurring_id: int,
    context: CurrentCompany,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RecurringRunResponse]:
    """List manual and automated execution history for one recurring invoice template.

    Newest runs appear first, including created/issued invoice ids, delivery
    channel summary (EHF / EEA email / draft), and any failure reason.

    Refusals: 404 ``recurring_invoice_not_found``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    runs = await recurring_service.list_runs(
        db, company=context.company, recurring_id=recurring_id, limit=limit
    )
    return [_recurring_run_response(item) for item in runs]


@router.patch(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}",
    openapi_extra=key_write("endre en fast faktura"),
)
async def update_fast_faktura(
    recurring_id: int,
    payload: UpdateRecurringInvoiceRequest,
    context: CurrentCompany,
    caller: CurrentCaller,
    db: DbSession,
) -> RecurringInvoiceResponse:
    """Update fields on an existing recurring invoice template, or pause/resume it.

    Only fields present in the request body are updated. Previously generated
    drafts and issued invoices are unaffected. For AI agent keys, enabling
    ``automation_mode="auto_send"`` or editing an active ``auto_send`` template
    is refused here (use ``PUT …/automatisering`` for human-approved send rules).

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company; 422 on invalid dates, lines, discount, language, currency, or
    delivery settings. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    if caller.key is not None:
        pausing_only = fields == {"active"} and payload.active is False
        enabling_auto_send = (
            "automation_mode" in fields
            and payload.automation_mode is RecurringAutomationMode.AUTO_SEND
        )
        await _guard_agent_recurring_mutation(
            db,
            context=context,
            caller=caller,
            recurring_id=recurring_id,
            pausing_only=pausing_only,
            enabling_auto_send=enabling_auto_send,
        )

    template = await recurring_service.update_recurring(
        db,
        company=context.company,
        recurring_id=recurring_id,
        party_id=payload.party_id
        if "party_id" in fields and payload.party_id is not None
        else recurring_service.UNSET,
        title=payload.title
        if "title" in fields and payload.title is not None
        else recurring_service.UNSET,
        interval=payload.interval
        if "interval" in fields and payload.interval is not None
        else recurring_service.UNSET,
        next_issue_date=payload.next_issue_date
        if "next_issue_date" in fields and payload.next_issue_date is not None
        else recurring_service.UNSET,
        end_date=payload.end_date if "end_date" in fields else recurring_service.UNSET,
        payment_terms_days=payload.payment_terms_days
        if "payment_terms_days" in fields and payload.payment_terms_days is not None
        else recurring_service.UNSET,
        language=payload.language
        if "language" in fields and payload.language is not None
        else recurring_service.UNSET,
        pdf_style=payload.pdf_style if "pdf_style" in fields else recurring_service.UNSET,
        currency_code=payload.currency_code
        if "currency_code" in fields and payload.currency_code is not None
        else recurring_service.UNSET,
        bank_account_id=(
            payload.bank_account_id if "bank_account_id" in fields else recurring_service.UNSET
        ),
        payment_reference_auto=(
            payload.payment_reference_auto
            if "payment_reference_auto" in fields
            else recurring_service.UNSET
        ),
        buyer_is_business=(
            payload.buyer_is_business
            if "buyer_is_business" in fields and payload.buyer_is_business is not None
            else recurring_service.UNSET
        ),
        reverse_charge=(
            payload.reverse_charge
            if "reverse_charge" in fields and payload.reverse_charge is not None
            else recurring_service.UNSET
        ),
        delivery_place=payload.delivery_place
        if "delivery_place" in fields
        else recurring_service.UNSET,
        buyer_reference=payload.buyer_reference
        if "buyer_reference" in fields
        else recurring_service.UNSET,
        order_reference=payload.order_reference
        if "order_reference" in fields
        else recurring_service.UNSET,
        project_reference=payload.project_reference
        if "project_reference" in fields
        else recurring_service.UNSET,
        note=payload.note if "note" in fields else recurring_service.UNSET,
        document_discount_rate=(
            payload.document_discount_percent / 100
            if "document_discount_percent" in fields
            and payload.document_discount_percent is not None
            else recurring_service.UNSET
        ),
        document_discount_amount=(
            payload.document_discount_amount
            if "document_discount_amount" in fields and payload.document_discount_amount is not None
            else recurring_service.UNSET
        ),
        lines=(
            [line.to_input() for line in payload.lines]
            if "lines" in fields and payload.lines is not None
            else recurring_service.UNSET
        ),
        automation_mode=(
            payload.automation_mode
            if "automation_mode" in fields and payload.automation_mode is not None
            else recurring_service.UNSET
        ),
        delivery_channel=(
            payload.delivery_channel
            if "delivery_channel" in fields and payload.delivery_channel is not None
            else recurring_service.UNSET
        ),
        recipient_email=(
            payload.recipient_email if "recipient_email" in fields else recurring_service.UNSET
        ),
        bcc_email=(payload.bcc_email if "bcc_email" in fields else recurring_service.UNSET),
        email_subject=(
            payload.email_subject if "email_subject" in fields else recurring_service.UNSET
        ),
        email_message=(
            payload.email_message if "email_message" in fields else recurring_service.UNSET
        ),
        include_share_link=(
            payload.include_share_link
            if "include_share_link" in fields and payload.include_share_link is not None
            else recurring_service.UNSET
        ),
        active=payload.active
        if "active" in fields and payload.active is not None
        else recurring_service.UNSET,
    )
    return _recurring_response(template)


@router.put(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/automatisering",
    openapi_extra=key_send("aktivere eller endre automatisk utsending av fast faktura"),
)
async def configure_fast_faktura_automatisering(
    recurring_id: int,
    payload: RecurringAutomationRequest,
    context: CurrentCompany,
    db: DbSession,
) -> RecurringInvoiceResponse:
    """Configure scheduled automatic issuing and delivery for a recurring invoice template.

    Declared ``key_send`` so any AI agent key requesting automatic external
    invoice dispatch always waits for explicit human approval on ``/godkjenning/``.
    Sets ``automation_mode`` (``manuell``, ``auto_utkast``, or ``auto_send``),
    ``delivery_channel`` (``auto``, ``ehf``, ``epost``, ``ehf_og_epost``, or
    ``ingen``), ``recipient_email``, optional ``email_subject`` /
    ``email_message``, and ``include_share_link``.

    Refusals: 404 ``recurring_invoice_not_found``; 422
    ``invalid_recurring_invoice`` when email delivery is selected without a
    valid recipient address. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    template = await recurring_service.update_recurring(
        db,
        company=context.company,
        recurring_id=recurring_id,
        automation_mode=payload.automation_mode,
        delivery_channel=payload.delivery_channel,
        recipient_email=payload.recipient_email,
        bcc_email=payload.bcc_email,
        email_subject=payload.email_subject,
        email_message=payload.email_message,
        include_share_link=payload.include_share_link,
    )
    return _recurring_response(template)


@router.delete(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en fast faktura"),
)
async def delete_fast_faktura(
    recurring_id: int,
    context: CurrentCompany,
    caller: CurrentCaller,
    db: DbSession,
) -> None:
    """Delete a recurring invoice template without affecting already-created drafts or invoices.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await _guard_agent_recurring_mutation(
        db, context=context, caller=caller, recurring_id=recurring_id
    )
    await recurring_service.delete_recurring(db, company=context.company, recurring_id=recurring_id)


@router.post(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/generer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast fra fast faktura"),
)
async def generate_fast_faktura(
    recurring_id: int,
    context: CurrentCompany,
    caller: CurrentCaller,
    db: DbSession,
) -> GenerateRecurringResponse:
    """Generate one editable draft invoice from ``recurring_id`` and advance its schedule.

    Always creates a normal ``utkast`` invoice (never auto-issues or sends over
    Peppol) with ``delivery_date`` set to the template's ``next_issue_date`` and
    ``due_date`` offset by ``payment_terms_days``. Advances ``next_issue_date``
    by one interval and automatically deactivates the template if the next date
    exceeds ``end_date``.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company; 422 ``invalid_recurring_invoice`` when the template is paused or
    past its ``end_date``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await _guard_agent_recurring_mutation(
        db, context=context, caller=caller, recurring_id=recurring_id
    )
    draft, template = await recurring_service.generate_draft(
        db, company=context.company, recurring_id=recurring_id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    return GenerateRecurringResponse(
        draft=_faktura_response(
            draft,
            peppol_setup_required=setup_required,
            seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                draft, context.company
            ),
            seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                draft, context.company
            ),
        ),
        template=_recurring_response(template),
    )


@router.post(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/kjor",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_send("utstede og sende fast faktura"),
)
async def execute_fast_faktura(
    recurring_id: int,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> ExecuteRecurringResponse:
    """Run one recurring invoice template now according to its ``automation_mode``.

    When ``automation_mode`` is ``auto_send``, validates delivery readiness,
    issues and posts the § 5-1 invoice, archives its PDF, advances
    ``next_issue_date``, and dispatches via EHF over Peppol and/or EEA document
    email. When ``automation_mode`` is ``manuell`` or ``auto_utkast``, creates
    an editable draft instead. Declared ``key_send`` so AI agent keys always
    wait for explicit human approval on ``/godkjenning/``.

    Refusals: 404 ``recurring_invoice_not_found``; 409 ``period_locked`` or
    ``closed_financial_year``; 422 ``invalid_recurring_invoice`` or
    ``invoice_not_compliant``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await recurring_service.execute_template(
        db,
        storage,
        company=context.company,
        recurring_id=recurring_id,
        user_id=user.id,
        trigger=RecurringRunTrigger.MANUELL,
        commit_before_delivery=True,
    )
    doc = result.document
    if doc.is_issued:
        await webhook_service.schedule_event(
            db,
            request,
            background,
            company_id=context.company.id,
            event_type="faktura.utstedt",
            resource_type="sales_document",
            resource_id=doc.id,
        )
        summaries = await faktura_service.credit_summaries(db, [doc.id])
        settlement = await faktura_payments.settlement_of(db, company=context.company, document=doc)
        sent = await peppol_service.latest_transmissions(
            db, company=context.company, document_pks=[doc.id]
        )
        doc_resp = _faktura_response(
            doc,
            credit_summary=summaries.get(doc.id),
            settlement=settlement,
            sending=sent.get(doc.id),
        )
    else:
        setup_required = await _peppol_setup_required(db, context.company)
        doc_resp = _faktura_response(
            doc,
            peppol_setup_required=setup_required,
            seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                doc, context.company
            ),
            seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                doc, context.company
            ),
        )
    return ExecuteRecurringResponse(
        document=doc_resp,
        template=_recurring_response(result.template),
        run=_recurring_run_response(result.run),
    )
