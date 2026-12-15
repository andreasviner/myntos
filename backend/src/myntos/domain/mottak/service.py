"""Service layer for company email inbox addresses, sender security, and booking."""

from __future__ import annotations

import asyncio
import enum
import hashlib
import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.i18n import current_language
from myntos.domain.bilag import service as bilag_service
from myntos.domain.identity.models import CompanyMembership, User
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import hints as mottak_hints
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak.allocation import ensure_inbox_address as ensure_inbox_address
from myntos.domain.mottak.errors import (
    InboundEmailRateLimitedError,
    InvalidAllowedSenderError,
    MailDocumentAlreadyBookedError,
    MailDocumentDismissedError,
    MailDocumentInvalidError,
    MailDocumentNotFoundError,
)
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
    SenderPolicy,
)
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

MAX_ALLOWED_SENDERS = 200
MAX_DIRECT_UPLOAD_FILES = 10


class SenderTrust(enum.StrEnum):
    """Security classification displayed alongside every received email or uploaded item."""

    # Uploaded directly inside Myntos by an authenticated company member (or key).
    EGEN_OPPLASTING = "egen_opplasting"
    # Sender is a verified member of this company and passed auth checks.
    EGEN_BRUKER = "egen_bruker"
    # Sender matches the company's approved-sender allowlist and passed auth checks.
    GODKJENT = "godkjent"
    # Sender is not recognised as a member or approved sender (no spoof signal).
    UKJENT = "ukjent"
    # Auth failure (SPF/DKIM/DMARC fail) or spoof/redirect signal (From vs
    # Envelope/Reply-To mismatch). Always escalates to warning even if the
    # claimed From address looks familiar.
    ADVARSEL = "advarsel"


@dataclass(frozen=True)
class SenderAssessment:
    trust: SenderTrust
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class IngestResult:
    outcome: str  # "accepted" | "ignored" | "rejected"
    stored: int
    skipped_attachments: int = 0
    reason: str | None = None
    company_id: int | None = None
    document_ids: tuple[int, ...] = ()


def parse_allowed_senders(raw_json: str) -> list[str]:
    try:
        loaded = json.loads(raw_json)
    except ValueError:
        logger.exception("Corrupted allowed_senders_json in inbox settings")
        return []
    if not isinstance(loaded, list):
        return []
    return [str(item).strip().lower() for item in loaded if isinstance(item, str) and item.strip()]


async def update_inbox_settings(
    db: AsyncSession,
    *,
    company: Company,
    enabled: bool | None = None,
    sender_policy: SenderPolicy | None = None,
    allowed_senders: Sequence[str] | None = None,
) -> CompanyInboxAddress:
    """Update the company's email intake switch, sender policy, and allowlist."""
    inbox = await ensure_inbox_address(db, company=company)
    if enabled is not None:
        inbox.enabled = enabled
    if sender_policy is not None:
        inbox.sender_policy = sender_policy
    if allowed_senders is not None:
        normalised: list[str] = []
        seen: set[str] = set()
        for raw in allowed_senders:
            cleaned = address_rules.normalise_allowed_sender(raw)
            if cleaned not in seen:
                seen.add(cleaned)
                normalised.append(cleaned)
        if len(normalised) > MAX_ALLOWED_SENDERS:
            raise InvalidAllowedSenderError(
                f"du kan lagre maks {MAX_ALLOWED_SENDERS} godkjente avsendere"
            )
        inbox.allowed_senders_json = json.dumps(normalised)
    await db.flush()
    return inbox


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


def has_positive_sender_auth(
    *,
    sender_email: str,
    envelope_from: str,
    spf_result: str | None,
    dkim_result: str | None,
    dmarc_result: str | None,
    dkim_aligned: bool = False,
) -> bool:
    """Whether the message carries positive, domain-aligned sender authentication.

    Fail-closed: missing, ``none``, or ``neutral`` results never count as passed.
    Requires either ``dmarc=pass`` (with no SPF/DKIM failure), or when DMARC is
    absent/``none``, domain alignment between ``From`` and SMTP ``MAIL FROM``
    combined with ``spf=pass`` (or domain-aligned ``dkim=pass``).
    """
    if dmarc_result == "fail" or spf_result in ("fail", "softfail") or dkim_result == "fail":
        return False
    if dmarc_result == "pass":
        return True
    if dmarc_result not in (None, "none"):
        return False
    from_domain = address_rules.email_domain(sender_email.strip().lower())
    env_domain = address_rules.email_domain(envelope_from.strip().lower())
    if not (from_domain and env_domain and from_domain == env_domain):
        return False
    return spf_result == "pass" or (dkim_result == "pass" and dkim_aligned)


def evaluate_sender_trust(
    *,
    sender_email: str,
    envelope_from: str,
    reply_to: str | None,
    spf_result: str | None,
    dkim_result: str | None,
    dmarc_result: str | None,
    member_emails: frozenset[str],
    allowed_senders: Sequence[str],
    dkim_aligned: bool = False,
    source_kind: str = MailDocumentSource.EPOST.value,
) -> SenderAssessment:
    """Classify sender trustworthiness and list concrete security warnings."""
    if source_kind == MailDocumentSource.OPPLASTING.value:
        # Directly uploaded by an authenticated member of this company inside Myntos:
        # SMTP SPF/DKIM/DMARC checks do not apply and must never emit fake warnings.
        return SenderAssessment(trust=SenderTrust.EGEN_OPPLASTING, warnings=())
    is_en = current_language() == "en"
    normalised_from = sender_email.strip().lower()
    normalised_env = envelope_from.strip().lower()
    normalised_reply = reply_to.strip().lower() if reply_to else None

    warnings: list[str] = []
    auth_failed = False

    if dmarc_result == "fail":
        auth_failed = True
        warnings.append(
            "DMARC failed: the email may have been sent by someone impersonating the sender"
            if is_en
            else "DMARC feilet: e-posten kan være sendt av noen som utgir seg for å være avsenderen"
        )
    if spf_result in ("fail", "softfail"):
        if spf_result == "fail":
            auth_failed = True
        warnings.append(
            f'SPF check returned "{spf_result}": the sending server is not authorised for the '
            "sender domain"
            if is_en
            else f"SPF-sjekk ga «{spf_result}»: avsenderserveren er ikke godkjent for "
            "avsenderdomenet"
        )
    if dkim_result == "fail":
        auth_failed = True
        warnings.append(
            "DKIM signature failed: the content or sender may have been altered"
            if is_en
            else "DKIM-signatur feilet: innholdet eller avsenderen kan være endret"
        )

    from_domain = address_rules.email_domain(normalised_from)
    env_domain = address_rules.email_domain(normalised_env)
    reply_domain = address_rules.email_domain(normalised_reply)

    # A different SMTP envelope domain is normal for billing providers when DMARC
    # passes via aligned DKIM, so only raise a spoofing warning when DMARC did
    # not pass.
    if env_domain and from_domain and env_domain != from_domain and dmarc_result != "pass":
        warnings.append(
            f"Technical sender ({normalised_env}) belongs to a different domain than the From "
            "address"
            if is_en
            else f"Teknisk avsender ({normalised_env}) tilhører et annet domene enn From-adressen"
        )

    if reply_domain and from_domain and reply_domain != from_domain:
        warnings.append(
            f"Reply-To address ({normalised_reply}) points to a different domain than the sender"
            if is_en
            else f"Svaradresse (Reply-To: {normalised_reply}) går til et annet domene enn "
            "avsenderen"
        )

    positive_auth = has_positive_sender_auth(
        sender_email=normalised_from,
        envelope_from=normalised_env,
        spf_result=spf_result,
        dkim_result=dkim_result,
        dmarc_result=dmarc_result,
        dkim_aligned=dkim_aligned,
    )

    is_member = normalised_from in member_emails
    is_allowed = address_rules.sender_matches_allowlist(normalised_from, allowed_senders)

    unknown_sender_warning = (
        "Unknown sender: check the invoice and bank account number carefully before paying"
        if is_en
        else "Ukjent avsender: kontroller faktura og kontonummer nøye før du betaler"
    )

    if auth_failed or warnings:
        return SenderAssessment(trust=SenderTrust.ADVARSEL, warnings=tuple(warnings))
    if not positive_auth:
        missing_auth_warning = (
            "The sender could not be verified with SPF or DMARC. "
            "Check the invoice and bank account number carefully before paying."
            if is_en
            else "Avsenderen kunne ikke bekreftes med SPF eller DMARC. "
            "Kontroller faktura og kontonummer nøye før du betaler."
        )
        if is_member or is_allowed:
            return SenderAssessment(
                trust=SenderTrust.ADVARSEL,
                warnings=(missing_auth_warning,),
            )
        return SenderAssessment(
            trust=SenderTrust.UKJENT,
            warnings=(
                unknown_sender_warning,
                missing_auth_warning,
            ),
        )
    if is_member:
        return SenderAssessment(trust=SenderTrust.EGEN_BRUKER, warnings=())
    if is_allowed:
        return SenderAssessment(trust=SenderTrust.GODKJENT, warnings=())
    return SenderAssessment(
        trust=SenderTrust.UKJENT,
        warnings=(unknown_sender_warning,),
    )


async def ingest_inbound_email(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    raw_mime: bytes,
    envelope_from: str,
    envelope_to: str,
    domain: str,
    max_per_hour: int,
) -> IngestResult:
    """Validate, authorise, parse and store attachments from one inbound email."""
    local_part = address_rules.extract_local_part(envelope_to, domain)
    if local_part is None:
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
    if company.closed_at is not None or not inbox.enabled:
        return IngestResult(outcome="rejected", stored=0, reason="inbox_disabled")

    # Enforce per-company hourly rate limit (counted by distinct received emails).
    if max_per_hour > 0:
        since = utc_now() - timedelta(hours=1)
        recent_messages = await db.scalar(
            select(func.count(func.distinct(IncomingMailDocument.message_id))).where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.received_at >= since,
            )
        )
        if int(recent_messages or 0) >= max_per_hour:
            raise InboundEmailRateLimitedError(
                "innboksen har mottatt for mange e-poster den siste timen. Prøv igjen senere"
            )

    parsed = await asyncio.to_thread(
        email_parser.parse_inbound_email, raw_mime, envelope_from=envelope_from
    )

    # Strict allowlist policy: reject unknown, unauthenticated, or misaligned
    # senders BEFORE writing anything to storage or database.
    if inbox.sender_policy is SenderPolicy.KUN_GODKJENTE:
        members = await verified_member_emails(db, company_id=company.id)
        allowed = parse_allowed_senders(inbox.allowed_senders_json)
        sender = parsed.sender_email.lower()
        recognised = sender in members or address_rules.sender_matches_allowlist(sender, allowed)
        auth_ok = parsed.has_header_from and has_positive_sender_auth(
            sender_email=parsed.sender_email,
            envelope_from=parsed.envelope_from,
            spf_result=parsed.spf_result,
            dkim_result=parsed.dkim_result,
            dmarc_result=parsed.dmarc_result,
            dkim_aligned=parsed.dkim_aligned,
        )
        if not recognised or not auth_ok:
            logger.info(
                "Rejected inbound email for company %s under strict sender policy",
                company.id,
            )
            return IngestResult(outcome="rejected", stored=0, reason="sender_not_allowed")

    if not parsed.attachments:
        return IngestResult(
            outcome="ignored",
            stored=0,
            skipped_attachments=parsed.skipped_attachments,
            reason="no_supported_attachments",
        )

    existing_indices = set(
        await db.scalars(
            select(IncomingMailDocument.attachment_index).where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.message_id == parsed.message_id,
            )
        )
    )

    now = utc_now()
    canonical_recipient = address_rules.format_inbox_address(inbox.local_part, domain)
    stored = 0
    stored_ids: list[int] = []
    for attachment in parsed.attachments:
        if attachment.index in existing_indices:
            continue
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
            body_excerpt=parsed.body_excerpt,
            spf_result=parsed.spf_result,
            dkim_result=parsed.dkim_result,
            dmarc_result=parsed.dmarc_result,
            filename=attachment.filename,
            content_type=attachment.content_type,
            byte_size=len(attachment.content),
            sha256=attachment.sha256,
            storage_key=key,
            hint_gross_amount=extracted.gross_amount,
            hint_date=extracted.doc_date,
            hint_vendor=extracted.vendor,
            hint_invoice_number=extracted.invoice_number,
            hint_kid=extracted.kid,
            hint_is_credit_note=extracted.is_credit_note,
            status=MailDocumentStatus.NY,
            received_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(doc)
                await db.flush()
        except IntegrityError:
            # Concurrent duplicate delivery of (company_id, message_id, attachment_index):
            # treat idempotently instead of failing with HTTP 500.
            continue
        stored += 1
        stored_ids.append(doc.id)

    await db.flush()
    return IngestResult(
        outcome="accepted",
        stored=stored,
        skipped_attachments=parsed.skipped_attachments,
        company_id=company.id,
        document_ids=tuple(stored_ids),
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
) -> list[IncomingMailDocument]:
    """Validate, extract local hints, and store 1-10 directly uploaded receipts in Mottatt.

    Every file is magic-byte validated via :func:`bilag_service.validate_document`
    BEFORE any blob is written to storage or any row is inserted, so a batch with
    one invalid file stores nothing. Uploaded items carry ``source_kind="opplasting"``
    and participate identically in ``Mottatt`` and ``Bankavstemming`` matching.
    """
    if not files:
        raise MailDocumentInvalidError("velg minst en fil å laste opp til Mottatt")
    if len(files) > MAX_DIRECT_UPLOAD_FILES:
        raise MailDocumentInvalidError(
            f"du kan laste opp høyst {MAX_DIRECT_UPLOAD_FILES} filer samtidig til Mottatt"
        )

    cleaned_note = (note or "").strip()[:255]
    prepared: list[tuple[str, str, bytes, str]] = []
    for raw_name, content in files:
        content_type = bilag_service.validate_document(content)
        display_name = bilag_service.sanitise_filename(
            (raw_name or "").strip(), content_type=content_type
        )
        digest = hashlib.sha256(content).hexdigest()
        prepared.append((display_name, content_type, content, digest))

    inbox = await ensure_inbox_address(db, company=company)
    canonical_recipient = address_rules.format_inbox_address(inbox.local_part, domain)
    now = utc_now()
    batch_message_id = f"upload:{uuid.uuid4().hex}"
    sender_addr = (uploader_email or "opplasting@myntos.local").strip().lower()[:320]
    sender_display = (uploader_name or "").strip()[:255] or None

    saved_keys: list[str] = []
    created: list[IncomingMailDocument] = []
    try:
        for index, (display_name, content_type, content, digest) in enumerate(prepared):
            extracted = await mottak_hints.extract_hints_for_document(
                content=content,
                content_type=content_type,
                filename=display_name,
                subject=cleaned_note,
                body_excerpt=None,
                sender_name=None,
                own_orgnr=company.orgnr,
                today=now.date(),
            )
            key = await storage.save(
                content=content,
                filename=display_name,
                content_type=content_type,
            )
            saved_keys.append(key)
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
            created.append(doc)
        await db.flush()
    except Exception:
        for key in saved_keys:
            try:
                await storage.delete(key)
            except Exception:
                logger.warning("Could not clean up orphaned Mottatt blob %s", key, exc_info=True)
        raise

    return created


async def list_mail_documents(
    db: AsyncSession,
    *,
    company: Company,
    status: MailDocumentStatus | None = None,
    sok: str | None = None,
    fra: date | None = None,
    til: date | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[IncomingMailDocument]:
    """List received email attachments for ``company``, newest first."""
    stmt = select(IncomingMailDocument).where(IncomingMailDocument.company_id == company.id)
    if status is not None:
        stmt = stmt.where(IncomingMailDocument.status == status)
    if fra is not None:
        stmt = stmt.where(
            IncomingMailDocument.received_at >= datetime(fra.year, fra.month, fra.day, tzinfo=UTC)
        )
    if til is not None:
        next_day = til + timedelta(days=1)
        stmt = stmt.where(
            IncomingMailDocument.received_at
            < datetime(next_day.year, next_day.month, next_day.day, tzinfo=UTC)
        )
    if sok is not None and sok.strip():
        escaped = sok.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                IncomingMailDocument.sender_email.ilike(pattern, escape="\\"),
                IncomingMailDocument.sender_name.ilike(pattern, escape="\\"),
                IncomingMailDocument.subject.ilike(pattern, escape="\\"),
                IncomingMailDocument.filename.ilike(pattern, escape="\\"),
            )
        )
    stmt = (
        stmt.order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(await db.scalars(stmt))


async def get_mail_document(
    db: AsyncSession, *, company: Company, mail_id: int
) -> IncomingMailDocument:
    """Return one received email attachment belonging to ``company``, or 404."""
    doc = await db.scalar(
        select(IncomingMailDocument).where(
            IncomingMailDocument.id == mail_id,
            IncomingMailDocument.company_id == company.id,
        )
    )
    if doc is None:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    return doc


async def dismiss_mail_document(
    db: AsyncSession, *, company: Company, mail_id: int
) -> IncomingMailDocument:
    """Move an unbooked email attachment to ``avvist`` without deleting it."""
    doc = await db.scalar(
        select(IncomingMailDocument)
        .where(
            IncomingMailDocument.id == mail_id,
            IncomingMailDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if doc is None:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    if doc.status is MailDocumentStatus.BOKFORT:
        raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
    if doc.status is not MailDocumentStatus.AVVIST:
        doc.status = MailDocumentStatus.AVVIST
        doc.dismissed_at = utc_now()
        await db.flush()
    return doc


async def reopen_mail_document(
    db: AsyncSession, *, company: Company, mail_id: int
) -> IncomingMailDocument:
    """Move a dismissed email attachment back to ``ny`` so it can be booked."""
    doc = await db.scalar(
        select(IncomingMailDocument)
        .where(
            IncomingMailDocument.id == mail_id,
            IncomingMailDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if doc is None:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    if doc.status is MailDocumentStatus.BOKFORT:
        raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
    if doc.status is MailDocumentStatus.AVVIST:
        doc.status = MailDocumentStatus.NY
        doc.dismissed_at = None
        await db.flush()
    return doc


async def book_mail_document(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    mail_id: int,
    type_code: str,
    occurred_on: date,
    gross_amount: Decimal,
    description: str | None = None,
    tax_code: str | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    party_id: int | None = None,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    as_supplier_invoice: bool = False,
    invoice_number: str | None = None,
    due_date: date | None = None,
    payment_reference: str | None = None,
    supplier_bank_account: str | None = None,
    is_credit_note: bool = False,
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
) -> tuple[IncomingMailDocument, Transaction]:
    """Book a received email attachment into the ledger and archive it on the voucher."""
    doc = await db.scalar(
        select(IncomingMailDocument)
        .where(
            IncomingMailDocument.id == mail_id,
            IncomingMailDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if doc is None:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    if doc.status is MailDocumentStatus.BOKFORT:
        raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
    if doc.status is MailDocumentStatus.AVVIST:
        raise MailDocumentDismissedError(
            "e-postfakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    fallback_text = doc.subject or doc.filename or doc.sender_email
    text = (description or fallback_text).strip()[:255]

    if as_supplier_invoice:
        if party_id is None:
            raise MailDocumentInvalidError(
                "velg en leverandør for å bokføre som ubetalt leverandørfaktura"
            )
        cleaned_number = (invoice_number or "").strip()
        if not cleaned_number:
            raise MailDocumentInvalidError(
                "oppgi fakturanummer for å bokføre som ubetalt leverandørfaktura"
            )
        resolved_due_date = due_date or occurred_on
        supplier_invoice = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=party_id,
            invoice_number=cleaned_number,
            invoice_date=occurred_on,
            due_date=resolved_due_date,
            lines=[
                SupplierInvoiceLineInput(
                    type_code=type_code,
                    gross_amount=gross_amount,
                    tax_code=tax_code,
                    account_number=account_number,
                    description=text,
                    dimension_value_ids=tuple(dimension_value_ids),
                )
            ],
            description=text,
            payment_reference=payment_reference,
            supplier_bank_account=supplier_bank_account,
            currency="NOK",
            is_credit_note=is_credit_note,
            created_by_user_id=created_by_user_id,
        )
        voucher = supplier_invoice.transaction
    else:
        voucher = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=type_code,
            occurred_on=occurred_on,
            gross_amount=gross_amount,
            description=text,
            tax_code=tax_code,
            payment_method=payment_method,
            party_pk=party_id,
            created_by_user_id=created_by_user_id,
            account_number=account_number,
            dimension_value_ids=dimension_value_ids,
        )
    if created_via_agent_key_id is not None:
        voucher.created_via_agent_key_id = created_via_agent_key_id

    raw_bytes = await storage.load(doc.storage_key)
    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=voucher,
        content=raw_bytes,
        filename=doc.filename,
        uploaded_by_user_id=created_by_user_id,
    )

    doc.status = MailDocumentStatus.BOKFORT
    doc.voucher_id = voucher.id
    doc.booked_at = utc_now()
    await db.flush()
    return doc, voucher


@dataclass(frozen=True)
class IncomingCounts:
    """Unhandled (``ny``) incoming invoice counts for one company across both channels."""

    ehf: int
    epost: int

    @property
    def total(self) -> int:
        return self.ehf + self.epost


async def count_unbooked_incoming(db: AsyncSession, *, company_id: int) -> IncomingCounts:
    """Count unhandled (``ny``) EHF and e-mail invoices waiting in Mottatt for one company.

    Both queries hit their composite ``(company_id, status)`` indexes directly
    so the top-bar badge and lightweight polling stay O(1) without reading
    invoice rows or evaluating email sender trust.
    """
    ehf_count = int(
        (
            await db.scalar(
                select(func.count()).where(
                    PeppolIncomingDocument.company_id == company_id,
                    PeppolIncomingDocument.status == IncomingStatus.NY,
                )
            )
        )
        or 0
    )
    epost_count = int(
        (
            await db.scalar(
                select(func.count()).where(
                    IncomingMailDocument.company_id == company_id,
                    IncomingMailDocument.status == MailDocumentStatus.NY,
                )
            )
        )
        or 0
    )
    return IncomingCounts(ehf=ehf_count, epost=epost_count)


async def count_unbooked_incoming_by_company(
    db: AsyncSession, company_ids: Sequence[int]
) -> dict[int, int]:
    """Batched count of unhandled (``ny``) incoming EHF + e-mail invoices per company.

    Shared by ``GET /api/v1/companies`` (for the header badge with zero extra
    round trips on page load) and the multi-client accountant overview so the
    two counts can never disagree.
    """
    ids = list(company_ids)
    if not ids:
        return {}
    counts: dict[int, int] = {}
    peppol_rows = (
        await db.execute(
            select(PeppolIncomingDocument.company_id, func.count())
            .where(
                PeppolIncomingDocument.company_id.in_(ids),
                PeppolIncomingDocument.status == IncomingStatus.NY,
            )
            .group_by(PeppolIncomingDocument.company_id)
        )
    ).all()
    for cid, count in peppol_rows:
        counts[int(cid)] = counts.get(int(cid), 0) + int(count)

    mail_rows = (
        await db.execute(
            select(IncomingMailDocument.company_id, func.count())
            .where(
                IncomingMailDocument.company_id.in_(ids),
                IncomingMailDocument.status == MailDocumentStatus.NY,
            )
            .group_by(IncomingMailDocument.company_id)
        )
    ).all()
    for cid, count in mail_rows:
        counts[int(cid)] = counts.get(int(cid), 0) + int(count)
    return counts
