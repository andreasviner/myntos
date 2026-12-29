"""Pydantic schemas for customer document portal, EEA email, mass invoicing, and purreplan."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from myntos.domain.faktura.models import (
    DEFAULT_UNIT_CODE,
    MAX_INVOICE_NOTE_LENGTH,
    ReminderKind,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailStatus,
    ShareDocumentKind,
)
from myntos.domain.faktura.service import LineInput

# --- Schemas: Share Links & Public Portal ----------------------------------------------

_MAX_PG_INT32 = 2_147_483_647
PgIntId = Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]


class CreateShareLinkRequest(BaseModel):
    document_kind: ShareDocumentKind
    sales_document_id: PgIntId | None = None
    quote_id: PgIntId | None = None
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
    """Returned once on creation with the raw opaque token and customer portal URL.

    For quote (``tilbud``) links created via an API/agent key, ``token`` and
    ``portal_url`` are omitted (``null``) so an agent can never obtain a
    customer quote acceptance token.
    """

    token: str | None = None
    portal_url: str | None = None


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
    content_fingerprint: str | None = None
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
    expected_fingerprint: str | None = Field(default=None, max_length=128)


# --- Schemas: EEA Document Email --------------------------------------------------------


class EeaEmailStatusResponse(BaseModel):
    company_id: int
    configured: bool
    provider: Literal["smtp", "http", "none"]
    uses_cloudflare: bool = False
    guidance: str


class SendDocumentEmailRequest(BaseModel):
    document_kind: Literal["faktura", "tilbud", "purring"]
    document_ref_id: PgIntId
    # Validated in domain/core/doc_mail.py so short/invalid input returns a
    # localized 422 domain refusal rather than a raw Pydantic min_length 422.
    recipient_email: str = Field(max_length=255)
    bcc_email: str | None = Field(default=None, max_length=255)
    subject: str | None = Field(default=None, max_length=255)
    message: str | None = Field(default=None, max_length=4000)
    include_share_link: bool = True
    include_pdf: bool = True
    include_extra_attachments: bool = True


class DocumentEmailLogResponse(BaseModel):
    id: int
    company_id: int
    document_kind: DocumentEmailKind
    document_ref_id: int | None
    staged_sales_document_id: int | None = None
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
    is_business: bool | None = None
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
    party_ids: list[PgIntId] = Field(min_length=1, max_length=250)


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
    buyer_is_business: bool | None = None
    customer_buyer_is_business: dict[PgIntId, bool] | None = Field(default=None, max_length=500)
    lines: list[MassInvoiceLinePayload] = Field(min_length=1, max_length=100)


class MassInvoiceDraftItem(BaseModel):
    document_id: int
    party_id: int | None
    buyer_name: str
    buyer_is_business: bool = True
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
    recipient_email: str | None = None


class AutoPurringPreviewResponse(BaseModel):
    company_id: int
    as_of_date: date
    plan: AutoPurringPlanResponse
    due_count: int
    items: list[DueAutoPurringItemResponse]


class RunAutoPurringRequest(BaseModel):
    document_ids: list[PgIntId] | None = Field(default=None, max_length=500)
    recipient_emails: dict[PgIntId, Annotated[str, Field(max_length=320)]] | None = Field(
        default=None, max_length=500
    )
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
    skipped_missing_email_document_ids: list[int] = Field(default_factory=list)


class InkassoExportRequest(BaseModel):
    document_ids: list[PgIntId] | None = Field(default=None, max_length=500)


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
