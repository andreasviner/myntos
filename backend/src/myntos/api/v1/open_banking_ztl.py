"""ZTL Payment V2 Open Banking / PSD2 API endpoints and inbound webhook receiver.

Exposes the complete PSD2 partner journey under
``/api/v1/companies/{company_id}/betalinger/bankkobling/...`` plus the signed
server-to-server lifecycle webhook at ``POST /api/v1/webhooks/ztl``:

- **Discovery:** supported banks (with branches, products, and constraints),
  supported countries, currencies, country payment requirements, and regulatory
  reporting codes.
- **Onboarding:** start or resume KYC/agreement onboarding (always returning a
  fresh browser-unbound URL), poll status & signer progress, cancel onboarding,
  and initiate international-payments enablement.
- **Consent & AIS:** poll consent status (auto-discovering accounts on
  ``VALID``), revoke consent, list stored accounts, fetch real-time booked and
  available balances, and sync booked entries straight into Myntos's
  ``BankStatement`` / ``BankStatementLine`` reconciliation pipeline.
- **Payments & Payroll (human-only):** create single domestic payments, baskets
  (with bank ``maxBasketSize`` validation and partial failure isolation),
  cross-border/FX payments (with binding FX quote countdown and weekend rules),
  Norway NOK payroll (with 11:00 Oslo cutoff and automatic international split),
  or send an approved ``PaymentBatch`` directly; start separate BankID SCA
  approvals (supporting retries after abort and 2nd approvers for four-eyes
  ``PartlySigned``); refresh expired FX quotes; poll status; and cancel.
"""

from __future__ import annotations

import hmac
import json
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_psd2,
    key_post,
    key_psd2_read,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.config import get_settings
from myntos.core.error_messages_en import localize_list, localize_text, translate_error_detail
from myntos.core.i18n import current_language, is_english
from myntos.core.security import read_bounded_body
from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankOnboarding,
    BankPaymentInstruction,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import open_banking, ztl, ztl_service
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlScaChallenge,
    ZtlSupportedBank,
    verify_webhook_signature,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["betalinger"])


# --- PSU Header Extraction ------------------------------------------------------


def extract_psu(request: Request) -> PsuContext:
    """Extract live end-user IP and User-Agent truthfully for user-present ZTL calls.

    Never fabricates values or replays stored values from the database.
    """
    ip = (request.client.host if request.client and request.client.host else "").strip()
    ua = (request.headers.get("user-agent") or "").strip()
    if not ip:
        ip = "127.0.0.1"
    if not ua:
        raise InvalidOpenBankingRequestError(
            "Nettleserens User-Agent mangler. "
            "Denne bankoperasjonen må utføres fra en aktiv brukersesjon."
        )
    return PsuContext(ip_address=ip, user_agent=ua[:512])


def optional_psu(request: Request) -> PsuContext | None:
    """Return live PSU headers when a browser user-agent is present, else ``None``."""
    ip = (request.client.host if request.client and request.client.host else "").strip()
    ua = (request.headers.get("user-agent") or "").strip()
    if not ip or not ua:
        return None
    return PsuContext(ip_address=ip, user_agent=ua[:512])


# --- Schemas --------------------------------------------------------------------


class ScaChallengeResponse(BaseModel):
    """BankID / bank-app Strong Customer Authentication challenge returned by ZTL."""

    sca_type: str
    url: str | None = None
    qr_image: str | None = None
    qr_code: str | None = None
    qr_type: str | None = None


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


class StartOnboardingRequest(BaseModel):
    """Start or resume company onboarding (full AIS+PIS by default, or optional AIS-only)."""

    redirect_url: str | None = Field(default=None, min_length=8, max_length=1024)
    country_code: Literal["NO", "SE", "DK"] = "NO"
    organization_number_override: str | None = Field(default=None, max_length=16)
    ais_only: bool = False


class EnableInternationalPaymentsRequest(BaseModel):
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


class UpdateConsentAutoSyncRequest(BaseModel):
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


class SyncAccountTransactionsRequest(BaseModel):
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


class PaymentLinePayload(BaseModel):
    """One domestic or cross-border payment instruction."""

    creditor_name: str = Field(min_length=1, max_length=140)
    creditor_account: str = Field(min_length=1, max_length=34)
    amount: Decimal = Field(gt=Decimal("0.00"))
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
    supplier_invoice_id: int | None = Field(default=None, ge=1)
    mva_filing_id: int | None = Field(default=None, ge=1)


class InitiatePsd2PaymentsRequest(BaseModel):
    """Create one payment, a basket of payments, or send an approved ``PaymentBatch`` via ZTL."""

    connected_account_id: int | None = Field(default=None, ge=1)
    consent_id: int | None = Field(default=None, ge=1)
    payment_batch_id: int | None = Field(default=None, ge=1)
    items: list[PaymentLinePayload] = Field(default_factory=list, max_length=600)


class PayrollRecipientPayload(BaseModel):
    """One salary recipient for live PSD2 payroll initiation."""

    name: str = Field(min_length=1, max_length=140)
    account: str = Field(min_length=1, max_length=34)
    amount: Decimal = Field(gt=Decimal("0.00"))
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    country: str = Field(default="NO", min_length=2, max_length=2)
    bic: str | None = Field(default=None, max_length=11)
    message: str | None = Field(default=None, max_length=140)
    kid: str | None = Field(default=None, max_length=25)
    street: str | None = Field(default=None, max_length=70)
    building_number: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=35)
    post_code: str | None = Field(default=None, max_length=16)


class InitiatePsd2PayrollRequest(BaseModel):
    """Create a live PSD2 payroll (splits Norwegian NOK payroll vs international salaries)."""

    connected_account_id: int | None = Field(default=None, ge=1)
    consent_id: int | None = Field(default=None, ge=1)
    payroll_run_id: int | None = Field(default=None, ge=1)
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


class InitiatePsd2SupplierInvoicesRequest(BaseModel):
    """Initiate live PSD2 payment(s) for one or more open supplier invoices."""

    supplier_invoice_ids: list[int] = Field(min_length=1, max_length=500)
    amounts: dict[int, Decimal] = Field(default_factory=dict)
    creditor_accounts: dict[int, str] = Field(default_factory=dict)
    creditor_bics: dict[int, str] = Field(default_factory=dict)
    creditor_countries: dict[int, str] = Field(default_factory=dict)
    # Optional per-invoice plain payment message overrides (supplier_invoice_id -> message).
    # Supplying a message (or listing an invoice id in ``use_message_instead_of_kid``)
    # sends an unstructured payment message instead of OCR/KID when a recipient account
    # does not hold an active Nets OCR agreement.
    messages: dict[int, str] = Field(default_factory=dict)
    use_message_instead_of_kid: list[int] = Field(default_factory=list, max_length=500)
    due_date: date | None = None
    connected_account_id: int | None = Field(default=None, ge=1)
    consent_id: int | None = Field(default=None, ge=1)


class InitiatePsd2PayrollRunRequest(BaseModel):
    """Initiate live PSD2 salary payout (and optional forskuddstrekk) from a posted payroll run."""

    due_date: date | None = None
    include_forskuddstrekk: bool = True
    forskuddstrekk_kid: str | None = Field(default=None, max_length=25)
    forskuddstrekk_due_date: date | None = None
    connected_account_id: int | None = Field(default=None, ge=1)
    consent_id: int | None = Field(default=None, ge=1)


class InitiatePsd2PayrollRunResponse(BaseModel):
    """Response from initiating live PSD2 salary and forskuddstrekk payouts for a payroll run."""

    company_id: int
    payroll_instruction: PaymentInstructionResponse | None
    international_instructions: list[PaymentInstructionResponse]
    forskuddstrekk_instruction: PaymentInstructionResponse | None
    requires_separate_sca: bool
    timing_note: str | None
    warnings: list[str]


class InitiatePsd2MvaFilingRequest(BaseModel):
    """Initiate live PSD2 VAT payment (``VATX``) from a filed MVA return."""

    due_date: date | None = None
    amount: Decimal | None = Field(default=None, gt=Decimal("0.00"))
    connected_account_id: int | None = Field(default=None, ge=1)
    consent_id: int | None = Field(default=None, ge=1)


class InitiatePsd2TaxClaimRequest(BaseModel):
    """Initiate a live PSD2 payment (``TAXS`` / ``VATX``) for an open Skatteetaten tax claim."""

    creditor_account: str = Field(min_length=1, max_length=34)
    amount: Decimal = Field(gt=Decimal("0.00"))
    due_date: date
    kid: str | None = Field(default=None, max_length=25)
    description: str | None = Field(default=None, max_length=140)
    creditor_name: str = Field(default="Skatteetaten", min_length=1, max_length=140)
    purpose_code: Literal["TAXS", "VATX"] = "TAXS"
    connected_account_id: int | None = Field(default=None, ge=1)
    consent_id: int | None = Field(default=None, ge=1)


class ApprovePsd2InstructionsRequest(BaseModel):
    """Start BankID/SCA approval for one or more persisted PSD2 payments or payrolls."""

    instruction_ids: list[int] = Field(min_length=1, max_length=600)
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


class CancelPsd2InstructionRequest(BaseModel):
    """Request cancellation of an eligible PSD2 payment or payroll."""

    callback_url: str = Field(min_length=8, max_length=1024)
    preferred_sca_method: Literal["Redirect", "Qr"] = "Redirect"
    confirm_fx_cancellation_fee: bool = False


class CancelPsd2InstructionResponse(BaseModel):
    """Result of cancelling a live PSD2 payment or payroll."""

    company_id: int
    instruction: PaymentInstructionResponse
    cancellation_request_status: str
    sca: ScaChallengeResponse | None
    reason: str | None


class BookPsd2PaymentRequest(BaseModel):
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


class RegisterConnectedBankAccountRequest(BaseModel):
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


class ValidateFxPaymentRequest(BaseModel):
    """Pre-flight validation request for a cross-border FX payment."""

    connected_account_id: int | None = Field(default=None, ge=1)
    consent_id: int | None = Field(default=None, ge=1)
    item: PaymentLinePayload


class ValidateFxPaymentResponse(BaseModel):
    """Pre-flight validation outcome for a cross-border FX payment."""

    company_id: int
    valid: bool
    errors: list[str]
    warnings: list[str]
    is_forward: bool
    ztl_request_id: str | None = None


class DeactivateSubscriptionRequest(BaseModel):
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


class UpdatePaymentFeeAgreementRequest(BaseModel):
    """Accept or revoke the company's pay-per-payment PSD2 fee billing agreement (human-only)."""

    accepted: bool
    terms_version: str | None = Field(default=None, max_length=32)
    billing_email: str | None = Field(default=None, max_length=320)


# --- Response Serializers -------------------------------------------------------


def _sca_response(sca: ZtlScaChallenge | None) -> ScaChallengeResponse | None:
    if sca is None:
        return None
    return ScaChallengeResponse(
        sca_type=sca.sca_type,
        url=sca.url,
        qr_image=sca.qr_image,
        qr_code=sca.qr_code,
        qr_type=sca.qr_type,
    )


def _constraint_response(c: ztl.ZtlBankConstraint | None) -> BankConstraintResponse | None:
    if c is None:
        return None
    return BankConstraintResponse(
        max_basket_size=c.max_basket_size,
        max_information_field_length=c.max_information_field_length,
        max_unstructured_remittance_length=c.max_unstructured_remittance_length,
        cancel_sca_required=c.cancel_sca_required,
        valid_characters_pattern=c.valid_characters_pattern,
        ais_max_date_range_months=c.ais_max_date_range_months,
        ais_max_date_range_note=(
            localize_text(c.ais_max_date_range_note) if c.ais_max_date_range_note else None
        ),
        max_bulk_size=c.max_bulk_size,
    )


def _bank_response(bank: ZtlSupportedBank) -> SupportedBankResponse:
    return SupportedBankResponse(
        bic=bank.bic,
        country_code=bank.country_code,
        name=bank.name,
        supported_products=list(bank.supported_products),
        constraints=_constraint_response(bank.constraints),
        platform=bank.platform,
        bank_alliance=bank.bank_alliance,
        branches=[
            BankBranchResponse(
                name=b.name,
                branch=b.branch,
                constraints=_constraint_response(b.constraints),
            )
            for b in bank.branches
        ],
    )


def onboarding_response(row: BankOnboarding) -> BankOnboardingResponse:
    default_signer = "Signatory" if is_english() else "Signatar"
    signers = [
        OnboardingSignerResponse(
            name=str(s.get("name") or default_signer),
            status=str(s.get("status") or "Unsigned"),
            signing_url=str(s["signing_url"]) if s.get("signing_url") else None,
            signed_time=str(s["signed_time"]) if s.get("signed_time") else None,
        )
        for s in (row.signers_json or [])
        if isinstance(s, dict)
    ]
    return BankOnboardingResponse(
        id=row.id,
        company_id=row.company_id,
        provider=row.provider,
        ais_only=bool(row.ais_only),
        country_code=row.country_code,
        organization_number=row.organization_number,
        external_onboarding_id=row.external_onboarding_id,
        status=row.status,
        signing_status=row.signing_status,
        signers=signers,
        onboarding_url=row.onboarding_url,
        international_payments_status=row.international_payments_status,
        international_payments_url=row.international_payments_url,
        last_ztl_request_id=row.last_ztl_request_id,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def connected_account_response(row: BankConnectedAccount) -> ConnectedAccountResponse:
    company_ba = row.__dict__.get("company_bank_account")
    consent = row.__dict__.get("consent")
    return ConnectedAccountResponse(
        id=row.id,
        company_id=row.company_id,
        consent_id=row.consent_id,
        company_bank_account_id=row.company_bank_account_id,
        company_bank_account=company_ba.account if company_ba is not None else None,
        provider=row.provider,
        external_account_id=row.external_account_id,
        name=row.name,
        bic=row.bic,
        bban=row.bban,
        iban=row.iban,
        country=row.country,
        account_type=row.account_type,
        currency=row.currency,
        owner_name=row.owner_name,
        booked_balance=row.booked_balance,
        available_balance=row.available_balance,
        balance_currency=row.balance_currency,
        balance_fetched_at=row.balance_fetched_at,
        last_synced_at=row.last_synced_at,
        last_auto_sync_at=row.last_auto_sync_at,
        consent_status=consent.status if consent is not None else None,
    )


def instruction_response(row: BankPaymentInstruction) -> PaymentInstructionResponse:
    return PaymentInstructionResponse(
        id=row.id,
        company_id=row.company_id,
        provider=row.provider,
        kind=row.kind,
        basket_group_id=row.basket_group_id,
        payment_batch_id=row.payment_batch_id,
        consent_id=row.consent_id,
        connected_account_id=row.connected_account_id,
        payroll_run_id=row.payroll_run_id,
        supplier_invoice_id=row.supplier_invoice_id,
        mva_filing_id=row.mva_filing_id,
        settled_transaction_pk=row.settled_transaction_pk,
        external_payment_id=row.external_payment_id,
        external_approval_id=row.external_approval_id,
        end_to_end_id=row.end_to_end_id,
        source_account=row.source_account,
        source_currency=row.source_currency,
        creditor_name=row.creditor_name,
        creditor_account=row.creditor_account,
        creditor_bic=row.creditor_bic,
        creditor_country=row.creditor_country,
        amount=row.amount,
        currency=row.currency,
        due_date=row.due_date,
        remittance_type=row.remittance_type,
        kid=row.kid,
        message=localize_text(row.message) if row.message else None,
        purpose_code=row.purpose_code,
        cost_amount=row.cost_amount,
        cost_currency=row.cost_currency,
        exchange_rate=row.exchange_rate,
        quote_expires_at=row.quote_expires_at,
        is_forward=row.is_forward,
        fx_terms_accepted=row.fx_terms_accepted,
        insufficient_balance_warned=row.insufficient_balance_warned,
        status=row.status,
        status_reason=row.status_reason,
        status_reason_text=(
            localize_text(row.status_reason_text) if row.status_reason_text else None
        ),
        approval_status=row.approval_status,
        approval_url=row.approval_url,
        cancellation_status=row.cancellation_status,
        cancellation_url=row.cancellation_url,
        payroll_transactions=row.payroll_transactions_json,
        error_code=row.error_code,
        error_detail=localize_text(row.error_detail) if row.error_detail else None,
        last_ztl_request_id=row.last_ztl_request_id,
        last_status_at=row.last_status_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def consent_detail_response(
    consent: BankConsent,
    health: open_banking.ConsentHealth,
    *,
    sca: ZtlScaChallenge | None = None,
) -> ConsentDetailResponse:
    connected = consent.__dict__.get("connected_accounts") or []
    return ConsentDetailResponse(
        id=consent.id,
        company_id=consent.company_id,
        provider=consent.provider,
        bic=consent.bic,
        bank_name=consent.bank_name,
        bank_branch=consent.bank_branch,
        usage=consent.usage,
        provider_status=consent.provider_status,
        sca_type=consent.sca_type,
        external_consent_id=consent.external_consent_id,
        status=consent.status,
        effective_status=health.effective_status,
        consent_url=consent.consent_url,
        valid_days=consent.valid_days,
        granted_at=consent.granted_at,
        expires_at=consent.expires_at,
        revoked_at=consent.revoked_at,
        last_synced_at=consent.last_synced_at,
        auto_sync_enabled=consent.auto_sync_enabled,
        days_until_expiry=health.days_until_expiry,
        needs_renewal_reminder=health.needs_renewal_reminder,
        renewal_message=(localize_text(health.renewal_message) if health.renewal_message else None),
        sca=_sca_response(sca),
        connected_accounts=[connected_account_response(a) for a in connected],
        created_at=consent.created_at,
    )


def _fee_status_response(
    company_id: int, status_obj: ztl_service.PaymentFeeStatus
) -> PaymentFeeStatusResponse:
    return PaymentFeeStatusResponse(
        company_id=company_id,
        domestic_fee_nok=status_obj.domestic_fee_nok,
        payroll_fee_nok=status_obj.payroll_fee_nok,
        international_fee_nok=status_obj.international_fee_nok,
        billing_threshold_nok=status_obj.billing_threshold_nok,
        terms_version=status_obj.terms_version,
        fee_agreement_required=status_obj.fee_agreement_required,
        accepted=status_obj.accepted,
        accepted_at=status_obj.accepted_at,
        accepted_terms_version=status_obj.accepted_terms_version,
        billing_email=status_obj.billing_email,
        needs_reacceptance=status_obj.needs_reacceptance,
        unbilled_total_excl_vat=status_obj.unbilled_total_excl_vat,
        unbilled_total_incl_vat=status_obj.unbilled_total_incl_vat,
        unbilled_domestic_count=status_obj.unbilled_domestic_count,
        unbilled_payroll_count=status_obj.unbilled_payroll_count,
        unbilled_international_count=status_obj.unbilled_international_count,
        remaining_to_threshold_nok=status_obj.remaining_to_threshold_nok,
        threshold_reached=status_obj.threshold_reached,
        billed_total_excl_vat=status_obj.billed_total_excl_vat,
        recent_entries=[
            PaymentFeeEntryResponse(
                id=entry.id,
                instruction_id=entry.instruction_id,
                transaction_ref=entry.transaction_ref,
                kind=entry.kind,
                unit_price_excl_vat=entry.unit_price_excl_vat,
                currency=entry.currency,
                occurred_at=entry.occurred_at,
                invoiced_at=entry.invoiced_at,
                billing_invoice_ref=entry.billing_invoice_ref,
                billing_period_month=entry.billing_period_month,
            )
            for entry in status_obj.recent_entries
        ],
    )


# --- Overview & Discovery Routes ------------------------------------------------


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/oversikt",
    summary="Single-round-trip live PSD2 bank overview (balances, consent alerts, payment counts)",
    openapi_extra=key_psd2_read("se bankoversikt og saldoer fra Open Banking (PSD2)"),
)
async def get_open_banking_overview(
    context: CurrentCompany,
    db: DbSession,
) -> OpenBankingOverviewResponse:
    """Return a fast, database-only overview of the company's live PSD2 bank connection
    («bankkobling oversikt») suitable for dashboard rendering without making any external
    network calls.

    Includes active connected accounts and exact NOK booked/available totals
    (``total_booked_nok``, ``total_available_nok``), expiring or expired ZTL bank consents
    needing BankID renewal (``expiring_consents``), outgoing payment counts split into
    ``Unsigned`` (``pending_approvals_count``), four-eyes ``PartlySigned`` awaiting a second
    BankID signature (``partly_signed_count``), in-flight bank processing
    (``in_progress_count``), completed payments ready for 1-click ledger booking
    (``completed_unbooked_count``), and unmatched bank lines on linked accounts
    (``unmatched_bank_lines_count``).

    Read-only; open to every role with ``ledger:read`` (including ``revisor`` and ``viewer``)
    and ``read`` agent keys.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    overview = await ztl_service.get_open_banking_overview(db, company=context.company)
    return OpenBankingOverviewResponse(
        company_id=context.company.id,
        configured=overview.configured,
        environment=overview.environment,
        onboarding_status=overview.onboarding_status,
        active_consents_count=overview.active_consents_count,
        expiring_consents=[
            ExpiringConsentSummaryResponse(
                consent_id=c.consent_id,
                bank_name=c.bank_name,
                bic=c.bic,
                effective_status=c.effective_status,
                expires_at=c.expires_at,
                days_until_expiry=c.days_until_expiry,
                renewal_message=localize_text(c.renewal_message) if c.renewal_message else None,
            )
            for c in overview.expiring_consents
        ],
        connected_accounts=[connected_account_response(a) for a in overview.connected_accounts],
        total_booked_nok=overview.total_booked_nok,
        total_available_nok=overview.total_available_nok,
        pending_approvals_count=overview.pending_approvals_count,
        partly_signed_count=overview.partly_signed_count,
        in_progress_count=overview.in_progress_count,
        completed_unbooked_count=overview.completed_unbooked_count,
        unmatched_bank_lines_count=overview.unmatched_bank_lines_count,
        fee_agreement_accepted=overview.fee_agreement_accepted,
        fee_agreement_required=overview.fee_agreement_required,
        unbilled_fee_total_nok=overview.unbilled_fee_total_nok,
        fee_billing_threshold_nok=overview.fee_billing_threshold_nok,
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/gebyr",
    summary="Inspect PSD2 pay-per-payment fee schedule, consent status, and accrued unbilled fees",
    openapi_extra=KEY_READ,
)
async def get_payment_fee_status(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    grense: Annotated[int, Query(ge=0, le=200)] = 50,
) -> PaymentFeeStatusResponse:
    """Return the active pay-per-payment PSD2 fee rates (NOK excl. VAT: 2.50 kr domestic,
    5.00 kr domestic payroll transaction, 0 kr international), monthly 100 kr invoicing
    threshold, this company's billing consent state, live accrued unbilled totals, and recent
    completed fee entries.

    Read-only; open to every role with ``ledger:read`` and ``read`` agent keys.
    Agent keys without PSD2 bank-data access receive the fee schedule and aggregate
    agreement state with per-payment ``recent_entries`` and ``billing_email`` redacted.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    allow_psd2 = can_see_psd2(request, context)
    fee_status = await ztl_service.get_payment_fee_status(
        db, company=context.company, limit=grense if allow_psd2 else 0
    )
    response = _fee_status_response(context.company.id, fee_status)
    if not allow_psd2:
        response.billing_email = None
        response.recent_entries = []
    return response


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/gebyravtale",
    summary="Accept or revoke the PSD2 pay-per-payment fee billing agreement (human-only)",
)
async def update_payment_fee_agreement(
    payload: UpdatePaymentFeeAgreementRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PaymentFeeStatusResponse:
    """Record or revoke explicit human billing consent for pay-per-payment PSD2 transaction
    fees before initiating or approving outgoing live PSD2 payments.

    **Strictly human-only (never open to agent or integration keys):** entering into or
    revoking a commercial fee agreement requires an active paid subscription and a signed-in
    owner with ``billing:manage`` permission. Pass ``accepted: true`` together with the current
    ``terms_version`` (from ``GET .../bankkobling/gebyr``) and optional ``billing_email`` to
    accept, or ``accepted: false`` to revoke.
    """
    require_permission(context.membership.role, Permission.BILLING_MANAGE)
    if payload.accepted:
        fee_status = await ztl_service.accept_payment_fee_agreement(
            db,
            company=context.company,
            user_id=user.id,
            terms_version=payload.terms_version or "",
            billing_email=payload.billing_email,
        )
    else:
        fee_status = await ztl_service.revoke_payment_fee_agreement(
            db,
            company=context.company,
        )
    return _fee_status_response(context.company.id, fee_status)


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/banker",
    summary="List supported Nordic banks, branches, products, and constraints from ZTL",
    openapi_extra=KEY_READ,
)
async def list_supported_banks(
    context: CurrentCompany,
    land: Annotated[Literal["NO", "SE", "DK"], Query()] = "NO",
) -> list[SupportedBankResponse]:
    """Fetch runtime bank capabilities and constraints from ZTL Payment V2 for ``NO``, ``SE``,
    or ``DK``.

    Returns each bank's BIC, display name, enabled PSD2 products (``ACCOUNT_SERVICE``,
    ``PAYMENT_DOMESTIC``, ``PAYMENT_INTERNATIONAL``, ``PAYROLL``), optional selectable
    branches (such as Danske Bank Business eBanking vs District), and exact limits
    (``max_basket_size``, ``ais_max_date_range_months``, ``cancel_sca_required``).
    Refusals: 503 ``open_banking_not_configured``; 502 ``open_banking_remote``. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    banks = await ZTL_CLIENT.list_supported_banks(land)
    return [_bank_response(b) for b in banks]


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/valuta-krav",
    summary="List supported cross-border countries, currencies, and payment requirements from ZTL",
    openapi_extra=KEY_READ,
)
async def get_cross_border_requirements(
    context: CurrentCompany,
    mottakerland: Annotated[str | None, Query(min_length=2, max_length=2)] = None,
) -> CrossBorderRequirementsResponse:
    """Return supported cross-border destination countries, supported currencies (including
    forward limits), and when ``mottakerland`` (ISO 3166-1 alpha-2, e.g. ``DE``, ``SE``,
    ``US``) is given, that country's exact account format requirements and Norwegian
    regulatory reporting codes.

    Refusals: 503 ``open_banking_not_configured``; 502 ``open_banking_remote``. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    countries = await ZTL_CLIENT.list_countries()
    currencies = await ZTL_CLIENT.list_currencies()
    req_data: dict[str, Any] | None = None
    reg_codes: list[dict[str, Any]] = []
    if mottakerland:
        req_data = await ZTL_CLIENT.get_country_payment_requirements(mottakerland.upper())
        try:
            reg_codes = await ZTL_CLIENT.list_regulatory_reporting_codes("NO")
        except Exception:
            reg_codes = []
    return CrossBorderRequirementsResponse(
        company_id=context.company.id,
        countries=countries,
        currencies=currencies,
        country_requirements=req_data,
        regulatory_reporting_codes=reg_codes,
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/selskapstyper",
    summary="List ZTL-supported company legal forms and check company eligibility",
    openapi_extra=KEY_READ,
)
async def list_supported_company_types(
    context: CurrentCompany,
    land: Annotated[Literal["NO", "SE", "DK"], Query()] = "NO",
) -> SupportedCompanyTypesResponse:
    """Fetch legal entity types supported by ZTL onboarding for ``NO``, ``SE``, or ``DK``,
    together with this company's registered ``organisation_form`` and whether it is supported.

    Refusals: 503 ``open_banking_not_configured``; 502 ``open_banking_remote``.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    info = await ztl_service.get_supported_company_types(
        company=context.company,
        country_code=land,
    )
    return SupportedCompanyTypesResponse(
        company_id=context.company.id,
        country_code=info.country_code,
        company_types=[
            SupportedCompanyTypeResponse(
                code=item.code,
                description=item.description,
            )
            for item in info.company_types
        ],
        company_organisation_form=info.company_organisation_form,
        company_supported=info.company_supported,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/valuta/valider",
    summary="Validate a cross-border FX payment against cutoff rules and ZTL before initiation",
    openapi_extra=KEY_PREVIEW,
)
async def validate_cross_border_payment(
    payload: ValidateFxPaymentRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ValidateFxPaymentResponse:
    """Run a side-effect-free pre-flight validation of a cross-border/FX payment against
    Myntos cutoff rules and ZTL's ``POST /api/fx/payments/validate`` endpoint before initiating
    a live payment.

    Returns ``valid=true`` with any FX forward/cutoff warnings, or ``valid=false`` with
    Norwegian (or English when requested) field-level error explanations. Returns 404
    ``open_banking_not_found`` if ``connected_account_id`` or ``consent_id`` belongs to
    another company. Refusals: 404 ``open_banking_not_found``; 422
    ``invalid_open_banking_request``; 503 ``open_banking_not_configured``. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    allow_psd2 = can_see_psd2(request, context)
    if not allow_psd2 and (
        payload.connected_account_id is not None or payload.consent_id is not None
    ):
        from myntos.domain.identity.errors import PermissionDeniedError

        raise PermissionDeniedError("Nøkkelen har ikke tilgang til PSD2-kontoer eller samtykker.")
    item = payload.item
    res = await ztl_service.validate_cross_border_payment_preflight(
        db,
        company=context.company,
        item=ztl_service.PaymentLineInput(
            creditor_name=item.creditor_name,
            creditor_account=item.creditor_account,
            amount=item.amount,
            due_date=item.due_date,
            currency=item.currency,
            creditor_country=item.creditor_country,
            creditor_bic=item.creditor_bic,
            kid=item.kid,
            message=item.message,
            purpose_code=item.purpose_code,
            creditor_street=item.creditor_street,
            creditor_building_number=item.creditor_building_number,
            creditor_city=item.creditor_city,
            creditor_post_code=item.creditor_post_code,
            clearing_code=item.clearing_code,
            regulatory_reporting_code=item.regulatory_reporting_code,
            regulatory_reporting_info=item.regulatory_reporting_info,
        ),
        connected_account_id=payload.connected_account_id if allow_psd2 else None,
        consent_id=payload.consent_id if allow_psd2 else None,
        allow_psd2_account_lookup=allow_psd2,
    )
    lang = current_language()
    return ValidateFxPaymentResponse(
        company_id=context.company.id,
        valid=res.valid,
        errors=localize_list(res.errors, language=lang),
        warnings=localize_list(res.warnings, language=lang),
        is_forward=res.is_forward,
        ztl_request_id=res.ztl_request_id,
    )


# --- Onboarding Routes ----------------------------------------------------------


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/onboarding",
    summary="Read or refresh company PSD2 onboarding status and signer progress",
    openapi_extra=key_psd2_read("se status for bankkobling (PSD2-onboarding)"),
)
async def get_open_banking_onboarding(
    context: CurrentCompany,
    db: DbSession,
    oppdater: Annotated[bool, Query()] = False,
) -> BankOnboardingResponse | None:
    """Return the company's latest ZTL onboarding record (KYC and agreement signing status,
    plus non-sensitive signer progress). Pass ``oppdater=true`` to poll ZTL live for updated
    status (``Created``, ``AwaitingCustomerAction``, ``Processing``, ``ManualHandling``,
    ``Accepted``, or ``Rejected``).

    Returns ``null`` when onboarding has not been started yet. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = (
        await ztl_service.refresh_onboarding_status(db, company=context.company)
        if oppdater
        else await ztl_service.get_latest_onboarding(db, company=context.company)
    )
    return onboarding_response(row) if row is not None else None


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/onboarding",
    status_code=status.HTTP_201_CREATED,
    summary="Start or resume ZTL company onboarding (human-only)",
)
async def start_open_banking_onboarding(
    payload: StartOnboardingRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> BankOnboardingResponse:
    """Initiate a new ZTL company onboarding or resume an in-progress onboarding with a fresh
    browser-unbound signing URL.

    **Strictly human-only (no agent/integration keys):** onboarding enters a legal agreement
    with the bank aggregator and requires BankID signing by authorized company signatories.
    In production, requires a paid subscription plan (403 ``open_banking_plan_required``).
    Refusals: 403 ``open_banking_plan_required``; 422 ``invalid_open_banking_request``;
    503 ``open_banking_not_configured``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ztl_service.start_or_resume_onboarding(
        db,
        company=context.company,
        redirect_url=payload.redirect_url,
        country_code=payload.country_code,
        organization_number_override=payload.organization_number_override,
        ais_only=payload.ais_only,
        user_id=user.id,
    )
    return onboarding_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/onboarding/avbryt",
    summary="Cancel an active ZTL company onboarding so a fresh flow can start (human-only)",
)
async def cancel_open_banking_onboarding(
    context: CurrentCompany,
    db: DbSession,
) -> BankOnboardingResponse:
    """Irreversibly cancel an in-progress ZTL onboarding (``Created`` or
    ``AwaitingCustomerAction``) and refresh its status to ``Rejected`` so the company can
    start a brand-new onboarding if desired.

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_conflict``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ztl_service.cancel_company_onboarding(db, company=context.company)
    return onboarding_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/onboarding/utland",
    summary="Start international payments enablement for an onboarded company (human-only)",
)
async def enable_open_banking_international_payments(
    payload: EnableInternationalPaymentsRequest,
    context: CurrentCompany,
    db: DbSession,
) -> BankOnboardingResponse:
    """Initiate ZTL's KYC enablement flow for international / cross-border payments for a
    company whose main onboarding is already ``Accepted``.

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 409 ``open_banking_onboarding_required``.
    Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ztl_service.start_international_payments_enablement(
        db, company=context.company, redirect_url=payload.redirect_url
    )
    return onboarding_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/abonnement/avslutt",
    summary="Cancel the company's ZTL subscription and revoke local consents (human-only)",
)
async def deactivate_open_banking_subscription(
    context: CurrentCompany,
    db: DbSession,
    payload: DeactivateSubscriptionRequest | None = None,
) -> DeactivateSubscriptionResponse:
    """Cancel this company's active ZTL subscription (``PATCH /api/companies/subscription/cancel``)
    to stop per-company billing, mark local ZTL onboardings ``Cancelled``, and revoke all
    active/pending local ZTL consents.

    **Strictly human-only (no agent/integration keys):** cancelling an organization-level
    banking subscription and revoking live bank access is an owner/admin security and billing
    action. Tolerates 404 from ZTL if no remote subscription is currently active. Needs
    ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or DeactivateSubscriptionRequest()
    res = await ztl_service.deactivate_company_subscription(
        db,
        company=context.company,
        country_code=body.country_code,
    )
    return DeactivateSubscriptionResponse(
        company_id=context.company.id,
        country_code=res.country_code,
        organization_number=res.organization_number,
        remote_cancelled=res.remote_cancelled,
        onboardings_updated=res.onboardings_updated,
        consents_revoked=res.consents_revoked,
        ztl_request_id=res.ztl_request_id,
    )


# --- Consent & AIS Account Routes -----------------------------------------------


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}",
    summary="Poll and refresh live PSD2 bank consent status and discover authorized accounts",
    openapi_extra=key_psd2_read("se status og kontoer for PSD2-banksamtykke"),
)
async def get_open_banking_consent(
    consent_id: int,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    oppdater: Annotated[bool, Query()] = True,
) -> ConsentDetailResponse:
    """Return one PSD2 bank consent scoped to this company, optionally polling ZTL live
    (default ``oppdater=true``). As soon as ZTL reports ``VALID``, Myntos automatically calls
    ``GET /api/v2/accounts`` and persists the bank-assigned account IDs.

    Returns 404 ``open_banking_not_found`` for a consent belonging to another company.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    if oppdater:
        consent, health, sca = await ztl_service.refresh_consent_status(
            db,
            company=context.company,
            consent_id=consent_id,
            psu=optional_psu(request),
        )
    else:
        consent = await ztl_service.get_company_consent(
            db, company=context.company, consent_id=consent_id
        )
        health = open_banking.evaluate_consent_health(
            consent, has_connected_accounts=bool(consent.connected_accounts)
        )
        sca = None
    return consent_detail_response(consent, health, sca=sca)


@router.patch(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}/autosynk",
    summary="Toggle automatic unattended PSD2 bank transaction sync for a consent",
    openapi_extra=key_write(
        "endre automatisk banksynkronisering for PSD2-samtykke",
        psd2=True,
    ),
)
async def update_open_banking_consent_auto_sync(
    consent_id: int,
    payload: UpdateConsentAutoSyncRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ConsentDetailResponse:
    """Enable or disable unattended background AIS transaction and balance synchronization
    (``auto_sync_enabled``) for one PSD2 bank consent on this company.

    Disabling auto-sync pauses background sweeps without revoking the BankID consent at the
    bank, so manual sync and payment initiation continue to work. When enabled, unattended
    background sweeps run on Oslo wall-clock slots (default twice daily at ``00:15`` and
    ``12:15`` ``Europe/Oslo``, staying comfortably within PSD2 RTS Art. 36(5)'s limit of at
    most 4 unattended AIS accesses per 24 hours per account). Returns 404
    ``open_banking_not_found`` for a consent belonging to another company. Needs
    ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    consent, health = await ztl_service.set_consent_auto_sync(
        db,
        company=context.company,
        consent_id=consent_id,
        auto_sync_enabled=payload.auto_sync_enabled,
    )
    return consent_detail_response(consent, health)


@router.delete(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}",
    summary="Revoke a PSD2 bank consent at the bank (human-only)",
)
async def revoke_open_banking_consent(
    consent_id: int,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ConsentDetailResponse:
    """Revoke a PSD2 bank consent at ZTL and mark it ``tilbakekalt`` in Myntos.

    **Strictly human-only (no agent/integration keys):** disconnecting live bank access is an
    organization security action. Refusals: 404 ``open_banking_not_found``.
    Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    consent, health = await ztl_service.revoke_company_consent(
        db,
        company=context.company,
        consent_id=consent_id,
        psu=extract_psu(request),
    )
    return consent_detail_response(consent, health)


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/kontoer",
    summary="List authorized PSD2 bank accounts for this company",
    openapi_extra=key_psd2_read("se tilkoblede bankkontoer og saldoer (PSD2)"),
)
async def list_open_banking_accounts(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    oppdater: Annotated[bool, Query()] = False,
) -> list[ConnectedAccountResponse]:
    """List every bank-assigned AIS account discovered under this company's PSD2 consents.
    Pass ``oppdater=true`` to refresh accounts live from ZTL across all active consents.

    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    if oppdater:
        consents = await open_banking.list_company_consents(db, company=context.company)
        psu = optional_psu(request)
        for consent, _ in consents:
            if (
                consent.provider == "ztl"
                and consent.status in ztl_service.ACTIVE_CONSENT_STATUSES
                and consent.external_consent_id
            ):
                await ztl_service.refresh_consent_accounts(
                    db, company=context.company, consent=consent, psu=psu
                )
    rows = await ztl_service.list_connected_accounts(db, company=context.company)
    return [connected_account_response(r) for r in rows]


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/saldo",
    summary="Fetch real-time booked and available bank account balance from ZTL",
    openapi_extra=key_psd2_read("hente sanntidssaldo fra banken (PSD2)"),
)
async def get_open_banking_account_balance(
    connected_account_id: int,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ConnectedAccountResponse:
    """Query the bank live via ZTL for the account's current ``booked_balance`` and
    ``available_balance`` (kept distinct per PSD2 rules) and store the latest snapshot.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_consent_required``;
    502 ``open_banking_remote``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await ztl_service.fetch_connected_account_balance(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
        psu=optional_psu(request),
    )
    return connected_account_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/registrer-bankkonto",
    summary="Register a discovered PSD2 bank account on the company in one click (human-only)",
)
async def register_connected_bank_account(
    connected_account_id: int,
    context: CurrentCompany,
    db: DbSession,
    payload: RegisterConnectedBankAccountRequest | None = None,
) -> RegisterConnectedBankAccountResponse:
    """Create (or idempotently link an existing) ``CompanyBankAccount`` from a discovered PSD2
    bank account, automatically suggesting an active balance-sheet GL account (``1920``,
    ``1921``, ``1925`` for foreign currency, or ``2390`` for overdraft/credit accounts) when
    ``ledger_account_number`` is omitted.

    **Strictly human-only (no agent/integration keys):** adding or changing the company's
    registered bank accounts is reserved for humans (agents-and-api rule 5) because bank
    account numbers are printed on invoices and control where customer payments go.
    Refusals: 404 ``open_banking_not_found`` or ``account_not_found``; 422
    ``invalid_open_banking_request`` or ``invalid_bank_statement``. Needs
    ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or RegisterConnectedBankAccountRequest()
    (
        acct,
        bank_account,
        created,
    ) = await ztl_service.register_connected_account_as_company_bank_account(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
        label=body.label,
        ledger_account_number=body.ledger_account_number,
        is_primary=body.is_primary,
    )
    return RegisterConnectedBankAccountResponse(
        company_id=context.company.id,
        created=created,
        connected_account=connected_account_response(acct),
        bank_account_id=bank_account.id,
        account_number=bank_account.account,
        label=bank_account.label,
        ledger_account_number=bank_account.ledger_account_number,
        currency=bank_account.currency,
        is_primary=bank_account.is_primary,
        iban=bank_account.iban,
        bic=bank_account.bic,
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/transaksjoner/{transaction_id}/detaljer",
    summary="Fetch extended live ASPSP details for one bank transaction on a connected account",
    openapi_extra=key_psd2_read("se detaljer om en banktransaksjon (PSD2)"),
)
async def get_open_banking_entry_details(
    connected_account_id: int,
    transaction_id: str,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ConnectedAccountEntryDetailsResponse:
    """Query the bank live via ZTL
    ``GET /api/v2/accounts/{accountId}/entries/{transactionId}/details``
    for extended remittance, counterparty, and value-date details on one transaction.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_consent_required``;
    422 ``invalid_open_banking_request``; 502 ``open_banking_remote``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    data = await ztl_service.fetch_connected_account_entry_details(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
        transaction_id=transaction_id,
        psu=optional_psu(request),
    )
    return ConnectedAccountEntryDetailsResponse(
        company_id=context.company.id,
        connected_account_id=data["connected_account_id"],
        transaction_id=data["transaction_id"],
        status=data["status"],
        type=data["type"],
        amount=data["amount"],
        currency=data["currency"],
        booking_date=data["booking_date"],
        value_date=data["value_date"],
        purpose_text=data["purpose_text"],
        remittance_reference=data["remittance_reference"],
        remittance_unstructured=data["remittance_unstructured"],
        creditor=data["creditor"],
        debtor=data["debtor"],
        end_to_end_id=data["end_to_end_id"],
        details=data["details"],
    )


async def _schedule_queued_bank_webhooks(
    db: DbSession,
    request: Request,
    background: BackgroundTasks,
) -> None:
    """Commit and dispatch any outbound bank webhooks queued inside ``db.info``."""
    queued = db.info.pop("ztl_outbound_webhook_delivery_ids", [])
    if not isinstance(queued, list) or not queued:
        return
    delivery_ids = [int(item) for item in queued]
    await db.commit()
    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.api.v1.webhooks import get_webhook_transport

    sessions_provider = request.app.dependency_overrides.get(
        get_import_sessions, get_import_sessions
    )
    transport_provider = request.app.dependency_overrides.get(
        get_webhook_transport, get_webhook_transport
    )
    background.add_task(
        webhook_service.deliver_queued_by_ids,
        sessions_provider(),
        delivery_ids,
        transport=transport_provider(),
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser",
    summary="Sync booked bank transactions from ZTL directly into Myntos bank reconciliation",
    openapi_extra=key_post(
        "synkronisere banktransaksjoner fra Open Banking (PSD2)",
        psd2=True,
    ),
)
async def sync_open_banking_account_transactions(
    connected_account_id: int,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: SyncAccountTransactionsRequest | None = None,
) -> SyncAccountTransactionsResponse:
    """Pull booked transactions over ``[from_date, to_date]`` from ZTL and import them straight
    into Myntos's ``bank_statement_line`` table using the exact same deduplication keys as
    manual ``camt.053`` uploads (never duplicating existing lines). Archives the raw synced
    JSON snapshot in document storage as primary documentation (bokføringsloven § 13).

    Automatically settles unmatched NOK bank lines that unambiguously match a single open NOK
    customer invoice (``1500``) or supplier invoice (``2400``) on both KID and exact remaining
    amount (with zero competing unmatched bank vouchers, no prior reversal on that invoice, and
    an open period/financial year), reporting ``auto_settled_invoices_count`` and
    ``auto_settled_supplier_invoices_count``.

    Respects the bank's ``aisMaxDateRangeMonths`` (and extended historical window immediately
    after a fresh BankID consent). Requires the bank account to be registered on the company
    under ``/organisasjon/#selskap`` (422 ``unknown_statement_account`` otherwise).
    Refusals: 403 ``open_banking_plan_required``; 404 ``open_banking_not_found``; 409
    ``open_banking_consent_required``; 422 ``unknown_statement_account``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or SyncAccountTransactionsRequest()
    res = await ztl_service.sync_connected_account_transactions(
        db,
        storage,
        company=context.company,
        connected_account_id=connected_account_id,
        from_date=body.from_date,
        to_date=body.to_date,
        psu=optional_psu(request),
        user_id=user.id,
    )
    response = SyncAccountTransactionsResponse(
        company_id=context.company.id,
        connected_account=connected_account_response(res.connected_account),
        statement_id=res.statement_id,
        from_date=res.from_date,
        to_date=res.to_date,
        lines_new=res.lines_new,
        lines_known=res.lines_known,
        skipped_unbooked=res.skipped_unbooked,
        booked_balance=res.booked_balance,
        available_balance=res.available_balance,
        balance_currency=res.balance_currency,
        ais_max_date_range_months=res.ais_max_date_range_months,
        ais_max_date_range_note=(
            localize_text(res.ais_max_date_range_note) if res.ais_max_date_range_note else None
        ),
        auto_settled_invoices_count=res.auto_settled_invoices_count,
        auto_settled_supplier_invoices_count=res.auto_settled_supplier_invoices_count,
    )
    await _schedule_queued_bank_webhooks(db, request, background)
    return response


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/synkroniser-alle",
    summary="Sync booked PSD2 transactions for all active linked bank accounts on this company",
    openapi_extra=key_post(
        "synkronisere alle tilkoblede bankkontoer fra Open Banking (PSD2)",
        psd2=True,
    ),
)
async def sync_all_open_banking_accounts(
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: SyncAccountTransactionsRequest | None = None,
) -> SyncAllAccountsResponse:
    """Sync booked PSD2 transactions and real-time balances for every active connected bank
    account on this company that is linked to a registered ``CompanyBankAccount``.

    Each account is synced inside an isolated savepoint so an unlinked account or temporary
    bank error on one account never aborts syncing of the remaining accounts. Unambiguous NOK
    exact-KID and exact-amount bank lines automatically settle open customer invoices (``1500``)
    and supplier invoices (``2400``). Returns per-account results plus totals
    (``accounts_synced``, ``accounts_skipped``, ``accounts_failed``, ``total_lines_new``,
    ``total_lines_known``, ``kid_invoice_matches_count``, ``auto_settled_invoices_count``,
    and ``auto_settled_supplier_invoices_count``).

    Refusals: 403 ``open_banking_plan_required``; 422 ``invalid_open_banking_request``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or SyncAccountTransactionsRequest()
    res = await ztl_service.sync_all_company_accounts(
        db,
        storage,
        company=context.company,
        from_date=body.from_date,
        to_date=body.to_date,
        only_if_stale_minutes=body.only_if_stale_minutes,
        psu=optional_psu(request),
        user_id=user.id,
    )
    lang = current_language()
    response = SyncAllAccountsResponse(
        company_id=context.company.id,
        accounts_synced=res.accounts_synced,
        accounts_skipped=res.accounts_skipped,
        accounts_failed=res.accounts_failed,
        total_lines_new=res.total_lines_new,
        total_lines_known=res.total_lines_known,
        kid_invoice_matches_count=res.kid_invoice_matches_count,
        auto_settled_invoices_count=res.auto_settled_invoices_count,
        auto_settled_supplier_invoices_count=res.auto_settled_supplier_invoices_count,
        results=[
            SyncAllAccountItemResponse(
                connected_account_id=item.connected_account_id,
                company_bank_account_id=item.company_bank_account_id,
                account_name=item.account_name,
                account_number=item.account_number,
                status=item.status,
                statement_id=item.statement_id,
                from_date=item.from_date,
                to_date=item.to_date,
                lines_new=item.lines_new,
                lines_known=item.lines_known,
                skipped_unbooked=item.skipped_unbooked,
                booked_balance=item.booked_balance,
                available_balance=item.available_balance,
                balance_currency=item.balance_currency,
                auto_settled_invoices_count=item.auto_settled_invoices_count,
                auto_settled_supplier_invoices_count=item.auto_settled_supplier_invoices_count,
                error_code=item.error_code,
                error_detail=(
                    translate_error_detail(
                        item.error_code or "open_banking_error",
                        item.error_detail,
                        language=lang,
                    )
                    if item.error_detail
                    else None
                ),
            )
            for item in res.results
        ],
    )
    await _schedule_queued_bank_webhooks(db, request, background)
    return response


# --- Live Outgoing Payments, Payroll, Approval & Cancellation (Human-Only) -----


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/betalinger",
    summary="List persisted live PSD2 payment and payroll instructions for this company",
    openapi_extra=key_psd2_read("se PSD2-betalinger og betalingsstatus"),
)
async def list_open_banking_payments(
    context: CurrentCompany,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[PaymentInstructionResponse]:
    """Return every live PSD2 domestic payment, cross-border/FX payment, and payroll
    instruction initiated for this company, including BankID approval state, four-eyes
    ``PartlySigned`` status, FX quote deadlines, and cancellation state.

    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await ztl_service.list_payment_instructions(db, company=context.company, limit=limit)
    return [instruction_response(r) for r in rows]


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}",
    summary="Poll and refresh live status for one PSD2 payment or payroll instruction",
    openapi_extra=key_psd2_read("se status for en PSD2-betaling"),
)
async def get_open_banking_payment_status(
    instruction_id: int,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    db: DbSession,
    oppdater: Annotated[bool, Query()] = True,
) -> PaymentInstructionResponse:
    """Fetch one persisted PSD2 payment or payroll instruction, polling ZTL live when
    ``oppdater=true`` (default) so status changes made in the nettbank (such as cancellation,
    four-eyes ``PartlySigned``, ``InsufficientFunds``, or ``Completed``) are reflected
    immediately.

    Returns 404 ``open_banking_not_found`` for another company's instruction. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = (
        await ztl_service.refresh_payment_instruction_status(
            db,
            company=context.company,
            instruction_id=instruction_id,
            psu=optional_psu(request),
        )
        if oppdater
        else await ztl_service.get_payment_instruction(
            db, company=context.company, instruction_id=instruction_id
        )
    )
    response = instruction_response(row)
    await _schedule_queued_bank_webhooks(db, request, background)
    return response


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/kvittering.pdf",
    summary="Download ZTL cross-border payment progress proof PDF",
    response_class=Response,
    openapi_extra=key_psd2_read("laste ned betalingsbevis (PDF) fra banken (PSD2)"),
)
async def download_open_banking_payment_proof_pdf(
    instruction_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Download the bank's cross-border payment progress confirmation PDF from ZTL
    (``GET /api/v2/payments/{paymentId}/progress-pdf``) for a cross-border FX payment in
    ``InProgress`` or ``Completed`` status.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_conflict`` (non-FX or
    ineligible status); 502 ``open_banking_remote``; 503 ``open_banking_not_configured``.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    res = await ztl_service.download_payment_progress_pdf(
        db,
        company=context.company,
        instruction_id=instruction_id,
    )
    return file_response(
        res.pdf_bytes,
        media_type="application/pdf",
        filename=res.filename,
        disposition="attachment",
        fallback="betalingsbevis.pdf",
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/arkiver-kvittering",
    status_code=status.HTTP_201_CREATED,
    summary="Download ZTL payment proof PDF and archive it in the company's dokumentarkiv",
    openapi_extra=key_post(
        "arkivere betalingsbevis (PDF) fra banken i dokumentarkivet",
        psd2=True,
    ),
)
async def archive_open_banking_payment_proof_pdf(
    instruction_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> ArchivedPaymentProofResponse:
    """Fetch the ZTL cross-border payment progress PDF for an ``InProgress`` or ``Completed``
    FX payment and store it as an archived document in the company's ``dokumentarkiv`` with a
    descriptive title and ``betalingsbevis-{end_to_end_id}.pdf`` filename.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_conflict``; 502
    ``open_banking_remote``; 503 ``open_banking_not_configured``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view, instr, req_id = await ztl_service.archive_payment_progress_pdf(
        db,
        storage,
        company=context.company,
        instruction_id=instruction_id,
        user_id=user.id,
    )
    doc = view.document
    return ArchivedPaymentProofResponse(
        company_id=context.company.id,
        instruction_id=instr.id,
        document_id=doc.id,
        title=doc.title,
        filename=doc.filename,
        content_type=doc.content_type,
        byte_size=doc.byte_size,
        sha256=doc.sha256,
        uploaded_at=doc.uploaded_at,
        uploaded_by_user_id=doc.uploaded_by_user_id,
        uploaded_by_name=view.uploaded_by_name,
        ztl_request_id=req_id,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate one or more live PSD2 domestic or cross-border/FX payments (human-only)",
)
async def initiate_open_banking_payments(
    payload: InitiatePsd2PaymentsRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PaymentsResponse:
    """Create one payment, a basket of domestic and/or cross-border/FX payments, or send an
    approved Myntos ``PaymentBatch`` directly to ZTL V2.

    **Strictly human-only (no agent/integration keys):** moving money out of the bank is
    never open to API keys (rule 5). Creation and BankID SCA approval are separate steps so
    aborting BankID or closing the browser leaves the unsigned payment ready to approve in
    Myntos. Validates bank ``maxBasketSize``, due dates, account numbers, KID checksums,
    weekend FX closure, and available balance warnings. Refusals: 403
    ``open_banking_plan_required``; 409 ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    psu = extract_psu(request)
    if payload.payment_batch_id is not None:
        res = await ztl_service.initiate_payments_from_batch(
            db,
            company=context.company,
            batch_id=payload.payment_batch_id,
            psu=psu,
            connected_account_id=payload.connected_account_id,
            consent_id=payload.consent_id,
            user_id=user.id,
        )
    else:
        lines = [
            ztl_service.PaymentLineInput(
                creditor_name=item.creditor_name,
                creditor_account=item.creditor_account,
                amount=item.amount,
                due_date=item.due_date,
                currency=item.currency,
                creditor_country=item.creditor_country,
                creditor_bic=item.creditor_bic,
                kid=item.kid,
                message=item.message,
                purpose_code=item.purpose_code,
                creditor_street=item.creditor_street,
                creditor_building_number=item.creditor_building_number,
                creditor_city=item.creditor_city,
                creditor_post_code=item.creditor_post_code,
                clearing_code=item.clearing_code,
                regulatory_reporting_code=item.regulatory_reporting_code,
                regulatory_reporting_info=item.regulatory_reporting_info,
                supplier_invoice_id=item.supplier_invoice_id,
                mva_filing_id=item.mva_filing_id,
            )
            for item in payload.items
        ]
        res = await ztl_service.initiate_payments(
            db,
            company=context.company,
            items=lines,
            psu=psu,
            connected_account_id=payload.connected_account_id,
            consent_id=payload.consent_id,
            user_id=user.id,
        )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/lonn",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 salary payout (Norway NOK + international split, human-only)",
)
async def initiate_open_banking_payroll(
    payload: InitiatePsd2PayrollRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PayrollResponse:
    """Create a live PSD2 salary payout via ZTL V2. Norwegian NOK salaries are bundled into
    ``POST /api/v2/payroll`` (``purposeCode=SALA``), while any international recipients are
    automatically separated into cross-border payment(s) requiring a second BankID SCA
    approval. Enforces the 11:00 Oslo same-day salary cutoff and warns if total salary
    exceeds available balance.

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 409 ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.initiate_payroll(
        db,
        company=context.company,
        due_date=payload.due_date,
        recipients=[
            ztl_service.PayrollRecipientInput(
                name=r.name,
                account=r.account,
                amount=r.amount,
                currency=r.currency,
                country=r.country,
                bic=r.bic,
                message=r.message,
                kid=r.kid,
                street=r.street,
                building_number=r.building_number,
                city=r.city,
                post_code=r.post_code,
            )
            for r in payload.recipients
        ],
        psu=extract_psu(request),
        connected_account_id=payload.connected_account_id,
        consent_id=payload.consent_id,
        payroll_run_id=payload.payroll_run_id,
        user_id=user.id,
    )
    return InitiatePsd2PayrollResponse(
        company_id=context.company.id,
        payroll_instruction=(
            instruction_response(res.payroll_instruction)
            if res.payroll_instruction is not None
            else None
        ),
        international_instructions=[
            instruction_response(r) for r in res.international_instructions
        ],
        requires_separate_sca=res.requires_separate_sca,
        timing_note=localize_text(res.timing_note) if res.timing_note else None,
        warnings=localize_list(res.warnings),
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/leverandorfakturaer",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 payment(s) for open supplier invoices (human-only)",
)
async def initiate_open_banking_supplier_invoices(
    payload: InitiatePsd2SupplierInvoicesRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PaymentsResponse:
    """Create live PSD2 payment instruction(s) for one or more open supplier invoices
    (leverandørfakturaer), supporting both domestic Norwegian NOK (BBAN/KID) and foreign
    cross-border FX bills.

    Applies Myntos's accounting safety rules: refuses credit notes, reversed or already-paid
    invoices, overpayments, missing bank accounts, and invoices blocked by an active purchase
    approval rule (``attestering``). Links each persisted instruction via
    ``supplier_invoice_id`` for 1-click booking once settled.

    If a recipient account lacks an active Nets OCR agreement (``No valid OCR agreement was
    found`` / ``OCR_NOT_SUPPORTED``), Myntos prepares the domestic instruction using the
    invoice number as a plain payment message and surfaces an explicit warning before BankID
    approval. Callers may also override KID with a plain payment message explicitly via
    ``messages`` or ``use_message_instead_of_kid``.

    **Strictly human-only (no agent/integration keys):** moving money out of the bank is
    never open to API keys. Refusals: 403 ``open_banking_plan_required``; 404
    ``supplier_invoice_not_found``; 409 ``open_banking_conflict`` or
    ``open_banking_consent_required``; 422 ``open_banking_ocr_not_supported`` or
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.initiate_supplier_invoice_payments(
        db,
        company=context.company,
        supplier_invoice_ids=payload.supplier_invoice_ids,
        amounts=payload.amounts,
        creditor_accounts=payload.creditor_accounts,
        creditor_bics=payload.creditor_bics,
        creditor_countries=payload.creditor_countries,
        messages=payload.messages,
        use_message_instead_of_kid=payload.use_message_instead_of_kid,
        due_date=payload.due_date,
        psu=extract_psu(request),
        connected_account_id=payload.connected_account_id,
        consent_id=payload.consent_id,
        user_id=user.id,
    )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/lonnskjoringer/{payroll_run_id}",
    status_code=status.HTTP_201_CREATED,
    summary=(
        "Initiate live PSD2 salary and forskuddstrekk payout from a posted payroll run (human-only)"
    ),
)
async def initiate_open_banking_payroll_run(
    payroll_run_id: int,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: InitiatePsd2PayrollRunRequest | None = None,
) -> InitiatePsd2PayrollRunResponse:
    """Create live PSD2 payout instruction(s) directly from a posted payroll run
    (``bokført lønnskjøring``).

    - Sends Norwegian NOK net salaries via ZTL ``POST /api/v2/payroll`` (``SALA``), enforcing
      the 11:00 Oslo same-day salary cutoff and automatically splitting any non-Norwegian
      employees into separate cross-border instructions.
    - When ``include_forskuddstrekk`` is true (default) and withholding tax is positive, also
      creates a separate domestic ``TAXS`` payment to Skatteetaten (``76940524802``) with a
      default due date of the next Norwegian business day after salary payout (2026
      *Fremtidens innkreving* rule).

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 404 ``open_banking_not_found``; 409
    ``open_banking_conflict`` or ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or InitiatePsd2PayrollRunRequest()
    res = await ztl_service.initiate_payroll_from_run(
        db,
        company=context.company,
        payroll_run_id=payroll_run_id,
        psu=extract_psu(request),
        due_date=body.due_date,
        include_forskuddstrekk=body.include_forskuddstrekk,
        forskuddstrekk_kid=body.forskuddstrekk_kid,
        forskuddstrekk_due_date=body.forskuddstrekk_due_date,
        connected_account_id=body.connected_account_id,
        consent_id=body.consent_id,
        user_id=user.id,
    )
    return InitiatePsd2PayrollRunResponse(
        company_id=context.company.id,
        payroll_instruction=(
            instruction_response(res.payroll_instruction)
            if res.payroll_instruction is not None
            else None
        ),
        international_instructions=[
            instruction_response(r) for r in res.international_instructions
        ],
        forskuddstrekk_instruction=(
            instruction_response(res.forskuddstrekk_instruction)
            if res.forskuddstrekk_instruction is not None
            else None
        ),
        requires_separate_sca=res.requires_separate_sca,
        timing_note=localize_text(res.timing_note) if res.timing_note else None,
        warnings=localize_list(res.warnings),
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/mva/{filing_id}",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 VAT payment from a filed MVA return (human-only)",
)
async def initiate_open_banking_mva_filing(
    filing_id: int,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: InitiatePsd2MvaFilingRequest | None = None,
) -> InitiatePsd2PaymentsResponse:
    """Create a live PSD2 domestic VAT payment (``VATX``) to Skatteetaten using the account
    number, KID, due date, and payable amount from the filed MVA return's
    ``betalingsinformasjon``. Refuses refunds (``beløp <= 0``) or filings without payment
    details, and links the instruction via ``mva_filing_id`` for 1-click booking once settled.

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 404 ``open_banking_not_found``; 409
    ``open_banking_conflict`` or ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or InitiatePsd2MvaFilingRequest()
    res = await ztl_service.initiate_mva_filing_payment(
        db,
        company=context.company,
        filing_id=filing_id,
        psu=extract_psu(request),
        due_date=body.due_date,
        amount=body.amount,
        connected_account_id=body.connected_account_id,
        consent_id=body.consent_id,
        user_id=user.id,
        storage=storage,
    )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/skattekrav",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 payment for an open Skatteetaten tax or VAT claim (human-only)",
)
async def initiate_open_banking_tax_claim(
    payload: InitiatePsd2TaxClaimRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PaymentsResponse:
    """Create a live PSD2 domestic payment (``TAXS`` or ``VATX``) for an open Skatteetaten
    claim shown under ``/meldinger/``. Validates Norwegian 11-digit mod-11 account number
    and MOD10/MOD11 KID (when provided).

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 409 ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.initiate_tax_claim_payment(
        db,
        company=context.company,
        creditor_account=payload.creditor_account,
        amount=payload.amount,
        due_date=payload.due_date,
        psu=extract_psu(request),
        kid=payload.kid,
        description=payload.description,
        creditor_name=payload.creditor_name,
        purpose_code=payload.purpose_code,
        connected_account_id=payload.connected_account_id,
        consent_id=payload.consent_id,
        user_id=user.id,
    )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/godkjenn",
    summary="Start BankID / SCA approval for persisted PSD2 payments or payroll (human-only)",
)
async def approve_open_banking_payments(
    payload: ApprovePsd2InstructionsRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ApprovePsd2InstructionsResponse:
    """Start a ZTL BankID/SCA approval session for one or more persisted PSD2 payments or a
    payroll instruction. Also used for retrying after an aborted BankID flow and for a second
    approver signing a four-eyes ``PartlySigned`` payment. Enforces binding FX quote
    acceptance and live quote expiry checks on cross-border payments.

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_consent_required`` or
    ``open_banking_conflict``; 422 ``invalid_open_banking_request``. Needs
    ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.approve_payment_instructions(
        db,
        company=context.company,
        instruction_ids=payload.instruction_ids,
        callback_url=payload.callback_url,
        psu=extract_psu(request),
        preferred_sca_method=payload.preferred_sca_method,
        fx_terms_accepted=payload.fx_terms_accepted,
    )
    return ApprovePsd2InstructionsResponse(
        company_id=context.company.id,
        approval_id=res.approval_id,
        status=res.status,
        sca=_sca_response(res.sca),
        instruction_ids=list(res.instruction_ids),
        ztl_request_id=res.ztl_request_id,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/oppdater-kurs",
    status_code=status.HTTP_201_CREATED,
    summary="Request a fresh FX quote for an expired cross-border payment (human-only)",
)
async def refresh_open_banking_fx_quote(
    instruction_id: int,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PaymentInstructionResponse:
    """Request a new cross-border exchange rate quote from ZTL when an unsigned SPOT/FWD
    payment's quote countdown timer has expired.

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_conflict``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    new_row = await ztl_service.refresh_fx_quote(
        db,
        company=context.company,
        instruction_id=instruction_id,
        psu=extract_psu(request),
        user_id=user.id,
    )
    return instruction_response(new_row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/avbryt",
    summary="Cancel an eligible live PSD2 payment or payroll instruction (human-only)",
)
async def cancel_open_banking_payment(
    instruction_id: int,
    payload: CancelPsd2InstructionRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> CancelPsd2InstructionResponse:
    """Request cancellation of a live PSD2 payment or payroll at the bank via ZTL. Returns
    an SCA challenge when the bank requires BankID signing to cancel. For initiated forward
    or FX payments, requires explicit ``confirm_fx_cancellation_fee=true`` confirmation.

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_conflict``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.cancel_payment_instruction(
        db,
        company=context.company,
        instruction_id=instruction_id,
        callback_url=payload.callback_url,
        psu=optional_psu(request),
        preferred_sca_method=payload.preferred_sca_method,
        confirm_fx_cancellation_fee=payload.confirm_fx_cancellation_fee,
    )
    return CancelPsd2InstructionResponse(
        company_id=context.company.id,
        instruction=instruction_response(res.instruction),
        cancellation_request_status=res.cancellation_request_status,
        sca=_sca_response(res.sca),
        reason=localize_text(res.reason) if res.reason else None,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/bokfor",
    status_code=status.HTTP_201_CREATED,
    summary="Book a completed PSD2 payment instruction into the general ledger in one click",
    openapi_extra=key_post("bokføre en fullført PSD2-betaling i regnskapet", psd2=True),
)
async def book_open_banking_payment(
    instruction_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: BookPsd2PaymentRequest | None = None,
) -> BookPsd2PaymentResponse:
    """Book a completed live PSD2 payment instruction (``status == "Completed"``) into the
    company's general ledger (bokføre fullført PSD2-betaling) and reconcile any matching
    synced bank statement line atomically by ``end_to_end_id`` and NOK amount.

    Always an explicit user- or API-approved action (never auto-posted during AIS sync;
    ``post`` agent scope waits for human approval unless the key holds ``post``). Resolves
    the company's mapped GL bank account (default ``1920``, or e.g. ``1921`` / ``2390``)
    and books:

    - **Supplier invoice** (``supplier_invoice_id`` or batch item link): settles ``2400``
      against the bank GL account, booking exact realized FX gain (``8060``) or loss
      (``8160``) when ZTL recorded a settled NOK ``cost_amount`` on a foreign-currency bill.
    - **MVA filing** (``mva_filing_id`` or MVA batch item): posts ``Dr 2740`` / ``Cr <bank>``
      via ``mva_oppgjor`` (VAT-free).
    - **Payroll** (``payroll_run_id``, ``kind == "payroll"``, or payroll batch item): posts
      ``Dr 2930 Skyldig lønn`` for net salaries or ``Dr 2600 Forskuddstrekk`` for
      withholding tax (``forskuddstrekk`` / ``purpose_code == "TAXS"``) against ``Cr <bank>``.
    - **Other unlinked payments**: pass ``cashflow_type_code`` (an outgoing ``UT`` cash-flow
      type from ``GET .../cashflow/types``) to post directly.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_conflict`` (already booked
    or not yet ``Completed``), ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_open_banking_request``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or BookPsd2PaymentRequest()
    res = await ztl_service.book_completed_payment_instruction(
        db,
        company=context.company,
        instruction_id=instruction_id,
        paid_on=body.paid_on,
        cashflow_type_code=body.cashflow_type_code,
        note=body.note,
        user_id=user.id,
    )
    return BookPsd2PaymentResponse(
        company_id=context.company.id,
        instruction=instruction_response(res.instruction),
        voucher_id=res.voucher_id,
        voucher_no=res.voucher_no,
        booked_on=res.booked_on,
        linked_bank_line_id=res.linked_bank_line_id,
    )


# --- Inbound ZTL Server-to-Server Webhook ---------------------------------------


@router.post("/webhooks/ztl", include_in_schema=False)
async def ztl_webhook(request: Request, background: BackgroundTasks, db: DbSession) -> Response:
    """Server-to-server webhook receiving ``ONBOARDING_STATUS_*``, ``PAYMENT_STATUS_*``,
    ``PAYROLL_STATUS_*``, and ``webhook.test`` deliveries from ZTL Payment V2.

    Verifies ``X-ZTL-Webhook-Signature`` (``v1={hex}`` HMAC-SHA256 over
    ``{X-ZTL-Webhook-Timestamp}.{raw_body}`` using the raw UTF-8 signing secret) plus any
    configured bearer token before parsing JSON. Deduplicates retries by event ``id`` and
    protects against out-of-order deliveries using ``occurredAt``.

    Returns 503 when ``ZTL_WEBHOOK_SIGNING_SECRET`` is unset, 401 on invalid credentials or
    signature, 400 on malformed JSON, and 200 on accepted or already-processed events.
    """
    settings = get_settings()
    if not settings.ztl_webhook_configured or settings.ztl_webhook_signing_secret is None:
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    # Reject obviously unauthenticated calls before buffering the request body.
    ts_header = request.headers.get("x-ztl-webhook-timestamp")
    sig_header = request.headers.get("x-ztl-webhook-signature")
    auth_header = request.headers.get("authorization")
    bearer = (
        settings.ztl_webhook_bearer_token.get_secret_value().strip()
        if settings.ztl_webhook_bearer_token is not None
        else None
    )
    if bearer:
        scheme, _, token = (auth_header or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), bearer):
            logger.warning("Rejected ZTL webhook call (invalid_bearer)")
            return Response(status_code=status.HTTP_401_UNAUTHORIZED)
    if not ts_header or not sig_header:
        logger.warning("Rejected ZTL webhook call (missing_signature_headers)")
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)

    raw_body = await read_bounded_body(request, max_bytes=1024 * 1024)
    if raw_body is None:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
    secret = settings.ztl_webhook_signing_secret.get_secret_value().strip()
    ok, reason = verify_webhook_signature(
        raw_body=raw_body,
        timestamp_header=ts_header,
        signature_header=sig_header,
        signing_secret=secret,
        authorization_header=auth_header,
        expected_bearer_token=bearer or None,
        tolerance_seconds=settings.ztl_webhook_tolerance_seconds,
    )
    if not ok:
        logger.warning("Rejected ZTL webhook call (%s)", reason)
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)

    try:
        parsed: Any = json.loads(raw_body)
    except ValueError:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    if not isinstance(parsed, dict):
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    delivery_id = request.headers.get("x-ztl-webhook-id")
    event_header = request.headers.get("x-ztl-webhook-event")
    result = await ztl_service.process_ztl_webhook_event(
        db,
        payload=parsed,
        delivery_id=delivery_id,
        event_header=event_header,
    )
    await _schedule_queued_bank_webhooks(db, request, background)
    logger.info(
        "Processed ZTL webhook event type=%s duplicate=%s updated=%s delivery=%s",
        result.event_type,
        result.duplicate,
        result.updated,
        delivery_id or "none",
    )
    return Response(status_code=status.HTTP_200_OK)
