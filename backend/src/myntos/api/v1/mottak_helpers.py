"""Response mappers and HMAC webhook verification helpers for Mottatt routes."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Literal, cast

from fastapi import BackgroundTasks, Request
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import Storage
from myntos.api.v1.cashflow.schemas import CompositeLineRequest
from myntos.api.v1.mottak_schemas import (
    AttachInboxDocumentsRequest,
    AttachInboxDocumentsResponse,
    BookIncomingMailRequest,
    InboundEmailSettingsResponse,
    IncomingMailDetailResponse,
    IncomingMailSummaryResponse,
    SpamSenderClusterResponse,
)
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.db.session import run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.service import CompositePart
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import auto_ki as mottak_auto_ki
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak.duplicates import DuplicateReason
from myntos.domain.mottak.errors import InvalidInboundEmailError, InvalidWebhookSignatureError
from myntos.domain.mottak.models import CompanyInboxAddress, IncomingMailDocument
from myntos.domain.notifications import service as notifications_service
from myntos.domain.webhooks import service as webhook_service

_WEBHOOK_MAX_SKEW_SECONDS = 300
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_VALID_DUP_REASONS = frozenset(
    {"same_file", "same_email_body", "same_invoice_number", "same_amount_and_date"}
)


def build_settings_response(
    inbox: CompanyInboxAddress,
    *,
    member_emails: frozenset[str],
    spam_count: int = 0,
    spam_cluster_count: int | None = None,
    spam_sender_clusters: list[mottak_spam.SpamSenderCluster] | None = None,
) -> InboundEmailSettingsResponse:
    from myntos.core import brand

    settings = get_settings()
    raw_domain = settings.inbound_email_domain.strip().lower()
    # On self-hosted instances where inbound email is NOT configured and the
    # default hosted ``myntos.no`` domain was left untouched, never expose a
    # ``<slug>@myntos.no`` address that would route user emails to hosted
    # myntos.no instead of their own server.
    hide_hosted_domain = (
        not settings.inbound_email_configured
        and brand.is_self_hosted_deployment(settings)
        and raw_domain == "myntos.no"
    )
    domain = "" if hide_hosted_domain else raw_domain
    address = (
        "" if hide_hosted_domain else address_rules.format_inbox_address(inbox.local_part, domain)
    )
    active_bulk_until = (
        as_utc(inbox.bulk_import_until)
        if inbox.bulk_import_until is not None and mottak_service.is_bulk_import_active(inbox)
        else None
    )
    visible_clusters = spam_sender_clusters or []
    raw_level = (inbox.auto_analyze_level or "free").strip().lower()
    auto_level: mottak_auto_ki.AutoAnalyzeLevel = (
        cast(mottak_auto_ki.AutoAnalyzeLevel, raw_level)
        if raw_level in mottak_auto_ki.VALID_AUTO_ANALYZE_LEVELS
        else "free"
    )
    return InboundEmailSettingsResponse(
        available=settings.inbound_email_configured,
        address=address,
        local_part=inbox.local_part,
        domain=domain,
        enabled=inbox.enabled,
        sender_policy=inbox.sender_policy,
        allowed_senders=mottak_service.parse_allowed_senders(inbox.allowed_senders_json),
        member_emails=sorted(member_emails),
        spam_count=spam_count,
        bulk_import_until=active_bulk_until,
        hourly_limit=settings.inbound_email_max_per_hour,
        spam_max_items=mottak_spam.DEFAULT_SPAM_MAX_ITEMS,
        spam_cluster_count=(
            spam_cluster_count if spam_cluster_count is not None else len(visible_clusters)
        ),
        spam_sender_clusters=[
            SpamSenderClusterResponse(
                sender_email=cluster.sender_email,
                count=cluster.count,
                latest_received_at=cluster.latest_received_at,
            )
            for cluster in visible_clusters
        ],
        auto_analyze_enabled=bool(inbox.auto_analyze_enabled),
        auto_analyze_level=auto_level,
    )


async def load_settings_response(
    db: AsyncSession,
    *,
    inbox: CompanyInboxAddress,
    include_spam_sender_details: bool = True,
    include_member_emails: bool = True,
) -> InboundEmailSettingsResponse:
    """Load fresh member emails, spam count, and unknown-sender clusters for ``inbox``."""
    members = (
        await mottak_service.verified_member_emails(db, company_id=inbox.company_id)
        if include_member_emails
        else frozenset()
    )
    spam_count = await mottak_spam.count_spam_documents(db, company_id=inbox.company_id)
    clusters = await mottak_spam.list_spam_sender_clusters(db, company_id=inbox.company_id)
    return build_settings_response(
        inbox,
        member_emails=members,
        spam_count=spam_count,
        spam_cluster_count=len(clusters),
        spam_sender_clusters=clusters if include_spam_sender_details else [],
    )


def _parse_ai_suggestion(raw_json: str | None) -> dict[str, Any] | None:
    if not raw_json:
        return None
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def build_mail_summary(
    doc: IncomingMailDocument,
    *,
    member_emails: frozenset[str],
    allowed_senders: list[str],
    supplier_invoice_by_voucher: dict[int, int] | None = None,
) -> IncomingMailSummaryResponse:
    resolved_source: Literal["epost", "opplasting"] = (
        "opplasting" if doc.source_kind == "opplasting" else "epost"
    )
    assessment = mottak_service.evaluate_sender_trust(
        sender_email=doc.sender_email,
        envelope_from=doc.envelope_from,
        reply_to=doc.reply_to,
        spf_result=doc.spf_result,
        dkim_result=doc.dkim_result,
        dmarc_result=doc.dmarc_result,
        member_emails=member_emails,
        allowed_senders=allowed_senders,
        source_kind=resolved_source,
    )
    dup_reason: DuplicateReason | None = (
        cast(DuplicateReason, doc.possible_duplicate_reason)
        if doc.possible_duplicate_reason in _VALID_DUP_REASONS
        else None
    )
    parsed_ai = _parse_ai_suggestion(doc.ai_suggestion_json)
    ai_type_label = (
        str(parsed_ai["type_label"])
        if parsed_ai and isinstance(parsed_ai.get("type_label"), str) and parsed_ai["type_label"]
        else None
    )
    dropped_notice = (
        email_parser.extract_dropped_attachments_notice(doc.body_excerpt)
        if resolved_source == "epost"
        else None
    )
    intake_warnings = [dropped_notice] if dropped_notice else []
    return IncomingMailSummaryResponse(
        id=doc.id,
        source_kind=resolved_source,
        message_id=doc.message_id,
        sender_email=doc.sender_email,
        sender_name=doc.sender_name,
        envelope_from=doc.envelope_from,
        reply_to=doc.reply_to,
        recipient_address=doc.recipient_address,
        subject=doc.subject,
        spf_result=doc.spf_result,
        dkim_result=doc.dkim_result,
        dmarc_result=doc.dmarc_result,
        sender_trust=assessment.trust,
        security_warnings=list(assessment.warnings),
        intake_warnings=intake_warnings,
        filename=doc.filename,
        content_type=doc.content_type,
        byte_size=doc.byte_size,
        rendered_from_body=bool(doc.rendered_from_body),
        sent_at=doc.sent_at,
        ai_analyzed_at=doc.ai_analyzed_at,
        ai_analyzed_level=doc.ai_analyzed_level,
        ai_type_label=ai_type_label,
        hint_gross_amount=doc.hint_gross_amount,
        hint_date=doc.hint_date,
        hint_vendor=doc.hint_vendor,
        hint_invoice_number=doc.hint_invoice_number,
        hint_kid=doc.hint_kid,
        hint_is_credit_note=bool(doc.hint_is_credit_note),
        status=doc.status,
        voucher_id=doc.voucher_id,
        supplier_invoice_id=(
            (supplier_invoice_by_voucher or {}).get(doc.voucher_id)
            if doc.voucher_id is not None
            else None
        ),
        received_at=doc.received_at,
        booked_at=doc.booked_at,
        dismissed_at=doc.dismissed_at,
        spam_expires_at=doc.spam_expires_at,
        possible_duplicate_of_mail_id=doc.possible_duplicate_of_mail_id,
        possible_duplicate_of_voucher_id=doc.possible_duplicate_of_voucher_id,
        possible_duplicate_reason=dup_reason,
    )


def build_mail_detail(
    doc: IncomingMailDocument,
    *,
    member_emails: frozenset[str],
    allowed_senders: list[str],
    supplier_invoice_by_voucher: dict[int, int] | None = None,
) -> IncomingMailDetailResponse:
    summary = build_mail_summary(
        doc,
        member_emails=member_emails,
        allowed_senders=allowed_senders,
        supplier_invoice_by_voucher=supplier_invoice_by_voucher,
    )
    data = summary.model_dump()
    data["message_id"] = doc.message_id
    return IncomingMailDetailResponse(
        **data,
        attachment_index=doc.attachment_index,
        body_excerpt=email_parser.readable_body_excerpt(doc.body_excerpt),
        sha256=doc.sha256,
        has_raw_eml=bool(doc.raw_eml_storage_key),
        raw_eml_sha256=doc.raw_eml_sha256,
        ai_suggestion=_parse_ai_suggestion(doc.ai_suggestion_json),
    )


def parse_webhook_auth_headers(
    *,
    timestamp_header: str | None,
    signature_header: str | None,
) -> tuple[int, str]:
    """Validate timestamp skew and signature format BEFORE reading the request body."""
    if not timestamp_header or not signature_header:
        raise InvalidWebhookSignatureError("manglende signatur eller tidsstempel")
    ts_raw = timestamp_header.strip()
    if not ts_raw or len(ts_raw) > 20 or not ts_raw.isascii() or not ts_raw.isdigit():
        raise InvalidWebhookSignatureError("ugyldig tidsstempel-header")
    sent_at = int(ts_raw)
    if abs(int(time.time()) - sent_at) > _WEBHOOK_MAX_SKEW_SECONDS:
        raise InvalidWebhookSignatureError("webhook-tidsstempelet er utløpt")

    prefix, sep, digest_hex = signature_header.strip().partition("=")
    if (
        prefix.lower() != "sha256"
        or not sep
        or len(digest_hex) != 64
        or any(ch not in _HEX_CHARS for ch in digest_hex)
    ):
        raise InvalidWebhookSignatureError("ugyldig signaturformat")
    return sent_at, digest_hex.lower()


def _has_control_char(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def verify_webhook_signature(
    *,
    secret: str,
    sent_at: int,
    digest_hex: str,
    envelope_to: str,
    envelope_from: str,
    raw_body: bytes,
) -> None:
    if _has_control_char(envelope_to) or _has_control_char(envelope_from):
        raise InvalidWebhookSignatureError("ugyldige konvolutt-headere")
    signing_prefix = f"{sent_at}\n{envelope_to.strip().lower()}\n{envelope_from.strip().lower()}\n"
    expected = hmac.new(
        secret.encode("utf-8"),
        signing_prefix.encode("utf-8") + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, digest_hex):
        raise InvalidWebhookSignatureError("ugyldig webhook-signatur")


async def read_bounded_body(request: Request, *, max_bytes: int) -> bytes:
    """Read the request body up to ``max_bytes``, checking Content-Length first."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length.strip())
        except ValueError as error:
            raise InvalidInboundEmailError("ugyldig Content-Length-header") from error
        if declared < 0 or declared > max_bytes:
            raise InvalidInboundEmailError("e-posten overskrider maksgrensen på 26 MB")

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise InvalidInboundEmailError("e-posten overskrider maksgrensen på 26 MB")
        chunks.append(chunk)
    return b"".join(chunks)


async def build_composite_parts(
    db: AsyncSession,
    *,
    company: Any,
    lines: list[CompositeLineRequest] | None,
) -> list[CompositePart] | None:
    """Map API composite line payloads into domain ``CompositePart`` instances."""
    if lines is None:
        return None
    from myntos.domain.timer import project_dimension

    parts: list[CompositePart] = []
    for line in lines:
        _, dim_ids = await project_dimension.resolve_project_dimension_ids(
            db,
            company=company,
            project_id=line.project_id,
            dimension_value_ids=line.dimension_value_ids,
        )
        parts.append(
            CompositePart(
                type_code=line.type_code,
                gross_amount=line.gross_amount,
                tax_code=line.tax_code,
                account_number=line.account_number,
                description=line.description,
                dimension_value_ids=tuple(dim_ids),
            )
        )
    return parts


async def allowed_senders_for(db: AsyncSession, company: Company) -> list[str]:
    if getattr(company, "is_test", False):
        return []
    inbox = await mottak_service.ensure_inbox_address(db, company=company)
    return mottak_service.parse_allowed_senders(inbox.allowed_senders_json)


async def build_company_mail_detail(
    db: AsyncSession,
    *,
    company: Company,
    doc: IncomingMailDocument,
    include_ap_links: bool = True,
) -> IncomingMailDetailResponse:
    """Hydrate sender trust, allowlist, and optional AP voucher links for one mail document."""
    allowed = await allowed_senders_for(db, company)
    members = await mottak_service.verified_member_emails(db, company_id=company.id)
    ap_links: dict[int, int] | None = None
    if include_ap_links:
        ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
            db,
            company=company,
            voucher_pks=[doc.voucher_id] if doc.voucher_id is not None else [],
        )
    return build_mail_detail(
        doc,
        member_emails=members,
        allowed_senders=allowed,
        supplier_invoice_by_voucher=ap_links,
    )


async def build_company_mail_summaries(
    db: AsyncSession,
    *,
    company: Company,
    docs: list[IncomingMailDocument],
    include_ap_links: bool = True,
) -> list[IncomingMailSummaryResponse]:
    """Hydrate sender trust, allowlist, and optional AP voucher links for a list of mail docs."""
    allowed = await allowed_senders_for(db, company)
    members = await mottak_service.verified_member_emails(db, company_id=company.id)
    ap_links: dict[int, int] | None = None
    if include_ap_links:
        ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
            db,
            company=company,
            voucher_pks=[doc.voucher_id for doc in docs if doc.voucher_id is not None],
        )
    return [
        build_mail_summary(
            doc,
            member_emails=members,
            allowed_senders=allowed,
            supplier_invoice_by_voucher=ap_links,
        )
        for doc in docs
    ]


async def schedule_inbound_email_side_effects(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    result: Any,
) -> None:
    """Schedule webhooks, push notifications, and background KI analysis after email intake."""
    if result.company_id is None:
        return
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


async def ingest_and_commit_inbound_email(
    db: AsyncSession,
    storage: Storage,
    request: Request,
    background: BackgroundTasks,
    *,
    raw_mime: bytes,
    envelope_from: str,
    envelope_to: str,
    domain: str,
    max_per_hour: int,
    spam_retention_days: int,
) -> Any:
    """Ingest inbound email, commit atomically before side effects, and clean orphans on abort."""
    uploaded_keys: list[str] = []
    committed = False
    try:
        result = await mottak_service.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_mime,
            envelope_from=envelope_from,
            envelope_to=envelope_to,
            domain=domain,
            max_per_hour=max_per_hour,
            spam_retention_days=spam_retention_days,
            uploaded_keys=uploaded_keys,
        )
        if not db.in_nested_transaction():

            async def _commit_ingest() -> None:
                nonlocal committed
                await db.commit()
                committed = True

            await run_uninterruptible(_commit_ingest())
        else:
            committed = True
    except BaseException:
        if not committed and uploaded_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_keys)
        raise

    await schedule_inbound_email_side_effects(db, request, background, result=result)
    return result


async def upload_and_commit_direct_documents(
    db: AsyncSession,
    storage: Storage,
    request: Request,
    background: BackgroundTasks,
    *,
    company: Company,
    user_email: str,
    user_name: str,
    uploads: list[tuple[str | None, bytes]],
    note: str | None,
) -> list[IncomingMailSummaryResponse]:
    """Upload Mottatt receipts and commit atomically with orphan-blob cleanup on abort."""
    from myntos.core import brand

    settings = get_settings()
    raw_domain = settings.inbound_email_domain.strip().lower()
    upload_domain = (
        "local"
        if (
            not settings.inbound_email_configured
            and brand.is_self_hosted_deployment(settings)
            and raw_domain == "myntos.no"
        )
        else raw_domain
    )
    uploaded_keys: list[str] = []
    committed = False
    try:
        docs = await mottak_service.upload_mail_documents(
            db,
            storage,
            company=company,
            files=uploads,
            uploader_email=user_email,
            uploader_name=user_name,
            domain=upload_domain,
            note=note,
            uploaded_keys=uploaded_keys,
        )
        summaries = await build_company_mail_summaries(
            db, company=company, docs=docs, include_ap_links=False
        )
        doc_ids = [doc.id for doc in docs]

        # Commit the uploaded rows strictly BEFORE calling webhook/auto-KI
        # schedulers (which commit internally), so a failure or cancellation in
        # a scheduler can NEVER trigger orphan-blob cleanup on committed blobs.
        if not db.in_nested_transaction():

            async def _commit_upload() -> None:
                nonlocal committed
                await db.commit()
                committed = True

            await run_uninterruptible(_commit_upload())
        else:
            committed = True
    except BaseException:
        if not committed and uploaded_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_keys)
        raise

    for doc_id in doc_ids:
        await webhook_service.schedule_event(
            db,
            request,
            background,
            company_id=company.id,
            event_type="innkommende.mottatt",
            resource_type="incoming_document",
            resource_id=doc_id,
        )
    if not getattr(company, "is_test", False):
        await mottak_auto_ki.schedule_mottak_auto_analysis(
            db,
            request,
            background,
            company_id=company.id,
            mail_ids=doc_ids,
        )
    return summaries


async def book_and_commit_mail_document(
    db: AsyncSession,
    storage: Storage,
    *,
    company: Company,
    mail_id: int,
    payload: BookIncomingMailRequest,
    resolved_dims: list[int],
    resolved_lines: list[CompositePart] | None,
    user_id: int,
    agent_key_id: int | None,
) -> IncomingMailDetailResponse:
    """Book an inbox document, commit atomically via ``run_uninterruptible``, and build detail."""
    uploaded_keys: list[str] = []
    committed = False
    try:
        doc, _ = await mottak_service.book_mail_document(
            db,
            storage,
            company=company,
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
            paid_privately=payload.paid_privately,
            paid_by_role=payload.paid_by_role,
            paid_by_name=payload.paid_by_name,
            invoice_number=payload.invoice_number,
            due_date=payload.due_date,
            payment_reference=payload.payment_reference,
            supplier_bank_account=payload.supplier_bank_account,
            is_credit_note=payload.is_credit_note,
            allow_duplicate=payload.allow_duplicate,
            extra_mail_ids=payload.extra_mail_ids,
            created_by_user_id=user_id,
            created_via_agent_key_id=agent_key_id,
            uploaded_keys=uploaded_keys,
        )
        if not db.in_nested_transaction():

            async def _commit_booking() -> None:
                nonlocal committed
                await db.commit()
                committed = True

            await run_uninterruptible(_commit_booking())
        else:
            committed = True
    except BaseException:
        if not committed and uploaded_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_keys)
        raise

    return await build_company_mail_detail(db, company=company, doc=doc, include_ap_links=True)


async def attach_and_commit_mail_documents(
    db: AsyncSession,
    storage: Storage,
    *,
    company: Company,
    payload: AttachInboxDocumentsRequest,
    user_id: int,
) -> AttachInboxDocumentsResponse:
    """Attach inbox documents onto an existing voucher with atomic commit & orphan cleanup."""
    uploaded_keys: list[str] = []
    committed = False
    try:
        voucher, attached = await mottak_service.attach_mail_documents_to_voucher(
            db,
            storage,
            company=company,
            voucher_id=payload.voucher_id,
            mail_ids=payload.mail_ids,
            uploaded_by_user_id=user_id,
            uploaded_keys=uploaded_keys,
        )
        if not db.in_nested_transaction():

            async def _commit_attach() -> None:
                nonlocal committed
                await db.commit()
                committed = True

            await run_uninterruptible(_commit_attach())
        else:
            committed = True
    except BaseException:
        if not committed and uploaded_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_keys)
        raise

    items = await build_company_mail_summaries(
        db, company=company, docs=attached, include_ap_links=True
    )
    return AttachInboxDocumentsResponse(
        voucher_id=voucher.id,
        voucher_no=voucher.transaction_id,
        attached_count=len(attached),
        items=items,
    )
