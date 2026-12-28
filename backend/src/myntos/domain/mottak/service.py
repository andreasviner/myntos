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
from myntos.domain.ledger.service import CompositePart, PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak import account_booking as mottak_account_booking
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import auto_ki as mottak_auto_ki
from myntos.domain.mottak import private_outlay as mottak_private_outlay
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak import voucher_state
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
    SenderTrust as SenderTrust,
)
from myntos.domain.mottak.trust import (
    evaluate_sender_trust as evaluate_sender_trust,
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
    reopened_vids: set[int] = set()
    if status in (None, MailDocumentStatus.NY, MailDocumentStatus.BOKFORT):
        reopened_vids = await voucher_state.reversed_booked_mail_vouchers(db, company_id=company.id)

    stmt = select(IncomingMailDocument).where(IncomingMailDocument.company_id == company.id)
    # Keep unconfirmed Søppelpost isolated from the general Mottatt view
    # unless the caller explicitly queries ?status=spam.
    stmt = voucher_state.apply_status_filter(
        stmt,
        IncomingMailDocument,
        status=status,
        ny_status=MailDocumentStatus.NY,
        bokfort_status=MailDocumentStatus.BOKFORT,
        reopened_vids=reopened_vids,
        exclude_status=MailDocumentStatus.SPAM,
    )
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
    items = list(await db.scalars(stmt))
    if reopened_vids:
        return [
            voucher_state.project_unbooked_mail(db, doc)
            if doc.status is MailDocumentStatus.BOKFORT and doc.voucher_id in reopened_vids
            else doc
            for doc in items
        ]
    return items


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
    if doc.status is MailDocumentStatus.BOKFORT and await voucher_state.is_voucher_reversed(
        db, company_id=company.id, voucher_id=doc.voucher_id
    ):
        return voucher_state.project_unbooked_mail(db, doc)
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
        if not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=doc.voucher_id
        ):
            raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
        doc.voucher_id = None
        doc.booked_at = None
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
    """Move a dismissed, quarantined, or reversed-voucher email back to ``ny``."""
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
        if not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=doc.voucher_id
        ):
            raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
        doc.status = MailDocumentStatus.NY
        doc.voucher_id = None
        doc.booked_at = None
        doc.dismissed_at = None
        await db.flush()
        return doc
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
    gross_amount: Decimal | None = None,
    lines: Sequence[CompositePart] | None = None,
    description: str | None = None,
    tax_code: str | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    party_id: int | None = None,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    as_supplier_invoice: bool = False,
    paid_privately: bool = False,
    paid_by_role: mottak_private_outlay.PaidByRole | None = None,
    paid_by_name: str | None = None,
    invoice_number: str | None = None,
    due_date: date | None = None,
    payment_reference: str | None = None,
    supplier_bank_account: str | None = None,
    is_credit_note: bool = False,
    allow_duplicate: bool = False,
    extra_mail_ids: Sequence[int] = (),
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
) -> tuple[IncomingMailDocument, Transaction]:
    """Book a received email attachment (plus optional extra inbox docs) into the ledger."""
    if paid_privately and as_supplier_invoice:
        raise MailDocumentInvalidError(
            "et bilag kan ikke føres både som ubetalt leverandørfaktura og som privat utlegg"
        )
    # Lock primary and any extra inbox documents together in ascending ID order
    # so concurrent bookings with swapped (mail_id, extra_mail_ids) cannot deadlock.
    extra_unique_ids = list(dict.fromkeys(eid for eid in extra_mail_ids if eid != mail_id))
    if len(extra_unique_ids) > MAX_DIRECT_UPLOAD_FILES:
        raise MailDocumentInvalidError(
            f"du kan koble høyst {MAX_DIRECT_UPLOAD_FILES} dokumenter fra Innboks samtidig"
        )
    lock_ids = sorted({mail_id, *extra_unique_ids})
    locked_docs = list(
        await db.scalars(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.id.in_(lock_ids),
            )
            .order_by(IncomingMailDocument.id.asc())
            .with_for_update()
        )
    )
    doc = next((row for row in locked_docs if row.id == mail_id), None)
    if doc is None:
        raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
    if doc.status is MailDocumentStatus.BOKFORT:
        if not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=doc.voucher_id
        ):
            raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede bokført")
        doc.voucher_id = None
        doc.booked_at = None
    if doc.status is MailDocumentStatus.SPAM:
        raise MailDocumentInSpamError(
            "e-posten ligger i søppelpost. Flytt den til Mottatt før du bokfører den"
        )
    if doc.status is MailDocumentStatus.AVVIST:
        raise MailDocumentDismissedError(
            "e-postfakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    # Lock and pre-load all blobs BEFORE posting so a missing/invalid extra
    # inbox document never leaves an irreversible voucher with partial files.
    primary_bytes = await storage.load(doc.storage_key)
    extra_loaded = await lock_and_load_extra_mail_documents(
        db,
        storage,
        company=company,
        mail_ids=extra_mail_ids,
        exclude_id=doc.id,
    )

    fallback_text = doc.subject or doc.filename or doc.sender_email
    text = (description or fallback_text).strip()[:255]

    if paid_privately:
        voucher = await mottak_private_outlay.record_private_outlay(
            db,
            company=company,
            occurred_on=occurred_on,
            description=text,
            gross_amount=gross_amount,
            type_code=type_code,
            account_number=account_number,
            tax_code=tax_code,
            lines=lines,
            party_id=party_id,
            dimension_value_ids=dimension_value_ids,
            is_credit_note=is_credit_note,
            paid_by_role=paid_by_role,
            paid_by_name=paid_by_name,
            created_by_user_id=created_by_user_id,
        )
    elif lines is not None and len(lines) > 0:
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
                        type_code=part.type_code,
                        gross_amount=part.gross_amount,
                        tax_code=part.tax_code,
                        account_number=part.account_number,
                        description=part.description or text,
                        dimension_value_ids=tuple(part.dimension_value_ids),
                    )
                    for part in lines
                ],
                description=text,
                payment_reference=payment_reference,
                supplier_bank_account=supplier_bank_account,
                currency="NOK",
                is_credit_note=is_credit_note,
                allow_duplicate=allow_duplicate,
                created_by_user_id=created_by_user_id,
            )
            voucher = supplier_invoice.transaction
        else:
            voucher = await ledger_service.record_composite(
                db,
                company=company,
                occurred_on=occurred_on,
                description=text,
                parts=lines,
                payment_method=payment_method,
                party_pk=party_id,
                created_by_user_id=created_by_user_id,
            )
    else:
        if gross_amount is None:
            raise MailDocumentInvalidError(
                "oppgi beløp (gross_amount) når du ikke sender linjer (lines)"
            )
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
                allow_duplicate=allow_duplicate,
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

    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=voucher,
        content=primary_bytes,
        filename=doc.filename,
        uploaded_by_user_id=created_by_user_id,
    )

    now = utc_now()
    doc.status = MailDocumentStatus.BOKFORT
    doc.voucher_id = voucher.id
    doc.booked_at = now
    await attach_loaded_mail_documents(
        db,
        storage,
        company=company,
        voucher=voucher,
        loaded_docs=extra_loaded,
        uploaded_by_user_id=created_by_user_id,
        booked_at=now,
    )
    await db.flush()
    return doc, voucher


async def lock_and_load_extra_mail_documents(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    mail_ids: Sequence[int],
    exclude_id: int | None = None,
) -> list[tuple[IncomingMailDocument, bytes]]:
    """Lock and load unhandled (``ny``) inbox docs in ``company`` prior to booking/attaching.

    Validates company ownership and status for every requested ID in deterministic
    order to avoid lock-order deadlocks and ensures every blob is readable before
    any ledger write or archive commit runs.
    """
    unique_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in mail_ids:
        if exclude_id is not None and raw_id == exclude_id:
            continue
        if raw_id not in seen:
            seen.add(raw_id)
            unique_ids.append(raw_id)
    if not unique_ids:
        return []
    if len(unique_ids) > MAX_DIRECT_UPLOAD_FILES:
        raise MailDocumentInvalidError(
            f"du kan koble høyst {MAX_DIRECT_UPLOAD_FILES} dokumenter fra Innboks samtidig"
        )

    rows = list(
        await db.scalars(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.id.in_(sorted(unique_ids)),
            )
            .order_by(IncomingMailDocument.id)
            .with_for_update()
        )
    )
    by_id = {row.id: row for row in rows}
    loaded: list[tuple[IncomingMailDocument, bytes]] = []
    for target_id in unique_ids:
        extra = by_id.get(target_id)
        if extra is None:
            raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
        if extra.status is MailDocumentStatus.BOKFORT:
            if not await voucher_state.is_voucher_reversed(
                db, company_id=company.id, voucher_id=extra.voucher_id
            ):
                raise MailDocumentAlreadyBookedError(
                    f"dokumentet «{extra.filename}» i Innboks er allerede bokført"
                )
            extra.voucher_id = None
            extra.booked_at = None
        if extra.status is MailDocumentStatus.SPAM:
            raise MailDocumentInSpamError(
                f"dokumentet «{extra.filename}» ligger i søppelpost. "
                "Flytt det til Innboks før du kobler det til et bilag"
            )
        if extra.status is MailDocumentStatus.AVVIST:
            raise MailDocumentDismissedError(
                f"dokumentet «{extra.filename}» er avvist. Åpne det på nytt før du kobler det"
            )
        content = await storage.load(extra.storage_key)
        loaded.append((extra, content))
    return loaded


async def attach_loaded_mail_documents(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    voucher: Transaction,
    loaded_docs: Sequence[tuple[IncomingMailDocument, bytes]],
    uploaded_by_user_id: int | None,
    booked_at: datetime | None = None,
) -> list[IncomingMailDocument]:
    """Archive pre-loaded inbox documents onto ``voucher`` and mark each ``bokfort``."""
    stamp = booked_at or utc_now()
    attached: list[IncomingMailDocument] = []
    for extra, raw_bytes in loaded_docs:
        await bilag_service.attach_document(
            db,
            storage,
            company=company,
            transaction=voucher,
            content=raw_bytes,
            filename=extra.filename,
            uploaded_by_user_id=uploaded_by_user_id,
        )
        extra.status = MailDocumentStatus.BOKFORT
        extra.voucher_id = voucher.id
        extra.booked_at = stamp
        attached.append(extra)
    return attached


async def attach_mail_documents_to_voucher(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    voucher_id: int,
    mail_ids: Sequence[int],
    uploaded_by_user_id: int | None = None,
) -> tuple[Transaction, list[IncomingMailDocument]]:
    """Attach 1 to 10 unhandled inbox documents onto an existing posted voucher.

    Archives each file into the append-only bilag archive (bokføringsloven § 13)
    and marks every linked inbox item ``bokfort`` pointing at ``voucher_id``.
    """
    if not mail_ids:
        raise MailDocumentInvalidError("velg minst ett dokument fra Innboks å koble til bilaget")
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    loaded = await lock_and_load_extra_mail_documents(
        db,
        storage,
        company=company,
        mail_ids=mail_ids,
    )
    attached = await attach_loaded_mail_documents(
        db,
        storage,
        company=company,
        voucher=voucher,
        loaded_docs=loaded,
        uploaded_by_user_id=uploaded_by_user_id,
    )
    await db.flush()
    return voucher, attached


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
    ehf_reopened_vids = await voucher_state.reversed_booked_peppol_vouchers(
        db, company_id=company_id
    )
    ehf_reopened = 0
    if ehf_reopened_vids:
        ehf_reopened = int(
            (
                await db.scalar(
                    select(func.count()).where(
                        PeppolIncomingDocument.company_id == company_id,
                        PeppolIncomingDocument.status == IncomingStatus.BOKFORT,
                        PeppolIncomingDocument.voucher_id.in_(ehf_reopened_vids),
                    )
                )
            )
            or 0
        )
    mail_reopened_vids = await voucher_state.reversed_booked_mail_vouchers(
        db, company_id=company_id
    )
    mail_reopened = 0
    if mail_reopened_vids:
        mail_reopened = int(
            (
                await db.scalar(
                    select(func.count()).where(
                        IncomingMailDocument.company_id == company_id,
                        IncomingMailDocument.status == MailDocumentStatus.BOKFORT,
                        IncomingMailDocument.voucher_id.in_(mail_reopened_vids),
                    )
                )
            )
            or 0
        )
    return IncomingCounts(
        ehf=ehf_count + ehf_reopened,
        epost=by_status.get(MailDocumentStatus.NY, 0) + mail_reopened,
        spam=by_status.get(MailDocumentStatus.SPAM, 0),
        epost_bokfort=max(0, by_status.get(MailDocumentStatus.BOKFORT, 0) - mail_reopened),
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
    reopened_counts = await voucher_state.reversed_booked_counts_by_company(db, company_ids=ids)
    for cid, count in reopened_counts.items():
        counts[cid] = counts.get(cid, 0) + count
    return counts
