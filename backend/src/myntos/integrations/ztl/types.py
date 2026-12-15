"""Constants, logger, and immutable data models for the ZTL Payment V2 client."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import httpx

logger = logging.getLogger("myntos.integrations.ztl")

# Official ZTL V2 environment endpoints and OAuth2 scopes.
SANDBOX_API_BASE_URL = "https://api.sandbox.ztlpay-test.io"
SANDBOX_OIDC_BASE_URL = "https://oidc.sandbox.ztlpay-test.io"
SANDBOX_ONBOARDING_BASE_URL = "https://welcome.sandbox.ztlpay-test.io"
SANDBOX_OAUTH_SCOPE = "api://ac0d1aea-5e3a-463f-9dd1-194898ee5820/.default"

PRODUCTION_API_BASE_URL = "https://api.ztlpay.io"
PRODUCTION_OIDC_BASE_URL = "https://oidc.ztlpay.io"
PRODUCTION_ONBOARDING_BASE_URL = "https://welcome.ztlpay.io"
PRODUCTION_OAUTH_SCOPE = "api://1f115cad-5576-4db9-a7f9-8921c47a86e4/.default"

_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=6.0)
_TOKEN_REFRESH_MARGIN_SECONDS = 60
_BANK_CACHE_TTL_SECONDS = 900.0

DEFAULT_WEBHOOK_EVENT_TYPES: tuple[str, ...] = (
    "ONBOARDING_STATUS",
    "PAYMENT_STATUS",
    "PAYROLL_STATUS",
)


@dataclass(frozen=True)
class PsuContext:
    """Live end-user session headers forwarded truthfully to ZTL when PSU is present."""

    ip_address: str
    user_agent: str

    def as_headers(self) -> dict[str, str]:
        return {
            "PSU-IP-Address": self.ip_address,
            "PSU-User-Agent": self.user_agent,
        }


@dataclass(frozen=True)
class ZtlCredentials:
    """Resolved ZTL V2 environment configuration and credentials."""

    environment: str
    client_id: str
    client_secret: str
    partner_id: str | None
    secret_key_id: str | None
    api_base_url: str
    oidc_base_url: str
    onboarding_base_url: str
    oauth_scope: str


@dataclass(frozen=True)
class ZtlErrorDetail:
    """Structured diagnostic extracted from a ZTL non-2xx HTTP response."""

    http_status: int
    failure_code: str | None
    ztl_request_id: str | None
    message: str
    field_errors: tuple[dict[str, str], ...] = ()
    additional_info: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ZtlScaChallenge:
    """SCA challenge returned by ZTL for consent, payment/payroll approval, or cancellation."""

    sca_type: str  # "redirect" | "qr"
    url: str | None = None
    qr_image: str | None = None
    qr_code: str | None = None
    qr_type: str | None = None


@dataclass(frozen=True)
class ZtlBankConstraint:
    """Runtime bank or branch constraints returned by ``GET /api/v2/banks/{country}/supported``."""

    max_basket_size: int
    max_information_field_length: int
    max_unstructured_remittance_length: int
    cancel_sca_required: bool
    valid_characters_pattern: str | None
    ais_max_date_range_months: int | None = None
    ais_max_date_range_note: str | None = None
    max_bulk_size: int | None = None


@dataclass(frozen=True)
class ZtlBankBranch:
    """One selectable bank branch (e.g. Danske Bank Business eBanking vs District)."""

    name: str
    branch: str
    constraints: ZtlBankConstraint | None = None


@dataclass(frozen=True)
class ZtlSupportedBank:
    """One bank returned by ``GET /api/v2/banks/{countryCode}/supported``."""

    bic: str
    country_code: str
    name: str
    supported_products: tuple[str, ...]
    constraints: ZtlBankConstraint | None = None
    platform: str | None = None
    bank_alliance: str | None = None
    branches: tuple[ZtlBankBranch, ...] = ()

    def effective_constraints(self, branch_code: str | None = None) -> ZtlBankConstraint | None:
        """Branch constraints are authoritative when they differ from bank-level constraints."""
        if branch_code:
            for item in self.branches:
                if item.branch.upper() == branch_code.strip().upper() and item.constraints:
                    return item.constraints
        return self.constraints


@dataclass(frozen=True)
class ZtlOnboardingInitiation:
    onboarding_id: str
    url: str
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlOnboardingSigner:
    name: str
    status: str
    signing_url: str | None = None
    signed_time: str | None = None


@dataclass(frozen=True)
class ZtlOnboardingStatus:
    status: str
    signing_status: str | None = None
    signers: tuple[ZtlOnboardingSigner, ...] = ()
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlConsentResponse:
    consent_id: str
    status: str
    sca: ZtlScaChallenge | None = None
    valid_until: date | None = None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlAccount:
    account_id: str
    name: str | None
    bic: str | None
    bban: str | None
    iban: str | None
    country: str | None
    account_type: str | None
    currency: str
    owner_name: str | None


@dataclass(frozen=True)
class ZtlAccountBalance:
    account_id: str
    booked_amount: Decimal | None
    booked_currency: str | None
    available_amount: Decimal | None
    available_currency: str | None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlAccountEntry:
    transaction_id: str | None
    amount: Decimal
    currency: str
    entry_type: str  # "Debit" | "Credit"
    status: str  # "Booked" | "Pending"
    booking_date: date | None
    value_date: date | None
    purpose_text: str | None
    remittance_reference: str | None
    remittance_unstructured: str | None
    creditor_name: str | None
    creditor_account: str | None
    debtor_name: str | None
    debtor_account: str | None
    end_to_end_id: str | None


@dataclass(frozen=True)
class ZtlPaymentStatus:
    status: str
    status_reason: str | None
    status_reason_text: str | None
    timestamp: datetime | None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlPaymentCreation:
    payment_id: str
    payment_status: ZtlPaymentStatus
    cost_amount: Decimal | None = None
    cost_currency: str | None = None
    exchange_rate: str | None = None
    quote_expires_at: datetime | None = None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlApprovalResult:
    approval_id: str
    status: str
    sca: ZtlScaChallenge | None = None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlCancellationResult:
    cancellation_id: str | None
    cancellation_request_status: str
    current_status: ZtlPaymentStatus
    sca: ZtlScaChallenge | None = None
    reason: str | None = None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlPayrollTxStatus:
    end_to_end_id: str
    status: str
    status_reason: str | None
    timestamp: datetime | None


@dataclass(frozen=True)
class ZtlPayrollCreation:
    payroll_id: str
    transactions: tuple[ZtlPayrollTxStatus, ...]
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlPayrollCancellationResult:
    cancellation_id: str | None
    cancellation_request_status: str
    current_payroll_status: str
    sca: ZtlScaChallenge | None = None
    reason: str | None = None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlSupportedCompanyType:
    """One legal company type supported for onboarding in a country."""

    code: str
    description: str


@dataclass(frozen=True)
class ZtlOnboardedCompany:
    """One onboarded company returned by ``GET /api/companies``."""

    organization_number: str
    active_subscription: bool


@dataclass(frozen=True)
class ZtlPayeeVerification:
    """Result of standalone Verification of Payee (``POST /api/v2/verification-of-payee``).

    ZTL currently marks Verification of Payee as "coming soon", so ``available=False``
    indicates that the remote endpoint returned 404/405/501 rather than failing the
    calling payment workflow.
    """

    available: bool
    result: str | None = None
    verification_id: str | None = None
    matched_name: str | None = None
    evidence_source: str | None = None
    evidence_scheme: str | None = None
    reason: str | None = None
    checked_at: datetime | None = None
    validation_errors: tuple[dict[str, str], ...] = ()
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlWebhookSubscription:
    """One partner webhook subscription returned by ZTL ``/api/webhooks/subscription``."""

    subscription_id: str
    target_url: str
    enabled: bool
    event_types: tuple[str, ...]
    has_bearer_token: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlWebhookSubscriptionCreated:
    """Result of ``POST /api/webhooks/subscription`` with its one-time signing secret."""

    subscription: ZtlWebhookSubscription
    signing_secret: str = field(repr=False)
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlWebhookSecretRotation:
    """Result of ``POST /api/webhooks/subscription/{id}/rotate-secret``."""

    subscription_id: str
    signing_secret: str = field(repr=False)
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlWebhookDelivery:
    """Summary of one webhook delivery attempt lifecycle in ZTL."""

    delivery_id: str
    event_type: str
    status: str
    created_at: datetime | None
    attempt_count: int
    last_attempt_at: datetime | None = None
    delivered_at: datetime | None = None
    next_attempt_at: datetime | None = None
    last_response_code: int | None = None
    last_error: str | None = None


@dataclass(frozen=True)
class ZtlWebhookDeliveryPage:
    """Paginated delivery history returned by ``GET .../deliveries``."""

    deliveries: tuple[ZtlWebhookDelivery, ...]
    next_cursor: str | None = None
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlWebhookDeliveryAttempt:
    """One HTTP delivery attempt recorded inside a ZTL webhook delivery."""

    attempt_number: int
    started_at: datetime | None
    completed_at: datetime | None = None
    target_url: str | None = None
    response_code: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class ZtlWebhookDeliveryRetryRecord:
    """One accepted manual retry request recorded on a ZTL webhook delivery."""

    retry_id: str
    requested_at: datetime | None = None


@dataclass(frozen=True)
class ZtlWebhookDeliveryDetail:
    """Detailed delivery history returned by ``GET .../deliveries/{deliveryId}``."""

    delivery: ZtlWebhookDelivery
    payload: dict[str, Any]
    attempts: tuple[ZtlWebhookDeliveryAttempt, ...]
    retries: tuple[ZtlWebhookDeliveryRetryRecord, ...]
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlWebhookRetryResult:
    """Acknowledgement returned by ``POST .../deliveries/{deliveryId}/retry``."""

    delivery_id: str
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ZtlWebhookTestResult:
    """Immediate delivery outcome returned by ``POST .../subscription/{id}/test``."""

    delivery_id: str
    succeeded: bool
    error: str | None = None
    ztl_request_id: str | None = None
