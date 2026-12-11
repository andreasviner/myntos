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

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotConfiguredError,
    OpenBankingNotFoundError,
    OpenBankingOnboardingRequiredError,
    OpenBankingRemoteError,
)
from myntos.domain.ledger.posting import ORE, ZERO

logger = logging.getLogger(__name__)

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

# Known ZTL structured failure/validation codes mapped to clear Bokmål messages.
_ZTL_FAILURE_MESSAGES: dict[str, str] = {
    "INVALID_ACCOUNT": "Kontonummeret er ugyldig eller støttes ikke av banken.",
    "INVALID_BBAN": "Ugyldig norsk kontonummer (BBAN). Kontroller at alle 11 sifre stemmer.",
    "INVALID_IBAN": "Ugyldig IBAN-kontonummer. Kontroller landkode og kontrollsifre.",
    "INVALID_BIC": "Ugyldig BIC/SWIFT-kode for banken.",
    "INVALID_USER_ID": (
        "Ugyldig bruker-ID for valgt bank. Kontroller at bruker-ID-en stemmer med bankens format."
    ),
    "INVALID_DUE_DATE": "Forfallsdato kan ikke ligge tilbake i tid eller være ugyldig.",
    "INVALID_KID": (
        "KID-nummeret ble avvist av banken. Kontroller at mottakerkontoen har OCR-avtale."
    ),
    "INVALID_OCR": "KID/OCR-referansen er ugyldig eller mottakerkontoen mangler OCR-avtale.",
    "OCR_NOT_SUPPORTED": (
        "Mottakerkontoen har ikke OCR-avtale for KID. Bruk vanlig melding i stedet."
    ),
    "COMPANY_ALREADY_EXISTS": "Selskapet er allerede onboardet hos ZTL.",
    "COMPANY_IS_DISABLED": (
        "Selskapet er deaktivert hos ZTL. Kontakt ZTL support for å åpne det igjen."
    ),
    "COMPANY_DISABLED_FOR_INTERNATIONAL_PAYMENTS": (
        "Utenlandsbetalinger er ikke aktivert for dette selskapet hos ZTL ennå. "
        "Start aktivering av utenlandsbetalinger først."
    ),
    "CONSENT_EXPIRED": "Banksamtykket har utløpt. Opprett et nytt samtykke med BankID.",
    "CONSENT_REVOKED": "Banksamtykket er tilbakekalt. Opprett et nytt samtykke med BankID.",
    "CONSENT_INVALID": (
        "Banksamtykket er ikke gyldig for denne operasjonen. Forny samtykket med BankID."
    ),
    "INSUFFICIENT_FUNDS": "Det er ikke tilstrekkelig dekning på kontoen for denne betalingen.",
    "WEEKEND_CLOSED": (
        "Internasjonal betalingstjeneste er stengt i helgen "
        "(fredag kl. 23:00 til mandag kl. 08:00)."
    ),
    "FX_MARKET_CLOSED": "Valutamarkedet er stengt i helgen. Prøv igjen fra mandag kl. 08:00.",
    "QUOTE_EXPIRED": "Valutakursen har utløpt. Hent en ny valutakurs før du godkjenner betalingen.",
}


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


def _env_or_setting(env_name: str, setting_val: str | None) -> str:
    raw = os.environ.get(env_name)
    if raw is not None:
        return raw.strip()
    return (setting_val or "").strip()


def _secret_env_or_setting(env_name: str, setting_val: Any) -> str:
    raw = os.environ.get(env_name)
    if raw is not None:
        return raw.strip()
    if setting_val is None:
        return ""
    if hasattr(setting_val, "get_secret_value"):
        return str(setting_val.get_secret_value()).strip()
    return str(setting_val).strip()


def resolve_environment() -> str:
    """Return active ZTL environment (``"sandbox"`` or ``"production"``)."""
    raw = os.environ.get("ZTL_ENVIRONMENT")
    if raw is not None and raw.strip():
        normalised = raw.strip().lower()
        if normalised in {"sandbox", "production"}:
            return normalised
    settings = get_settings()
    return settings.ztl_environment


def resolve_credentials() -> ZtlCredentials | None:
    """Resolve ZTL credentials and endpoints for the active environment, or ``None``.

    Sandbox prefers ``ZTL_TEST_CLIENT_ID`` + ``ZTL_TEST_SECRET``, falling back
    to ``ZTL_CLIENT_ID`` + ``ZTL_CLIENT_SECRET`` / ``ZTL_SECRET`` so existing
    single-env deployments and tests work cleanly.
    Production reads strictly ``ZTL_CLIENT_ID`` + ``ZTL_CLIENT_SECRET`` /
    ``ZTL_SECRET`` and never falls back to sandbox test credentials.
    """
    settings = get_settings()
    env_name = resolve_environment()

    if env_name == "production":
        client_id = _env_or_setting("ZTL_CLIENT_ID", settings.ztl_client_id)
        client_secret = _secret_env_or_setting(
            "ZTL_CLIENT_SECRET", settings.ztl_client_secret
        ) or _secret_env_or_setting("ZTL_SECRET", settings.ztl_secret)
        partner_id = _env_or_setting("ZTL_PARTNER_ID", settings.ztl_partner_id) or None
        secret_key_id = _env_or_setting("ZTL_SECRET_KEY_ID", settings.ztl_secret_key_id) or None
        default_api = PRODUCTION_API_BASE_URL
        default_oidc = PRODUCTION_OIDC_BASE_URL
        default_onboarding = PRODUCTION_ONBOARDING_BASE_URL
        default_scope = PRODUCTION_OAUTH_SCOPE
    else:
        client_id = _env_or_setting(
            "ZTL_TEST_CLIENT_ID", settings.ztl_test_client_id
        ) or _env_or_setting("ZTL_CLIENT_ID", settings.ztl_client_id)
        client_secret = (
            _secret_env_or_setting("ZTL_TEST_SECRET", settings.ztl_test_secret)
            or _secret_env_or_setting("ZTL_CLIENT_SECRET", settings.ztl_client_secret)
            or _secret_env_or_setting("ZTL_SECRET", settings.ztl_secret)
        )
        partner_id = (
            _env_or_setting("ZTL_TEST_PARTNER_ID", settings.ztl_test_partner_id)
            or _env_or_setting("ZTL_PARTNER_ID", settings.ztl_partner_id)
            or None
        )
        secret_key_id = (
            _env_or_setting("ZTL_TEST_SECRET_KEY_ID", settings.ztl_test_secret_key_id)
            or _env_or_setting("ZTL_SECRET_KEY_ID", settings.ztl_secret_key_id)
            or None
        )
        default_api = SANDBOX_API_BASE_URL
        default_oidc = SANDBOX_OIDC_BASE_URL
        default_onboarding = SANDBOX_ONBOARDING_BASE_URL
        default_scope = SANDBOX_OAUTH_SCOPE

    if not client_id or not client_secret:
        return None

    api_base = (
        _env_or_setting("ZTL_API_BASE_URL", settings.ztl_api_base_url) or default_api
    ).rstrip("/")
    oidc_base = (
        _env_or_setting("ZTL_OIDC_BASE_URL", settings.ztl_oidc_base_url) or default_oidc
    ).rstrip("/")
    onboarding_base = (
        os.environ.get("ZTL_ONBOARDING_BASE_URL", "").strip() or default_onboarding
    ).rstrip("/")
    oauth_scope = _env_or_setting("ZTL_OAUTH_SCOPE", settings.ztl_oauth_scope) or default_scope

    return ZtlCredentials(
        environment=env_name,
        client_id=client_id,
        client_secret=client_secret,
        partner_id=partner_id,
        secret_key_id=secret_key_id,
        api_base_url=api_base,
        oidc_base_url=oidc_base,
        onboarding_base_url=onboarding_base,
        oauth_scope=oauth_scope,
    )


def _validate_https_url(raw_url: str, *, label: str) -> str:
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)
    if (
        not cleaned
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
        or parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        logger.error("ZTL returned invalid non-HTTPS URL for %s", label)
        raise OpenBankingRemoteError(f"ZTL Payment returnerte en ugyldig nettadresse for {label}")
    return cleaned


def _parse_decimal(raw: Any) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        dec = Decimal(str(raw))
    except InvalidOperation:
        return None
    if not dec.is_finite() or abs(dec.adjusted()) > 15:
        return None
    return dec.quantize(ORE)


def _parse_date(raw: Any) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def _parse_datetime(raw: Any) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return as_utc(datetime.fromisoformat(text))
    except ValueError:
        return None


def _parse_sca(raw: Any) -> ZtlScaChallenge | None:
    if not isinstance(raw, dict):
        return None
    sca_type = str(raw.get("type") or "").strip().lower()
    if sca_type == "redirect":
        url_raw = str(raw.get("url") or "").strip()
        if not url_raw:
            return None
        return ZtlScaChallenge(
            sca_type="redirect",
            url=_validate_https_url(url_raw, label="SCA-redirect"),
        )
    if sca_type == "qr":
        return ZtlScaChallenge(
            sca_type="qr",
            qr_image=str(raw.get("qrImage") or "") or None,
            qr_code=str(raw.get("qrCode") or "") or None,
            qr_type=str(raw.get("qrType") or "") or None,
        )
    return None


def _parse_constraint(raw: Any) -> ZtlBankConstraint | None:
    if not isinstance(raw, dict):
        return None
    return ZtlBankConstraint(
        max_basket_size=int(raw.get("maxBasketSize") or 0),
        max_information_field_length=int(raw.get("maxInformationFieldLength") or 35),
        max_unstructured_remittance_length=int(
            raw.get("maxUnstructuredRemittanceInfoLength") or 107
        ),
        cancel_sca_required=bool(raw.get("cancelSCARequired", True)),
        valid_characters_pattern=(
            str(raw["validInformationFieldCharactersPattern"])
            if raw.get("validInformationFieldCharactersPattern")
            else None
        ),
        ais_max_date_range_months=(
            int(raw["aisMaxDateRangeMonths"])
            if raw.get("aisMaxDateRangeMonths") is not None
            else None
        ),
        ais_max_date_range_note=(
            str(raw["aisMaxDateRangeNote"]) if raw.get("aisMaxDateRangeNote") else None
        ),
        max_bulk_size=(int(raw["maxBulkSize"]) if raw.get("maxBulkSize") is not None else None),
    )


def _parse_payment_status(raw: Any, *, ztl_request_id: str | None = None) -> ZtlPaymentStatus:
    if not isinstance(raw, dict):
        return ZtlPaymentStatus(
            status="Unknown",
            status_reason=None,
            status_reason_text=None,
            timestamp=None,
            ztl_request_id=ztl_request_id,
        )
    return ZtlPaymentStatus(
        status=str(raw.get("status") or "Unknown").strip(),
        status_reason=str(raw["statusReason"]).strip() if raw.get("statusReason") else None,
        status_reason_text=(
            str(raw["statusReasonText"]).strip()[:500] if raw.get("statusReasonText") else None
        ),
        timestamp=_parse_datetime(raw.get("timestamp")),
        ztl_request_id=ztl_request_id,
    )


def _parse_error_detail(response: httpx.Response) -> ZtlErrorDetail:
    ztl_req_id = response.headers.get("ztl-request-id")
    failure_code: str | None = None
    message = ""
    field_errors: list[dict[str, str]] = []
    additional_info: dict[str, Any] = {}

    try:
        body: Any = response.json()
    except ValueError:
        body = None

    if isinstance(body, dict):
        if body.get("ztlRequestId") and not ztl_req_id:
            ztl_req_id = str(body["ztlRequestId"])
        if body.get("failure"):
            failure_code = str(body["failure"]).strip()
        elif body.get("code"):
            failure_code = str(body["code"]).strip()
        message = str(body.get("message") or body.get("reason") or "").strip()
        if isinstance(body.get("additionalInformation"), dict):
            additional_info = dict(body["additionalInformation"])
        if body.get("code") and body.get("path"):
            field_errors.append(
                {
                    "code": str(body.get("code", "")),
                    "reason": str(body.get("reason", "")),
                    "path": str(body.get("path", "")),
                }
            )
        if isinstance(body.get("errors"), list):
            for err in body["errors"]:
                if isinstance(err, dict):
                    field_errors.append(
                        {
                            "code": str(err.get("code", "")),
                            "reason": str(err.get("reason") or err.get("message") or ""),
                            "path": str(err.get("path", "")),
                        }
                    )
    elif isinstance(body, list):
        for item in body:
            if isinstance(item, dict):
                code = str(item.get("code") or "").strip()
                if not failure_code and code:
                    failure_code = code
                field_errors.append(
                    {
                        "code": code,
                        "reason": str(item.get("reason") or item.get("message") or "").strip(),
                        "path": str(item.get("path") or "").strip(),
                    }
                )

    return ZtlErrorDetail(
        http_status=response.status_code,
        failure_code=failure_code,
        ztl_request_id=ztl_req_id,
        message=message[:400],
        field_errors=tuple(field_errors),
        additional_info=additional_info,
    )


def _friendly_ztl_error_message(detail: ZtlErrorDetail, *, action_nb: str) -> str:
    """Translate ZTL structured failure/validation codes into safe Norwegian Bokmål."""
    if detail.failure_code:
        upper = detail.failure_code.upper()
        if upper in _ZTL_FAILURE_MESSAGES:
            return _ZTL_FAILURE_MESSAGES[upper]
        # CamelCase validation codes from 422 arrays (e.g. InvalidBBAN, InvalidDueDate)
        normalised = "".join("_" + ch if ch.isupper() else ch.upper() for ch in detail.failure_code)
        normalised = normalised.lstrip("_").replace("__", "_")
        if normalised in _ZTL_FAILURE_MESSAGES:
            return _ZTL_FAILURE_MESSAGES[normalised]

    if detail.field_errors:
        parts: list[str] = []
        for fe in detail.field_errors[:4]:
            code_u = fe.get("code", "").upper()
            mapped = _ZTL_FAILURE_MESSAGES.get(code_u)
            if not mapped and fe.get("code"):
                snake = "".join("_" + ch if ch.isupper() else ch.upper() for ch in fe["code"])
                mapped = _ZTL_FAILURE_MESSAGES.get(snake.lstrip("_").replace("__", "_"))
            if mapped:
                parts.append(mapped)
            elif fe.get("path") and fe.get("reason"):
                parts.append(f"{fe['path']}: {fe['reason']}")
            elif fe.get("reason"):
                parts.append(fe["reason"])
        if parts:
            return " ".join(parts)

    if detail.http_status == 403:
        return (
            f"ZTL Payment avviste tilgang ved {action_nb}. Kontroller at selskapet er ferdig "
            "onboardet og har rettigheten aktivert."
        )
    if detail.http_status == 404:
        return f"Fant ikke ressursen hos ZTL Payment ved {action_nb}."
    if detail.http_status == 409:
        return (
            f"Konflikt hos ZTL Payment ved {action_nb}. Hent oppdatert status før du prøver igjen."
        )
    if detail.http_status in (400, 422):
        return (
            f"ZTL Payment avviste forespørselen ved {action_nb}. Kontroller feltene og prøv igjen."
        )
    return (
        f"Fikk ikke kontakt med ZTL Payment ved {action_nb}. "
        "Kontroller tilkobling og nøkler, og prøv igjen."
    )


def verify_webhook_signature(
    *,
    raw_body: bytes,
    timestamp_header: str | None,
    signature_header: str | None,
    signing_secret: str,
    authorization_header: str | None = None,
    expected_bearer_token: str | None = None,
    tolerance_seconds: int = 300,
    now_epoch: float | None = None,
) -> tuple[bool, str]:
    """Verify an inbound ZTL webhook request per ZTL V2 webhook specification.

    1. Optional ``Authorization: Bearer {token}`` check (constant-time).
    2. Timestamp window validation (rejects missing/stale/future timestamps).
    3. HMAC-SHA256 over UTF-8 ``{timestamp}.{raw_body}`` using the raw UTF-8
       bytes of ``signing_secret`` (never Base64-decoded), compared in constant
       time against ``v1={hex}``.
    """
    if expected_bearer_token:
        auth = (authorization_header or "").strip()
        expected_auth = f"Bearer {expected_bearer_token.strip()}"
        if not hmac.compare_digest(auth.encode("utf-8"), expected_auth.encode("utf-8")):
            return False, "invalid_bearer_token"

    ts_raw = (timestamp_header or "").strip()
    sig_raw = (signature_header or "").strip()
    if not ts_raw or not sig_raw or not signing_secret:
        return False, "missing_signature_headers"

    try:
        ts_val = int(ts_raw)
    except ValueError:
        return False, "invalid_timestamp"

    current = time.time() if now_epoch is None else now_epoch
    if tolerance_seconds > 0 and abs(current - ts_val) > tolerance_seconds:
        return False, "timestamp_out_of_window"

    if not sig_raw.startswith("v1="):
        return False, "unsupported_signature_version"
    provided_hex = sig_raw[3:].strip().lower()
    if not provided_hex:
        return False, "empty_signature"

    payload_to_sign = ts_raw.encode("utf-8") + b"." + raw_body
    expected_hex = hmac.new(
        signing_secret.encode("utf-8"),
        payload_to_sign,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(provided_hex, expected_hex):
        return False, "signature_mismatch"
    return True, "ok"


class ZtlClient:
    """Async ZTL Payment V2 API client with OAuth2 token caching and 401 retry."""

    def __init__(self) -> None:
        self._token: str | None = None
        self._token_expires_at: float = 0.0
        self._token_cache_key: tuple[str, str, str] | None = None
        self._token_lock = asyncio.Lock()
        self._banks_cache: dict[tuple[str, str], tuple[float, tuple[ZtlSupportedBank, ...]]] = {}

    def clear_caches(self) -> None:
        """Reset cached OAuth token and supported banks (used by tests)."""
        self._token = None
        self._token_expires_at = 0.0
        self._token_cache_key = None
        self._banks_cache.clear()

    def _require_credentials(self) -> ZtlCredentials:
        creds = resolve_credentials()
        if creds is None:
            env = resolve_environment()
            hint_vars = (
                "ZTL_CLIENT_ID og ZTL_CLIENT_SECRET"
                if env == "production"
                else "ZTL_TEST_CLIENT_ID og ZTL_TEST_SECRET"
            )
            raise OpenBankingNotConfiguredError(
                f"ZTL Payment ({env}) er ikke aktivert ennå. Legg inn {hint_vars} i serverens "
                ".env-fil for å slå på automatisk bankkobling (PSD2). I mellomtiden kan du "
                "importere camt.053-kontoutskrifter og OCR/camt.054-filer manuelt."
            )
        return creds

    def _oidc_client(self, base_url: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=base_url, timeout=_HTTP_TIMEOUT)

    def _api_client(self, base_url: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=base_url, timeout=_HTTP_TIMEOUT)

    async def _get_access_token(self, creds: ZtlCredentials, *, force_refresh: bool = False) -> str:
        cache_key = (creds.oidc_base_url, creds.client_id, creds.oauth_scope)
        now = time.monotonic()
        if (
            not force_refresh
            and self._token is not None
            and self._token_cache_key == cache_key
            and now < self._token_expires_at
        ):
            return self._token

        async with self._token_lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._token is not None
                and self._token_cache_key == cache_key
                and now < self._token_expires_at
            ):
                return self._token

            try:
                async with self._oidc_client(creds.oidc_base_url) as client:
                    response = await client.post(
                        "/v2/connect/token",
                        data={
                            "client_id": creds.client_id,
                            "client_secret": creds.client_secret,
                            "grant_type": "client_credentials",
                            "scope": creds.oauth_scope,
                        },
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    response.raise_for_status()
                    body: Any = response.json()
            except (httpx.HTTPError, ValueError) as error:
                status = (
                    error.response.status_code if isinstance(error, httpx.HTTPStatusError) else 0
                )
                logger.error(
                    "ZTL OAuth2 token fetch failed (%s): %s (HTTP %d)",
                    creds.environment,
                    type(error).__name__,
                    status,
                )
                raise OpenBankingRemoteError(
                    "Klarte ikke å autentisere mot ZTL Payment. Kontroller API-nøkler og "
                    "miljø, og prøv igjen."
                ) from error

            if not isinstance(body, dict) or not body.get("access_token"):
                logger.error(
                    "ZTL OAuth2 token response missing access_token (%s)", creds.environment
                )
                raise OpenBankingRemoteError(
                    "ZTL Payment returnerte et ugyldig autentiseringssvar."
                )

            token = str(body["access_token"])
            expires_in = int(body.get("expires_in") or 3600)
            ttl = max(30, expires_in - _TOKEN_REFRESH_MARGIN_SECONDS)
            self._token = token
            self._token_expires_at = time.monotonic() + ttl
            self._token_cache_key = cache_key
            return token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        action_nb: str,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        psu: PsuContext | None = None,
        expect_no_content: bool = False,
        expect_bytes: bool = False,
    ) -> tuple[Any, str | None]:
        """Execute an authenticated ZTL V2 API request with single 401 refresh retry."""
        creds = self._require_credentials()
        last_error: ZtlErrorDetail | None = None

        for attempt in range(2):
            token = await self._get_access_token(creds, force_refresh=(attempt == 1))
            headers: dict[str, str] = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/pdf" if expect_bytes else "application/json",
            }
            if psu is not None:
                headers.update(psu.as_headers())
            if extra_headers:
                headers.update(extra_headers)

            target_base = (
                creds.onboarding_base_url if path.startswith("/onboarding") else creds.api_base_url
            )
            try:
                async with self._api_client(target_base) as client:
                    response = await client.request(
                        method,
                        path,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )
            except httpx.HTTPError as error:
                logger.error(
                    "ZTL API %s %s network failure (%s): %s",
                    method,
                    path,
                    creds.environment,
                    type(error).__name__,
                )
                raise OpenBankingRemoteError(
                    f"Fikk ikke kontakt med ZTL Payment ved {action_nb}. Prøv igjen om et øyeblikk."
                ) from error

            ztl_req_id = response.headers.get("ztl-request-id")
            if response.status_code == 401 and attempt == 0:
                self._token = None
                continue

            if 200 <= response.status_code < 300:
                if expect_no_content or response.status_code == 204 or not response.content:
                    return None, ztl_req_id
                if expect_bytes:
                    return response.content, ztl_req_id
                try:
                    return response.json(), ztl_req_id
                except ValueError as error:
                    logger.error(
                        "ZTL API %s %s returned non-JSON response (ztl-request-id=%s)",
                        method,
                        path,
                        ztl_req_id,
                    )
                    raise OpenBankingRemoteError(
                        f"ZTL Payment returnerte et uleselig svar ved {action_nb}."
                    ) from error

            last_error = _parse_error_detail(response)
            logger.error(
                "ZTL API %s %s failed (%s): HTTP %d failure=%s ztl-request-id=%s",
                method,
                path,
                creds.environment,
                last_error.http_status,
                last_error.failure_code or "none",
                last_error.ztl_request_id or "none",
            )
            self._raise_for_ztl_error(last_error, action_nb=action_nb)

        if last_error is not None:
            self._raise_for_ztl_error(last_error, action_nb=action_nb)
        raise OpenBankingRemoteError(f"Uventet feil fra ZTL Payment ved {action_nb}.")

    def _raise_for_ztl_error(self, detail: ZtlErrorDetail, *, action_nb: str) -> None:
        friendly = _friendly_ztl_error_message(detail, action_nb=action_nb)
        if detail.http_status in (400, 422):
            raise InvalidOpenBankingRequestError(friendly)
        if detail.http_status == 404:
            raise OpenBankingNotFoundError(friendly)
        if detail.http_status == 409:
            err = OpenBankingConflictError(friendly)
            err.ztl_detail = detail  # type: ignore[attr-defined]
            raise err
        if detail.http_status == 403 and "not onboarded" in detail.message.lower():
            raise OpenBankingOnboardingRequiredError(
                "Selskapet er ikke ferdig onboardet hos ZTL ennå. "
                "Fullfør selskapsgodkjenning hos ZTL før du oppretter banksamtykke."
            )
        if (
            detail.http_status == 403
            and detail.failure_code == "COMPANY_DISABLED_FOR_INTERNATIONAL_PAYMENTS"
        ):
            raise OpenBankingConflictError(friendly)
        raise OpenBankingRemoteError(friendly)

    # --- Discovery: banks, countries, currencies, requirements ------------------

    async def list_supported_banks(
        self, country_code: str = "NO", *, force_refresh: bool = False
    ) -> tuple[ZtlSupportedBank, ...]:
        cc = country_code.strip().upper()
        creds = self._require_credentials()
        cache_key = (creds.environment, cc)
        now = time.monotonic()
        if not force_refresh and cache_key in self._banks_cache:
            exp, cached = self._banks_cache[cache_key]
            if now < exp:
                return cached

        raw, _ = await self._request(
            "GET",
            f"/api/v2/banks/{quote(cc, safe='')}/supported",
            action_nb="henting av støttede banker",
        )
        if not isinstance(raw, list):
            raise OpenBankingRemoteError("ZTL Payment returnerte en ugyldig bankliste.")

        banks: list[ZtlSupportedBank] = []
        for row in raw:
            if not isinstance(row, dict):
                continue
            bic = str(row.get("bic") or "").strip().upper()
            name = str(row.get("name") or "").strip()
            if not bic or not name:
                continue
            products = tuple(str(p).strip() for p in (row.get("supportedProducts") or []) if p)
            branches_raw = row.get("branches") or []
            branches: list[ZtlBankBranch] = []
            if isinstance(branches_raw, list):
                for b in branches_raw:
                    if isinstance(b, dict) and b.get("branch"):
                        branches.append(
                            ZtlBankBranch(
                                name=str(b.get("name") or b["branch"]).strip(),
                                branch=str(b["branch"]).strip(),
                                constraints=_parse_constraint(b.get("constraints")),
                            )
                        )
            banks.append(
                ZtlSupportedBank(
                    bic=bic,
                    country_code=str(row.get("countryCode") or cc).strip().upper(),
                    name=name,
                    supported_products=products,
                    constraints=_parse_constraint(row.get("constraints")),
                    platform=str(row["platform"]).strip() if row.get("platform") else None,
                    bank_alliance=(
                        str(row["bankAlliance"]).strip() if row.get("bankAlliance") else None
                    ),
                    branches=tuple(branches),
                )
            )
        banks.sort(key=lambda b: b.name.lower())
        result = tuple(banks)
        self._banks_cache[cache_key] = (now + _BANK_CACHE_TTL_SECONDS, result)
        return result

    async def list_countries(self) -> list[dict[str, str]]:
        raw, _ = await self._request("GET", "/api/country", action_nb="henting av støttede land")
        if not isinstance(raw, list):
            return []
        return [
            {
                "country_code": str(r.get("countryCode") or "").upper(),
                "country_name": str(r.get("countryName") or ""),
            }
            for r in raw
            if isinstance(r, dict) and r.get("countryCode")
        ]

    async def list_currencies(self) -> list[dict[str, Any]]:
        raw, _ = await self._request(
            "GET", "/api/currencies", action_nb="henting av støttede valutaer"
        )
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for r in raw:
            if not isinstance(r, dict) or not r.get("code"):
                continue
            out.append(
                {
                    "code": str(r["code"]).upper(),
                    "currency_name": str(r.get("currencyName") or r["code"]),
                    "iso_scale": int(r.get("isoScale") or 2),
                    "symbol": str(r.get("symbol") or r["code"]),
                    "max_forward_transaction_amount": str(
                        _parse_decimal(r.get("maxForwardTransactionAmount")) or ZERO
                    ),
                }
            )
        return out

    async def get_country_payment_requirements(self, country_code: str) -> dict[str, Any]:
        cc = country_code.strip().upper()
        raw, _ = await self._request(
            "GET",
            f"/api/country/{quote(cc, safe='')}/paymentrequirement",
            action_nb="henting av betalingskrav for mottakerland",
        )
        return raw if isinstance(raw, dict) else {}

    async def list_regulatory_reporting_codes(
        self, country_code: str = "NO"
    ) -> list[dict[str, Any]]:
        cc = country_code.strip().upper()
        raw, _ = await self._request(
            "GET",
            f"/api/v2/payments/regulatory-reporting/codes/{quote(cc, safe='')}",
            action_nb="henting av rapporteringskoder for utenlandsbetaling",
        )
        return raw if isinstance(raw, list) else []

    # --- Company Onboarding -----------------------------------------------------

    async def initiate_onboarding(
        self,
        *,
        country_code: str,
        organization_number: str,
        redirect_url: str,
    ) -> ZtlOnboardingInitiation:
        raw, req_id = await self._request(
            "POST",
            "/onboarding",
            action_nb="oppstart av selskapsgodkjenning (onboarding)",
            json_body={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
                "redirectUrl": redirect_url,
            },
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("url"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig onboarding-svar.")
        return ZtlOnboardingInitiation(
            onboarding_id=str(raw["id"]).strip(),
            url=_validate_https_url(str(raw["url"]), label="onboarding"),
            ztl_request_id=req_id,
        )

    async def get_onboarding_status(self, onboarding_id: str) -> ZtlOnboardingStatus:
        raw, req_id = await self._request(
            "GET",
            f"/onboarding/{quote(onboarding_id, safe='')}/status",
            action_nb="statusoppslag på onboarding",
        )
        return self._parse_onboarding_status(raw, req_id)

    async def get_onboarding_status_by_orgnr(
        self, *, country_code: str, organization_number: str
    ) -> ZtlOnboardingStatus:
        raw, req_id = await self._request(
            "GET",
            "/onboarding/status",
            action_nb="statusoppslag på onboarding via organisasjonsnummer",
            params={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
            },
        )
        return self._parse_onboarding_status(raw, req_id)

    def _parse_onboarding_status(self, raw: Any, req_id: str | None) -> ZtlOnboardingStatus:
        if not isinstance(raw, dict) or not raw.get("status"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig onboarding-statussvar."
            )
        signing_raw = raw.get("signingStatus")
        signing_status: str | None = None
        signers: list[ZtlOnboardingSigner] = []
        if isinstance(signing_raw, dict):
            signing_status = (
                str(signing_raw["onboardingSigningStatus"]).strip()
                if signing_raw.get("onboardingSigningStatus")
                else None
            )
            for s in signing_raw.get("signers") or []:
                if not isinstance(s, dict):
                    continue
                signing_url_raw = str(s.get("signingUrl") or "").strip()
                safe_signing_url: str | None = None
                if signing_url_raw:
                    try:
                        safe_signing_url = _validate_https_url(
                            signing_url_raw, label="signer-lenke"
                        )
                    except OpenBankingRemoteError:
                        safe_signing_url = None
                doc_sig = s.get("documentSignature")
                signed_time = (
                    str(doc_sig.get("signedTime"))
                    if isinstance(doc_sig, dict) and doc_sig.get("signedTime")
                    else None
                )
                # Intentionally omit personalNumber so national IDs are never stored or echoed.
                signers.append(
                    ZtlOnboardingSigner(
                        name=str(s.get("name") or "Signatar").strip(),
                        status=str(s.get("status") or "Unsigned").strip(),
                        signing_url=safe_signing_url,
                        signed_time=signed_time,
                    )
                )
        return ZtlOnboardingStatus(
            status=str(raw["status"]).strip(),
            signing_status=signing_status,
            signers=tuple(signers),
            ztl_request_id=req_id,
        )

    async def cancel_onboarding(self, onboarding_id: str) -> str | None:
        _, req_id = await self._request(
            "POST",
            f"/onboarding/{quote(onboarding_id, safe='')}/cancel",
            action_nb="avbryting av onboarding",
            expect_no_content=True,
        )
        return req_id

    async def enable_international_payments(
        self,
        *,
        country_code: str,
        organization_number: str,
        redirect_url: str,
    ) -> tuple[str | None, str | None]:
        raw, req_id = await self._request(
            "POST",
            "/onboarding/enable-international-payments",
            action_nb="aktivering av utenlandsbetalinger",
            json_body={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
                "redirectUrl": redirect_url,
            },
        )
        url: str | None = None
        if isinstance(raw, dict) and raw.get("url"):
            url = _validate_https_url(str(raw["url"]), label="utenlandsbetaling-onboarding")
        return url, req_id

    async def get_international_payments_status(
        self, *, country_code: str, organization_number: str
    ) -> tuple[str | None, str | None]:
        raw, req_id = await self._request(
            "GET",
            "/onboarding/international-payments-enablement/status",
            action_nb="status for utenlandsbetalinger",
            params={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
            },
        )
        if isinstance(raw, dict) and raw.get("status"):
            return str(raw["status"]).strip(), req_id
        return None, req_id

    # --- Bank Consent -----------------------------------------------------------

    async def create_consent(
        self,
        *,
        user_id: str,
        bic: str,
        callback_url: str,
        organization_number: str,
        psu: PsuContext,
        preferred_sca_method: str = "Redirect",
        bank_branch: str | None = None,
        usage: str = "BUSINESS",
    ) -> ZtlConsentResponse:
        body: dict[str, Any] = {
            "userId": user_id.strip(),
            "bic": bic.strip().upper(),
            "callbackUrl": callback_url,
            "organizationNumber": organization_number.strip(),
            "preferredScaMethod": preferred_sca_method,
            "usage": usage.strip().upper(),
        }
        if bank_branch:
            body["bankBranch"] = bank_branch.strip()
        raw, req_id = await self._request(
            "POST",
            "/api/v2/consents",
            action_nb="opprettelse av banksamtykke",
            json_body=body,
            psu=psu,
        )
        return self._parse_consent_response(raw, req_id)

    async def get_consent(
        self,
        *,
        consent_id: str,
        psu: PsuContext | None = None,
    ) -> ZtlConsentResponse:
        raw, req_id = await self._request(
            "GET",
            "/api/v2/consents",
            action_nb="henting av samtykkestatus",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        return self._parse_consent_response(raw, req_id)

    async def revoke_consent(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
    ) -> str | None:
        _, req_id = await self._request(
            "DELETE",
            "/api/v2/consents",
            action_nb="tilbakekalling av banksamtykke",
            extra_headers={"consent-id": consent_id},
            psu=psu,
            expect_no_content=True,
        )
        return req_id

    def _parse_consent_response(self, raw: Any, req_id: str | None) -> ZtlConsentResponse:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig samtykkesvar.")
        return ZtlConsentResponse(
            consent_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            valid_until=_parse_date(raw.get("validUntil")),
            ztl_request_id=req_id,
        )

    # --- Accounts, Balances & Transactions (AIS) --------------------------------

    async def list_accounts(
        self,
        *,
        consent_id: str,
        psu: PsuContext | None = None,
    ) -> tuple[list[ZtlAccount], str | None]:
        raw, req_id = await self._request(
            "GET",
            "/api/v2/accounts",
            action_nb="henting av bankkontoer",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        rows = raw.get("accounts") if isinstance(raw, dict) else []
        if not isinstance(rows, list):
            rows = []
        accounts: list[ZtlAccount] = []
        for item in rows:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            accounts.append(
                ZtlAccount(
                    account_id=str(item["id"]).strip(),
                    name=str(item["name"]).strip() if item.get("name") else None,
                    bic=str(item["bic"]).strip().upper() if item.get("bic") else None,
                    bban=str(item["bban"]).strip() if item.get("bban") else None,
                    iban=str(item["iban"]).strip().upper() if item.get("iban") else None,
                    country=str(item["country"]).strip().upper() if item.get("country") else None,
                    account_type=str(item["type"]).strip() if item.get("type") else None,
                    currency=str(item.get("currency") or "NOK").strip().upper(),
                    owner_name=str(item["ownerName"]).strip() if item.get("ownerName") else None,
                )
            )
        return accounts, req_id

    async def get_account_balance(
        self,
        *,
        consent_id: str,
        account_id: str,
        psu: PsuContext | None = None,
    ) -> ZtlAccountBalance:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/accounts/{quote(account_id, safe='')}/balance",
            action_nb="henting av kontosaldo",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        bal = raw.get("balance") if isinstance(raw, dict) else {}
        booked = bal.get("booked") if isinstance(bal, dict) else None
        avail = bal.get("available") if isinstance(bal, dict) else None
        return ZtlAccountBalance(
            account_id=str(raw.get("id") or account_id) if isinstance(raw, dict) else account_id,
            booked_amount=_parse_decimal(booked.get("amount"))
            if isinstance(booked, dict)
            else None,
            booked_currency=(
                str(booked["currency"]).strip().upper()
                if isinstance(booked, dict) and booked.get("currency")
                else None
            ),
            available_amount=(
                _parse_decimal(avail.get("amount")) if isinstance(avail, dict) else None
            ),
            available_currency=(
                str(avail["currency"]).strip().upper()
                if isinstance(avail, dict) and avail.get("currency")
                else None
            ),
            ztl_request_id=req_id,
        )

    async def get_account_entries(
        self,
        *,
        consent_id: str,
        account_id: str,
        from_date: date | None = None,
        to_date: date | None = None,
        extended: bool = True,
        psu: PsuContext | None = None,
    ) -> tuple[list[ZtlAccountEntry], str | None]:
        params: dict[str, str] = {}
        if from_date is not None:
            params["fromDate"] = from_date.isoformat()
        if to_date is not None:
            params["toDate"] = to_date.isoformat()
        suffix = "/entries/extended" if extended else "/entries"
        try:
            raw, req_id = await self._request(
                "GET",
                f"/api/v2/accounts/{quote(account_id, safe='')}{suffix}",
                action_nb="henting av kontotransaksjoner",
                params=params or None,
                extra_headers={"consent-id": consent_id},
                psu=psu,
            )
        except (OpenBankingNotFoundError, OpenBankingRemoteError):
            if not extended:
                raise
            raw, req_id = await self._request(
                "GET",
                f"/api/v2/accounts/{quote(account_id, safe='')}/entries",
                action_nb="henting av kontotransaksjoner",
                params=params or None,
                extra_headers={"consent-id": consent_id},
                psu=psu,
            )

        rows = raw.get("accountEntries") if isinstance(raw, dict) else []
        if not isinstance(rows, list):
            rows = []

        entries: list[ZtlAccountEntry] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            posted_raw = row.get("postedAmount")
            posted: dict[str, Any] = posted_raw if isinstance(posted_raw, dict) else {}
            amount = _parse_decimal(posted.get("amount"))
            if amount is None or amount <= ZERO:
                continue
            currency = str(posted.get("currency") or "NOK").strip().upper()
            remit_raw = row.get("remittanceInformation")
            remit: dict[str, Any] = remit_raw if isinstance(remit_raw, dict) else {}
            cred_raw = row.get("creditor")
            cred: dict[str, Any] = cred_raw if isinstance(cred_raw, dict) else {}
            debt_raw = row.get("debtor")
            debt: dict[str, Any] = debt_raw if isinstance(debt_raw, dict) else {}
            entries.append(
                ZtlAccountEntry(
                    transaction_id=(
                        str(row["transactionId"]).strip() if row.get("transactionId") else None
                    ),
                    amount=abs(amount).quantize(ORE),
                    currency=currency,
                    entry_type=str(row.get("type") or "Debit").strip(),
                    status=str(row.get("status") or "Booked").strip(),
                    booking_date=_parse_date(row.get("bookingDateTime")),
                    value_date=_parse_date(row.get("valueDateTime")),
                    purpose_text=(
                        str(row["purposeText"]).strip() if row.get("purposeText") else None
                    ),
                    remittance_reference=(
                        str(remit["reference"]).strip() if remit.get("reference") else None
                    ),
                    remittance_unstructured=(
                        str(remit["unstructured"]).strip() if remit.get("unstructured") else None
                    ),
                    creditor_name=str(cred["name"]).strip() if cred.get("name") else None,
                    creditor_account=(
                        str(cred.get("bban") or cred.get("iban") or "").strip() or None
                    ),
                    debtor_name=str(debt["name"]).strip() if debt.get("name") else None,
                    debtor_account=(
                        str(debt.get("bban") or debt.get("iban") or "").strip() or None
                    ),
                    end_to_end_id=(
                        str(row["endToEndId"]).strip() if row.get("endToEndId") else None
                    ),
                )
            )
        return entries, req_id

    # --- Domestic & Cross-Border Payments (PIS) ---------------------------------

    async def create_domestic_payment(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payload: dict[str, Any],
    ) -> ZtlPaymentCreation:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments",
            action_nb="opprettelse av innenlandsbetaling",
            json_body=payload,
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("paymentId"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig betalingssvar.")
        return ZtlPaymentCreation(
            payment_id=str(raw["paymentId"]).strip(),
            payment_status=_parse_payment_status(raw.get("paymentStatus"), ztl_request_id=req_id),
            ztl_request_id=req_id,
        )

    async def create_cross_border_payment(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payload: dict[str, Any],
    ) -> ZtlPaymentCreation:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments/cross-border",
            action_nb="opprettelse av utenlandsbetaling",
            json_body=payload,
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("paymentId"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig svar for utenlandsbetaling."
            )
        cost_raw = raw.get("costAmount")
        cost_obj: dict[str, Any] = cost_raw if isinstance(cost_raw, dict) else {}
        return ZtlPaymentCreation(
            payment_id=str(raw["paymentId"]).strip(),
            payment_status=_parse_payment_status(raw.get("paymentStatus"), ztl_request_id=req_id),
            cost_amount=_parse_decimal(cost_obj.get("amount")),
            cost_currency=(
                str(cost_obj["currency"]).strip().upper() if cost_obj.get("currency") else None
            ),
            exchange_rate=str(raw["exchangeRate"]).strip() if raw.get("exchangeRate") else None,
            quote_expires_at=_parse_datetime(raw.get("quoteExpiryTime")),
            ztl_request_id=req_id,
        )

    async def approve_payments(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payment_ids: Sequence[str],
        callback_url: str,
        preferred_sca_method: str = "Redirect",
    ) -> ZtlApprovalResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments/approve",
            action_nb="godkjenning av betaling i banken",
            json_body={
                "payments": list(payment_ids),
                "callbackUrl": callback_url,
                "preferredScaMethod": preferred_sca_method,
            },
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig godkjenningssvar.")
        return ZtlApprovalResult(
            approval_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            ztl_request_id=req_id,
        )

    async def get_payment_status(self, payment_id: str) -> ZtlPaymentStatus:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/payments/{quote(payment_id, safe='')}/status",
            action_nb="statusoppslag på betaling",
        )
        return _parse_payment_status(raw, ztl_request_id=req_id)

    async def get_payment_approval_status(
        self,
        *,
        consent_id: str,
        approval_id: str,
        psu: PsuContext,
    ) -> ZtlApprovalResult:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/payments/approve/{quote(approval_id, safe='')}",
            action_nb="statusoppslag på betalingsgodkjenning",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig svar for godkjenningsstatus."
            )
        return ZtlApprovalResult(
            approval_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            ztl_request_id=req_id,
        )

    async def cancel_payment(
        self,
        *,
        consent_id: str,
        payment_id: str,
        callback_url: str,
        psu: PsuContext | None = None,
        preferred_sca_method: str = "Redirect",
    ) -> ZtlCancellationResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments/cancel",
            action_nb="kansellering av betaling",
            json_body={
                "paymentId": payment_id,
                "callbackUrl": callback_url,
                "preferredScaMethod": preferred_sca_method,
            },
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("cancellationRequestStatus"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig kanselleringssvar."
            )
        return ZtlCancellationResult(
            cancellation_id=str(raw["id"]).strip() if raw.get("id") else None,
            cancellation_request_status=str(raw["cancellationRequestStatus"]).strip(),
            current_status=_parse_payment_status(
                raw.get("currentPaymentStatus"), ztl_request_id=req_id
            ),
            sca=_parse_sca(raw.get("sca")),
            reason=str(raw["reason"]).strip() if raw.get("reason") else None,
            ztl_request_id=req_id,
        )

    # --- Payroll (Norway NOK-to-NOK) --------------------------------------------

    async def create_payroll(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payload: dict[str, Any],
    ) -> ZtlPayrollCreation:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payroll",
            action_nb="opprettelse av lønnsutbetaling",
            json_body=payload,
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("payrollId"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig lønnssvar.")
        txs = self._parse_payroll_transactions(raw.get("transactions"))
        return ZtlPayrollCreation(
            payroll_id=str(raw["payrollId"]).strip(),
            transactions=txs,
            ztl_request_id=req_id,
        )

    async def approve_payroll(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payroll_ids: Sequence[str],
        callback_url: str,
    ) -> ZtlApprovalResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payroll/approve",
            action_nb="godkjenning av lønnsutbetaling",
            json_body={"payrolls": list(payroll_ids), "callbackUrl": callback_url},
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig godkjenningssvar for lønn."
            )
        return ZtlApprovalResult(
            approval_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            ztl_request_id=req_id,
        )

    async def get_payroll_status(
        self, payroll_id: str
    ) -> tuple[tuple[ZtlPayrollTxStatus, ...], str | None]:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/payroll/{quote(payroll_id, safe='')}/status",
            action_nb="statusoppslag på lønnsutbetaling",
        )
        rows = raw.get("transactions") if isinstance(raw, dict) else []
        return self._parse_payroll_transactions(rows), req_id

    async def cancel_payroll(
        self,
        *,
        consent_id: str,
        payroll_id: str,
        callback_url: str,
        psu: PsuContext | None = None,
    ) -> ZtlPayrollCancellationResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payroll/cancel",
            action_nb="kansellering av lønnsutbetaling",
            json_body={"payrollId": payroll_id, "callbackUrl": callback_url},
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("cancellationRequestStatus"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig kanselleringssvar for lønn."
            )
        return ZtlPayrollCancellationResult(
            cancellation_id=str(raw["id"]).strip() if raw.get("id") else None,
            cancellation_request_status=str(raw["cancellationRequestStatus"]).strip(),
            current_payroll_status=str(raw.get("currentPayrollStatus") or "Unknown").strip(),
            sca=_parse_sca(raw.get("sca")),
            reason=str(raw["reason"]).strip() if raw.get("reason") else None,
            ztl_request_id=req_id,
        )

    def _parse_payroll_transactions(self, raw: Any) -> tuple[ZtlPayrollTxStatus, ...]:
        if not isinstance(raw, list):
            return ()
        out: list[ZtlPayrollTxStatus] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            out.append(
                ZtlPayrollTxStatus(
                    end_to_end_id=str(item.get("endToEndId") or "").strip(),
                    status=str(item.get("payrollStatus") or "Unknown").strip(),
                    status_reason=(
                        str(item["payrollStatusReason"]).strip()
                        if item.get("payrollStatusReason")
                        else None
                    ),
                    timestamp=_parse_datetime(item.get("timestamp")),
                )
            )
        return tuple(out)


#: Default process-wide ZTL V2 client instance (shares OAuth2 token & bank caches).
ZTL_CLIENT = ZtlClient()


def map_ztl_consent_status(ztl_status: str) -> str:
    """Map ZTL V2 consent enum to Myntos :class:`BankConsentStatus` value."""
    upper = ztl_status.strip().upper()
    if upper == "VALID":
        return "aktiv"
    if upper == "AWAITING_AUTHORIZATION":
        return "venter"
    if upper == "EXPIRED":
        return "utlopt"
    if upper == "REVOKED":
        return "tilbakekalt"
    if upper == "REJECTED":
        return "feilet"
    return "venter"


def canonical_entries_snapshot_bytes(
    *,
    provider: str,
    account_id: str,
    account_number: str,
    from_date: date,
    to_date: date,
    entries: Sequence[ZtlAccountEntry],
    booked_balance: Decimal | None,
    available_balance: Decimal | None,
    currency: str,
) -> bytes:
    """Serialize a synced AIS response as canonical UTF-8 JSON for primary-doc archiving."""
    payload = {
        "schema": "myntos.psd2.statement.v1",
        "provider": provider,
        "externalAccountId": account_id,
        "accountNumber": account_number,
        "currency": currency,
        "fromDate": from_date.isoformat(),
        "toDate": to_date.isoformat(),
        "bookedBalance": str(booked_balance) if booked_balance is not None else None,
        "availableBalance": str(available_balance) if available_balance is not None else None,
        "entries": [
            {
                "transactionId": e.transaction_id,
                "bookingDate": e.booking_date.isoformat() if e.booking_date else None,
                "valueDate": e.value_date.isoformat() if e.value_date else None,
                "amount": str(e.amount),
                "currency": e.currency,
                "type": e.entry_type,
                "status": e.status,
                "purposeText": e.purpose_text,
                "reference": e.remittance_reference,
                "unstructured": e.remittance_unstructured,
                "creditorName": e.creditor_name,
                "debtorName": e.debtor_name,
                "endToEndId": e.end_to_end_id,
            }
            for e in entries
        ],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def default_consent_expiry(valid_until: date | None, valid_days: int) -> datetime:
    """Resolve consent expiry timestamp from ZTL ``validUntil`` or fallback ``valid_days``."""
    if valid_until is not None:
        return as_utc(datetime(valid_until.year, valid_until.month, valid_until.day, 23, 59, 59))
    return utc_now() + timedelta(days=valid_days)
