"""Customer document portal (``/vis-dokument/``), invoice extra attachments,
and EEA outbound document email orchestration.

Every company-scoped helper filters strictly by ``company.id`` and raises 404
when a document belongs to another company. Public portal helpers authenticate
solely by the SHA-256 hash of a 256-bit opaque token and return a sanitized view
containing zero internal company secrets, user identifiers, or unrelated records.
"""

from __future__ import annotations

import hmac
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.db.session import release_db_before_io
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura._portal_attachments import (
    ALLOWED_EXTRA_ATTACHMENT_TYPES as ALLOWED_EXTRA_ATTACHMENT_TYPES,
)
from myntos.domain.faktura._portal_attachments import (
    MAX_EHF_ATTACHMENTS_TOTAL_BYTES as MAX_EHF_ATTACHMENTS_TOTAL_BYTES,
)
from myntos.domain.faktura._portal_attachments import (
    MAX_EXTRA_ATTACHMENT_BYTES as MAX_EXTRA_ATTACHMENT_BYTES,
)
from myntos.domain.faktura._portal_attachments import (
    MAX_EXTRA_ATTACHMENTS_PER_INVOICE as MAX_EXTRA_ATTACHMENTS_PER_INVOICE,
)
from myntos.domain.faktura._portal_attachments import (
    delete_extra_attachment as delete_extra_attachment,
)
from myntos.domain.faktura._portal_attachments import (
    get_extra_attachment_bytes as get_extra_attachment_bytes,
)
from myntos.domain.faktura._portal_attachments import (
    is_ehf_compatible_type as is_ehf_compatible_type,
)
from myntos.domain.faktura._portal_attachments import (
    list_extra_attachments as list_extra_attachments,
)
from myntos.domain.faktura._portal_attachments import (
    list_extra_attachments_for_documents as list_extra_attachments_for_documents,
)
from myntos.domain.faktura._portal_attachments import (
    sniff_invoice_attachment_type as sniff_invoice_attachment_type,
)
from myntos.domain.faktura._portal_attachments import (
    upload_extra_attachment as upload_extra_attachment,
)
from myntos.domain.faktura.catalogue import unit_label
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    SalesDocument,
)
from myntos.domain.faktura.portal_errors import (
    InvalidPortalRequestError,
    InvoiceExtraAttachmentNotFoundError,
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
from myntos.domain.faktura.service._common import _MAX_PG_INT32
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.faktura.vat import clean_decimal, percent
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.tilbud import pdf as tilbud_pdf
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteStatus
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

DEFAULT_SHARE_LINK_EXPIRY_DAYS: Final = 30
MAX_SHARE_LINK_EXPIRY_DAYS: Final = 365
_CONTROL_WS_RE: Final = re.compile(r"[\r\n\t]+")
_CONTROL_STRIP_RE: Final = re.compile(r"[\x00-\x1f\x7f]")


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
    content_fingerprint: str | None = None


def portal_url_for_token(raw_token: str) -> str:
    """Build the customer-facing URL carrying the opaque token in the URL fragment."""
    base = get_settings().frontend_base_url.rstrip("/")
    return f"{base}/vis-dokument/#token={raw_token}"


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
    require_non_test_company(company, feature="Delingslenker til kunder")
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
    limit: int | None = None,
    offset: int = 0,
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
        if sales_document_id < 1 or sales_document_id > _MAX_PG_INT32:
            return []
        query = query.where(DocumentShareLink.sales_document_id == sales_document_id)
    if quote_id is not None:
        if quote_id < 1 or quote_id > _MAX_PG_INT32:
            return []
        query = query.where(DocumentShareLink.quote_id == quote_id)
    if not include_revoked:
        query = query.where(DocumentShareLink.revoked_at.is_(None))
    ordered = query.order_by(DocumentShareLink.id.desc())
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    result = await db.scalars(ordered)
    return list(result)


async def revoke_share_link(
    db: AsyncSession,
    *,
    company: Company,
    link_id: int,
    allowed_kind: ShareDocumentKind | None = None,
) -> DocumentShareLink:
    """Revoke one share link belonging to ``company`` (404 for another company)."""
    if link_id < 1 or link_id > _MAX_PG_INT32:
        raise ShareLinkNotFoundError("finner ikke delingslenken")
    link = await db.scalar(
        select(DocumentShareLink)
        .where(
            DocumentShareLink.id == link_id,
            DocumentShareLink.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if link is None:
        raise ShareLinkNotFoundError("finner ikke delingslenken")
    if allowed_kind is not None and link.document_kind is not allowed_kind:
        from myntos.domain.identity.errors import PermissionDeniedError

        raise PermissionDeniedError(
            f"role may only revoke share links for '{allowed_kind.value}' documents"
        )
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
    # Join against active (non-closed) companies BEFORE checking revoked/expired so
    # a deleted company always answers the same 404 as an unknown token
    # (docs/company-isolation.md) and never leaks 400 share_link_inactive.
    link = await db.scalar(
        select(DocumentShareLink)
        .join(Company, Company.id == DocumentShareLink.company_id)
        .where(
            DocumentShareLink.token_hash == digest,
            Company.closed_at.is_(None),
        )
    )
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
                    quantity=clean_decimal(line.quantity),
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
    quote_lang = quote.language or DEFAULT_LANGUAGE
    if quote_lang == "en":
        subtitle = "Order confirmation" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "Quote"
    else:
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
                quantity=clean_decimal(line.quantity),
                unit=line.unit,
                unit_price=line.unit_price,
                discount_percent=clean_decimal(line.discount_percent),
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
        content_fingerprint=tilbud_service.quote_content_fingerprint(quote),
    )


async def get_public_document(
    db: AsyncSession,
    raw_token: str,
    *,
    record_view: bool = True,
) -> PublicDocumentView:
    """Resolve an active customer share token, record the read receipt, and return the summary."""
    link = await _resolve_active_link(db, raw_token)
    company = await _load_company_for_link(db, link.company_id)
    if record_view:
        now = utc_now()
        await db.execute(
            update(DocumentShareLink)
            .where(
                DocumentShareLink.id == link.id,
                DocumentShareLink.company_id == company.id,
                DocumentShareLink.revoked_at.is_(None),
                or_(
                    DocumentShareLink.expires_at.is_(None),
                    DocumentShareLink.expires_at >= now,
                ),
            )
            .values(
                first_viewed_at=func.coalesce(DocumentShareLink.first_viewed_at, now),
                last_viewed_at=now,
                view_count=DocumentShareLink.view_count + 1,
            )
            .execution_options(synchronize_session=False)
        )
        # Re-select rather than db.refresh(link) so a concurrent cascade delete
        # (e.g. quote deletion) answers a clean 404 instead of 500 InvalidRequestError.
        refreshed = await db.scalar(
            select(DocumentShareLink)
            .where(
                DocumentShareLink.id == link.id,
                DocumentShareLink.company_id == company.id,
            )
            .execution_options(populate_existing=True)
        )
        if refreshed is None:
            raise ShareLinkNotFoundError("finner ikke dokumentlenken")
        if refreshed.revoked_at is not None:
            raise ShareLinkInactiveError("denne dokumentlenken er trukket tilbake av avsender")
        if refreshed.expires_at is not None and as_utc(refreshed.expires_at) < now:
            raise ShareLinkInactiveError(
                "denne dokumentlenken er utløpt. Be avsender om en ny lenke"
            )
        link = refreshed
    return await _build_public_view(db, link, company)


async def get_public_document_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    raw_token: str,
) -> tuple[bytes, str]:
    """Stream the rendered PDF for a valid, active share link."""
    link = await _resolve_active_link(db, raw_token)
    company = await _load_company_for_link(db, link.company_id)
    if link.document_kind is ShareDocumentKind.FAKTURA:
        assert link.sales_document_id is not None  # noqa: S101
        document = await faktura_service.get_document(
            db, company=company, document_pk=link.sales_document_id
        )
        extras = await list_extra_attachments(db, company=company, document_pk=document.id)
        attachment_names = [item.filename for item in extras]
        await release_db_before_io(db)
        logo = await logo_service.load_logo(storage, company=company)
        return (
            faktura_pdf.render(
                document,
                logo=logo,
                attachment_names=attachment_names,
                is_test=bool(getattr(company, "is_test", False)),
            ),
            faktura_pdf.filename_for(document),
        )

    assert link.quote_id is not None  # noqa: S101
    quote = await tilbud_service.get_quote(db, company=company, quote_id=link.quote_id)
    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=company)
    return tilbud_pdf.render(quote, company, logo=logo), tilbud_pdf.filename_for(quote)


async def get_public_extra_attachment(
    db: AsyncSession,
    storage: DocumentStorage,
    raw_token: str,
    attachment_id: int,
) -> tuple[bytes, str, str]:
    """Download one supplementary attachment belonging to a shared invoice."""
    link = await _resolve_active_link(db, raw_token)
    company = await db.scalar(
        select(Company).where(Company.id == link.company_id, Company.closed_at.is_(None))
    )
    if company is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke vedlegget")
    if link.document_kind is not ShareDocumentKind.FAKTURA or link.sales_document_id is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke vedlegget")
    if attachment_id < 1 or attachment_id > _MAX_PG_INT32:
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
    storage_key = attachment.storage_key
    filename = attachment.filename
    content_type = attachment.content_type
    att_id = attachment.id
    await release_db_before_io(db)
    try:
        content = await storage.load(storage_key)
    except ObjectNotFoundError as exc:
        logger.exception("Missing invoice attachment blob %s for public portal", att_id)
        raise InvoiceExtraAttachmentNotFoundError("vedlegget ble ikke funnet i lagringen") from exc
    return content, filename, content_type


async def respond_to_public_quote(
    db: AsyncSession,
    raw_token: str,
    *,
    action: str,
    signer_name: str,
    comment: str | None = None,
    expected_fingerprint: str | None = None,
) -> PublicDocumentView:
    """Customer accepts (``aksepter``) or declines (``avslå`` / ``avsla``) a shared quote.

    Updates :attr:`Quote.status` and the share link decision audit fields in one
    atomic database transaction. When ``expected_fingerprint`` is provided on
    acceptance, verifies it against the quote's current SHA-256 content
    fingerprint while holding ``FOR UPDATE`` on the quote row and raises 409
    :class:`QuoteResponseNotAllowedError` if the quote changed after loading.
    """
    link = await _resolve_active_link(db, raw_token)
    if link.document_kind is not ShareDocumentKind.TILBUD or link.quote_id is None:
        raise QuoteResponseNotAllowedError(
            "bare tilbud kan aksepteres eller avslås via kundeportalen"
        )

    normalised_action = action.strip().lower().replace("å", "a")
    if normalised_action not in {"aksepter", "avsla"}:
        raise InvalidPortalRequestError("ugyldig svarhandling: velg 'aksepter' eller 'avsla'")

    clean_name = _CONTROL_STRIP_RE.sub("", _CONTROL_WS_RE.sub(" ", signer_name)).strip()
    if not clean_name:
        raise InvalidPortalRequestError("oppgi navn på den som bekrefter svaret")
    if len(clean_name) > 160:
        raise InvalidPortalRequestError("navnet kan ikke være lengre enn 160 tegn")

    clean_comment = strip_illegal_xml_chars(comment or "").strip()[:500] or None

    company = await _load_company_for_link(db, link.company_id)
    quote = await db.scalar(
        select(Quote)
        .options(selectinload(Quote.lines))
        .where(Quote.id == link.quote_id, Quote.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if quote is None:  # pragma: no cover - CASCADE FK prevents orphans
        raise ShareLinkNotFoundError("finner ikke tilbudet")

    # Re-lock and re-verify the share link after acquiring Quote FOR UPDATE so a
    # concurrent revoke_share_link() cannot lose the race to a customer decision.
    locked_link = await db.scalar(
        select(DocumentShareLink)
        .where(DocumentShareLink.id == link.id, DocumentShareLink.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_link is None:
        raise ShareLinkNotFoundError("finner ikke dokumentlenken")
    if locked_link.revoked_at is not None:
        raise ShareLinkInactiveError("denne dokumentlenken er trukket tilbake av avsender")
    if locked_link.expires_at is not None and as_utc(locked_link.expires_at) < utc_now():
        raise ShareLinkInactiveError("denne dokumentlenken er utløpt. Be avsender om en ny lenke")
    link = locked_link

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
        current_fp = tilbud_service.quote_content_fingerprint(quote)
        supplied_fp = (expected_fingerprint or "").strip().lower()
        if not supplied_fp:
            raise QuoteResponseNotAllowedError(
                "tilbudet må bekreftes med gyldig kontrollsum (expected_fingerprint). "
                "Last inn tilbudet på nytt før du aksepterer"
            )
        if not hmac.compare_digest(supplied_fp.encode("utf-8"), current_fp.encode("utf-8")):
            raise QuoteResponseNotAllowedError(
                "tilbudet ble endret etter at du åpnet det. Last inn siden på nytt og kontroller "
                "innholdet før du aksepterer"
            )
        quote.status = QuoteStatus.AKSEPTERT
        quote.accepted_at = now
        quote.accepted_fingerprint = current_fp
        quote.declined_at = None
        link.accepted_by_name = clean_name
        link.accepted_at = now
        link.declined_reason = None
    else:
        quote.status = QuoteStatus.AVSLATT
        quote.declined_at = now
        quote.accepted_at = None
        quote.accepted_fingerprint = None
        link.accepted_by_name = clean_name
        link.accepted_at = None
        link.declined_reason = clean_comment

    quote.updated_at = now
    await db.flush()
    return await _build_public_view(db, link, company)


# --- Outbound EEA Document Email --------------------------------------------------------


async def send_company_document_email(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_kind: DocumentEmailKind,
    document_ref_id: int,
    recipient_email: str,
    bcc_email: str | None = None,
    subject: str | None = None,
    message: str | None = None,
    include_share_link: bool = True,
    include_pdf: bool = True,
    include_extra_attachments: bool = True,
    sent_by_user_id: int | None = None,
) -> tuple[DocumentEmailLog, str | None]:
    """Send an invoice, quote, or reminder via the EEA document email transport."""
    return await portal_delivery.send_company_document_email(
        db,
        storage,
        company=company,
        document_kind=document_kind,
        document_ref_id=document_ref_id,
        recipient_email=recipient_email,
        bcc_email=bcc_email,
        subject=subject,
        message=message,
        include_share_link=include_share_link,
        include_pdf=include_pdf,
        include_extra_attachments=include_extra_attachments,
        sent_by_user_id=sent_by_user_id,
        list_extra_attachments=list_extra_attachments,
        portal_url_for_token=portal_url_for_token,
    )


list_document_email_logs = portal_delivery.list_document_email_logs
