"""Receiving, archiving, and booking incoming Peppol EHF documents."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import AttachmentError
from myntos.domain.faktura.models import SUPPORTED_CURRENCIES
from myntos.domain.ledger import bankkonto
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import InvalidBankAccountError, InvalidOrgnrError
from myntos.domain.ledger.models import Company, Party, PartyType, Transaction
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak import account_booking as mottak_account_booking
from myntos.domain.peppol import incoming_pdf, ubl_reader
from myntos.domain.peppol.errors import (
    IncomingInvoiceAlreadyBookedError,
    IncomingInvoiceDismissedError,
    IncomingInvoiceInvalidError,
    IncomingInvoiceNotFoundError,
)
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import DocumentStorage, StorageError

logger = logging.getLogger(__name__)

_ARCHIVABLE_SUPPORTING_MIMES: frozenset[str] = frozenset(
    {"application/pdf", "image/png", "image/jpeg"}
)
_MAX_ARCHIVED_SUPPORTING_ATTACHMENTS = 10


async def attach_incoming_ehf_documents(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    voucher: Transaction,
    document: PeppolIncomingDocument,
    uploaded_by_user_id: int | None,
) -> int:
    """Attach the visual/summary invoice PDF plus up to 10 supporting EHF files.

    Supporting PDF/PNG/JPEG attachments are deduplicated by SHA-256 against the
    primary PDF and archived best-effort inside nested savepoints so an
    oversized or unreadable supporting file never aborts voucher booking.
    Returns the number of archived supporting attachments.
    """
    pdf_bytes, pdf_name = incoming_pdf.pdf_for(document)
    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=voucher,
        content=pdf_bytes,
        filename=pdf_name,
        uploaded_by_user_id=uploaded_by_user_id,
    )
    seen_hashes = {hashlib.sha256(pdf_bytes).hexdigest()}
    supporting_count = 0
    for att in ubl_reader.extract_embedded_attachments(document.ehf_xml):
        if supporting_count >= _MAX_ARCHIVED_SUPPORTING_ATTACHMENTS:
            break
        if att.is_invoice_pdf or att.mime_type not in _ARCHIVABLE_SUPPORTING_MIMES:
            continue
        digest = hashlib.sha256(att.content).hexdigest()
        if digest in seen_hashes:
            continue
        try:
            async with db.begin_nested():
                await bilag_service.attach_document(
                    db,
                    storage,
                    company=company,
                    transaction=voucher,
                    content=att.content,
                    filename=att.filename,
                    uploaded_by_user_id=uploaded_by_user_id,
                )
        except (AttachmentError, StorageError, OSError):
            logger.warning(
                "Skipped supporting EHF attachment %s on incoming document %s during booking",
                att.index,
                document.id,
            )
            continue
        seen_hashes.add(digest)
        supporting_count += 1
    return supporting_count


async def incoming_exists(db: AsyncSession, *, transmission_id: str) -> bool:
    """Whether any company already holds the received document with this transmissionId.

    Across companies on purpose: a Peppol transmission has one receiver, so a
    document stored once is never stored again, not even for another company
    that claimed the same orgnr after the first gave it up.
    """
    found = await db.scalar(
        select(PeppolIncomingDocument.id)
        .where(PeppolIncomingDocument.transmission_id == transmission_id)
        .limit(1)
    )
    return found is not None


async def store_incoming(
    db: AsyncSession,
    *,
    company: Company,
    transmission_id: str,
    sbdh_transmission_id: str | None,
    raw_xml: bytes,
    received_at: datetime,
    fallback_sender: str = "",
) -> tuple[PeppolIncomingDocument, bool]:
    """Store a received EHF idempotently, returning ``(document, created)``.

    Keyed by ``(company.id, transmission_id)`` so the same document seen again,
    pushed twice, swept after a push, or read off the queue after a crash before
    ``DELETE``, never creates a duplicate invoice.
    """
    existing = await db.scalar(
        select(PeppolIncomingDocument).where(
            PeppolIncomingDocument.company_id == company.id,
            PeppolIncomingDocument.transmission_id == transmission_id,
        )
    )
    if existing is not None:
        return existing, False

    parsed = ubl_reader.parse_ehf(raw_xml, fallback_sender=fallback_sender)
    document = PeppolIncomingDocument(
        company_id=company.id,
        transmission_id=transmission_id,
        sbdh_transmission_id=sbdh_transmission_id,
        document_type=parsed.document_type,
        invoice_number=parsed.invoice_number,
        issue_date=parsed.issue_date,
        due_date=parsed.due_date,
        currency=parsed.currency,
        net_amount=parsed.net_amount,
        vat_amount=parsed.vat_amount,
        gross_amount=parsed.gross_amount,
        seller_name=parsed.seller_name,
        seller_orgnr=parsed.seller_orgnr,
        seller_peppol_id=parsed.seller_peppol_id,
        buyer_reference=parsed.buyer_reference,
        order_reference=parsed.order_reference,
        payment_reference=parsed.payment_reference,
        seller_bank_account=parsed.seller_bank_account,
        note=parsed.note,
        lines_json=parsed.lines_json(),
        tax_subtotals_json=parsed.tax_subtotals_json(),
        ehf_xml=raw_xml.decode("utf-8", errors="replace"),
        ehf_sha256=hashlib.sha256(raw_xml).hexdigest(),
        has_embedded_pdf=parsed.has_embedded_pdf,
        status=IncomingStatus.NY,
        received_at=received_at,
    )
    db.add(document)
    await db.flush()
    return document, True


async def list_incoming(
    db: AsyncSession,
    *,
    company: Company,
    status: IncomingStatus | None = None,
    sok: str | None = None,
    fra: date | None = None,
    til: date | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[PeppolIncomingDocument]:
    """List received EHF documents for ``company``, newest first."""
    query = select(PeppolIncomingDocument).where(PeppolIncomingDocument.company_id == company.id)
    if status is not None:
        query = query.where(PeppolIncomingDocument.status == status)
    if fra is not None:
        fra_dt = datetime(fra.year, fra.month, fra.day, tzinfo=UTC)
        query = query.where(
            or_(
                and_(
                    PeppolIncomingDocument.issue_date.is_not(None),
                    PeppolIncomingDocument.issue_date >= fra,
                ),
                and_(
                    PeppolIncomingDocument.issue_date.is_(None),
                    PeppolIncomingDocument.received_at >= fra_dt,
                ),
            )
        )
    if til is not None:
        next_day = til + timedelta(days=1)
        til_dt = datetime(next_day.year, next_day.month, next_day.day, tzinfo=UTC)
        query = query.where(
            or_(
                and_(
                    PeppolIncomingDocument.issue_date.is_not(None),
                    PeppolIncomingDocument.issue_date <= til,
                ),
                and_(
                    PeppolIncomingDocument.issue_date.is_(None),
                    PeppolIncomingDocument.received_at < til_dt,
                ),
            )
        )
    if sok is not None and sok.strip():
        escaped = sok.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.where(
            or_(
                PeppolIncomingDocument.seller_name.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.seller_orgnr.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.invoice_number.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.payment_reference.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.note.ilike(pattern, escape="\\"),
            )
        )
    rows = await db.scalars(
        query.order_by(PeppolIncomingDocument.received_at.desc(), PeppolIncomingDocument.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(rows)


async def get_incoming(
    db: AsyncSession, *, company: Company, incoming_id: int
) -> PeppolIncomingDocument:
    """One received EHF belonging to ``company``, or :class:`IncomingInvoiceNotFoundError`."""
    document: PeppolIncomingDocument | None = await db.scalar(
        select(PeppolIncomingDocument).where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    return document


async def match_supplier_parties(
    db: AsyncSession, *, company: Company, orgnrs: Sequence[str]
) -> dict[str, int]:
    """Map supplier ``orgnr`` -> ``Party.id`` for ``company``'s existing suppliers."""
    wanted = {orgnr for orgnr in orgnrs if orgnr}
    if not wanted:
        return {}
    rows = await db.scalars(
        select(Party).where(
            Party.company_id == company.id,
            Party.party_type == PartyType.LEVERANDOR,
            Party.orgnr.in_(wanted),
        )
    )
    return {party.orgnr: party.id for party in rows if party.orgnr}


async def dismiss_incoming(
    db: AsyncSession, *, company: Company, incoming_id: int
) -> PeppolIncomingDocument:
    """Dismiss an unbooked incoming EHF (kept in the database, never deleted)."""
    document = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if document.status is IncomingStatus.BOKFORT:
        raise IncomingInvoiceAlreadyBookedError(
            "e-fakturaen er allerede bokført og kan ikke avvises"
        )
    if document.status is not IncomingStatus.AVVIST:
        document.status = IncomingStatus.AVVIST
        document.dismissed_at = utc_now()
        await db.flush()
    return document


async def reopen_incoming(
    db: AsyncSession, *, company: Company, incoming_id: int
) -> PeppolIncomingDocument:
    """Return a dismissed incoming EHF to ``ny`` so it can be booked."""
    document = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if document.status is IncomingStatus.BOKFORT:
        raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
    document.status = IncomingStatus.NY
    document.dismissed_at = None
    await db.flush()
    return document


async def _resolve_or_create_supplier(
    db: AsyncSession, *, company: Company, document: PeppolIncomingDocument
) -> int | None:
    """Find an existing supplier matching ``document.seller_orgnr`` or create one."""
    if document.seller_orgnr:
        existing = await db.scalar(
            select(Party.id).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.LEVERANDOR,
                Party.orgnr == document.seller_orgnr,
            )
        )
        if existing is not None:
            return int(existing)

    # Validate orgnr before passing to create_party; a foreign or test orgnr
    # that fails mod-11 is omitted rather than failing the booking.
    valid_orgnr: str | None = None
    if document.seller_orgnr:
        try:
            valid_orgnr = validate_orgnr(document.seller_orgnr)
        except InvalidOrgnrError:
            valid_orgnr = None

    parsed = ubl_reader.parse_ehf(
        document.ehf_xml.encode("utf-8"), fallback_sender=document.seller_peppol_id
    )
    party = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name=document.seller_name,
        orgnr=valid_orgnr,
        address_line=parsed.seller_address_line,
        postal_code=parsed.seller_postal_code,
        city=parsed.seller_city,
        country=parsed.seller_country,
    )
    return party.id


async def book_incoming(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    incoming_id: int,
    type_code: str | None = None,
    occurred_on: date | None = None,
    gross_amount: Decimal | None = None,
    description: str | None = None,
    tax_code: str | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    party_id: int | None = None,
    create_supplier: bool = False,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    as_supplier_invoice: bool = False,
    due_date: date | None = None,
    payment_reference: str | None = None,
    supplier_bank_account: str | None = None,
    exchange_rate: Decimal | None = None,
    exchange_rate_date: date | None = None,
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
) -> tuple[PeppolIncomingDocument, Transaction]:
    """Book a received EHF into the ledger and archive its readable PDF bilag.

    Locks the incoming row ``FOR UPDATE`` so two concurrent presses cannot book
    the same supplier invoice twice. The PDF attached to the voucher is the
    supplier's embedded PDF when the EHF carried one, or Myntos's rendered A4
    summary otherwise; the original UBL XML remains frozen on this row.

    When ``as_supplier_invoice`` is true, posts an unpaid supplier invoice (or
    supplier credit note) onto account 2400 in journal ``KJOP`` instead of a
    paid cash-flow voucher against 1920/1900, pre-filling due date, KID and
    supplier bank account from the EHF unless overridden.
    """
    document = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if document.status is IncomingStatus.BOKFORT:
        raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
    if document.status is IncomingStatus.AVVIST:
        raise IncomingInvoiceDismissedError(
            "e-fakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    booking_date = occurred_on or document.issue_date
    if booking_date is None:
        raise IncomingInvoiceInvalidError("oppgi dato for bokføringen")

    doc_currency = (document.currency or "NOK").upper()
    booking_currency = "NOK"
    if doc_currency == "NOK":
        if exchange_rate is not None:
            raise IncomingInvoiceInvalidError(
                "valutakurs kan bare oppgis for fakturaer i utenlandsk valuta"
            )
        amount = abs(document.gross_amount) if gross_amount is None else gross_amount
    elif as_supplier_invoice and doc_currency in SUPPORTED_CURRENCIES:
        # When booking an unpaid foreign-currency supplier invoice onto 2400:
        # - If gross_amount is omitted, book in the invoice's original currency
        #   (Norges Bank midkurs is resolved automatically unless exchange_rate
        #   is supplied).
        # - If exchange_rate is supplied alongside gross_amount, treat
        #   gross_amount as the invoice-currency total at that rate.
        # - If gross_amount is supplied without exchange_rate, keep backwards
        #   compatibility by booking that explicit NOK amount in NOK.
        if gross_amount is None:
            booking_currency = doc_currency
            amount = abs(document.gross_amount)
        elif exchange_rate is not None:
            booking_currency = doc_currency
            amount = gross_amount
        else:
            booking_currency = "NOK"
            amount = gross_amount
    else:
        if gross_amount is None:
            raise IncomingInvoiceInvalidError(
                f"fakturaen er i {document.currency}. Oppgi beløpet i norske kroner (NOK) slik det "
                "ble betalt"
            )
        amount = gross_amount

    is_credit_note = document.document_type is IncomingDocumentType.KREDITNOTA
    kind = "kreditnota" if is_credit_note else "faktura"
    text = (description or f"{document.seller_name}, {kind} {document.invoice_number}").strip()[
        :255
    ]
    resolved = await mottak_account_booking.resolve_booking_target(
        db,
        company=company,
        type_code=type_code,
        account_number=account_number,
        tax_code=tax_code,
        occurred_on=booking_date,
        as_supplier_invoice=as_supplier_invoice,
        is_credit_note=is_credit_note,
        forbid_income=True,
    )

    resolved_party_id = party_id
    if resolved_party_id is None and (create_supplier or as_supplier_invoice):
        resolved_party_id = await _resolve_or_create_supplier(
            db, company=company, document=document
        )

    if as_supplier_invoice:
        assert resolved_party_id is not None  # noqa: S101 - created above when missing
        if due_date is not None:
            resolved_due_date = due_date
        elif document.due_date is not None and document.due_date >= booking_date:
            resolved_due_date = document.due_date
        else:
            resolved_due_date = booking_date

        resolved_kid = (
            payment_reference if payment_reference is not None else document.payment_reference
        )
        resolved_bank: str | None = supplier_bank_account
        if resolved_bank is None and document.seller_bank_account:
            try:
                resolved_bank = bankkonto.validate_bank_account(document.seller_bank_account)
            except InvalidBankAccountError:
                resolved_bank = None

        supplier_invoice = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=resolved_party_id,
            invoice_number=document.invoice_number,
            invoice_date=booking_date,
            due_date=resolved_due_date,
            lines=[
                SupplierInvoiceLineInput(
                    type_code=resolved.type_code,
                    gross_amount=amount,
                    tax_code=resolved.tax_code,
                    account_number=resolved.account_number,
                    description=text,
                    dimension_value_ids=tuple(dimension_value_ids),
                )
            ],
            description=text,
            payment_reference=resolved_kid,
            supplier_bank_account=resolved_bank,
            currency=booking_currency,
            exchange_rate=exchange_rate if booking_currency != "NOK" else None,
            exchange_rate_date=exchange_rate_date if booking_currency != "NOK" else None,
            is_credit_note=is_credit_note,
            created_by_user_id=created_by_user_id,
        )
        voucher = supplier_invoice.transaction
    else:
        voucher = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=resolved.type_code,
            occurred_on=booking_date,
            gross_amount=amount,
            description=text,
            tax_code=resolved.tax_code,
            payment_method=payment_method,
            party_pk=resolved_party_id,
            created_by_user_id=created_by_user_id,
            account_number=resolved.account_number,
            dimension_value_ids=dimension_value_ids,
        )
    if created_via_agent_key_id is not None:
        voucher.created_via_agent_key_id = created_via_agent_key_id

    await attach_incoming_ehf_documents(
        db,
        storage,
        company=company,
        voucher=voucher,
        document=document,
        uploaded_by_user_id=created_by_user_id,
    )

    document.status = IncomingStatus.BOKFORT
    document.voucher_id = voucher.id
    document.booked_at = utc_now()
    await db.flush()
    return document, voucher
