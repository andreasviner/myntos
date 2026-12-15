"""Customer document portal, EEA outbound document email, pakkseddel PDFs,
invoice extra attachments, customer groups, mass draft invoicing, scheduled
auto-purring plans, and debt-collection (inkasso) hand-off exports.

Two routers are combined into :data:`router`:

1. ``company_router`` (tag ``utsendelse``) under
   ``/companies/{company_id}/utsendelse/...``, authenticated via
   :data:`CurrentCompany` with strict ``company_id`` isolation and explicit
   agent key scopes (``KEY_READ``, ``key_write``, ``key_post``, ``key_send``).
2. ``public_router`` (tag ``vis_dokument``) under ``/vis-dokument/{token}...``,
   serving unauthenticated, token-authenticated customer portal views, PDF
   downloads, and online quote acceptance/decline actions. Closed to agent keys
   (no ``openapi_extra`` scope; documented for ``_NOT_FOR_AGENTS``).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    DbSession,
    Storage,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.clock import as_utc
from myntos.core.doc_mail import eea_doc_mail_provider, is_eea_doc_mail_configured
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import pakkseddel as pakkseddel_pdf
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    DEFAULT_UNIT_CODE,
    MAX_INVOICE_NOTE_LENGTH,
    ReminderKind,
)
from myntos.domain.faktura.portal import PublicDocumentView
from myntos.domain.faktura.portal_models import (
    CustomerGroup,
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
    InvoiceExtraAttachment,
    ShareDocumentKind,
)
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.tilbud import service as tilbud_service

company_router = APIRouter(tags=["utsendelse"])
public_router = APIRouter(tags=["vis_dokument"])


# --- Schemas: Share Links & Public Portal ----------------------------------------------


class CreateShareLinkRequest(BaseModel):
    document_kind: ShareDocumentKind
    sales_document_id: int | None = None
    quote_id: int | None = None
    expires_in_days: int | None = Field(default=30, ge=1, le=365)


class ShareLinkResponse(BaseModel):
    id: int
    company_id: int
    document_kind: ShareDocumentKind
    sales_document_id: int | None
    quote_id: int | None
    document_number: str | None
    buyer_name: str | None
    expires_at: datetime | None
    revoked_at: datetime | None
    is_active: bool
    first_viewed_at: datetime | None
    last_viewed_at: datetime | None
    view_count: int
    accepted_by_name: str | None
    accepted_at: datetime | None
    declined_reason: str | None
    created_at: datetime


class CreatedShareLinkResponse(ShareLinkResponse):
    """Returned once on creation with the raw opaque token and customer portal URL."""

    token: str
    portal_url: str


class PublicSellerResponse(BaseModel):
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


class PublicBuyerResponse(BaseModel):
    name: str
    orgnr: str | None
    address_line: str | None
    postal_code: str | None
    city: str | None
    country: str
    buyer_reference: str | None


class PublicLineResponse(BaseModel):
    line_no: int
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    discount_percent: Decimal
    tax_rate_percent: Decimal
    net_amount: Decimal
    vat_amount: Decimal


class PublicSubtotalResponse(BaseModel):
    category: str
    rate_percent: Decimal
    reason: str | None
    taxable_amount: Decimal
    tax_amount: Decimal


class PublicExtraAttachmentResponse(BaseModel):
    id: int
    filename: str
    content_type: str
    size_bytes: int


class PublicDocumentResponse(BaseModel):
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
    seller: PublicSellerResponse
    buyer: PublicBuyerResponse
    lines: list[PublicLineResponse]
    subtotals: list[PublicSubtotalResponse]
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    payment_status: str | None
    paid_amount: Decimal | None
    outstanding_amount: Decimal | None
    seller_bank_account: str | None
    seller_iban: str | None
    seller_bic: str | None
    payment_reference: str | None
    can_respond: bool
    is_expired: bool
    accepted_by_name: str | None
    accepted_at: datetime | None
    declined_reason: str | None
    view_count: int
    first_viewed_at: datetime | None
    last_viewed_at: datetime | None
    extra_attachments: list[PublicExtraAttachmentResponse]


class PublicQuoteRespondRequest(BaseModel):
    action: Literal["aksepter", "avsla", "avslå"]
    signer_name: str = Field(min_length=1, max_length=160)
    comment: str | None = Field(default=None, max_length=500)


# --- Schemas: EEA Document Email --------------------------------------------------------


class EeaEmailStatusResponse(BaseModel):
    company_id: int
    configured: bool
    provider: Literal["smtp", "http", "none"]
    uses_cloudflare: bool = False
    guidance: str


class SendDocumentEmailRequest(BaseModel):
    document_kind: Literal["faktura", "tilbud", "purring"]
    document_ref_id: int = Field(gt=0)
    # Validated in domain/core/doc_mail.py so short/invalid input returns a
    # localized 422 domain refusal rather than a raw Pydantic min_length 422.
    recipient_email: str = Field(max_length=255)
    subject: str | None = Field(default=None, max_length=255)
    message: str | None = Field(default=None, max_length=4000)
    include_share_link: bool = True
    include_pdf: bool = True
    include_extra_attachments: bool = True


class DocumentEmailLogResponse(BaseModel):
    id: int
    company_id: int
    document_kind: DocumentEmailKind
    document_ref_id: int
    recipient_email: str
    subject: str
    status: DocumentEmailStatus
    error_message: str | None
    sent_at: datetime


class SendDocumentEmailResponse(BaseModel):
    company_id: int
    log: DocumentEmailLogResponse
    portal_url: str | None


# --- Schemas: Invoice Extra Attachments -------------------------------------------------


class InvoiceExtraAttachmentResponse(BaseModel):
    id: int
    company_id: int
    sales_document_id: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    description: str | None = None
    ehf_compatible: bool = True
    included_in_ehf: bool = False
    created_at: datetime


# --- Schemas: Customer Groups & Mass Invoicing ------------------------------------------


class CustomerGroupMemberResponse(BaseModel):
    party_id: int
    party_code: str
    name: str
    orgnr: str | None
    city: str | None
    added_at: datetime


class CustomerGroupResponse(BaseModel):
    id: int
    company_id: int
    name: str
    description: str | None
    default_payment_terms_days: int
    member_count: int
    members: list[CustomerGroupMemberResponse]
    created_at: datetime
    updated_at: datetime


class CreateCustomerGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    default_payment_terms_days: int = Field(default=14, ge=0, le=365)


class UpdateCustomerGroupRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    default_payment_terms_days: int | None = Field(default=None, ge=0, le=365)


class AddGroupMembersRequest(BaseModel):
    party_ids: list[int] = Field(min_length=1, max_length=250)


class MassInvoiceLinePayload(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    quantity: Decimal = Field(gt=0)
    unit_price: Decimal = Field(ge=0)
    tax_code: str = Field(min_length=1, max_length=32)
    unit_code: str = Field(default=DEFAULT_UNIT_CODE, max_length=8)
    discount_percent: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    income_account_number: str | None = Field(default=None, max_length=32)

    def to_input(self) -> LineInput:
        return LineInput(
            description=self.description,
            quantity=self.quantity,
            unit_price=self.unit_price,
            tax_code=self.tax_code,
            unit_code=self.unit_code,
            discount_rate=self.discount_percent / Decimal(100),
            income_account_number=self.income_account_number,
        )


class MassInvoiceRequest(BaseModel):
    due_days: int | None = Field(default=None, ge=0, le=365)
    delivery_date: date | None = None
    delivery_place: str | None = Field(default=None, max_length=255)
    order_reference: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    language: str | None = Field(default=None, max_length=8)
    currency_code: str = Field(default="NOK", min_length=3, max_length=3)
    exchange_rate: Decimal | None = None
    exchange_rate_date: date | None = None
    lines: list[MassInvoiceLinePayload] = Field(min_length=1, max_length=100)


class MassInvoiceDraftItem(BaseModel):
    document_id: int
    party_id: int | None
    buyer_name: str
    status: str
    due_date: date | None
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal


class MassInvoiceResponse(BaseModel):
    company_id: int
    group_id: int
    group_name: str
    draft_count: int
    total_gross: Decimal
    drafts: list[MassInvoiceDraftItem]


# --- Schemas: Auto-Purring Plan & Inkasso Export ----------------------------------------


class AutoPurringPlanResponse(BaseModel):
    company_id: int
    enabled: bool
    reminder_days_after_due: int
    purring_days_after_due: int
    inkassovarsel_days_after_due: int
    include_default_interest: bool
    auto_email_via_eea: bool
    updated_at: datetime | None


class UpdateAutoPurringPlanRequest(BaseModel):
    enabled: bool
    reminder_days_after_due: int = Field(default=7, ge=1, le=180)
    purring_days_after_due: int = Field(default=15, ge=14, le=365)
    inkassovarsel_days_after_due: int = Field(default=30, ge=14, le=365)
    include_default_interest: bool = True
    auto_email_via_eea: bool = False


class DueAutoPurringItemResponse(BaseModel):
    document_id: int
    document_number: str
    buyer_name: str
    due_date: date
    days_overdue: int
    recommended_kind: ReminderKind
    sequence_no: int
    new_due_date: date
    principal_amount: Decimal
    fee_amount: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    allowed: bool
    blocking_reason: str | None
    warnings: list[str]


class AutoPurringPreviewResponse(BaseModel):
    company_id: int
    as_of_date: date
    plan: AutoPurringPlanResponse
    due_count: int
    items: list[DueAutoPurringItemResponse]


class RunAutoPurringRequest(BaseModel):
    document_ids: list[int] | None = None
    recipient_emails: dict[int, str] | None = None
    send_emails: bool = False


class CreatedAutoPurringResponse(BaseModel):
    document_id: int
    document_number: str
    buyer_name: str
    reminder_id: int
    kind: ReminderKind
    sequence_no: int
    fee_amount: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    voucher_no: str | None
    email_sent: bool
    email_error: str | None


class RunAutoPurringResponse(BaseModel):
    company_id: int
    as_of_date: date
    created_count: int
    created: list[CreatedAutoPurringResponse]
    skipped_document_ids: list[int]


class InkassoExportRequest(BaseModel):
    document_ids: list[int] | None = None


class InkassoReminderHistoryResponse(BaseModel):
    sequence_no: int
    kind: ReminderKind
    sent_date: date
    new_due_date: date
    fee_amount: Decimal
    interest_amount: Decimal


class InkassoCaseResponse(BaseModel):
    document_id: int
    document_number: str
    issue_date: date | None
    due_date: date | None
    days_overdue: int
    currency_code: str
    payment_reference: str | None
    debtor_name: str
    debtor_orgnr: str | None
    debtor_address_line: str | None
    debtor_postal_code: str | None
    debtor_city: str | None
    debtor_country: str
    original_amount: Decimal
    paid_amount: Decimal
    remaining_principal: Decimal
    booked_fees: Decimal
    booked_interest: Decimal
    accrued_unbilled_interest: Decimal
    statutory_interest_rate_percent: Decimal
    total_claim_amount: Decimal
    has_inkassovarsel: bool
    inkassovarsel_sent_date: date | None
    inkassovarsel_deadline: date | None
    ready_for_inkasso: bool
    warnings: list[str]
    reminders: list[InkassoReminderHistoryResponse]


class InkassoExportResponse(BaseModel):
    company_id: int
    exported_at: datetime
    as_of_date: date
    creditor_name: str
    creditor_orgnr: str | None
    creditor_bank_account: str | None
    creditor_iban: str | None
    case_count: int
    total_principal: Decimal
    total_fees: Decimal
    total_interest: Decimal
    total_claim: Decimal
    cases: list[InkassoCaseResponse]
    csv_filename: str
    csv_content: str


# --- Serialisers ------------------------------------------------------------------------


def _link_is_active(link: DocumentShareLink) -> bool:
    if link.revoked_at is not None:
        return False
    if link.expires_at is not None:
        from myntos.core.clock import utc_now

        if as_utc(link.expires_at) < utc_now():
            return False
    return True


def _share_link_response(link: DocumentShareLink) -> ShareLinkResponse:
    doc_number: str | None = None
    buyer_name: str | None = None
    if link.document_kind is ShareDocumentKind.FAKTURA and link.sales_document is not None:
        doc_number = link.sales_document.document_number
        buyer_name = link.sales_document.buyer_name
    elif link.document_kind is ShareDocumentKind.TILBUD and link.quote is not None:
        doc_number = link.quote.quote_number
        buyer_name = link.quote.buyer_name
    return ShareLinkResponse(
        id=link.id,
        company_id=link.company_id,
        document_kind=link.document_kind,
        sales_document_id=link.sales_document_id,
        quote_id=link.quote_id,
        document_number=doc_number,
        buyer_name=buyer_name,
        expires_at=as_utc(link.expires_at) if link.expires_at is not None else None,
        revoked_at=as_utc(link.revoked_at) if link.revoked_at is not None else None,
        is_active=_link_is_active(link),
        first_viewed_at=(
            as_utc(link.first_viewed_at) if link.first_viewed_at is not None else None
        ),
        last_viewed_at=(as_utc(link.last_viewed_at) if link.last_viewed_at is not None else None),
        view_count=link.view_count,
        accepted_by_name=link.accepted_by_name,
        accepted_at=as_utc(link.accepted_at) if link.accepted_at is not None else None,
        declined_reason=link.declined_reason,
        created_at=as_utc(link.created_at),
    )


def _public_view_response(view: PublicDocumentView) -> PublicDocumentResponse:
    return PublicDocumentResponse(
        document_kind=view.document_kind,
        document_number=view.document_number,
        document_subtitle=view.document_subtitle,
        status=view.status,
        language=view.language,
        currency_code=view.currency_code,
        issue_date=view.issue_date,
        delivery_date=view.delivery_date,
        due_date=view.due_date,
        valid_until=view.valid_until,
        order_reference=view.order_reference,
        note=view.note,
        intro_text=view.intro_text,
        terms_text=view.terms_text,
        seller=PublicSellerResponse(
            name=view.seller.name,
            orgnr=view.seller.orgnr,
            address_line=view.seller.address_line,
            postal_code=view.seller.postal_code,
            city=view.seller.city,
            country=view.seller.country,
            vat_registered=view.seller.vat_registered,
            in_foretaksregisteret=view.seller.in_foretaksregisteret,
            email=view.seller.email,
            phone=view.seller.phone,
            website=view.seller.website,
        ),
        buyer=PublicBuyerResponse(
            name=view.buyer.name,
            orgnr=view.buyer.orgnr,
            address_line=view.buyer.address_line,
            postal_code=view.buyer.postal_code,
            city=view.buyer.city,
            country=view.buyer.country,
            buyer_reference=view.buyer.buyer_reference,
        ),
        lines=[
            PublicLineResponse(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                discount_percent=line.discount_percent,
                tax_rate_percent=line.tax_rate_percent,
                net_amount=line.net_amount,
                vat_amount=line.vat_amount,
            )
            for line in view.lines
        ],
        subtotals=[
            PublicSubtotalResponse(
                category=sub.category,
                rate_percent=sub.rate_percent,
                reason=sub.reason,
                taxable_amount=sub.taxable_amount,
                tax_amount=sub.tax_amount,
            )
            for sub in view.subtotals
        ],
        net_total=view.net_total,
        vat_total=view.vat_total,
        gross_total=view.gross_total,
        payment_status=view.payment_status,
        paid_amount=view.paid_amount,
        outstanding_amount=view.outstanding_amount,
        seller_bank_account=view.seller_bank_account,
        seller_iban=view.seller_iban,
        seller_bic=view.seller_bic,
        payment_reference=view.payment_reference,
        can_respond=view.can_respond,
        is_expired=view.is_expired,
        accepted_by_name=view.accepted_by_name,
        accepted_at=view.accepted_at,
        declined_reason=view.declined_reason,
        view_count=view.view_count,
        first_viewed_at=view.first_viewed_at,
        last_viewed_at=view.last_viewed_at,
        extra_attachments=[
            PublicExtraAttachmentResponse(
                id=att.id,
                filename=att.filename,
                content_type=att.content_type,
                size_bytes=att.size_bytes,
            )
            for att in view.extra_attachments
        ],
    )


def _email_log_response(log: DocumentEmailLog) -> DocumentEmailLogResponse:
    return DocumentEmailLogResponse(
        id=log.id,
        company_id=log.company_id,
        document_kind=log.document_kind,
        document_ref_id=log.document_ref_id,
        recipient_email=log.recipient_email,
        subject=log.subject,
        status=log.status,
        error_message=log.error_message,
        sent_at=as_utc(log.sent_at),
    )


def _extra_attachment_response(att: InvoiceExtraAttachment) -> InvoiceExtraAttachmentResponse:
    return InvoiceExtraAttachmentResponse(
        id=att.id,
        company_id=att.company_id,
        sales_document_id=att.sales_document_id,
        filename=att.filename,
        content_type=att.content_type,
        size_bytes=att.size_bytes,
        sha256=att.sha256,
        description=att.description,
        ehf_compatible=portal_service.is_ehf_compatible_type(att.content_type),
        included_in_ehf=att.included_in_ehf,
        created_at=as_utc(att.created_at),
    )


def _group_response(group: CustomerGroup) -> CustomerGroupResponse:
    members = sorted(
        group.members,
        key=lambda m: (m.party.name.lower(), m.party_id),
    )
    return CustomerGroupResponse(
        id=group.id,
        company_id=group.company_id,
        name=group.name,
        description=group.description,
        default_payment_terms_days=group.default_payment_terms_days,
        member_count=len(members),
        members=[
            CustomerGroupMemberResponse(
                party_id=m.party_id,
                party_code=m.party.party_id,
                name=m.party.name,
                orgnr=m.party.orgnr,
                city=m.party.city,
                added_at=as_utc(m.added_at),
            )
            for m in members
        ],
        created_at=as_utc(group.created_at),
        updated_at=as_utc(group.updated_at),
    )


def _plan_response(view: mass_service.AutoPurringPlanView) -> AutoPurringPlanResponse:
    return AutoPurringPlanResponse(
        company_id=view.company_id,
        enabled=view.enabled,
        reminder_days_after_due=view.reminder_days_after_due,
        purring_days_after_due=view.purring_days_after_due,
        inkassovarsel_days_after_due=view.inkassovarsel_days_after_due,
        include_default_interest=view.include_default_interest,
        auto_email_via_eea=view.auto_email_via_eea,
        updated_at=view.updated_at,
    )


# --- Company Routes: Share Links --------------------------------------------------------


@company_router.post(
    "/companies/{company_id}/utsendelse/delingslenker",
    status_code=status.HTTP_201_CREATED,
    summary="Create customer share link for an invoice or quote",
    openapi_extra=key_write("opprette kundelenke til dokument"),
)
async def create_delingslenke(
    payload: CreateShareLinkRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CreatedShareLinkResponse:
    """Create a revocable customer portal share link (delingslenke) for an issued invoice
    (faktura) or quote (tilbud).

    Generates a 256-bit opaque URL-safe token returned once in ``token`` and embedded in
    ``portal_url`` as a URL fragment (``/vis-dokument/#token=...``) so it never leaks into
    server access logs or Referer headers. Only the SHA-256 digest is stored in the database.
    Draft sales invoices cannot be shared until issued.

    Refusals: 404 ``invoice_not_found`` or ``quote_not_found`` if the target does not belong
    to this company; 422 ``invalid_portal_request`` for draft invoices or invalid expiry days.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    link, raw_token, portal_url = await portal_service.create_share_link(
        db,
        company=context.company,
        document_kind=payload.document_kind,
        sales_document_id=payload.sales_document_id,
        quote_id=payload.quote_id,
        expires_in_days=payload.expires_in_days,
        created_by_user_id=context.membership.user_id,
    )
    # Reload relationships for document_number / buyer_name in response.
    links = await portal_service.list_share_links(
        db,
        company=context.company,
        document_kind=link.document_kind,
        sales_document_id=link.sales_document_id,
        quote_id=link.quote_id,
    )
    loaded = next((item for item in links if item.id == link.id), link)
    base = _share_link_response(loaded)
    return CreatedShareLinkResponse(**base.model_dump(), token=raw_token, portal_url=portal_url)


@company_router.get(
    "/companies/{company_id}/utsendelse/delingslenker",
    summary="List document share links and customer read receipts",
    openapi_extra=KEY_READ,
)
async def list_delingslenker(
    context: CurrentCompany,
    db: DbSession,
    document_kind: Annotated[ShareDocumentKind | None, Query()] = None,
    sales_document_id: Annotated[int | None, Query(gt=0)] = None,
    quote_id: Annotated[int | None, Query(gt=0)] = None,
    include_revoked: Annotated[bool, Query()] = True,
) -> list[ShareLinkResponse]:
    """List customer portal share links (delingslenker) for the company, including read
    receipts (``first_viewed_at``, ``last_viewed_at``, ``view_count``) and customer quote
    decisions (``accepted_by_name``, ``accepted_at``, ``declined_reason``).

    Raw tokens are never stored or returned again after initial creation. Filter optionally
    by ``document_kind`` (``faktura`` or ``tilbud``), ``sales_document_id``, ``quote_id``,
    or ``include_revoked``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await portal_service.list_share_links(
        db,
        company=context.company,
        document_kind=document_kind,
        sales_document_id=sales_document_id,
        quote_id=quote_id,
        include_revoked=include_revoked,
    )
    return [_share_link_response(item) for item in items]


@company_router.delete(
    "/companies/{company_id}/utsendelse/delingslenker/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a customer share link",
    openapi_extra=key_write("trekke tilbake kundelenke"),
)
async def revoke_delingslenke(
    link_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Revoke an active customer portal share link (delingslenke) immediately.

    Sets ``revoked_at`` so any further public requests to the token are refused while keeping
    the read-receipt audit trail intact.

    Refusals: 404 ``share_link_not_found`` if ``link_id`` does not belong to this company.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await portal_service.revoke_share_link(db, company=context.company, link_id=link_id)


# --- Company Routes: EEA Outbound Document Email ----------------------------------------


@company_router.get(
    "/companies/{company_id}/utsendelse/epost/status",
    summary="Check EEA outbound document email configuration status",
    openapi_extra=KEY_READ,
)
async def get_epost_status(context: CurrentCompany) -> EeaEmailStatusResponse:
    """Report whether a dedicated EEA-compliant outbound document mail transport (SMTP over
    TLS/STARTTLS or EEA HTTP relay) is configured for sending invoices, quotes, and reminders.

    Myntos strictly separates accounting document email from Cloudflare account mail so
    bookkeeping data never leaves the EEA. Never exposes credentials. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    configured = is_eea_doc_mail_configured()
    provider = eea_doc_mail_provider()
    guidance = (
        f"EØS-dokument-e-post er aktiv ({provider.upper()}). Regnskapsdokumenter sendes aldri via "
        "Cloudflare-kontoepost."
        if configured
        else (
            "EØS-dokument-e-post er ikke konfigurert. Sett EEA_DOC_MAIL_SMTP_HOST og "
            "EEA_DOC_MAIL_SMTP_FROM (eller EEA_DOC_MAIL_HTTP_URL og EEA_DOC_MAIL_HTTP_API_KEY) "
            "i .env for å sende dokumenter direkte på e-post."
        )
    )
    return EeaEmailStatusResponse(
        company_id=context.company.id,
        configured=configured,
        provider=provider,
        uses_cloudflare=False,
        guidance=guidance,
    )


@company_router.post(
    "/companies/{company_id}/utsendelse/epost/send",
    status_code=status.HTTP_201_CREATED,
    summary="Send an invoice, quote, or reminder via EEA document email",
    openapi_extra=key_send("sende dokument på e-post"),
)
async def send_dokument_epost(
    payload: SendDocumentEmailRequest,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> SendDocumentEmailResponse:
    """Send an issued invoice (faktura), quote (tilbud), or payment reminder (purring) by email
    through the dedicated EEA outbound mail provider, optionally attaching the PDF, extra
    invoice attachments, and a customer portal share link.

    Always writes an immutable audit row in ``document_email_log``. For AI agent keys, this
    route carries ``key_send`` and always waits for human approval on ``/godkjenning/`` because
    sent emails cannot be recalled.

    Refusals: 503 ``document_mail_not_configured`` when no EEA mail transport is configured
    (never falls back to Cloudflare); 404 when the referenced document is not in this company;
    422 ``invalid_portal_request`` for draft invoices or invalid recipient email addresses.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    log, portal_url = await portal_service.send_company_document_email(
        db,
        storage,
        company=context.company,
        document_kind=DocumentEmailKind(payload.document_kind),
        document_ref_id=payload.document_ref_id,
        recipient_email=payload.recipient_email,
        subject=payload.subject,
        message=payload.message,
        include_share_link=payload.include_share_link,
        include_pdf=payload.include_pdf,
        include_extra_attachments=payload.include_extra_attachments,
        sent_by_user_id=context.membership.user_id,
    )
    return SendDocumentEmailResponse(
        company_id=context.company.id,
        log=_email_log_response(log),
        portal_url=portal_url,
    )


@company_router.get(
    "/companies/{company_id}/utsendelse/epost/logg",
    summary="List EEA outbound document email audit log",
    openapi_extra=KEY_READ,
)
async def list_epost_logg(
    context: CurrentCompany,
    db: DbSession,
    document_kind: Annotated[DocumentEmailKind | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[DocumentEmailLogResponse]:
    """List the outbound document email audit trail (epostlogg) for the company, newest first.

    Shows recipient address, subject, document type/reference id, delivery status (``sendt``
    or ``feilet``), error message on failure, and timestamp. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    logs = await portal_service.list_document_email_logs(
        db, company=context.company, document_kind=document_kind, limit=limit
    )
    return [_email_log_response(item) for item in logs]


# --- Company Routes: Pakkseddel PDFs ----------------------------------------------------


@company_router.get(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/pakkseddel.pdf",
    summary="Download packing slip (pakkseddel) PDF for an invoice",
    openapi_extra=KEY_READ,
)
async def download_faktura_pakkseddel(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    vis_priser: Annotated[bool, Query()] = False,
) -> Response:
    """Download an A4 packing slip / delivery note PDF (pakkseddel / følgeseddel) generated
    from a sales invoice belonging to the company.

    Prints seller, delivery address, delivery date, references, line descriptions, quantities,
    units, warehouse control checkboxes, and a physical receiver signature block. Prices are
    omitted by default; pass ``vis_priser=true`` to include net unit prices and line totals.

    Refusals: 404 ``invoice_not_found`` if ``document_id`` does not belong to this company.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    logo = await logo_service.load_logo(storage, company=context.company)
    pdf_bytes = pakkseddel_pdf.render_for_invoice(document, include_prices=vis_priser, logo=logo)
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=pakkseddel_pdf.filename_for_invoice_pakkseddel(document),
    )


@company_router.get(
    "/companies/{company_id}/utsendelse/tilbud/{quote_id}/pakkseddel.pdf",
    summary="Download packing slip (pakkseddel) PDF for a quote or order",
    openapi_extra=KEY_READ,
)
async def download_tilbud_pakkseddel(
    quote_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    vis_priser: Annotated[bool, Query()] = False,
) -> Response:
    """Download an A4 packing slip / delivery note PDF (pakkseddel / følgeseddel) generated
    from a quote (tilbud) or order confirmation (ordrebekreftelse) belonging to the company.

    Omits prices by default and includes item quantities, control checkboxes, and a receiver
    signature block. Pass ``vis_priser=true`` to include net prices.

    Refusals: 404 ``quote_not_found`` if ``quote_id`` does not belong to this company.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    quote = await tilbud_service.get_quote(db, company=context.company, quote_id=quote_id)
    logo = await logo_service.load_logo(storage, company=context.company)
    pdf_bytes = pakkseddel_pdf.render_for_quote(
        quote, context.company, include_prices=vis_priser, logo=logo
    )
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=pakkseddel_pdf.filename_for_quote_pakkseddel(quote),
    )


# --- Company Routes: Invoice Extra Attachments ------------------------------------------


@company_router.get(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg",
    summary="List extra attachments on an invoice (EHF, portal, and email)",
    openapi_extra=KEY_READ,
)
async def list_faktura_vedlegg(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> list[InvoiceExtraAttachmentResponse]:
    """List supplementary files (timesheets, contracts, specifications, spreadsheets)
    attached to a sales invoice.

    Files with a Peppol-allowed MIME type (PDF, PNG, JPEG, CSV, XLSX, ODS)
    attached while the invoice is a draft are embedded in the frozen EHF XML
    (``cac:AdditionalDocumentReference``) at issue time and marked
    ``included_in_ehf: true``. All attachments are also available on
    ``/vis-dokument/`` and in EEA emails.

    Distinct from ledger voucher documentation in ``/bilag/``. Refusals: 404
    ``invoice_not_found`` when ``document_id`` does not belong to this company.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document_id
    )
    return [_extra_attachment_response(item) for item in items]


@company_router.post(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg",
    status_code=status.HTTP_201_CREATED,
    summary="Upload an extra attachment to an invoice (embedded in EHF if uploaded on a draft)",
    openapi_extra=key_write("laste opp vedlegg til faktura"),
)
async def upload_faktura_vedlegg(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File(...)],
    description: Annotated[str | None, Form()] = None,
) -> InvoiceExtraAttachmentResponse:
    """Upload a supplementary attachment (PDF, PNG, JPEG, CSV, XLSX, ODS, or WebP;
    up to 10 MB per file, max 10 files per invoice, max 15 MB total for EHF on
    drafts) to travel alongside the sales invoice.

    When uploaded on a draft invoice in a Peppol BIS Billing 3.0 format
    (PDF, PNG, JPEG, CSV, XLSX, or ODS; ``ehf_compatible: true``), the file is
    automatically embedded as Base64 inside ``cac:AdditionalDocumentReference``
    when the invoice is issued and delivered with the EHF over Peppol. Optional
    ``description`` is written to ``cbc:DocumentDescription``. Attachments
    uploaded after issue (or in WebP) are available on ``/vis-dokument/`` and
    in EEA emails only.

    File format is verified from file content rather than the client-supplied
    Content-Type. Refusals: 404 ``invoice_not_found``; 422
    ``invalid_invoice_attachment`` for empty, oversized, or unsupported files.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read()
    attachment = await portal_service.upload_extra_attachment(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        filename=file.filename or "vedlegg.pdf",
        content=raw,
        description=description,
        uploaded_by_user_id=context.membership.user_id,
    )
    return _extra_attachment_response(attachment)


@company_router.get(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg/{attachment_id}",
    summary="Download one extra attachment from an invoice",
    openapi_extra=KEY_READ,
)
async def download_faktura_vedlegg(
    document_id: int,
    attachment_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download a supplementary file attached to a sales invoice belonging to the company.

    Served with strict download headers (``X-Content-Type-Options: nosniff`` and sandboxed
    CSP). Refusals: 404 ``invoice_not_found`` or ``invoice_extra_attachment_not_found``.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    content, attachment = await portal_service.get_extra_attachment_bytes(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        attachment_id=attachment_id,
    )
    return file_response(
        content,
        media_type=attachment.content_type,
        filename=attachment.filename,
    )


@company_router.delete(
    "/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an extra attachment from an invoice",
    openapi_extra=key_write("slette vedlegg på faktura"),
)
async def delete_faktura_vedlegg(
    document_id: int,
    attachment_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> None:
    """Remove a supplementary attachment from a sales invoice.

    Attachments already embedded into the frozen EHF XML of an issued invoice
    (``included_in_ehf: true``) cannot be deleted (409 ``locked_ehf_attachment``).
    Draft attachments and post-issue portal/email-only attachments may be deleted
    freely. Never touches statutory ledger documentation stored in ``bilag_attachment``.
    Refusals: 404 ``invoice_not_found`` or ``invoice_extra_attachment_not_found``;
    409 ``locked_ehf_attachment``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await portal_service.delete_extra_attachment(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        attachment_id=attachment_id,
    )


# --- Company Routes: Customer Groups & Mass Draft Invoicing -----------------------------


@company_router.get(
    "/companies/{company_id}/utsendelse/kundegrupper",
    summary="List customer groups for mass invoicing",
    openapi_extra=KEY_READ,
)
async def list_kundegrupper(
    context: CurrentCompany,
    db: DbSession,
) -> list[CustomerGroupResponse]:
    """List all customer groups (kundegrupper) configured for the company, including their
    default payment terms in days and customer members.

    Customer groups make it fast to generate one draft sales invoice per customer for
    recurring membership fees, retainers, or shared campaigns. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    groups = await mass_service.list_customer_groups(db, company=context.company)
    return [_group_response(group) for group in groups]


@company_router.post(
    "/companies/{company_id}/utsendelse/kundegrupper",
    status_code=status.HTTP_201_CREATED,
    summary="Create a customer group",
    openapi_extra=key_write("opprette kundegruppe"),
)
async def create_kundegruppe(
    payload: CreateCustomerGroupRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Create a named customer group (kundegruppe) with default payment terms (default 14 days).

    Group names are unique per company (case-insensitive). Posts nothing to the ledger.
    Refusals: 409 ``duplicate_customer_group`` if the name already exists; 422
    ``invalid_customer_group`` if fields are out of range. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    group = await mass_service.create_customer_group(
        db,
        company=context.company,
        name=payload.name,
        description=payload.description,
        default_payment_terms_days=payload.default_payment_terms_days,
    )
    return _group_response(group)


@company_router.get(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}",
    summary="Get one customer group and its members",
    openapi_extra=KEY_READ,
)
async def get_kundegruppe(
    group_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Fetch one customer group (kundegruppe) and its customer members strictly scoped to the
    company.

    Refusals: 404 ``customer_group_not_found`` when ``group_id`` does not belong to this
    company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    group = await mass_service.get_customer_group(db, company=context.company, group_id=group_id)
    return _group_response(group)


@company_router.patch(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}",
    summary="Update a customer group",
    openapi_extra=key_write("oppdatere kundegruppe"),
)
async def update_kundegruppe(
    group_id: int,
    payload: UpdateCustomerGroupRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Update the name, description, or default payment terms of a customer group.

    Refusals: 404 ``customer_group_not_found``; 409 ``duplicate_customer_group`` if renamed to
    an existing group; 422 ``invalid_customer_group``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    group = await mass_service.update_customer_group(
        db,
        company=context.company,
        group_id=group_id,
        name=payload.name if "name" in fields else None,
        description=payload.description if "description" in fields else None,
        description_set="description" in fields,
        default_payment_terms_days=(
            payload.default_payment_terms_days if "default_payment_terms_days" in fields else None
        ),
    )
    return _group_response(group)


@company_router.delete(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a customer group",
    openapi_extra=key_write("slette kundegruppe"),
)
async def delete_kundegruppe(
    group_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a customer group (kundegruppe) and its membership links without deleting any
    customers or invoices.

    Refusals: 404 ``customer_group_not_found`` if ``group_id`` does not belong to this
    company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await mass_service.delete_customer_group(db, company=context.company, group_id=group_id)


@company_router.post(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}/medlemmer",
    summary="Add customers to a customer group",
    openapi_extra=key_write("legge til kunder i kundegruppe"),
)
async def add_kundegruppe_medlemmer(
    group_id: int,
    payload: AddGroupMembersRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Add one or more registered customers (``party_type: "kunde"``) to a customer group.

    Idempotent: customers already in the group are kept without error. Suppliers are rejected.
    Refusals: 404 ``customer_group_not_found`` or ``party_not_found`` when an id belongs to
    another company; 422 ``invalid_customer_group`` if a party is a supplier.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    group = await mass_service.add_group_members(
        db,
        company=context.company,
        group_id=group_id,
        party_ids=payload.party_ids,
    )
    return _group_response(group)


@company_router.delete(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}/medlemmer/{party_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a customer from a customer group",
    openapi_extra=key_write("fjerne kunde fra kundegruppe"),
)
async def remove_kundegruppe_medlem(
    group_id: int,
    party_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Remove a customer membership from a customer group without modifying the customer record.

    Refusals: 404 ``customer_group_not_found`` if the group or membership does not exist in
    this company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await mass_service.remove_group_member(
        db, company=context.company, group_id=group_id, party_id=party_id
    )


@company_router.post(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}/massefakturer",
    status_code=status.HTTP_201_CREATED,
    summary="Generate draft sales invoices for all customers in a group",
    openapi_extra=key_write("opprette massefakturautkast for kundegruppe"),
)
async def create_massefaktura_utkast(
    group_id: int,
    payload: MassInvoiceRequest,
    context: CurrentCompany,
    db: DbSession,
) -> MassInvoiceResponse:
    """Create one draft sales invoice (``status: "utkast"``) per customer in a customer group
    within one atomic database transaction.

    Never auto-issues invoices, never assigns invoice numbers, and never posts to the general
    ledger; every generated draft must be reviewed and issued under Faktura (bokføringsforskriften
    § 5-1). Uses the group's ``default_payment_terms_days`` unless ``due_days`` is supplied.

    Refusals: 404 ``customer_group_not_found``; 422 ``invalid_customer_group`` if the group has
    no customers or line inputs fail validation. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    group, drafts = await mass_service.create_mass_invoice_drafts(
        db,
        company=context.company,
        group_id=group_id,
        lines=[line.to_input() for line in payload.lines],
        due_days=payload.due_days,
        delivery_date=payload.delivery_date,
        delivery_place=payload.delivery_place,
        order_reference=payload.order_reference,
        note=payload.note,
        language=payload.language,
        currency_code=payload.currency_code,
        exchange_rate=payload.exchange_rate,
        exchange_rate_date=payload.exchange_rate_date,
    )
    items: list[MassInvoiceDraftItem] = []
    total_gross = Decimal("0.00")
    for doc in drafts:
        computed = invoice_totals(doc)
        total_gross += computed.payable
        items.append(
            MassInvoiceDraftItem(
                document_id=doc.id,
                party_id=doc.party_id,
                buyer_name=doc.buyer_name,
                status=doc.status.value,
                due_date=doc.due_date,
                net_total=computed.tax_exclusive,
                vat_total=computed.tax_total,
                gross_total=computed.payable,
            )
        )
    return MassInvoiceResponse(
        company_id=context.company.id,
        group_id=group.id,
        group_name=group.name,
        draft_count=len(items),
        total_gross=total_gross,
        drafts=items,
    )


# --- Company Routes: Auto-Purring Plans & Inkasso Export --------------------------------


@company_router.get(
    "/companies/{company_id}/utsendelse/purreplan",
    summary="Read company automatic purring plan settings",
    openapi_extra=KEY_READ,
)
async def get_purreplan(
    context: CurrentCompany,
    db: DbSession,
) -> AutoPurringPlanResponse:
    """Fetch the company's scheduled reminder escalation plan (purreplan), or statutory
    Norwegian defaults when not yet customized (7 days betalingspåminnelse, 15 days formal
    purring, 30 days inkassovarsel, statutory default interest enabled).

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    plan = await mass_service.get_auto_purring_plan(db, company=context.company)
    return _plan_response(plan)


@company_router.put(
    "/companies/{company_id}/utsendelse/purreplan",
    summary="Update company automatic purring plan settings",
    openapi_extra=key_write("oppdatere automatisk purreplan"),
)
async def update_purreplan(
    payload: UpdateAutoPurringPlanRequest,
    context: CurrentCompany,
    db: DbSession,
) -> AutoPurringPlanResponse:
    """Create or update the company's automatic reminder escalation plan (purreplan).

    Enforces Norwegian debt-collection rules: formal ``purring`` with statutory fee requires at
    least 14 days after the original due date (inkassoforskriften § 1-2), informal reminder must
    precede formal purring, and ``inkassovarsel`` must be at least 14 days after formal purring
    (inkassoforskriften § 1-3 and inkassoloven § 9).

    Refusals: 422 ``invalid_auto_purring_plan`` if thresholds violate Norwegian 14-day rules.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and payload.auto_email_via_eea:
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke slå på automatisk utsendelse av e-post for purreplan "
            "(regel 5). Personen må slå på e-postutsendelse selv i Myntos."
        )
    plan = await mass_service.upsert_auto_purring_plan(
        db,
        company=context.company,
        enabled=payload.enabled,
        reminder_days_after_due=payload.reminder_days_after_due,
        purring_days_after_due=payload.purring_days_after_due,
        inkassovarsel_days_after_due=payload.inkassovarsel_days_after_due,
        include_default_interest=payload.include_default_interest,
        auto_email_via_eea=payload.auto_email_via_eea,
        updated_by_user_id=context.membership.user_id,
    )
    return _plan_response(plan)


@company_router.get(
    "/companies/{company_id}/utsendelse/purreplan/forfalte",
    summary="Preview overdue invoices due for next purring step",
    openapi_extra=KEY_READ,
)
async def preview_forfalte_purringer(
    context: CurrentCompany,
    db: DbSession,
) -> AutoPurringPreviewResponse:
    """Preview every open overdue sales invoice currently due for its next scheduled notice
    (``betalingspaminnelse``, ``purring``, or ``inkassovarsel``) under the company's purreplan.

    Computes exact remaining principal, statutory fee ceiling (1/20 of current inkassosats:
    38.00 kr from 2026), daily statutory default interest (forsinkelsesrenteloven § 3), and
    new due date without persisting anything or posting to the ledger. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    result = await mass_service.preview_due_auto_purring(db, company=context.company)
    return AutoPurringPreviewResponse(
        company_id=context.company.id,
        as_of_date=result.as_of_date,
        plan=_plan_response(result.plan),
        due_count=len(result.items),
        items=[
            DueAutoPurringItemResponse(
                document_id=item.document_id,
                document_number=item.document_number,
                buyer_name=item.buyer_name,
                due_date=item.due_date,
                days_overdue=item.days_overdue,
                recommended_kind=item.recommended_kind,
                sequence_no=item.sequence_no,
                new_due_date=item.new_due_date,
                principal_amount=item.principal_amount,
                fee_amount=item.fee_amount,
                interest_amount=item.interest_amount,
                total_amount=item.total_amount,
                allowed=item.allowed,
                blocking_reason=item.blocking_reason,
                warnings=list(item.warnings),
            )
            for item in result.items
        ],
    )


@company_router.post(
    "/companies/{company_id}/utsendelse/purreplan/kjor",
    status_code=status.HTTP_201_CREATED,
    summary="Issue due reminders according to the auto-purring plan",
    openapi_extra=key_send("kjøre forfalte purringer og inkassovarsler"),
)
async def run_forfalte_purringer(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    payload: RunAutoPurringRequest | None = None,
) -> RunAutoPurringResponse:
    """Issue due payment reminders, formal purringer, and inkassovarsler according to the
    company's auto-purring plan.

    Every issued reminder goes through the statutory reminder service: PDFs are archived in
    append-only document storage (bokføringsloven § 13), and any non-zero statutory fee or
    default interest posts an immutable balanced voucher (Dr 1500 / Cr 3900 / Cr 8050).
    Optionally pass ``document_ids`` to restrict which overdue invoices are processed, and
    ``recipient_emails`` + ``send_emails: true`` to dispatch via EEA document email.

    Requires ``ledger:write`` and agent scope ``post`` because ledger vouchers may be posted.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    opts = payload or RunAutoPurringRequest()
    result = await mass_service.run_due_auto_purring(
        db,
        storage,
        company=context.company,
        document_ids=opts.document_ids,
        recipient_emails=opts.recipient_emails,
        send_emails=opts.send_emails,
        created_by_user_id=context.membership.user_id,
    )
    return RunAutoPurringResponse(
        company_id=context.company.id,
        as_of_date=result.as_of_date,
        created_count=len(result.created),
        created=[
            CreatedAutoPurringResponse(
                document_id=item.document_id,
                document_number=item.document_number,
                buyer_name=item.buyer_name,
                reminder_id=item.reminder_id,
                kind=item.kind,
                sequence_no=item.sequence_no,
                fee_amount=item.fee_amount,
                interest_amount=item.interest_amount,
                total_amount=item.total_amount,
                voucher_no=item.voucher_no,
                email_sent=item.email_sent,
                email_error=item.email_error,
            )
            for item in result.created
        ],
        skipped_document_ids=list(result.skipped_document_ids),
    )


@company_router.post(
    "/companies/{company_id}/utsendelse/inkasso/eksport",
    summary="Build structured JSON and CSV debt-collection hand-off bundle",
    openapi_extra=KEY_READ,
)
async def export_inkasso_pakke(
    context: CurrentCompany,
    db: DbSession,
    payload: InkassoExportRequest | None = None,
) -> InkassoExportResponse:
    """Build a structured JSON and Norwegian semicolon-delimited CSV hand-off package ready
    for Norwegian debt-collection agencies (Kravia, Kredinor, Intrum, Svea).

    Includes debtor orgnr/address, original invoice dates and KID, remaining principal, booked
    statutory fees and interest, accrued unbilled default interest up to today, complete
    purring history, and statutory readiness checks under inkassoloven §§ 9-10 (whether an
    ``inkassovarsel`` was sent and its 14-day deadline has elapsed). Read-only: changes nothing
    in the database.

    Refusals: 404 ``invoice_not_found`` if any supplied ``document_ids`` belongs to another
    company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    opts = payload or InkassoExportRequest()
    bundle = await mass_service.build_inkasso_export_bundle(
        db,
        company=context.company,
        document_ids=opts.document_ids,
    )
    return InkassoExportResponse(
        company_id=bundle.company_id,
        exported_at=as_utc(bundle.exported_at),
        as_of_date=bundle.as_of_date,
        creditor_name=bundle.creditor_name,
        creditor_orgnr=bundle.creditor_orgnr,
        creditor_bank_account=bundle.creditor_bank_account,
        creditor_iban=bundle.creditor_iban,
        case_count=len(bundle.cases),
        total_principal=bundle.total_principal,
        total_fees=bundle.total_fees,
        total_interest=bundle.total_interest,
        total_claim=bundle.total_claim,
        cases=[
            InkassoCaseResponse(
                document_id=case.document_id,
                document_number=case.document_number,
                issue_date=case.issue_date,
                due_date=case.due_date,
                days_overdue=case.days_overdue,
                currency_code=case.currency_code,
                payment_reference=case.payment_reference,
                debtor_name=case.debtor_name,
                debtor_orgnr=case.debtor_orgnr,
                debtor_address_line=case.debtor_address_line,
                debtor_postal_code=case.debtor_postal_code,
                debtor_city=case.debtor_city,
                debtor_country=case.debtor_country,
                original_amount=case.original_amount,
                paid_amount=case.paid_amount,
                remaining_principal=case.remaining_principal,
                booked_fees=case.booked_fees,
                booked_interest=case.booked_interest,
                accrued_unbilled_interest=case.accrued_unbilled_interest,
                statutory_interest_rate_percent=case.statutory_interest_rate_percent,
                total_claim_amount=case.total_claim_amount,
                has_inkassovarsel=case.has_inkassovarsel,
                inkassovarsel_sent_date=case.inkassovarsel_sent_date,
                inkassovarsel_deadline=case.inkassovarsel_deadline,
                ready_for_inkasso=case.ready_for_inkasso,
                warnings=list(case.warnings),
                reminders=[
                    InkassoReminderHistoryResponse(
                        sequence_no=rem.sequence_no,
                        kind=rem.kind,
                        sent_date=rem.sent_date,
                        new_due_date=rem.new_due_date,
                        fee_amount=rem.fee_amount,
                        interest_amount=rem.interest_amount,
                    )
                    for rem in case.reminders
                ],
            )
            for case in bundle.cases
        ],
        csv_filename=bundle.csv_filename,
        csv_content=bundle.csv_content,
    )


# --- Public Customer Portal Routes (unauthenticated token links; closed to agent keys) --


@public_router.get(
    "/vis-dokument/{token}",
    summary="Read a shared invoice or quote via customer portal token",
)
async def get_shared_document(
    token: str,
    db: DbSession,
) -> PublicDocumentResponse:
    """Public customer-facing portal endpoint resolving an opaque 256-bit share link token
    (looked up via SHA-256 hash) for an invoice or quote.

    Records customer read receipts (``first_viewed_at``, ``last_viewed_at``, ``view_count``)
    and returns a sanitized payload containing seller contact details, buyer block, line items,
    VAT subtotals, totals, and (for invoices) payment status, KID, and bank account without
    exposing any internal company data. Unauthenticated customer portal route; not for API keys.

    Refusals: 404 ``share_link_not_found`` for unknown tokens; 400 ``share_link_inactive``
    for expired or revoked links.
    """
    view = await portal_service.get_public_document(db, token, record_view=True)
    return _public_view_response(view)


@public_router.get(
    "/vis-dokument/{token}/pdf",
    summary="Download the PDF of a shared invoice or quote",
)
async def download_shared_pdf(
    token: str,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Stream the printable A4 PDF for an active customer portal share link (invoice or quote).

    Served with strict download headers (``X-Content-Type-Options: nosniff`` and sandboxed
    CSP). Unauthenticated customer portal route; not for API keys.

    Refusals: 404 ``share_link_not_found`` for unknown tokens; 400 ``share_link_inactive``
    for expired or revoked links.
    """
    pdf_bytes, filename = await portal_service.get_public_document_pdf(db, storage, token)
    return file_response(pdf_bytes, media_type="application/pdf", filename=filename)


@public_router.get(
    "/vis-dokument/{token}/vedlegg/{attachment_id}",
    summary="Download a supplementary attachment on a shared invoice",
)
async def download_shared_vedlegg(
    token: str,
    attachment_id: int,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download one supplementary attachment (timesheet, specification, contract) belonging
    strictly to the invoice referenced by an active customer share token.

    Unauthenticated customer portal route; not for API keys. Refusals: 404 for unknown token
    or mismatched attachment id; 400 ``share_link_inactive`` if the share link is expired or
    revoked.
    """
    content, filename, content_type = await portal_service.get_public_extra_attachment(
        db, storage, token, attachment_id
    )
    return file_response(content, media_type=content_type, filename=filename)


@public_router.post(
    "/vis-dokument/{token}/svar",
    summary="Accept or decline a shared quote via customer portal",
)
async def respond_shared_quote(
    token: str,
    payload: PublicQuoteRespondRequest,
    db: DbSession,
) -> PublicDocumentResponse:
    """Record a customer's decision to accept (``aksepter``) or decline (``avsla`` / ``avslå``)
    an open quote (tilbud) directly from the public customer portal ``/vis-dokument/``.

    Atomically updates ``Quote.status`` to ``akseptert`` or ``avslatt`` along with the
    customer's signer name, timestamp, and optional decline comment on the share link.
    Unauthenticated customer portal route; not for API keys.

    Refusals: 404 ``share_link_not_found``; 400 ``share_link_inactive`` if expired/revoked;
    409 ``quote_response_not_allowed`` if the link is an invoice, expired, or already decided;
    422 ``invalid_portal_request`` if signer name is blank.
    """
    view = await portal_service.respond_to_public_quote(
        db,
        token,
        action=payload.action,
        signer_name=payload.signer_name,
        comment=payload.comment,
    )
    return _public_view_response(view)


router = APIRouter()
router.include_router(company_router)
router.include_router(public_router)
