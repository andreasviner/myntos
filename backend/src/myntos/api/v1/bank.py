"""Bank import and reconciliation: the account's own record beside the register.

Upload a camt.053 file, see each movement of money it holds next to the voucher
that books it, and for the ones nothing books yet, either confirm the voucher
Myntos suggests, post a new one from the line, or register it as a customer's
payment of an invoice (usually the one whose KID it carries).

Nothing here edits a voucher. Confirming a match writes a link on the bank
line; posting from a line goes through the register's own
:func:`~myntos.domain.ledger.service.record_cash_flow`, and paying an invoice
from one through the invoice's own
:func:`~myntos.domain.faktura.payments.register_payment`. A posted voucher is
history, and the bank agreeing with it is not a reason to touch it.
"""

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field, ValidationError

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_psd2,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.error_messages_en import localize_text
from myntos.domain.bank import csv_import, matching
from myntos.domain.bank import multi_match as bank_multi_match
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.bank.models import BankRule, BankStatement, BankStatementLine
from myntos.domain.bank.multi_match import (
    MAX_ALLOCATIONS,
    CustomerInvoiceAllocation,
    SupplierInvoiceAllocation,
)
from myntos.domain.bank.payment_models import BankConnectedAccount, BankPaymentInstruction
from myntos.domain.bank.rules import MAX_BATCH_APPLY, MAX_PRIORITY, RuleDirection, RuleSuggestion
from myntos.domain.bank.service import MAX_MULTI_VOUCHER_MATCHES
from myntos.domain.bilag.errors import UnsupportedDocumentError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES, CashFlowDirection
from myntos.domain.ledger.dimensions import InvalidDimensionError
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import MAX_COMPOSITE_PARTS, CompositePart
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.service import SenderTrust

router = APIRouter(tags=["bank"])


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
    score: int
    confidence: Literal["sterk", "mulig"]
    reasons: list[str]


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


class MatchedVoucherResponse(BaseModel):
    """One posted voucher linked to a reconciled bank statement line."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    description: str
    amount: Decimal
    direction: CashFlowDirection
    reversed: bool = False


class UnmatchedBankVoucherResponse(BaseModel):
    """Standing posted bank voucher available for multi-voucher bank matching."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    description: str
    amount: Decimal
    direction: CashFlowDirection
    bank_account: str
    party_name: str | None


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
    incoming_ehf_suggestions: list[IncomingEhfSuggestionResponse] = []
    incoming_mail_suggestions: list[IncomingMailSuggestionResponse] = []
    rule_suggestion: RuleSuggestionResponse | None = None
    psd2_payment: LinePsd2PaymentResponse | None = None
    connected_account_id: int | None = None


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


class CustomerAllocationRequest(BaseModel):
    document_id: int
    amount: Decimal = Field(gt=0)


class SupplierAllocationRequest(BaseModel):
    supplier_invoice_id: int
    amount: Decimal = Field(gt=0)


class MultiMatchInvoicesRequest(BaseModel):
    allocations: list[CustomerAllocationRequest] = Field(
        default_factory=list, max_length=MAX_ALLOCATIONS
    )
    supplier_allocations: list[SupplierAllocationRequest] = Field(
        default_factory=list, max_length=MAX_ALLOCATIONS
    )
    description: str | None = Field(default=None, max_length=255)


class CompositeFromLineItemRequest(BaseModel):
    """One trade line in a composite entry booked straight from a bank line."""

    type_code: str = Field(min_length=1, max_length=64)
    direction: CashFlowDirection | None = None
    gross_amount: Decimal = Field(gt=0)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    description: str | None = Field(default=None, max_length=255)


class CreateCompositeFromLineRequest(BaseModel):
    description: str = Field(min_length=1, max_length=255)
    lines: list[CompositeFromLineItemRequest] = Field(min_length=2, max_length=MAX_COMPOSITE_PARTS)
    party_id: int | None = None


class ConfirmMatchRequest(BaseModel):
    voucher_id: int


class MatchMultipleVouchersRequest(BaseModel):
    voucher_ids: list[int] = Field(min_length=1, max_length=MAX_MULTI_VOUCHER_MATCHES)


class CreateFromLineRequest(BaseModel):
    """What the person adds to a bank line to make it a voucher.

    No amount, no date and no direction: the bank states those, and a form that
    let them be changed would let the register disagree with the account it is
    being reconciled against, from the very screen meant to stop that.
    """

    type_code: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=255)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    account_number: str | None = Field(default=None, max_length=32)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)


class BookIncomingEhfFromLineRequest(BaseModel):
    """Book an unhandled EHF directly from a bank line and reconcile atomically."""

    type_code: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, min_length=1, max_length=255)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    create_supplier: bool = True
    account_number: str | None = Field(default=None, max_length=32)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)


class BookIncomingMailFromLineRequest(BaseModel):
    """Book an unhandled Mottatt e-mail/uploaded document directly from a bank line."""

    type_code: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, min_length=1, max_length=255)
    tax_code: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    account_number: str | None = Field(default=None, max_length=32)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)


def _statement_response(statement: BankStatement) -> StatementResponse:
    return StatementResponse(
        id=statement.id,
        company_id=statement.company_id,
        bank_account_id=statement.bank_account_id,
        account=statement.bank_account.account,
        account_label=statement.bank_account.label,
        statement_ref=statement.statement_ref,
        from_date=statement.from_date,
        to_date=statement.to_date,
        opening_balance=statement.opening_balance,
        closing_balance=statement.closing_balance,
        has_verified_balance=statement.has_verified_balance,
        lines_new=statement.lines_new,
        lines_known=statement.lines_known,
        filename=statement.file.filename,
        camt_version=statement.file.camt_version,
        sha256=statement.file.sha256,
        imported_at=statement.imported_at,
    )


def _suggestion_response(suggestion: matching.Suggestion) -> SuggestionResponse:
    candidate = suggestion.candidate
    entry_type = CASH_FLOW_TYPES.get(candidate.type_code) if candidate.type_code else None
    return SuggestionResponse(
        voucher_id=candidate.voucher_id,
        voucher_no=candidate.voucher_no,
        occurred_on=candidate.occurred_on,
        description=candidate.description,
        party_name=candidate.party_name,
        type_label=entry_type.label if entry_type is not None else None,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _supplier_suggestion_response(
    suggestion: matching.SupplierInvoiceSuggestion,
) -> SupplierInvoiceSuggestionResponse:
    c = suggestion.candidate
    return SupplierInvoiceSuggestionResponse(
        supplier_invoice_id=c.supplier_invoice_id,
        invoice_number=c.invoice_number,
        supplier_name=c.supplier_name,
        due_date=c.due_date,
        gross_amount=c.gross_amount,
        outstanding=c.outstanding,
        payment_reference=c.payment_reference,
        payment_state=SupplierPaymentState(c.payment_state),
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _ehf_suggestion_response(
    suggestion: matching.IncomingEhfSuggestion,
) -> IncomingEhfSuggestionResponse:
    c = suggestion.candidate
    doc_type: Literal["faktura", "kreditnota"] = (
        "kreditnota" if c.document_type == "kreditnota" else "faktura"
    )
    return IncomingEhfSuggestionResponse(
        incoming_id=c.incoming_id,
        document_type=doc_type,
        invoice_number=c.invoice_number,
        seller_name=c.seller_name,
        seller_orgnr=c.seller_orgnr,
        issue_date=c.issue_date,
        due_date=c.due_date,
        currency=c.currency,
        gross_amount=c.gross_amount,
        payment_reference=c.payment_reference,
        suggested_tax_code=c.suggested_tax_code,
        suggested_party_id=c.suggested_party_id,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _mail_suggestion_response(
    suggestion: matching.IncomingMailSuggestion,
) -> IncomingMailSuggestionResponse:
    c = suggestion.candidate
    source_kind: Literal["epost", "opplasting"] = (
        "opplasting" if c.source_kind == "opplasting" else "epost"
    )
    return IncomingMailSuggestionResponse(
        mail_id=c.mail_id,
        source_kind=source_kind,
        filename=c.filename,
        content_type=c.content_type,
        subject=c.subject,
        sender_name=c.sender_name,
        sender_email=c.sender_email,
        sender_trust=SenderTrust(c.sender_trust),
        security_warnings=list(c.security_warnings),
        received_at=c.received_at,
        hint_gross_amount=c.hint_gross_amount,
        hint_date=c.hint_date,
        hint_vendor=c.hint_vendor,
        hint_invoice_number=c.hint_invoice_number,
        hint_kid=c.hint_kid,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _rule_suggestion_response(suggestion: RuleSuggestion) -> RuleSuggestionResponse:
    return RuleSuggestionResponse(
        rule_id=suggestion.rule_id,
        rule_name=suggestion.rule_name,
        type_code=suggestion.type_code,
        type_label=suggestion.type_label,
        tax_code=suggestion.tax_code,
        party_id=suggestion.party_id,
        party_name=suggestion.party_name,
        dimension_value_ids=list(suggestion.dimension_value_ids),
        description=suggestion.description,
    )


def _rule_response(rule: BankRule) -> BankRuleResponse:
    entry_type = CASH_FLOW_TYPES.get(rule.type_code)
    party = rule.__dict__.get("party")
    return BankRuleResponse(
        id=rule.id,
        company_id=rule.company_id,
        name=rule.name,
        priority=rule.priority,
        direction=RuleDirection(rule.direction),
        match_text=rule.match_text,
        match_counterparty=rule.match_counterparty,
        min_amount=rule.min_amount,
        max_amount=rule.max_amount,
        type_code=rule.type_code,
        type_label=entry_type.label if entry_type is not None else None,
        tax_code=rule.tax_code,
        party_id=rule.party_id,
        party_name=party.name if party is not None else None,
        dimension_value_ids=[int(v) for v in (rule.dimension_value_ids or [])],
        description_template=rule.description_template,
        active=rule.active,
        created_at=rule.created_at,
    )


def _psd2_payment_response(instr: BankPaymentInstruction) -> LinePsd2PaymentResponse:
    supplier_invoice_id, payroll_run_id, mva_filing_id, _ = (
        bank_service.resolve_psd2_instruction_links(instr)
    )
    return LinePsd2PaymentResponse(
        instruction_id=instr.id,
        kind=instr.kind,
        status=instr.status,
        creditor_name=instr.creditor_name,
        amount=instr.amount,
        currency=instr.currency,
        cost_amount=instr.cost_amount,
        cost_currency=instr.cost_currency,
        exchange_rate=instr.exchange_rate,
        supplier_invoice_id=supplier_invoice_id,
        payroll_run_id=payroll_run_id,
        mva_filing_id=mva_filing_id,
        payment_batch_id=instr.payment_batch_id,
        settled_transaction_pk=instr.settled_transaction_pk,
        can_book=bank_service.psd2_instruction_can_book(instr),
    )


def _line_response(
    line: BankStatementLine,
    *,
    suggestions: list[matching.Suggestion] | None = None,
    reversed_vouchers: set[int] | None = None,
    invoices: dict[str, bank_service.InvoiceHint] | None = None,
    supplier_suggestions: list[matching.SupplierInvoiceSuggestion] | None = None,
    ehf_suggestions: list[matching.IncomingEhfSuggestion] | None = None,
    mail_suggestions: list[matching.IncomingMailSuggestion] | None = None,
    rule_suggestion: RuleSuggestion | None = None,
    psd2_instructions: dict[str, BankPaymentInstruction] | None = None,
    connected_accounts: dict[int, BankConnectedAccount] | None = None,
) -> LineResponse:
    hint = (invoices or {}).get(line.kid) if line.kid else None
    rev_set = reversed_vouchers or set()
    matched_vouchers: list[MatchedVoucherResponse] = []
    if line.transaction is not None:
        matched_vouchers.append(
            MatchedVoucherResponse(
                voucher_id=line.transaction.id,
                voucher_no=line.transaction.transaction_id,
                occurred_on=line.transaction.transaction_date,
                description=line.transaction.description,
                amount=line.amount,
                direction=line.direction,
                reversed=line.transaction.id in rev_set,
            )
        )
    elif line.voucher_matches:
        for link in line.voucher_matches:
            tx = link.transaction
            movement = bank_service.bank_movement(tx)
            tx_amount = abs(movement) if movement is not None else ZERO
            matched_vouchers.append(
                MatchedVoucherResponse(
                    voucher_id=tx.id,
                    voucher_no=tx.transaction_id,
                    occurred_on=tx.transaction_date,
                    description=tx.description,
                    amount=tx_amount,
                    direction=line.direction,
                    reversed=tx.id in rev_set,
                )
            )
    any_reversed = (line.transaction_pk is not None and line.transaction_pk in rev_set) or any(
        link.transaction_pk in rev_set for link in line.voucher_matches
    )
    e2e = bank_service.normalize_end_to_end_id(line.end_to_end_id)
    psd2_instr = (
        psd2_instructions.get(e2e) if (psd2_instructions is not None and e2e is not None) else None
    )
    conn_acct = (
        connected_accounts.get(line.bank_account_id)
        if (connected_accounts is not None and (line.bank_reference or "").strip())
        else None
    )
    return LineResponse(
        id=line.id,
        company_id=line.company_id,
        statement_id=line.statement_id,
        bank_account_id=line.bank_account_id,
        booking_date=line.booking_date,
        value_date=line.value_date,
        amount=line.amount,
        direction=line.direction,
        counterparty_name=line.counterparty_name,
        remittance=line.remittance,
        kid=line.kid,
        bank_reference=line.bank_reference,
        additional_info=line.additional_info,
        voucher_id=line.transaction_pk,
        voucher_no=line.transaction.transaction_id if line.transaction is not None else None,
        match_kind=line.match_kind,
        matched_at=line.matched_at,
        voucher_reversed=any_reversed,
        matched_vouchers=matched_vouchers,
        suggestions=[_suggestion_response(s) for s in suggestions or []],
        invoice=(
            InvoiceHintResponse(
                document_id=hint.document_id,
                document_number=hint.document_number,
                buyer_name=hint.buyer_name,
                outstanding=hint.outstanding,
                payment_state=hint.state,
            )
            if hint is not None
            else None
        ),
        supplier_invoice_suggestions=[
            _supplier_suggestion_response(s) for s in supplier_suggestions or []
        ],
        incoming_ehf_suggestions=[_ehf_suggestion_response(s) for s in ehf_suggestions or []],
        incoming_mail_suggestions=[_mail_suggestion_response(s) for s in mail_suggestions or []],
        rule_suggestion=(
            _rule_suggestion_response(rule_suggestion) if rule_suggestion is not None else None
        ),
        psd2_payment=_psd2_payment_response(psd2_instr) if psd2_instr is not None else None,
        connected_account_id=conn_acct.id if conn_acct is not None else None,
    )


@router.post(
    "/companies/{company_id}/bank/kontoutskrifter",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("importere en kontoutskrift"),
)
async def import_statement(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
) -> ImportResponse:
    """Import a camt.053 file.

    Idempotent. The same file twice is answered with the first import; a file
    whose period overlaps one already imported adds only the lines that are new.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    content = await file.read()
    result = await bank_service.import_statement_file(
        db,
        storage,
        company=context.company,
        content=content,
        filename=filename or file.filename,
        uploaded_by_user_id=user.id,
    )
    return ImportResponse(
        statements=[_statement_response(s) for s in result.statements],
        already_imported=result.already_imported,
        skipped_unbooked=result.skipped_unbooked,
    )


def _parse_csv_mapping_json(raw: str | None) -> csv_import.CsvColumnMapping | None:
    """Decode optional ``mapping_json`` form field into a validated column mapping."""
    if raw is None or not raw.strip():
        return None
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError as error:
        raise InvalidBankStatementError("ugyldig JSON i kolonneoppsettet (mapping_json)") from error
    if not isinstance(loaded, dict):
        raise InvalidBankStatementError("kolonneoppsettet (mapping_json) må være et JSON-objekt")
    try:
        parsed = CsvColumnMappingPayload.model_validate(loaded)
    except ValidationError as error:
        raise InvalidBankStatementError(
            "ugyldige felt i kolonneoppsettet (mapping_json)"
        ) from error
    return csv_import.CsvColumnMapping(
        date_column=parsed.date_column,
        value_date_column=parsed.value_date_column,
        amount_column=parsed.amount_column,
        in_column=parsed.in_column,
        out_column=parsed.out_column,
        description_column=parsed.description_column,
        counterparty_column=parsed.counterparty_column,
        kid_column=parsed.kid_column,
        reference_column=parsed.reference_column,
        balance_column=parsed.balance_column,
        currency_column=parsed.currency_column,
        type_column=parsed.type_column,
        status_column=parsed.status_column,
        delimiter=parsed.delimiter,
        invert_amount_sign=parsed.invert_amount_sign,
        skip_rows=parsed.skip_rows,
    )


def _mapping_response(mapping: csv_import.CsvColumnMapping) -> CsvColumnMappingPayload:
    return CsvColumnMappingPayload(
        date_column=mapping.date_column,
        value_date_column=mapping.value_date_column,
        amount_column=mapping.amount_column,
        in_column=mapping.in_column,
        out_column=mapping.out_column,
        description_column=mapping.description_column,
        counterparty_column=mapping.counterparty_column,
        kid_column=mapping.kid_column,
        reference_column=mapping.reference_column,
        balance_column=mapping.balance_column,
        currency_column=mapping.currency_column,
        type_column=mapping.type_column,
        status_column=mapping.status_column,
        delimiter=mapping.delimiter,
        invert_amount_sign=mapping.invert_amount_sign,
        skip_rows=mapping.skip_rows,
    )


@router.post(
    "/companies/{company_id}/bank/kontoutskrifter/forhandsvis-csv",
    openapi_extra=KEY_PREVIEW,
)
async def preview_csv_statement(
    context: CurrentCompany,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
    bank_account_id: Annotated[int | None, Form()] = None,
    mapping_json: Annotated[str | None, Form()] = None,
    skip_existing_matches: Annotated[bool, Form()] = True,
    exchange_rate: Annotated[Decimal | None, Form()] = None,
) -> CsvPreviewResponse:
    """Preview a bank CSV export (kontoutskrift i CSV-format) before importing it.

    Stores nothing and writes nothing to the database or archive. Auto-detects
    Norwegian and international bank CSV dialects (DNB, SpareBank 1, Nordea,
    Sbanken, Handelsbanken, Folio, Danske Bank, Bulder, Revolut, Wise, and
    generic CSV), checks for duplicate or overlapping lines already imported
    (including from ``camt.053`` or PSD2 sync), and verifies running balances
    when a ``Saldo`` column is present.

    Pass optional ``bank_account_id`` (a registered account on this company),
    ``mapping_json`` (JSON object overriding detected columns, delimiter, sign
    inversion, or header row offset), ``skip_existing_matches`` (default
    ``true`` to skip lines matching an existing line's date, direction, and
    amount across different import sources), or ``exchange_rate`` for foreign
    currencies.

    Refusals: 422 ``invalid_bank_statement`` (unreadable CSV, binary/PDF/Excel/XML
    file, invalid date or amount, missing required columns); 422
    ``unsupported_statement_currency``; 422 ``unknown_statement_account``; 409
    ``bank_statement_conflict``; 413 ``document_too_large``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    content = await file.read()
    mapping = _parse_csv_mapping_json(mapping_json)
    preview = await bank_service.preview_statement_csv(
        db,
        company=context.company,
        content=content,
        filename=filename or file.filename,
        bank_account_id=bank_account_id,
        mapping=mapping,
        skip_existing_matches=skip_existing_matches,
        exchange_rate=exchange_rate,
    )
    return CsvPreviewResponse(
        company_id=context.company.id,
        filename=preview.filename,
        detected_bank=preview.detected_bank,
        delimiter=preview.delimiter,
        encoding=preview.encoding,
        headers=list(preview.headers),
        mapping=_mapping_response(preview.mapping),
        detected_account_number=preview.detected_account_number,
        suggested_bank_account_id=preview.suggested_bank_account_id,
        from_date=preview.from_date,
        to_date=preview.to_date,
        currency=preview.currency,
        total_rows=preview.total_rows,
        new_rows=preview.new_rows,
        known_rows=preview.known_rows,
        overlap_skipped_rows=preview.overlap_skipped_rows,
        existing_in_period_rows=preview.existing_in_period_rows,
        skipped_unbooked=preview.skipped_unbooked,
        opening_balance=preview.opening_balance,
        closing_balance=preview.closing_balance,
        has_verified_balance=preview.has_verified_balance,
        already_imported=preview.already_imported,
        warnings=[localize_text(w) for w in preview.warnings],
        sample_lines=[
            CsvPreviewLineResponse(
                booking_date=line.booking_date,
                value_date=line.value_date,
                direction=line.direction,
                amount=line.amount,
                currency=line.currency,
                counterparty_name=line.counterparty_name,
                remittance=line.remittance,
                kid=line.kid,
                bank_reference=line.bank_reference,
                additional_info=line.additional_info,
                status=line.status,
            )
            for line in preview.sample_lines
        ],
    )


@router.post(
    "/companies/{company_id}/bank/kontoutskrifter/csv",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("importere en kontoutskrift fra CSV"),
)
async def import_csv_statement(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    bank_account_id: Annotated[int, Form()],
    filename: Annotated[str | None, Form()] = None,
    mapping_json: Annotated[str | None, Form()] = None,
    skip_existing_matches: Annotated[bool, Form()] = True,
    exchange_rate: Annotated[Decimal | None, Form()] = None,
) -> ImportResponse:
    """Import a bank CSV export (kontoutskrift i CSV-format) for one registered bank account.

    Always preview first with ``POST …/bank/kontoutskrifter/forhandsvis-csv`` and
    confirm the target ``bank_account_id`` with the user: CSV files rarely carry
    an account number, and archiving a statement is permanent under
    bokføringsloven (no delete path). Idempotent on file SHA-256 and
    deduplicated against existing bank lines (including cross-source overlap
    matching when ``skip_existing_matches`` is ``true``).

    When the CSV contains a verified running ``Saldo`` column,
    ``has_verified_balance`` is ``true`` and ``opening_balance`` /
    ``closing_balance`` participate in ``/avstemming/``. Without a verified
    balance column, ``has_verified_balance`` is ``false`` so ``/avstemming/``
    never compares ledger ``1920`` against a placeholder zero balance.

    Refusals: 422 ``invalid_bank_statement``; 422 ``unknown_statement_account``
    (``bank_account_id`` not registered on this company); 422
    ``unsupported_statement_currency``; 409 ``bank_statement_conflict``; 413
    ``document_too_large``. Needs ``ledger:write`` and ``post`` key scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    content = await file.read()
    mapping = _parse_csv_mapping_json(mapping_json)
    result = await bank_service.import_statement_csv(
        db,
        storage,
        company=context.company,
        content=content,
        filename=filename or file.filename,
        bank_account_id=bank_account_id,
        uploaded_by_user_id=user.id,
        mapping=mapping,
        skip_existing_matches=skip_existing_matches,
        exchange_rate=exchange_rate,
    )
    return ImportResponse(
        statements=[_statement_response(s) for s in result.statements],
        already_imported=result.already_imported,
        skipped_unbooked=result.skipped_unbooked,
    )


@router.get("/companies/{company_id}/bank/kontoutskrifter", openapi_extra=KEY_READ)
async def list_statements(
    context: CurrentCompany,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[StatementResponse]:
    """The bank statements (kontoutskrifter) imported into these books, latest period first.

    A bank statement is the bank's own record of what moved on one account over
    a period. Each camt.053 file imported with ``POST …/bank/kontoutskrifter``
    holds one or more of them, and each is listed here: which of the company's
    registered accounts it covers (``account``, eleven digits; ``account_label``,
    the company's own name for it), the period (``from_date`` to ``to_date``),
    the opening and closing balance the bank stated (decimal strings, kroner),
    and how many of its movements were new (``lines_new``) against how many
    were already held from an earlier statement that overlapped it
    (``lines_known``). ``filename``, ``camt_version`` and ``sha256`` describe
    the archived file, which ``…/kontoutskrifter/{statement_id}/fil`` returns
    byte for byte.

    Use it to say which periods the reconciliation (bankavstemming) covers and
    to spot a gap between two statements. The movements themselves, and
    whether each is explained by a voucher, are ``GET …/bank/linjer``.

    ``limit`` (1 to 500, default 100) and ``offset`` (default 0) paginate the
    list. Needs ``ledger:read``, which every role has. Nothing here can be
    deleted: a statement is primary documentation under bokføringsloven, kept
    like a receipt.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    statements = await bank_service.list_statements(
        db, company=context.company, limit=limit, offset=offset
    )
    return [_statement_response(s) for s in statements]


@router.get(
    "/companies/{company_id}/bank/kontoutskrifter/{statement_id}/fil", openapi_extra=KEY_READ
)
async def download_statement(
    statement_id: int,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """The file as it was uploaded, byte for byte.

    ``attachment`` rather than ``inline`` for the reason the bilag download
    gives: the bytes came from a user's computer, and the site's own origin is
    no place to render them.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    statement = await bank_service.get_statement(
        db, company=context.company, statement_pk=statement_id
    )
    if statement.file.camt_version == "ztl-v2" and not can_see_psd2(request, context):
        from myntos.domain.identity.errors import PermissionDeniedError

        raise PermissionDeniedError("Nøkkelen har ikke tilgang til kontoutskrifter fra PSD2.")
    content = await storage.load(statement.file.storage_key)
    return file_response(
        content,
        media_type=statement.file.content_type,
        filename=statement.file.filename,
        disposition="attachment",
        fallback=(
            "kontoutskrift.csv"
            if statement.file.camt_version == bank_service.CSV_CAMT_VERSION
            else "kontoutskrift.xml"
        ),
    )


@router.get("/companies/{company_id}/bank/linjer", openapi_extra=KEY_READ)
async def list_lines(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[
        Literal["alle", "uavstemt", "avstemt"], Query(alias="status")
    ] = "alle",
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    bank_account_id: Annotated[int | None, Query()] = None,
    sok: Annotated[str | None, Query(max_length=200)] = None,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[LineResponse]:
    """List imported bank statement lines (banklinjer), newest first, with matching suggestions.

    Filter with ``status`` (``alle``, ``uavstemt`` for unmatched lines, or
    ``avstemt`` for reconciled lines), optional booking date range
    ``fra``..``til`` (inclusive, ``YYYY-MM-DD``), ``bank_account_id``, and
    case-insensitive substring ``sok`` (counterparty, remittance, KID,
    end-to-end ID, bank reference, or additional info). Paginate via ``limit``
    (1-500, default 200) and ``offset``. Each unmatched line includes
    deterministic matching suggestions against posted vouchers, open sales
    invoices (by KID/amount), open supplier invoices, unhandled incoming EHF
    invoices (``incoming_ehf_suggestions``), unhandled Mottatt receipts/e-mails
    (``incoming_mail_suggestions``), and configured bank rules
    (``bankregler``). Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    matched = {"alle": None, "uavstemt": False, "avstemt": True}[status_filter]
    lines = await bank_service.list_lines(
        db,
        company=context.company,
        matched=matched,
        bank_account_id=bank_account_id,
        fra=fra,
        til=til,
        sok=sok,
        limit=limit,
        offset=offset,
    )
    show_psd2 = can_see_psd2(request, context)
    psd2_instructions = (
        await bank_service.psd2_instructions_for_lines(db, company=context.company, lines=lines)
        if show_psd2
        else None
    )
    connected_accounts = (
        await bank_service.connected_accounts_by_bank_account(
            db, company=context.company, active_only=True
        )
        if show_psd2
        else None
    )
    suggestions = await bank_service.suggest(
        db, company=context.company, lines=lines, psd2_instructions=psd2_instructions
    )
    matched_pks = [line.transaction_pk for line in lines if line.transaction_pk is not None]
    matched_pks.extend(link.transaction_pk for line in lines for link in line.voucher_matches)
    reversed_ = await bank_service.reversed_vouchers(db, matched_pks)
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid for line in lines if line.kid]
    )
    supplier_suggestions = await bank_service.suggest_supplier_invoices(
        db, company=context.company, lines=lines, psd2_instructions=psd2_instructions
    )
    ehf_suggestions = await bank_service.suggest_incoming_ehf(
        db, company=context.company, lines=lines
    )
    mail_suggestions = await bank_service.suggest_incoming_mails(
        db, company=context.company, lines=lines
    )
    rule_suggestions = await bank_rules.suggest_rules(
        db,
        company=context.company,
        lines=lines,
        voucher_suggestions=suggestions,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
        ehf_suggestions=ehf_suggestions,
        mail_suggestions=mail_suggestions,
    )
    return [
        _line_response(
            line,
            suggestions=suggestions.get(line.id),
            reversed_vouchers=reversed_,
            invoices=invoices,
            supplier_suggestions=supplier_suggestions.get(line.id),
            ehf_suggestions=ehf_suggestions.get(line.id),
            mail_suggestions=mail_suggestions.get(line.id),
            rule_suggestion=rule_suggestions.get(line.id),
            psd2_instructions=psd2_instructions,
            connected_accounts=connected_accounts,
        )
        for line in lines
    ]


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/avstemming",
    openapi_extra=key_write("koble en banklinje til et bilag"),
)
async def confirm_match(
    line_id: int,
    payload: ConfirmMatchRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Reconcile a bank statement line 1:1 against an existing posted voucher (avstemming).

    Links ``line_id`` to ``voucher_id`` without modifying the voucher. Refusals:
    404 ``bank_line_not_found`` or ``voucher_not_found``; 409
    ``bank_line_already_matched``, ``voucher_already_matched``, ``period_locked``,
    or ``closed_financial_year``; 422 ``bank_match_mismatch`` if amount or
    direction does not match. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line = await bank_service.confirm_match(
        db,
        company=context.company,
        line_pk=line_id,
        voucher_pk=payload.voucher_id,
        user_id=user.id,
    )
    return _line_response(line)


@router.get("/companies/{company_id}/bank/uavstemte-bilag", openapi_extra=KEY_READ)
async def list_unmatched_bank_vouchers(
    context: CurrentCompany,
    db: DbSession,
    retning: CashFlowDirection | None = None,
    fra_dato: date | None = None,
    til_dato: date | None = None,
    limit: int = Query(default=200, ge=1, le=500),
) -> list[UnmatchedBankVoucherResponse]:
    """List standing posted bank vouchers not yet reconciled to any bank line.

    Returns posted, non-reversed vouchers in this company that move money on
    ``1920`` or any bank-marked account (``is_bank_account``) and are not
    linked to any bank statement line (neither 1:1 nor via multi-voucher
    reconciliation). Filter by ``retning`` (``inn`` or ``ut``), ``fra_dato``,
    and ``til_dato`` to pick vouchers to match with
    ``POST .../bank/linjer/{line_id}/flere-bilag``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await bank_service.list_unmatched_bank_vouchers(
        db,
        company=context.company,
        direction=retning,
        from_date=fra_dato,
        to_date=til_dato,
        limit=limit,
    )
    return [
        UnmatchedBankVoucherResponse(
            voucher_id=item.voucher_id,
            voucher_no=item.voucher_no,
            occurred_on=item.occurred_on,
            description=item.description,
            amount=item.amount,
            direction=item.direction,
            bank_account=item.bank_account,
            party_name=item.party_name,
        )
        for item in items
    ]


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/flere-bilag",
    openapi_extra=key_write("koble banklinje til flere bilag"),
)
async def match_multiple_vouchers(
    line_id: int,
    payload: MatchMultipleVouchersRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Reconcile one bank statement line against two or more pre-existing vouchers.

    Links the bank statement line to all selected vouchers in
    ``bank_line_voucher_match`` without modifying any posted voucher, setting
    ``match_kind="flere_bilag"``. Use ``DELETE .../bank/linjer/{line_id}/avstemming``
    to undo the link and return the line and vouchers to unmatched status.

    Validates that every voucher belongs to this company (404
    ``voucher_not_found``), that at least two distinct standing posted vouchers
    are selected, that the line is not already reconciled (409
    ``bank_line_already_matched``), that none of the vouchers are already
    matched to another bank line (409 ``voucher_already_matched``), that the
    booking period and financial year are open (409 ``period_locked``,
    ``closed_financial_year``), that every voucher has a bank-account movement
    (``1920`` or bank-marked account) in the same direction as the bank line,
    and that the exact decimal sum of those bank movements equals the bank
    line's amount to the øre (422 ``bank_match_mismatch``). Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line = await bank_service.match_multiple_vouchers(
        db,
        company=context.company,
        line_pk=line_id,
        voucher_pks=payload.voucher_ids,
        user_id=user.id,
    )
    return _line_response(line)


@router.delete(
    "/companies/{company_id}/bank/linjer/{line_id}/avstemming",
    openapi_extra=key_write("fjerne koblingen mellom en banklinje og et bilag"),
)
async def remove_match(
    line_id: int, request: Request, context: CurrentCompany, db: DbSession
) -> LineResponse:
    """Remove the reconciliation link from a bank statement line, returning it to unmatched status.

    The linked voucher(s) remain untouched in the ledger (undoable). Returns the
    refreshed line together with fresh matching suggestions. Refusals: 404
    ``bank_line_not_found``; 409 ``period_locked`` or ``closed_financial_year``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line = await bank_service.remove_match(db, company=context.company, line_pk=line_id)
    show_psd2 = can_see_psd2(request, context)
    psd2_instructions = (
        await bank_service.psd2_instructions_for_lines(db, company=context.company, lines=[line])
        if show_psd2
        else None
    )
    connected_accounts = (
        await bank_service.connected_accounts_by_bank_account(
            db, company=context.company, active_only=True
        )
        if show_psd2
        else None
    )
    suggestions = await bank_service.suggest(
        db, company=context.company, lines=[line], psd2_instructions=psd2_instructions
    )
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid] if line.kid else []
    )
    supplier_suggestions = await bank_service.suggest_supplier_invoices(
        db, company=context.company, lines=[line], psd2_instructions=psd2_instructions
    )
    ehf_suggestions = await bank_service.suggest_incoming_ehf(
        db, company=context.company, lines=[line]
    )
    mail_suggestions = await bank_service.suggest_incoming_mails(
        db, company=context.company, lines=[line]
    )
    rule_suggestions = await bank_rules.suggest_rules(
        db,
        company=context.company,
        lines=[line],
        voucher_suggestions=suggestions,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
        ehf_suggestions=ehf_suggestions,
        mail_suggestions=mail_suggestions,
    )
    return _line_response(
        line,
        suggestions=suggestions.get(line.id),
        invoices=invoices,
        supplier_suggestions=supplier_suggestions.get(line.id),
        ehf_suggestions=ehf_suggestions.get(line.id),
        mail_suggestions=mail_suggestions.get(line.id),
        rule_suggestion=rule_suggestions.get(line.id),
        psd2_instructions=psd2_instructions,
        connected_accounts=connected_accounts,
    )


def _parse_dimension_ids_form(raw: str | None) -> list[int]:
    if raw is None or not raw.strip():
        return []
    stripped = raw.strip()
    if stripped.startswith("["):
        try:
            loaded = json.loads(stripped)
        except json.JSONDecodeError as error:
            raise InvalidDimensionError("ugyldig JSON i dimension_value_ids") from error
        if not isinstance(loaded, list):
            raise InvalidDimensionError("dimension_value_ids må være en liste med heltall")
        parsed: list[int] = []
        for item in loaded:
            if isinstance(item, bool) or not isinstance(item, int):
                raise InvalidDimensionError("dimension_value_ids må inneholde heltall")
            parsed.append(item)
        if len(parsed) > 9:
            raise InvalidDimensionError("du kan velge høyst ni dimensjonsverdier")
        return parsed
    parts = [part.strip() for part in stripped.split(",") if part.strip()]
    if len(parts) > 9:
        raise InvalidDimensionError("du kan velge høyst ni dimensjonsverdier")
    out: list[int] = []
    for part in parts:
        if not part.isdigit():
            raise InvalidDimensionError("dimension_value_ids må inneholde heltall")
        out.append(int(part))
    return out


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/bilag",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre et bilag for en banklinje"),
)
async def create_from_line(
    line_id: int,
    payload: CreateFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Post a new payment voucher (bilag) directly from an unmatched bank line and reconcile them.

    Books the exact bank line date, direction, and amount using the chosen
    cashflow ``type_code`` (from ``GET …/cashflow/types``), optional ``tax_code``,
    ``party_id``, ``account_number``, and ``dimension_value_ids``, and marks the
    bank line matched. Irreversible (``post`` scope). Refusals: 404
    ``bank_line_not_found``; 409 ``bank_line_already_matched``,
    ``period_locked``, or ``closed_financial_year``; 422
    ``unknown_cash_flow_type``, ``unknown_tax_code``, or ``bank_match_mismatch``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _ = await bank_service.create_entry_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        type_code=payload.type_code,
        description=payload.description,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        account_number=payload.account_number,
        dimension_value_ids=payload.dimension_value_ids,
        # From the session, never the payload, for the reason record_entry gives.
        created_by_user_id=user.id,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/bilag-med-vedlegg",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre et bilag med vedlegg for en banklinje"),
)
async def create_from_line_with_attachments(
    line_id: int,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    storage: Storage,
    type_code: Annotated[str, Form(min_length=1, max_length=64)],
    description: Annotated[str, Form(min_length=1, max_length=255)],
    files: Annotated[list[UploadFile], File()],
    tax_code: Annotated[str | None, Form(max_length=32)] = None,
    party_id: Annotated[int | None, Form()] = None,
    account_number: Annotated[str | None, Form(max_length=32)] = None,
    dimension_value_ids: Annotated[str | None, Form()] = None,
) -> LineResponse:
    """Post a new voucher from a bank line, archive 1-10 receipt files, and reconcile atomically.

    Accepts ``multipart/form-data`` so a user or agent can attach receipts or
    PDFs (PDF, PNG, JPEG, WebP, GIF, HEIC; max 25 MB each, up to 10 files) and
    post + reconcile the bank line in one single transaction. Every file is
    validated by magic bytes before anything is posted, so an invalid file never
    leaves an undocumented voucher behind.

    Uses the bank line's exact ``booking_date``, ``amount``, and ``direction``.
    Pass ``dimension_value_ids`` as a JSON array (``"[1, 2]"``) or
    comma-separated integers when tagging departments or projects. Irreversible
    (``post`` scope; may answer 202 ``approval_pending``).

    Refusals: 404 ``bank_line_not_found``, ``party_not_found``,
    ``dimension_not_found``; 409 ``bank_line_already_matched``,
    ``period_locked``, ``closed_financial_year``, ``inactive_account``; 413
    ``document_too_large``; 415 ``unsupported_document``; 422
    ``bank_match_mismatch``, ``unknown_cash_flow_type``, ``unknown_tax_code``,
    ``tax_code_not_allowed``, ``invalid_dimension``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if len(files) > mottak_service.MAX_DIRECT_UPLOAD_FILES:
        raise UnsupportedDocumentError(
            f"du kan legge ved høyst {mottak_service.MAX_DIRECT_UPLOAD_FILES} filer samtidig"
        )
    dim_ids = _parse_dimension_ids_form(dimension_value_ids)
    uploads: list[tuple[str | None, bytes]] = []
    for upload in files:
        raw = await upload.read(MAX_ATTACHMENT_BYTES + 1)
        uploads.append((upload.filename, raw))
    cleaned_tax = (tax_code or "").strip() or None
    cleaned_account = (account_number or "").strip() or None
    line, _ = await bank_service.create_entry_from_line_with_attachments(
        db,
        storage,
        company=context.company,
        line_pk=line_id,
        type_code=type_code,
        description=description.strip(),
        tax_code=cleaned_tax,
        party_pk=party_id,
        files=uploads,
        account_number=cleaned_account,
        dimension_value_ids=dim_ids,
        created_by_user_id=user.id,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/ehf/{incoming_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre mottatt EHF fra en banklinje"),
)
async def book_incoming_ehf_from_line(
    line_id: int,
    incoming_id: int,
    payload: BookIncomingEhfFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    storage: Storage,
) -> LineResponse:
    """Book an unhandled incoming EHF directly from a bank line, archive its PDF, and reconcile.

    Locks both the bank line and the ``PeppolIncomingDocument`` (``status=ny``)
    ``FOR UPDATE`` inside this company, posts one immutable cash-flow voucher
    dated on ``line.booking_date`` for the exact bank ``amount`` and
    ``direction`` (respecting ``faktura`` -> ``ut`` and ``kreditnota`` ->
    ``inn``), matches or creates the supplier party when ``create_supplier`` is
    true, archives the EHF PDF (and any embedded attachments) in the append-only
    bilag archive, marks the EHF ``bokfort``, and links the bank line as
    ``opprettet`` in one atomic transaction.

    Irreversible (``post`` scope; may answer 202 ``approval_pending``, showing
    both the bank line and the EHF in ``target``). Refusals: 404
    ``bank_line_not_found`` or ``incoming_invoice_not_found``; 409
    ``bank_line_already_matched``, ``incoming_invoice_already_booked``,
    ``incoming_invoice_dismissed``, ``period_locked``, or
    ``closed_financial_year``; 422 ``bank_match_mismatch``,
    ``unknown_cash_flow_type``, ``unknown_tax_code``, or
    ``tax_code_not_allowed``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _, _ = await bank_service.book_incoming_ehf_from_line(
        db,
        storage,
        company=context.company,
        line_pk=line_id,
        incoming_id=incoming_id,
        type_code=payload.type_code,
        description=payload.description,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        create_supplier=payload.create_supplier,
        account_number=payload.account_number,
        dimension_value_ids=payload.dimension_value_ids,
        created_by_user_id=user.id,
        created_via_agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/mottak/{mail_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre mottatt bilag fra en banklinje"),
)
async def book_incoming_mail_from_line(
    line_id: int,
    mail_id: int,
    payload: BookIncomingMailFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    storage: Storage,
) -> LineResponse:
    """Book an unhandled Mottatt e-mail or uploaded document from a bank line and reconcile.

    Locks both the bank line and the ``IncomingMailDocument`` (``status=ny``)
    ``FOR UPDATE`` inside this company, posts one immutable cash-flow voucher
    dated on ``line.booking_date`` for the exact bank ``amount`` and
    ``direction``, copies the original PDF/image into the append-only bilag
    archive on that voucher, marks the Mottatt row ``bokfort``, and links the
    bank line as ``opprettet`` in one atomic transaction.

    Irreversible (``post`` scope; may answer 202 ``approval_pending``, showing
    both the bank line and the Mottatt item in ``target``). Refusals: 404
    ``bank_line_not_found`` or ``mail_document_not_found``; 409
    ``bank_line_already_matched``, ``mail_document_already_booked``,
    ``mail_document_dismissed``, ``period_locked``, or
    ``closed_financial_year``; 422 ``bank_match_mismatch``,
    ``unknown_cash_flow_type``, ``unknown_tax_code``, or
    ``tax_code_not_allowed``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _, _ = await bank_service.book_incoming_mail_from_line(
        db,
        storage,
        company=context.company,
        line_pk=line_id,
        mail_id=mail_id,
        type_code=payload.type_code,
        description=payload.description,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        account_number=payload.account_number,
        dimension_value_ids=payload.dimension_value_ids,
        created_by_user_id=user.id,
        created_via_agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/faktura/{document_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre en banklinje som innbetaling på en faktura"),
)
async def settle_invoice_from_line(
    line_id: int,
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Register an incoming bank line as the customer's payment of an invoice.

    The same posting as ``POST
    /api/v1/companies/{company_id}/faktura/{document_id}/innbetalinger``
    (bank 1920 debited, kundefordringer 1500 credited with the invoice's
    customer, the 1500 line naming the invoice), with the date and the amount
    taken from the bank line rather than typed, and the line then linked to the
    voucher as ``opprettet``. No body.

    When an incoming line carries the KID of an issued invoice, ``GET
    …/bank/linjer`` says which in ``invoice``, with what is still
    ``outstanding``; that is the usual pair to send here. A customer who left
    the KID out still paid, so any incoming line may pay any open invoice of
    this company. Both ids are in the path so a person approving a key's
    request sees the bank line and the invoice described from the books.

    Refuses a line already reconciled (409 ``bank_line_already_matched``), an
    outgoing line (422 ``bank_match_mismatch``), an invoice that is a draft, a
    kreditnota or credited (409 ``not_payable``), a line for more than is still
    owed (422 ``payment_exceeds_outstanding``: book the excess some other way,
    or pay the invoices it covers by hand), a closed financial year (409
    ``closed_financial_year``), and ids that are not this company's (404
    ``bank_line_not_found``, ``invoice_not_found``). Needs the role Medlem or
    above.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _, _ = await bank_service.settle_invoice_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        document_pk=document_id,
        # From the session, never the payload, for the reason record_entry gives.
        created_by_user_id=user.id,
    )
    # The hint as the list would show it now, so the page that pressed the
    # button sees the invoice paid without fetching the list again.
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid] if line.kid else []
    )
    return _line_response(line, invoices=invoices)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/leverandorfaktura/{supplier_invoice_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre en banklinje som betaling av en leverandørfaktura"),
)
async def settle_supplier_invoice_from_line(
    line_id: int,
    supplier_invoice_id: int,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Register an outgoing bank line as payment of an open supplier invoice.

    Posts the same double entry as
    ``POST /api/v1/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}/betalinger``
    (debit 2400 with supplier party and ``settles_supplier_invoice_pk``, credit
    1920 Bank; reversed for an incoming refund of a supplier credit note),
    using the bank line's booking date and amount, and links the line to the
    posted payment voucher as ``opprettet``. No body.

    Unmatched outgoing lines in ``GET …/bank/linjer`` include ranked matches in
    ``supplier_invoice_suggestions`` (by KID, amount, invoice number and
    supplier name). Any open supplier invoice of this company may be settled
    from an outgoing line even when KID is missing.

    Refuses a line already reconciled (409 ``bank_line_already_matched``),
    wrong direction (422 ``bank_match_mismatch``), a reversed or already paid
    supplier invoice (409 ``supplier_invoice_not_payable``), overpayment (422
    ``payment_exceeds_outstanding``), a closed financial year (409
    ``closed_financial_year``), and ids outside this company (404
    ``bank_line_not_found``, ``supplier_invoice_not_found``). Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _, _ = await bank_service.settle_supplier_invoice_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        supplier_invoice_pk=supplier_invoice_id,
        created_by_user_id=user.id,
    )
    show_psd2 = can_see_psd2(request, context)
    psd2_instructions = (
        await bank_service.psd2_instructions_for_lines(db, company=context.company, lines=[line])
        if show_psd2
        else None
    )
    connected_accounts = (
        await bank_service.connected_accounts_by_bank_account(
            db, company=context.company, active_only=True
        )
        if show_psd2
        else None
    )
    return _line_response(
        line,
        psd2_instructions=psd2_instructions,
        connected_accounts=connected_accounts,
    )


# --- Bank rules (bankregler) ---------------------------------------------------------


@router.get("/companies/{company_id}/bank/regler", openapi_extra=KEY_READ)
async def list_rules(
    context: CurrentCompany,
    db: DbSession,
    active_only: bool = Query(default=False),
) -> list[BankRuleResponse]:
    """List this company's bank rules (bankregler), ordered by priority ascending.

    A bank rule matches unexplained bank statement lines using safe, regex-free
    case-insensitive substring filters (``match_text``, ``match_counterparty``),
    direction (``inn``, ``ut``, or ``begge``), and optional ``min_amount`` /
    ``max_amount`` bounds in NOK (decimal strings). Rules propose a cash-flow
    category (``type_code``), optional VAT code override, optional customer or
    supplier (``party_id``), optional dimensions (``dimension_value_ids``), and
    a default description template.

    Rules never post vouchers silently on import. They attach a
    ``rule_suggestion`` to unmatched lines in ``GET .../bank/linjer`` and
    ``GET .../bank/regler/forslag`` whenever no voucher or open invoice match
    already wins. Pass ``active_only=true`` to omit paused rules. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rules = await bank_rules.list_rules(db, company=context.company, active_only=active_only)
    return [_rule_response(rule) for rule in rules]


@router.post(
    "/companies/{company_id}/bank/regler",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette en bankregel"),
)
async def create_rule(
    payload: CreateBankRuleRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> BankRuleResponse:
    """Create a per-company bank rule (bankregel) for posting suggestions.

    Specify a ``name``, ``direction`` (``inn``, ``ut``, or ``begge``), at least
    one safe substring filter (``match_text`` matching remittance, counterparty
    and bank info, and/or ``match_counterparty``), optional ``min_amount`` and
    ``max_amount`` bounds as decimal strings, ``priority`` (lower runs first,
    default 100), and the target cash-flow ``type_code`` from
    ``GET .../cashflow/types``. Optional ``tax_code``, ``party_id``,
    ``dimension_value_ids`` and ``description_template`` (supporting safe
    placeholders ``{motpart}``, ``{tekst}``, ``{dato}`` and ``{belop}``)
    further tailor the proposal.

    Refuses missing text filters or inconsistent bounds/directions (422
    ``invalid_bank_rule``), unknown category or VAT code (422
    ``unknown_cash_flow_type``, ``unknown_tax_code``), disabled farming add-on
    (409 ``segment_not_enabled``), and party or dimension ids outside this
    company (404 ``party_not_found``, ``dimension_not_found``). Needs
    ``ledger:write`` (Medlem or above).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    rule = await bank_rules.create_rule(
        db,
        company=context.company,
        name=payload.name,
        priority=payload.priority,
        direction=payload.direction,
        match_text=payload.match_text,
        match_counterparty=payload.match_counterparty,
        min_amount=payload.min_amount,
        max_amount=payload.max_amount,
        type_code=payload.type_code,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        dimension_value_ids=payload.dimension_value_ids,
        description_template=payload.description_template,
        active=payload.active,
        created_by_user_id=user.id,
    )
    return _rule_response(rule)


@router.post(
    "/companies/{company_id}/bank/regler/standard",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("legge til standard bankregler"),
)
async def install_starter_rules(
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> StarterRulesResultResponse:
    """Add built-in Norwegian starter bank rules (standard bankregler) with one click.

    Adds four common rules idempotently: «Bankgebyr» (``gebyr`` ->
    ``bankgebyr``), «Kontohold» (``kontohold`` -> ``bankgebyr``),
    «Renteinntekt» (``rente`` inn -> ``renteinntekt``), and «Rentekostnad»
    (``rente`` ut -> ``rentekostnad``). Any template that already exists on this
    company is skipped rather than duplicated. Returns the newly created rules,
    the skipped count, and the company's full rule list. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    created, skipped = await bank_rules.install_starter_rules(
        db, company=context.company, created_by_user_id=user.id
    )
    all_rules = await bank_rules.list_rules(db, company=context.company)
    return StarterRulesResultResponse(
        company_id=context.company.id,
        created=[_rule_response(r) for r in created],
        skipped=skipped,
        rules=[_rule_response(r) for r in all_rules],
    )


@router.get("/companies/{company_id}/bank/regler/forslag", openapi_extra=KEY_READ)
async def list_rule_proposals(
    context: CurrentCompany,
    db: DbSession,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[BankRuleLineProposalResponse]:
    """List unmatched bank lines that match an active bank rule (regelforslag).

    Evaluates active rules in priority order over unmatched bank lines that do
    not already have a voucher suggestion, an open customer invoice KID match,
    or an open supplier invoice suggestion. Nothing is posted here: show the
    proposals to the user and confirm via
    ``POST .../bank/linjer/{line_id}/bokfor-regel`` or
    ``POST .../bank/regler/bokfor-forslag``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    lines = await bank_service.list_lines(
        db, company=context.company, matched=False, limit=limit, offset=offset
    )
    suggestions = await bank_service.suggest(db, company=context.company, lines=lines)
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid for line in lines if line.kid]
    )
    supplier_suggestions = await bank_service.suggest_supplier_invoices(
        db, company=context.company, lines=lines
    )
    ehf_suggestions = await bank_service.suggest_incoming_ehf(
        db, company=context.company, lines=lines
    )
    mail_suggestions = await bank_service.suggest_incoming_mails(
        db, company=context.company, lines=lines
    )
    rule_suggestions = await bank_rules.suggest_rules(
        db,
        company=context.company,
        lines=lines,
        voucher_suggestions=suggestions,
        invoices=invoices,
        supplier_suggestions=supplier_suggestions,
        ehf_suggestions=ehf_suggestions,
        mail_suggestions=mail_suggestions,
    )
    return [
        BankRuleLineProposalResponse(
            line_id=line.id,
            company_id=line.company_id,
            booking_date=line.booking_date,
            amount=line.amount,
            direction=line.direction,
            counterparty_name=line.counterparty_name,
            remittance=line.remittance,
            additional_info=line.additional_info,
            rule_suggestion=_rule_suggestion_response(rule_suggestions[line.id]),
        )
        for line in lines
        if line.id in rule_suggestions
    ]


@router.post(
    "/companies/{company_id}/bank/regler/bokfor-forslag",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre valgte banklinjer etter bankregler"),
)
async def batch_apply_rule_proposals(
    payload: BatchApplyBankRulesRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> list[LineResponse]:
    """Atomically post and reconcile an explicitly confirmed batch of rule proposals.

    Accepts ``items: [{line_id, rule_id, description?}]`` naming the exact bank
    lines and rules the user reviewed and confirmed. Every voucher is posted
    through ``record_cash_flow`` on each line's ``booking_date`` (obeying period
    locks, closed years, VAT registration and account status) and linked as
    ``opprettet``. If any line or rule fails validation, nothing in the batch is
    posted.

    Refuses empty or duplicate lists (422 ``invalid_bank_rule``), already
    matched lines (409 ``bank_line_already_matched``), non-matching or inactive
    rules (422 ``bank_rule_not_matched``), locked periods or closed years (409
    ``period_locked``, ``closed_financial_year``), and ids outside this company
    (404 ``bank_line_not_found``, ``bank_rule_not_found``). Irreversible; needs
    ``ledger:write`` and the ``post`` agent scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    booked = await bank_rules.apply_rules_batch(
        db,
        company=context.company,
        items=[(item.line_id, item.rule_id, item.description) for item in payload.items],
        created_by_user_id=user.id,
    )
    return [_line_response(line) for line in booked]


@router.patch(
    "/companies/{company_id}/bank/regler/{rule_id}",
    openapi_extra=key_write("endre en bankregel"),
)
async def update_rule(
    rule_id: int,
    payload: UpdateBankRuleRequest,
    context: CurrentCompany,
    db: DbSession,
) -> BankRuleResponse:
    """Update a bank rule (bankregel) in place. Omitted fields stay unchanged.

    Pass explicit ``null`` on optional fields (``match_text``,
    ``match_counterparty``, ``min_amount``, ``max_amount``, ``tax_code``,
    ``party_id``, ``description_template``) to clear them. Existing vouchers
    already posted from the rule are never modified.

    Refuses another company's rule id (404 ``bank_rule_not_found``), invalid
    rule fields (422 ``invalid_bank_rule``), and foreign party or dimension ids
    (404 ``party_not_found``, ``dimension_not_found``). Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    rule = await bank_rules.update_rule(
        db,
        company=context.company,
        rule_pk=rule_id,
        name=payload.name if "name" in fields and payload.name is not None else bank_rules.UNSET,
        priority=(
            payload.priority
            if "priority" in fields and payload.priority is not None
            else bank_rules.UNSET
        ),
        direction=(
            payload.direction
            if "direction" in fields and payload.direction is not None
            else bank_rules.UNSET
        ),
        match_text=payload.match_text if "match_text" in fields else bank_rules.UNSET,
        match_counterparty=(
            payload.match_counterparty if "match_counterparty" in fields else bank_rules.UNSET
        ),
        min_amount=payload.min_amount if "min_amount" in fields else bank_rules.UNSET,
        max_amount=payload.max_amount if "max_amount" in fields else bank_rules.UNSET,
        type_code=(
            payload.type_code
            if "type_code" in fields and payload.type_code is not None
            else bank_rules.UNSET
        ),
        tax_code=payload.tax_code if "tax_code" in fields else bank_rules.UNSET,
        party_pk=payload.party_id if "party_id" in fields else bank_rules.UNSET,
        dimension_value_ids=(
            payload.dimension_value_ids
            if "dimension_value_ids" in fields and payload.dimension_value_ids is not None
            else bank_rules.UNSET
        ),
        description_template=(
            payload.description_template if "description_template" in fields else bank_rules.UNSET
        ),
        active=(
            payload.active
            if "active" in fields and payload.active is not None
            else bank_rules.UNSET
        ),
    )
    return _rule_response(rule)


@router.delete(
    "/companies/{company_id}/bank/regler/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en bankregel"),
)
async def delete_rule(
    rule_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a bank rule (bankregel). Posted vouchers are never affected.

    Refuses ids outside this company with 404 ``bank_rule_not_found``. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await bank_rules.delete_rule(db, company=context.company, rule_pk=rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/bokfor-regel",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre banklinje etter bankregel"),
)
async def apply_rule_to_line(
    line_id: int,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    payload: ApplyBankRuleRequest | None = None,
) -> LineResponse:
    """Book an unmatched bank line using a matching bank rule and reconcile atomically.

    Posts one cash-flow voucher through ``record_cash_flow`` dated on the bank
    line's ``booking_date`` for the exact bank amount, using the rule's
    ``type_code``, ``tax_code``, ``party_id``, ``dimension_value_ids``, and
    rendered description, and links the bank line as ``opprettet`` in the same
    transaction. Pass ``rule_id`` to apply a specific active matching rule, or
    omit the body to use the highest-priority active rule matching the line.
    Optional ``description`` and ``tax_code`` override the rule's defaults for
    this posting.

    Obeys period locks (409 ``period_locked``) and closed financial years (409
    ``closed_financial_year``). Refuses already reconciled lines (409
    ``bank_line_already_matched``), lines with no matching rule or an inactive
    rule (422 ``bank_rule_not_matched``), and ids outside this company (404
    ``bank_line_not_found``, ``bank_rule_not_found``). Irreversible; undo via
    voucher reversal. Needs ``ledger:write`` and the ``post`` agent scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or ApplyBankRuleRequest()
    line, _, _ = await bank_rules.apply_rule_to_line(
        db,
        company=context.company,
        line_pk=line_id,
        rule_pk=body.rule_id,
        description=body.description,
        tax_code=body.tax_code,
        created_by_user_id=user.id,
    )
    return _line_response(line)


# --- 1-to-many invoice settlement (flere fakturaer på en banklinje) -----------------


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/flere-fakturaer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre en banklinje mot flere fakturaer"),
)
async def settle_multiple_invoices_from_line(
    line_id: int,
    payload: MultiMatchInvoicesRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Match one bank statement line across multiple open customer or supplier invoices.

    Posts **one balanced multi-line voucher** dated on ``line.booking_date`` in
    journal ``KONTANT`` and reconciles the bank line atomically as
    ``opprettet``:

    - For an incoming bank line (``inn``): send ``allocations`` with
      ``[{document_id, amount}]``. Posts debit ``1920`` Bank for the full bank
      line amount and one credit line on ``1500`` Kundefordringer per invoice
      carrying that invoice's ``party_id`` and ``settles_document_pk``.
    - For an outgoing bank line (``ut``): send ``supplier_allocations`` with
      ``[{supplier_invoice_id, amount}]``. Posts one debit line on ``2400``
      Leverandørgjeld per supplier bill carrying that supplier's ``party_id``
      and ``settles_supplier_invoice_pk``, and credit ``1920`` Bank for the full
      bank line amount (reversed for incoming supplier credit-note refunds).

    The sum of all allocated amounts (decimal strings, whole øre) must equal the
    bank line's amount to the exact øre, and each allocation must be positive
    and no greater than what remains open on that invoice.

    Refuses empty or mixed allocations, duplicate invoice ids, wrong direction,
    or sum mismatch (422 ``bank_match_mismatch``), already matched lines (409
    ``bank_line_already_matched``), draft/credited/written-off/reversed or
    already paid invoices (409 ``not_payable``,
    ``supplier_invoice_not_payable``), overpayment on any invoice (422
    ``payment_exceeds_outstanding``), future booking date (422
    ``payment_in_future``), locked periods or closed years (409
    ``period_locked``, ``closed_financial_year``), and ids outside this company
    (404 ``bank_line_not_found``, ``invoice_not_found``,
    ``supplier_invoice_not_found``). Irreversible; reversing the posted voucher
    automatically reopens every settled invoice. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _ = await bank_multi_match.settle_multiple_invoices_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        customer_allocations=[
            CustomerInvoiceAllocation(document_id=a.document_id, amount=a.amount)
            for a in payload.allocations
        ],
        supplier_allocations=[
            SupplierInvoiceAllocation(supplier_invoice_id=a.supplier_invoice_id, amount=a.amount)
            for a in payload.supplier_allocations
        ],
        description=payload.description,
        created_by_user_id=user.id,
    )
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid] if line.kid else []
    )
    return _line_response(line, invoices=invoices)


# --- Bank-line-to-composite split (sammensatt bilag fra banklinje) ------------------


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/sammensatt",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre banklinje som sammensatt bilag"),
)
async def create_composite_from_line(
    line_id: int,
    payload: CreateCompositeFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Split a bank statement line straight into a composite entry (sammensatt bilag).

    Built for farm settlements (Tine, Fatland, Felleskjøpet: milk or slaughter
    income less levies, cooperative share and set-off feed) and payment-service
    payouts (Vipps, Stripe: gross sales less processing fee), where several
    trades with different accounts or VAT rates net to one bank line.

    Send at least two ``lines``, each with ``type_code``, positive
    ``gross_amount`` (decimal string), and optional ``direction``, ``tax_code``,
    ``account_number``, ``party_id``, ``dimension_value_ids``, and
    ``description``. The net signed cash effect of all lines (sum of ``inn``
    lines minus sum of ``ut`` lines) must equal the bank line's signed amount
    to the exact øre. Posts one immutable ``sammensatt`` voucher via
    ``record_composite`` dated on ``line.booking_date`` and reconciles the bank
    line as ``opprettet`` in one atomic transaction.

    Refuses already matched lines (409 ``bank_line_already_matched``), net sum
    or line direction mismatch (422 ``bank_match_mismatch``), unknown category
    or VAT code (422 ``unknown_cash_flow_type``, ``unknown_tax_code``,
    ``tax_code_not_allowed``), disabled farming add-on (409
    ``segment_not_enabled``), locked periods or closed years (409
    ``period_locked``, ``closed_financial_year``), and ids outside this company
    (404 ``bank_line_not_found``, ``party_not_found``, ``dimension_not_found``).
    Irreversible; undo via voucher reversal. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    parts = [
        (
            CompositePart(
                type_code=item.type_code,
                gross_amount=item.gross_amount,
                tax_code=item.tax_code,
                account_number=item.account_number,
                description=item.description,
                dimension_value_ids=tuple(item.dimension_value_ids),
                party_pk=item.party_id,
            ),
            item.direction,
        )
        for item in payload.lines
    ]
    line, _ = await bank_service.create_composite_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        description=payload.description,
        parts=parts,
        party_pk=payload.party_id,
        created_by_user_id=user.id,
    )
    return _line_response(line)
