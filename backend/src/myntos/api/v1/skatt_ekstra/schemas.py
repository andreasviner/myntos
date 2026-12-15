"""Pydantic request and response schemas for extended tax, MVA, customs, and migration routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

_ZERO = Decimal("0.00")


# --- Shared response shapes -----------------------------------------------------


class PreviewLineResponse(BaseModel):
    account_number: str
    account_name: str
    description: str
    debit: Decimal
    credit: Decimal
    tax_code: str | None = None
    tax_amount: Decimal | None = None


# --- Customs declarations (81-85) -----------------------------------------------


class CustomsDeclarationResponse(BaseModel):
    company_id: int
    id: int
    declaration_number: str
    declaration_date: date
    supplier_name: str
    currency: str
    customs_value_nok: Decimal
    mva_code: str
    vat_amount_nok: Decimal
    freight_duty_nok: Decimal
    status: str
    transaction_pk: int | None
    created_at: datetime


class CreateCustomsDeclarationRequest(BaseModel):
    declaration_number: str = Field(min_length=1, max_length=64)
    declaration_date: date
    supplier_name: str = Field(min_length=1, max_length=255)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    customs_value_nok: Decimal = Field(gt=0)
    mva_code: str = Field(min_length=2, max_length=8)
    freight_duty_nok: Decimal = Field(default=_ZERO, ge=0)


class BookCustomsDeclarationRequest(BaseModel):
    cost_account_number: str = Field(default="4000", min_length=1, max_length=32)
    contra_account_number: str = Field(default="2400", min_length=1, max_length=32)


class BookCustomsDeclarationResponse(BaseModel):
    company_id: int
    declaration: CustomsDeclarationResponse
    voucher_id: int
    voucher_no: str


class CustomsImportRowResponse(BaseModel):
    row_number: int
    declaration_number: str
    status: str
    message: str
    declaration_id: int | None = None
    mva_code: str | None = None
    customs_value_nok: Decimal | None = None
    vat_amount_nok: Decimal | None = None


class CustomsImportResponse(BaseModel):
    company_id: int
    source_format: str
    dry_run: bool
    total_rows: int
    imported_count: int
    skipped_count: int
    error_count: int
    rows: list[CustomsImportRowResponse]


class AltinnCustomsStatusResponse(BaseModel):
    company_id: int
    available: bool
    status: str
    status_message: str
    resource_id: str
    altinn_inbox_url: str


class PullCustomsFromAltinnRequest(BaseModel):
    year: int | None = Field(default=None, ge=2000, le=2100)
    from_date: date | None = None
    to_date: date | None = None
    default_mva_code: str = Field(default="81", min_length=2, max_length=8)
    dry_run: bool = True


class AltinnCorrespondenceSummaryResponse(BaseModel):
    correspondence_id: str
    published_at: datetime | None
    title: str
    attachment_names: list[str]
    imported_count: int
    skipped_count: int
    error_count: int
    note: str | None = None


class AltinnCustomsPullResponse(BaseModel):
    company_id: int
    available: bool
    status: str
    status_message: str
    dry_run: bool
    from_date: date
    to_date: date
    correspondences_found: int
    correspondences_checked: int
    correspondences: list[AltinnCorrespondenceSummaryResponse]
    total_rows: int
    imported_count: int
    skipped_count: int
    error_count: int
    rows: list[CustomsImportRowResponse]
    altinn_inbox_url: str


# --- Proportional input VAT, MVA kompensasjon, EU OSS / VOEC --------------------


class ProportionalVatRequest(BaseModel):
    occurred_on: date
    gross_amount: Decimal = Field(gt=0)
    vat_rate_percent: Decimal = Field(default=Decimal("25"))
    deductible_percent: Decimal = Field(ge=0, le=100)
    cost_account_number: str = Field(default="6300", min_length=1, max_length=32)
    contra_account_number: str = Field(default="1920", min_length=1, max_length=32)
    description: str = Field(default="Forholdsmessig mva-fradrag", max_length=255)
    party_id: int | None = None


class ProportionalVatPreviewResponse(BaseModel):
    company_id: int
    occurred_on: date
    gross_amount: Decimal
    vat_rate_percent: Decimal
    deductible_percent: Decimal
    input_tax_code: str
    deductible_net: Decimal
    deductible_vat: Decimal
    non_deductible_gross: Decimal
    total_vat_in_gross: Decimal
    non_deductible_vat: Decimal
    cost_account_number: str
    contra_account_number: str
    description: str
    lines: list[PreviewLineResponse]


class ProportionalVatBookResponse(ProportionalVatPreviewResponse):
    voucher_id: int
    voucher_no: str


class CompensationCodeLineResponse(BaseModel):
    mva_kode: str
    basis_nok: Decimal
    vat_amount_nok: Decimal
    rounded_vat_kr: Decimal
    line_count: int


class MvaCompensationResponse(BaseModel):
    company_id: int
    year: int
    period: int | None
    from_date: date
    to_date: date
    orgnr: str
    lines: list[CompensationCodeLineResponse]
    total_basis_nok: Decimal
    total_eligible_vat_nok: Decimal
    kompensasjonsbelop_kr: Decimal
    minimum_threshold_nok: Decimal
    over_minimum_threshold: bool
    xml: str


class OssVoecCountryRowResponse(BaseModel):
    country_code: str
    scheme: str
    vat_rate_percent: Decimal
    net_nok: Decimal
    vat_nok: Decimal
    gross_nok: Decimal
    invoice_count: int
    credit_note_count: int


class OssVoecResponse(BaseModel):
    company_id: int
    year: int
    quarter: int | None
    from_date: date
    to_date: date
    rows: list[OssVoecCountryRowResponse]
    total_voec_net_nok: Decimal
    total_voec_vat_nok: Decimal
    total_eu_oss_net_nok: Decimal
    total_eu_oss_vat_nok: Decimal
    total_other_export_net_nok: Decimal


# --- Per-næring / per-kommune fixed asset grouping ------------------------------


class AssetScopeTagRequest(BaseModel):
    naering_code: str | None = Field(default=None, max_length=32)
    naering_name: str | None = Field(default=None, max_length=120)
    kommune_number: str | None = Field(default=None, max_length=4)
    kommune_name: str | None = Field(default=None, max_length=120)


class AssetScopeTagResponse(BaseModel):
    company_id: int
    asset_id: int
    description: str
    saldogruppe: str
    account_number: str
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None


class ScopeSaldoBucketResponse(BaseModel):
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None
    saldogruppe: str
    asset_count: int
    total_cost: Decimal
    total_grants: Decimal
    total_disposals: Decimal
    net_cost_basis: Decimal
    estimated_tax_closing: Decimal


class AssetScopeSummaryResponse(BaseModel):
    company_id: int
    year: int
    total_assets: int
    tagged_assets: int
    buckets: list[ScopeSaldoBucketResponse]


# --- Guided AS Liquidation Wizard & Standalone SAF-T Year-End -------------------


class LiquidationStepResponse(BaseModel):
    key: str
    order: int
    title: str
    legal_ref: str
    done: bool
    auto_detected: bool
    detail: str
    action_url: str | None = None


class LiquidationStatusResponse(BaseModel):
    company_id: int
    exists: bool
    dissolution_decision_date: date | None
    brreg_notice_filed_date: date | None
    creditor_deadline_date: date | None
    days_until_creditor_deadline: int | None
    creditor_notice_expired: bool
    board_resolution_done: bool
    gm_resolution_done: bool
    final_mva_done: bool
    closing_done: bool
    forhaandsfastsetting_done: bool
    rf1086_likvidasjon_done: bool
    archive_exported_done: bool
    brreg_deletion_filed_date: date | None
    notes: str
    updated_at: datetime | None
    books_wound_up_on: date | None
    auto_final_mva_done: bool
    auto_closing_done: bool
    auto_forhaandsfastsetting_done: bool
    auto_rf1086_likvidasjon_done: bool
    completed_steps: int
    total_steps: int
    ready_for_deletion: bool
    steps: list[LiquidationStepResponse]


class UpsertLiquidationRequest(BaseModel):
    dissolution_decision_date: date
    brreg_notice_filed_date: date | None = None
    board_resolution_done: bool = False
    gm_resolution_done: bool = False
    final_mva_done: bool = False
    closing_done: bool = False
    forhaandsfastsetting_done: bool = False
    rf1086_likvidasjon_done: bool = False
    archive_exported_done: bool = False
    brreg_deletion_filed_date: date | None = None
    notes: str = Field(default="", max_length=2000)


class StandaloneStepResponse(BaseModel):
    key: str
    order: int
    title: str
    status: str
    detail: str
    action_url: str


class StandaloneYearEndResponse(BaseModel):
    company_id: int
    year: int
    organisation_form: str | None
    voucher_count: int
    imported_voucher_count: int
    total_debit: Decimal
    total_credit: Decimal
    trial_balance_balanced: bool
    completed_steps: int
    applicable_steps: int
    completion_percent: int
    all_done: bool
    next_recommended_action: str | None
    next_recommended_url: str | None
    steps: list[StandaloneStepResponse]


# --- Fishing settlements (11.11 % MVA code 32) & Farming quantities -------------


class FishingDeductionRequest(BaseModel):
    kind: Literal["lagavgift", "produktavgift", "lott", "annet"] = "lagavgift"
    label: str = Field(min_length=1, max_length=120)
    amount: Decimal = Field(gt=0)
    account_number: str | None = Field(default=None, max_length=32)
    tax_code: str = Field(default="0", max_length=8)


class FishingSettlementRequest(BaseModel):
    settlement_date: date
    sales_org_name: str = Field(min_length=1, max_length=200)
    settlement_ref: str | None = Field(default=None, max_length=128)
    gross_catch_ex_vat: Decimal = Field(gt=0)
    vat_code: str = Field(default="32", max_length=8)
    income_account_number: str = Field(default="3000", max_length=32)
    bank_account_number: str = Field(default="1920", max_length=32)
    deductions: list[FishingDeductionRequest] = Field(default_factory=list)
    party_id: int | None = None
    catch_kg: Decimal | None = Field(default=None, gt=0)
    species_label: str | None = Field(default=None, max_length=120)
    dimension_value_id: int | None = None


class FishingSettlementPreviewResponse(BaseModel):
    company_id: int
    settlement_date: date
    sales_org_name: str
    settlement_ref: str | None
    gross_catch_ex_vat: Decimal
    vat_code: str
    vat_rate: Decimal
    vat_amount: Decimal
    gross_catch_inc_vat: Decimal
    total_deductions: Decimal
    net_payout: Decimal
    catch_kg: Decimal | None
    species_label: str | None
    lines: list[PreviewLineResponse]


class FishingSettlementBookResponse(FishingSettlementPreviewResponse):
    voucher_id: int
    voucher_no: str
    quantity_id: int | None = None


class CreateLineQuantityRequest(BaseModel):
    transaction_pk: int
    dimension_value_id: int | None = None
    quantity: Decimal
    unit: Literal["liter", "kg", "stk", "dyr", "m3", "dekar", "timer"]
    item_label: str = Field(min_length=1, max_length=120)


class LineQuantityResponse(BaseModel):
    company_id: int
    id: int
    transaction_pk: int
    voucher_no: str
    transaction_date: date
    dimension_value_id: int | None
    dimension_value_code: str | None
    dimension_value_label: str | None
    quantity: Decimal
    unit: str
    item_label: str
    created_at: datetime


class QuantitySummaryRowResponse(BaseModel):
    dimension_value_id: int | None
    dimension_value_code: str | None
    dimension_value_label: str | None
    unit: str
    item_label: str
    total_quantity: Decimal
    entry_count: int


class QuantitySummaryResponse(BaseModel):
    company_id: int
    year: int | None
    rows: list[QuantitySummaryRowResponse]


# --- Migration tools & spreadsheet imports --------------------------------------


class CsvRowOutcomeResponse(BaseModel):
    row_number: int
    identifier: str
    name: str
    status: str
    message: str
    created_id: int | None = None


class BulkCsvImportResponse(BaseModel):
    company_id: int
    dry_run: bool
    total_rows: int
    valid_rows: int
    created_count: int
    skipped_count: int
    error_count: int
    rows: list[CsvRowOutcomeResponse]


class InvoiceStartNumberRequest(BaseModel):
    start_number: int = Field(ge=1, le=999_999_999)


class InvoiceStartNumberResponse(BaseModel):
    company_id: int
    previous_next_number: int
    next_number: int
    highest_issued_number: int | None


class BilagZipItemResponse(BaseModel):
    path: str
    filename: str
    content_type: str | None
    byte_size: int
    status: str
    message: str
    matched_voucher_id: int | None = None
    matched_voucher_no: str | None = None
    attachment_id: int | None = None
    imported_document_id: int | None = None


class BilagZipImportResponse(BaseModel):
    company_id: int
    export_name: str
    dry_run: bool
    total_files: int
    matched_count: int
    archived_unmatched_count: int
    skipped_count: int
    items: list[BilagZipItemResponse]


class ImportedSalesInvoiceResponse(BaseModel):
    row_numbers: list[int]
    invoice_ref: str
    customer_name: str
    customer_orgnr: str | None = None
    party_action: str
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str
    line_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    paid_date: date | None = None
    status: str
    message: str
    document_id: int | None = None
    document_number: str | None = None
    payment_voucher_id: int | None = None
    payment_voucher_no: str | None = None


class SalesInvoiceSpreadsheetImportResponse(BaseModel):
    company_id: int
    dry_run: bool
    mode: Literal["utkast", "utstedt"]
    total_rows: int
    total_invoices: int
    valid_count: int
    created_count: int
    issued_count: int
    payments_recorded_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    invoices: list[ImportedSalesInvoiceResponse]


class ImportedExpenseRowResponse(BaseModel):
    row_number: int
    expense_date: date | None = None
    due_date: date | None = None
    invoice_number: str | None = None
    supplier_name: str
    party_action: str
    description: str
    category_code: str
    category_label: str
    account_number: str
    tax_code: str
    currency: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    payment_mode: Literal["betalt", "ubetalt"]
    status: str
    message: str
    voucher_id: int | None = None
    voucher_no: str | None = None
    supplier_invoice_id: int | None = None


class ExpenseSpreadsheetImportResponse(BaseModel):
    company_id: int
    dry_run: bool
    default_status: Literal["betalt", "ubetalt"]
    total_rows: int
    valid_count: int
    booked_paid_count: int
    registered_unpaid_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    rows: list[ImportedExpenseRowResponse]
