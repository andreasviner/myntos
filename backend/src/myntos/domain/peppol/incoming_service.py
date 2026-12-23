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
from myntos.core.formatting import format_decimal
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import AttachmentError
from myntos.domain.faktura.models import SUPPORTED_CURRENCIES
from myntos.domain.ledger import bankkonto, cashflow, kontoplan, posting, vatstatus
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    NO_VAT_CODE,
    PAYABLES_ACCOUNT,
    SUPPLIER_PREPAYMENT_ACCOUNT,
    SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InvalidBankAccountError,
    InvalidOrgnrError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import CompositePart, PaymentMethod
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak import account_booking as mottak_account_booking
from myntos.domain.mottak import voucher_state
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
    reopened_vids: set[int] = set()
    if status in (None, IncomingStatus.NY, IncomingStatus.BOKFORT):
        reopened_vids = await voucher_state.reversed_booked_peppol_vouchers(
            db, company_id=company.id
        )
    query = voucher_state.apply_status_filter(
        select(PeppolIncomingDocument).where(PeppolIncomingDocument.company_id == company.id),
        PeppolIncomingDocument,
        status=status,
        ny_status=IncomingStatus.NY,
        bokfort_status=IncomingStatus.BOKFORT,
        reopened_vids=reopened_vids,
    )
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
    rows = list(
        await db.scalars(
            query.order_by(
                PeppolIncomingDocument.received_at.desc(), PeppolIncomingDocument.id.desc()
            )
            .limit(limit)
            .offset(offset)
        )
    )
    if reopened_vids:
        return [
            voucher_state.project_unbooked_peppol(db, doc)
            if doc.status is IncomingStatus.BOKFORT and doc.voucher_id in reopened_vids
            else doc
            for doc in rows
        ]
    return rows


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
    if document.status is IncomingStatus.BOKFORT and await voucher_state.is_voucher_reversed(
        db, company_id=company.id, voucher_id=document.voucher_id
    ):
        return voucher_state.project_unbooked_peppol(db, document)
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
        if not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=document.voucher_id
        ):
            raise IncomingInvoiceAlreadyBookedError(
                "e-fakturaen er allerede bokført og kan ikke avvises"
            )
        document.voucher_id = None
        document.booked_at = None
    if document.status is not IncomingStatus.AVVIST:
        document.status = IncomingStatus.AVVIST
        document.dismissed_at = utc_now()
        await db.flush()
    return document


async def reopen_incoming(
    db: AsyncSession, *, company: Company, incoming_id: int
) -> PeppolIncomingDocument:
    """Return a dismissed or reversed-voucher incoming EHF to ``ny`` so it can be booked."""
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
        if not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=document.voucher_id
        ):
            raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
        document.voucher_id = None
        document.booked_at = None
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


def check_single_rate_ehf_booking(
    *,
    company: Company,
    document: PeppolIncomingDocument,
    type_code: str,
    tax_code: str | None,
    booking_date: date,
    vat_amount: Decimal | None,
) -> None:
    """Refuse booking a multi-rate EHF with one VAT-bearing code unless split or explicit VAT."""
    if vat_amount is not None:
        return
    if not ubl_reader.has_multiple_tax_subtotals(document.tax_subtotals_json):
        return
    registered = vatstatus.registered_on(company, booking_date)
    if tax_code is not None and tax_code.strip():
        effective_code = tax_code.strip()
    else:
        entry_type = cashflow.get_type(type_code)
        effective_code = vatstatus.default_tax_code(entry_type.default_tax_code, registered)
    if effective_code == NO_VAT_CODE:
        return
    seed = TAX_CODES_BY_CODE.get(effective_code)
    if seed is not None and seed.rate == ZERO and not seed.vat_only:
        return
    rates = ubl_reader.tax_subtotal_rates(document.tax_subtotals_json)
    rates_text = ", ".join(f"{format_decimal(r)} %" for r in rates)
    raise IncomingInvoiceInvalidError(
        f"e-fakturaen har flere ulike mva-satser ({rates_text}) og kan ikke bokføres med "
        f"én mva-kode ({effective_code}) uten å oppgi linjer (lines) eller eksplisitt "
        "mva-beløp (vat_amount). Del beløpet på én linje per mva-sats, eller bruk mva-kode 0 "
        "hvis ingen mva skal fradragsføres"
    )


def _effective_document_gross(document: PeppolIncomingDocument) -> Decimal:
    """Return the invoice's true VAT-inclusive gross value from the document / frozen XML.

    Newly received EHFs already store ``TaxInclusiveAmount`` in ``gross_amount``.
    For rows stored before ``PrepaidAmount`` was handled separately, re-read
    ``TaxInclusiveAmount`` from ``ehf_xml`` when ``PrepaidAmount`` is present so
    cost and input VAT are never understated to the unpaid remainder.
    """
    if "PrepaidAmount" in (document.ehf_xml or ""):
        try:
            parsed = ubl_reader.parse_ehf(
                document.ehf_xml.encode("utf-8"),
                fallback_sender=document.seller_peppol_id,
            )
            if parsed.prepaid_amount != ZERO:
                return parsed.gross_amount
        except ubl_reader.InvalidEhfXmlError:
            pass
    return document.gross_amount


def _effective_document_prepaid(document: PeppolIncomingDocument) -> Decimal:
    """Extract positive ``PrepaidAmount`` from frozen EHF XML when present."""
    if "PrepaidAmount" not in (document.ehf_xml or ""):
        return ZERO
    extras = ubl_reader.extract_document_extras(document.ehf_xml)
    return extras.prepaid_amount if extras.prepaid_amount > ZERO else ZERO


async def _apply_ehf_prepaid_amount(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice: SupplierInvoice,
    booking_date: date,
    prepaid_amount: Decimal,
    created_by_user_id: int | None = None,
) -> None:
    """Offset ``PrepaidAmount`` on account 2400 so remaining payable reflects ``PayableAmount``.

    Full cost and input VAT stay booked on ``TaxInclusiveAmount`` on the purchase
    voucher. Any open registered :class:`SupplierPrepayment` rows for the same
    supplier (NOK) are applied FIFO first; any remaining prepaid amount posts a
    balanced VAT-free settlement voucher ``Dr 2400 (settles_supplier_invoice_pk)``
    / ``Cr 1480 (Forskuddsbetaling til leverandør)`` so accounts payable and
    payment flows never show the full gross amount as unpaid.
    """
    remaining = min(quantize_money(prepaid_amount), supplier_invoice.gross_amount)
    if remaining <= ZERO:
        return

    if supplier_invoice.currency == "NOK":
        open_prepayments, _ = await leverandor_prepayments.list_prepayments(
            db, company=company, party_id=supplier_invoice.party_id
        )
        # Apply oldest open prepayments first (FIFO).
        eligible = sorted(
            (p for p in open_prepayments if p.remaining_amount > ZERO),
            key=lambda p: (p.payment_date, p.id),
        )
        for prep in eligible:
            if remaining <= ZERO:
                break
            chunk = min(remaining, prep.remaining_amount)
            await leverandor_prepayments.apply_prepayment(
                db,
                company=company,
                prepayment_id=prep.id,
                supplier_invoice_id=supplier_invoice.id,
                amount=chunk,
                applied_date=booking_date,
                created_by_user_id=created_by_user_id,
            )
            remaining -= chunk

    if remaining <= ZERO:
        return

    financial_year = await ledger_service.ensure_financial_year(
        db, company, booking_date.year, on=booking_date
    )
    payables_account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == PAYABLES_ACCOUNT,
        )
    )
    if payables_account is None:
        raise ChartIncompleteError(f"kontoplanen mangler konto {PAYABLES_ACCOUNT}")
    prep_account = await kontoplan.ensure_seeded_account(
        db, company=company, number=SUPPLIER_PREPAYMENT_ACCOUNT
    )

    is_foreign = supplier_invoice.currency != "NOK"
    if not is_foreign:
        remaining_nok = remaining
    elif remaining == supplier_invoice.gross_amount:
        remaining_nok = leverandor_service.effective_nok_gross(supplier_invoice)
    else:
        remaining_nok = quantize_money(remaining * supplier_invoice.exchange_rate)

    desc = (
        f"Forskuddsbetalt beløp på EHF-faktura {supplier_invoice.invoice_number}, "
        f"{supplier_invoice.party.name}"
    )[:255]
    journal = await ledger_service.purchase_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=booking_date.month,
        transaction_date=booking_date,
        gl_posting_date=booking_date,
        description=desc,
        voucher_type=SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE,
        source_document_id=supplier_invoice.invoice_number,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = ledger_service._numbered(
        [
            TransactionLine(
                account=payables_account,
                party=supplier_invoice.party,
                description=desc,
                debit=remaining_nok,
                credit=ZERO,
                settles_supplier_invoice_pk=supplier_invoice.id,
                currency_code=supplier_invoice.currency,
                currency_amount=remaining if is_foreign else None,
                exchange_rate=supplier_invoice.exchange_rate if is_foreign else None,
            ),
            TransactionLine(
                account=prep_account,
                party=supplier_invoice.party,
                description=desc,
                debit=ZERO,
                credit=remaining_nok,
                currency_code=supplier_invoice.currency,
                currency_amount=remaining if is_foreign else None,
                exchange_rate=supplier_invoice.exchange_rate if is_foreign else None,
            ),
        ]
    )
    posting.post(tx)
    db.add(tx)
    await db.flush()


def _resolve_credit_note_cashflow_type(type_code: str) -> str:
    """Ensure paid cash-flow booking of a received credit note uses credit-note sign.

    When a caller passes an ordinary purchase/expense category (such as
    ``kontorrekvisita``, direction ``ut``) for an incoming supplier credit note
    or negative-total EHF, map it onto its derived ``refusjon_<code`` twin
    (direction ``inn`` on the same account and VAT code) so cost and input VAT
    are reversed and bank/cash is debited rather than booking a second purchase.
    """
    entry_type = cashflow.get_type(type_code)
    if entry_type.direction is CashFlowDirection.INN:
        return entry_type.code
    twin_code = f"refusjon_{entry_type.code}"
    if twin_code in cashflow.CASH_FLOW_TYPES:
        return twin_code
    raise IncomingInvoiceInvalidError(
        f"kategorien «{entry_type.label}» kan ikke brukes som kreditnota ved "
        "kontantstrømbokføring. Velg en refusjonskategori (for eksempel "
        "refusjon_annen_kostnad) eller bokfør som leverandørkreditnota på konto 2400"
    )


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
    lines: Sequence[CompositePart] | None = None,
    vat_amount: Decimal | None = None,
    allow_duplicate: bool = False,
    extra_mail_ids: Sequence[int] = (),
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
        if not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=document.voucher_id
        ):
            raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
        document.voucher_id = None
        document.booked_at = None
    if document.status is IncomingStatus.AVVIST:
        raise IncomingInvoiceDismissedError(
            "e-fakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    from myntos.domain.mottak import service as mottak_service

    extra_loaded = await mottak_service.lock_and_load_extra_mail_documents(
        db,
        storage,
        company=company,
        mail_ids=extra_mail_ids,
    )

    booking_date = occurred_on or document.issue_date
    if booking_date is None:
        raise IncomingInvoiceInvalidError("oppgi dato for bokføringen")

    has_lines = lines is not None and len(lines) > 0
    if has_lines and vat_amount is not None:
        raise IncomingInvoiceInvalidError(
            "oppgi enten linjer (lines) eller eksplisitt mva-beløp (vat_amount), ikke begge"
        )
    if as_supplier_invoice and vat_amount is not None:
        raise IncomingInvoiceInvalidError(
            "eksplisitt mva-beløp (vat_amount) brukes bare ved kontantstrømbokføring, "
            "ikke leverandørfaktura på konto 2400. Bruk linjer (lines) for blandet mva"
        )

    doc_gross = _effective_document_gross(document)
    doc_prepaid = _effective_document_prepaid(document)
    doc_currency = (document.currency or "NOK").upper()
    booking_currency = "NOK"
    amount: Decimal = abs(doc_gross)
    if doc_currency == "NOK":
        if exchange_rate is not None:
            raise IncomingInvoiceInvalidError(
                "valutakurs kan bare oppgis for fakturaer i utenlandsk valuta"
            )
        amount = abs(doc_gross) if gross_amount is None else gross_amount
    elif as_supplier_invoice and doc_currency in SUPPORTED_CURRENCIES:
        # When booking an unpaid foreign-currency supplier invoice onto 2400:
        # - If gross_amount is omitted, book in the invoice's original currency
        #   (Norges Bank midkurs is resolved automatically unless exchange_rate
        #   is supplied).
        # - If exchange_rate is supplied alongside gross_amount, treat
        #   gross_amount as the invoice-currency total at that rate.
        # - If gross_amount is supplied without exchange_rate, keep backwards
        #   compatibility by booking that explicit NOK amount in NOK.
        if has_lines:
            booking_currency = (
                doc_currency if gross_amount is None or exchange_rate is not None else "NOK"
            )
        elif gross_amount is None:
            booking_currency = doc_currency
            amount = abs(doc_gross)
        elif exchange_rate is not None:
            booking_currency = doc_currency
            amount = gross_amount
        else:
            booking_currency = "NOK"
            amount = gross_amount
    elif not has_lines:
        if gross_amount is None:
            raise IncomingInvoiceInvalidError(
                f"fakturaen er i {document.currency}. Oppgi beløpet i norske kroner (NOK) slik det "
                "ble betalt"
            )
        amount = gross_amount

    # Both explicit UBL CreditNote documents and EHF Invoice documents carrying
    # a negative total (e.g. negative quantity / negative TaxInclusiveAmount)
    # represent supplier credits and must book with credit-note accounting sign,
    # never as a positive purchase.
    is_credit_note = (
        document.document_type is IncomingDocumentType.KREDITNOTA
        or doc_gross < ZERO
        or (doc_gross == ZERO and document.net_amount < ZERO)
    )
    kind = "kreditnota" if is_credit_note else "faktura"
    text = (description or f"{document.seller_name}, {kind} {document.invoice_number}").strip()[
        :255
    ]

    resolved_party_id = party_id
    if resolved_party_id is None and (create_supplier or as_supplier_invoice):
        resolved_party_id = await _resolve_or_create_supplier(
            db, company=company, document=document
        )

    booked_supplier_invoice: SupplierInvoice | None = None
    if has_lines:
        assert lines is not None  # noqa: S101 - guarded by has_lines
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
                payment_reference=resolved_kid,
                supplier_bank_account=resolved_bank,
                currency=booking_currency,
                exchange_rate=exchange_rate if booking_currency != "NOK" else None,
                exchange_rate_date=exchange_rate_date if booking_currency != "NOK" else None,
                is_credit_note=is_credit_note,
                allow_duplicate=allow_duplicate,
                created_by_user_id=created_by_user_id,
            )
            booked_supplier_invoice = supplier_invoice
            voucher = supplier_invoice.transaction
        else:
            effective_parts = list(lines)
            if is_credit_note:
                has_incoming_part = any(
                    cashflow.get_type(part.type_code).direction is CashFlowDirection.INN
                    for part in effective_parts
                )
                if not has_incoming_part:
                    effective_parts = [
                        CompositePart(
                            type_code=_resolve_credit_note_cashflow_type(part.type_code),
                            gross_amount=part.gross_amount,
                            tax_code=part.tax_code,
                            account_number=part.account_number,
                            description=part.description,
                            dimension_value_ids=part.dimension_value_ids,
                            party_pk=part.party_pk,
                        )
                        for part in effective_parts
                    ]
            voucher = await ledger_service.record_composite(
                db,
                company=company,
                occurred_on=booking_date,
                description=text,
                parts=effective_parts,
                payment_method=payment_method,
                party_pk=resolved_party_id,
                created_by_user_id=created_by_user_id,
            )
    else:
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
        check_single_rate_ehf_booking(
            company=company,
            document=document,
            type_code=resolved.type_code,
            tax_code=resolved.tax_code,
            booking_date=booking_date,
            vat_amount=vat_amount,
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
            resolved_bank = supplier_bank_account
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
                allow_duplicate=allow_duplicate,
                created_by_user_id=created_by_user_id,
            )
            booked_supplier_invoice = supplier_invoice
            voucher = supplier_invoice.transaction
        else:
            booking_type_code = (
                _resolve_credit_note_cashflow_type(resolved.type_code)
                if is_credit_note
                else resolved.type_code
            )
            voucher = await ledger_service.record_cash_flow(
                db,
                company=company,
                type_code=booking_type_code,
                occurred_on=booking_date,
                gross_amount=amount,
                description=text,
                tax_code=resolved.tax_code,
                vat_amount=vat_amount,
                payment_method=payment_method,
                party_pk=resolved_party_id,
                created_by_user_id=created_by_user_id,
                account_number=resolved.account_number,
                dimension_value_ids=dimension_value_ids,
            )
    if created_via_agent_key_id is not None:
        voucher.created_via_agent_key_id = created_via_agent_key_id

    if (
        booked_supplier_invoice is not None
        and not is_credit_note
        and doc_prepaid > ZERO
        and booking_currency == doc_currency
        and (gross_amount is None or booked_supplier_invoice.gross_amount == abs(doc_gross))
    ):
        await _apply_ehf_prepaid_amount(
            db,
            company=company,
            supplier_invoice=booked_supplier_invoice,
            booking_date=booking_date,
            prepaid_amount=doc_prepaid,
            created_by_user_id=created_by_user_id,
        )

    await attach_incoming_ehf_documents(
        db,
        storage,
        company=company,
        voucher=voucher,
        document=document,
        uploaded_by_user_id=created_by_user_id,
    )

    now = utc_now()
    document.status = IncomingStatus.BOKFORT
    document.voucher_id = voucher.id
    document.booked_at = now
    if extra_loaded:
        await mottak_service.attach_loaded_mail_documents(
            db,
            storage,
            company=company,
            voucher=voucher,
            loaded_docs=extra_loaded,
            uploaded_by_user_id=created_by_user_id,
            booked_at=now,
        )
    await db.flush()
    return document, voucher
