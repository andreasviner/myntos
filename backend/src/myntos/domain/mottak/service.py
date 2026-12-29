"""Service layer for company email inbox settings, listing, and booking."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc, utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import VoucherNotFoundError
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.ledger.service import CompositePart, PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak import account_booking as mottak_account_booking
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import auto_ki as mottak_auto_ki
from myntos.domain.mottak import hints as mottak_hints
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import private_outlay as mottak_private_outlay
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak import voucher_state
from myntos.domain.mottak._mail_attachments import (
    link_prepared_mail_documents as link_prepared_mail_documents,
)
from myntos.domain.mottak._mail_attachments import (
    lock_extra_mail_documents as lock_extra_mail_documents,
)
from myntos.domain.mottak._mail_attachments import (
    preflight_extra_mail_documents as preflight_extra_mail_documents,
)
from myntos.domain.mottak._mail_attachments import (
    prepare_extra_mail_blobs as prepare_extra_mail_blobs,
)
from myntos.domain.mottak._mail_attachments import (
    verify_bookable_mail_doc as _verify_bookable_mail_doc,
)
from myntos.domain.mottak.allocation import ensure_inbox_address as ensure_inbox_address
from myntos.domain.mottak.errors import (
    InvalidAllowedSenderError,
    MailDocumentAlreadyBookedError,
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


async def _lock_inbox_address(db: AsyncSession, *, company: Company) -> CompanyInboxAddress:
    """Ensure the company's inbox row exists, then lock it ``FOR UPDATE`` before mutating."""
    inbox = await ensure_inbox_address(db, company=company)
    locked = await db.scalar(
        select(CompanyInboxAddress)
        .where(CompanyInboxAddress.id == inbox.id, CompanyInboxAddress.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return locked if locked is not None else inbox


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
    inbox = await _lock_inbox_address(db, company=company)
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
    inbox = await _lock_inbox_address(db, company=company)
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


def _populate_hints_from_metadata(*, company: Company, doc: IncomingMailDocument) -> None:
    """Backfill deterministic local hints from stored text/metadata when rescuing Søppelpost."""
    if (
        doc.hint_gross_amount is not None
        and doc.hint_date is not None
        and doc.hint_vendor is not None
        and doc.hint_invoice_number is not None
        and doc.hint_kid is not None
    ):
        return
    readable_excerpt = email_parser.readable_body_excerpt(doc.body_excerpt)
    extracted = mottak_hints.extract_hints_from_text(
        text=readable_excerpt or "",
        subject=doc.subject,
        body_excerpt=readable_excerpt,
        sender_name=doc.sender_name,
        filename=doc.filename,
        own_orgnr=company.orgnr,
        today=as_utc(doc.received_at).date() if doc.received_at is not None else None,
    )
    if doc.hint_gross_amount is None:
        doc.hint_gross_amount = extracted.gross_amount
    if doc.hint_date is None:
        doc.hint_date = extracted.doc_date
    if doc.hint_vendor is None:
        doc.hint_vendor = extracted.vendor
    if doc.hint_invoice_number is None:
        doc.hint_invoice_number = extracted.invoice_number
    if doc.hint_kid is None:
        doc.hint_kid = extracted.kid
    if not doc.hint_is_credit_note and extracted.is_credit_note:
        doc.hint_is_credit_note = True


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
    inbox = await _lock_inbox_address(db, company=company)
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
            _populate_hints_from_metadata(company=company, doc=doc)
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
    if til is not None and til < date.max:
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
        .execution_options(populate_existing=True)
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
        .execution_options(populate_existing=True)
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
            _populate_hints_from_metadata(company=company, doc=doc)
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
    uploaded_keys: list[str] | None = None,
) -> tuple[IncomingMailDocument, Transaction]:
    """Book a received email attachment (plus optional extra inbox docs) into the ledger."""
    if paid_privately and as_supplier_invoice:
        raise MailDocumentInvalidError(
            "et bilag kan ikke føres både som ubetalt leverandørfaktura og som privat utlegg"
        )
    extra_unique_ids = list(dict.fromkeys(eid for eid in extra_mail_ids if eid != mail_id))
    if len(extra_unique_ids) > MAX_DIRECT_UPLOAD_FILES:
        raise MailDocumentInvalidError(
            f"du kan koble høyst {MAX_DIRECT_UPLOAD_FILES} dokumenter fra Innboks samtidig"
        )
    lock_ids = sorted({mail_id, *extra_unique_ids})

    # Phase 1: read-only preflight + lock-free R2 load & pre-upload.
    pre_meta = await preflight_extra_mail_documents(
        db, company=company, mail_ids=[mail_id, *extra_unique_ids], allow_limit_plus_one=True
    )
    await release_db_before_io(db)
    prepared_by_id = await prepare_extra_mail_blobs(storage, meta=pre_meta)
    saved_keys = [item.storage_key for item in prepared_by_id.values()]

    try:
        # Phase 2: lock primary and extra inbox docs in ascending ID order so
        # concurrent bookings with swapped (mail_id, extra_mail_ids) cannot deadlock.
        locked_docs = list(
            await db.scalars(
                select(IncomingMailDocument)
                .where(
                    IncomingMailDocument.company_id == company.id,
                    IncomingMailDocument.id.in_(lock_ids),
                )
                .order_by(IncomingMailDocument.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        locked_by_id = {row.id: row for row in locked_docs}
        doc = locked_by_id.get(mail_id)
        if doc is None:
            raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
        await _verify_bookable_mail_doc(db, company=company, doc=doc, is_extra=False)
        locked_extras: list[IncomingMailDocument] = []
        for eid in extra_unique_ids:
            extra = locked_by_id.get(eid)
            if extra is None:
                raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
            await _verify_bookable_mail_doc(db, company=company, doc=extra, is_extra=True)
            locked_extras.append(extra)

        fallback_text = email_parser._clean_single_line(
            doc.subject or doc.filename or doc.sender_email or "", limit=255
        ) or (f"Bilag #{doc.id}")
        cleaned_desc = email_parser._clean_single_line(description, limit=255)
        text = cleaned_desc or fallback_text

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
            await mottak_account_booking.ensure_line_accounts_seeded(
                db,
                company=company,
                account_numbers=[part.account_number for part in lines],
            )
            if as_supplier_invoice:
                if party_id is None:
                    raise MailDocumentInvalidError(
                        "velg en leverandør for å bokføre som ubetalt leverandørfaktura"
                    )
                cleaned_number = email_parser._clean_single_line(invoice_number, limit=128)
                if not cleaned_number:
                    raise MailDocumentInvalidError(
                        "oppgi fakturanummer for å bokføre som ubetalt leverandørfaktura"
                    )
                cleaned_payment_ref = (
                    email_parser._clean_single_line(payment_reference, limit=64) or None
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
                            description=(
                                email_parser._clean_single_line(part.description, limit=255) or text
                            ),
                            dimension_value_ids=tuple(part.dimension_value_ids),
                        )
                        for part in lines
                    ],
                    description=text,
                    payment_reference=cleaned_payment_ref,
                    supplier_bank_account=supplier_bank_account,
                    currency="NOK",
                    is_credit_note=is_credit_note,
                    allow_duplicate=allow_duplicate,
                    created_by_user_id=created_by_user_id,
                )
                voucher = supplier_invoice.transaction
            else:
                sanitised_parts = [
                    CompositePart(
                        type_code=part.type_code,
                        gross_amount=part.gross_amount,
                        tax_code=part.tax_code,
                        account_number=part.account_number,
                        description=(
                            email_parser._clean_single_line(part.description, limit=255) or text
                        ),
                        dimension_value_ids=part.dimension_value_ids,
                        party_pk=part.party_pk,
                    )
                    for part in lines
                ]
                effective_parts = (
                    mottak_account_booking.resolve_credit_note_composite_parts(sanitised_parts)
                    if is_credit_note
                    else sanitised_parts
                )
                voucher = await ledger_service.record_composite(
                    db,
                    company=company,
                    occurred_on=occurred_on,
                    description=text,
                    parts=effective_parts,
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
                cleaned_number = email_parser._clean_single_line(invoice_number, limit=128)
                if not cleaned_number:
                    raise MailDocumentInvalidError(
                        "oppgi fakturanummer for å bokføre som ubetalt leverandørfaktura"
                    )
                cleaned_payment_ref = (
                    email_parser._clean_single_line(payment_reference, limit=64) or None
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
                    payment_reference=cleaned_payment_ref,
                    supplier_bank_account=supplier_bank_account,
                    currency="NOK",
                    is_credit_note=is_credit_note,
                    allow_duplicate=allow_duplicate,
                    created_by_user_id=created_by_user_id,
                )
                voucher = supplier_invoice.transaction
            else:
                booking_type_code = (
                    mottak_account_booking.resolve_credit_note_cashflow_type(resolved.type_code)
                    if is_credit_note
                    else resolved.type_code
                )
                voucher = await ledger_service.record_cash_flow(
                    db,
                    company=company,
                    type_code=booking_type_code,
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

        await bilag_service.link_prepared_attachment(
            db,
            company=company,
            transaction=voucher,
            prepared=prepared_by_id[doc.id],
            uploaded_by_user_id=created_by_user_id,
        )

        now = utc_now()
        doc.status = MailDocumentStatus.BOKFORT
        doc.voucher_id = voucher.id
        doc.booked_at = now
        if locked_extras:
            await link_prepared_mail_documents(
                db,
                company=company,
                voucher=voucher,
                locked_docs=locked_extras,
                prepared_by_id=prepared_by_id,
                uploaded_by_user_id=created_by_user_id,
                booked_at=now,
            )
        await db.flush()
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, saved_keys)
        raise
    if uploaded_keys is not None and saved_keys:
        uploaded_keys.extend(saved_keys)
    return doc, voucher


async def attach_mail_documents_to_voucher(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    voucher_id: int,
    mail_ids: Sequence[int],
    uploaded_by_user_id: int | None = None,
    uploaded_keys: list[str] | None = None,
) -> tuple[Transaction, list[IncomingMailDocument]]:
    """Attach 1 to 10 unhandled inbox documents onto an existing posted voucher.

    Pre-loads and pre-uploads files OUTSIDE ``FOR UPDATE`` locks, then locks
    every inbox document in ascending ID order, links the archived rows, and
    rolls back before deleting orphan blobs on failure.
    """
    if not mail_ids:
        raise MailDocumentInvalidError("velg minst ett dokument fra Innboks å koble til bilaget")
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    if not voucher.is_posted:
        raise VoucherNotFoundError("finner ikke bilaget")
    if await voucher_state.is_transaction_reversed(db, company_id=company.id, voucher=voucher):
        raise MailDocumentInvalidError("kan ikke koble dokumenter til et reversert bilag")
    pre_meta = await preflight_extra_mail_documents(db, company=company, mail_ids=mail_ids)
    await release_db_before_io(db)
    prepared_by_id = await prepare_extra_mail_blobs(storage, meta=pre_meta)
    saved_keys = [item.storage_key for item in prepared_by_id.values()]
    try:
        locked = await lock_extra_mail_documents(db, company=company, mail_ids=mail_ids)
        # Lock the voucher's journal FOR SHARE (matching IncomingMailDocument -> Journal
        # lock order) before re-verifying posted/reversal state so a concurrent reversal
        # (which takes Journal FOR UPDATE) cannot interleave before commit.
        locked_journal_id = await db.scalar(
            select(Journal.id)
            .where(Journal.id == voucher.journal_id, Journal.company_id == company.id)
            .with_for_update(read=True)
        )
        if locked_journal_id is None:
            raise VoucherNotFoundError("finner ikke bilaget")
        voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
        if not voucher.is_posted:
            raise VoucherNotFoundError("finner ikke bilaget")
        if await voucher_state.is_transaction_reversed(db, company_id=company.id, voucher=voucher):
            raise MailDocumentInvalidError("kan ikke koble dokumenter til et reversert bilag")
        attached = await link_prepared_mail_documents(
            db,
            company=company,
            voucher=voucher,
            locked_docs=locked,
            prepared_by_id=prepared_by_id,
            uploaded_by_user_id=uploaded_by_user_id,
        )
        await db.flush()
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, saved_keys)
        raise
    if uploaded_keys is not None and saved_keys:
        uploaded_keys.extend(saved_keys)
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
    dup_stmt = voucher_state.apply_status_filter(
        select(func.count()).where(
            IncomingMailDocument.company_id == company_id,
            IncomingMailDocument.possible_duplicate_reason.is_not(None),
        ),
        IncomingMailDocument,
        status=MailDocumentStatus.NY,
        ny_status=MailDocumentStatus.NY,
        bokfort_status=MailDocumentStatus.BOKFORT,
        reopened_vids=mail_reopened_vids,
    )
    dup_count = int((await db.scalar(dup_stmt)) or 0)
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
