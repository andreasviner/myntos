"""Pydantic request and response schemas for Peppol / EHF endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    TransmissionStatus,
)


class EhfMonthlyUsageResponse(BaseModel):
    used: int
    sent: int
    received: int
    limit: int | None
    remaining: int | None
    resets_at: datetime


class PeppolAvailabilityResponse(BaseModel):
    # Whether this deployment has an access point configured at all.
    available: bool
    # The nine-digit Norwegian orgnr asked about, when supplied.
    orgnr: str | None = None
    # Whether ``0192:<orgnr>`` is already published in public Peppol SML/SMP
    # (ELMA) to receive BIS Billing 3.0 invoices. None when no orgnr was
    # supplied, Peppol is unavailable, or the public lookup failed transiently.
    already_receiving_on_peppol: bool | None = None


class PeppolStandingResponse(BaseModel):
    # The deployment has Ademico configured at all. False means nothing can be
    # sent or received from this Myntos, whatever the company does.
    available: bool
    # The company has been confirmed through Altinn, which registering needs.
    company_confirmed: bool
    # Registered as a legal entity with the access point.
    registered: bool
    # Ready to send. With Ademico, Altinn ownership confirmation is the check,
    # so this becomes true immediately upon registration.
    verified: bool
    # All of the above: outgoing invoices can be sent as EHF.
    can_send: bool
    # Published in SML/SMP (ELMA) through Ademico to receive supplier EHFs.
    can_receive: bool
    # Current Norwegian calendar month's sent + received EHF count and fair-use
    # limit (None when Peppol is not configured on this deployment).
    monthly_usage: EhfMonthlyUsageResponse | None = None


class PeppolRegistrationResponse(PeppolStandingResponse):
    # Kept for v1 API compatibility; always null with Ademico, which has no
    # external identity-check link for Norwegian companies.
    verification_url: str | None = None


class SetReceivingRequest(BaseModel):
    enabled: bool


class RecipientResponse(BaseModel):
    orgnr: str
    # Registered on Peppol to receive this kind of document (an invoice, or a
    # credit note when asked about one).
    can_receive: bool


class TransmissionResponse(BaseModel):
    status: TransmissionStatus
    # The Peppol address it went to: ``0192:`` and the customer's orgnr.
    recipient: str
    sent_at: datetime
    status_checked_at: datetime | None
    # Set only when ``status`` is ``failed``.
    failure_category: str | None
    failure_message: str | None


class SyncResponse(BaseModel):
    received: int
    deliveries_updated: int


class IncomingLineResponse(BaseModel):
    line_id: str
    description: str
    quantity: str
    unit_code: str
    unit_price: str | None
    net_amount: str
    vat_category: str | None
    vat_percent: str | None


class IncomingTaxSubtotalResponse(BaseModel):
    taxable_amount: str
    tax_amount: str
    category: str | None
    percent: str | None


class IncomingAttachmentResponse(BaseModel):
    index: int
    doc_id: str | None
    filename: str
    content_type: str
    size_bytes: int
    description: str | None
    is_invoice_pdf: bool


class IncomingAllowanceChargeResponse(BaseModel):
    is_charge: bool
    amount: str
    reason: str | None
    vat_category: str | None
    vat_percent: str | None


class IncomingInvoiceSummaryResponse(BaseModel):
    id: int
    document_type: IncomingDocumentType
    invoice_number: str
    issue_date: date | None
    due_date: date | None
    currency: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    seller_name: str
    seller_orgnr: str | None
    seller_peppol_id: str
    payment_reference: str | None
    seller_bank_account: str | None
    status: IncomingStatus
    voucher_id: int | None
    supplier_invoice_id: int | None = None
    has_embedded_pdf: bool
    attachment_count: int = 0
    received_at: datetime
    booked_at: datetime | None
    dismissed_at: datetime | None
    # Proposed Norwegian SAF-T input VAT code read from the EHF's VAT breakdown.
    suggested_tax_code: str
    # Existing supplier Party.id in this company matching seller_orgnr, if any.
    suggested_party_id: int | None


class IncomingInvoiceDetailResponse(IncomingInvoiceSummaryResponse):
    buyer_reference: str | None
    order_reference: str | None
    note: str | None
    ehf_sha256: str
    credited_invoice_number: str | None = None
    delivery_date: date | None = None
    allowances_charges: list[IncomingAllowanceChargeResponse] = Field(default_factory=list)
    attachments: list[IncomingAttachmentResponse] = Field(default_factory=list)
    lines: list[IncomingLineResponse]
    tax_subtotals: list[IncomingTaxSubtotalResponse]


class BookIncomingRequest(BaseModel):
    # Category from GET /api/v1/companies/{company_id}/cashflow/types
    # (for example ``varekjop`` or ``datakostnad``; a refund category for a
    # credit note). Optional when ``account_number`` is supplied to book
    # directly against any active, non-locked account in the company's
    # kontoplan.
    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    # Payment or booking date (YYYY-MM-DD). Defaults to the invoice's issue_date.
    occurred_on: date | None = None
    # Gross amount (VAT included), as a decimal string. Optional for NOK
    # invoices and for supported foreign-currency invoices when
    # ``as_supplier_invoice=true`` (books in the invoice's own currency using
    # Norges Bank midkurs unless ``exchange_rate`` is given); required in NOK
    # for foreign-currency paid cash-flow bookings.
    gross_amount: Decimal | None = Field(default=None, gt=0)
    # Voucher text. Defaults to "<Leverandør>, faktura <nr>".
    description: str | None = Field(default=None, min_length=1, max_length=255)
    # Input VAT code override (e.g. "1", "11", "13", "0"). Defaults to the
    # category's default.
    tax_code: str | None = Field(default=None, max_length=32)
    payment_method: PaymentMethod = PaymentMethod.BANK
    # Existing supplier Party.id. Leave null to match or auto-create from the
    # EHF when create_supplier is true.
    party_id: int | None = None
    create_supplier: bool = True
    # Active 4-digit NS 4102 account number from the company's kontoplan
    # (e.g. "6600", "1700", "2910"). May be sent on its own (without
    # ``type_code``) or as a same-type override alongside ``type_code``.
    account_number: str | None = Field(default=None, max_length=32)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    # Book onto 2400 Leverandørgjeld as an unpaid supplier invoice instead of a
    # paid cash-flow entry against 1920/1900. Due date, KID and bank account
    # default to what the EHF carries.
    as_supplier_invoice: bool = False
    due_date: date | None = None
    payment_reference: str | None = Field(default=None, max_length=64)
    supplier_bank_account: str | None = Field(default=None, max_length=32)
    # Optional manual exchange rate (NOK per 1 unit of invoice currency) and
    # rate date when booking a foreign-currency EHF onto 2400 in its original
    # currency. Omit to fetch Norges Bank's official midkurs automatically.
    exchange_rate: Decimal | None = Field(default=None, gt=0)
    exchange_rate_date: date | None = None

    @model_validator(mode="after")
    def _require_type_or_account(self) -> BookIncomingRequest:
        has_type = bool(self.type_code and self.type_code.strip())
        has_account = bool(self.account_number and self.account_number.strip())
        if not has_type and not has_account:
            raise ValueError("oppgi enten kategori (type_code) eller kontonummer (account_number)")
        return self
