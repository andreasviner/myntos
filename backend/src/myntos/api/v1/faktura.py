"""Fakturering: writing, issuing and crediting a salgsdokument.

The shape of this API follows the document's lifecycle rather than CRUD, because
the document's lifecycle is what the law describes. A draft can be written,
changed and thrown away freely. Issuing is one irreversible call. After it there
is no PATCH and no DELETE, only ``/kreditnota``, which is not an API design
preference but bokføringsforskriften § 5-2-7.

``POST /faktura/{id}/innbetalinger`` is the customer paying: a voucher of its
own, weeks after the invoice, booked from what the bank statement says. It is
never assumed on the due date (:mod:`myntos.domain.faktura.payments`), and
every document says what it has been paid and what is left.

``GET /faktura/{id}/kontroll`` exists so the interface can show what still stands
between a draft and a lawful invoice *before* the user commits. Issuing checks the
same rules and refuses; the difference is that this one is safe to call on every
keystroke and answers with the list rather than an error.

``POST /faktura/forslag`` and ``POST /faktura/linjeforslag`` are the two routes
here that talk to a model. They store nothing and post nothing: the first turns
whatever the seller pastes, a sentence about the sale or the customer's e-mail
with their invoice details, into a proposed buyer, terms and lines; the second
asks for the lines alone. The user then edits, saves and issues the result by
hand like anything typed. Both answer 200 with nothing proposed when no model is
configured or none answers, because a form that cannot be filled in by hand
when the model is down would be a worse trade than never asking.

The two download routes serve the two documents this produces. ``/ehf`` is the
e-invoice (the legally required format for a sale to another bokføringspliktig
from 1 January 2027), served exactly as it was frozen at issue. ``/pdf`` is the
readable copy, which is also filed in the bilag archive so it survives
independently of this endpoint.
"""

import logging
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    File,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field, model_validator

from myntos import ext
from myntos.api.deps import (
    FAKTURA_INTEGRATION,
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1.peppol import TransmissionResponse, transmission_response
from myntos.core.clock import as_utc, utc_now
from myntos.core.error_messages_en import localize_text
from myntos.core.i18n import is_english
from myntos.domain.faktura import compliance, kid
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS, UNITS
from myntos.domain.faktura.errors import EhfNotAvailableError
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_PDF_STYLE,
    DEFAULT_UNIT_CODE,
    MAX_INVOICE_NOTE_LENGTH,
    DocumentNumberFormat,
    DocumentType,
    InvoiceStatus,
    PdfStyle,
    RecurringInterval,
    RecurringInvoice,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.service import CreditSummary, LineInput
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import PeppolTransmission
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import ademico

logger = logging.getLogger(__name__)

router = APIRouter(tags=["faktura"])

_OSLO = ZoneInfo("Europe/Oslo")


def _oslo_today() -> date:
    """Today in Norway, used for overdue invoice checks and default exchange-rate date."""
    return utc_now().astimezone(_OSLO).date()


# --- Catalogue ---------------------------------------------------------------------


class SalesTaxOptionResponse(BaseModel):
    tax_code: str
    label: str
    income_account: str
    note: str
    # The rate as a percentage, for display. Resolved from the company's own
    # date-effective table rather than from a constant.
    rate_percent: Decimal


class UnitResponse(BaseModel):
    code: str
    label: str


class FakturaCatalogueResponse(BaseModel):
    """Everything the invoice form needs to render itself."""

    tax_options: list[SalesTaxOptionResponse]
    units: list[UnitResponse]
    default_unit: str
    default_payment_term_days: int
    # When e-invoicing to a business customer stops being advisory. The interface
    # shows the date rather than hardcoding it in a sentence.
    e_invoice_mandatory_from: date
    # Whether this deployment has a model configured at all. Answered here so the
    # form can leave the box out entirely rather than offer a button that always
    # fails: a deployment without LOYND_KEY has opted out, not broken.
    ai_available: bool
    # The longest text /forslag and /linjeforslag accept, so the textareas and
    # the endpoints cannot disagree about it.
    ai_max_chars: int
    # Non-null during the first 15 Norwegian business days of a month: the last
    # calendar day of the preceding month, lawful under bokføringsforskriften § 5-1-3.
    previous_month_end_lawful_date: date | None = None


# --- Documents ---------------------------------------------------------------------


class LinePayload(BaseModel):
    # Bounds keep payload sizes sane without triggering a Pydantic
    # RequestValidationError (which answers in English and logs at ERROR to
    # /drift/) on ordinary form input. Blank descriptions are allowed on drafts
    # so the review step can cite bokføringsforskriften § 5-1-1 nr. 3
    # (compliance._check_lines); credit notes and recurring templates refuse
    # blank descriptions with a domain 422 (invalid_line), and
    # service._build_lines validates price, discount, quantity and tax code
    # with domain 422s too.
    description: str = Field(max_length=500)
    quantity: Decimal
    unit_price: Decimal
    tax_code: str = Field(max_length=32)
    unit_code: str = Field(default=DEFAULT_UNIT_CODE, max_length=8)
    # A percentage on the wire (0..100), a fraction in the ledger.
    discount_percent: Decimal = Field(default=Decimal(0))
    # Optional custom revenue account (e.g. from the products register).
    income_account_number: str | None = Field(default=None, max_length=32)

    def to_input(self) -> LineInput:
        return LineInput(
            description=self.description,
            quantity=self.quantity,
            unit_price=self.unit_price,
            tax_code=self.tax_code,
            unit_code=self.unit_code,
            discount_rate=self.discount_percent / 100,
            income_account_number=self.income_account_number,
        )


class LineResponse(BaseModel):
    line_no: int
    description: str
    quantity: Decimal
    unit_code: str
    unit_price: Decimal
    discount_percent: Decimal
    tax_code: str
    tax_rate_percent: Decimal
    income_account_number: str
    net_amount: Decimal
    vat_amount: Decimal


class TaxSubtotalResponse(BaseModel):
    """One § 5-1-5 group: a category, its rate, and what falls under it."""

    category: str
    rate_percent: Decimal
    reason: str | None
    taxable_amount: Decimal
    tax_amount: Decimal
    taxable_amount_nok: Decimal | None = None
    tax_amount_nok: Decimal | None = None


class ViolationResponse(BaseModel):
    rule: str
    field: str
    message: str
    severity: compliance.Severity


def _violation_response(v: compliance.Violation) -> ViolationResponse:
    msg = localize_text(v.message)
    if is_english() and v.field == "sent":
        msg = msg.replace("e-post", "email").replace("delingslenke", "share link")
    return ViolationResponse(rule=v.rule, field=v.field, message=msg, severity=v.severity)


class InvoicePaymentResponse(BaseModel):
    # The payment's voucher, in «Inn- og utbetalinger»; reversing it is how a
    # payment registered by mistake is undone.
    voucher_id: int
    voucher_no: str
    paid_on: date
    amount: Decimal
    # 1920 (bank) or 1900 (cash): where the money came in.
    payment_account: str
    # Actual NOK received in bank/cash.
    paid_nok: Decimal = Decimal("0.00")
    # Carrying NOK credited off 1500 Kundefordringer.
    settled_nok: Decimal = Decimal("0.00")
    # Realized FX difference in NOK: > 0 = agio (Cr 8060), < 0 = disagio (Dr 8160).
    fx_gain_loss: Decimal = Decimal("0.00")
    # Excess NOK credited to 2900 Forskudd fra kunder when allow_overpayment=True.
    overpayment_amount: Decimal = Decimal("0.00")


class CreditNoteRefundResponse(BaseModel):
    """One standing bank/cash refund paid back to the customer on a credit note."""

    voucher_id: int
    voucher_no: str
    refunded_on: date
    amount: Decimal
    payment_account: str
    paid_nok: Decimal
    settled_nok: Decimal
    fx_gain_loss: Decimal = Decimal("0.00")


class ExchangeRateResponse(BaseModel):
    """Norges Bank midkurs for one unit of ``currency_code`` in NOK."""

    currency_code: str
    quoted_on: date
    exchange_rate: Decimal
    source: str = "Norges Bank"


class InvoiceAttachmentSummaryResponse(BaseModel):
    id: int
    filename: str
    content_type: str
    size_bytes: int
    description: str | None = None
    ehf_compatible: bool = True
    included_in_ehf: bool = False
    created_at: datetime


class FakturaResponse(BaseModel):
    id: int
    document_type: DocumentType
    status: InvoiceStatus
    document_number: str | None

    party_id: int | None
    buyer_name: str
    buyer_orgnr: str | None
    buyer_address_line: str | None
    buyer_postal_code: str | None
    buyer_city: str | None
    buyer_country: str = "NO"
    buyer_is_business: bool

    seller_name: str
    seller_orgnr: str | None
    seller_vat_registered: bool
    seller_in_foretaksregisteret: bool
    seller_bank_account: str | None
    seller_iban: str | None = None
    seller_bic: str | None = None
    # Which of the company's accounts this document is paid into. Null means
    # "whichever is primary": the answer for every company with one account,
    # and for a draft nobody has picked for. The number above is what the
    # document says; this is the choice it says it from.
    bank_account_id: int | None

    issue_date: date | None
    delivery_date: date | None
    delivery_place: str | None
    due_date: date | None
    currency_code: str
    exchange_rate: Decimal | None = None
    exchange_rate_date: date | None = None
    buyer_reference: str | None
    # The buyer's purchase order number (BT-13) and nothing else.
    order_reference: str | None
    # Our own quote or order number (BT-14) and project (BT-11), set by the
    # flows that made the draft from a quote or from hours.
    sales_order_reference: str | None = None
    project_reference: str | None = None
    payment_reference: str | None
    # Whether issue assigns the KID. On a draft that is the whole answer, since
    # payment_reference is still null; on an issued document the reference above
    # is the fact and this only records where it came from.
    payment_reference_auto: bool
    note: str | None
    reverse_charge: bool
    document_discount_percent: Decimal = Decimal("0")
    document_discount_amount: Decimal = Decimal("0.00")
    language: str = DEFAULT_LANGUAGE
    pdf_style: PdfStyle = PdfStyle.STANDARD

    lines: list[LineResponse]
    subtotals: list[TaxSubtotalResponse]
    line_total: Decimal = Decimal("0.00")
    allowance_total: Decimal = Decimal("0.00")
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    # NOK equivalents locked at exchange_rate (§ 5-1-1 nr. 6 VAT restatement).
    net_total_nok: Decimal | None = None
    vat_total_nok: Decimal | None = None
    gross_total_nok: Decimal | None = None

    # The markings the document itself carries ("Foretaksregisteret", the
    # omvendt-avgiftsplikt sentence). Returned so the interface shows the same
    # text the PDF and the XML do.
    markings: list[str]
    # Everything still unmet. Empty on an issued document by construction.
    violations: list[ViolationResponse]

    voucher_id: int | None
    credits_document_id: int | None
    credited_by_document_id: int | None
    credited_by_document_ids: list[int] = Field(default_factory=list)
    credited_amount: Decimal = Decimal("0.00")
    remaining_creditable: Decimal | None = None
    has_ehf: bool
    # Supplementary attachments (timesheets, receipts, spreadsheets). Files with
    # ``ehf_compatible: true`` attached before issue are embedded in the frozen
    # EHF XML (``included_in_ehf: true``).
    attachments: list[InvoiceAttachmentSummaryResponse] = Field(default_factory=list)
    # The latest time the EHF was sent over Peppol, as last stored; null when
    # it never was. GET …/forsendelse asks the access point for news.
    ehf_sending: TransmissionResponse | None = None

    # Whether the customer has paid. Null (and ``payments`` empty) on a draft
    # and on a kreditnota, which nobody owes anything on.
    payment_state: faktura_payments.PaymentState | None = None
    paid_amount: Decimal | None = None
    outstanding: Decimal | None = None
    paid_nok: Decimal | None = None
    outstanding_nok: Decimal | None = None
    overpayment_amount: Decimal = Decimal("0.00")
    # Past its due date with something still owed, counted in Norway's day.
    overdue: bool = False
    payments: list[InvoicePaymentResponse] = Field(default_factory=list)

    # Credit-note refund tracking (populated on issued credit notes, null/empty
    # on drafts and sales invoices).
    refunded_amount: Decimal | None = None
    remaining_refundable: Decimal | None = None
    refunded_nok: Decimal | None = None
    remaining_refundable_nok: Decimal | None = None
    refunds: list[CreditNoteRefundResponse] = Field(default_factory=list)


class CreateFakturaRequest(BaseModel):
    # Either a registered customer, or a name and address typed in. A one-off
    # consumer sale has no business in the party register.
    party_id: int | None = None
    buyer_name: str | None = Field(default=None, max_length=255)
    buyer_orgnr: str | None = Field(default=None, max_length=11)
    buyer_address_line: str | None = Field(default=None, max_length=255)
    buyer_postal_code: str | None = Field(default=None, max_length=16)
    buyer_city: str | None = Field(default=None, max_length=128)
    buyer_country: str | None = Field(default=None, max_length=8)
    # Asked, not inferred: an orgnr proves a business, but its absence does not
    # prove a consumer, and the answer decides whether the e-invoice
    # requirement applies to this document at all.
    buyer_is_business: bool = True

    issue_date: date | None = None
    delivery_date: date | None = None
    delivery_place: str | None = Field(default=None, max_length=255)
    due_date: date | None = None
    currency_code: str = Field(default="NOK", max_length=16)
    exchange_rate: Decimal | None = None
    exchange_rate_date: date | None = None
    buyer_reference: str | None = Field(default=None, max_length=128)
    # The buyer's purchase order number (BT-13), «Bestillingsnummer (PO)».
    order_reference: str | None = Field(default=None, max_length=128)
    # Our own quote/order number (BT-14) and project code (BT-11).
    sales_order_reference: str | None = Field(default=None, max_length=128)
    project_reference: str | None = Field(default=None, max_length=128)
    payment_reference: str | None = Field(default=None, max_length=32)
    # Omitted follows the chosen seller bank account's ``ocr_enabled`` flag
    # (false unless the account has an active Nets OCR/KID agreement, because
    # Norwegian banks reject KID payments to accounts without OCR). Pass true
    # explicitly to force automatic KID generation.
    payment_reference_auto: bool | None = None
    # Which account this invoice is paid into. Omitted means the company's
    # primary, which is what a company with one account always wants and what
    # the form leaves alone until there is a second one to choose between.
    bank_account_id: int | None = None
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    reverse_charge: bool = False
    document_discount_percent: Decimal = Field(default=Decimal(0))
    document_discount_amount: Decimal = Field(default=Decimal(0))
    language: str | None = Field(default=None, max_length=8)
    pdf_style: PdfStyle | None = None
    lines: list[LinePayload] = Field(default_factory=list)


class UpdateFakturaRequest(BaseModel):
    """The same fields as on create, but every one is optional.

    ``None`` means "leave it alone" throughout, including ``lines``, where
    sending ``[]`` deliberately clears them and omitting the key does not.
    """

    party_id: int | None = None
    buyer_name: str | None = Field(default=None, max_length=255)
    buyer_orgnr: str | None = Field(default=None, max_length=11)
    buyer_address_line: str | None = Field(default=None, max_length=255)
    buyer_postal_code: str | None = Field(default=None, max_length=16)
    buyer_city: str | None = Field(default=None, max_length=128)
    buyer_country: str | None = Field(default=None, max_length=8)
    buyer_is_business: bool | None = None
    issue_date: date | None = None
    delivery_date: date | None = None
    delivery_place: str | None = Field(default=None, max_length=255)
    due_date: date | None = None
    currency_code: str | None = Field(default=None, max_length=16)
    exchange_rate: Decimal | None = None
    exchange_rate_date: date | None = None
    buyer_reference: str | None = Field(default=None, max_length=128)
    order_reference: str | None = Field(default=None, max_length=128)
    sales_order_reference: str | None = Field(default=None, max_length=128)
    project_reference: str | None = Field(default=None, max_length=128)
    # An empty string is the way to clear a KID: ``None`` means "leave it alone".
    payment_reference: str | None = Field(default=None, max_length=32)
    payment_reference_auto: bool | None = None
    bank_account_id: int | None = None
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    reverse_charge: bool | None = None
    document_discount_percent: Decimal | None = None
    document_discount_amount: Decimal | None = None
    language: str | None = Field(default=None, max_length=8)
    pdf_style: PdfStyle | None = None
    lines: list[LinePayload] | None = None


class IssueFakturaRequest(BaseModel):
    """Optional overrides supplied at the moment a draft invoice is issued."""

    issue_date: date | None = None


class CreditNoteRequest(BaseModel):
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    # Omit ``lines`` for a 1-click full credit note mirroring the invoice.
    # Supply ``lines`` to issue a partial credit note (bounded by remaining creditable gross).
    lines: list[LinePayload] | None = None
    document_discount_percent: Decimal | None = None
    document_discount_amount: Decimal | None = None


class ChangeInvoiceDateRequest(BaseModel):
    """Target dates for moving an issued sales invoice via atomic credit note + replacement."""

    issue_date: date
    due_date: date | None = None
    delivery_date: date | None = None
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)


class ChangeDueDateRequest(BaseModel):
    """Target payment due date (forfallsdato) for an issued unpaid/partially paid invoice."""

    due_date: date


class ChangeInvoiceDatePreviewResponse(BaseModel):
    """Read-only preview of what ``POST .../endre-dato`` will post in the background."""

    original_document_number: str
    original_issue_date: date
    new_issue_date: date
    new_due_date: date | None
    new_delivery_date: date | None
    credit_note_date: date
    credit_note_same_period: bool
    previous_month_end_lawful_date: date | None = None
    next_credit_note_number: str
    next_invoice_number: str
    was_sent_to_customer: bool
    sent_channels: list[str]
    payments_to_transfer_count: int
    payments_to_transfer_amount: Decimal
    payments_to_transfer_nok: Decimal
    payment_transfer_date: date | None
    currency_code: str
    warnings: list[ViolationResponse]
    blocking: list[ViolationResponse]
    can_proceed: bool


class ChangeInvoiceDateResponse(BaseModel):
    """Result of an atomic issued-invoice date change (credit note + replacement + settlement)."""

    original: FakturaResponse
    credit_note: FakturaResponse
    replacement: FakturaResponse
    payment_transfer_voucher_id: int | None = None
    payment_transfer_voucher_no: str | None = None
    transferred_payment_amount: Decimal = Decimal("0.00")
    transferred_payment_nok: Decimal = Decimal("0.00")
    credit_note_date: date
    credit_note_same_period: bool
    was_sent_to_customer: bool
    sent_channels: list[str]
    warnings: list[ViolationResponse]


class LogoResponse(BaseModel):
    has_logo: bool
    logo_version: str | None = None
    logo_layout: logo_service.LogoLayout = logo_service.LogoLayout.SIDE_BY_SIDE
    content_type: str | None = None
    width_px: int | None = None
    height_px: int | None = None


class UpdateLogoLayoutRequest(BaseModel):
    """Choose how the uploaded company logo is arranged with the seller's name on PDFs."""

    logo_layout: logo_service.LogoLayout = Field(
        description=(
            "Header layout on newly rendered invoice, credit note, quote, packing slip, "
            "and payment reminder PDFs: `side_by_side` (logo, divider, smaller name), "
            "`stacked` (logo above full-size name), `compact_name` (only the larger logo at "
            "the top with the legal seller name in the page footer), or `none` (no logo on "
            "PDFs, only the seller name)."
        )
    )


class PdfStyleResponse(BaseModel):
    """The company's default visual style for newly created invoice PDFs."""

    invoice_pdf_style: PdfStyle = PdfStyle.STANDARD


class UpdatePdfStyleRequest(BaseModel):
    """Choose the default visual style for newly created invoice PDFs."""

    invoice_pdf_style: PdfStyle = Field(
        description=(
            "Visual style preset for newly created invoice PDFs: `standard` (classic monochrome), "
            "`moderne` (Nordic green accent with tinted header and structured payment card), "
            "`klassisk` (Times serif typography with double rules), `minimalistisk` (airy "
            "monochrome with muted labels), or `kontrast` (deep navy table header and total bar)."
        )
    )


class RecurringInvoiceResponse(BaseModel):
    id: int
    party_id: int
    party_name: str
    title: str
    interval: RecurringInterval
    next_issue_date: date
    end_date: date | None
    payment_terms_days: int
    language: str
    delivery_place: str | None
    buyer_reference: str | None
    order_reference: str | None
    note: str | None
    document_discount_percent: Decimal
    document_discount_amount: Decimal
    lines: list[LinePayload]
    active: bool
    last_generated_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CreateRecurringInvoiceRequest(BaseModel):
    party_id: int
    title: str = Field(max_length=255)
    interval: RecurringInterval
    next_issue_date: date
    end_date: date | None = None
    payment_terms_days: int = DEFAULT_PAYMENT_TERM_DAYS
    language: str | None = Field(default=None, max_length=8)
    delivery_place: str | None = Field(default=None, max_length=255)
    buyer_reference: str | None = Field(default=None, max_length=128)
    order_reference: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    document_discount_percent: Decimal = Field(default=Decimal(0))
    document_discount_amount: Decimal = Field(default=Decimal(0))
    lines: list[LinePayload] = Field(default_factory=list)
    active: bool = True


class UpdateRecurringInvoiceRequest(BaseModel):
    party_id: int | None = None
    title: str | None = Field(default=None, max_length=255)
    interval: RecurringInterval | None = None
    next_issue_date: date | None = None
    end_date: date | None = None
    payment_terms_days: int | None = None
    language: str | None = Field(default=None, max_length=8)
    delivery_place: str | None = Field(default=None, max_length=255)
    buyer_reference: str | None = Field(default=None, max_length=128)
    order_reference: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    document_discount_percent: Decimal | None = None
    document_discount_amount: Decimal | None = None
    lines: list[LinePayload] | None = None
    active: bool | None = None


class GenerateRecurringResponse(BaseModel):
    draft: FakturaResponse
    template: RecurringInvoiceResponse


class RegisterPaymentRequest(BaseModel):
    """A payment as the bank statement or cash receipt shows it.

    For NOK invoices, supply ``amount`` (or ``paid_nok``). For foreign-currency
    invoices, supply ``paid_nok`` (actual NOK received in bank) and optionally
    ``settled_foreign_amount`` (defaults to the remaining foreign balance). Set
    ``allow_overpayment=true`` to book excess received onto 2900 Forskudd fra
    kunder instead of refusing overpayment.
    """

    paid_on: date
    amount: Decimal | None = Field(default=None, gt=0)
    paid_nok: Decimal | None = Field(default=None, gt=0)
    settled_foreign_amount: Decimal | None = Field(default=None, gt=0)
    allow_overpayment: bool = False
    payment_method: PaymentMethod = PaymentMethod.BANK

    @model_validator(mode="after")
    def _require_amount_or_paid_nok(self) -> "RegisterPaymentRequest":
        if self.amount is None and self.paid_nok is None:
            raise ValueError("oppgi enten amount eller paid_nok")
        return self


class RegisterCreditNoteRefundRequest(BaseModel):
    """A bank or cash refund paid back to the customer against an issued credit note."""

    refunded_on: date
    amount: Decimal | None = Field(default=None, gt=0)
    paid_nok: Decimal | None = Field(default=None, gt=0)
    settled_foreign_amount: Decimal | None = Field(default=None, gt=0)
    payment_method: PaymentMethod = PaymentMethod.BANK

    @model_validator(mode="after")
    def _require_amount_or_paid_nok(self) -> "RegisterCreditNoteRefundRequest":
        if self.amount is None and self.paid_nok is None:
            raise ValueError("oppgi enten amount eller paid_nok")
        return self


class NextNumberResponse(BaseModel):
    """What the next issued invoice would be numbered, and its KID.

    A preview, not a reservation (see :func:`next_number`).
    """

    document_number: str
    payment_reference: str


class InvoiceSeriesResponse(BaseModel):
    """The company's invoice numbering format, digit settings, preview, and § 5-1-3 bounds."""

    number_format: DocumentNumberFormat
    sequence_digits: int
    year_digits: int
    year_separator: Literal["-", ""]
    sequential_digits: int
    current_year: int
    next_number: int
    next_document_number: str
    next_payment_reference: str
    minimum_next_number: int
    highest_issued_number: int | None
    sequential_next_number: int
    sequential_minimum_next_number: int
    sequential_highest_issued: int | None
    year_next_number: int
    year_minimum_next_number: int
    year_highest_issued: int | None
    issued_count: int


class UpdateInvoiceSeriesRequest(BaseModel):
    """Change invoice numbering format, digit count, separator, and/or next sequence number.

    Every field is optional so a caller can switch between ``year_sequence``
    (e.g. ``2026-0001`` or ``20260001``) and ``sequential`` (e.g. ``1, 2, 3``
    or zero-padded ``0001, 0002``), adjust ``sequence_digits`` (2-6 for
    ``year_sequence``; 1-6 for ``sequential`` where 1 means unpadded) or
    ``year_separator`` (``"-"`` or ``""``), or advance ``next_number`` inside
    the active format. ``year`` only applies when ``number_format`` resolves to
    ``year_sequence`` and defaults to the current Norwegian calendar year.
    """

    number_format: DocumentNumberFormat | None = None
    next_number: int | None = Field(default=None, ge=1, le=999_999_999)
    year: int | None = Field(default=None, ge=1900, le=9999)
    sequence_digits: int | None = None
    year_separator: str | None = Field(default=None, max_length=4)


# --- Mapping ------------------------------------------------------------------------


def _line_response(line: SalesDocumentLine) -> LineResponse:
    return LineResponse(
        line_no=line.line_no,
        description=line.description,
        quantity=line.quantity,
        unit_code=line.unit_code,
        unit_price=line.unit_price,
        discount_percent=line.discount_rate * 100,
        tax_code=line.tax_code,
        tax_rate_percent=line.tax_rate * 100,
        income_account_number=line.income_account_number,
        net_amount=line.net_amount,
        vat_amount=line.vat_amount,
    )


def _recurring_response(template: RecurringInvoice) -> RecurringInvoiceResponse:
    parsed = recurring_service.parse_lines(template.lines_json)
    return RecurringInvoiceResponse(
        id=template.id,
        party_id=template.party_id,
        party_name=template.party.name,
        title=template.title,
        interval=template.interval,
        next_issue_date=template.next_issue_date,
        end_date=template.end_date,
        payment_terms_days=template.payment_terms_days,
        language=template.language,
        delivery_place=template.delivery_place,
        buyer_reference=template.buyer_reference,
        order_reference=template.order_reference,
        note=template.note,
        document_discount_percent=template.document_discount_rate * 100,
        document_discount_amount=template.document_discount_amount,
        lines=[
            LinePayload(
                description=item.description,
                quantity=item.quantity,
                unit_price=item.unit_price,
                tax_code=item.tax_code,
                unit_code=item.unit_code,
                discount_percent=item.discount_rate * 100,
                income_account_number=item.income_account_number,
            )
            for item in parsed
        ],
        active=template.active,
        last_generated_at=(
            None if template.last_generated_at is None else as_utc(template.last_generated_at)
        ),
        created_at=as_utc(template.created_at),
        updated_at=as_utc(template.updated_at),
    )


async def _peppol_setup_required(db: DbSession, company: Company) -> bool:
    """Whether this company still needs to activate EHF before issuing a business invoice.

    False when this deployment has no Peppol access point configured, or when
    the seller is a private individual without a 9-digit orgnr (who cannot
    register on Peppol and is outside lov 19. juni 2026 nr. 39).
    """
    if not company.has_orgnr or not ademico.is_configured():
        return False
    registration = await peppol_service.get_registration(db, company=company)
    return registration is None or not registration.is_verified


def _faktura_response(
    document: SalesDocument,
    *,
    credited_by: int | None = None,
    credit_summary: CreditSummary | None = None,
    sending: PeppolTransmission | None = None,
    settlement: faktura_payments.Settlement | None = None,
    refund_settlement: faktura_payments.RefundSettlement | None = None,
    attachments: Sequence[InvoiceExtraAttachment] = (),
    today: date | None = None,
    peppol_setup_required: bool = False,
    violations_override: Sequence[compliance.Violation] | None = None,
    seller_bank_account_ocr_enabled: bool | None = None,
    seller_bank_account_kid_config: kid.KidConfig | None = None,
) -> FakturaResponse:
    computed = totals(document)
    nok = nok_restatement(document, computed)
    owing = settlement is not None and settlement.state in {
        faktura_payments.PaymentState.UBETALT,
        faktura_payments.PaymentState.DELVIS_BETALT,
    }
    if document.is_issued:
        violations: Sequence[compliance.Violation] = []
    elif violations_override is not None:
        violations = violations_override
    else:
        violations = compliance.check(
            document,
            today=today or document.issue_date or utc_now().date(),
            peppol_setup_required=peppol_setup_required,
            attachments=attachments,
            seller_bank_account_ocr_enabled=seller_bank_account_ocr_enabled,
            seller_bank_account_kid_config=seller_bank_account_kid_config,
        )
    credit_ids = list(credit_summary.document_ids) if credit_summary is not None else []
    latest_credit = credit_ids[-1] if credit_ids else credited_by
    credited_amount = credit_summary.credited_amount if credit_summary is not None else ZERO
    remaining_creditable = (
        max(ZERO, computed.payable - credited_amount)
        if document.is_issued and not document.is_credit_note
        else None
    )
    nok_sub_by_key = (
        {(sub.category, sub.rate): sub for sub in nok.subtotals} if nok is not None else {}
    )
    return FakturaResponse(
        id=document.id,
        document_type=document.document_type,
        status=document.status,
        document_number=document.document_number,
        party_id=document.party_id,
        buyer_name=document.buyer_name,
        buyer_orgnr=document.buyer_orgnr,
        buyer_address_line=document.buyer_address_line,
        buyer_postal_code=document.buyer_postal_code,
        buyer_city=document.buyer_city,
        buyer_country=document.buyer_country,
        buyer_is_business=document.buyer_is_business,
        seller_name=document.seller_name,
        seller_orgnr=document.seller_orgnr,
        seller_vat_registered=document.seller_vat_registered,
        seller_in_foretaksregisteret=document.seller_in_foretaksregisteret,
        seller_bank_account=document.seller_bank_account,
        seller_iban=document.seller_iban,
        seller_bic=document.seller_bic,
        bank_account_id=document.bank_account_id,
        issue_date=document.issue_date,
        delivery_date=document.delivery_date,
        delivery_place=document.delivery_place,
        due_date=document.due_date,
        currency_code=document.currency_code,
        exchange_rate=document.exchange_rate,
        exchange_rate_date=document.exchange_rate_date,
        buyer_reference=document.buyer_reference,
        order_reference=document.order_reference,
        sales_order_reference=document.sales_order_reference,
        project_reference=document.project_reference,
        payment_reference=document.payment_reference,
        payment_reference_auto=document.payment_reference_auto,
        note=document.note,
        reverse_charge=document.reverse_charge,
        document_discount_percent=document.document_discount_rate * 100,
        document_discount_amount=document.document_discount_amount,
        language=document.language or DEFAULT_LANGUAGE,
        pdf_style=PdfStyle(getattr(document, "pdf_style", None) or DEFAULT_PDF_STYLE),
        lines=[_line_response(line) for line in document.lines],
        subtotals=[
            TaxSubtotalResponse(
                category=subtotal.category.value,
                rate_percent=subtotal.percent,
                reason=localize_text(subtotal.reason) if subtotal.reason else None,
                taxable_amount=subtotal.taxable_amount,
                tax_amount=subtotal.tax_amount,
                taxable_amount_nok=(
                    nok_sub_by_key[(subtotal.category, subtotal.rate)].taxable_amount_nok
                    if (subtotal.category, subtotal.rate) in nok_sub_by_key
                    else None
                ),
                tax_amount_nok=(
                    nok_sub_by_key[(subtotal.category, subtotal.rate)].tax_amount_nok
                    if (subtotal.category, subtotal.rate) in nok_sub_by_key
                    else None
                ),
            )
            for subtotal in computed.subtotals
        ],
        line_total=computed.line_total,
        allowance_total=computed.allowance_total,
        net_total=computed.tax_exclusive,
        vat_total=computed.tax_total,
        gross_total=computed.payable,
        net_total_nok=None if nok is None else nok.tax_exclusive_nok,
        vat_total_nok=None if nok is None else nok.tax_total_nok,
        gross_total_nok=None if nok is None else nok.payable_nok,
        markings=compliance.describe_markings(document),
        violations=[_violation_response(v) for v in violations],
        voucher_id=document.transaction_pk,
        credits_document_id=document.credits_document_pk,
        credited_by_document_id=latest_credit,
        credited_by_document_ids=credit_ids,
        credited_amount=credited_amount,
        remaining_creditable=remaining_creditable,
        has_ehf=document.has_ehf,
        attachments=[
            InvoiceAttachmentSummaryResponse(
                id=att.id,
                filename=att.filename,
                content_type=att.content_type,
                size_bytes=att.size_bytes,
                description=att.description,
                ehf_compatible=portal_service.is_ehf_compatible_type(att.content_type),
                included_in_ehf=att.included_in_ehf,
                created_at=as_utc(att.created_at),
            )
            for att in attachments
        ],
        ehf_sending=None if sending is None else transmission_response(sending),
        payment_state=None if settlement is None else settlement.state,
        paid_amount=None if settlement is None else settlement.paid,
        outstanding=None if settlement is None else settlement.outstanding,
        paid_nok=None if settlement is None else settlement.paid_nok,
        outstanding_nok=None if settlement is None else settlement.outstanding_nok,
        overpayment_amount=ZERO if settlement is None else settlement.overpayment_total,
        overdue=(
            owing and document.due_date is not None and document.due_date < (today or _oslo_today())
        ),
        payments=[]
        if settlement is None
        else [
            InvoicePaymentResponse(
                voucher_id=payment.voucher_id,
                voucher_no=payment.voucher_no,
                paid_on=payment.paid_on,
                amount=payment.amount,
                payment_account=payment.payment_account,
                paid_nok=payment.paid_nok,
                settled_nok=payment.settled_nok,
                fx_gain_loss=payment.fx_gain_loss,
                overpayment_amount=payment.overpayment_amount,
            )
            for payment in settlement.payments
        ],
        refunded_amount=None if refund_settlement is None else refund_settlement.refunded,
        remaining_refundable=(
            None if refund_settlement is None else refund_settlement.remaining_refundable
        ),
        refunded_nok=None if refund_settlement is None else refund_settlement.refunded_nok,
        remaining_refundable_nok=(
            None if refund_settlement is None else refund_settlement.remaining_refundable_nok
        ),
        refunds=[]
        if refund_settlement is None
        else [
            CreditNoteRefundResponse(
                voucher_id=refund.voucher_id,
                voucher_no=refund.voucher_no,
                refunded_on=refund.refunded_on,
                amount=refund.amount,
                payment_account=refund.payment_account,
                paid_nok=refund.paid_nok,
                settled_nok=refund.settled_nok,
                fx_gain_loss=refund.fx_gain_loss,
            )
            for refund in refund_settlement.refunds
        ],
    )


# --- Endpoints -----------------------------------------------------------------------


@router.get("/faktura/katalog", openapi_extra=KEY_READ | FAKTURA_INTEGRATION)
async def catalogue(user: CurrentUser) -> FakturaCatalogueResponse:
    """The VAT treatments and units an invoice line may use.

    Requires a session but no company: the catalogue is the same for everyone,
    and the rates shown here are the seeded ones. The rate that ends up on a line
    is resolved per company and per delivery date when the line is saved.
    """
    del user
    return FakturaCatalogueResponse(
        tax_options=[
            SalesTaxOptionResponse(
                tax_code=option.tax_code,
                label=option.label,
                income_account=option.income_account,
                note=option.note,
                rate_percent=TAX_CODES_BY_CODE[option.tax_code].rate * 100,
            )
            for option in SALES_TAX_OPTIONS
        ],
        units=[UnitResponse(code=unit.code, label=unit.label) for unit in UNITS],
        default_unit=DEFAULT_UNIT_CODE,
        default_payment_term_days=DEFAULT_PAYMENT_TERM_DAYS,
        e_invoice_mandatory_from=compliance.E_INVOICE_MANDATORY_FROM,
        # A deployment-level fact only: this endpoint has no company, and the
        # company's own KI switch is checked where it matters, in the optional
        # drafting plugin routes. The page consults both before showing the boxes.
        ai_available=(drafting_cfg := ext.invoice_drafting_config())[0],
        ai_max_chars=drafting_cfg[1],
        previous_month_end_lawful_date=faktura_service.previous_month_end_if_lawful(_oslo_today()),
    )


@router.get("/companies/{company_id}/faktura", openapi_extra=KEY_READ | FAKTURA_INTEGRATION)
async def list_faktura(
    context: CurrentCompany,
    db: DbSession,
    # Aliased because ``status`` is taken by fastapi.status, imported here for
    # the response codes. Annotated rather than a plain default so the Query()
    # call is metadata rather than an argument default.
    status_filter: Annotated[InvoiceStatus | None, Query(alias="status")] = None,
    document_type: Annotated[DocumentType | None, Query()] = None,
    party_id: Annotated[int | None, Query()] = None,
    payment_state: Annotated[
        Literal["ubetalt", "delvis_betalt", "betalt", "kreditert", "tapsfort"] | None, Query()
    ] = None,
    overdue_only: Annotated[bool, Query()] = False,
    exclude_credited: Annotated[bool, Query()] = False,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[FakturaResponse]:
    """The company's invoice book: drafts, issued invoices and credit notes, newest first.

    A *faktura* is a sales invoice and a *kreditnota* the credit note that
    reverses one; both are in this one list and share one number series. Each
    entry is the whole document: buyer, lines, VAT subtotals and totals (amounts
    as decimal strings), and for a draft also ``violations``, what still stands
    between it and a lawful invoice (the same findings as ``…/kontroll``). An
    issued invoice that has been credited names its credit note in
    ``credited_by_document_id``. An issued faktura says whether it is paid:
    ``payment_state`` (``ubetalt``, ``delvis_betalt``, ``betalt`` or
    ``kreditert``), ``paid_amount``, ``outstanding``, ``overdue`` and the
    ``payments`` registered with ``POST …/faktura/{document_id}/innbetalinger``.

    Optional query filters: ``status`` (``utkast`` or ``utstedt``),
    ``document_type`` (``faktura`` or ``kreditnota``), ``party_id`` (customer
    id), ``payment_state`` (``ubetalt``, ``delvis_betalt``, ``betalt``, or
    ``kreditert``), ``overdue_only=true`` (unpaid invoices past due date),
    ``exclude_credited=true`` (hides credit notes and fully credited invoices
    while keeping drafts and partially credited invoices),
    issue-date range ``fra`` / ``til``, and ``sok`` (case-insensitive search
    across invoice number, buyer name, buyer orgnr, KID, ``buyer_reference``,
    and ``order_reference``). Paginate with ``limit`` (1 to 500, default 100)
    and ``offset``.

    Any role that may read the books may call it. Only this company's documents
    are ever listed.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    needs_issued_only = payment_state is not None or overdue_only
    needs_derived_filter = needs_issued_only or exclude_credited
    effective_status = (
        InvoiceStatus.UTSTEDT if needs_issued_only and status_filter is None else status_filter
    )
    documents = await faktura_service.list_documents(
        db,
        company=context.company,
        status=effective_status,
        document_type=document_type,
        party_pk=party_id,
        from_date=fra,
        to_date=til,
        search=sok,
        limit=None if needs_derived_filter else limit,
        offset=0 if needs_derived_filter else offset,
    )
    summaries = await faktura_service.credit_summaries(db, [d.id for d in documents])
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[d.id for d in documents]
    )
    settled = await faktura_payments.settlements(
        db,
        company=context.company,
        documents=documents,
        credited_amounts={doc_id: s.credited_amount for doc_id, s in summaries.items()},
        credited_nok_amounts={doc_id: s.credited_amount_nok for doc_id, s in summaries.items()},
    )
    refunded = await faktura_payments.refund_settlements(
        db, company=context.company, documents=documents
    )
    attachments_by_doc = await portal_service.list_extra_attachments_for_documents(
        db, company=context.company, document_pks=[d.id for d in documents]
    )
    setup_required = await _peppol_setup_required(db, context.company)
    items = [
        _faktura_response(
            document,
            credit_summary=summaries.get(document.id),
            sending=sent.get(document.id),
            settlement=settled.get(document.id),
            refund_settlement=refunded.get(document.id),
            attachments=attachments_by_doc.get(document.id, ()),
            peppol_setup_required=setup_required,
            seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                document, context.company
            ),
            seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                document, context.company
            ),
        )
        for document in documents
    ]
    if payment_state is not None:
        items = [item for item in items if item.payment_state == payment_state]
    if overdue_only:
        items = [item for item in items if item.overdue]
    if exclude_credited:
        items = [
            item
            for item in items
            if not (
                item.status == InvoiceStatus.UTSTEDT
                and (
                    item.document_type == DocumentType.KREDITNOTA
                    or item.payment_state == "kreditert"
                    or (item.payment_state is None and item.credited_by_document_id is not None)
                )
            )
        ]
    if needs_derived_filter:
        items = items[offset : offset + limit]
    return items


@router.post(
    "/companies/{company_id}/faktura",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("lage et utkast til faktura") | FAKTURA_INTEGRATION,
)
async def create_faktura(
    payload: CreateFakturaRequest, context: CurrentCompany, db: DbSession
) -> FakturaResponse:
    """Create a draft sales invoice (fakturautkast). Nothing is numbered, posted, or sent yet.

    Supply buyer details (either ``party_id`` from ``GET …/parties`` or inline
    buyer fields) and one or more ``lines`` with ``description``, ``quantity``,
    ``unit_price`` (decimal string), and ``tax_code`` (from ``GET /api/v1/faktura/katalog``).
    Supports NOK and foreign currencies (with Norges Bank rates), line/document
    discounts, Norwegian or English PDFs (``language``), and automatic KID
    generation (``payment_reference_auto``).

    References: ``buyer_reference`` is «Deres referanse» (EN 16931 BT-10) and
    ``order_reference`` the buyer's purchase order number (BT-13), the PO a
    buyer's accounts payable matches the invoice against. Never put our own
    numbers there: our quote or order number is ``sales_order_reference``
    (BT-14) and a project code ``project_reference`` (BT-11). When the
    request leaves both ``buyer_reference`` and ``order_reference`` out and
    ``party_id`` names a customer with a ``default_buyer_reference`` or
    ``default_order_reference``, those are used; send either key (even as null)
    to opt out. A customer with ``reference_required=true`` gets a blocking
    ``buyer_reference`` violation until one of the two is filled in.

    Returns the saved draft including live ``violations`` (the same compliance
    findings as ``GET …/faktura/{document_id}/kontroll``). Free to edit or delete
    until issued with ``POST …/faktura/{document_id}/utsted``. Refusals: 422
    ``invalid_line``, ``invalid_discount``, ``unsupported_currency``,
    ``unsupported_sales_tax_code``, or ``not_a_customer``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document = await faktura_service.create_draft(
        db,
        company=context.company,
        party_pk=payload.party_id,
        buyer_name=payload.buyer_name,
        buyer_orgnr=payload.buyer_orgnr,
        buyer_address_line=payload.buyer_address_line,
        buyer_postal_code=payload.buyer_postal_code,
        buyer_city=payload.buyer_city,
        buyer_country=payload.buyer_country,
        buyer_is_business=payload.buyer_is_business,
        issue_date=payload.issue_date,
        delivery_date=payload.delivery_date,
        delivery_place=payload.delivery_place,
        due_date=payload.due_date,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        sales_order_reference=payload.sales_order_reference,
        project_reference=payload.project_reference,
        payment_reference=payload.payment_reference,
        payment_reference_auto=payload.payment_reference_auto,
        bank_account_pk=payload.bank_account_id,
        note=payload.note,
        reverse_charge=payload.reverse_charge,
        document_discount_rate=payload.document_discount_percent / 100,
        document_discount_amount=payload.document_discount_amount,
        language=payload.language,
        pdf_style=payload.pdf_style,
        currency_code=payload.currency_code,
        exchange_rate=payload.exchange_rate,
        exchange_rate_date=payload.exchange_rate_date,
        lines=[line.to_input() for line in payload.lines],
        # A key sent, even as null, is an answer; only a request that never
        # mentioned references gets the customer's standing one.
        inherit_party_reference=not (
            {"buyer_reference", "order_reference"} & payload.model_fields_set
        ),
    )
    setup_required = await _peppol_setup_required(db, context.company)
    violations = await faktura_service.check_with_books(
        db,
        company=context.company,
        document=document,
        today=_oslo_today(),
        peppol_setup_required=setup_required,
    )
    return _faktura_response(
        document, peppol_setup_required=setup_required, violations_override=violations
    )


@router.get("/companies/{company_id}/faktura/logo", openapi_extra=KEY_READ)
async def get_faktura_logo(context: CurrentCompany, storage: Storage) -> Response:
    """Return the company's uploaded logo image (JPEG), or 404 when none is set.

    Used on invoice, credit note, quote, packing slip, and payment reminder PDFs
    as well as in the web company selector. Registered before
    ``/faktura/{document_id}`` so the literal ``logo`` segment never collides
    with the integer document id parameter. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    raw, content_type = await logo_service.get_logo_bytes(storage, company=context.company)
    return file_response(
        raw,
        media_type=content_type,
        filename="firmalogo.jpg",
        disposition="inline",
        fallback="firmalogo.jpg",
    )


@router.put(
    "/companies/{company_id}/faktura/logo",
    openapi_extra=key_write("laste opp firmalogo"),
)
async def upload_faktura_logo(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
) -> LogoResponse:
    """Upload or replace the company logo used on invoice PDFs and in the company selector.

    Accepts PNG, JPEG, or WebP up to 2 MB (verified by magic bytes and decoded in
    an isolated child process). Transparent PNG/WebP backgrounds are composited
    onto white, EXIF metadata is stripped, and the result is stored as a
    normalised baseline JPEG so the pure-Python PDF renderer embeds it cleanly
    on invoices, credit notes, quotes, packing slips, and payment reminders, and
    the website can show it in the multi-company selector. Replaces any prior
    logo.

    Refusals: 422 ``invalid_logo`` when empty, larger than 2 MB, or not a valid
    PNG/JPEG/WebP image. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    content = await file.read(logo_service.MAX_LOGO_BYTES + 1)
    uploaded = await logo_service.upload_logo(db, storage, company=context.company, content=content)
    return LogoResponse(
        has_logo=True,
        logo_version=logo_service.logo_version(context.company),
        logo_layout=logo_service.logo_layout_of(context.company),
        content_type=logo_service.LOGO_CONTENT_TYPE,
        width_px=uploaded.width_px,
        height_px=uploaded.height_px,
    )


@router.patch(
    "/companies/{company_id}/faktura/logo",
    openapi_extra=key_write("endre plassering av firmalogo på PDF"),
)
async def update_faktura_logo_layout(
    context: CurrentCompany,
    db: DbSession,
    payload: UpdateLogoLayoutRequest,
) -> LogoResponse:
    """Update how the company's uploaded logo is arranged on outgoing PDF headers.

    Applies to newly rendered invoice, credit note, quote, order confirmation,
    packing slip, and payment reminder PDFs. Already issued documents keep the
    archived PDF bytes they were issued with. Every layout keeps the seller's
    full legal name on the PDF (bokføringsforskriften § 5-1-1 nr. 2). Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    updated = await logo_service.update_logo_layout(
        db, company=context.company, layout=payload.logo_layout
    )
    return LogoResponse(
        has_logo=context.company.logo_storage_key is not None,
        logo_version=logo_service.logo_version(context.company),
        logo_layout=updated,
    )


@router.delete(
    "/companies/{company_id}/faktura/logo",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("fjerne firmalogo"),
)
async def delete_faktura_logo(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> None:
    """Remove the company's uploaded logo from both database and storage.

    Future rendered PDFs and the web company selector will omit the logo; PDFs
    already archived in the bilag archive keep the bytes they were issued with.
    Refusals: 404 ``logo_not_found`` when the company has no logo uploaded.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await logo_service.delete_logo(db, storage, company=context.company)


@router.patch(
    "/companies/{company_id}/faktura/utseende",
    openapi_extra=key_write("endre standard fakturautseende"),
)
async def update_faktura_pdf_style(
    context: CurrentCompany,
    db: DbSession,
    payload: UpdatePdfStyleRequest,
) -> PdfStyleResponse:
    """Update the company's default visual style for newly created invoice PDFs.

    Applies as the default for new invoice drafts (`standard`, `moderne`,
    `klassisk`, `minimalistisk`, or `kontrast`). Individual drafts can still
    override `pdf_style` when created or edited, and already issued invoices
    always keep the visual style they were issued with. Registered before
    ``/faktura/{document_id}`` so the literal ``utseende`` segment never
    collides with integer document ids. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    updated = await faktura_service.update_company_pdf_style(
        db, company=context.company, pdf_style=payload.invoice_pdf_style
    )
    return PdfStyleResponse(invoice_pdf_style=updated)


@router.get(
    "/companies/{company_id}/faktura/utseende/eksempel",
    openapi_extra=KEY_READ,
)
async def preview_faktura_pdf_style(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    stil: Annotated[PdfStyle | None, Query()] = None,
    logo_utforming: Annotated[logo_service.LogoLayout | None, Query()] = None,
    spraak: Annotated[Literal["nb", "en"] | None, Query()] = None,
    inline: Annotated[bool, Query()] = False,
) -> Response:
    """Render an unsaved sample invoice PDF showing a chosen visual style and logo layout.

    Uses the company's real seller details, uploaded logo (and logo layout),
    primary bank account, and OCR/KID format (when enabled) with realistic
    sample lines so a person can compare ``standard``, ``moderne``,
    ``klassisk``, ``minimalistisk``, and ``kontrast`` (or ``side_by_side``,
    ``stacked``, ``compact_name``, and ``none`` logo header placements) before
    saving a default or issuing an invoice. Stores nothing and takes no number
    from the invoice series. Pass ``?stil=<style>`` (defaults to the company's
    configured style), ``?logo_utforming=<layout>`` (defaults to the company's
    configured logo layout), ``?spraak=nb|en`` (defaults to the active request
    language), and ``?inline=1`` for inline browser framing. Registered before
    ``/faktura/{document_id}`` so the literal ``utseende`` segment never
    collides with integer document ids. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    today = _oslo_today()
    chosen_style = stil or faktura_service.company_pdf_style_of(context.company)
    chosen_lang = spraak or ("en" if is_english() else "nb")
    upcoming = await faktura_service.peek_next_document_number(
        db, company=context.company, on=today
    )
    sample = faktura_pdf.build_sample_document(
        context.company,
        style=chosen_style,
        language=chosen_lang,
        issue_date=today,
        document_number=upcoming,
    )
    logo = await logo_service.load_logo(
        storage, company=context.company, layout_override=logo_utforming
    )
    filename = (
        f"sample-invoice-{chosen_style.value}.pdf"
        if chosen_lang == "en"
        else f"eksempel-faktura-{chosen_style.value}.pdf"
    )
    return file_response(
        faktura_pdf.render(sample, logo=logo, style=chosen_style),
        media_type="application/pdf",
        filename=filename,
        disposition="inline" if inline else "attachment",
        fallback="eksempel-faktura.pdf",
    )


def _number_series_response(
    status_obj: faktura_service.NumberSeriesStatus,
    *,
    issue_date: date,
    kid_config: kid.KidConfig | None = None,
) -> InvoiceSeriesResponse:
    sep: Literal["-", ""] = "" if status_obj.year_separator == "" else "-"
    return InvoiceSeriesResponse(
        number_format=status_obj.number_format,
        sequence_digits=status_obj.sequence_digits,
        year_digits=status_obj.year_digits,
        year_separator=sep,
        sequential_digits=status_obj.sequential_digits,
        current_year=status_obj.current_year,
        next_number=status_obj.next_number,
        next_document_number=status_obj.next_document_number,
        next_payment_reference=kid.preview_for_next(
            status_obj.next_document_number,
            issue_date=issue_date,
            config=kid_config,
        ),
        minimum_next_number=status_obj.minimum_next_number,
        highest_issued_number=status_obj.highest_issued_number,
        sequential_next_number=status_obj.sequential_next_number,
        sequential_minimum_next_number=status_obj.sequential_minimum_next_number,
        sequential_highest_issued=status_obj.sequential_highest_issued,
        year_next_number=status_obj.year_next_number,
        year_minimum_next_number=status_obj.year_minimum_next_number,
        year_highest_issued=status_obj.year_highest_issued,
        issued_count=status_obj.issued_count,
    )


@router.get("/companies/{company_id}/faktura/nummerserie", openapi_extra=KEY_READ)
async def get_number_series(context: CurrentCompany, db: DbSession) -> InvoiceSeriesResponse:
    """Read the company's invoice numbering settings and next-number preview.

    Returns whether the company uses yearly numbering with leading calendar year
    (``year_sequence``, the default for new companies; resets each calendar
    year with configurable ``year_digits`` 2-6 and ``year_separator`` ``"-"``
    or ``""``) or continuous numbering (``sequential``, plain integers by
    default or optional zero-padding via ``sequential_digits`` 1-6), along with
    the exact preview of the next document number and KID and the § 5-1-3
    minimum allowed next number for each mode. Registered before
    ``/faktura/{document_id}``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    today = _oslo_today()
    status_obj = await faktura_service.get_number_series(db, company=context.company, today=today)
    return _number_series_response(
        status_obj,
        issue_date=today,
        kid_config=kid.config_from_bank_account(context.company.primary_bank_account),
    )


@router.put(
    "/companies/{company_id}/faktura/nummerserie",
    openapi_extra=key_post("endre fakturanummerering"),
)
async def update_number_series(
    payload: UpdateInvoiceSeriesRequest,
    context: CurrentCompany,
    db: DbSession,
) -> InvoiceSeriesResponse:
    """Update the company's invoice numbering format, digit count, separator, or next number.

    Switches between ``year_sequence`` (leading year resetting each calendar
    year, e.g. ``2026-0001`` or ``20260001``) and ``sequential`` (continuous
    numbers, plain or zero-padded), optionally sets ``sequence_digits`` (2-6
    for ``year_sequence``, 1-6 for ``sequential`` where 1 means no leading
    zeros) and ``year_separator`` (``"-"`` or ``""`` for ``year_sequence``),
    and optionally advances ``next_number`` forward within the chosen format
    (and calendar ``year`` when using ``year_sequence``). Enforces
    bokføringsforskriften § 5-1-3: already-issued invoices and credit notes are
    never changed, and counters can never move backwards or collide with an
    already-issued document number. Registered before ``/faktura/{document_id}``.

    Refusals: 409 ``number_series_conflict`` when ``next_number`` would move
    backwards or the resulting number was already issued; 422
    ``invalid_number_series`` for invalid bounds, invalid ``sequence_digits`` or
    ``year_separator``, or supplying ``year``/``year_separator`` in
    ``sequential`` mode. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    today = _oslo_today()
    status_obj = await faktura_service.update_number_series(
        db,
        company=context.company,
        number_format=payload.number_format,
        next_number=payload.next_number,
        year=payload.year,
        sequence_digits=payload.sequence_digits,
        year_separator=payload.year_separator,
        today=today,
    )
    return _number_series_response(
        status_obj,
        issue_date=today,
        kid_config=kid.config_from_bank_account(context.company.primary_bank_account),
    )


@router.get("/companies/{company_id}/faktura/neste-nummer", openapi_extra=KEY_READ)
async def next_number(
    context: CurrentCompany,
    db: DbSession,
    on: Annotated[date | None, Query()] = None,
    bank_account_id: Annotated[int | None, Query()] = None,
) -> NextNumberResponse:
    """The number and KID the next issued invoice would get.

    Registered **before** ``/faktura/{document_id}``, and that is load-bearing
    rather than tidy: the path parameter there matches any segment and is only
    then validated as an ``int``, so a route declared after it would answer 422
    for this URL instead of running.

    Pass optional ``?on=YYYY-MM-DD`` to preview the document number and KID for
    a chosen invoice date (important for ``YYYY-XXXX`` yearly number series and
    for the date prefix in the automatic KID), and optional
    ``?bank_account_id=<id>`` to preview the KID using that bank account's OCR
    format, length, and modulus (defaults to the company's primary bank
    account). Also returns ``previous_month_end_lawful_date`` during the first
    15 Norwegian business days of a month (bokføringsforskriften § 5-1-3 tredje
    ledd).

    It reserves nothing. Nothing is taken from the number series and nothing is
    written, so an invoice issued between this call and the next issue, or
    issuing on a later day, moves the preview on, which is why the form labels
    what it shows as a preview rather than printing it as settled. Reserving
    instead would mean a draft that was never issued had taken a number out of
    the series, and a gap in the series is what an auditor reads as a deleted
    invoice.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    today = _oslo_today()
    preview_date = on or today
    upcoming = await faktura_service.peek_next_document_number(
        db, company=context.company, on=preview_date
    )
    selected_account = context.company.primary_bank_account
    if bank_account_id is not None:
        for acct in context.company.bank_accounts:
            if acct.id == bank_account_id:
                selected_account = acct
                break
    return NextNumberResponse(
        document_number=upcoming,
        payment_reference=kid.preview_for_next(
            upcoming,
            issue_date=preview_date,
            config=kid.config_from_bank_account(selected_account),
        ),
    )


@router.get("/companies/{company_id}/faktura/valutakurs", openapi_extra=KEY_READ)
async def get_exchange_rate(
    context: CurrentCompany,
    valuta: Annotated[str, Query(min_length=3, max_length=3)],
    dato: Annotated[date | None, Query()] = None,
) -> ExchangeRateResponse:
    """Look up Norges Bank's published midkurs for foreign-currency invoicing.

    Returns NOK per 1 unit of ``valuta`` on ``dato`` (defaulting to today in
    Norway), automatically looking back up to 10 days over weekends and
    Norwegian public holidays and dividing out Norges Bank's ``UNIT_MULT``
    (e.g. JPY and ISK quoted per 100 units).

    Registered before ``/faktura/{document_id}`` so the literal ``valutakurs``
    segment never collides with the integer document id parameter. Refusals:
    422 ``unsupported_currency`` for unknown currency codes, and 502
    ``exchange_rate_unavailable`` when Norges Bank cannot be reached or has no
    published rate around ``dato``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rate = await faktura_service.lookup_exchange_rate(valuta, on=dato or _oslo_today())
    return ExchangeRateResponse(
        currency_code=rate.currency_code,
        quoted_on=rate.quoted_on,
        exchange_rate=rate.kroner_per_unit,
    )


@router.get(
    "/companies/{company_id}/faktura/{document_id}",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def get_faktura(document_id: int, context: CurrentCompany, db: DbSession) -> FakturaResponse:
    """One invoice or credit note, with its lines, VAT subtotals and totals.

    ``status`` says where the document is in its life. ``utkast`` is a draft: it
    has no number, is not in the books, and may be changed with PATCH or
    discarded with DELETE. ``utstedt`` is issued: numbered, posted to the
    ledger, and never changed again, because Norwegian bookkeeping rules
    (bokføringsforskriften § 5-2-7) allow an issued invoice to be corrected only
    by a kreditnota, ``POST …/kreditnota``.

    For a draft, ``violations`` lists what the rules for a sales document
    (bokføringsforskriften § 5-1) still find missing, each with a ``severity``:
    ``blokkerende`` stops it being issued, ``advarsel`` is only worth knowing.
    ``seller_bank_account`` is the kontonummer (bank account number) the
    invoice tells the customer to pay into, taken from the company's own
    accounts; null means the company has none, and then nothing can be issued.
    ``payment_reference`` is the KID, the Norwegian payment reference, which
    issuing sets when ``payment_reference_auto`` is true. Amounts are decimal
    strings.

    On an issued faktura, ``payment_state`` says whether the customer has paid
    (``ubetalt``, ``delvis_betalt``, ``betalt``, or ``kreditert`` once a
    kreditnota cancelled it), ``outstanding`` how much is left, ``overdue``
    whether the due date has passed with money still owed, and ``payments`` the
    payments registered, each with its voucher. Null on a draft and a
    kreditnota.

    404 ``invoice_not_found`` when the id is not one of this company's
    documents: list them with ``GET …/faktura`` to find the right one.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    summaries = await faktura_service.credit_summaries(db, [document.id])
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[document.id]
    )
    settled = await faktura_payments.settlements(
        db,
        company=context.company,
        documents=[document],
        credited_amounts={doc_id: s.credited_amount for doc_id, s in summaries.items()},
        credited_nok_amounts={doc_id: s.credited_amount_nok for doc_id, s in summaries.items()},
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=document
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    violations_override = (
        await faktura_service.check_with_books(
            db,
            company=context.company,
            document=document,
            today=_oslo_today(),
            peppol_setup_required=setup_required,
            attachments=attachments,
        )
        if not document.is_issued
        else None
    )
    return _faktura_response(
        document,
        credit_summary=summaries.get(document.id),
        sending=sent.get(document.id),
        settlement=settled.get(document.id),
        refund_settlement=refund_settlement,
        attachments=attachments,
        peppol_setup_required=setup_required,
        violations_override=violations_override,
    )


@router.patch(
    "/companies/{company_id}/faktura/{document_id}",
    openapi_extra=key_write("endre et fakturautkast"),
)
async def update_faktura(
    document_id: int,
    payload: UpdateFakturaRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FakturaResponse:
    """Update a draft sales invoice (fakturautkast) before it is issued.

    Only fields provided in the request are replaced; pass ``lines`` to replace
    the line list. Returns the updated draft with recalculated totals and live
    § 5-1 compliance ``violations``.

    Refused with 409 ``invoice_not_draft`` once the invoice has been issued
    (bokføringsforskriften § 5-2-7: issued documents are immutable and corrected
    with a credit note via ``POST …/faktura/{document_id}/kreditnota``), 404
    ``invoice_not_found``, or 422 on invalid lines, discounts, or currency.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    clear_issue_date = "issue_date" in payload.model_fields_set and payload.issue_date is None
    clear_delivery_date = (
        "delivery_date" in payload.model_fields_set and payload.delivery_date is None
    )
    clear_delivery_place = (
        "delivery_place" in payload.model_fields_set and payload.delivery_place is None
    )
    clear_due_date = "due_date" in payload.model_fields_set and payload.due_date is None
    clear_exchange_rate = (
        "exchange_rate" in payload.model_fields_set and payload.exchange_rate is None
    )
    clear_exchange_rate_date = (
        "exchange_rate_date" in payload.model_fields_set and payload.exchange_rate_date is None
    )
    document = await faktura_service.update_draft(
        db,
        company=context.company,
        document_pk=document_id,
        party_pk=payload.party_id,
        buyer_name=payload.buyer_name,
        buyer_orgnr=payload.buyer_orgnr,
        buyer_address_line=payload.buyer_address_line,
        buyer_postal_code=payload.buyer_postal_code,
        buyer_city=payload.buyer_city,
        buyer_country=payload.buyer_country,
        buyer_is_business=payload.buyer_is_business,
        issue_date=payload.issue_date,
        clear_issue_date=clear_issue_date,
        delivery_date=payload.delivery_date,
        clear_delivery_date=clear_delivery_date,
        delivery_place=payload.delivery_place,
        clear_delivery_place=clear_delivery_place,
        due_date=payload.due_date,
        clear_due_date=clear_due_date,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        sales_order_reference=payload.sales_order_reference,
        project_reference=payload.project_reference,
        payment_reference=payload.payment_reference,
        payment_reference_auto=payload.payment_reference_auto,
        bank_account_pk=payload.bank_account_id,
        note=payload.note,
        reverse_charge=payload.reverse_charge,
        document_discount_rate=(
            None
            if payload.document_discount_percent is None
            else payload.document_discount_percent / 100
        ),
        document_discount_amount=payload.document_discount_amount,
        language=payload.language,
        pdf_style=payload.pdf_style,
        currency_code=payload.currency_code,
        exchange_rate=payload.exchange_rate,
        clear_exchange_rate=clear_exchange_rate,
        exchange_rate_date=payload.exchange_rate_date,
        clear_exchange_rate_date=clear_exchange_rate_date,
        lines=None if payload.lines is None else [line.to_input() for line in payload.lines],
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    violations = await faktura_service.check_with_books(
        db,
        company=context.company,
        document=document,
        today=_oslo_today(),
        peppol_setup_required=setup_required,
        attachments=attachments,
    )
    return _faktura_response(
        document,
        attachments=attachments,
        peppol_setup_required=setup_required,
        violations_override=violations,
    )


@router.delete(
    "/companies/{company_id}/faktura/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et fakturautkast") | FAKTURA_INTEGRATION,
)
async def delete_faktura(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> None:
    """Discard a draft.

    Only a draft. It has no number, so discarding it leaves no gap in the series,
    which is the whole reason numbering waits until issue.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await faktura_service.delete_draft(
        db, company=context.company, document_pk=document_id, storage=storage
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/kopier",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("kopiere en faktura til nytt utkast"),
)
async def copy_faktura(document_id: int, context: CurrentCompany, db: DbSession) -> FakturaResponse:
    """Create a fresh draft invoice using an existing invoice, draft, or credit note as a template.

    Copies buyer details (refreshed from the customer register when linked to a
    ``party_id``), lines, discounts, currency, PDF language, references,
    delivery place, invoice note, and bank account selection. Sets fresh
    ``delivery_date`` (today in Norway) and ``due_date`` (preserving the
    original payment-term span in days, or 14 days by default).

    Nothing is numbered, posted, or sent; old KIDs, attachments, and foreign
    exchange rates are deliberately cleared so the new draft starts clean and
    can be freely edited with ``PATCH …/faktura/{document_id}`` or discarded
    with ``DELETE …/faktura/{document_id}``.

    Refusals: 404 ``invoice_not_found`` when ``document_id`` does not belong to
    this company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document = await faktura_service.copy_as_draft(
        db,
        company=context.company,
        document_pk=document_id,
        today=_oslo_today(),
    )
    setup_required = await _peppol_setup_required(db, context.company)
    return _faktura_response(
        document,
        peppol_setup_required=setup_required,
        seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
            document, context.company
        ),
        seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
            document, context.company
        ),
    )


@router.get("/companies/{company_id}/faktura/{document_id}/kontroll", openapi_extra=KEY_READ)
async def check_faktura(
    document_id: int, context: CurrentCompany, db: DbSession
) -> list[ViolationResponse]:
    """What still stands between this draft and a lawful invoice.

    Safe to call as often as the form likes: it reads, it does not write, and it
    runs exactly the checks issuing will run.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    findings = await faktura_service.check_with_books(
        db,
        company=context.company,
        document=document,
        today=_oslo_today(),
        peppol_setup_required=setup_required,
        attachments=attachments,
    )
    return [_violation_response(v) for v in findings]


@router.post(
    "/companies/{company_id}/faktura/{document_id}/utsted",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("utstede en faktura") | FAKTURA_INTEGRATION,
)
async def issue_faktura(
    document_id: int,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: Annotated[IssueFakturaRequest | None, Body()] = None,
) -> FakturaResponse:
    """Issue the draft: number it, post it, freeze its EHF, file its PDF.

    Irreversible. After this the document is history and is corrected only by a
    kreditnota. See :func:`credit_faktura` (or :func:`change_faktura_date` for
    an atomic date change). Optionally pass ``{"issue_date": "YYYY-MM-DD"}``
    (or set ``issue_date`` on the draft beforehand) to specify the invoice date;
    otherwise today's date is stamped. When this Myntos has a Peppol access
    point configured, issuing a business invoice (``buyer_is_business: true``)
    requires the company to be registered for e-invoicing first (422
    ``invoice_not_compliant``, ``field: "peppol_registration"``).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    setup_required = await _peppol_setup_required(db, context.company)
    document = await faktura_service.issue(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        user_id=user.id,
        today=payload.issue_date if payload is not None else None,
        peppol_setup_required=setup_required,
    )
    # Unpaid, and said so, rather than null like a draft.
    summaries = await faktura_service.credit_summaries(db, [document.id])
    settlement = await faktura_payments.settlement_of(
        db, company=context.company, document=document
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.utstedt",
        resource_type="sales_document",
        resource_id=document.id,
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    return _faktura_response(
        document,
        credit_summary=summaries.get(document.id),
        settlement=settlement,
        attachments=attachments,
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/kreditnota",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("lage en kreditnota"),
)
async def credit_faktura(
    document_id: int,
    payload: CreditNoteRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FakturaResponse:
    """Credit an issued faktura in full or in part with a kreditnota (§ 5-2-7).

    Omit ``lines`` for a 1-click full credit note mirroring the invoice. Pass
    custom ``lines`` (and optional ``document_discount_percent`` or
    ``document_discount_amount``) to issue a partial credit note as long as the
    cumulative gross credited across all credit notes for this invoice never
    exceeds the original invoice's total.

    Issued immediately rather than left as a draft: a correction the seller has
    already agreed to, sitting unissued, leaves the books showing revenue that
    is not owed. Refusals: 409 ``already_credited`` when nothing remains
    creditable; 422 ``credit_exceeds_invoice`` when the requested credit exceeds
    ``remaining_creditable``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document = await faktura_service.credit_note(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        note=payload.note,
        lines=None if payload.lines is None else [line.to_input() for line in payload.lines],
        document_discount_rate=(
            None
            if payload.document_discount_percent is None
            else payload.document_discount_percent / 100
        ),
        document_discount_amount=payload.document_discount_amount,
        user_id=user.id,
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=document
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.kreditert",
        resource_type="sales_document",
        resource_id=document.id,
    )
    return _faktura_response(document, refund_settlement=refund_settlement)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/endre-dato/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_change_faktura_date(
    document_id: int,
    payload: ChangeInvoiceDateRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ChangeInvoiceDatePreviewResponse:
    """Preview an atomic invoice date change without posting or consuming document numbers.

    Issued Norwegian sales invoices (faktura) cannot be edited in place
    (bokføringsforskriften § 5-2-7). Moving an issued invoice to a new
    ``issue_date`` atomically issues a full credit note (kreditnota) dated today
    (per GBS 1), issues a replacement invoice on ``issue_date`` with shifted
    ``due_date`` (or the supplied ``due_date`` / ``delivery_date``), and
    transfers any standing customer payments via a balanced 1500 reallocation
    voucher without touching 1920/1900 bank reconciliation.

    Call this read-only preview first and show the returned ``warnings``
    (including bokføringsforskriften § 5-1-3 backdating warnings, filed MVA
    period warnings, GBS 1 credit-note period notes, and already-sent notices)
    and ``blocking`` findings to the user before calling ``POST …/endre-dato``.

    Refusals: 404 ``invoice_not_found``; 409 ``invoice_date_change_not_allowed``
    when the document is a draft, credit note, already credited, written off, or
    has posted reminder fees; 422 ``invalid_invoice_date`` when out of range.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    setup_required = await _peppol_setup_required(db, context.company)
    preview = await faktura_service.preview_change_issue_date(
        db,
        company=context.company,
        document_pk=document_id,
        new_issue_date=payload.issue_date,
        new_due_date=payload.due_date,
        new_delivery_date=payload.delivery_date,
        today=_oslo_today(),
        peppol_setup_required=setup_required,
    )
    return ChangeInvoiceDatePreviewResponse(
        original_document_number=preview.original_document_number,
        original_issue_date=preview.original_issue_date,
        new_issue_date=preview.new_issue_date,
        new_due_date=preview.new_due_date,
        new_delivery_date=preview.new_delivery_date,
        credit_note_date=preview.credit_note_date,
        credit_note_same_period=preview.credit_note_same_period,
        previous_month_end_lawful_date=preview.previous_month_end_lawful_date,
        next_credit_note_number=preview.next_credit_note_number,
        next_invoice_number=preview.next_invoice_number,
        was_sent_to_customer=preview.was_sent_to_customer,
        sent_channels=list(preview.sent_channels),
        payments_to_transfer_count=preview.payments_to_transfer_count,
        payments_to_transfer_amount=preview.payments_to_transfer_amount,
        payments_to_transfer_nok=preview.payments_to_transfer_nok,
        payment_transfer_date=preview.payment_transfer_date,
        currency_code=preview.currency_code,
        warnings=[_violation_response(v) for v in preview.warnings],
        blocking=[_violation_response(v) for v in preview.blocking],
        can_proceed=preview.can_proceed,
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/endre-dato",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("endre fakturadato på en utstedt faktura"),
)
async def change_faktura_date(
    document_id: int,
    payload: ChangeInvoiceDateRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> ChangeInvoiceDateResponse:
    """Change the invoice date (fakturadato) of an issued sales invoice atomically.

    Irreversible posting. Preserves full Norwegian bookkeeping immutability
    (bokføringsloven / bokføringsforskriften § 5-2-7 & GBS 1) by running up to
    three balanced ledger postings in one transaction:
    1. Issues a full ``kreditnota`` dated today reversing the original invoice.
    2. Issues a replacement ``faktura`` copied from the original with the new
       ``issue_date`` (plus shifted ``due_date`` and optional ``delivery_date``),
       fresh document number, KID, frozen EHF XML, archived PDF, and ``SALG``
       voucher on ``issue_date``.
    3. When the original invoice had standing customer payments, posts a
       balanced 1500 Kundefordringer reallocation voucher transferring the
       settlement onto the replacement invoice without altering bank/cash
       vouchers or bank reconciliation.

    Call ``POST …/faktura/{document_id}/endre-dato/forhandsvis`` first and show
    any warnings (including bokføringsforskriften § 5-1-3 backdating warnings
    and already-sent customer notices) before calling this endpoint.

    Refusals: 404 ``invoice_not_found``; 409 ``invoice_date_change_not_allowed``
    (draft, credit note, already credited, written off, or reminder fees),
    ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_invoice_date`` or ``invoice_not_compliant``. Needs
    ``ledger:write`` (and ``post`` scope for keys).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    setup_required = await _peppol_setup_required(db, context.company)
    result = await faktura_service.change_issue_date(
        db,
        storage,
        company=context.company,
        document_pk=document_id,
        new_issue_date=payload.issue_date,
        new_due_date=payload.due_date,
        new_delivery_date=payload.delivery_date,
        note=payload.note,
        user_id=user.id,
        today=_oslo_today(),
        peppol_setup_required=setup_required,
    )

    docs = [result.original, result.credit_note, result.replacement]
    summaries = await faktura_service.credit_summaries(db, [d.id for d in docs])
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[d.id for d in docs]
    )
    settled = await faktura_payments.settlements(
        db,
        company=context.company,
        documents=docs,
        credited_amounts={doc_id: s.credited_amount for doc_id, s in summaries.items()},
        credited_nok_amounts={doc_id: s.credited_amount_nok for doc_id, s in summaries.items()},
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=result.credit_note
    )
    orig_attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=result.original.id
    )
    repl_attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=result.replacement.id
    )

    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.kreditert",
        resource_type="sales_document",
        resource_id=result.credit_note.id,
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.utstedt",
        resource_type="sales_document",
        resource_id=result.replacement.id,
    )

    return ChangeInvoiceDateResponse(
        original=_faktura_response(
            result.original,
            credit_summary=summaries.get(result.original.id),
            sending=sent.get(result.original.id),
            settlement=settled.get(result.original.id),
            attachments=orig_attachments,
        ),
        credit_note=_faktura_response(
            result.credit_note,
            sending=sent.get(result.credit_note.id),
            refund_settlement=refund_settlement,
        ),
        replacement=_faktura_response(
            result.replacement,
            credit_summary=summaries.get(result.replacement.id),
            sending=sent.get(result.replacement.id),
            settlement=settled.get(result.replacement.id),
            attachments=repl_attachments,
        ),
        payment_transfer_voucher_id=(
            result.payment_transfer_voucher.id
            if result.payment_transfer_voucher is not None
            else None
        ),
        payment_transfer_voucher_no=(
            result.payment_transfer_voucher.transaction_id
            if result.payment_transfer_voucher is not None
            else None
        ),
        transferred_payment_amount=result.transferred_payment_amount,
        transferred_payment_nok=result.transferred_payment_nok,
        credit_note_date=result.credit_note_date,
        credit_note_same_period=result.credit_note_same_period,
        was_sent_to_customer=result.was_sent_to_customer,
        sent_channels=list(result.sent_channels),
        warnings=[_violation_response(v) for v in result.warnings],
    )


@router.patch(
    "/companies/{company_id}/faktura/{document_id}/forfallsdato",
    openapi_extra=key_write("endre forfallsdato på en ubetalt faktura"),
)
async def change_faktura_due_date(
    document_id: int,
    payload: ChangeDueDateRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FakturaResponse:
    """Update the payment due date (forfallsdato) on an unpaid or partially paid issued invoice.

    Undoable metadata update: adjusts only ``due_date`` (and thereby overdue
    status, reminder eligibility, and cash-flow forecast dates) without issuing
    a credit note or modifying any posted ledger voucher, frozen EHF XML, or
    archived original bilag PDF.

    Refusals: 404 ``invoice_not_found``; 409 ``invoice_date_change_not_allowed``
    (draft, credit note, paid, credited, or written-off invoice); 422
    ``invalid_invoice_date`` (before ``issue_date``, unchanged, or invalid year).
    Requires ``ledger:write`` (and ``write`` scope for keys).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document = await faktura_service.change_due_date(
        db,
        company=context.company,
        document_pk=document_id,
        new_due_date=payload.due_date,
    )
    summaries = await faktura_service.credit_summaries(db, [document.id])
    summary = summaries.get(document.id)
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[document.id]
    )
    settled = await faktura_payments.settlements(
        db,
        company=context.company,
        documents=[document],
        credited_amounts={document.id: summary.credited_amount} if summary is not None else None,
        credited_nok_amounts=(
            {document.id: summary.credited_amount_nok} if summary is not None else None
        ),
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    return _faktura_response(
        document,
        credit_summary=summary,
        sending=sent.get(document.id),
        settlement=settled.get(document.id),
        attachments=attachments,
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/innbetalinger",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("registrere en innbetaling på en faktura"),
)
async def register_payment(
    document_id: int,
    payload: RegisterPaymentRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Register that the customer paid an issued invoice, in full or in part.

    Posts a voucher in «Inn- og utbetalinger» debiting 1920 (bank) or 1900
    (cash) and crediting 1500 Kundefordringer with the customer and
    ``settles_document_pk``, with no VAT.

    For foreign-currency invoices, supply ``paid_nok`` (actual NOK received in
    bank) and optionally ``settled_foreign_amount`` (defaults to the remaining
    foreign balance). Realized FX differences are booked VAT-free to 8060
    Valutagevinst (Cr) or 8160 Valutatap (Dr), with exact remaining NOK on 1500
    relieved on final settlement so 1500 zeroes cleanly.

    By default, paying more than ``outstanding`` is refused (422
    ``payment_exceeds_outstanding``). Set ``allow_overpayment=true`` to settle
    1500 up to the open receivable (closing the invoice as ``betalt``) and
    credit the excess to 2900 Forskudd fra kunder with the customer's
    ``party_id``; the excess is returned in ``overpayment_amount``.

    Refusals: 409 ``not_payable`` for drafts, credit notes, credited or
    written-off invoices; 422 ``payment_in_future`` for future dates; 422
    ``payment_exceeds_outstanding`` when overpaying without
    ``allow_overpayment=true`` or on an already-paid invoice; 409
    ``closed_financial_year``; 404 ``invoice_not_found``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document, _ = await faktura_payments.register_payment(
        db,
        company=context.company,
        document_pk=document_id,
        paid_on=payload.paid_on,
        amount=payload.amount,
        paid_nok=payload.paid_nok,
        settled_foreign_amount=payload.settled_foreign_amount,
        allow_overpayment=payload.allow_overpayment,
        payment_method=payload.payment_method,
        created_by_user_id=user.id,
    )
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="faktura.betalt",
        resource_type="sales_document",
        resource_id=document.id,
    )
    return await _settled_faktura_response(db, company=context.company, document=document)


async def _settled_faktura_response(
    db: DbSession,
    *,
    company: Company,
    document: SalesDocument,
) -> FakturaResponse:
    """Build a complete ``FakturaResponse`` after mutating an issued invoice's payments."""
    summaries = await faktura_service.credit_summaries(db, [document.id])
    summary = summaries.get(document.id)
    sent = await peppol_service.latest_transmissions(
        db, company=company, document_pks=[document.id]
    )
    settled = await faktura_payments.settlements(
        db,
        company=company,
        documents=[document],
        credited_amounts={document.id: summary.credited_amount} if summary is not None else None,
        credited_nok_amounts=(
            {document.id: summary.credited_amount_nok} if summary is not None else None
        ),
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=company, document_pk=document.id
    )
    return _faktura_response(
        document,
        credit_summary=summary,
        sending=sent.get(document.id),
        settlement=settled.get(document.id),
        attachments=attachments,
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/innbetalinger/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("markere en faktura som ubetalt ved å reversere innbetalinger"),
)
async def reverse_all_payments(
    document_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Mark a paid or partially paid invoice unpaid by reversing all standing payments atomically.

    Norwegian bookkeeping law (bokføringsloven § 9) forbids deleting posted
    payment vouchers. This endpoint posts an immutable mirror reversal voucher
    in the original payment period for each standing payment on the invoice
    (debiting 1500 Kundefordringer with ``settles_document_pk`` and crediting
    1920/1900, plus any 8060/8160 FX or 2900 customer advance lines), restoring
    the invoice to ``ubetalt`` in one atomic operation.

    Returns the updated invoice with recomputed ``payment_state``,
    ``outstanding``, ``overdue``, and empty ``payments``. To reverse only one
    instalment on a partially paid invoice, call
    ``POST …/faktura/{document_id}/innbetalinger/{voucher_id}/reverser``.

    Refusals: 404 ``invoice_not_found``; 409 ``not_payable`` (draft, credit
    note, or no standing payments); 409 ``cannot_reverse_here`` (payment was
    reallocated via an invoice date change); 409 ``period_locked`` or
    ``closed_financial_year``. Requires ``ledger:write`` and scope ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document, _ = await faktura_payments.reverse_all_payments(
        db,
        company=context.company,
        document_pk=document_id,
        created_by_user_id=user.id,
    )
    return await _settled_faktura_response(db, company=context.company, document=document)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/innbetalinger/{voucher_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere en innbetaling på en faktura"),
)
async def reverse_payment(
    document_id: int,
    voucher_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Reverse one customer payment on an issued invoice by posting its mirror voucher.

    Posted payment vouchers cannot be edited or deleted (bokføringsloven § 9).
    This endpoint verifies that ``voucher_id`` belongs to a standing payment on
    ``document_id`` in this company, posts an immutable mirror reversal in the
    original payment's period (preserving ``settles_document_pk``), and returns
    the updated invoice with recomputed ``payment_state`` (``ubetalt`` or
    ``delvis_betalt``), ``outstanding``, ``overdue``, and remaining
    ``payments``.

    Use ``POST /api/v1/companies/{company_id}/faktura/{document_id}/innbetalinger/reverser``
    to mark an invoice completely unpaid by reversing all standing payments in
    one atomic call.

    Refusals: 404 ``invoice_not_found`` or ``payment_not_found`` (voucher does
    not belong to this invoice or company); 409 ``already_reversed``,
    ``not_payable``, ``cannot_reverse_here``, ``period_locked``, or
    ``closed_financial_year``. Requires ``ledger:write`` and scope ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document, _ = await faktura_payments.reverse_payment(
        db,
        company=context.company,
        document_pk=document_id,
        voucher_pk=voucher_id,
        created_by_user_id=user.id,
    )
    return await _settled_faktura_response(db, company=context.company, document=document)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/refusjon",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("registrere en utbetaling av en kreditnota"),
)
async def register_credit_note_refund(
    document_id: int,
    payload: RegisterCreditNoteRefundRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FakturaResponse:
    """Book a bank or cash refund paid back to the customer on an issued credit note.

    Posts an immutable voucher in «Inn- og utbetalinger»: Dr 1500
    Kundefordringer (with customer ``party_id`` and
    ``settles_document_pk = credit_note.id``) / Cr 1920 (bank) or 1900 (cash),
    with no VAT. For foreign-currency credit notes, supply ``paid_nok`` (actual
    NOK paid out) and optional ``settled_foreign_amount``; realized FX
    differences are booked VAT-free to 8060 Valutagevinst (Cr) or 8160
    Valutatap (Dr).

    Cumulative refunds are capped at the credit note total and reversals via
    ``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal``
    restore the refundable balance automatically.

    Refusals: 409 ``not_refundable`` for drafts or sales invoices; 422
    ``refund_exceeds_credit_note`` when exceeding ``remaining_refundable``; 422
    ``payment_in_future`` for future dates; 409 ``closed_financial_year``; 404
    ``invoice_not_found``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    document, _ = await faktura_payments.register_credit_note_refund(
        db,
        company=context.company,
        credit_note_pk=document_id,
        refunded_on=payload.refunded_on,
        amount=payload.amount,
        paid_nok=payload.paid_nok,
        settled_foreign_amount=payload.settled_foreign_amount,
        payment_method=payload.payment_method,
        created_by_user_id=user.id,
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=document
    )
    return _faktura_response(document, refund_settlement=refund_settlement)


@router.get(
    "/companies/{company_id}/faktura/{document_id}/ehf",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def download_ehf(document_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """The e-invoice, exactly as it was frozen at issue.

    Served from the stored column rather than regenerated. From 2027 this XML is
    the sales document for a business customer, and a document rebuilt on every
    request is one that can quietly differ from what was sent.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id, include_ehf=True
    )
    if document.ehf_xml is None:
        if document.is_issued and document.seller_is_private:
            require_company_orgnr(context.company, feature="EHF-fil (elektronisk faktura)")
        raise EhfNotAvailableError(
            "fakturaen er ikke utstedt ennå, så det finnes ingen elektronisk faktura"
        )
    kind = "kreditnota" if document.is_credit_note else "faktura"
    return file_response(
        document.ehf_xml,
        media_type="application/xml",
        filename=f"{kind}-{document.document_number}.xml",
        disposition="attachment",
        fallback=f"{kind}.xml",
    )


@router.get(
    "/companies/{company_id}/faktura/{document_id}/pdf",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def download_pdf(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    inline: Annotated[bool, Query()] = False,
) -> Response:
    """The readable copy.

    Rendered on demand rather than served from the archive: for an issued
    document the inputs are frozen, and for a draft this is the preview that
    lets someone see the invoice before committing to it. Embeds the company's
    uploaded logo when one is configured. Pass ``?inline=1`` to render inline
    in a browser preview frame instead of triggering a file download.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    logo = await logo_service.load_logo(storage, company=context.company)
    extras = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    return file_response(
        faktura_pdf.render(
            document,
            logo=logo,
            attachment_names=[item.filename for item in extras],
        ),
        media_type="application/pdf",
        filename=faktura_pdf.filename_for(document),
        disposition="inline" if inline else "attachment",
        fallback="faktura.pdf",
    )


# --- Recurring invoice templates (faste fakturaer / abonnement) ----------------------


@router.get("/companies/{company_id}/faste-fakturaer", openapi_extra=KEY_READ)
async def list_faste_fakturaer(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> list[RecurringInvoiceResponse]:
    """List the company's recurring invoice templates (faste fakturaer / abonnement).

    Active templates sort first by ``next_issue_date`` so upcoming billing runs
    appear at the top. Generating from a template always creates a normal draft
    invoice (``utkast``) and never auto-issues or sends over Peppol.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    templates = await recurring_service.list_recurring(
        db, company=context.company, active_only=active_only
    )
    return [_recurring_response(item) for item in templates]


@router.post(
    "/companies/{company_id}/faste-fakturaer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette en fast faktura"),
)
async def create_fast_faktura(
    payload: CreateRecurringInvoiceRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> RecurringInvoiceResponse:
    """Create a recurring invoice template for a registered customer.

    ``interval`` is one of ``maanedlig`` (monthly), ``kvartalsvis`` (quarterly),
    ``halvaarlig`` (semi-annual), or ``aarlig`` (annual). ``lines`` uses the
    same line shape as ``POST …/faktura``. When ``language`` is omitted, the
    customer's default ``invoice_language`` (or ``nb``) is used.

    Does not issue any invoice or post anything to the ledger. Call
    ``POST …/faste-fakturaer/{recurring_id}/generer`` or
    ``POST …/faste-fakturaer/generer-forfalte`` to create editable drafts.

    Refusals: 404 ``party_not_found`` when ``party_id`` is not in this company;
    422 ``not_a_customer``, ``invalid_recurring_invoice``, ``invalid_line``,
    ``invalid_discount``, or ``invalid_language``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    template = await recurring_service.create_recurring(
        db,
        company=context.company,
        party_id=payload.party_id,
        title=payload.title,
        interval=payload.interval,
        next_issue_date=payload.next_issue_date,
        end_date=payload.end_date,
        payment_terms_days=payload.payment_terms_days,
        language=payload.language,
        delivery_place=payload.delivery_place,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        note=payload.note,
        document_discount_rate=payload.document_discount_percent / 100,
        document_discount_amount=payload.document_discount_amount,
        lines=[line.to_input() for line in payload.lines],
        active=payload.active,
        created_by_user_id=user.id,
    )
    return _recurring_response(template)


@router.post(
    "/companies/{company_id}/faste-fakturaer/generer-forfalte",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast for forfalte faste fakturaer"),
)
async def generate_due_faste_fakturaer(
    context: CurrentCompany,
    db: DbSession,
) -> list[GenerateRecurringResponse]:
    """Create draft invoices for every active recurring template due on or before today.

    Registered before ``/faste-fakturaer/{recurring_id}`` so the literal segment
    never collides with the integer id parameter. Each generated document is an
    ordinary editable ``utkast`` (never auto-issued or transmitted over Peppol),
    and each template's ``next_issue_date`` advances by one interval (auto-pausing
    when the new date passes ``end_date``).

    Returns an empty list when no active templates are due today. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    generated = await recurring_service.generate_due_drafts(db, company=context.company)
    setup_required = await _peppol_setup_required(db, context.company)
    return [
        GenerateRecurringResponse(
            draft=_faktura_response(
                draft,
                peppol_setup_required=setup_required,
                seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                    draft, context.company
                ),
                seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                    draft, context.company
                ),
            ),
            template=_recurring_response(template),
        )
        for draft, template in generated
    ]


@router.patch(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}",
    openapi_extra=key_write("endre en fast faktura"),
)
async def update_fast_faktura(
    recurring_id: int,
    payload: UpdateRecurringInvoiceRequest,
    context: CurrentCompany,
    db: DbSession,
) -> RecurringInvoiceResponse:
    """Update fields on an existing recurring invoice template, or pause/resume it.

    Only fields present in the request body are updated. Previously generated
    drafts and issued invoices are unaffected.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company; 422 on invalid dates, lines, discount, or language. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    template = await recurring_service.update_recurring(
        db,
        company=context.company,
        recurring_id=recurring_id,
        party_id=payload.party_id
        if "party_id" in fields and payload.party_id is not None
        else recurring_service.UNSET,
        title=payload.title
        if "title" in fields and payload.title is not None
        else recurring_service.UNSET,
        interval=payload.interval
        if "interval" in fields and payload.interval is not None
        else recurring_service.UNSET,
        next_issue_date=payload.next_issue_date
        if "next_issue_date" in fields and payload.next_issue_date is not None
        else recurring_service.UNSET,
        end_date=payload.end_date if "end_date" in fields else recurring_service.UNSET,
        payment_terms_days=payload.payment_terms_days
        if "payment_terms_days" in fields and payload.payment_terms_days is not None
        else recurring_service.UNSET,
        language=payload.language
        if "language" in fields and payload.language is not None
        else recurring_service.UNSET,
        delivery_place=payload.delivery_place
        if "delivery_place" in fields
        else recurring_service.UNSET,
        buyer_reference=payload.buyer_reference
        if "buyer_reference" in fields
        else recurring_service.UNSET,
        order_reference=payload.order_reference
        if "order_reference" in fields
        else recurring_service.UNSET,
        note=payload.note if "note" in fields else recurring_service.UNSET,
        document_discount_rate=(
            payload.document_discount_percent / 100
            if "document_discount_percent" in fields
            and payload.document_discount_percent is not None
            else recurring_service.UNSET
        ),
        document_discount_amount=(
            payload.document_discount_amount
            if "document_discount_amount" in fields and payload.document_discount_amount is not None
            else recurring_service.UNSET
        ),
        lines=(
            [line.to_input() for line in payload.lines]
            if "lines" in fields and payload.lines is not None
            else recurring_service.UNSET
        ),
        active=payload.active
        if "active" in fields and payload.active is not None
        else recurring_service.UNSET,
    )
    return _recurring_response(template)


@router.delete(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en fast faktura"),
)
async def delete_fast_faktura(recurring_id: int, context: CurrentCompany, db: DbSession) -> None:
    """Delete a recurring invoice template without affecting already-created drafts or invoices.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await recurring_service.delete_recurring(db, company=context.company, recurring_id=recurring_id)


@router.post(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/generer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast fra fast faktura"),
)
async def generate_fast_faktura(
    recurring_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> GenerateRecurringResponse:
    """Generate one editable draft invoice from ``recurring_id`` and advance its schedule.

    Always creates a normal ``utkast`` invoice (never auto-issues or sends over
    Peppol) with ``delivery_date`` set to the template's ``next_issue_date`` and
    ``due_date`` offset by ``payment_terms_days``. Advances ``next_issue_date``
    by one interval and automatically deactivates the template if the next date
    exceeds ``end_date``.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company; 422 ``invalid_recurring_invoice`` when the template is paused or
    past its ``end_date``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    draft, template = await recurring_service.generate_draft(
        db, company=context.company, recurring_id=recurring_id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    return GenerateRecurringResponse(
        draft=_faktura_response(
            draft,
            peppol_setup_required=setup_required,
            seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                draft, context.company
            ),
            seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                draft, context.company
            ),
        ),
        template=_recurring_response(template),
    )
