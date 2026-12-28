"""ZTL Payment V2 Open Banking / PSD2 API client.

Implements the official ZTL API V2 contract (``https://docs.ztlpay.io/ztl-api-v2.full.yaml``):

- OAuth 2.0 client credentials against environment-specific OIDC endpoints with
  in-memory token caching, proactive expiry refresh, and single ``401`` retry.
- Explicit Sandbox vs Production endpoint separation (production hosts are
  never derived by string-editing sandbox URLs).
- Truthful ``PSU-IP-Address`` and ``PSU-User-Agent`` forwarding only when the
  end user is actively present; omitted on background / unattended requests.
- Capture of ``ztl-request-id`` on every response for safe support tracing.
- Layered parsing of ZTL ``400`` / ``403`` / ``409`` / ``422`` / ``5xx`` error
  responses into actionable Norwegian Bokmål guidance without leaking secrets
  or personal data in logs.
- Constant-time HMAC-SHA256 verification for inbound ZTL lifecycle webhooks
  (``v1={hex}`` over ``{timestamp}.{raw_body}`` using UTF-8 secret bytes).
"""

from __future__ import annotations

from .ais import _ZtlAisMixin
from .errors import (
    _parse_date,
    _parse_datetime,
    _parse_decimal,
    is_missing_ocr_agreement_detail,
    is_missing_ocr_agreement_error,
    is_ocr_rejection_detail,
)
from .payments import _ZtlPaymentsMixin
from .transport import (
    canonical_entries_snapshot_bytes,
    default_consent_expiry,
    map_ztl_consent_status,
    resolve_credentials,
    resolve_environment,
    verify_webhook_signature,
)
from .types import (
    _HTTP_TIMEOUT,
    DEFAULT_WEBHOOK_EVENT_TYPES,
    PRODUCTION_API_BASE_URL,
    PRODUCTION_OAUTH_SCOPE,
    PRODUCTION_OIDC_BASE_URL,
    PRODUCTION_ONBOARDING_BASE_URL,
    SANDBOX_API_BASE_URL,
    SANDBOX_OAUTH_SCOPE,
    SANDBOX_OIDC_BASE_URL,
    SANDBOX_ONBOARDING_BASE_URL,
    PsuContext,
    ZtlAccount,
    ZtlAccountBalance,
    ZtlAccountEntry,
    ZtlApprovalResult,
    ZtlBankBranch,
    ZtlBankConstraint,
    ZtlCancellationResult,
    ZtlConsentResponse,
    ZtlCredentials,
    ZtlErrorDetail,
    ZtlOnboardedCompany,
    ZtlOnboardingInitiation,
    ZtlOnboardingSigner,
    ZtlOnboardingStatus,
    ZtlPayeeVerification,
    ZtlPaymentCreation,
    ZtlPaymentStatus,
    ZtlPayrollCancellationResult,
    ZtlPayrollCreation,
    ZtlPayrollTxStatus,
    ZtlScaChallenge,
    ZtlSupportedBank,
    ZtlSupportedCompanyType,
    ZtlWebhookDelivery,
    ZtlWebhookDeliveryAttempt,
    ZtlWebhookDeliveryDetail,
    ZtlWebhookDeliveryPage,
    ZtlWebhookDeliveryRetryRecord,
    ZtlWebhookRetryResult,
    ZtlWebhookSecretRotation,
    ZtlWebhookSubscription,
    ZtlWebhookSubscriptionCreated,
    ZtlWebhookTestResult,
    logger,
)
from .webhooks import _ZtlWebhooksMixin


class ZtlClient(_ZtlAisMixin, _ZtlPaymentsMixin, _ZtlWebhooksMixin):
    """Async ZTL Payment V2 API client with OAuth2 token caching and 401 retry."""


#: Default process-wide ZTL V2 client instance (shares OAuth2 token & bank caches).
ZTL_CLIENT = ZtlClient()

__all__ = [
    "DEFAULT_WEBHOOK_EVENT_TYPES",
    "PRODUCTION_API_BASE_URL",
    "PRODUCTION_OAUTH_SCOPE",
    "PRODUCTION_OIDC_BASE_URL",
    "PRODUCTION_ONBOARDING_BASE_URL",
    "SANDBOX_API_BASE_URL",
    "SANDBOX_OAUTH_SCOPE",
    "SANDBOX_OIDC_BASE_URL",
    "SANDBOX_ONBOARDING_BASE_URL",
    "ZTL_CLIENT",
    "_HTTP_TIMEOUT",
    "PsuContext",
    "ZtlAccount",
    "ZtlAccountBalance",
    "ZtlAccountEntry",
    "ZtlApprovalResult",
    "ZtlBankBranch",
    "ZtlBankConstraint",
    "ZtlCancellationResult",
    "ZtlClient",
    "ZtlConsentResponse",
    "ZtlCredentials",
    "ZtlErrorDetail",
    "ZtlOnboardedCompany",
    "ZtlOnboardingInitiation",
    "ZtlOnboardingSigner",
    "ZtlOnboardingStatus",
    "ZtlPayeeVerification",
    "ZtlPaymentCreation",
    "ZtlPaymentStatus",
    "ZtlPayrollCancellationResult",
    "ZtlPayrollCreation",
    "ZtlPayrollTxStatus",
    "ZtlScaChallenge",
    "ZtlSupportedBank",
    "ZtlSupportedCompanyType",
    "ZtlWebhookDelivery",
    "ZtlWebhookDeliveryAttempt",
    "ZtlWebhookDeliveryDetail",
    "ZtlWebhookDeliveryPage",
    "ZtlWebhookDeliveryRetryRecord",
    "ZtlWebhookRetryResult",
    "ZtlWebhookSecretRotation",
    "ZtlWebhookSubscription",
    "ZtlWebhookSubscriptionCreated",
    "ZtlWebhookTestResult",
    "_parse_date",
    "_parse_datetime",
    "_parse_decimal",
    "canonical_entries_snapshot_bytes",
    "default_consent_expiry",
    "is_missing_ocr_agreement_detail",
    "is_missing_ocr_agreement_error",
    "is_ocr_rejection_detail",
    "logger",
    "map_ztl_consent_status",
    "resolve_credentials",
    "resolve_environment",
    "verify_webhook_signature",
]
