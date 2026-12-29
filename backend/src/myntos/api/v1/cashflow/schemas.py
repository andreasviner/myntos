"""Pydantic request and response schemas for the cash-flow register and bulk import."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, field_validator, model_validator

from myntos.domain.bilag import context as bilag_context
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger import cashflow_import, posting
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import AccountType
from myntos.domain.ledger.service import MAX_COMPOSITE_PARTS, PaymentMethod
from myntos.domain.mva.codes import CodeKind

_MAX_MONEY_AMOUNT = Decimal("1000000000000000.00")
_MAX_PG_INT32 = 2_147_483_647


def _validate_decimal_exponent(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite() or abs(value.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
        raise ValueError("beløpet er for stort")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise ValueError("beløpet har brøkdeler av et øre")
    return value


def _reject_nul(value: str | None) -> str | None:
    if value is not None and "\x00" in value:
        raise ValueError("feltet inneholder ugyldige tegn")
    return value


def _validate_non_blank_description(value: str) -> str:
    _reject_nul(value)
    if not value.strip():
        raise ValueError("beskrivelsen kan ikke være tom")
    return value


class CashFlowTypeResponse(BaseModel):
    code: str
    label: str
    direction: CashFlowDirection
    account_number: str
    default_tax_code: str
    note: str
    #: The category this one reverses, when it is a refund. Sent so the form can
    #: group the sixteen refunds apart from the eight ways of earning money.
    reverses: str | None = None
    #: The type of the category's account. Only in the company's own catalogue,
    #: where the form offers other accounts of the same type (see
    #: myntos.domain.ledger.service._basis_account).
    account_type: AccountType | None = None
    #: The add-on the category belongs to (``landbruk``), or null for the
    #: categories every business has. Only an add-on the company has switched
    #: on ever appears here.
    segment: str | None = None
    #: Which side of a trade the category is, which on a reversal is not the
    #: way the bank moved (CashFlowType.books_as). The form offers only the
    #: VAT codes of this side: a purchase posted under an output code puts
    #: its VAT on 2710 and reports it to the melding as a sale.
    books_as: CashFlowDirection
    #: Whether Norwegian bookkeeping law normally requires a receipt/invoice
    #: attachment for entries booked under this category.
    requires_bilag: bool = True


class TaxCodeResponse(BaseModel):
    code: str
    description: str
    # A percentage for display; the ledger keeps the fraction.
    rate_percent: Decimal
    #: What the code is in the MVA-melding: ``utgaaende`` a sale,
    #: ``inngaaende`` a purchase, ``omvendt`` a purchase the buyer calculates
    #: the VAT on itself. Null for 0, which fits either side.
    kind: CodeKind | None = None


class CatalogueResponse(BaseModel):
    """Everything the entry form needs to render itself."""

    types: list[CashFlowTypeResponse]
    tax_codes: list[TaxCodeResponse]
    max_attachment_bytes: int


class CatalogueAccountResponse(BaseModel):
    number: str
    description: str
    account_type: AccountType


class CompanyCatalogueResponse(CatalogueResponse):
    """The catalogue as one company's books see it today.

    Different from the shared one in three ways, each of them a decision the
    form must not make on its own: the default VAT code follows the company's
    registration status, the codes on offer are only the ones it may use, and
    a category whose account has been deactivated is not offered at all.
    """

    vat_registered: bool
    vat_registered_from: date | None
    vat_registered_until: date | None = None
    # Active accounts a category may be moved to, beside its own: the ones a
    # person added, and the seeded ones not locked to a purpose.
    accounts: list[CatalogueAccountResponse]
    #: Additional standard NS 4102 accounts (e.g. 8079 Annen finansinntekt) not
    #: yet activated in this company's chart of accounts, eligible for on-demand
    #: activation when chosen directly under Bank or Mottatt.
    standard_accounts: list[CatalogueAccountResponse] = []
    #: The add-ons these books have (``landbruk``), whose categories are in
    #: ``types``. Empty for most companies.
    segments: list[str] = []


class AttachmentResponse(BaseModel):
    id: int
    filename: str
    #: What the file actually is, sniffed on upload rather than trusted from the
    #: browser. The register labels each document with it, and every one of them
    #: said "PDF" until it was sent: nine screenshots of an AliExpress order came
    #: back as nine PDFs, which is the archive describing the bilag wrongly.
    content_type: str
    byte_size: int
    sha256: str


class RemoveAttachmentRequest(BaseModel):
    """Optional note explaining why a mistakenly uploaded document was removed."""

    reason: str | None = Field(default=None, max_length=255)


class RemovedAttachmentResponse(BaseModel):
    """A document marked removed from a voucher, kept in the § 13 audit trail."""

    id: int
    filename: str
    content_type: str
    byte_size: int
    sha256: str
    removed_at: datetime
    removed_by_name: str | None = None
    removed_reason: str | None = None


class DuplicateDocumentCheckRequest(BaseModel):
    """SHA-256 digests of files a user or agent is about to upload as bilag."""

    sha256: list[str] = Field(min_length=1, max_length=50)

    @field_validator("sha256")
    @classmethod
    def _validate_digests(cls, value: list[str]) -> list[str]:
        normalised: list[str] = []
        for item in value:
            cleaned = bilag_service.normalise_sha256(item)
            if cleaned is None:
                raise ValueError("ugyldig sha256-verdi (forventet 64 heksadesimale tegn)")
            normalised.append(cleaned)
        return normalised


class DuplicateDocumentMatchResponse(BaseModel):
    """One active voucher in this company that already holds a file with the same SHA-256."""

    sha256: str
    attachment_id: int
    filename: str
    uploaded_at: datetime
    voucher_id: int
    voucher_no: str
    financial_year: int
    occurred_on: date
    description: str
    journal_id: str


class DuplicateDocumentCheckResponse(BaseModel):
    """Matching active vouchers whose bilag archive already holds any of the queried digests."""

    matches: list[DuplicateDocumentMatchResponse]


class CashFlowPartResponse(BaseModel):
    """One line of a composite entry (sammensatt bilag)."""

    type_code: str | None
    type_label: str | None
    #: Which way this line moved money. On a settlement the sale is ``inn``
    #: and each deduction ``ut``, whatever the bank movement as a whole did.
    direction: CashFlowDirection
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    description: str
    #: The avdeling, prosjekt or driftsgren this line belongs to, by value id
    #: (``GET …/dimensjoner``). Empty when nobody chose one.
    dimension_value_ids: list[int] = []


class CashFlowResponse(BaseModel):
    id: int
    voucher_no: str
    occurred_on: date
    direction: CashFlowDirection
    type_code: str | None
    type_label: str | None
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    party_id: int | None
    party_name: str | None
    payment_account: str
    description: str
    is_reversal: bool
    # Set when this entry has been reversed; the UI greys it out rather than
    # hiding it, because the reversed entry is still part of the record.
    reversed_by_id: int | None
    # Set on the voucher a correction posted, naming the entry it replaced. The
    # register folds that entry and its reversal into one line underneath this
    # one, so an edit reads as one event instead of three payments.
    corrects_id: int | None
    # Who entered it. NULL for a voucher posted before the column existed, or
    # whose author has since been erased; the register shows «ukjent» rather
    # than dropping the line. The id comes along so the interface can tell two
    # colleagues with the same name apart without asking the name to be unique.
    created_by_id: int | None
    created_by_name: str | None
    # The key the author worked through, by the name its person gave it, when
    # the entry came from an agent or an integration rather than this page.
    created_via: str | None = None
    attachments: list[AttachmentResponse]
    #: Documents previously attached to this voucher and marked removed while
    #: remaining archived for bokføringsloven § 13 audit traceability.
    removed_attachments: list[RemovedAttachmentResponse] = []
    #: The lines of a composite entry, whose ``type_code`` is ``sammensatt``.
    #: Empty for an ordinary entry. On a composite entry ``tax_code`` is null
    #: (each line has its own) and ``vat_amount`` is the VAT that moved with
    #: the money, netted across the lines.
    parts: list[CashFlowPartResponse] = []
    #: The avdeling, prosjekt or driftsgren of an ordinary entry, by value id.
    #: Empty on a composite entry, whose lines carry their own in ``parts``.
    dimension_value_ids: list[int] = []
    #: Optional human-written internal note («Internt notat») saved alongside the
    #: voucher for edit prefill, analysis, and review.
    internal_note: str | None = None


class TypeTotalResponse(BaseModel):
    type_code: str | None
    type_label: str | None
    direction: CashFlowDirection
    total: Decimal
    count: int


class SummaryResponse(BaseModel):
    financial_year: int
    total_in: Decimal
    total_out: Decimal
    net: Decimal
    entry_count: int
    output_vat: Decimal
    input_vat: Decimal
    # What is owed now: the balance on 2700, 2710 and 2740 across every year.
    # Positive means owed to Skatteetaten, negative means owed to you. Read off
    # the books, not an MVA-melding.
    vat_position: Decimal
    # The part of vat_position already filed and settled onto 2740, waiting
    # for its payment to be posted.
    vat_settled: Decimal
    cash_position: Decimal
    # Open balance on 2385 Kredittkortgjeld across every year (credit minus
    # debit): positive means owed on the company's credit card(s).
    credit_card_balance: Decimal = Decimal("0.00")
    # Open balance on 2930 Skyldig lønn + 2600 Forskuddstrekk + 2770 Skyldig AGA
    # (credit minus debit): positive means posted payroll obligations not yet paid
    # out from the bank account.
    payroll_payable: Decimal = Decimal("0.00")
    # The date of the last voucher in the books, any year; null when empty.
    books_through: date | None
    # Set to books_through when a VAT deadline has passed since it: the
    # positions are as of that day, not today. Null when the books are current.
    positions_as_of: date | None
    by_type: list[TypeTotalResponse]


class CreateCashFlowRequest(BaseModel):
    type_code: str = Field(min_length=1, max_length=64)
    occurred_on: date
    # Gross: what left or entered the account, VAT included.
    gross_amount: Decimal = Field(gt=0, le=_MAX_MONEY_AMOUNT)
    description: str = Field(min_length=1, max_length=255)
    # Overrides the type's default. The defaults are assumptions, not verdicts
    # (see the notes in myntos.domain.ledger.cashflow).
    tax_code: str | None = Field(default=None, max_length=32)
    # Optional explicit VAT amount for mixed-VAT bills (e.g. a mobile phone bill
    # where only some items carry 25% VAT), rounded invoices (øresavrunding), or
    # invoices with VAT-free deductions (such as strømstøtte or a prior
    # overpayment). Leave null to derive VAT automatically from gross_amount and
    # tax_code; when the explicit VAT differs from standard split_gross, Myntos
    # splits the voucher cleanly into a taxable line (exact vat / rate) and a
    # VAT-free addition or deduction line (code 0).
    vat_amount: Decimal | None = Field(default=None, ge=0, le=_MAX_MONEY_AMOUNT)
    payment_method: PaymentMethod = PaymentMethod.BANK
    # Optional GL payment account (e.g. "1960" for a broker/foreign account or
    # "1921" for a savings account) when payment_method is "bank". Must exist
    # in the company's chart of accounts, be active, and be marked as a bank
    # account (1920, 1900, or is_bank_account=True).
    payment_account_number: str | None = Field(default=None, max_length=32)
    # Optional: plenty of payments have no counterparty worth registering, and
    # demanding one makes people invent placeholder suppliers.
    party_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    # Another account of the same type than the category's own, from the
    # company's kontoplan. Left out, the category's account is used.
    account_number: str | None = Field(default=None, max_length=32)
    # The avdeling, prosjekt or driftsgren the payment belongs to, at most one
    # per dimension. Optional, like the party: most companies have no
    # dimensions, and one that does still has entries that belong to none.
    # Nine is a ceiling on a list nobody needs more than three of.
    dimension_value_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] = Field(
        default_factory=list, max_length=9
    )
    # Optional project (time_project.id) shortcut; merges the project's unified
    # SAF-T PROSJEKT dimension value automatically.
    project_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    # Optional human-written internal note («Internt notat») stored separately
    # from statutory voucher_explanation and never silencing missing-receipt checks.
    internal_note: str | None = Field(
        default=None, max_length=bilag_context.MAX_INTERNAL_NOTE_CHARS
    )
    # Optional structured internal provenance (human prompt, KI notes, choices,
    # and manual field overrides) for downstream analysis and review.
    booking_context: bilag_context.EntryContextInput | None = None

    @field_validator("gross_amount", "vat_amount")
    @classmethod
    def _validate_amounts(cls, value: Decimal | None) -> Decimal | None:
        return _validate_decimal_exponent(value)

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        return _validate_non_blank_description(value)

    @field_validator("type_code", "tax_code", "account_number", "payment_account_number")
    @classmethod
    def _validate_no_nul_fields(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class CompositeLineRequest(BaseModel):
    """One line of a composite entry: a category and the gross amount it moved."""

    type_code: str = Field(min_length=1, max_length=64)
    # Gross, like an ordinary entry: the amount with VAT, as the settlement
    # prints it. Always positive; the category says which way it went.
    gross_amount: Decimal = Field(gt=0, le=_MAX_MONEY_AMOUNT)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    # The line's own text, when it needs one ("Omsetningsavgift 0,10 kr/l").
    # Left out, the line carries the voucher's description.
    description: str | None = Field(default=None, max_length=255)
    # Per line, because one settlement is several driftsgrener: the milk to
    # the milk production, the feed deducted from it perhaps to the sheep.
    dimension_value_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] = Field(
        default_factory=list, max_length=9
    )
    project_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)

    @field_validator("gross_amount")
    @classmethod
    def _validate_gross_amount(cls, value: Decimal) -> Decimal:
        checked = _validate_decimal_exponent(value)
        assert checked is not None  # noqa: S101
        return checked

    @field_validator("type_code", "tax_code", "account_number", "description")
    @classmethod
    def _validate_no_nul_fields(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class CreateCompositeRequest(BaseModel):
    occurred_on: date
    description: str = Field(min_length=1, max_length=255)
    lines: list[CompositeLineRequest] = Field(min_length=2, max_length=MAX_COMPOSITE_PARTS)
    payment_method: PaymentMethod = PaymentMethod.BANK
    # Optional GL payment account (e.g. "1960" for a broker/foreign account or
    # "1921" for a savings account) when payment_method is "bank". Must exist
    # in the company's chart of accounts, be active, and be marked as a bank
    # account (1920, 1900, or is_bank_account=True).
    payment_account_number: str | None = Field(default=None, max_length=32)
    party_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    internal_note: str | None = Field(
        default=None, max_length=bilag_context.MAX_INTERNAL_NOTE_CHARS
    )
    booking_context: bilag_context.EntryContextInput | None = None

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        return _validate_non_blank_description(value)

    @field_validator("payment_account_number")
    @classmethod
    def _validate_payment_account_no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)

    @model_validator(mode="after")
    def _validate_total_gross(self) -> CreateCompositeRequest:
        total = sum((line.gross_amount for line in self.lines), Decimal("0.00"))
        if not total.is_finite() or total > _MAX_MONEY_AMOUNT:
            raise ValueError("beløpet er for stort")
        return self


# --- Bulk Excel / CSV import schemas ---------------------------------------------


class CashFlowImportRowResponse(BaseModel):
    """Preview or posting result for one row in an uploaded In-and-out spreadsheet."""

    row_number: int
    occurred_on: date | None
    direction: CashFlowDirection | None
    type_code: str | None
    type_label: str | None
    account_number: str | None
    tax_code: str | None
    description: str
    party_name: str | None
    party_action: str
    payment_method: PaymentMethod
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    explicit_vat_amount: Decimal | None = None
    vat_free_amount: Decimal = Decimal("0.00")
    high_vat_warning: bool = False
    reverse_charge: bool = False
    reverse_charge_deductible: bool = False
    requires_bilag: bool
    possible_duplicate: bool
    status: str
    message: str
    voucher_id: int | None = None
    voucher_no: str | None = None


class CashFlowImportResponse(BaseModel):
    """Aggregate preview or booking result for a bulk cash-flow Excel/CSV import."""

    company_id: int
    dry_run: bool
    total_rows: int
    valid_count: int
    booked_count: int
    error_count: int
    duplicate_warning_count: int
    high_vat_warning_count: int = 0
    missing_bilag_count: int
    total_in: Decimal
    total_out: Decimal
    net: Decimal
    total_vat: Decimal
    total_reverse_charge_vat: Decimal = Decimal("0.00")
    reverse_charge_count: int = 0
    total_credit_card: Decimal = Decimal("0.00")
    rows: list[CashFlowImportRowResponse]


class CashFlowImportRowRequest(BaseModel):
    """One reviewed or adjusted payment row submitted as JSON."""

    row_number: int = Field(default=1, ge=1)
    occurred_on: date | None = None
    direction: CashFlowDirection | None = None
    type_code: str | None = Field(default=None, max_length=120)
    account_number: str | None = Field(default=None, max_length=32)
    tax_code: str | None = Field(default=None, max_length=32)
    description: str = Field(default="", max_length=255)
    party_name: str | None = Field(default=None, max_length=255)
    orgnr: str | None = Field(default=None, max_length=32)
    payment_method: PaymentMethod = PaymentMethod.BANK
    gross_amount: Decimal | None = None
    explicit_vat_amount: Decimal | None = None


class CashFlowImportRowsRequest(BaseModel):
    """Batch of reviewed/edited payment rows to preview or post."""

    create_missing_parties: bool = True
    rows: list[CashFlowImportRowRequest] = Field(
        min_length=1, max_length=cashflow_import.MAX_IMPORT_ROWS
    )
