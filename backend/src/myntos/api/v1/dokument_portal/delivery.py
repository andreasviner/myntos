"""Company routes for document share links, EEA email, pakkseddel PDFs, and invoice attachments."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, File, Form, Path, Query, Response, UploadFile, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    OutgoingMail,
    Storage,
    key_send,
    key_write,
)
from myntos.api.files import file_response, read_upload_capped
from myntos.auth import rate_limit
from myntos.core.doc_mail import (
    DocumentMailNotConfiguredError,
    eea_doc_mail_provider,
    is_eea_doc_mail_configured,
)
from myntos.core.error_messages_en import localize_text
from myntos.db.session import release_db_before_io
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import pakkseddel as pakkseddel_pdf
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.portal_models import DocumentEmailKind, ShareDocumentKind
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import EmailVerificationRequiredError, PermissionDeniedError
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.tilbud import service as tilbud_service

from .helpers import _email_log_response, _extra_attachment_response, _share_link_response
from .schemas import (
    _MAX_PG_INT32,
    CreatedShareLinkResponse,
    CreateShareLinkRequest,
    DocumentEmailLogResponse,
    EeaEmailStatusResponse,
    InvoiceExtraAttachmentResponse,
    SendDocumentEmailRequest,
    SendDocumentEmailResponse,
    ShareLinkResponse,
)

PgIdPath = Annotated[int, Path(ge=1, le=_MAX_PG_INT32)]

router = APIRouter(tags=["utsendelse"])
logger = logging.getLogger(__name__)


# --- Company Routes: Share Links --------------------------------------------------------


@router.post(
    "/companies/{company_id}/utsendelse/delingslenker",
    status_code=status.HTTP_201_CREATED,
    summary="Create customer share link for an invoice or quote",
    openapi_extra=key_write("opprette kundelenke til dokument", always_approve=True),
)
async def create_delingslenke(
    payload: CreateShareLinkRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CreatedShareLinkResponse:
    """Create a revocable customer portal share link (delingslenke) for an issued invoice
    (faktura) or quote (tilbud).

    Generates a 256-bit opaque URL-safe token returned once in ``token`` and embedded in
    ``portal_url`` as a URL fragment (``/vis-dokument/#token=...``) so it never leaks into
    server access logs or Referer headers. Only the SHA-256 digest is stored in the database.
    Draft sales invoices cannot be shared until issued.

    For AI agent keys, creating a share link always waits for human approval on
    ``/godkjenning/``, and when ``document_kind`` is ``tilbud`` the raw ``token`` and
    ``portal_url`` are withheld (``null``) so an agent can never accept the company's own
    quote on the customer's behalf.

    Refusals: 404 ``invoice_not_found`` or ``quote_not_found`` if the target does not belong
    to this company; 422 ``invalid_portal_request`` for draft invoices or invalid expiry days.
    Requires ``ledger:write`` (or ``quotes:write`` when ``document_kind`` is ``tilbud``).
    """
    if payload.document_kind is ShareDocumentKind.TILBUD:
        require_permission(context.membership.role, Permission.QUOTES_WRITE)
    else:
        require_permission(context.membership.role, Permission.INVOICES_WRITE)
    link, raw_token, portal_url = await portal_service.create_share_link(
        db,
        company=context.company,
        document_kind=payload.document_kind,
        sales_document_id=payload.sales_document_id,
        quote_id=payload.quote_id,
        expires_in_days=payload.expires_in_days,
        created_by_user_id=context.membership.user_id,
    )
    # Reload relationships for document_number / buyer_name in response.
    links = await portal_service.list_share_links(
        db,
        company=context.company,
        document_kind=link.document_kind,
        sales_document_id=link.sales_document_id,
        quote_id=link.quote_id,
    )
    loaded = next((item for item in links if item.id == link.id), link)
    base = _share_link_response(loaded)
    if context.agent_key is not None and payload.document_kind is ShareDocumentKind.TILBUD:
        return CreatedShareLinkResponse(**base.model_dump(), token=None, portal_url=None)
    return CreatedShareLinkResponse(**base.model_dump(), token=raw_token, portal_url=portal_url)


@router.get(
    "/companies/{company_id}/utsendelse/delingslenker",
    summary="List document share links and customer read receipts",
    openapi_extra=KEY_READ,
)
async def list_delingslenker(
    context: CurrentCompany,
    db: DbSession,
    document_kind: Annotated[ShareDocumentKind | None, Query()] = None,
    sales_document_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
    quote_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
    include_revoked: Annotated[bool, Query()] = True,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[ShareLinkResponse]:
    """List customer portal share links (delingslenker) for the company, including read
    receipts (``first_viewed_at``, ``last_viewed_at``, ``view_count``) and customer quote
    decisions (``accepted_by_name``, ``accepted_at``, ``declined_reason``).

    Raw tokens are never stored or returned again after initial creation. Filter optionally
    by ``document_kind`` (``faktura`` or ``tilbud``), ``sales_document_id``, ``quote_id``,
    or ``include_revoked``. Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    Requires ``ledger:read`` (or ``quotes:read`` for ``tilbud`` links).
    """
    effective_kind = document_kind
    if not has_permission(context.membership.role, Permission.INVOICES_READ):
        require_permission(context.membership.role, Permission.QUOTES_READ)
        if document_kind is ShareDocumentKind.FAKTURA or sales_document_id is not None:
            raise PermissionDeniedError("role lacks permission to read invoice share links")
        effective_kind = ShareDocumentKind.TILBUD
    items = await portal_service.list_share_links(
        db,
        company=context.company,
        document_kind=effective_kind,
        sales_document_id=sales_document_id,
        quote_id=quote_id,
        include_revoked=include_revoked,
        limit=limit,
        offset=offset,
    )
    return [_share_link_response(item) for item in items]


@router.delete(
    "/companies/{company_id}/utsendelse/delingslenker/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a customer share link",
    openapi_extra=key_write("trekke tilbake kundelenke"),
)
async def revoke_delingslenke(
    link_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Revoke an active customer portal share link (delingslenke) immediately.

    Sets ``revoked_at`` so any further public requests to the token are refused while keeping
    the read-receipt audit trail intact.

    Refusals: 404 ``share_link_not_found`` if ``link_id`` does not belong to this company.
    Requires ``ledger:write`` (or ``quotes:write`` for ``tilbud`` links).
    """
    can_write_invoices = has_permission(context.membership.role, Permission.INVOICES_WRITE)
    if not can_write_invoices:
        require_permission(context.membership.role, Permission.QUOTES_WRITE)
    await portal_service.revoke_share_link(
        db,
        company=context.company,
        link_id=link_id,
        allowed_kind=None if can_write_invoices else ShareDocumentKind.TILBUD,
    )


# --- Company Routes: EEA Outbound Document Email ----------------------------------------


@router.get(
    "/companies/{company_id}/utsendelse/epost/status",
    summary="Check EEA outbound document email configuration status",
    openapi_extra=KEY_READ,
)
async def get_epost_status(context: CurrentCompany) -> EeaEmailStatusResponse:
    """Report whether a dedicated EEA-compliant outbound document mail transport (SMTP over
    TLS/STARTTLS or EEA HTTP relay) is configured for sending invoices, quotes, and reminders.

    Myntos strictly separates accounting document email from Cloudflare account mail so
    bookkeeping data never leaves the EEA. Never exposes credentials. Requires ``ledger:read``
    or ``quotes:read``.
    """
    if not has_permission(context.membership.role, Permission.INVOICES_READ):
        require_permission(context.membership.role, Permission.QUOTES_READ)
    if getattr(context.company, "is_test", False):
        return EeaEmailStatusResponse(
            company_id=context.company.id,
            configured=False,
            provider="none",
            uses_cloudflare=False,
            guidance=localize_text(
                "Testforetak kan ikke sende fakturaer, tilbud eller purringer på e-post."
            ),
        )
    configured = is_eea_doc_mail_configured()
    provider = eea_doc_mail_provider()
    guidance = localize_text(
        "E-postutsending av dokumenter er aktiv og klar til bruk."
        if configured
        else (
            "E-postutsending av dokumenter er midlertidig utilgjengelig. "
            "Bruk kundelenke eller last ned PDF i stedet."
        )
    )
    return EeaEmailStatusResponse(
        company_id=context.company.id,
        configured=configured,
        provider=provider,
        uses_cloudflare=False,
        guidance=guidance,
    )


@router.post(
    "/companies/{company_id}/utsendelse/epost/send",
    status_code=status.HTTP_201_CREATED,
    summary="Send an invoice, quote, or reminder via EEA document email",
    openapi_extra=key_send("sende dokument på e-post"),
)
async def send_dokument_epost(
    payload: SendDocumentEmailRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    post: OutgoingMail,
) -> SendDocumentEmailResponse:
    """Send an issued invoice (faktura), quote (tilbud), or payment reminder (purring) by email
    through the dedicated EEA outbound mail provider, optionally attaching the PDF, extra
    invoice attachments, and a customer portal share link.

    Always writes an immutable audit row in ``document_email_log``. For AI agent keys, this
    route carries ``key_send`` and always waits for human approval on ``/godkjenning/`` because
    sent emails cannot be recalled. Requires a confirmed account email address (when account
    mail is configured) and enforces per-user and per-company sliding-window send limits.

    Refusals: 409 ``test_company_forbidden`` for test companies; 503
    ``document_mail_not_configured`` when no EEA mail transport is configured (never falls
    back to Cloudflare); 403 ``email_verification_required`` when the sender has not confirmed
    their own email address; 429 ``document_email_rate_limited`` when send rate limits are
    exceeded; 404 when the referenced document is not in this company; 422
    ``invalid_portal_request`` for draft invoices or invalid recipient email addresses.
    Requires ``ledger:write`` (or ``quotes:write`` when ``document_kind`` is ``tilbud``).
    """
    email_kind = DocumentEmailKind(payload.document_kind)
    if email_kind is DocumentEmailKind.TILBUD:
        require_permission(context.membership.role, Permission.QUOTES_WRITE)
    elif email_kind in (DocumentEmailKind.FAKTURA, DocumentEmailKind.PURRING):
        require_permission(context.membership.role, Permission.INVOICES_WRITE)
    else:
        require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Utsending av dokument på e-post")
    if not is_eea_doc_mail_configured():
        logger.warning(
            "Document email send unavailable for company_id=%s: EEA_DOC_MAIL_* not configured",
            context.company.id,
        )
        raise DocumentMailNotConfiguredError
    if post.configured and user.email_verified_at is None:
        raise EmailVerificationRequiredError(
            "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du sender "
            "dokumenter på e-post"
        )
    rate_limit.check_document_email_rate_limit(user_id=user.id, company_id=context.company.id)
    log, portal_url = await portal_service.send_company_document_email(
        db,
        storage,
        company=context.company,
        document_kind=DocumentEmailKind(payload.document_kind),
        document_ref_id=payload.document_ref_id,
        recipient_email=payload.recipient_email,
        bcc_email=payload.bcc_email,
        subject=payload.subject,
        message=payload.message,
        include_share_link=payload.include_share_link,
        include_pdf=payload.include_pdf,
        include_extra_attachments=payload.include_extra_attachments,
        sent_by_user_id=context.membership.user_id,
    )
    redacted_portal_url = (
        None
        if (
            context.agent_key is not None
            and DocumentEmailKind(payload.document_kind) is DocumentEmailKind.TILBUD
        )
        else portal_url
    )
    return SendDocumentEmailResponse(
        company_id=context.company.id,
        log=_email_log_response(log),
        portal_url=redacted_portal_url,
    )


@router.get(
    "/companies/{company_id}/utsendelse/epost/logg",
    summary="List EEA outbound document email audit log",
    openapi_extra=KEY_READ,
)
async def list_epost_logg(
    context: CurrentCompany,
    db: DbSession,
    document_kind: Annotated[DocumentEmailKind | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[DocumentEmailLogResponse]:
    """List the outbound document email audit trail (epostlogg) for the company, newest first.

    Shows recipient address, subject, document type/reference id, delivery status (``sendt``
    or ``feilet``), error message on failure, and timestamp. Requires ``ledger:read`` (or
    ``quotes:read`` for ``tilbud`` email logs).
    """
    effective_kind = document_kind
    allowed_kinds: tuple[DocumentEmailKind, ...] | None = None
    if not has_permission(context.membership.role, Permission.LEDGER_READ):
        if has_permission(context.membership.role, Permission.INVOICES_READ):
            sales_kinds = (
                DocumentEmailKind.FAKTURA,
                DocumentEmailKind.TILBUD,
                DocumentEmailKind.PURRING,
            )
            if document_kind is not None and document_kind not in sales_kinds:
                raise PermissionDeniedError(
                    "role lacks permission to read payroll or deadline email logs"
                )
            allowed_kinds = sales_kinds
        else:
            require_permission(context.membership.role, Permission.QUOTES_READ)
            if document_kind is not None and document_kind is not DocumentEmailKind.TILBUD:
                raise PermissionDeniedError("role lacks permission to read invoice email logs")
            effective_kind = DocumentEmailKind.TILBUD
    logs = await portal_service.list_document_email_logs(
        db,
        company=context.company,
        document_kind=effective_kind,
        allowed_kinds=allowed_kinds,
        limit=limit,
    )
    return [_email_log_response(item) for item in logs]


# --- Company Routes: Pakkseddel PDFs ----------------------------------------------------


@router.get(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/pakkseddel.pdf",
    summary="Download packing slip (pakkseddel) PDF for an invoice",
    openapi_extra=KEY_READ,
)
async def download_faktura_pakkseddel(
    document_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    vis_priser: Annotated[bool, Query()] = False,
) -> Response:
    """Download an A4 packing slip / delivery note PDF (pakkseddel / følgeseddel) generated
    from a sales invoice belonging to the company.

    Prints seller, delivery address, delivery date, references, line descriptions, quantities,
    units, warehouse control checkboxes, and a physical receiver signature block. Prices are
    omitted by default; pass ``vis_priser=true`` to include net unit prices and line totals.

    Refusals: 404 ``invoice_not_found`` if ``document_id`` does not belong to this company.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=context.company)
    pdf_bytes = pakkseddel_pdf.render_for_invoice(
        document,
        include_prices=vis_priser,
        logo=logo,
        is_test=bool(getattr(context.company, "is_test", False)),
    )
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=pakkseddel_pdf.filename_for_invoice_pakkseddel(document),
    )


@router.get(
    "/companies/{company_id}/utsendelse/tilbud/{quote_id}/pakkseddel.pdf",
    summary="Download packing slip (pakkseddel) PDF for a quote or order",
    openapi_extra=KEY_READ,
)
async def download_tilbud_pakkseddel(
    quote_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    vis_priser: Annotated[bool, Query()] = False,
) -> Response:
    """Download an A4 packing slip / delivery note PDF (pakkseddel / følgeseddel) generated
    from a quote (tilbud) or order confirmation (ordrebekreftelse) belonging to the company.

    Omits prices by default and includes item quantities, control checkboxes, and a receiver
    signature block. Pass ``vis_priser=true`` to include net prices.

    Refusals: 404 ``quote_not_found`` if ``quote_id`` does not belong to this company.
    Requires ``quotes:read``.
    """
    require_permission(context.membership.role, Permission.QUOTES_READ)
    quote = await tilbud_service.get_quote(db, company=context.company, quote_id=quote_id)
    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=context.company)
    pdf_bytes = pakkseddel_pdf.render_for_quote(
        quote, context.company, include_prices=vis_priser, logo=logo
    )
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=pakkseddel_pdf.filename_for_quote_pakkseddel(quote),
    )


# --- Company Routes: Invoice Extra Attachments ------------------------------------------


@router.get(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg",
    summary="List extra attachments on an invoice (EHF, portal, and email)",
    openapi_extra=KEY_READ,
)
async def list_faktura_vedlegg(
    document_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> list[InvoiceExtraAttachmentResponse]:
    """List supplementary files (timesheets, contracts, specifications, spreadsheets)
    attached to a sales invoice.

    Files with a Peppol-allowed MIME type (PDF, PNG, JPEG, CSV, XLSX, ODS)
    attached while the invoice is a draft are embedded in the frozen EHF XML
    (``cac:AdditionalDocumentReference``) at issue time and marked
    ``included_in_ehf: true``. All attachments are also available on
    ``/vis-dokument/`` and in EEA emails.

    Distinct from ledger voucher documentation in ``/bilag/``. Refusals: 404
    ``invoice_not_found`` when ``document_id`` does not belong to this company.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    items = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document_id
    )
    return [_extra_attachment_response(item) for item in items]


@router.post(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg",
    status_code=status.HTTP_201_CREATED,
    summary="Upload an extra attachment to an invoice (embedded in EHF if uploaded on a draft)",
    openapi_extra=key_write("laste opp vedlegg til faktura"),
)
async def upload_faktura_vedlegg(
    document_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File(...)],
    description: Annotated[str | None, Form()] = None,
) -> InvoiceExtraAttachmentResponse:
    """Upload a supplementary attachment (PDF, PNG, JPEG, CSV, XLSX, ODS, or WebP;
    up to 10 MB per file, max 10 files per invoice, max 15 MB total for EHF on
    drafts) to travel alongside the sales invoice.

    When uploaded on a draft invoice in a Peppol BIS Billing 3.0 format
    (PDF, PNG, JPEG, CSV, XLSX, or ODS; ``ehf_compatible: true``), the file is
    automatically embedded as Base64 inside ``cac:AdditionalDocumentReference``
    when the invoice is issued and delivered with the EHF over Peppol. Optional
    ``description`` is written to ``cbc:DocumentDescription``. Attachments
    uploaded after issue (or in WebP) are available on ``/vis-dokument/`` and
    in EEA emails only.

    File format is verified from file content rather than the client-supplied
    Content-Type. Refusals: 404 ``invoice_not_found``; 422
    ``invalid_invoice_attachment`` for empty, oversized, or unsupported files.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    raw = await read_upload_capped(file, max_bytes=portal_service.MAX_EXTRA_ATTACHMENT_BYTES)
    attachment = await portal_service.upload_extra_attachment(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        filename=file.filename or "vedlegg.pdf",
        content=raw,
        description=description,
        uploaded_by_user_id=context.membership.user_id,
    )
    return _extra_attachment_response(attachment)


@router.get(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg/{attachment_id}",
    summary="Download one extra attachment from an invoice",
    openapi_extra=KEY_READ,
)
async def download_faktura_vedlegg(
    document_id: PgIdPath,
    attachment_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download a supplementary file attached to a sales invoice belonging to the company.

    Served with strict download headers (``X-Content-Type-Options: nosniff`` and sandboxed
    CSP). Refusals: 404 ``invoice_not_found`` or ``invoice_extra_attachment_not_found``.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    content, attachment = await portal_service.get_extra_attachment_bytes(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        attachment_id=attachment_id,
    )
    return file_response(
        content,
        media_type=attachment.content_type,
        filename=attachment.filename,
    )


@router.delete(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an extra attachment from an invoice",
    openapi_extra=key_write("slette vedlegg på faktura"),
)
async def delete_faktura_vedlegg(
    document_id: PgIdPath,
    attachment_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> None:
    """Remove a supplementary attachment from a sales invoice.

    Attachments already embedded into the frozen EHF XML of an issued invoice
    (``included_in_ehf: true``) cannot be deleted (409 ``locked_ehf_attachment``).
    Draft attachments and post-issue portal/email-only attachments may be deleted
    freely. Never touches statutory ledger documentation stored in ``bilag_attachment``.
    Refusals: 404 ``invoice_not_found`` or ``invoice_extra_attachment_not_found``;
    409 ``locked_ehf_attachment``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    await portal_service.delete_extra_attachment(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        attachment_id=attachment_id,
    )
