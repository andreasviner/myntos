"""Service layer for company email inbox settings, listing, and booking."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak import account_booking as mottak_account_booking
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import auto_ki as mottak_auto_ki
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak.allocation import ensure_inbox_address as ensure_inbox_address
from myntos.domain.mottak.errors import (
    InvalidAllowedSenderError,
    MailDocumentAlreadyBookedError,
    MailDocumentDismissedError,
    MailDocumentInSpamError,
    MailDocumentInvalidError,
    MailDocumentNotFoundError,
)
from myntos.domain.mottak.ingest import (
    MAX_DIRECT_UPLOAD_FILES as MAX_DIRECT_UPLOAD_FILES,
)
from myntos.domain.mottak.ingest import (
    IngestResult as IngestResult,
)
from myntos.domain.mottak.ingest import (
    annotate_duplicate_on_doc,
)
from myntos.domain.mottak.ingest import (
    ingest_inbound_email as ingest_inbound_email,
)
from myntos.domain.mottak.ingest import (
    is_bulk_import_active as is_bulk_import_active,
)
from myntos.domain.mottak.ingest import (
    parse_allowed_senders as parse_allowed_senders,
)
from myntos.domain.mottak.ingest import (
    upload_mail_documents as upload_mail_documents,
)
from myntos.domain.mottak.ingest import (
    verified_member_emails as verified_member_emails,
)
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
    MailDocumentStatus,
    SenderPolicy,
)
from myntos.domain.mottak.trust import (
    SenderAssessment as SenderAssessment,
)
from myntos.domain.mottak.trust import (
    SenderTrust as SenderTrust,
)
from myntos.domain.mottak.trust import (
    evaluate_sender_trust as evaluate_sender_trust,
)
from myntos.domain.mottak.trust import (
    has_positive_sender_auth as has_positive_sender_auth,
)
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument
from myntos.storage.base import DocumentStorage

MAX_ALLOWED_SENDERS = 200


async def update_inbox_settings(
    db: AsyncSession,
    *,
    company: Company,
    enabled: bool | None = None,
    sender_policy: SenderPolicy | None = None,
    allowed_senders: Sequence[str] | None = None,
    auto_analyze_enabled: bool | None = None,
    auto_analyze_level: str | None = None,
) -> CompanyInboxAddress:
    """Update the company's email intake switch, sender policy, allowlist, and auto-KI settings."""
    inbox = await ensure_inbox_address(db, company=company)
    if enabled is not None:
        inbox.enabled = enabled
    if sender_policy is not None:
        inbox.sender_policy = sender_policy
    if auto_analyze_enabled is not None:
        inbox.auto_analyze_enabled = auto_analyze_enabled
    if auto_analyze_level is not None:
        inbox.auto_analyze_level = mottak_auto_ki.normalise_auto_analyze_level(auto_analyze_level)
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


async def set_bulk_import_window(
    db: AsyncSession,
    *,
    company: Company,
    enabled: bool,
    hours: int = mottak_spam.DEFAULT_BULK_IMPORT_HOURS,
) -> CompanyInboxAddress:
    """Enable (1-72 hours) or disable the temporary hourly-limit override for ``company``."""
    inbox = await ensure_inbox_address(db, company=company)
    if enabled:
        if hours < 1 or hours > mottak_spam.MAX_BULK_IMPORT_HOURS:
            raise MailDocumentInvalidError(
                f"masseimport må vare mellom 1 og {mottak_spam.MAX_BULK_IMPORT_HOURS} timer"
            )
        inbox.bulk_import_until = utc_now() + timedelta(hours=hours)
    else:
        inbox.bulk_import_until = None
    await db.flush()
    return inbox


@dataclass(frozen=True)
class AddAllowedSenderResult:
    inbox: CompanyInboxAddress
    sender: str
    already_approved: bool
    rescued_from_spam: int
    rescued_doc_ids: tuple[int, ...] = ()


async def add_allowed_sender(
    db: AsyncSession,
    *,
    company: Company,
    sender: str,
    move_spam_to_inbox: bool = True,
) -> AddAllowedSenderResult:
    """Add one email address or ``@domain`` rule to ``company``'s approved Mottatt senders.

    Optionally rescues any currently quarantined Søppelpost emails matching the
    rule straight into Mottatt (``status = ny``, clearing ``spam_expires_at``).
    """
    normalised = address_rules.normalise_allowed_sender(sender)
    inbox = await ensure_inbox_address(db, company=company)
    existing = parse_allowed_senders(inbox.allowed_senders_json)
    already_approved = normalised in existing
    if not already_approved:
        if len(existing) >= MAX_ALLOWED_SENDERS:
            raise InvalidAllowedSenderError(
                f"du kan lagre maks {MAX_ALLOWED_SENDERS} godkjente avsendere"
            )
        existing.append(normalised)
        inbox.allowed_senders_json = json.dumps(existing)
        await db.flush()

    rescued_docs: list[IncomingMailDocument] = []
    if move_spam_to_inbox:
        rescued_docs = await mottak_spam.rescue_spam_documents_matching_rule(
            db, company_id=company.id, rule=normalised
        )
        for doc in rescued_docs:
            await annotate_duplicate_on_doc(db, company=company, doc=doc)
        if rescued_docs:
            await db.flush()
    return AddAllowedSenderResult(
        inbox=inbox,
        sender=normalised,
        already_approved=already_approved,
        rescued_from_spam=len(rescued_docs),
        rescued_doc_ids=tuple(doc.id for doc in rescued_docs),
    )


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
    else:
        # Keep unconfirmed Søppelpost isolated from the general Mottatt view
        # unless the caller explicitly queries ?status=spam.
        stmt = stmt.where(IncomingMailDocument.status != MailDocumentStatus.SPAM)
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
    if doc.status is MailDocumentStatus.SPAM:
        raise MailDocumentInSpamError(
            "e-posten ligger allerede i søppelpost og slettes automatisk etter 30 dager"
        )
    if doc.status is not MailDocumentStatus.AVVIST:
        doc.status = MailDocumentStatus.AVVIST
        doc.dismissed_at = utc_now()
        await db.flush()
    return doc


async def reopen_mail_document(
    db: AsyncSession, *, company: Company, mail_id: int
) -> IncomingMailDocument:
    """Move a dismissed (``avvist``) or quarantined (``spam``) email back to ``ny``."""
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
    if doc.status in (MailDocumentStatus.AVVIST, MailDocumentStatus.SPAM):
        was_spam = doc.status is MailDocumentStatus.SPAM
        doc.status = MailDocumentStatus.NY
        doc.dismissed_at = None
        doc.spam_expires_at = None
        if was_spam:
            await annotate_duplicate_on_doc(db, company=company, doc=doc)
        await db.flush()
    return doc


async def book_mail_document(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    mail_id: int,
    type_code: str | None = None,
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
    if doc.status is MailDocumentStatus.SPAM:
        raise MailDocumentInSpamError(
            "e-posten ligger i søppelpost. Flytt den til Mottatt før du bokfører den"
        )
    if doc.status is MailDocumentStatus.AVVIST:
        raise MailDocumentDismissedError(
            "e-postfakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    fallback_text = doc.subject or doc.filename or doc.sender_email
    text = (description or fallback_text).strip()[:255]
    resolved = await mottak_account_booking.resolve_booking_target(
        db,
        company=company,
        type_code=type_code,
        account_number=account_number,
        tax_code=tax_code,
        occurred_on=occurred_on,
        as_supplier_invoice=as_supplier_invoice,
        is_credit_note=is_credit_note,
        forbid_income=False,
    )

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
                    type_code=resolved.type_code,
                    gross_amount=gross_amount,
                    tax_code=resolved.tax_code,
                    account_number=resolved.account_number,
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
            type_code=resolved.type_code,
            occurred_on=occurred_on,
            gross_amount=gross_amount,
            description=text,
            tax_code=resolved.tax_code,
            payment_method=payment_method,
            party_pk=party_id,
            created_by_user_id=created_by_user_id,
            account_number=resolved.account_number,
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
    """Incoming invoice and Mottatt email counts for one company across EHF, Mottatt, and Spam."""

    ehf: int
    epost: int
    spam: int = 0
    epost_bokfort: int = 0
    epost_avvist: int = 0
    epost_mulige_duplikater: int = 0

    @property
    def total(self) -> int:
        return self.ehf + self.epost

    @property
    def epost_totalt(self) -> int:
        return self.epost + self.epost_bokfort + self.epost_avvist


async def count_unbooked_incoming(db: AsyncSession, *, company_id: int) -> IncomingCounts:
    """Count EHF, Mottatt e-mail/uploaded items (by status), duplicates, and Søppelpost.

    Uses the composite ``(company_id, status)`` indexes directly so both the
    top-bar badge and approval-free AI count checks stay O(1) without reading
    untrusted email subjects, senders, or attachments.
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
    status_rows = (
        await db.execute(
            select(IncomingMailDocument.status, func.count())
            .where(IncomingMailDocument.company_id == company_id)
            .group_by(IncomingMailDocument.status)
        )
    ).all()
    by_status: dict[MailDocumentStatus, int] = {
        status_val: int(cnt) for status_val, cnt in status_rows
    }
    dup_count = int(
        (
            await db.scalar(
                select(func.count()).where(
                    IncomingMailDocument.company_id == company_id,
                    IncomingMailDocument.status == MailDocumentStatus.NY,
                    IncomingMailDocument.possible_duplicate_reason.is_not(None),
                )
            )
        )
        or 0
    )
    return IncomingCounts(
        ehf=ehf_count,
        epost=by_status.get(MailDocumentStatus.NY, 0),
        spam=by_status.get(MailDocumentStatus.SPAM, 0),
        epost_bokfort=by_status.get(MailDocumentStatus.BOKFORT, 0),
        epost_avvist=by_status.get(MailDocumentStatus.AVVIST, 0),
        epost_mulige_duplikater=dup_count,
    )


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
