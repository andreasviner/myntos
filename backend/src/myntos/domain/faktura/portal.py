"""Customer document portal (``/vis-dokument/``), invoice extra attachments,
and EEA outbound document email orchestration.

Every company-scoped helper filters strictly by ``company.id`` and raises 404
when a document belongs to another company. Public portal helpers authenticate
solely by the SHA-256 hash of a 256-bit opaque token and return a sanitized view
containing zero internal company secrets, user identifiers, or unrelated records.
"""

from __future__ import annotations

import hashlib
import html
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.tokens import generate_token, hash_token
from myntos.core import doc_mail
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.doc_mail import (
    DocumentAttachment,
    DocumentMailNotConfiguredError,
    is_eea_doc_mail_configured,
)
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.faktura import ehf as faktura_ehf
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import reminders_pdf
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import unit_label
from myntos.domain.faktura.ehf import (
    CSV_CONTENT_TYPE,
    ODS_CONTENT_TYPE,
    XLSX_CONTENT_TYPE,
    sniff_ehf_attachment_type,
)
from myntos.domain.faktura.errors import ReminderNotFoundError
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    InvoiceReminder,
    SalesDocument,
)
from myntos.domain.faktura.portal_errors import (
    InvalidInvoiceAttachmentError,
    InvalidPortalRequestError,
    InvoiceExtraAttachmentNotFoundError,
    LockedEhfAttachmentError,
    QuoteResponseNotAllowedError,
    ShareLinkInactiveError,
    ShareLinkNotFoundError,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentShareLink,
    InvoiceExtraAttachment,
    ShareDocumentKind,
)
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.faktura.vat import percent
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.tilbud import pdf as tilbud_pdf
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteStatus
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

# Re-exported from domain.faktura.ehf so callers and tests share one source of truth.
__all_mime_exports__ = (CSV_CONTENT_TYPE, XLSX_CONTENT_TYPE, ODS_CONTENT_TYPE)

MAX_EXTRA_ATTACHMENT_BYTES: Final = 10 * 1024 * 1024  # 10 MB per file
MAX_EHF_ATTACHMENTS_TOTAL_BYTES: Final = faktura_ehf.MAX_EHF_ATTACHMENTS_TOTAL_BYTES  # 15 MB total
MAX_EXTRA_ATTACHMENTS_PER_INVOICE: Final = 10
# All six Peppol BIS Billing 3.0 MIME codes (PEPPOL-EN16931-CL001) are supported
# for EHF embedding; WebP remains accepted for portal/email-only attachments.
ALLOWED_EXTRA_ATTACHMENT_TYPES: Final[frozenset[str]] = frozenset(
    faktura_ehf.EHF_ALLOWED_MIME_TYPES | {"image/webp"}
)
DEFAULT_SHARE_LINK_EXPIRY_DAYS: Final = 30
MAX_SHARE_LINK_EXPIRY_DAYS: Final = 365


def is_ehf_compatible_type(content_type: str) -> bool:
    """Whether ``content_type`` is allowed inside Peppol BIS Billing 3.0 EHF XML."""
    return content_type in faktura_ehf.EHF_ALLOWED_MIME_TYPES


def sniff_invoice_attachment_type(content: bytes, filename: str = "") -> str | None:
    """Sniff invoice attachment MIME type from file bytes without trusting HTTP headers.

    Supports PDF, PNG, JPEG, WebP (header magic), XLSX/ODS (central-directory
    inspection of ZIP containers without inflating arbitrary payloads), and CSV
    (plain text with ``.csv`` extension, refusing binary, HTML/SVG/XML, or NUL
    bytes).
    """
    return sniff_ehf_attachment_type(content, filename, allow_webp=True)


@dataclass(frozen=True)
class PublicSellerInfo:
    name: str
    orgnr: str | None
    address_line: str | None
    postal_code: str | None
    city: str | None
    country: str
    vat_registered: bool
    in_foretaksregisteret: bool
    email: str | None
    phone: str | None
    website: str | None


@dataclass(frozen=True)
class PublicBuyerInfo:
    name: str
    orgnr: str | None
    address_line: str | None
    postal_code: str | None
    city: str | None
    country: str
    buyer_reference: str | None


@dataclass(frozen=True)
class PublicLineItem:
    line_no: int
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    discount_percent: Decimal
    tax_rate_percent: Decimal
    net_amount: Decimal
    vat_amount: Decimal


@dataclass(frozen=True)
class PublicSubtotal:
    category: str
    rate_percent: Decimal
    reason: str | None
    taxable_amount: Decimal
    tax_amount: Decimal


@dataclass(frozen=True)
class PublicExtraAttachment:
    id: int
    filename: str
    content_type: str
    size_bytes: int


@dataclass(frozen=True)
class PublicDocumentView:
    """Sanitized invoice or quote payload served on ``/vis-dokument/#token=...``."""

    document_kind: ShareDocumentKind
    document_number: str
    document_subtitle: str
    status: str
    language: str
    currency_code: str
    issue_date: date | None
    delivery_date: date | None
    due_date: date | None
    valid_until: date | None
    order_reference: str | None
    note: str | None
    intro_text: str | None
    terms_text: str | None
    seller: PublicSellerInfo
    buyer: PublicBuyerInfo
    lines: tuple[PublicLineItem, ...]
    subtotals: tuple[PublicSubtotal, ...]
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    # Payment details (only populated for invoices, never for quotes).
    payment_status: str | None
    paid_amount: Decimal | None
    outstanding_amount: Decimal | None
    seller_bank_account: str | None
    seller_iban: str | None
    seller_bic: str | None
    payment_reference: str | None
    # Quote decision state (only populated for quotes).
    can_respond: bool
    is_expired: bool
    accepted_by_name: str | None
    accepted_at: datetime | None
    declined_reason: str | None
    # Read receipt and supplementary downloadable files.
    view_count: int
    first_viewed_at: datetime | None
    last_viewed_at: datetime | None
    extra_attachments: tuple[PublicExtraAttachment, ...]


def portal_url_for_token(raw_token: str) -> str:
    """Build the customer-facing URL carrying the opaque token in the URL fragment."""
    base = get_settings().frontend_base_url.rstrip("/")
    return f"{base}/vis-dokument/#token={raw_token}"


def _format_nok(value: Decimal, currency_code: str = "NOK", *, language: str = "nb") -> str:
    formatted = f"{value.quantize(Decimal('0.01')):,.2f}".replace(",", " ").replace(".", ",")
    if currency_code == "NOK":
        return f"NOK {formatted}" if language == "en" else f"{formatted} kr"
    return f"{currency_code} {formatted}"


# --- Share Links (company-scoped) -------------------------------------------------------


async def create_share_link(
    db: AsyncSession,
    *,
    company: Company,
    document_kind: ShareDocumentKind,
    sales_document_id: int | None = None,
    quote_id: int | None = None,
    expires_in_days: int | None = DEFAULT_SHARE_LINK_EXPIRY_DAYS,
    created_by_user_id: int | None = None,
) -> tuple[DocumentShareLink, str, str]:
    """Create a revocable customer share link, returning ``(link, raw_token, portal_url)``.

    The raw 256-bit token is returned once and never stored; only its SHA-256
    digest lives in ``document_share_link.token_hash``.
    """
    if expires_in_days is not None and not (1 <= expires_in_days <= MAX_SHARE_LINK_EXPIRY_DAYS):
        raise InvalidPortalRequestError(
            f"gyldighetstid må være mellom 1 og {MAX_SHARE_LINK_EXPIRY_DAYS} dager"
        )

    target_doc_id: int | None = None
    target_quote_id: int | None = None
    if document_kind is ShareDocumentKind.FAKTURA:
        if sales_document_id is None or quote_id is not None:
            raise InvalidPortalRequestError(
                "oppgi sales_document_id (og ikke quote_id) for en fakturalenke"
            )
        document = await faktura_service.get_document(
            db, company=company, document_pk=sales_document_id
        )
        if not document.is_issued:
            raise InvalidPortalRequestError(
                "fakturaen er fortsatt et utkast og må utstedes før den kan deles med kunden"
            )
        target_doc_id = document.id
    else:
        if quote_id is None or sales_document_id is not None:
            raise InvalidPortalRequestError(
                "oppgi quote_id (og ikke sales_document_id) for en tilbudslenke"
            )
        quote = await tilbud_service.get_quote(db, company=company, quote_id=quote_id)
        target_quote_id = quote.id

    now = utc_now()
    raw_token = generate_token()
    expires_at = now + timedelta(days=expires_in_days) if expires_in_days is not None else None

    link = DocumentShareLink(
        company_id=company.id,
        document_kind=document_kind,
        sales_document_id=target_doc_id,
        quote_id=target_quote_id,
        token_hash=hash_token(raw_token),
        expires_at=expires_at,
        created_by_user_id=created_by_user_id,
        created_at=now,
    )
    db.add(link)
    await db.flush()
    return link, raw_token, portal_url_for_token(raw_token)


async def list_share_links(
    db: AsyncSession,
    *,
    company: Company,
    document_kind: ShareDocumentKind | None = None,
    sales_document_id: int | None = None,
    quote_id: int | None = None,
    include_revoked: bool = True,
) -> list[DocumentShareLink]:
    """List share links belonging strictly to ``company``, newest first."""
    query = (
        select(DocumentShareLink)
        .options(
            selectinload(DocumentShareLink.sales_document),
            selectinload(DocumentShareLink.quote),
        )
        .where(DocumentShareLink.company_id == company.id)
    )
    if document_kind is not None:
        query = query.where(DocumentShareLink.document_kind == document_kind)
    if sales_document_id is not None:
        query = query.where(DocumentShareLink.sales_document_id == sales_document_id)
    if quote_id is not None:
        query = query.where(DocumentShareLink.quote_id == quote_id)
    if not include_revoked:
        query = query.where(DocumentShareLink.revoked_at.is_(None))
    result = await db.scalars(query.order_by(DocumentShareLink.id.desc()))
    return list(result)


async def revoke_share_link(
    db: AsyncSession,
    *,
    company: Company,
    link_id: int,
) -> DocumentShareLink:
    """Revoke one share link belonging to ``company`` (404 for another company)."""
    link = await db.scalar(
        select(DocumentShareLink).where(
            DocumentShareLink.id == link_id,
            DocumentShareLink.company_id == company.id,
        )
    )
    if link is None:
        raise ShareLinkNotFoundError("finner ikke delingslenken")
    if link.revoked_at is None:
        link.revoked_at = utc_now()
        await db.flush()
    return link


# --- Public Customer Portal (by raw token) ----------------------------------------------


async def _resolve_active_link(db: AsyncSession, raw_token: str) -> DocumentShareLink:
    cleaned = raw_token.strip()
    if not cleaned:
        raise ShareLinkNotFoundError("finner ikke dokumentlenken")
    digest = hash_token(cleaned)
    link = await db.scalar(select(DocumentShareLink).where(DocumentShareLink.token_hash == digest))
    if link is None:
        raise ShareLinkNotFoundError("finner ikke dokumentlenken")
    if link.revoked_at is not None:
        raise ShareLinkInactiveError("denne dokumentlenken er trukket tilbake av avsender")
    if link.expires_at is not None and as_utc(link.expires_at) < utc_now():
        raise ShareLinkInactiveError("denne dokumentlenken er utløpt. Be avsender om en ny lenke")
    return link


async def _load_company_for_link(db: AsyncSession, company_id: int) -> Company:
    company = await db.scalar(
        select(Company).where(Company.id == company_id, Company.closed_at.is_(None))
    )
    if company is None:
        raise ShareLinkNotFoundError("finner ikke dokumentlenken")
    return company


async def _build_public_view(
    db: AsyncSession,
    link: DocumentShareLink,
    company: Company,
) -> PublicDocumentView:
    if link.document_kind is ShareDocumentKind.FAKTURA:
        assert link.sales_document_id is not None  # noqa: S101 - DB check constraint
        document = await db.scalar(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.id == link.sales_document_id,
                SalesDocument.company_id == company.id,
            )
        )
        if document is None:  # pragma: no cover - CASCADE FK prevents orphans
            raise ShareLinkNotFoundError("finner ikke dokumentlenken")
        computed = invoice_totals(document)
        settlement = await payment_service.settlement_of(db, company=company, document=document)
        extra_rows = list(
            await db.scalars(
                select(InvoiceExtraAttachment)
                .where(
                    InvoiceExtraAttachment.company_id == company.id,
                    InvoiceExtraAttachment.sales_document_id == document.id,
                )
                .order_by(InvoiceExtraAttachment.id)
            )
        )

        doc_language = document.language or DEFAULT_LANGUAGE
        if doc_language == "en":
            subtitle = "Credit note" if document.is_credit_note else "Invoice"
        else:
            subtitle = "Kreditnota" if document.is_credit_note else "Faktura"
        payment_status = settlement.state.value if settlement is not None else None
        return PublicDocumentView(
            document_kind=ShareDocumentKind.FAKTURA,
            document_number=document.document_number or str(document.id),
            document_subtitle=subtitle,
            status=payment_status or document.status.value,
            language=document.language or DEFAULT_LANGUAGE,
            currency_code=(document.currency_code or "NOK").upper(),
            issue_date=document.issue_date,
            delivery_date=document.delivery_date,
            due_date=document.due_date,
            valid_until=None,
            order_reference=document.order_reference,
            note=document.note,
            intro_text=None,
            terms_text=None,
            seller=PublicSellerInfo(
                name=document.seller_name,
                orgnr=document.seller_orgnr,
                address_line=document.seller_address_line,
                postal_code=document.seller_postal_code,
                city=document.seller_city,
                country=document.seller_country,
                vat_registered=document.seller_vat_registered,
                in_foretaksregisteret=document.seller_in_foretaksregisteret,
                email=company.email,
                phone=company.phone,
                website=company.website,
            ),
            buyer=PublicBuyerInfo(
                name=document.buyer_name,
                orgnr=document.buyer_orgnr,
                address_line=document.buyer_address_line,
                postal_code=document.buyer_postal_code,
                city=document.buyer_city,
                country=document.buyer_country,
                buyer_reference=document.buyer_reference,
            ),
            lines=tuple(
                PublicLineItem(
                    line_no=line.line_no,
                    description=line.description,
                    quantity=line.quantity,
                    unit=unit_label(
                        line.unit_code,
                        lang=document.language or DEFAULT_LANGUAGE,
                        compact=True,
                    ),
                    unit_price=line.unit_price,
                    discount_percent=percent(line.discount_rate),
                    tax_rate_percent=percent(line.tax_rate),
                    net_amount=line.net_amount,
                    vat_amount=line.vat_amount,
                )
                for line in document.lines
            ),
            subtotals=tuple(
                PublicSubtotal(
                    category=sub.category.value,
                    rate_percent=sub.percent,
                    reason=sub.reason,
                    taxable_amount=sub.taxable_amount,
                    tax_amount=sub.tax_amount,
                )
                for sub in computed.subtotals
            ),
            net_total=computed.tax_exclusive,
            vat_total=computed.tax_total,
            gross_total=computed.payable,
            payment_status=payment_status,
            paid_amount=settlement.paid if settlement is not None else ZERO,
            outstanding_amount=settlement.outstanding if settlement is not None else ZERO,
            seller_bank_account=None if document.is_credit_note else document.seller_bank_account,
            seller_iban=None if document.is_credit_note else document.seller_iban,
            seller_bic=None if document.is_credit_note else document.seller_bic,
            payment_reference=None if document.is_credit_note else document.payment_reference,
            can_respond=False,
            is_expired=False,
            accepted_by_name=link.accepted_by_name,
            accepted_at=as_utc(link.accepted_at) if link.accepted_at is not None else None,
            declined_reason=link.declined_reason,
            view_count=link.view_count,
            first_viewed_at=(
                as_utc(link.first_viewed_at) if link.first_viewed_at is not None else None
            ),
            last_viewed_at=(
                as_utc(link.last_viewed_at) if link.last_viewed_at is not None else None
            ),
            extra_attachments=tuple(
                PublicExtraAttachment(
                    id=item.id,
                    filename=item.filename,
                    content_type=item.content_type,
                    size_bytes=item.size_bytes,
                )
                for item in extra_rows
            ),
        )

    assert link.quote_id is not None  # noqa: S101 - DB check constraint
    quote = await db.scalar(
        select(Quote)
        .options(selectinload(Quote.lines))
        .where(Quote.id == link.quote_id, Quote.company_id == company.id)
    )
    if quote is None:  # pragma: no cover - CASCADE FK prevents orphans
        raise ShareLinkNotFoundError("finner ikke dokumentlenken")

    computed = tilbud_service.quote_totals(quote)
    expired = tilbud_service.is_expired(quote)
    can_respond = quote.status in (QuoteStatus.UTKAST, QuoteStatus.SENDT) and not expired
    subtitle = "Ordrebekreftelse" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "Tilbud"
    resolved_accepted_at = link.accepted_at or quote.accepted_at
    return PublicDocumentView(
        document_kind=ShareDocumentKind.TILBUD,
        document_number=quote.quote_number,
        document_subtitle=subtitle,
        status=quote.status.value,
        language=quote.language or DEFAULT_LANGUAGE,
        currency_code="NOK",
        issue_date=quote.issue_date,
        delivery_date=quote.delivery_date,
        due_date=None,
        valid_until=quote.valid_until,
        order_reference=None,
        note=None,
        intro_text=quote.intro_text,
        terms_text=quote.terms_text,
        seller=PublicSellerInfo(
            name=company.name,
            orgnr=company.orgnr,
            address_line=company.address_line,
            postal_code=company.postal_code,
            city=company.city,
            country=company.country,
            vat_registered=company.vat_registered,
            in_foretaksregisteret=company.in_foretaksregisteret,
            email=company.email,
            phone=company.phone,
            website=company.website,
        ),
        buyer=PublicBuyerInfo(
            name=quote.buyer_name,
            orgnr=quote.buyer_orgnr,
            address_line=quote.buyer_address_line,
            postal_code=quote.buyer_postal_code,
            city=quote.buyer_city,
            country=quote.buyer_country,
            buyer_reference=quote.buyer_reference,
        ),
        lines=tuple(
            PublicLineItem(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                discount_percent=line.discount_percent,
                tax_rate_percent=percent(line.tax_rate),
                net_amount=line.net_amount,
                vat_amount=line.vat_amount,
            )
            for line in quote.lines
        ),
        subtotals=tuple(
            PublicSubtotal(
                category=sub.category.value,
                rate_percent=sub.percent,
                reason=sub.reason,
                taxable_amount=sub.taxable_amount,
                tax_amount=sub.tax_amount,
            )
            for sub in computed.subtotals
        ),
        net_total=computed.tax_exclusive,
        vat_total=computed.tax_total,
        gross_total=computed.payable,
        payment_status=None,
        paid_amount=None,
        outstanding_amount=None,
        seller_bank_account=None,
        seller_iban=None,
        seller_bic=None,
        payment_reference=None,
        can_respond=can_respond,
        is_expired=expired,
        accepted_by_name=link.accepted_by_name,
        accepted_at=(as_utc(resolved_accepted_at) if resolved_accepted_at is not None else None),
        declined_reason=link.declined_reason,
        view_count=link.view_count,
        first_viewed_at=(
            as_utc(link.first_viewed_at) if link.first_viewed_at is not None else None
        ),
        last_viewed_at=(as_utc(link.last_viewed_at) if link.last_viewed_at is not None else None),
        extra_attachments=(),
    )


async def get_public_document(
    db: AsyncSession,
    raw_token: str,
    *,
    record_view: bool = True,
) -> PublicDocumentView:
    """Resolve an active customer share token, record the read receipt, and return the summary."""
    link = await _resolve_active_link(db, raw_token)
    if record_view:
        now = utc_now()
        if link.first_viewed_at is None:
            link.first_viewed_at = now
        link.last_viewed_at = now
        link.view_count += 1
        await db.flush()
    company = await _load_company_for_link(db, link.company_id)
    return await _build_public_view(db, link, company)


async def get_public_document_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    raw_token: str,
) -> tuple[bytes, str]:
    """Stream the rendered PDF for a valid, active share link."""
    link = await _resolve_active_link(db, raw_token)
    company = await _load_company_for_link(db, link.company_id)
    logo = await logo_service.load_logo(storage, company=company)
    if link.document_kind is ShareDocumentKind.FAKTURA:
        assert link.sales_document_id is not None  # noqa: S101
        document = await faktura_service.get_document(
            db, company=company, document_pk=link.sales_document_id
        )
        extras = await list_extra_attachments(db, company=company, document_pk=document.id)
        return (
            faktura_pdf.render(
                document,
                logo=logo,
                attachment_names=[item.filename for item in extras],
            ),
            faktura_pdf.filename_for(document),
        )

    assert link.quote_id is not None  # noqa: S101
    quote = await tilbud_service.get_quote(db, company=company, quote_id=link.quote_id)
    return tilbud_pdf.render(quote, company, logo=logo), tilbud_pdf.filename_for(quote)


async def get_public_extra_attachment(
    db: AsyncSession,
    storage: DocumentStorage,
    raw_token: str,
    attachment_id: int,
) -> tuple[bytes, str, str]:
    """Download one supplementary attachment belonging to a shared invoice."""
    link = await _resolve_active_link(db, raw_token)
    company = await db.get(Company, link.company_id)
    if company is None or company.closed_at is not None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke vedlegget")
    if link.document_kind is not ShareDocumentKind.FAKTURA or link.sales_document_id is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke vedlegget")
    attachment = await db.scalar(
        select(InvoiceExtraAttachment).where(
            InvoiceExtraAttachment.id == attachment_id,
            InvoiceExtraAttachment.company_id == link.company_id,
            InvoiceExtraAttachment.sales_document_id == link.sales_document_id,
        )
    )
    if attachment is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke vedlegget")
    try:
        content = await storage.load(attachment.storage_key)
    except ObjectNotFoundError as exc:
        logger.exception("Missing invoice attachment blob %s for public portal", attachment.id)
        raise InvoiceExtraAttachmentNotFoundError("vedlegget ble ikke funnet i lagringen") from exc
    return content, attachment.filename, attachment.content_type


async def respond_to_public_quote(
    db: AsyncSession,
    raw_token: str,
    *,
    action: str,
    signer_name: str,
    comment: str | None = None,
) -> PublicDocumentView:
    """Customer accepts (``aksepter``) or declines (``avslå`` / ``avsla``) a shared quote.

    Updates :attr:`Quote.status` and the share link decision audit fields in one
    atomic database transaction.
    """
    link = await _resolve_active_link(db, raw_token)
    if link.document_kind is not ShareDocumentKind.TILBUD or link.quote_id is None:
        raise QuoteResponseNotAllowedError(
            "bare tilbud kan aksepteres eller avslås via kundeportalen"
        )

    normalised_action = action.strip().lower().replace("å", "a")
    if normalised_action not in {"aksepter", "avsla"}:
        raise InvalidPortalRequestError("ugyldig svarhandling: velg 'aksepter' eller 'avsla'")

    clean_name = signer_name.strip()
    if not clean_name:
        raise InvalidPortalRequestError("oppgi navn på den som bekrefter svaret")
    if len(clean_name) > 160:
        raise InvalidPortalRequestError("navnet kan ikke være lengre enn 160 tegn")

    clean_comment = (comment or "").strip()[:500] or None

    company = await _load_company_for_link(db, link.company_id)
    quote = await db.scalar(
        select(Quote)
        .options(selectinload(Quote.lines))
        .where(Quote.id == link.quote_id, Quote.company_id == company.id)
        .with_for_update()
    )
    if quote is None:  # pragma: no cover - CASCADE FK prevents orphans
        raise ShareLinkNotFoundError("finner ikke tilbudet")

    if tilbud_service.is_expired(quote):
        raise QuoteResponseNotAllowedError(
            "svarfristen for dette tilbudet har utløpt. Ta kontakt med avsender for nytt tilbud"
        )
    if quote.status not in (QuoteStatus.UTKAST, QuoteStatus.SENDT):
        raise QuoteResponseNotAllowedError(
            f"tilbudet har allerede status «{quote.status.value}» og kan ikke besvares på nytt"
        )

    now = utc_now()
    if normalised_action == "aksepter":
        quote.status = QuoteStatus.AKSEPTERT
        quote.accepted_at = now
        quote.declined_at = None
        link.accepted_by_name = clean_name
        link.accepted_at = now
        link.declined_reason = None
    else:
        quote.status = QuoteStatus.AVSLATT
        quote.declined_at = now
        quote.accepted_at = None
        link.accepted_by_name = clean_name
        link.accepted_at = None
        link.declined_reason = clean_comment

    quote.updated_at = now
    await db.flush()
    return await _build_public_view(db, link, company)


# --- Invoice Extra Attachments ----------------------------------------------------------


async def list_extra_attachments(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
) -> list[InvoiceExtraAttachment]:
    """List supplementary attachments on one sales invoice belonging to ``company``."""
    document = await faktura_service.get_document(db, company=company, document_pk=document_pk)
    rows = await db.scalars(
        select(InvoiceExtraAttachment)
        .where(
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id == document.id,
        )
        .order_by(InvoiceExtraAttachment.id)
    )
    return list(rows)


async def list_extra_attachments_for_documents(
    db: AsyncSession,
    *,
    company: Company,
    document_pks: Sequence[int],
) -> dict[int, list[InvoiceExtraAttachment]]:
    """Batch-load supplementary attachments for a page of invoices in one query."""
    ids = list(dict.fromkeys(document_pks))
    if not ids:
        return {}
    rows = await db.scalars(
        select(InvoiceExtraAttachment)
        .where(
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id.in_(ids),
        )
        .order_by(InvoiceExtraAttachment.sales_document_id, InvoiceExtraAttachment.id)
    )
    grouped: dict[int, list[InvoiceExtraAttachment]] = {}
    for row in rows:
        grouped.setdefault(row.sales_document_id, []).append(row)
    return grouped


async def upload_extra_attachment(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    filename: str,
    content: bytes,
    description: str | None = None,
    uploaded_by_user_id: int | None = None,
) -> InvoiceExtraAttachment:
    """Attach a supplementary file (timesheet, receipt, spreadsheet) to a sales invoice.

    Files with a Peppol-allowed MIME type (PDF, PNG, JPEG, CSV, XLSX, ODS)
    attached to a draft are automatically embedded in the frozen EHF XML when
    the invoice is issued.
    """
    document = await faktura_service.get_document(db, company=company, document_pk=document_pk)
    if not content:
        raise InvalidInvoiceAttachmentError("vedleggsfilen er tom")
    if len(content) > MAX_EXTRA_ATTACHMENT_BYTES:
        raise InvalidInvoiceAttachmentError("vedlegget kan være maks 10 MB")

    detected_type = sniff_invoice_attachment_type(content, filename)
    if detected_type not in ALLOWED_EXTRA_ATTACHMENT_TYPES:
        raise InvalidInvoiceAttachmentError(
            "ugyldig filformat for fakturavedlegg: bare PDF, PNG, JPEG, CSV, XLSX, ODS og WebP "
            "er støttet"
        )

    existing = await list_extra_attachments(db, company=company, document_pk=document.id)
    if len(existing) >= MAX_EXTRA_ATTACHMENTS_PER_INVOICE:
        raise InvalidInvoiceAttachmentError(
            f"en faktura kan ha maks {MAX_EXTRA_ATTACHMENTS_PER_INVOICE} ekstra vedlegg"
        )

    if not document.is_issued and is_ehf_compatible_type(detected_type):
        existing_ehf_bytes = sum(
            item.size_bytes for item in existing if is_ehf_compatible_type(item.content_type)
        )
        if existing_ehf_bytes + len(content) > MAX_EHF_ATTACHMENTS_TOTAL_BYTES:
            max_mb = MAX_EHF_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)
            raise InvalidInvoiceAttachmentError(
                f"samlet størrelse på vedlegg til EHF-faktura kan være maks {max_mb} MB"
            )

    clean_filename = (filename or "vedlegg.pdf").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not clean_filename:
        clean_filename = "vedlegg.pdf"
    clean_filename = clean_filename[:255]
    clean_description = (description or "").strip()[:255] or None

    storage_key = await storage.save(
        content=content,
        filename=clean_filename,
        content_type=detected_type,
    )
    attachment = InvoiceExtraAttachment(
        company_id=company.id,
        sales_document_id=document.id,
        filename=clean_filename,
        content_type=detected_type,
        size_bytes=len(content),
        storage_key=storage_key,
        sha256=hashlib.sha256(content).hexdigest(),
        description=clean_description,
        included_in_ehf=False,
        uploaded_by_user_id=uploaded_by_user_id,
        created_at=utc_now(),
    )
    db.add(attachment)
    await db.flush()
    return attachment


async def get_extra_attachment_bytes(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    attachment_id: int,
) -> tuple[bytes, InvoiceExtraAttachment]:
    """Read one supplementary attachment strictly scoped to company and invoice."""
    document = await faktura_service.get_document(db, company=company, document_pk=document_pk)
    attachment = await db.scalar(
        select(InvoiceExtraAttachment).where(
            InvoiceExtraAttachment.id == attachment_id,
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id == document.id,
        )
    )
    if attachment is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke fakturavedlegget")
    try:
        data = await storage.load(attachment.storage_key)
    except ObjectNotFoundError as exc:
        logger.exception("Missing invoice attachment blob %s", attachment.id)
        raise InvoiceExtraAttachmentNotFoundError("vedlegget ble ikke funnet i lagringen") from exc
    return data, attachment


async def delete_extra_attachment(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    attachment_id: int,
) -> None:
    """Delete one supplementary invoice attachment from DB and best-effort storage."""
    document = await faktura_service.get_document(db, company=company, document_pk=document_pk)
    attachment = await db.scalar(
        select(InvoiceExtraAttachment).where(
            InvoiceExtraAttachment.id == attachment_id,
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id == document.id,
        )
    )
    if attachment is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke fakturavedlegget")
    if attachment.included_in_ehf:
        raise LockedEhfAttachmentError(
            "vedlegget er innebygd i den utstedte EHF-fakturaen og kan ikke slettes"
        )
    key = attachment.storage_key
    await db.delete(attachment)
    await db.flush()
    try:
        await storage.delete(key)
    except Exception:  # pragma: no cover - best-effort storage cleanup
        logger.exception("Could not delete extra invoice attachment blob %s", key)


# --- Outbound EEA Document Email --------------------------------------------------------


def _compose_email_bodies(
    *,
    heading: str,
    seller_name: str,
    summary_lines: list[str],
    custom_message: str | None,
    portal_url: str | None,
    language: str = "nb",
) -> tuple[str, str]:
    is_en = language == "en"
    portal_prefix = (
        "View and download the document here:" if is_en else "Se og last ned dokumentet her:"
    )
    cta_label = "Open document" if is_en else "Åpne dokumentet"
    sign_off = "Best regards," if is_en else "Med vennlig hilsen,"
    html_lang = "en" if is_en else "nb"

    text_parts = [heading, "", *summary_lines]
    if custom_message:
        text_parts.extend(["", custom_message.strip()])
    if portal_url:
        text_parts.extend(["", f"{portal_prefix} {portal_url}"])
    text_parts.extend(["", f"{sign_off}\n{seller_name}"])
    text_body = "\n".join(text_parts)

    html_summary = "".join(
        f"<li style='margin:0 0 4px'>{html.escape(item)}</li>" for item in summary_lines
    )
    html_custom = (
        f"<p style='white-space:pre-line'>{html.escape(custom_message.strip())}</p>"
        if custom_message and custom_message.strip()
        else ""
    )
    html_cta = (
        f"<p style='margin:20px 0'><a href='{html.escape(portal_url)}' "
        "style='display:inline-block;padding:10px 18px;background:#0b7a61;color:#ffffff;"
        "text-decoration:none;border-radius:8px;font-weight:600'>"
        f"{cta_label}</a></p>"
        if portal_url
        else ""
    )
    html_body = (
        f"<!doctype html><html lang='{html_lang}'><body style='font-family:system-ui,sans-serif;"
        "color:#10201c;line-height:1.5'>"
        f"<h2 style='margin:0 0 12px'>{html.escape(heading)}</h2>"
        f"<ul style='padding-left:18px;margin:0 0 12px'>{html_summary}</ul>"
        f"{html_custom}{html_cta}"
        f"<p style='color:#52645d;margin-top:20px'>{sign_off}<br>"
        f"{html.escape(seller_name)}</p></body></html>"
    )
    return text_body, html_body


async def send_company_document_email(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_kind: DocumentEmailKind,
    document_ref_id: int,
    recipient_email: str,
    subject: str | None = None,
    message: str | None = None,
    include_share_link: bool = True,
    include_pdf: bool = True,
    include_extra_attachments: bool = True,
    sent_by_user_id: int | None = None,
) -> tuple[DocumentEmailLog, str | None]:
    """Send an invoice, quote, or reminder via the EEA document email transport.

    Fails closed with :class:`DocumentMailNotConfiguredError` (HTTP 503) before
    creating any share link when no EEA provider is configured.
    """
    if not is_eea_doc_mail_configured():
        raise DocumentMailNotConfiguredError

    attachments: list[DocumentAttachment] = []
    portal_url: str | None = None
    summary_lines: list[str] = []
    default_subject = ""
    heading = ""
    email_language = "nb"
    pending_quote_send: Quote | None = None

    if document_kind is DocumentEmailKind.FAKTURA:
        document = await faktura_service.get_document(
            db, company=company, document_pk=document_ref_id
        )
        if not document.is_issued:
            raise InvalidPortalRequestError(
                "fakturaen er et utkast og må utstedes før den kan sendes på e-post"
            )
        computed = invoice_totals(document)
        email_language = "en" if (document.language or DEFAULT_LANGUAGE) == "en" else "nb"
        currency_code = (document.currency_code or "NOK").upper()
        doc_no = document.document_number or str(document.id)
        if email_language == "en":
            doc_label = "Credit note" if document.is_credit_note else "Invoice"
            default_subject = f"{doc_label} {doc_no} from {company.name}"
            heading = f"{doc_label} {doc_no} from {company.name}"
            summary_lines.append(
                f"Amount: {_format_nok(computed.payable, currency_code, language='en')}"
            )
            if document.due_date is not None and not document.is_credit_note:
                summary_lines.append(f"Due date: {document.due_date.isoformat()}")
            if document.seller_bank_account and not document.is_credit_note:
                summary_lines.append(f"Account number: {document.seller_bank_account}")
            if document.seller_iban and not document.is_credit_note:
                summary_lines.append(f"IBAN: {format_iban(document.seller_iban)}")
            if document.seller_bic and not document.is_credit_note:
                summary_lines.append(f"BIC/SWIFT: {document.seller_bic}")
            if document.payment_reference and not document.is_credit_note:
                summary_lines.append(f"KID: {document.payment_reference}")
        else:
            doc_label = "Kreditnota" if document.is_credit_note else "Faktura"
            default_subject = f"{doc_label} {doc_no} fra {company.name}"
            heading = f"{doc_label} {doc_no} fra {company.name}"
            summary_lines.append(f"Beløp: {_format_nok(computed.payable, currency_code)}")
            if document.due_date is not None and not document.is_credit_note:
                summary_lines.append(f"Forfallsdato: {document.due_date.isoformat()}")
            if document.seller_bank_account and not document.is_credit_note:
                summary_lines.append(f"Kontonummer: {document.seller_bank_account}")
            if currency_code != "NOK" and not document.is_credit_note:
                if document.seller_iban:
                    summary_lines.append(f"IBAN: {format_iban(document.seller_iban)}")
                if document.seller_bic:
                    summary_lines.append(f"BIC/SWIFT: {document.seller_bic}")
            if document.payment_reference and not document.is_credit_note:
                summary_lines.append(f"KID: {document.payment_reference}")

        extras = await list_extra_attachments(db, company=company, document_pk=document.id)
        if include_pdf:
            logo = await logo_service.load_logo(storage, company=company)
            pdf_bytes = faktura_pdf.render(
                document,
                logo=logo,
                attachment_names=[item.filename for item in extras],
            )
            attachments.append(
                DocumentAttachment(
                    filename=faktura_pdf.filename_for(document),
                    data=pdf_bytes,
                    content_type=PDF_CONTENT_TYPE,
                )
            )
        if include_extra_attachments:
            for item in extras:
                try:
                    raw = await storage.load(item.storage_key)
                except ObjectNotFoundError:
                    logger.exception(
                        "Missing invoice attachment blob %s during email send", item.id
                    )
                    continue
                attachments.append(
                    DocumentAttachment(
                        filename=item.filename,
                        data=raw,
                        content_type=item.content_type,
                    )
                )
        if include_share_link:
            _, _, portal_url = await create_share_link(
                db,
                company=company,
                document_kind=ShareDocumentKind.FAKTURA,
                sales_document_id=document.id,
                created_by_user_id=sent_by_user_id,
            )

    elif document_kind is DocumentEmailKind.TILBUD:
        quote = await tilbud_service.get_quote(db, company=company, quote_id=document_ref_id)
        computed = tilbud_service.quote_totals(quote)
        email_language = "en" if (quote.language or DEFAULT_LANGUAGE) == "en" else "nb"
        if email_language == "en":
            kind_label = (
                "Order confirmation" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "Quote"
            )
            default_subject = f"{kind_label} {quote.quote_number} from {company.name}"
            heading = f"{kind_label} {quote.quote_number} from {company.name}"
            summary_lines.append(f"Total incl. VAT: {_format_nok(computed.payable, language='en')}")
            if quote.valid_until is not None and quote.kind is QuoteKind.TILBUD:
                summary_lines.append(f"Valid until: {quote.valid_until.isoformat()}")
            if quote.delivery_date is not None:
                summary_lines.append(f"Delivery date: {quote.delivery_date.isoformat()}")
        else:
            kind_label = (
                "Ordrebekreftelse" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "Tilbud"
            )
            default_subject = f"{kind_label} {quote.quote_number} fra {company.name}"
            heading = f"{kind_label} {quote.quote_number} fra {company.name}"
            summary_lines.append(f"Totalt inkl. mva: {_format_nok(computed.payable)}")
            if quote.valid_until is not None and quote.kind is QuoteKind.TILBUD:
                summary_lines.append(f"Svarfrist: {quote.valid_until.isoformat()}")
            if quote.delivery_date is not None:
                summary_lines.append(f"Leveringsdato: {quote.delivery_date.isoformat()}")

        if include_pdf:
            logo = await logo_service.load_logo(storage, company=company)
            pdf_bytes = tilbud_pdf.render(quote, company, logo=logo)
            attachments.append(
                DocumentAttachment(
                    filename=tilbud_pdf.filename_for(quote),
                    data=pdf_bytes,
                    content_type=PDF_CONTENT_TYPE,
                )
            )
        if include_share_link:
            _, _, portal_url = await create_share_link(
                db,
                company=company,
                document_kind=ShareDocumentKind.TILBUD,
                quote_id=quote.id,
                created_by_user_id=sent_by_user_id,
            )
        # Defer QuoteStatus.UTKAST -> SENDT until doc_mail confirms delivery below.
        if quote.status is QuoteStatus.UTKAST:
            pending_quote_send = quote

    elif document_kind is DocumentEmailKind.PURRING:
        reminder = await db.scalar(
            select(InvoiceReminder).where(
                InvoiceReminder.id == document_ref_id,
                InvoiceReminder.company_id == company.id,
            )
        )
        if reminder is None:
            raise ReminderNotFoundError("finner ikke purringen")
        document = await faktura_service.get_document(
            db, company=company, document_pk=reminder.sales_document_id
        )
        email_language = "en" if (document.language or DEFAULT_LANGUAGE) == "en" else "nb"
        doc_no = document.document_number or str(document.id)
        if email_language == "en":
            kind_titles_en = {
                "betalingspaminnelse": "Payment reminder",
                "purring": "Overdue notice",
                "inkassovarsel": "Debt collection notice",
            }
            kind_title = kind_titles_en.get(reminder.kind.value, "Payment reminder")
            default_subject = f"{kind_title} for invoice {doc_no} from {company.name}"
            heading = f"{kind_title} #{reminder.sequence_no} for invoice {doc_no}"
            summary_lines.append(f"Total due: {_format_nok(reminder.total_amount, language='en')}")
            summary_lines.append(f"New due date: {reminder.new_due_date.isoformat()}")
            if document.seller_bank_account:
                summary_lines.append(f"Account number: {document.seller_bank_account}")
            if document.payment_reference:
                summary_lines.append(f"KID: {document.payment_reference}")
        else:
            kind_titles = {
                "betalingspaminnelse": "Betalingspåminnelse",
                "purring": "Purring",
                "inkassovarsel": "Inkassovarsel",
            }
            kind_title = kind_titles.get(reminder.kind.value, "Purring")
            default_subject = f"{kind_title} på faktura {doc_no} fra {company.name}"
            heading = f"{kind_title} nr. {reminder.sequence_no} for faktura {doc_no}"
            summary_lines.append(f"Totalt å betale: {_format_nok(reminder.total_amount)}")
            summary_lines.append(f"Ny forfallsdato: {reminder.new_due_date.isoformat()}")
            if document.seller_bank_account:
                summary_lines.append(f"Kontonummer: {document.seller_bank_account}")
            if document.payment_reference:
                summary_lines.append(f"KID: {document.payment_reference}")
        if include_pdf:
            pdf_bytes = await storage.load(reminder.pdf_storage_key)
            attachments.append(
                DocumentAttachment(
                    filename=reminders_pdf.filename_for_reminder(
                        document, reminder.kind, reminder.sequence_no
                    ),
                    data=pdf_bytes,
                    content_type=PDF_CONTENT_TYPE,
                )
            )
        if include_share_link:
            _, _, portal_url = await create_share_link(
                db,
                company=company,
                document_kind=ShareDocumentKind.FAKTURA,
                sales_document_id=document.id,
                created_by_user_id=sent_by_user_id,
            )

    else:
        raise InvalidPortalRequestError(
            "e-postutsendelse fra utsendelsesportalen støtter faktura, tilbud og purring"
        )

    final_subject = (subject or "").strip() or default_subject
    text_body, html_body = _compose_email_bodies(
        heading=heading,
        seller_name=company.name,
        summary_lines=summary_lines,
        custom_message=message,
        portal_url=portal_url,
        language=email_language,
    )
    result = await doc_mail.send_document_email(
        db,
        company_id=company.id,
        document_kind=document_kind,
        document_ref_id=document_ref_id,
        recipient_email=recipient_email,
        subject=final_subject,
        text_body=text_body,
        html_body=html_body,
        attachments=attachments,
        reply_to=company.email,
        sender_name=company.name,
        sent_by_user_id=sent_by_user_id,
    )
    if pending_quote_send is not None and result.sent:
        now = utc_now()
        pending_quote_send.status = QuoteStatus.SENDT
        pending_quote_send.sent_at = now
        pending_quote_send.updated_at = now
        await db.flush()
    return result.log, portal_url


async def list_document_email_logs(
    db: AsyncSession,
    *,
    company: Company,
    document_kind: DocumentEmailKind | None = None,
    limit: int = 100,
) -> list[DocumentEmailLog]:
    """List outbound document email logs strictly scoped to ``company``."""
    query = select(DocumentEmailLog).where(DocumentEmailLog.company_id == company.id)
    if document_kind is not None:
        query = query.where(DocumentEmailLog.document_kind == document_kind)
    rows = await db.scalars(
        query.order_by(DocumentEmailLog.sent_at.desc(), DocumentEmailLog.id.desc()).limit(limit)
    )
    return list(rows)
