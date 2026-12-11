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

import json
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
)
from myntos.core.config import get_settings
from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankOnboarding,
    BankPaymentInstruction,
)
from myntos.domain.identity.access import Permission, require_permission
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
    """Start or resume ZTL company onboarding."""

    redirect_url: str = Field(min_length=8, max_length=1024)
    country_code: Literal["NO", "SE", "DK"] = "NO"
    organization_number_override: str | None = Field(default=None, max_length=16)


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
    consent_status: str | None


class SyncAccountTransactionsRequest(BaseModel):
    """Optional date window for syncing booked AIS entries into Myntos bank reconciliation."""

    from_date: date | None = None
    to_date: date | None = None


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
        ais_max_date_range_note=c.ais_max_date_range_note,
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
    signers = [
        OnboardingSignerResponse(
            name=str(s.get("name") or "Signatar"),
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
        message=row.message,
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
        status_reason_text=row.status_reason_text,
        approval_status=row.approval_status,
        approval_url=row.approval_url,
        cancellation_status=row.cancellation_status,
        cancellation_url=row.cancellation_url,
        payroll_transactions=row.payroll_transactions_json,
        error_code=row.error_code,
        error_detail=row.error_detail,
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
        days_until_expiry=health.days_until_expiry,
        needs_renewal_reminder=health.needs_renewal_reminder,
        renewal_message=health.renewal_message,
        sca=_sca_response(sca),
        connected_accounts=[connected_account_response(a) for a in connected],
        created_at=consent.created_at,
    )


# --- Discovery Routes -----------------------------------------------------------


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


# --- Onboarding Routes ----------------------------------------------------------


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/onboarding",
    summary="Read or refresh company PSD2 onboarding status and signer progress",
    openapi_extra=KEY_READ,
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


# --- Consent & AIS Account Routes -----------------------------------------------


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}",
    summary="Poll and refresh live PSD2 bank consent status and discover authorized accounts",
    openapi_extra=KEY_READ,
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
        health = open_banking.evaluate_consent_health(consent)
        sca = None
    return consent_detail_response(consent, health, sca=sca)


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
    openapi_extra=KEY_READ,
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
                and consent.status == "aktiv"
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
    openapi_extra=KEY_READ,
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
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser",
    summary="Sync booked bank transactions from ZTL directly into Myntos bank reconciliation",
    openapi_extra=key_post("synkronisere banktransaksjoner fra Open Banking (PSD2)"),
)
async def sync_open_banking_account_transactions(
    connected_account_id: int,
    request: Request,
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
    return SyncAccountTransactionsResponse(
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
        ais_max_date_range_note=res.ais_max_date_range_note,
    )


# --- Live Outgoing Payments, Payroll, Approval & Cancellation (Human-Only) -----


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/betalinger",
    summary="List persisted live PSD2 payment and payroll instructions for this company",
    openapi_extra=KEY_READ,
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
    openapi_extra=KEY_READ,
)
async def get_open_banking_payment_status(
    instruction_id: int,
    request: Request,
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
    return instruction_response(row)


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
        warnings=list(res.warnings),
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
        timing_note=res.timing_note,
        warnings=list(res.warnings),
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
        reason=res.reason,
    )


# --- Inbound ZTL Server-to-Server Webhook ---------------------------------------


@router.post(
    "/webhooks/ztl",
    summary="Receive signed ZTL Payment V2 lifecycle webhook events",
)
async def ztl_webhook(request: Request, db: DbSession) -> Response:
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

    raw_body = await request.body()
    secret = settings.ztl_webhook_signing_secret.get_secret_value().strip()
    bearer = (
        settings.ztl_webhook_bearer_token.get_secret_value().strip()
        if settings.ztl_webhook_bearer_token is not None
        else None
    )
    ok, reason = verify_webhook_signature(
        raw_body=raw_body,
        timestamp_header=request.headers.get("x-ztl-webhook-timestamp"),
        signature_header=request.headers.get("x-ztl-webhook-signature"),
        signing_secret=secret,
        authorization_header=request.headers.get("authorization"),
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
    logger.info(
        "Processed ZTL webhook event type=%s duplicate=%s updated=%s delivery=%s",
        result.event_type,
        result.duplicate,
        result.updated,
        delivery_id or "none",
    )
    return Response(status_code=status.HTTP_200_OK)
