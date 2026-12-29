"""Pydantic request and response schemas for ``bank_payments`` endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from myntos.api.v1 import open_banking_ztl as ztl_api
from myntos.api.v1._open_banking_sca import ScaChallengeResponse as ScaChallengeResponse
from myntos.domain.bank import ocr as ocr_service
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.pain001_guards import MAX_PG_INT32
from myntos.domain.bank.pain001_xml import MAX_PAYMENT_AMOUNT
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.integrations import open_banking

PgInt32Id = Annotated[int, Field(ge=1, le=MAX_PG_INT32)]


def _reject_control_chars(value: str | None) -> str | None:
    if value is None:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValueError("feltet kan ikke inneholde kontrolltegn")
    return value


# --- Schemas: Multi-account GL mapping & reconciliation (#73) -------------------


class BankAccountBalanceResponse(BaseModel):
    """Per-bank-account comparison of latest statement closing balance vs mapped GL account."""

    company_id: int
    bank_account_id: int
    account: str
    label: str | None
    currency: str
    ledger_account_number: str
    ledger_account_description: str | None
    as_of: date
    gl_balance: Decimal
    statement_closing_balance: Decimal | None
    statement_date: date | None
    statement_id: int | None
    difference: Decimal | None
    unmatched_line_count: int
    status: Literal["avstemt", "avvik", "mangler_utskrift"]
    connected_account_id: int | None = None
    psd2_booked_balance: Decimal | None = None
    psd2_available_balance: Decimal | None = None
    psd2_balance_currency: str | None = None
    psd2_balance_fetched_at: datetime | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_consent_status: str | None = None
    live_gl_difference: Decimal | None = None
    shared_ledger_account: bool = False
    shared_bank_account_count: int = 1
    combined_bank_balance: Decimal | None = None
    combined_difference: Decimal | None = None


class UpdateBankAccountGlMappingRequest(BaseModel):
    """Map a company bank account to a general ledger account and optional ISO currency."""

    ledger_account_number: str | None = Field(
        default=None,
        max_length=32,
        description="GL account number (e.g. 1920, 1921, 1925, 2390). Pass null to reset to 1920.",
    )
    currency: str | None = Field(
        default=None,
        min_length=3,
        max_length=3,
        description="Optional ISO 4217 currency code (e.g. NOK, EUR, USD, GBP, SEK, DKK).",
    )


class BankAccountMappingResponse(BaseModel):
    """Updated GL account and currency mapping for one company bank account."""

    company_id: int
    bank_account_id: int
    account: str
    label: str | None
    ledger_account_number: str | None
    effective_ledger_account: str
    currency: str


# --- Schemas: Voucher split across multiple bank lines (#73) --------------------


class SplitVoucherRequest(BaseModel):
    """Reconcile one posted bank voucher across two or more bank statement lines."""

    voucher_id: PgInt32Id
    line_ids: list[PgInt32Id] = Field(
        min_length=2, max_length=bank_service.MAX_MULTI_VOUCHER_MATCHES
    )


class SplitVoucherLineResponse(BaseModel):
    """One bank statement line included in a many-to-one voucher split."""

    line_id: int
    booking_date: date
    allocated_amount: Decimal
    direction: CashFlowDirection
    counterparty_name: str | None
    remittance: str | None


class SplitVoucherResponse(BaseModel):
    """Reconciliation receipt for one posted voucher split across multiple bank lines."""

    company_id: int
    voucher_id: int
    voucher_no: str
    direction: CashFlowDirection
    total_amount: Decimal
    lines: list[SplitVoucherLineResponse]


# --- Schemas: OCR Giro & camt.054 incoming KID payments (#16) -------------------


class OcrItemResponse(BaseModel):
    """One parsed incoming KID payment line with live open-invoice matching."""

    index: int
    payment_date: date
    amount: Decimal
    currency: str
    direction: CashFlowDirection
    kid: str | None
    payer_name: str | None
    payer_account: str | None
    remittance: str | None
    reference: str | None
    match_status: ocr_service.OcrItemMatchStatus
    document_id: int | None
    document_number: str | None
    buyer_name: str | None
    invoice_outstanding: Decimal | None
    settled_voucher_id: int | None
    settled_voucher_no: str | None


class OcrImportResponse(BaseModel):
    """Archived Nets OCR Giro or ISO 20022 camt.054 import with KID match preview."""

    id: int
    company_id: int
    filename: str
    file_format: str
    sha256: str
    already_imported: bool
    bank_account_number: str | None
    message_id: str | None
    status: str
    total_count: int
    matched_count: int
    settled_count: int
    total_amount: Decimal
    uploaded_at: datetime
    settled_at: datetime | None
    items: list[OcrItemResponse]


class SettleOcrRequest(BaseModel):
    """Optional filter selecting specific OCR line indices or allowing overpayments."""

    item_indices: list[int] | None = Field(default=None, max_length=500)
    allow_overpayment: bool = False


class SettledOcrVoucherResponse(BaseModel):
    """One posted ``innbetaling_faktura`` voucher created during OCR batch settlement."""

    item_index: int
    document_id: int
    document_number: str | None
    voucher_id: int
    voucher_no: str
    amount: Decimal
    paid_on: date


class OcrSettleResponse(BaseModel):
    """Atomic batch settlement result for an OCR / camt.054 import."""

    company_id: int
    ocr_file_id: int
    status: str
    newly_settled_count: int
    settled_total: Decimal
    vouchers: list[SettledOcrVoucherResponse]
    ocr_file: OcrImportResponse


# --- Schemas: ISO 20022 pain.001 / pain.002 Remittering (#11) -------------------


def _require_whole_ore(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    if value != value.quantize(ORE):
        raise ValueError("beløpet kan ikke ha mer enn to desimaler (hele øre)")
    return value


class SupplierPaymentItemRequest(BaseModel):
    """Supplier invoice payment instruction with optional partial amount or overrides."""

    supplier_invoice_id: PgInt32Id
    amount: Decimal | None = Field(default=None, gt=ZERO, le=MAX_PAYMENT_AMOUNT)
    creditor_account: str | None = Field(default=None, max_length=34)
    creditor_bic: str | None = Field(default=None, max_length=16)
    creditor_country: str | None = Field(default=None, max_length=8)
    use_message: bool = False
    remittance_info: str | None = Field(default=None, max_length=140)

    @field_validator("amount")
    @classmethod
    def _validate_amount_precision(cls, value: Decimal | None) -> Decimal | None:
        return _require_whole_ore(value)


class ManualPaymentItemRequest(BaseModel):
    """Manual tax, MVA, forskuddstrekk, or custom payment instruction."""

    item_kind: Literal["mva", "skatt", "forskuddstrekk", "manuell"] = "manuell"
    creditor_name: str = Field(min_length=1, max_length=140)
    creditor_account: str = Field(min_length=11, max_length=34)
    creditor_bic: str | None = Field(default=None, max_length=16)
    creditor_country: str = Field(default="NO", max_length=8)
    amount: Decimal = Field(gt=ZERO, le=MAX_PAYMENT_AMOUNT)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    kid: str | None = Field(default=None, max_length=25)
    remittance_info: str | None = Field(default=None, max_length=140)
    due_date: date | None = None

    @field_validator("amount")
    @classmethod
    def _validate_amount_precision(cls, value: Decimal) -> Decimal:
        checked = _require_whole_ore(value)
        assert checked is not None  # noqa: S101 - non-optional field
        return checked


class CreatePaymentBatchRequest(BaseModel):
    """Create a draft ISO 20022 pain.001 payment batch from bills, payroll, or tax lines."""

    source_bank_account_id: PgInt32Id
    execution_date: date
    require_two_person_approval: bool = True
    note: str | None = Field(default=None, max_length=500)
    supplier_invoice_ids: list[PgInt32Id] = Field(default_factory=list, max_length=500)
    supplier_items: list[SupplierPaymentItemRequest] = Field(default_factory=list, max_length=500)
    payroll_run_id: PgInt32Id | None = Field(default=None)
    include_forskuddstrekk: bool = True
    forskuddstrekk_kid: str | None = Field(default=None, max_length=25)
    manual_items: list[ManualPaymentItemRequest] = Field(default_factory=list, max_length=500)


class ExportPain001Request(BaseModel):
    """Optional confirmation body for ``POST .../remittering/{batch_id}/eksporter-pain001``."""

    confirm_channel_switch: bool = False


class PaymentBatchItemResponse(BaseModel):
    """One credit transfer instruction inside a payment batch."""

    id: int
    end_to_end_id: str
    item_kind: str
    creditor_name: str
    creditor_account: str
    creditor_bic: str | None
    creditor_country: str
    amount: Decimal
    currency: str
    kid: str | None
    remittance_info: str | None
    due_date: date | None
    supplier_invoice_id: int | None
    payroll_run_id: int | None
    employee_id: int | None
    status: str
    bank_status_code: str | None
    bank_status_reason: str | None


class PaymentBatchResponse(BaseModel):
    """One ISO 20022 pain.001 payment batch (remitteringsbunt) with items and bank status."""

    id: int
    company_id: int
    source_bank_account_id: int
    source_account: str
    source_account_label: str | None
    batch_reference: str
    batch_kind: str
    execution_date: date
    currency: str
    status: str
    require_two_person_approval: bool
    total_amount: Decimal
    item_count: int
    note: str | None
    created_by_user_id: int | None
    created_at: datetime
    approved_by_user_id: int | None
    approved_at: datetime | None
    exported_at: datetime | None
    pain001_sha256: str | None
    pain002_status: str | None
    pain002_received_at: datetime | None
    pain002_reason: str | None
    items: list[PaymentBatchItemResponse]


# --- Schemas: Open Banking / PSD2 (#9) ------------------------------------------


class OpenBankingProviderStatusResponse(BaseModel):
    """Availability status and setup requirements for one PSD2 provider."""

    code: str
    display_name: str
    configured: bool
    default_valid_days: int
    required_env_vars: list[str]
    status_message: str


class BankConsentResponse(BaseModel):
    """One PSD2 Open Banking consent record with 90/180-day renewal status."""

    id: int
    company_id: int
    provider: str
    bank_account_id: int | None
    bank_account: str | None
    bic: str | None = None
    bank_name: str | None = None
    bank_branch: str | None = None
    usage: str = "BUSINESS"
    provider_status: str | None = None
    sca_type: str | None = None
    external_consent_id: str | None
    status: str
    effective_status: str
    consent_url: str | None
    sca: ScaChallengeResponse | None = None
    valid_days: int
    granted_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None = None
    last_synced_at: datetime | None
    auto_sync_enabled: bool = True
    days_until_expiry: int | None
    needs_renewal_reminder: bool
    renewal_message: str | None
    created_at: datetime


class OpenBankingStatusResponse(BaseModel):
    """Registered PSD2 providers, plan status, onboarding, consents, accounts, and payments."""

    company_id: int
    any_configured: bool
    ztl_environment: str = "sandbox"
    plan_allowed: bool = True
    paid_plan_required: bool = False
    plan_message: str | None = None
    fee_agreement_accepted: bool = False
    fee_agreement_required: bool = False
    unbilled_fee_total_nok: Decimal = Decimal("0.00")
    fee_billing_threshold_nok: Decimal = Decimal("100.00")
    providers: list[OpenBankingProviderStatusResponse]
    ais_ready: bool = False
    payments_enabled: bool = False
    onboarding: ztl_api.BankOnboardingResponse | None = None
    payments_onboarding: ztl_api.BankOnboardingResponse | None = None
    consents: list[BankConsentResponse]
    connected_accounts: list[ztl_api.ConnectedAccountResponse] = []
    payments: list[ztl_api.PaymentInstructionResponse] = []


class InitiateConsentRequest(BaseModel):
    """Request to start a PSD2 Open Banking consent session."""

    provider: str = Field(
        default_factory=open_banking.default_provider_code,
        min_length=1,
        max_length=32,
    )
    bank_account_id: PgInt32Id | None = Field(default=None)
    redirect_uri: str = Field(min_length=8, max_length=1024)
    valid_days: Literal[90, 180] = 180
    # ZTL V2 fields (required when starting a live ZTL bank consent flow):
    bic: str | None = Field(default=None, min_length=8, max_length=11)
    bank_user_id: str | None = Field(default=None, min_length=1, max_length=64)
    country_code: Literal["NO", "SE", "DK"] = "NO"
    bank_branch: str | None = Field(default=None, max_length=64)
    usage: Literal["BUSINESS", "PRIVATE"] = "BUSINESS"
    preferred_sca_method: Literal["Redirect", "Qr"] = "Redirect"
    organization_number_override: str | None = Field(default=None, max_length=16)

    @field_validator(
        "provider",
        "redirect_uri",
        "bic",
        "bank_user_id",
        "bank_branch",
        "organization_number_override",
    )
    @classmethod
    def _validate_no_control_chars(cls, value: str | None) -> str | None:
        return _reject_control_chars(value)
