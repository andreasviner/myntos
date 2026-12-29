"""Pydantic request and response schemas for bank statement import, reconciliation, and rules."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from myntos.api.v1.bank_schemas import (
    CompositeFromLineItemRequest as CompositeFromLineItemRequest,
)
from myntos.api.v1.bank_schemas import (
    ConfirmMatchRequest as ConfirmMatchRequest,
)
from myntos.api.v1.bank_schemas import (
    CreateCompositeFromLineRequest as CreateCompositeFromLineRequest,
)
from myntos.api.v1.bank_schemas import (
    CustomerAllocationRequest as CustomerAllocationRequest,
)
from myntos.api.v1.bank_schemas import (
    MatchedVoucherResponse as MatchedVoucherResponse,
)
from myntos.api.v1.bank_schemas import (
    MatchMultipleVouchersRequest as MatchMultipleVouchersRequest,
)
from myntos.api.v1.bank_schemas import (
    MultiMatchInvoicesRequest as MultiMatchInvoicesRequest,
)
from myntos.api.v1.bank_schemas import (
    SupplierAllocationRequest as SupplierAllocationRequest,
)
from myntos.api.v1.bank_schemas import (
    UnmatchedBankVoucherResponse as UnmatchedBankVoucherResponse,
)
from myntos.domain.bank.rules import MAX_BATCH_APPLY, MAX_PRIORITY, RuleDirection
from myntos.domain.bank.smart_suggestions import MAX_BATCH_SMART_LINES, RefundRole, SmartKind
from myntos.domain.bank.transfers import MAX_BATCH_TRANSFERS
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.service import MAX_COMPOSITE_PARTS
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.mottak.service import SenderTrust


class StatementResponse(BaseModel):
    id: int
    # Sent so lib/api.ts can check the answer belongs to the company on screen,
    # as it does for every company-scoped answer that names one.
    company_id: int
    bank_account_id: int
    account: str
    account_label: str | None
    statement_ref: str
    from_date: date
    to_date: date
    opening_balance: Decimal
    closing_balance: Decimal
    has_verified_balance: bool = True
    lines_new: int
    lines_known: int
    filename: str
    camt_version: str
    sha256: str
    imported_at: datetime


class ImportResponse(BaseModel):
    statements: list[StatementResponse]
    # True when the same file had been imported before. Nothing was stored, and
    # the statements are the ones the first import made.
    already_imported: bool
    skipped_unbooked: int


class CsvColumnMappingPayload(BaseModel):
    """Optional column-name overrides for a bank CSV statement import."""

    date_column: str | None = Field(default=None, max_length=120)
    value_date_column: str | None = Field(default=None, max_length=120)
    amount_column: str | None = Field(default=None, max_length=120)
    in_column: str | None = Field(default=None, max_length=120)
    out_column: str | None = Field(default=None, max_length=120)
    description_column: str | None = Field(default=None, max_length=120)
    counterparty_column: str | None = Field(default=None, max_length=120)
    kid_column: str | None = Field(default=None, max_length=120)
    reference_column: str | None = Field(default=None, max_length=120)
    balance_column: str | None = Field(default=None, max_length=120)
    currency_column: str | None = Field(default=None, max_length=120)
    type_column: str | None = Field(default=None, max_length=120)
    status_column: str | None = Field(default=None, max_length=120)
    delimiter: str | None = Field(default=None, max_length=4)
    invert_amount_sign: bool = False
    skip_rows: int | None = Field(default=None, ge=0, le=100)


class CsvPreviewLineResponse(BaseModel):
    booking_date: date
    value_date: date | None
    direction: CashFlowDirection
    amount: Decimal
    currency: str
    original_currency: str | None = None
    original_amount: Decimal | None = None
    counterparty_name: str | None
    remittance: str | None
    kid: str | None
    bank_reference: str | None
    additional_info: str | None
    status: Literal["ny", "finnes", "overlapp"]


class CsvPreviewResponse(BaseModel):
    company_id: int
    filename: str
    detected_bank: str
    delimiter: str
    encoding: str
    headers: list[str]
    mapping: CsvColumnMappingPayload
    detected_account_number: str | None
    suggested_bank_account_id: int | None
    from_date: date
    to_date: date
    currency: str
    total_rows: int
    new_rows: int
    known_rows: int
    overlap_skipped_rows: int
    existing_in_period_rows: int
    skipped_unbooked: int
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    has_verified_balance: bool
    already_imported: bool
    warnings: list[str]
    sample_lines: list[CsvPreviewLineResponse]


class SuggestionResponse(BaseModel):
    voucher_id: int
    voucher_no: str
    occurred_on: date
    description: str
    party_name: str | None
    type_label: str | None
    score: int
    # "sterk" or "mulig". Both can be confirmed; the word is what the page
    # shows instead of a number nobody can check.
    confidence: Literal["sterk", "mulig"]
    reasons: list[str]


class InvoiceHintResponse(BaseModel):
    document_id: int
    document_number: str | None
    buyer_name: str
    # What is still owed on it, and whether it is paid: the line can be
    # registered as its payment (POST …/linjer/{line_id}/faktura/{document_id})
    # while ``outstanding`` is above zero.
    outstanding: Decimal
    payment_state: PaymentState


class SupplierInvoiceSuggestionResponse(BaseModel):
    supplier_invoice_id: int
    invoice_number: str
    supplier_name: str
    due_date: date
    gross_amount: Decimal
    outstanding: Decimal
    payment_reference: str | None
    payment_state: SupplierPaymentState
    score: int
    confidence: Literal["sterk", "mulig"]
    reasons: list[str]


class SubledgerSuggestionResponse(BaseModel):
    """Ranked open 1500/2400 subledger balance (IB / unlinked) candidate for a bank line."""

    party_id: int
    party_name: str
    account_number: str
    type_code: str
    open_balance: Decimal
    unlinked_open_balance: Decimal
    score: int
    confidence: Literal["sterk", "mulig"]
    reasons: list[str]


class IncomingEhfSuggestionResponse(BaseModel):
    """Ranked unhandled incoming EHF (status=ny) candidate for a bank line."""

    incoming_id: int
    document_type: Literal["faktura", "kreditnota"]
    invoice_number: str
    seller_name: str
    seller_orgnr: str | None
    issue_date: date | None
    due_date: date | None
    currency: str
    gross_amount: Decimal
    payment_reference: str | None
    suggested_tax_code: str
    suggested_party_id: int | None
    score: int
    confidence: Literal["sterk", "mulig"]
    reasons: list[str]


class IncomingMailSuggestionResponse(BaseModel):
    """Ranked unhandled Mottatt email or uploaded receipt (status=ny) for a bank line."""

    mail_id: int
    source_kind: Literal["epost", "opplasting"]
    filename: str
    content_type: str
    subject: str
    sender_name: str | None
    sender_email: str
    sender_trust: SenderTrust
    security_warnings: list[str]
    received_at: datetime
    hint_gross_amount: Decimal | None
    hint_date: date | None
    hint_vendor: str | None
    hint_invoice_number: str | None
    hint_kid: str | None
    hint_currency: str | None = None
    hint_foreign_amount: Decimal | None = None
    suggested_type_code: str | None = None
    suggested_tax_code: str | None = None
    suggested_description: str | None = None
    score: int
    confidence: Literal["sterk", "mulig"]
    reasons: list[str]


class InternalTransferSuggestionResponse(BaseModel):
    """Detected internal transfer pair across two of the company's own bank accounts."""

    from_line_id: int
    to_line_id: int
    paired_line_id: int
    from_bank_account_id: int
    from_account: str
    from_account_label: str | None
    from_ledger_account: str
    to_bank_account_id: int
    to_account: str
    to_account_label: str | None
    to_ledger_account: str
    same_ledger_account: bool
    booking_date: date
    paired_booking_date: date
    amount: Decimal
    score: int
    confidence: Literal["sterk", "mulig"]
    reasons: list[str]


class ReconciledTransferResponse(BaseModel):
    """Partner-account metadata on a reconciled ``overforing`` bank line."""

    paired_line_id: int
    other_bank_account_id: int
    other_account: str
    other_account_label: str | None
    other_ledger_account: str
    same_ledger_account: bool


class SmartSuggestionResponse(BaseModel):
    """Built-in deterministic posting proposal for a routine bank fee or bank interest line."""

    kind: SmartKind
    type_code: str
    type_label: str
    tax_code: str
    description: str
    reason: str
    no_receipt_required: bool = True


class RefundHintResponse(BaseModel):
    """Advisory link between an unmatched card purchase and its same-account refund."""

    paired_line_id: int
    paired_booking_date: date
    paired_description: str
    role: RefundRole


class RuleSuggestionResponse(BaseModel):
    """Posting proposal from a matching active company bank rule (bankregel)."""

    rule_id: int
    rule_name: str
    type_code: str
    type_label: str
    tax_code: str | None
    party_id: int | None
    party_name: str | None
    dimension_value_ids: list[int] = []
    description: str


class LinePsd2PaymentResponse(BaseModel):
    """Provenance of a bank line originating from a PSD2 payment initiated in Myntos."""

    instruction_id: int
    kind: str
    status: str
    creditor_name: str
    amount: Decimal
    currency: str
    cost_amount: Decimal | None = None
    cost_currency: str | None = None
    exchange_rate: str | None = None
    supplier_invoice_id: int | None = None
    payroll_run_id: int | None = None
    mva_filing_id: int | None = None
    payment_batch_id: int | None = None
    settled_transaction_pk: int | None = None
    can_book: bool = False


class LineResponse(BaseModel):
    id: int
    company_id: int
    statement_id: int
    bank_account_id: int
    booking_date: date
    value_date: date | None
    amount: Decimal
    direction: CashFlowDirection
    counterparty_name: str | None
    remittance: str | None
    kid: str | None
    bank_reference: str | None
    additional_info: str | None
    voucher_id: int | None
    voucher_no: str | None
    # "bekreftet", "opprettet", or "flere_bilag": whether somebody agreed an
    # existing voucher explains the line, the voucher was posted from it, or
    # several existing vouchers explain it together.
    match_kind: str | None
    matched_at: datetime | None
    # Set when any voucher the line was matched to has been reversed since. The
    # link stays; the page says the line is no longer explained.
    voucher_reversed: bool
    matched_vouchers: list[MatchedVoucherResponse] = []
    suggestions: list[SuggestionResponse]
    invoice: InvoiceHintResponse | None
    supplier_invoice_suggestions: list[SupplierInvoiceSuggestionResponse] = []
    subledger_suggestions: list[SubledgerSuggestionResponse] = []
    incoming_ehf_suggestions: list[IncomingEhfSuggestionResponse] = []
    incoming_mail_suggestions: list[IncomingMailSuggestionResponse] = []
    rule_suggestion: RuleSuggestionResponse | None = None
    internal_transfer_suggestion: InternalTransferSuggestionResponse | None = None
    transfer_pair: ReconciledTransferResponse | None = None
    smart_suggestion: SmartSuggestionResponse | None = None
    refund_hint: RefundHintResponse | None = None
    split_line_count: int | None = None
    psd2_payment: LinePsd2PaymentResponse | None = None
    connected_account_id: int | None = None


class ReconcileInternalTransferRequest(BaseModel):
    """Pair one outgoing line and one incoming line across two own bank accounts."""

    from_line_id: int
    to_line_id: int
    description: str | None = Field(default=None, max_length=255)


class ReconcileInternalTransferResponse(BaseModel):
    """Result of reconciling one internal transfer pair between two own accounts."""

    company_id: int
    from_line: LineResponse
    to_line: LineResponse
    voucher_id: int | None = None
    voucher_no: str | None = None
    same_ledger_account: bool


class BatchInternalTransfersRequest(BaseModel):
    """Atomically reconcile an explicitly confirmed list of internal transfer pairs."""

    pairs: list[ReconcileInternalTransferRequest] = Field(
        min_length=1, max_length=MAX_BATCH_TRANSFERS
    )


class BatchInternalTransfersResponse(BaseModel):
    """Summary of atomically reconciled internal transfer pairs."""

    company_id: int
    reconciled_pairs: int
    vouchers_created: int
    results: list[ReconcileInternalTransferResponse]


class BookSmartLinesRequest(BaseModel):
    """Atomically book confirmed built-in bank fee / interest suggestions."""

    line_ids: list[int] = Field(min_length=1, max_length=MAX_BATCH_SMART_LINES)
    group_same_day: bool = True


class BookSmartLinesResponse(BaseModel):
    """Summary of atomically booked built-in bank fee and interest lines."""

    company_id: int
    vouchers_created: int
    lines_reconciled: int
    lines: list[LineResponse]


class BankRuleResponse(BaseModel):
    id: int
    company_id: int
    name: str
    priority: int
    direction: RuleDirection
    match_text: str | None
    match_counterparty: str | None
    min_amount: Decimal | None
    max_amount: Decimal | None
    type_code: str
    type_label: str | None
    tax_code: str | None
    party_id: int | None
    party_name: str | None
    dimension_value_ids: list[int]
    description_template: str | None
    active: bool
    created_at: datetime


class StarterRulesResultResponse(BaseModel):
    company_id: int
    created: list[BankRuleResponse]
    skipped: int
    rules: list[BankRuleResponse]


class BankRuleLineProposalResponse(BaseModel):
    line_id: int
    company_id: int
    booking_date: date
    amount: Decimal
    direction: CashFlowDirection
    counterparty_name: str | None
    remittance: str | None
    additional_info: str | None
    rule_suggestion: RuleSuggestionResponse


class CreateBankRuleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    priority: int = Field(default=100, ge=0, le=MAX_PRIORITY)
    direction: RuleDirection
    match_text: str | None = Field(default=None, max_length=200)
    match_counterparty: str | None = Field(default=None, max_length=200)
    min_amount: Decimal | None = Field(default=None, ge=0)
    max_amount: Decimal | None = Field(default=None, ge=0)
    type_code: str = Field(min_length=1, max_length=64)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    description_template: str | None = Field(default=None, max_length=255)
    active: bool = True


class UpdateBankRuleRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    priority: int | None = Field(default=None, ge=0, le=MAX_PRIORITY)
    direction: RuleDirection | None = None
    match_text: str | None = Field(default=None, max_length=200)
    match_counterparty: str | None = Field(default=None, max_length=200)
    min_amount: Decimal | None = Field(default=None, ge=0)
    max_amount: Decimal | None = Field(default=None, ge=0)
    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    dimension_value_ids: list[int] | None = Field(default=None, max_length=9)
    description_template: str | None = Field(default=None, max_length=255)
    active: bool | None = None


class ApplyBankRuleRequest(BaseModel):
    rule_id: int | None = None
    description: str | None = Field(default=None, max_length=255)
    tax_code: str | None = Field(default=None, max_length=32)


class BatchApplyRuleItemRequest(BaseModel):
    line_id: int
    rule_id: int
    description: str | None = Field(default=None, max_length=255)


class BatchApplyBankRulesRequest(BaseModel):
    items: list[BatchApplyRuleItemRequest] = Field(min_length=1, max_length=MAX_BATCH_APPLY)


class CreateFromLineRequest(BaseModel):
    """What the person adds to a bank line to make it a voucher.

    No amount, no date and no direction: the bank states those, and a form that
    let them be changed would let the register disagree with the account it is
    being reconciled against, from the very screen meant to stop that.
    """

    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=255)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    account_number: str | None = Field(default=None, max_length=32)
    project_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)

    @model_validator(mode="after")
    def _validate_target(self) -> CreateFromLineRequest:
        if not (
            (self.type_code and self.type_code.strip())
            or (self.account_number and self.account_number.strip())
        ):
            raise ValueError("oppgi enten kategori (type_code) eller kontonummer (account_number)")
        return self


class BookIncomingEhfFromLineRequest(BaseModel):
    """Book an unhandled EHF directly from a bank line and reconcile atomically."""

    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, min_length=1, max_length=255)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    create_supplier: bool = True
    account_number: str | None = Field(default=None, max_length=32)
    project_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    lines: list[CompositeFromLineItemRequest] | None = Field(
        default=None, min_length=2, max_length=MAX_COMPOSITE_PARTS
    )
    vat_amount: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_mode(self) -> BookIncomingEhfFromLineRequest:
        if self.lines is not None:
            if self.vat_amount is not None:
                raise ValueError(
                    "oppgi enten linjer (lines) eller eksplisitt mva-beløp (vat_amount), ikke begge"
                )
            return self
        if not (
            (self.type_code and self.type_code.strip())
            or (self.account_number and self.account_number.strip())
        ):
            raise ValueError(
                "oppgi kategori (type_code), kontonummer (account_number) eller linjer (lines)"
            )
        return self


class BookIncomingMailFromLineRequest(BaseModel):
    """Book an unhandled Mottatt e-mail/uploaded document directly from a bank line."""

    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, min_length=1, max_length=255)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    account_number: str | None = Field(default=None, max_length=32)
    project_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    lines: list[CompositeFromLineItemRequest] | None = Field(
        default=None, min_length=2, max_length=MAX_COMPOSITE_PARTS
    )
    vat_amount: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_mode(self) -> BookIncomingMailFromLineRequest:
        if self.lines is not None:
            if self.vat_amount is not None:
                raise ValueError(
                    "oppgi enten linjer (lines) eller eksplisitt mva-beløp (vat_amount), ikke begge"
                )
            return self
        if not (
            (self.type_code and self.type_code.strip())
            or (self.account_number and self.account_number.strip())
        ):
            raise ValueError(
                "oppgi kategori (type_code), kontonummer (account_number) eller linjer (lines)"
            )
        return self
