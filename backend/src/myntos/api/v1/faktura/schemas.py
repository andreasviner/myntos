"""Pydantic request and response schemas for invoicing (faktura) endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from myntos.api.v1.peppol import TransmissionResponse
from myntos.domain.bilag import context as bilag_context
from myntos.domain.faktura import compliance
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.errors import InvalidDiscountError, InvalidLineError
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_UNIT_CODE,
    MAX_INVOICE_NOTE_LENGTH,
    DocumentNumberFormat,
    DocumentType,
    InvoiceStatus,
    PdfStyle,
)
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger.service import PaymentMethod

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


def discount_percent_to_rate(value: Decimal, *, is_document: bool = False) -> Decimal:
    """Convert a 0..100 wire percentage to a fraction without Decimal overflow."""
    error_cls: type[Exception] = InvalidDiscountError if is_document else InvalidLineError
    if not value.is_finite() or not Decimal(0) <= value <= Decimal(100):
        raise error_cls(
            "fakturarabatt i prosent må være mellom 0 og 100"
            if is_document
            else "rabatten må være mellom 0 og 100 prosent"
        )
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -4:
        raise error_cls(
            "fakturarabatt (%) har for mange desimaler"
            if is_document
            else "rabatt har for mange desimaler"
        )
    if value == 0:
        return Decimal(0)
    return value / 100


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
            discount_rate=discount_percent_to_rate(self.discount_percent),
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
    project_id: int | None = None
    project_code: str | None = None
    project_name: str | None = None
    dimension_value_ids: list[int] = Field(default_factory=list)
    payment_reference: str | None
    # Whether issue assigns the KID. On a draft that is the whole answer, since
    # payment_reference is still null; on an issued document the reference above
    # is the fact and this only records where it came from.
    payment_reference_auto: bool
    note: str | None
    #: Strictly internal human note («Internt notat»); never printed on customer PDF or EHF.
    internal_note: str | None = None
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
    project_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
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
    # Strictly internal human note («Internt notat»); never shown on PDF or EHF.
    internal_note: str | None = Field(
        default=None, max_length=bilag_context.MAX_INTERNAL_NOTE_CHARS
    )
    # Optional structured internal provenance for downstream analysis and review.
    booking_context: bilag_context.EntryContextInput | None = None
    reverse_charge: bool = False
    document_discount_percent: Decimal = Field(default=Decimal(0))
    document_discount_amount: Decimal = Field(default=Decimal(0))
    language: str | None = Field(default=None, max_length=8)
    pdf_style: PdfStyle | None = None
    lines: list[LinePayload] = Field(default_factory=list, max_length=500)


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
    project_id: int | None = None
    dimension_value_ids: list[int] | None = Field(default=None, max_length=9)
    # An empty string is the way to clear a KID: ``None`` means "leave it alone".
    payment_reference: str | None = Field(default=None, max_length=32)
    payment_reference_auto: bool | None = None
    bank_account_id: int | None = None
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    internal_note: str | None = Field(
        default=None, max_length=bilag_context.MAX_INTERNAL_NOTE_CHARS
    )
    booking_context: bilag_context.EntryContextInput | None = None
    reverse_charge: bool | None = None
    document_discount_percent: Decimal | None = None
    document_discount_amount: Decimal | None = None
    language: str | None = Field(default=None, max_length=8)
    pdf_style: PdfStyle | None = None
    lines: list[LinePayload] | None = Field(default=None, max_length=500)


class IssueFakturaRequest(BaseModel):
    """Optional overrides supplied at the moment a draft invoice is issued."""

    issue_date: date | None = None


class CreditNoteRequest(BaseModel):
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    # Omit ``lines`` for a 1-click full credit note mirroring the invoice.
    # Supply ``lines`` to issue a partial credit note (bounded by remaining creditable gross).
    lines: list[LinePayload] | None = Field(default=None, max_length=500)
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


# --- Logo, style, series, payments & recurring --------------------------------------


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


class EmailStyleResponse(BaseModel):
    """The company's visual style and logo header layout for outgoing invoice emails."""

    invoice_email_style: PdfStyle = PdfStyle.STANDARD
    email_logo_layout: logo_service.EmailLogoLayout = logo_service.EmailLogoLayout.SIDE_BY_SIDE


class UpdateEmailStyleRequest(BaseModel):
    """Update the visual theme and/or company logo placement used in outgoing document emails."""

    invoice_email_style: PdfStyle | None = Field(
        default=None,
        description=(
            "Visual theme for outgoing invoice, quote, and reminder emails: `standard`, "
            "`moderne`, `klassisk`, `minimalistisk`, or `kontrast`."
        ),
    )
    email_logo_layout: logo_service.EmailLogoLayout | None = Field(
        default=None,
        description=(
            "Header arrangement for the company logo in outgoing emails: `side_by_side` "
            "(logo, vertical rule, seller name), `stacked` (logo above seller name), "
            "`compact_name` (logo only at top, seller name in sign-off), `top_right` "
            "(same text header as `none` with the logo in the top-right corner), or "
            "`none` (text only)."
        ),
    )

    @model_validator(mode="after")
    def _require_at_least_one_field(self) -> UpdateEmailStyleRequest:
        if self.invoice_email_style is None and self.email_logo_layout is None:
            raise ValueError("Oppgi minst ett felt: invoice_email_style eller email_logo_layout.")
        return self


class EmailStylePreviewResponse(BaseModel):
    """Unsaved sample invoice email HTML & text rendered with the company's branding."""

    company_id: int
    style: PdfStyle
    logo_layout: logo_service.EmailLogoLayout
    subject: str
    text_body: str
    html_body: str
    reply_to: str | None = None
    has_logo: bool = False


# Recurring invoice schemas live in ``recurring_schemas.py`` to keep this module concise.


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
    def _require_amount_or_paid_nok(self) -> RegisterPaymentRequest:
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
    def _require_amount_or_paid_nok(self) -> RegisterCreditNoteRefundRequest:
        if self.amount is None and self.paid_nok is None:
            raise ValueError("oppgi enten amount eller paid_nok")
        return self


class NextNumberResponse(BaseModel):
    """What the next issued invoice would be numbered, and its KID.

    A preview, not a reservation (see :func:`next_number`).
    """

    document_number: str
    payment_reference: str
    prefix: str = ""


class InvoiceSeriesResponse(BaseModel):
    """Invoice numbering format, prefix, digit settings, preview, and § 5-1-3 bounds."""

    number_format: DocumentNumberFormat
    prefix: str = ""
    can_change_prefix: bool = True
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
    """Change invoice numbering format, optional prefix, digit count, separator, and/or counter.

    Every field is optional so a caller can switch between ``year_sequence``
    (e.g. ``2026-0001``, ``20260001``, or ``INV-2026-0001``) and ``sequential``
    (e.g. ``1, 2, 3``, ``0001, 0002``, or ``FAK-1001``), configure an optional
    alphanumeric ``prefix`` (1-8 ASCII letters/digits starting with a letter,
    optionally ending with ``-``, such as ``"INV-"`` or ``"FAK-"``; pass ``""``
    to clear), adjust ``sequence_digits`` (2-6 for ``year_sequence``; 1-6 for
    ``sequential`` where 1 means unpadded) or ``year_separator`` (``"-"`` or
    ``""``), or advance ``next_number`` inside the active format. ``year`` only
    applies when ``number_format`` resolves to ``year_sequence`` and defaults to
    the current Norwegian calendar year. Under bokføringsforskriften § 5-1-3,
    ``prefix`` can only be changed before the company has issued its first
    invoice or credit note.
    """

    number_format: DocumentNumberFormat | None = None
    prefix: str | None = Field(default=None, max_length=64)
    next_number: int | None = Field(default=None, ge=1, le=999_999_999)
    year: int | None = Field(default=None, ge=1900, le=9999)
    sequence_digits: int | None = None
    year_separator: str | None = Field(default=None, max_length=4)
