"""Pydantic request and response schemas for ZTL Open Banking / PSD2 endpoints."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

from myntos.api.v1._open_banking_sca import ScaChallengeResponse as ScaChallengeResponse

# Upper bound matching NUMERIC monetary precision and preventing Decimal.quantize(ORE)
# InvalidOperation crashes on astronomical exponents like 1e50.
_MAX_PAYMENT_AMOUNT = Decimal("999999999999.99")
_MAX_PG_INT32 = 2_147_483_647
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

PgId = Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]


def _reject_control_chars(value: Any) -> None:
    """Reject PostgreSQL-illegal NUL bytes and C0 control chars in incoming strings/keys."""
    if isinstance(value, str):
        if _CONTROL_CHARS_RE.search(value):
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_control_chars(k)
            _reject_control_chars(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_control_chars(item)


class _NoNulRequest(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _reject_control_bytes(cls, data: Any) -> Any:
        _reject_control_chars(data)
        return data


class BankConstraintResponse(BaseModel):
    """Bank or branch runtime limits returned by ZTL."""

    max_basket_size: int
    max_information_field_length: int
    max_unstructured_remittance_length: int
    cancel_sca_required: bool
    valid_characters_pattern: str | None = None
    ais_max_date_range_months: int | None = None
    ais_max_date_range_note: str | None = None
    max_bulk_size: int | None = None


class BankBranchResponse(BaseModel):
    """Selectable bank branch (for example Danske Bank eBanking vs District)."""

    name: str
    branch: str
    constraints: BankConstraintResponse | None = None


class SupportedBankResponse(BaseModel):
    """One supported bank returned by ZTL for a Nordic country."""

    bic: str
    country_code: str
    name: str
    supported_products: list[str]
    constraints: BankConstraintResponse | None = None
    platform: str | None = None
    bank_alliance: str | None = None
    branches: list[BankBranchResponse] = []


class OnboardingSignerResponse(BaseModel):
    """Non-sensitive signing progress for one company representative."""

    name: str
    status: str
    signing_url: str | None = None
    signed_time: str | None = None


class BankOnboardingResponse(BaseModel):
    """Company onboarding state and signing progress at the PSD2 aggregator."""

    id: int
    company_id: int
    provider: str
    ais_only: bool = False
    country_code: str
    organization_number: str
    external_onboarding_id: str | None
    status: str
    signing_status: str | None
    signers: list[OnboardingSignerResponse]
    onboarding_url: str | None
    international_payments_status: str | None
    international_payments_url: str | None
    last_ztl_request_id: str | None
    last_checked_at: datetime | None
    created_at: datetime
    updated_at: datetime


class StartOnboardingRequest(_NoNulRequest):
    """Start or resume company onboarding (full AIS+PIS by default, or optional AIS-only)."""

    redirect_url: str | None = Field(default=None, min_length=8, max_length=1024)
    country_code: Literal["NO", "SE", "DK"] = "NO"
    organization_number_override: str | None = Field(default=None, max_length=16)
    ais_only: bool = False


class EnableInternationalPaymentsRequest(_NoNulRequest):
    """Initiate international-payments KYC enablement for an onboarded company."""

    redirect_url: str = Field(min_length=8, max_length=1024)


class ConnectedAccountResponse(BaseModel):
    """One bank-assigned AIS account linked to a PSD2 consent."""

    id: int
    company_id: int
    consent_id: int
    company_bank_account_id: int | None
    company_bank_account: str | None
    provider: str
    external_account_id: str
    name: str | None
    bic: str | None
    bban: str | None
    iban: str | None
    country: str | None
    account_type: str | None
    currency: str
    owner_name: str | None
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_currency: str | None
    balance_fetched_at: datetime | None
    last_synced_at: datetime | None
    last_auto_sync_at: datetime | None = None
    consent_status: str | None


class UpdateConsentAutoSyncRequest(_NoNulRequest):
    """Toggle unattended background PSD2 AIS transaction sync for a bank consent."""

    auto_sync_enabled: bool


class SyncAllAccountItemResponse(BaseModel):
    """Per-account outcome from syncing all active linked PSD2 bank accounts."""

    connected_account_id: int
    company_bank_account_id: int | None = None
    account_name: str | None = None
    account_number: str | None = None
    status: Literal["synced", "skipped", "error"]
    statement_id: int | None = None
    from_date: date | None = None
    to_date: date | None = None
    lines_new: int = 0
    lines_known: int = 0
    skipped_unbooked: int = 0
    booked_balance: Decimal | None = None
    available_balance: Decimal | None = None
    balance_currency: str | None = None
    auto_settled_invoices_count: int = 0
    auto_settled_supplier_invoices_count: int = 0
    error_code: str | None = None
    error_detail: str | None = None


class SyncAllAccountsResponse(BaseModel):
    """Aggregated outcome of syncing every active linked PSD2 account on a company."""

    company_id: int
    accounts_synced: int
    accounts_skipped: int
    accounts_failed: int
    total_lines_new: int
    total_lines_known: int
    kid_invoice_matches_count: int
    auto_settled_invoices_count: int = 0
    auto_settled_supplier_invoices_count: int = 0
    results: list[SyncAllAccountItemResponse]


class SyncAccountTransactionsRequest(_NoNulRequest):
    """Optional date window for syncing booked AIS entries into Myntos bank reconciliation."""

    from_date: date | None = None
    to_date: date | None = None
    only_if_stale_minutes: int | None = Field(default=None, ge=1, le=1440)


class SyncAccountTransactionsResponse(BaseModel):
    """Result of syncing live PSD2 bank transactions into ``BankStatementLine``."""

    company_id: int
    connected_account: ConnectedAccountResponse
    statement_id: int | None
    from_date: date
    to_date: date
    lines_new: int
    lines_known: int
    skipped_unbooked: int
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_currency: str | None
    ais_max_date_range_months: int | None = None
    ais_max_date_range_note: str | None = None
    auto_settled_invoices_count: int = 0
    auto_settled_supplier_invoices_count: int = 0


class PaymentLinePayload(_NoNulRequest):
    """One domestic or cross-border payment instruction."""

    creditor_name: str = Field(min_length=1, max_length=140)
    creditor_account: str = Field(min_length=1, max_length=34)
    amount: Decimal = Field(gt=Decimal("0.00"), le=_MAX_PAYMENT_AMOUNT, allow_inf_nan=False)
    due_date: date
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    creditor_country: str = Field(default="NO", min_length=2, max_length=2)
    creditor_bic: str | None = Field(default=None, max_length=11)
    kid: str | None = Field(default=None, max_length=25)
    message: str | None = Field(default=None, max_length=255)
    purpose_code: Literal["SUPP", "TAXS", "SALA", "VATX", "OTHR"] = "SUPP"
    creditor_street: str | None = Field(default=None, max_length=70)
    creditor_building_number: str | None = Field(default=None, max_length=16)
    creditor_city: str | None = Field(default=None, max_length=35)
    creditor_post_code: str | None = Field(default=None, max_length=16)
    clearing_code: str | None = Field(default=None, max_length=32)
    regulatory_reporting_code: str | None = Field(default=None, max_length=32)
    regulatory_reporting_info: str | None = Field(default=None, max_length=140)
    supplier_invoice_id: PgId | None = None
    mva_filing_id: PgId | None = None


class InitiatePsd2PaymentsRequest(_NoNulRequest):
    """Create one payment, a basket of payments, or send an approved ``PaymentBatch`` via ZTL."""

    connected_account_id: PgId | None = None
    consent_id: PgId | None = None
    payment_batch_id: PgId | None = None
    confirm_channel_switch: bool = False
    items: list[PaymentLinePayload] = Field(default_factory=list, max_length=600)


class PayrollRecipientPayload(_NoNulRequest):
    """One salary recipient for live PSD2 payroll initiation."""

    name: str = Field(min_length=1, max_length=140)
    account: str = Field(min_length=1, max_length=34)
    amount: Decimal = Field(gt=Decimal("0.00"), le=_MAX_PAYMENT_AMOUNT, allow_inf_nan=False)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    country: str = Field(default="NO", min_length=2, max_length=2)
    bic: str | None = Field(default=None, max_length=11)
    message: str | None = Field(default=None, max_length=140)
    kid: str | None = Field(default=None, max_length=25)
    street: str | None = Field(default=None, max_length=70)
    building_number: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=35)
    post_code: str | None = Field(default=None, max_length=16)


class InitiatePsd2PayrollRequest(_NoNulRequest):
    """Create a live PSD2 payroll (splits Norwegian NOK payroll vs international salaries)."""

    connected_account_id: PgId | None = None
    consent_id: PgId | None = None
    payroll_run_id: PgId | None = None
    due_date: date
    recipients: list[PayrollRecipientPayload] = Field(min_length=1, max_length=500)


class PaymentInstructionResponse(BaseModel):
    """Persisted live PSD2 domestic, cross-border/FX, or payroll instruction."""

    id: int
    company_id: int
    provider: str
    kind: str
    basket_group_id: str | None
    payment_batch_id: int | None
    consent_id: int | None
    connected_account_id: int | None
    payroll_run_id: int | None
    supplier_invoice_id: int | None = None
    mva_filing_id: int | None = None
    settled_transaction_pk: int | None = None
    external_payment_id: str | None
    external_approval_id: str | None
    end_to_end_id: str
    source_account: str
    source_currency: str
    creditor_name: str
    creditor_account: str
    creditor_bic: str | None
    creditor_country: str
    amount: Decimal
    currency: str
    due_date: date
    remittance_type: str
    kid: str | None
    message: str | None
    purpose_code: str | None
    cost_amount: Decimal | None
    cost_currency: str | None
    exchange_rate: str | None
    quote_expires_at: datetime | None
    is_forward: bool
    fx_terms_accepted: bool
    insufficient_balance_warned: bool
    status: str
    status_reason: str | None
    status_reason_text: str | None
    approval_status: str | None
    approval_url: str | None
    cancellation_status: str | None
    cancellation_url: str | None
    payroll_transactions: list[dict[str, object]] | None
    error_code: str | None
    error_detail: str | None
    last_ztl_request_id: str | None
    last_status_at: datetime | None
    created_at: datetime
    updated_at: datetime


class InitiatePsd2PaymentsResponse(BaseModel):
    """Response from creating one or more live PSD2 payments."""

    company_id: int
    basket_group_id: str | None
    succeeded_count: int
    failed_count: int
    warnings: list[str]
    instructions: list[PaymentInstructionResponse]


class InitiatePsd2PayrollResponse(BaseModel):
    """Response from initiating live PSD2 payroll (including separate international split)."""

    company_id: int
    payroll_instruction: PaymentInstructionResponse | None
    international_instructions: list[PaymentInstructionResponse]
    requires_separate_sca: bool
    timing_note: str | None
    warnings: list[str]


class InitiatePsd2SupplierInvoicesRequest(_NoNulRequest):
    """Initiate live PSD2 payment(s) for one or more open supplier invoices."""

    supplier_invoice_ids: list[PgId] = Field(min_length=1, max_length=500)
    amounts: dict[
        PgId,
        Annotated[
            Decimal,
            Field(ge=-_MAX_PAYMENT_AMOUNT, le=_MAX_PAYMENT_AMOUNT, allow_inf_nan=False),
        ],
    ] = Field(default_factory=dict, max_length=500)
    creditor_accounts: dict[PgId, Annotated[str, Field(max_length=34)]] = Field(
        default_factory=dict, max_length=500
    )
    creditor_bics: dict[PgId, Annotated[str, Field(max_length=16)]] = Field(
        default_factory=dict, max_length=500
    )
    creditor_countries: dict[PgId, Annotated[str, Field(max_length=8)]] = Field(
        default_factory=dict, max_length=500
    )
    # Optional per-invoice plain payment message overrides (supplier_invoice_id -> message).
    # Supplying a message (or listing an invoice id in ``use_message_instead_of_kid``)
    # sends an unstructured payment message instead of OCR/KID when a recipient account
    # does not hold an active Nets OCR agreement.
    messages: dict[PgId, Annotated[str, Field(max_length=255)]] = Field(
        default_factory=dict, max_length=500
    )
    use_message_instead_of_kid: list[PgId] = Field(default_factory=list, max_length=500)
    due_date: date | None = None
    connected_account_id: PgId | None = None
    consent_id: PgId | None = None


class InitiatePsd2PayrollRunRequest(_NoNulRequest):
    """Initiate live PSD2 salary payout (and optional forskuddstrekk) from a posted payroll run."""

    due_date: date | None = None
    include_forskuddstrekk: bool = True
    forskuddstrekk_kid: str | None = Field(default=None, max_length=25)
    forskuddstrekk_due_date: date | None = None
    connected_account_id: PgId | None = None
    consent_id: PgId | None = None


class InitiatePsd2PayrollRunResponse(BaseModel):
    """Response from initiating live PSD2 salary and forskuddstrekk payouts for a payroll run."""

    company_id: int
    payroll_instruction: PaymentInstructionResponse | None
    international_instructions: list[PaymentInstructionResponse]
    forskuddstrekk_instruction: PaymentInstructionResponse | None
    requires_separate_sca: bool
    timing_note: str | None
    warnings: list[str]


class InitiatePsd2MvaFilingRequest(_NoNulRequest):
    """Initiate live PSD2 VAT payment (``VATX``) from a filed MVA return."""

    due_date: date | None = None
    amount: Decimal | None = Field(
        default=None, gt=Decimal("0.00"), le=_MAX_PAYMENT_AMOUNT, allow_inf_nan=False
    )
    connected_account_id: PgId | None = None
    consent_id: PgId | None = None


class InitiatePsd2TaxClaimRequest(_NoNulRequest):
    """Initiate a live PSD2 payment (``TAXS`` / ``VATX``) for an open Skatteetaten tax claim."""

    creditor_account: str = Field(min_length=1, max_length=34)
    amount: Decimal = Field(gt=Decimal("0.00"), le=_MAX_PAYMENT_AMOUNT, allow_inf_nan=False)
    due_date: date
    kid: str | None = Field(default=None, max_length=25)
    description: str | None = Field(default=None, max_length=140)
    creditor_name: str = Field(default="Skatteetaten", min_length=1, max_length=140)
    purpose_code: Literal["TAXS", "VATX"] = "TAXS"
    connected_account_id: PgId | None = None
    consent_id: PgId | None = None


class ApprovePsd2InstructionsRequest(_NoNulRequest):
    """Start BankID/SCA approval for one or more persisted PSD2 payments or payrolls."""

    instruction_ids: list[PgId] = Field(min_length=1, max_length=600)
    callback_url: str = Field(min_length=8, max_length=1024)
    preferred_sca_method: Literal["Redirect", "Qr"] = "Redirect"
    fx_terms_accepted: bool = False


class ApprovePsd2InstructionsResponse(BaseModel):
    """BankID/SCA approval session initiated at ZTL."""

    company_id: int
    approval_id: str
    status: str
    sca: ScaChallengeResponse | None
    instruction_ids: list[int]
    ztl_request_id: str | None


class RefreshFxQuoteRequest(_NoNulRequest):
    """Optional creditor address overrides when requesting a fresh cross-border FX quote."""

    creditor_street: str | None = Field(default=None, max_length=70)
    creditor_building_number: str | None = Field(default=None, max_length=16)
    creditor_city: str | None = Field(default=None, max_length=35)
    creditor_post_code: str | None = Field(default=None, max_length=16)


class CancelPsd2InstructionRequest(_NoNulRequest):
    """Request cancellation of an eligible PSD2 payment or payroll."""

    callback_url: str | None = Field(default=None, min_length=8, max_length=1024)
    preferred_sca_method: Literal["Redirect", "Qr"] = "Redirect"
    confirm_fx_cancellation_fee: bool = False
    confirm_dismiss_unconfirmed: bool = False


class CancelPsd2InstructionResponse(BaseModel):
    """Result of cancelling a live PSD2 payment or payroll."""

    company_id: int
    instruction: PaymentInstructionResponse
    cancellation_request_status: str
    sca: ScaChallengeResponse | None
    reason: str | None


class BookPsd2PaymentRequest(_NoNulRequest):
    """Optional parameters when 1-click booking a completed PSD2 payment instruction."""

    paid_on: date | None = None
    cashflow_type_code: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=255)


class BookPsd2PaymentResponse(BaseModel):
    """Result of booking a completed PSD2 payment instruction into the ledger."""

    company_id: int
    instruction: PaymentInstructionResponse
    voucher_id: int
    voucher_no: str
    booked_on: date
    linked_bank_line_id: int | None = None


class ConsentDetailResponse(BaseModel):
    """Refreshed consent record plus optional live SCA challenge (e.g. dynamic QR)."""

    id: int
    company_id: int
    provider: str
    bic: str | None
    bank_name: str | None
    bank_branch: str | None
    usage: str
    provider_status: str | None
    sca_type: str | None
    external_consent_id: str | None
    status: str
    effective_status: str
    consent_url: str | None
    valid_days: int
    granted_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    last_synced_at: datetime | None
    auto_sync_enabled: bool = True
    days_until_expiry: int | None
    needs_renewal_reminder: bool
    renewal_message: str | None
    sca: ScaChallengeResponse | None = None
    connected_accounts: list[ConnectedAccountResponse] = []
    created_at: datetime


class CrossBorderRequirementsResponse(BaseModel):
    """Supported countries, currencies, and optional country-specific requirements."""

    company_id: int
    countries: list[dict[str, str]]
    currencies: list[dict[str, Any]]
    country_requirements: dict[str, Any] | None = None
    regulatory_reporting_codes: list[dict[str, Any]] = []


class SupportedCompanyTypeResponse(BaseModel):
    """One legal entity type supported by ZTL onboarding in a Nordic country."""

    code: str
    description: str


class SupportedCompanyTypesResponse(BaseModel):
    """Supported ZTL company types for a country plus this company's eligibility."""

    company_id: int
    country_code: str
    company_types: list[SupportedCompanyTypeResponse]
    company_organisation_form: str | None = None
    company_supported: bool | None = None


class RegisterConnectedBankAccountRequest(_NoNulRequest):
    """Optional overrides when registering a discovered PSD2 account on the company."""

    label: str | None = Field(default=None, max_length=64)
    ledger_account_number: str | None = Field(default=None, max_length=32)
    is_primary: bool | None = None


class RegisterConnectedBankAccountResponse(BaseModel):
    """Result of registering (or linking) a discovered PSD2 account as a company bank account."""

    company_id: int
    created: bool
    connected_account: ConnectedAccountResponse
    bank_account_id: int
    account_number: str
    label: str
    ledger_account_number: str | None = None
    currency: str
    is_primary: bool
    iban: str | None = None
    bic: str | None = None


class ConnectedAccountEntryDetailsResponse(BaseModel):
    """Extended ASPSP transaction details fetched live for one bank entry."""

    company_id: int
    connected_account_id: int
    transaction_id: str
    status: str | None = None
    type: str | None = None
    amount: str | None = None
    currency: str
    booking_date: str | None = None
    value_date: str | None = None
    purpose_text: str | None = None
    remittance_reference: str | None = None
    remittance_unstructured: list[str] = Field(default_factory=list)
    creditor: dict[str, Any] | None = None
    debtor: dict[str, Any] | None = None
    end_to_end_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ArchivedPaymentProofResponse(BaseModel):
    """Document archive entry created from a ZTL cross-border payment proof PDF."""

    company_id: int
    instruction_id: int
    document_id: int
    title: str
    filename: str
    content_type: str
    byte_size: int
    sha256: str
    uploaded_at: datetime
    uploaded_by_user_id: int | None = None
    uploaded_by_name: str | None = None
    ztl_request_id: str | None = None


class ValidateFxPaymentRequest(_NoNulRequest):
    """Pre-flight validation request for a cross-border FX payment."""

    connected_account_id: PgId | None = None
    consent_id: PgId | None = None
    item: PaymentLinePayload


class ValidateFxPaymentResponse(BaseModel):
    """Pre-flight validation outcome for a cross-border FX payment."""

    company_id: int
    valid: bool
    errors: list[str]
    warnings: list[str]
    is_forward: bool
    ztl_request_id: str | None = None


class DeactivateSubscriptionRequest(_NoNulRequest):
    """Optional country override when cancelling a company's ZTL subscription."""

    country_code: Literal["NO", "SE", "DK"] = "NO"


class DeactivateSubscriptionResponse(BaseModel):
    """Summary of cancelling a company's ZTL subscription and revoking local consents."""

    company_id: int
    country_code: str
    organization_number: str
    remote_cancelled: bool
    onboardings_updated: int
    consents_revoked: int
    ztl_request_id: str | None = None


class ExpiringConsentSummaryResponse(BaseModel):
    """One expiring-soon or expired ZTL PSD2 bank consent needing BankID renewal."""

    consent_id: int
    bank_name: str | None = None
    bic: str | None = None
    effective_status: str
    expires_at: datetime | None = None
    days_until_expiry: int | None = None
    renewal_message: str | None = None


class OpenBankingOverviewResponse(BaseModel):
    """Single-round-trip live PSD2 bank overview (balances, consent health, and action counts)."""

    company_id: int
    configured: bool
    environment: str
    onboarding_status: str | None = None
    active_consents_count: int
    expiring_consents: list[ExpiringConsentSummaryResponse]
    connected_accounts: list[ConnectedAccountResponse]
    total_booked_nok: Decimal | None = None
    total_available_nok: Decimal | None = None
    pending_approvals_count: int
    partly_signed_count: int
    in_progress_count: int
    completed_unbooked_count: int
    unmatched_bank_lines_count: int
    fee_agreement_accepted: bool = False
    fee_agreement_required: bool = False
    unbilled_fee_total_nok: Decimal = Decimal("0.00")
    fee_billing_threshold_nok: Decimal = Decimal("100.00")


class PaymentFeeEntryResponse(BaseModel):
    """One recorded PSD2 transaction fee entry for a completed outgoing payment."""

    id: int
    instruction_id: int | None
    transaction_ref: str
    kind: Literal["domestic", "payroll", "cross_border"]
    unit_price_excl_vat: Decimal
    currency: str
    occurred_at: datetime
    invoiced_at: datetime | None
    billing_invoice_ref: str | None
    billing_period_month: str | None


class PaymentFeeStatusResponse(BaseModel):
    """PSD2 pay-per-payment fee schedule, company billing consent state, and live accrual."""

    company_id: int
    domestic_fee_nok: Decimal
    payroll_fee_nok: Decimal
    international_fee_nok: Decimal
    billing_threshold_nok: Decimal
    terms_version: str
    fee_agreement_required: bool
    accepted: bool
    accepted_at: datetime | None
    accepted_terms_version: str | None
    billing_email: str | None
    needs_reacceptance: bool
    unbilled_total_excl_vat: Decimal
    unbilled_total_incl_vat: Decimal
    unbilled_domestic_count: int
    unbilled_payroll_count: int
    unbilled_international_count: int
    remaining_to_threshold_nok: Decimal
    threshold_reached: bool
    billed_total_excl_vat: Decimal
    recent_entries: list[PaymentFeeEntryResponse]


class UpdatePaymentFeeAgreementRequest(_NoNulRequest):
    """Accept or revoke the company's pay-per-payment PSD2 fee billing agreement (human-only)."""

    accepted: bool
    terms_version: str | None = Field(default=None, max_length=32)
    billing_email: str | None = Field(default=None, max_length=320)
