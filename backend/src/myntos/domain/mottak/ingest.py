"""Inbound email ingestion, trust-tier anti-spam enforcement, and direct file uploads."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc, utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.identity import pitr_ledger
from myntos.domain.identity.models import CompanyMembership, User
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import duplicates as mottak_duplicates
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import hints as mottak_hints
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak.allocation import ensure_inbox_address
from myntos.domain.mottak.errors import (
    InboundEmailRateLimitedError,
    MailDocumentInvalidError,
)
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
    SenderPolicy,
)
from myntos.domain.mottak.trust import has_positive_sender_auth
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

MAX_DIRECT_UPLOAD_FILES = 10
# Cap raw .eml archival on quarantined Søppelpost to prevent 25 MiB padded
# spam emails from amplifying R2 storage (300 rows x 26 MiB = 7.8 GiB).
_MAX_SPAM_RAW_EML_BYTES = 1 * 1024 * 1024


@dataclass(frozen=True)
class IngestResult:
    outcome: str  # "accepted" | "ignored" | "rejected"
    stored: int
    skipped_attachments: int = 0
    dropped_attachments: int = 0
    dropped_attachment_names: tuple[str, ...] = ()
    warning: str | None = None
    reason: str | None = None
    company_id: int | None = None
    document_ids: tuple[int, ...] = ()
    auto_analyze_document_ids: tuple[int, ...] = ()


def parse_allowed_senders(raw_json: str) -> list[str]:
    try:
        loaded = json.loads(raw_json)
    except ValueError:
        logger.exception("Corrupted allowed_senders_json in inbox settings")
        return []
    if not isinstance(loaded, list):
        return []
    return [str(item).strip().lower() for item in loaded if isinstance(item, str) and item.strip()]


async def verified_member_emails(db: AsyncSession, *, company_id: int) -> frozenset[str]:
    """Lowercased verified email addresses of active members on ``company_id``."""
    rows = await db.scalars(
        select(User.email)
        .join(CompanyMembership, CompanyMembership.user_id == User.id)
        .where(
            CompanyMembership.company_id == company_id,
            User.is_active.is_(True),
            User.email.is_not(None),
            User.email_verified_at.is_not(None),
        )
    )
    return frozenset(str(addr).strip().lower() for addr in rows if addr)


def is_bulk_import_active(inbox: CompanyInboxAddress, *, now: datetime | None = None) -> bool:
    """True while the company's temporary hourly-limit override window is active."""
    until = inbox.bulk_import_until
    if until is None:
        return False
    return as_utc(until) > as_utc(now or utc_now())


async def _check_hourly_email_limit(
    db: AsyncSession,
    *,
    company_id: int,
    max_per_hour: int,
    since: datetime,
) -> None:
    """Enforce the non-spam inbound email hourly cap (excludes Søppelpost and direct uploads)."""
    if max_per_hour <= 0:
        return
    recent_messages = await db.scalar(
        select(func.count(func.distinct(IncomingMailDocument.message_id))).where(
            IncomingMailDocument.company_id == company_id,
            IncomingMailDocument.source_kind == MailDocumentSource.EPOST.value,
            IncomingMailDocument.status != MailDocumentStatus.SPAM,
            IncomingMailDocument.received_at >= since,
        )
    )
    if int(recent_messages or 0) >= max_per_hour:
        raise InboundEmailRateLimitedError(
            "innboksen har mottatt for mange e-poster den siste timen. "
            "Prøv igjen senere, slå på midlertidig masseimport, eller last opp bilag direkte"
        )


async def annotate_duplicate_on_doc(
    db: AsyncSession,
    *,
    company: Company,
    doc: IncomingMailDocument,
    now: datetime | None = None,
) -> None:
    """Populate ``possible_duplicate_*`` on an already-persisted Mottatt row if matched."""
    if doc.possible_duplicate_reason is not None:
        return
    match = await mottak_duplicates.find_possible_duplicate(
        db,
        company=company,
        sha256=doc.sha256,
        body_fingerprint=doc.body_fingerprint if doc.rendered_from_body else None,
        hint_vendor=doc.hint_vendor,
        hint_invoice_number=doc.hint_invoice_number,
        hint_gross_amount=doc.hint_gross_amount,
        hint_date=doc.hint_date,
        exclude_mail_id=doc.id,
        now=now,
    )
    if match is not None:
        doc.possible_duplicate_of_mail_id = match.mail_id
        doc.possible_duplicate_of_voucher_id = match.voucher_id
        doc.possible_duplicate_reason = match.reason


async def ingest_inbound_email(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    raw_mime: bytes,
    envelope_from: str,
    envelope_to: str,
    domain: str,
    max_per_hour: int,
    spam_retention_days: int = mottak_spam.DEFAULT_SPAM_RETENTION_DAYS,
    spam_max_items: int = mottak_spam.DEFAULT_SPAM_MAX_ITEMS,
    spam_max_per_hour: int = mottak_spam.DEFAULT_SPAM_MAX_PER_HOUR,
    spoof_max_per_hour: int = mottak_spam.DEFAULT_SPOOF_MAX_PER_HOUR,
    unknown_bytes_per_hour: int = mottak_spam.DEFAULT_UNKNOWN_BYTES_PER_HOUR,
    uploaded_keys: list[str] | None = None,
) -> IngestResult:
    """Validate, authorise, parse and store attachments (or rendered email body) from one email."""
    local_part = address_rules.extract_local_part(envelope_to, domain)
    if local_part is None or local_part in address_rules.RESERVED_LOCAL_PARTS:
        return IngestResult(outcome="ignored", stored=0, reason="unknown_domain_or_recipient")

    row = (
        await db.execute(
            select(CompanyInboxAddress, Company)
            .join(Company, Company.id == CompanyInboxAddress.company_id)
            .where(CompanyInboxAddress.local_part == local_part)
        )
    ).first()
    if row is None:
        return IngestResult(outcome="ignored", stored=0, reason="unknown_recipient")

    inbox, company = row
    if company.closed_at is not None or getattr(company, "is_test", False) or not inbox.enabled:
        logger.info(
            "Inbound email rejected for company %s: outcome=rejected reason=inbox_disabled",
            company.id,
        )
        return IngestResult(outcome="rejected", stored=0, reason="inbox_disabled")

    await release_db_before_io(db)
    parsed = await asyncio.to_thread(
        email_parser.parse_inbound_email, raw_mime, envelope_from=envelope_from
    )

    members = await verified_member_emails(db, company_id=company.id)
    allowed = parse_allowed_senders(inbox.allowed_senders_json)
    sender_lower = parsed.sender_email.lower()
    recognised = sender_lower in members or address_rules.sender_matches_allowlist(
        sender_lower, allowed
    )
    auth_ok = parsed.has_header_from and has_positive_sender_auth(
        sender_email=parsed.sender_email,
        envelope_from=parsed.envelope_from,
        spf_result=parsed.spf_result,
        dkim_result=parsed.dkim_result,
        dmarc_result=parsed.dmarc_result,
        dkim_aligned=parsed.dkim_aligned,
    )
    is_confirmed_sender = recognised and auth_ok
    is_hard_spoof = (not is_confirmed_sender) and (
        (parsed.dmarc_result or "").lower() == "fail"
        or (parsed.spf_result or "").lower() == "fail"
        or (parsed.dkim_result or "").lower() == "fail"
    )

    now = utc_now()
    since = now - timedelta(hours=1)
    bulk_active = is_bulk_import_active(inbox, now=now)
    canonical_recipient = address_rules.format_inbox_address(inbox.local_part, domain)

    existing_indices = set(
        await db.scalars(
            select(IncomingMailDocument.attachment_index).where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.message_id == parsed.message_id,
            )
        )
    )

    rendered_from_body = False
    body_fingerprint: str | None = None
    target_status = MailDocumentStatus.NY
    spam_expires_at: datetime | None = None
    outcome_reason: str | None = None
    attachments_to_store: tuple[email_parser.ParsedAttachment, ...] = parsed.attachments

    if parsed.attachments:
        # Strict allowlist policy for file attachments: reject unknown or
        # unauthenticated senders BEFORE writing untrusted binaries to storage.
        if inbox.sender_policy is SenderPolicy.KUN_GODKJENTE and not is_confirmed_sender:
            logger.info(
                "Inbound email rejected for company %s: outcome=rejected reason=sender_not_allowed",
                company.id,
            )
            return IngestResult(outcome="rejected", stored=0, reason="sender_not_allowed")

        # Only treat as an idempotent retry when EVERY attachment index is already
        # persisted. Reusing an existing Message-ID to smuggle additional indices
        # (e.g. a 1-attachment or spam seed followed by 9 new PDFs) must never
        # bypass hourly, spoof, or unknown-bytes caps.
        new_attachments = [a for a in parsed.attachments if a.index not in existing_indices]
        if new_attachments:
            if is_hard_spoof and not bulk_active and spoof_max_per_hour > 0:
                spoof_count = await mottak_spam.count_recent_spoof_from_sender(
                    db, company_id=company.id, sender_email=parsed.sender_email, since=since
                )
                company_spoof_count = await mottak_spam.count_recent_spoof_for_company(
                    db, company_id=company.id, since=since
                )
                if spoof_count >= spoof_max_per_hour or company_spoof_count >= (
                    spoof_max_per_hour * 3
                ):
                    logger.info(
                        "Inbound email rejected for company %s: outcome=rejected "
                        "reason=spoof_rate_limited",
                        company.id,
                    )
                    return IngestResult(
                        outcome="rejected",
                        stored=0,
                        reason="spoof_rate_limited",
                        company_id=company.id,
                    )
            if not bulk_active:
                await _check_hourly_email_limit(
                    db, company_id=company.id, max_per_hour=max_per_hour, since=since
                )
                if not is_confirmed_sender and max_per_hour > 0:
                    unknown_msg_cap = max(25, max_per_hour // 5)
                    recent_unknown_msgs = await mottak_spam.count_recent_unknown_attachment_emails(
                        db,
                        company_id=company.id,
                        known_members=members,
                        allowed_rules=allowed,
                        since=since,
                    )
                    if recent_unknown_msgs >= unknown_msg_cap:
                        raise InboundEmailRateLimitedError(
                            "for mange e-poster med vedlegg fra ukjente avsendere den siste timen. "
                            "Godkjenn avsenderen, slå på midlertidig masseimport, "
                            "eller last opp bilag direkte i Innboks"
                        )
                if not is_confirmed_sender and unknown_bytes_per_hour > 0:
                    incoming_bytes = sum(len(att.content) for att in new_attachments)
                    recent_unknown = await mottak_spam.sum_recent_unknown_attachment_bytes(
                        db,
                        company_id=company.id,
                        known_members=members,
                        allowed_rules=allowed,
                        since=since,
                    )
                    if recent_unknown + incoming_bytes > unknown_bytes_per_hour:
                        raise InboundEmailRateLimitedError(
                            "for mye ukjente vedlegg den siste timen. "
                            "Godkjenn avsenderen, slå på midlertidig masseimport, "
                            "eller last opp bilag direkte i Innboks"
                        )
    else:
        # No validated PDF/image attachment: render HTML/plain-text body receipts
        # to A4 PDF unless the message is an automated bounce/OOO or empty.
        # `readable_body` is already extracted inside `parse_inbound_email` (off
        # the asyncio event loop); only fall back to computing it off-thread if
        # a caller constructed `ParsedEmail` directly in tests.
        readable_body = parsed.readable_body
        if not readable_body and (parsed.body_html or parsed.body_text):
            readable_body = await asyncio.to_thread(
                email_pdf.extract_readable_body_text,
                body_html=parsed.body_html,
                body_text=parsed.body_text,
            )
        if parsed.is_automated_bounce or not readable_body:
            logger.info(
                "Inbound email ignored for company %s: outcome=ignored skipped=%d "
                "reason=no_supported_attachments",
                company.id,
                parsed.skipped_attachments,
            )
            return IngestResult(
                outcome="ignored",
                stored=0,
                skipped_attachments=parsed.skipped_attachments,
                reason="no_supported_attachments",
            )

        body_fingerprint = mottak_duplicates.compute_body_fingerprint(
            subject=parsed.subject, body_text=readable_body
        )

        if is_confirmed_sender:
            target_status = MailDocumentStatus.NY
            outcome_reason = "rendered_from_body"
        else:
            # Option A + 30-day Spam inbox: unconfirmed HTML/text-only emails
            # (under both alle_med_varsel and kun_godkjente) are isolated in
            # Søppelpost and NEVER consume the confirmed-sender hourly budget.
            target_status = MailDocumentStatus.SPAM
            spam_expires_at = now + timedelta(days=max(1, spam_retention_days))
            outcome_reason = "quarantined_as_spam"

        # Idempotent retry of a body-rendered email (only index 0 exists): return
        # immediately without triggering rate limits or re-rendering the PDF.
        if 0 in existing_indices:
            return IngestResult(
                outcome="accepted",
                stored=0,
                skipped_attachments=parsed.skipped_attachments,
                reason=outcome_reason,
                company_id=company.id,
            )

        if is_confirmed_sender:
            if not bulk_active:
                await _check_hourly_email_limit(
                    db, company_id=company.id, max_per_hour=max_per_hour, since=since
                )
        else:
            effective_spam_limit = spam_max_per_hour if max_per_hour > 0 else 0
            if effective_spam_limit > 0:
                recent_spam = await mottak_spam.count_recent_spam(
                    db, company_id=company.id, since=since
                )
                if recent_spam >= effective_spam_limit:
                    logger.info(
                        "Inbound spam rejected for company %s: outcome=rejected "
                        "reason=spam_rate_limited",
                        company.id,
                    )
                    return IngestResult(
                        outcome="rejected",
                        stored=0,
                        reason="spam_rate_limited",
                        company_id=company.id,
                    )
            if is_hard_spoof and spoof_max_per_hour > 0:
                spoof_count = await mottak_spam.count_recent_spoof_from_sender(
                    db, company_id=company.id, sender_email=parsed.sender_email, since=since
                )
                company_spoof_count = await mottak_spam.count_recent_spoof_for_company(
                    db, company_id=company.id, since=since
                )
                if spoof_count >= spoof_max_per_hour or company_spoof_count >= (
                    spoof_max_per_hour * 3
                ):
                    logger.info(
                        "Inbound spam rejected for company %s: outcome=rejected "
                        "reason=spoof_rate_limited",
                        company.id,
                    )
                    return IngestResult(
                        outcome="rejected",
                        stored=0,
                        reason="spoof_rate_limited",
                        company_id=company.id,
                    )
            dup_spam = await mottak_duplicates.find_duplicate_in_spam(
                db,
                company_id=company.id,
                body_fingerprint=body_fingerprint,
                sender_email=parsed.sender_email,
                subject=parsed.subject,
                body_excerpt=parsed.body_excerpt,
            )
            if dup_spam is not None:
                logger.info(
                    "Inbound spam collapsed for company %s: outcome=ignored reason=duplicate_spam",
                    company.id,
                )
                return IngestResult(
                    outcome="ignored",
                    stored=0,
                    skipped_attachments=parsed.skipped_attachments,
                    reason="duplicate_spam",
                    company_id=company.id,
                )

        is_spam = target_status is MailDocumentStatus.SPAM
        await release_db_before_io(db)
        pdf_bytes = await asyncio.to_thread(
            email_pdf.render_email_body_pdf,
            sender_email=parsed.sender_email,
            sender_name=parsed.sender_name,
            envelope_from=parsed.envelope_from,
            reply_to=parsed.reply_to,
            recipient_address=canonical_recipient,
            subject=parsed.subject,
            sent_at=parsed.sent_at,
            received_at=now,
            spf_result=parsed.spf_result,
            dkim_result=parsed.dkim_result,
            dmarc_result=parsed.dmarc_result,
            raw_sha256=parsed.raw_sha256,
            # Skip untrusted HTML/inline-image decoding subprocesses on spam;
            # render the extracted plain-text body only while preserving raw .eml.
            body_text=readable_body if is_spam else parsed.body_text,
            body_html=None if is_spam else parsed.body_html,
            inline_images=() if is_spam else parsed.inline_images,
        )
        attachments_to_store = (
            email_parser.ParsedAttachment(
                index=0,
                filename=email_pdf.filename_for_email_body(parsed.subject),
                content_type="application/pdf",
                content=pdf_bytes,
                sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            ),
        )
        rendered_from_body = True

    dropped_notice = email_parser.format_dropped_attachments_notice(
        parsed.dropped_attachment_names,
        dropped_count=parsed.dropped_attachment_count,
    )
    stored_body_excerpt = email_parser.append_dropped_attachments_notice(
        parsed.body_excerpt, dropped_notice
    )

    pending_attachments = [a for a in attachments_to_store if a.index not in existing_indices]
    stored = 0
    stored_ids: list[int] = []
    saved_keys: list[str] = []
    dup_orphan_keys: list[str] = []

    # Phase 1: run subprocess hint extraction + R2 uploads completely OUTSIDE DB writes.
    prepared_items: list[
        tuple[email_parser.ParsedAttachment, mottak_hints.ExtractedReceiptHints, str, str | None]
    ] = []
    if pending_attachments:
        await release_db_before_io(db)
    try:
        for attachment in pending_attachments:
            if target_status is MailDocumentStatus.SPAM:
                # Never spawn pypdf hint-extraction child processes on quarantined spam.
                extracted = mottak_hints.ExtractedReceiptHints()
            else:
                extracted = await mottak_hints.extract_hints_for_document(
                    content=attachment.content,
                    content_type=attachment.content_type,
                    filename=attachment.filename,
                    subject=parsed.subject,
                    body_excerpt=parsed.body_excerpt,
                    sender_name=parsed.sender_name,
                    own_orgnr=company.orgnr,
                    today=now.date(),
                )
            key = await storage.save(
                content=attachment.content,
                filename=attachment.filename,
                content_type=attachment.content_type,
            )
            saved_keys.append(key)
            raw_eml_key: str | None = None
            archive_raw_eml = rendered_from_body and (
                target_status is not MailDocumentStatus.SPAM
                or len(raw_mime) <= _MAX_SPAM_RAW_EML_BYTES
            )
            if archive_raw_eml:
                raw_eml_key = await storage.save(
                    content=raw_mime,
                    filename=f"epost-{parsed.raw_sha256[:12]}.eml",
                    content_type="message/rfc822",
                )
                saved_keys.append(raw_eml_key)
            prepared_items.append((attachment, extracted, key, raw_eml_key))

        # Phase 2: DB duplicate checks + row inserts with zero subprocess/R2 I/O inside.
        for attachment, extracted, key, raw_eml_key in prepared_items:
            dup_match: mottak_duplicates.DuplicateMatch | None = None
            if target_status is MailDocumentStatus.NY:
                dup_match = await mottak_duplicates.find_possible_duplicate(
                    db,
                    company=company,
                    sha256=attachment.sha256,
                    body_fingerprint=body_fingerprint if rendered_from_body else None,
                    hint_vendor=extracted.vendor,
                    hint_invoice_number=extracted.invoice_number,
                    hint_gross_amount=extracted.gross_amount,
                    hint_date=extracted.doc_date,
                    now=now,
                )
            doc = IncomingMailDocument(
                company_id=company.id,
                source_kind=MailDocumentSource.EPOST.value,
                message_id=parsed.message_id,
                attachment_index=attachment.index,
                sender_email=parsed.sender_email,
                sender_name=parsed.sender_name,
                envelope_from=parsed.envelope_from,
                reply_to=parsed.reply_to,
                recipient_address=canonical_recipient,
                subject=parsed.subject,
                body_excerpt=stored_body_excerpt,
                spf_result=parsed.spf_result,
                dkim_result=parsed.dkim_result,
                dmarc_result=parsed.dmarc_result,
                filename=attachment.filename,
                content_type=attachment.content_type,
                byte_size=len(attachment.content),
                sha256=attachment.sha256,
                storage_key=key,
                rendered_from_body=rendered_from_body,
                sent_at=parsed.sent_at,
                raw_eml_storage_key=raw_eml_key,
                raw_eml_sha256=parsed.raw_sha256 if rendered_from_body else None,
                body_fingerprint=body_fingerprint if rendered_from_body else None,
                possible_duplicate_of_mail_id=dup_match.mail_id if dup_match else None,
                possible_duplicate_of_voucher_id=dup_match.voucher_id if dup_match else None,
                possible_duplicate_reason=dup_match.reason if dup_match else None,
                hint_gross_amount=extracted.gross_amount,
                hint_date=extracted.doc_date,
                hint_vendor=extracted.vendor,
                hint_invoice_number=extracted.invoice_number,
                hint_kid=extracted.kid,
                hint_is_credit_note=extracted.is_credit_note,
                status=target_status,
                received_at=now,
                spam_expires_at=spam_expires_at,
            )
            try:
                async with db.begin_nested():
                    db.add(doc)
                    await db.flush()
            except IntegrityError:
                # Concurrent duplicate delivery of (company_id, message_id, attachment_index):
                # defer orphan deletion until after commit (or immediately if no writes exist)
                # so R2 DELETE never runs while an active DB transaction is open.
                for orphan_key in (key, raw_eml_key):
                    if orphan_key:
                        if orphan_key in saved_keys:
                            saved_keys.remove(orphan_key)
                        dup_orphan_keys.append(orphan_key)
                continue
            stored += 1
            # Only emit webhooks and push notifications for items landing in Mottatt (ny),
            # never for unconfirmed HTML-only emails quarantined in Søppelpost.
            if target_status is MailDocumentStatus.NY:
                stored_ids.append(doc.id)

        if stored > 0 and target_status is MailDocumentStatus.SPAM:
            await mottak_spam.enforce_spam_ring_buffer(
                db, storage, company_id=company.id, max_items=spam_max_items
            )

        if stored > 0:
            await db.flush()
    except BaseException:
        # Roll back strictly BEFORE deleting uploaded blobs so zero DB locks or
        # aborted transactions remain open across R2 DELETE calls.
        await bilag_service.cleanup_orphan_blobs(db, storage, [*saved_keys, *dup_orphan_keys])
        raise

    if uploaded_keys is not None and saved_keys:
        uploaded_keys.extend(saved_keys)

    if dup_orphan_keys:
        keys_to_delete = tuple(dup_orphan_keys)
        if stored == 0 and await release_db_before_io(db):
            for orphan_key in keys_to_delete:
                try:
                    await storage.delete(orphan_key)
                except Exception:
                    logger.warning(
                        "Could not clean up duplicate Mottatt blob %s", orphan_key, exc_info=True
                    )
        else:
            if uploaded_keys is not None:
                uploaded_keys.extend(keys_to_delete)

            async def _delete_dup_blobs() -> None:
                for orphan_key in keys_to_delete:
                    try:
                        await storage.delete(orphan_key)
                    except Exception:
                        logger.warning(
                            "Could not clean up duplicate Mottatt blob %s",
                            orphan_key,
                            exc_info=True,
                        )

            pitr_ledger.schedule_post_commit(db, _delete_dup_blobs)
    logger.info(
        "Inbound email processed for company %s: outcome=accepted stored=%d skipped=%d reason=%s",
        company.id,
        stored,
        parsed.skipped_attachments,
        outcome_reason or "attachments",
    )
    return IngestResult(
        outcome="accepted",
        stored=stored,
        skipped_attachments=parsed.skipped_attachments,
        dropped_attachments=parsed.dropped_attachment_count,
        dropped_attachment_names=parsed.dropped_attachment_names,
        warning=dropped_notice,
        reason=outcome_reason,
        company_id=company.id,
        document_ids=tuple(stored_ids),
        # Only run automatic background KI analysis for confirmed senders so
        # unauthenticated internet senders cannot burn quota or pre-poison hints.
        auto_analyze_document_ids=tuple(stored_ids) if is_confirmed_sender else (),
    )


async def upload_mail_documents(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    files: Sequence[tuple[str | None, bytes]],
    uploader_email: str | None,
    uploader_name: str | None,
    domain: str,
    note: str | None = None,
    uploaded_keys: list[str] | None = None,
) -> list[IncomingMailDocument]:
    """Validate, extract local hints, and store 1-10 directly uploaded receipts in Mottatt.

    Every file is magic-byte validated via :func:`bilag_service.validate_document`
    BEFORE any blob is written to storage or any row is inserted, so a batch with
    one invalid file stores nothing. Uploaded items carry ``source_kind="opplasting"``
    and participate identically in ``Mottatt`` and ``Bankavstemming`` matching.
    """
    if not files:
        raise MailDocumentInvalidError("velg minst en fil å laste opp til Innboks")
    if len(files) > MAX_DIRECT_UPLOAD_FILES:
        raise MailDocumentInvalidError(
            f"du kan laste opp høyst {MAX_DIRECT_UPLOAD_FILES} filer samtidig til Innboks"
        )

    cleaned_note = email_parser._clean_single_line(note, limit=255)
    prepared: list[tuple[str, str, bytes, str]] = []
    for raw_name, content in files:
        content_type = bilag_service.validate_document(content)
        display_name = bilag_service.sanitise_filename(
            (raw_name or "").strip(), content_type=content_type
        )
        digest = hashlib.sha256(content).hexdigest()
        prepared.append((display_name, content_type, content, digest))

    is_test_company = bool(getattr(company, "is_test", False))
    own_orgnr = company.orgnr
    now = utc_now()
    batch_message_id = f"upload:{uuid.uuid4().hex}"
    sender_addr = (
        email_parser._clean_single_line(uploader_email, limit=320).lower()
        or "opplasting@myntos.local"
    )
    sender_display = email_parser._clean_single_line(uploader_name, limit=255) or None

    saved_keys: list[str] = []
    created: list[IncomingMailDocument] = []
    # Phase 1: run PDF hint extraction + R2 uploads BEFORE any DB writes (including
    # ensure_inbox_address allocation) so the DB connection is cleanly released.
    await release_db_before_io(db)
    uploaded_items: list[
        tuple[int, str, str, bytes, str, mottak_hints.ExtractedReceiptHints, str]
    ] = []
    try:
        for index, (display_name, content_type, content, digest) in enumerate(prepared):
            extracted = await mottak_hints.extract_hints_for_document(
                content=content,
                content_type=content_type,
                filename=display_name,
                subject=cleaned_note,
                body_excerpt=None,
                sender_name=None,
                own_orgnr=own_orgnr,
                today=now.date(),
            )
            key = await storage.save(
                content=content,
                filename=display_name,
                content_type=content_type,
            )
            saved_keys.append(key)
            if uploaded_keys is not None:
                uploaded_keys.append(key)
            uploaded_items.append(
                (index, display_name, content_type, content, digest, extracted, key)
            )

        # Phase 2: allocate inbox address if needed + DB duplicate checks + inserts
        # with zero subprocess/R2 I/O inside.
        if is_test_company:
            canonical_recipient = "testforetak@local.invalid"
        else:
            inbox = await ensure_inbox_address(db, company=company)
            canonical_recipient = address_rules.format_inbox_address(inbox.local_part, domain)
        for index, display_name, content_type, content, digest, extracted, key in uploaded_items:
            dup_match = await mottak_duplicates.find_possible_duplicate(
                db,
                company=company,
                sha256=digest,
                body_fingerprint=None,
                hint_vendor=extracted.vendor,
                hint_invoice_number=extracted.invoice_number,
                hint_gross_amount=extracted.gross_amount,
                hint_date=extracted.doc_date,
                now=now,
            )
            subject = cleaned_note or extracted.vendor or display_name
            doc = IncomingMailDocument(
                company_id=company.id,
                source_kind=MailDocumentSource.OPPLASTING.value,
                message_id=batch_message_id,
                attachment_index=index,
                sender_email=sender_addr,
                sender_name=sender_display,
                envelope_from=sender_addr,
                reply_to=None,
                recipient_address=canonical_recipient,
                subject=subject[:500],
                body_excerpt=None,
                spf_result=None,
                dkim_result=None,
                dmarc_result=None,
                filename=display_name,
                content_type=content_type,
                byte_size=len(content),
                sha256=digest,
                storage_key=key,
                possible_duplicate_of_mail_id=dup_match.mail_id if dup_match else None,
                possible_duplicate_of_voucher_id=dup_match.voucher_id if dup_match else None,
                possible_duplicate_reason=dup_match.reason if dup_match else None,
                hint_gross_amount=extracted.gross_amount,
                hint_date=extracted.doc_date,
                hint_vendor=extracted.vendor,
                hint_invoice_number=extracted.invoice_number,
                hint_kid=extracted.kid,
                hint_is_credit_note=extracted.is_credit_note,
                status=MailDocumentStatus.NY,
                received_at=now,
            )
            db.add(doc)
            await db.flush()
            created.append(doc)
    except BaseException:
        if saved_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, saved_keys)
            if uploaded_keys is not None:
                cleaned_set = set(saved_keys)
                uploaded_keys[:] = [k for k in uploaded_keys if k not in cleaned_set]
        raise

    return created
