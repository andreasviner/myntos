"""Mottatt: email invoice intake, sender security settings, and booking routes.

Every company in Myntos receives a dedicated ``<slug>@myntos.no`` address on
creation (for example ``Test AS`` -> ``test@myntos.no``, falling back to
``testas@myntos.no`` and numbered suffixes when taken or reserved). A Cloudflare
Email Worker forwards inbound messages to ``POST /api/v1/webhooks/inbound-email``
signed with HMAC-SHA256.

Changing the company's email intake switch, sender policy or bulk allowlist is
admin-only (``ORGANIZATION_MANAGE``) and closed to agent keys. Approving a
single external sender (``POST …/mottak/godkjente-avsendere``) or temporarily
disabling the hourly email rate limit for a bulk import window
(``POST …/mottak/masseimport``) is allowed for agent keys ONLY through
``always_approve=True`` (held on ``/godkjenning/`` until an admin approves).
Reading total counts (``GET …/mottak/antall``) and inbox settings
(``GET …/mottak/epost-innstillinger``) is ``KEY_READ`` (no approval required).
Reading received email contents, Søppelpost items, or attachments
(``GET …/mottak/epost*``) uses ``key_mottak_mail_read`` so external agent keys
wait on ``/godkjenning/`` until their person approves (with an optional
«Godkjenn og tillat fremover» opt-in), while signed-in human sessions and
built-in website KI read directly without approval. Booking one into the ledger
is ``key_post`` (immutable once posted); dismissing, reopening, or directly
uploading receipts (``POST …/mottak/last-opp``) is ``key_write``.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_mottak_mail,
    key_mottak_mail_read,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1 import mottak_helpers
from myntos.api.v1.mottak_schemas import (
    AddAllowedSenderRequest,
    AddAllowedSenderResponse,
    AttachInboxDocumentsRequest,
    AttachInboxDocumentsResponse,
    BookIncomingMailRequest,
    BulkImportModeRequest,
    BulkImportModeResponse,
    InboundEmailSettingsResponse,
    InboundEmailWebhookResponse,
    IncomingCountsResponse,
    IncomingMailDetailResponse,
    IncomingMailSummaryResponse,
    UpdateInboundEmailSettingsRequest,
)
from myntos.auth import rate_limit
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger.models import Company
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.mottak import auto_ki as mottak_auto_ki
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.errors import (
    InboxNotAvailableError,
    InvalidInboundEmailError,
    MailDocumentInvalidError,
    MailDocumentNotFoundError,
)
from myntos.domain.mottak.models import MailDocumentStatus, SenderPolicy
from myntos.domain.notifications import service as notifications_service
from myntos.domain.webhooks import service as webhook_service

router = APIRouter(tags=["mottak"])


@router.post(
    "/webhooks/inbound-email",
    include_in_schema=False,
    dependencies=[Depends(rate_limit.check_inbound_email_webhook_rate_limit)],
)
async def inbound_email_webhook(
    request: Request, background: BackgroundTasks, db: DbSession, storage: Storage
) -> InboundEmailWebhookResponse:
    """Ingest a raw RFC 5322 email forwarded by the Cloudflare Email Worker.

    Authenticated with HMAC-SHA256 (``X-Myntos-Timestamp`` + ``X-Myntos-Signature``)
    over ``<timestamp>\\n<envelope_to>\\n<envelope_from>\\n<raw_body>`` using
    ``INBOUND_EMAIL_WEBHOOK_SECRET``. Not callable by user sessions or agent
    keys. Fails closed with 503 ``inbox_not_available`` when inbound email
    intake is not configured, 401 ``invalid_webhook_signature`` on bad or
    expired signatures, 422 ``invalid_inbound_email`` when envelope headers or
    body are malformed or oversized, and 429 ``inbound_email_rate_limited`` if
    the recipient company exceeded its non-spam hourly limit (and temporary
    bulk-import mode is not active).
    """
    settings = get_settings()
    if not settings.inbound_email_configured or settings.inbound_email_webhook_secret is None:
        raise InboxNotAvailableError(
            "e-postmottak er ikke konfigurert i denne installasjonen av Myntos"
        )

    sent_at, digest_hex = mottak_helpers.parse_webhook_auth_headers(
        timestamp_header=request.headers.get("X-Myntos-Timestamp"),
        signature_header=request.headers.get("X-Myntos-Signature"),
    )
    raw_body = await mottak_helpers.read_bounded_body(
        request, max_bytes=email_parser.MAX_RAW_EMAIL_BYTES
    )

    envelope_to = (request.headers.get("X-Myntos-Envelope-To") or "").strip()
    envelope_from = (request.headers.get("X-Myntos-Envelope-From") or "").strip()
    mottak_helpers.verify_webhook_signature(
        secret=settings.inbound_email_webhook_secret.get_secret_value().strip(),
        sent_at=sent_at,
        digest_hex=digest_hex,
        envelope_to=envelope_to,
        envelope_from=envelope_from,
        raw_body=raw_body,
    )
    if not envelope_to:
        raise InvalidInboundEmailError("manglende mottakeradresse (X-Myntos-Envelope-To)")

    result = await mottak_service.ingest_inbound_email(
        db,
        storage,
        raw_mime=raw_body,
        envelope_from=envelope_from,
        envelope_to=envelope_to,
        domain=settings.inbound_email_domain,
        max_per_hour=settings.inbound_email_max_per_hour,
        spam_retention_days=settings.inbound_email_spam_retention_days,
    )
    if result.company_id is not None:
        for doc_id in result.document_ids:
            await webhook_service.schedule_event(
                db,
                request,
                background,
                company_id=result.company_id,
                event_type="innkommende.mottatt",
                resource_type="incoming_document",
                resource_id=doc_id,
            )
        if result.document_ids:
            await notifications_service.schedule_incoming_invoice_push(
                db,
                request,
                background,
                company_id=result.company_id,
                channel="email",
                document_id=result.document_ids[0],
                count=len(result.document_ids),
            )
        if result.auto_analyze_document_ids:
            await mottak_auto_ki.schedule_mottak_auto_analysis(
                db,
                request,
                background,
                company_id=result.company_id,
                mail_ids=result.auto_analyze_document_ids,
            )
    return InboundEmailWebhookResponse(
        status=result.outcome,
        stored=result.stored,
        skipped_attachments=result.skipped_attachments,
        dropped_attachments=result.dropped_attachments,
        dropped_attachment_names=list(result.dropped_attachment_names),
        warning=result.warning,
        reason=result.reason,
    )


@router.get("/companies/{company_id}/mottak/antall", openapi_extra=KEY_READ)
async def get_incoming_counts(context: CurrentCompany, db: DbSession) -> IncomingCountsResponse:
    """Count incoming invoices in Mottatt (EHF + e-mail) and quarantined emails in Søppelpost.

    Runs directly with ``read`` scope and **requires no human approval** for
    external AI agents, so an agent can immediately see where forwarded mail
    landed before requesting approval to read the actual emails.

    Returns ``total`` (unhandled ``ny`` across EHF and Mottatt e-mail,
    excluding Søppelpost), ``ehf`` (unhandled Peppol EHF), ``epost`` (unhandled
    ``ny`` Mottatt e-mail items), ``spam`` (unconfirmed HTML/text-only emails
    currently sitting in **Søppelpost**, auto-deleted after 30 days),
    ``epost_totalt`` (all Mottatt e-mail items across ``ny``, ``bokfort``, and
    ``avvist``), ``epost_bokfort``, ``epost_avvist``, and
    ``epost_mulige_duplikater`` (unhandled ``ny`` items flagged as possible
    duplicates).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    counts = await mottak_service.count_unbooked_incoming(db, company_id=context.company.id)
    return IncomingCountsResponse(
        total=counts.total,
        ehf=counts.ehf,
        epost=counts.epost,
        spam=counts.spam,
        epost_totalt=counts.epost_totalt,
        epost_bokfort=counts.epost_bokfort,
        epost_avvist=counts.epost_avvist,
        epost_mulige_duplikater=counts.epost_mulige_duplikater,
    )


async def _allowed_senders_for(db: DbSession, company: Company) -> list[str]:
    if getattr(company, "is_test", False):
        return []
    inbox = await mottak_service.ensure_inbox_address(db, company=company)
    return mottak_service.parse_allowed_senders(inbox.allowed_senders_json)


@router.get("/companies/{company_id}/mottak/epost-innstillinger", openapi_extra=KEY_READ)
async def get_email_inbox_settings(
    request: Request, context: CurrentCompany, db: DbSession
) -> InboundEmailSettingsResponse:
    """Read this company's ``@myntos.no`` email inbox address, limits, and sender security settings.

    Runs directly with ``read`` scope and **requires no human approval**.
    Returns the company's unique ``<slug>@myntos.no`` address, whether email
    intake is enabled, ``sender_policy`` (``alle_med_varsel`` or
    ``kun_godkjente``), the approved-sender allowlist, verified member emails
    (omitted for agent keys so company access lists stay private),
    ``spam_count``, ``spam_cluster_count``, ``hourly_limit`` (default 500
    non-spam emails/hour), ``spam_max_items`` (300 FIFO ring buffer), and
    ``bulk_import_until`` when temporary bulk-import mode is active.
    ``spam_sender_clusters`` (specific unapproved sender addresses with 3+
    emails in Søppelpost) is included for signed-in users and agent keys with
    ongoing Mottatt email-read access, and returned empty for unapproved agent
    keys so untrusted external addresses are not exposed before approval.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    if getattr(context.company, "is_test", False):
        return InboundEmailSettingsResponse(
            available=False,
            address="",
            local_part="",
            domain="",
            enabled=False,
            sender_policy=SenderPolicy.ALLE_MED_VARSEL,
            allowed_senders=[],
            member_emails=[],
        )
    inbox = await mottak_service.ensure_inbox_address(db, company=context.company)
    return await mottak_helpers.load_settings_response(
        db,
        inbox=inbox,
        include_spam_sender_details=can_see_mottak_mail(request, context),
        include_member_emails=context.agent_key is None,
    )


@router.put("/companies/{company_id}/mottak/epost-innstillinger")
async def update_email_inbox_settings(
    payload: UpdateInboundEmailSettingsRequest,
    context: CurrentCompany,
    db: DbSession,
) -> InboundEmailSettingsResponse:
    """Update this company's email intake switch, sender security policy and allowlist.

    Admins only (``ORGANIZATION_MANAGE``) and closed to agent keys. Each entry
    in ``allowed_senders`` must be either a full email address
    (``faktura@leverandor.no``) or a domain rule (``@leverandor.no``). Returns
    422 ``invalid_allowed_sender`` if any entry is malformed.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    inbox = await mottak_service.update_inbox_settings(
        db,
        company=context.company,
        enabled=payload.enabled,
        sender_policy=payload.sender_policy,
        allowed_senders=payload.allowed_senders,
        auto_analyze_enabled=payload.auto_analyze_enabled,
        auto_analyze_level=payload.auto_analyze_level,
    )
    return await mottak_helpers.load_settings_response(db, inbox=inbox)


@router.post(
    "/companies/{company_id}/mottak/godkjente-avsendere",
    openapi_extra=key_write("godkjenne en e-postavsender for Innboks", always_approve=True),
)
async def add_approved_email_sender(
    payload: AddAllowedSenderRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    db: DbSession,
) -> AddAllowedSenderResponse:
    """Add an approved external email address or domain for Mottatt invoice/receipt intake.

    Approves a specific email address (``receipts@stripe.com``) or whole domain
    (``@stripe.com``) so future emails from that sender, including HTML/plain-text
    receipts without a PDF attachment, land directly in **Mottatt** (``status=ny``)
    instead of being quarantined in **Søppelpost** (``status=spam``). Does **not**
    grant login access or membership to the company's books.

    When ``move_spam_to_inbox`` is true (default), any emails currently waiting in
    Søppelpost from that sender or domain are immediately rescued to Mottatt
    (``status=ny``) and exempted from the 30-day automatic spam cleanup.

    Requires ``organization:manage`` (Administrator or Eier). **Always waits for
    human approval on ``/godkjenning/`` when called by an AI agent key**
    (``202 approval_pending``), even if the key holds ``write`` directly.
    Refusals: 422 ``invalid_allowed_sender`` (malformed email/domain or allowlist
    cap reached), 403 ``permission_denied`` (not Administrator/Eier).
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    added = await mottak_service.add_allowed_sender(
        db,
        company=context.company,
        sender=payload.sender,
        move_spam_to_inbox=payload.move_spam_to_inbox,
    )
    settings_resp = await mottak_helpers.load_settings_response(
        db,
        inbox=added.inbox,
        include_spam_sender_details=can_see_mottak_mail(request, context),
        include_member_emails=context.agent_key is None,
    )
    if added.rescued_doc_ids:
        await mottak_auto_ki.schedule_mottak_auto_analysis(
            db,
            request,
            background,
            company_id=context.company.id,
            mail_ids=added.rescued_doc_ids,
        )
    return AddAllowedSenderResponse(
        sender=added.sender,
        already_approved=added.already_approved,
        rescued_from_spam=added.rescued_from_spam,
        settings=settings_resp,
    )


@router.post(
    "/companies/{company_id}/mottak/masseimport",
    openapi_extra=key_write(
        "slå på eller av midlertidig masseimport uten timegrense for e-postmottak",
        always_approve=True,
    ),
)
async def set_inbound_bulk_import_mode(
    payload: BulkImportModeRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> BulkImportModeResponse:
    """Temporarily disable (or re-enable) the hourly email intake limit for bulk bursts.

    Normally, confirmed and non-spam email intake is capped at 500 emails/hour
    (loop protection; excess emails return retryable HTTP 429 rather than being
    dropped). Call this endpoint with ``enabled=true`` and ``hours`` (1-72,
    default 24) when you need to forward a large batch of emails straight to
    ``<slug>@myntos.no`` (for example before MVA or year-end deadlines). The
    window expires automatically after ``hours`` hours, or immediately when
    called with ``enabled=false``.

    **Recommended alternative for AI agents and bulk uploads:** Instead of
    forwarding hundreds of emails through SMTP, upload PDFs and receipt images
    directly via ``POST /api/v1/companies/{company_id}/mottak/last-opp`` (1-10
    files per call, zero SPF/DKIM delays, no email hourly cap), or use the
    connected company mailbox / historical ZIP import.

    Requires ``organization:manage`` (Administrator or Eier). **Always waits for
    human approval on ``/godkjenning/`` when called by an AI agent key**
    (``202 approval_pending``). Refusals: 422 ``mail_document_invalid`` (hours
    outside 1-72), 403 ``permission_denied`` (not Administrator/Eier).
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    inbox = await mottak_service.set_bulk_import_window(
        db,
        company=context.company,
        enabled=payload.enabled,
        hours=payload.hours,
    )
    active = mottak_service.is_bulk_import_active(inbox)
    until = as_utc(inbox.bulk_import_until) if active and inbox.bulk_import_until else None
    return BulkImportModeResponse(
        enabled=active,
        bulk_import_until=until,
        settings=await mottak_helpers.load_settings_response(
            db,
            inbox=inbox,
            include_spam_sender_details=can_see_mottak_mail(request, context),
            include_member_emails=context.agent_key is None,
        ),
    )


@router.post(
    "/companies/{company_id}/mottak/last-opp",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("laste opp bilag til Innboks"),
)
async def upload_mottak_files(
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    files: Annotated[list[UploadFile], File()],
    note: Annotated[str | None, Form(max_length=255)] = None,
) -> list[IncomingMailSummaryResponse]:
    """Upload 1 to 10 receipts or PDF invoices directly into the company's Mottatt inbox.

    **Recommended bulk-upload path for AI agents and users:** Lets a company
    member (or an agent key with ``write`` scope) drop receipt photos or
    supplier PDFs straight into ``Mottatt`` (``status=ny``) without emailing
    ``@myntos.no`` or touching the hourly email limit. Uploaded documents are
    stored in EU storage, validated strictly by magic bytes (PDF, PNG, JPEG,
    WebP, GIF, HEIC; max 25 MB each), marked with ``source_kind="opplasting"``
    and ``sender_trust="egen_opplasting"`` (zero SPF/DKIM warnings), checked
    deterministically for duplicates (``possible_duplicate_*``), and scanned
    locally for matching hints (amount, date, vendor, invoice number, KID).

    Nothing is posted to the ledger here; uploaded items can be dismissed with
    ``POST …/mottak/epost/{mail_id}/avvis`` (append-only retention under
    bokføringsloven § 13). Refusals: 422 ``mail_document_invalid`` (0 or >10
    files), 415 ``unsupported_document`` (empty or unsupported magic bytes),
    413 ``document_too_large`` (>25 MB). Needs ``ledger:write`` (Medlem or
    above) and ``write`` key scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if len(files) > mottak_service.MAX_DIRECT_UPLOAD_FILES:
        raise MailDocumentInvalidError(
            f"du kan laste opp høyst {mottak_service.MAX_DIRECT_UPLOAD_FILES} filer samtidig til "
            "Innboks"
        )
    uploads: list[tuple[str | None, bytes]] = []
    for upload in files:
        raw = await upload.read(MAX_ATTACHMENT_BYTES + 1)
        uploads.append((upload.filename, raw))

    settings = get_settings()
    docs = await mottak_service.upload_mail_documents(
        db,
        storage,
        company=context.company,
        files=uploads,
        uploader_email=user.email,
        uploader_name=user.full_name,
        domain=settings.inbound_email_domain,
        note=note,
    )
    for doc in docs:
        await webhook_service.schedule_event(
            db,
            request,
            background,
            company_id=context.company.id,
            event_type="innkommende.mottatt",
            resource_type="incoming_document",
            resource_id=doc.id,
        )
    allowed = await _allowed_senders_for(db, context.company)
    members = await mottak_service.verified_member_emails(db, company_id=context.company.id)
    summaries = [
        mottak_helpers.build_mail_summary(doc, member_emails=members, allowed_senders=allowed)
        for doc in docs
    ]
    if not getattr(context.company, "is_test", False):
        await mottak_auto_ki.schedule_mottak_auto_analysis(
            db,
            request,
            background,
            company_id=context.company.id,
            mail_ids=[doc.id for doc in docs],
        )
    return summaries


@router.get(
    "/companies/{company_id}/mottak/epost",
    openapi_extra=key_mottak_mail_read("lese e-postbilag og søppelpost i Innboks"),
)
async def list_incoming_mail(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[MailDocumentStatus | None, Query(alias="status")] = None,
    sok: Annotated[str | None, Query(max_length=200)] = None,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IncomingMailSummaryResponse]:
    """List invoice, receipt, and rendered email documents in Mottatt or Søppelpost.

    **Approval gate for external AI agent keys:** Received emails and Søppelpost
    contain untrusted external text, so external agent keys receive ``202
    approval_pending`` until the key's person approves on ``/godkjenning/``
    (or chooses «Godkjenn og tillat fremover» to allow ongoing direct reading
    until disabled under ``Innstillinger → Tilgang``). To check only how many
    emails are waiting in Mottatt vs. Søppelpost without approval, call
    ``GET /api/v1/companies/{company_id}/mottak/antall`` first. Signed-in users
    and Myntos's built-in website KI read directly without approval.

    Ordered newest first. Pass ``status=ny`` for unbooked invoices, ``status=bokfort``
    for booked ones, ``status=avvist`` for dismissed ones, or ``status=spam`` for
    unconfirmed HTML/text-only emails quarantined in **Søppelpost** (auto-deleted
    after 30 days unless moved to Mottatt). Omitting ``status`` returns all Mottatt
    items (``ny``, ``bokfort``, ``avvist``) and excludes ``spam``.
    Optionally filter by case-insensitive substring ``sok`` (sender email,
    sender name, subject, or attachment filename) and received date range
    ``fra``..``til`` (inclusive, ``YYYY-MM-DD``).
    Every item includes full sender transparency, ``rendered_from_body``,
    ``spam_expires_at``, ``possible_duplicate_reason`` /
    ``possible_duplicate_of_mail_id`` / ``possible_duplicate_of_voucher_id`` when
    a duplicate was detected on ingest, and concrete ``security_warnings``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    allowed = await _allowed_senders_for(db, context.company)
    members = await mottak_service.verified_member_emails(db, company_id=context.company.id)
    items = await mottak_service.list_mail_documents(
        db,
        company=context.company,
        status=status_filter,
        sok=sok,
        fra=fra,
        til=til,
        limit=limit,
        offset=offset,
    )
    ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
        db,
        company=context.company,
        voucher_pks=[doc.voucher_id for doc in items if doc.voucher_id is not None],
    )
    return [
        mottak_helpers.build_mail_summary(
            doc,
            member_emails=members,
            allowed_senders=allowed,
            supplier_invoice_by_voucher=ap_links,
        )
        for doc in items
    ]


@router.get(
    "/companies/{company_id}/mottak/epost/{mail_id}",
    openapi_extra=key_mottak_mail_read("åpne et e-postbilag i Innboks"),
)
async def get_incoming_mail(
    mail_id: int, context: CurrentCompany, db: DbSession
) -> IncomingMailDetailResponse:
    """Read one received email invoice attachment in full, including sender security details.

    **Approval gate for external AI agent keys:** Waits on ``/godkjenning/``
    (``202 approval_pending``) until the key's person approves or enables
    ongoing Mottatt email reading («Godkjenn og tillat fremover»). Signed-in
    users and built-in website KI read directly without approval.

    Includes the plain-text email excerpt (never HTML), attachment SHA-256
    digest, SMTP envelope/reply-to metadata, SPF/DKIM/DMARC results, computed
    ``sender_trust`` + ``security_warnings``, and any ``possible_duplicate_*``
    pointer. Returns 404 ``mail_document_not_found`` when the id does not belong
    to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    doc = await mottak_service.get_mail_document(db, company=context.company, mail_id=mail_id)
    allowed = await _allowed_senders_for(db, context.company)
    members = await mottak_service.verified_member_emails(db, company_id=context.company.id)
    ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
        db,
        company=context.company,
        voucher_pks=[doc.voucher_id] if doc.voucher_id is not None else [],
    )
    return mottak_helpers.build_mail_detail(
        doc,
        member_emails=members,
        allowed_senders=allowed,
        supplier_invoice_by_voucher=ap_links,
    )


@router.get(
    "/companies/{company_id}/mottak/epost/{mail_id}/fil",
    openapi_extra=key_mottak_mail_read("laste ned filen fra et e-postbilag i Innboks"),
)
async def download_incoming_mail_file(
    mail_id: int, context: CurrentCompany, db: DbSession, storage: Storage
) -> Response:
    """Download the validated PDF or image attachment from a received email invoice.

    **Approval gate for external AI agent keys:** Waits on ``/godkjenning/``
    (``202 approval_pending``) until the key's person approves or enables
    ongoing Mottatt email reading («Godkjenn og tillat fremover»). Signed-in
    users and built-in website KI read directly without approval.

    Served as an attachment with ``X-Content-Type-Options: nosniff``, a
    sandboxed ``Content-Security-Policy``, and the magic-byte verified MIME
    type (PDF, PNG, JPEG, WebP, GIF, or HEIC). Returns 404
    ``mail_document_not_found`` when the id does not belong to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    doc = await mottak_service.get_mail_document(db, company=context.company, mail_id=mail_id)
    raw = await storage.load(doc.storage_key)
    return file_response(
        raw,
        media_type=doc.content_type,
        filename=doc.filename,
        disposition="attachment",
        fallback=f"vedlegg-{doc.id}",
    )


@router.get(
    "/companies/{company_id}/mottak/epost/{mail_id}/eml",
    openapi_extra=key_mottak_mail_read("laste ned original e-post (.eml) fra Innboks"),
)
async def download_incoming_mail_eml(
    mail_id: int, context: CurrentCompany, db: DbSession, storage: Storage
) -> Response:
    """Download the archived original RFC 5322 ``.eml`` source for a body-rendered email receipt.

    Stored alongside every HTML/plain-text email rendered to PDF so an auditor
    or Skatteetaten can cryptographically verify the full 64-character SHA-256
    hash printed in the PDF footer. Uses the same ``key_mottak_mail_read``
    approval gate as ``/fil``. Returns 404 ``mail_document_not_found`` when the
    item does not exist or has no raw ``.eml`` archive.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    doc = await mottak_service.get_mail_document(db, company=context.company, mail_id=mail_id)
    if not doc.raw_eml_storage_key:
        raise MailDocumentNotFoundError("denne e-postfakturaen har ingen lagret original .eml-fil")
    raw = await storage.load(doc.raw_eml_storage_key)
    stem = doc.filename.rsplit(".", 1)[0] if "." in doc.filename else doc.filename
    eml_name = f"{stem}.eml" if stem else f"epost-{doc.id}.eml"
    return file_response(
        raw,
        media_type="message/rfc822",
        filename=eml_name,
        disposition="attachment",
        fallback=f"epost-{doc.id}.eml",
    )


@router.post(
    "/companies/{company_id}/mottak/epost/{mail_id}/bokfor",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre en e-postfaktura", mottak_mail=True),
)
async def book_incoming_mail(
    mail_id: int,
    payload: BookIncomingMailRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> IncomingMailDetailResponse:
    """Book a received email invoice attachment into the ledger as a posted voucher.

    Posts an immutable double-entry voucher: either already paid against
    1920/1900 (default, same rules as ``POST …/cashflow``), or when
    ``as_supplier_invoice=true`` as an unpaid supplier invoice (or credit note)
    onto 2400 Leverandørgjeld in journal ``KJOP`` (requiring ``party_id`` and
    ``invoice_number``). Supply ``type_code``, ``account_number`` alone, or
    ``lines`` (2-40 composite lines, e.g. import VAT + freight) to post one
    multi-line voucher. Files the received PDF or image into the append-only
    bilag archive and marks the item ``bokfort`` with its ``voucher_id``.

    Irreversible once posted (needs ``post`` scope for keys; may answer 202
    ``approval_pending``). Refuses 409 ``mail_document_already_booked``, 409
    ``mail_document_dismissed``, 409 ``mail_document_in_spam`` (move out of
    Søppelpost with ``POST …/gjenapne`` first), 404 ``mail_document_not_found``,
    404 ``account_not_found``, 409 ``inactive_account``, 422
    ``invalid_account_number``, 422 ``mail_document_invalid``, or any
    ledger/VAT refusal from booking.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and (payload.supplier_bank_account or "").strip():
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette leverandørens bankkontonummer ved bokføring (regel 5). "
            "Utelat supplier_bank_account eller la personen legge inn kontonummer selv."
        )
    from myntos.domain.timer import project_dimension

    _, resolved_dims = await project_dimension.resolve_project_dimension_ids(
        db,
        company=context.company,
        project_id=payload.project_id,
        dimension_value_ids=payload.dimension_value_ids,
    )
    resolved_lines = await mottak_helpers.build_composite_parts(
        db, company=context.company, lines=payload.lines
    )
    doc, _ = await mottak_service.book_mail_document(
        db,
        storage,
        company=context.company,
        mail_id=mail_id,
        type_code=payload.type_code,
        occurred_on=payload.occurred_on,
        gross_amount=payload.gross_amount,
        lines=resolved_lines,
        description=payload.description,
        tax_code=payload.tax_code,
        payment_method=payload.payment_method,
        party_id=payload.party_id,
        account_number=payload.account_number,
        dimension_value_ids=resolved_dims,
        as_supplier_invoice=payload.as_supplier_invoice,
        invoice_number=payload.invoice_number,
        due_date=payload.due_date,
        payment_reference=payload.payment_reference,
        supplier_bank_account=payload.supplier_bank_account,
        is_credit_note=payload.is_credit_note,
        extra_mail_ids=payload.extra_mail_ids,
        created_by_user_id=user.id,
        created_via_agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    allowed = await _allowed_senders_for(db, context.company)
    members = await mottak_service.verified_member_emails(db, company_id=context.company.id)
    ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
        db,
        company=context.company,
        voucher_pks=[doc.voucher_id] if doc.voucher_id is not None else [],
    )
    return mottak_helpers.build_mail_detail(
        doc,
        member_emails=members,
        allowed_senders=allowed,
        supplier_invoice_by_voucher=ap_links,
    )


@router.post(
    "/companies/{company_id}/mottak/epost/{mail_id}/avvis",
    openapi_extra=key_write("avvise en e-postfaktura", mottak_mail=True),
)
async def dismiss_incoming_mail(
    mail_id: int, context: CurrentCompany, db: DbSession
) -> IncomingMailDetailResponse:
    """Dismiss an unbooked email attachment (for example spam, duplicate, or not a bilag).

    Moves the item from ``ny`` to ``avvist`` without deleting the stored file,
    and can be reversed with ``POST …/gjenapne``. Refuses 409
    ``mail_document_already_booked`` if already booked.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    doc = await mottak_service.dismiss_mail_document(db, company=context.company, mail_id=mail_id)
    allowed = await _allowed_senders_for(db, context.company)
    members = await mottak_service.verified_member_emails(db, company_id=context.company.id)
    return mottak_helpers.build_mail_detail(doc, member_emails=members, allowed_senders=allowed)


@router.post(
    "/companies/{company_id}/mottak/epost/{mail_id}/gjenapne",
    openapi_extra=key_write("åpne en avvist e-postfaktura på nytt", mottak_mail=True),
)
async def reopen_incoming_mail(
    mail_id: int,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    db: DbSession,
) -> IncomingMailDetailResponse:
    """Move a dismissed (``avvist``) or quarantined Søppelpost (``spam``) email to ``ny``.

    When called on a ``spam`` email, clears its 30-day automatic deletion timer
    so the receipt is kept in **Mottatt** and can be reviewed and booked.
    Refuses 409 ``mail_document_already_booked`` when already booked.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    doc = await mottak_service.reopen_mail_document(db, company=context.company, mail_id=mail_id)
    allowed = await _allowed_senders_for(db, context.company)
    members = await mottak_service.verified_member_emails(db, company_id=context.company.id)
    detail = mottak_helpers.build_mail_detail(doc, member_emails=members, allowed_senders=allowed)
    if (
        doc.status is MailDocumentStatus.NY
        and doc.ai_analyzed_at is None
        and not getattr(context.company, "is_test", False)
    ):
        await mottak_auto_ki.schedule_mottak_auto_analysis(
            db,
            request,
            background,
            company_id=context.company.id,
            mail_ids=(doc.id,),
        )
    return detail


@router.post(
    "/companies/{company_id}/mottak/koble-bilag",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post(
        "legge ved dokumenter fra Innboks på et eksisterende bilag", mottak_mail=True
    ),
)
async def attach_inbox_documents_to_voucher(
    payload: AttachInboxDocumentsRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> AttachInboxDocumentsResponse:
    """Attach 1 to 10 unhandled Innboks documents/PDFs onto an already-posted voucher.

    Copies each selected Innboks document into the append-only bilag archive on
    ``voucher_id`` (bokføringsloven § 13) and marks each Innboks row ``bokfort``
    pointing at that voucher. Useful when a voucher is already posted and one
    or more supporting PDFs, appendices, or receipts arrived in Innboks.

    Irreversible once archived (needs ``post`` scope for keys; may answer 202
    ``approval_pending``). Refusals: 404 ``voucher_not_found`` or
    ``mail_document_not_found``; 409 ``mail_document_already_booked``,
    ``mail_document_dismissed``, or ``mail_document_in_spam``; 422
    ``mail_document_invalid``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    voucher, attached = await mottak_service.attach_mail_documents_to_voucher(
        db,
        storage,
        company=context.company,
        voucher_id=payload.voucher_id,
        mail_ids=payload.mail_ids,
        uploaded_by_user_id=user.id,
    )
    allowed = await _allowed_senders_for(db, context.company)
    members = await mottak_service.verified_member_emails(db, company_id=context.company.id)
    ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
        db, company=context.company, voucher_pks=[voucher.id]
    )
    return AttachInboxDocumentsResponse(
        voucher_id=voucher.id,
        voucher_no=voucher.transaction_id,
        attached_count=len(attached),
        items=[
            mottak_helpers.build_mail_summary(
                item,
                member_emails=members,
                allowed_senders=allowed,
                supplier_invoice_by_voucher=ap_links,
            )
            for item in attached
        ],
    )
