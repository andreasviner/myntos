"""Credentials resolution, webhook HMAC verification, snapshots, and HTTP/OAuth2 transport."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import time
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from weakref import WeakKeyDictionary

import httpx

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotConfiguredError,
    OpenBankingNotFoundError,
    OpenBankingOcrNotSupportedError,
    OpenBankingOnboardingRequiredError,
    OpenBankingRateLimitedError,
    OpenBankingRemoteError,
)
from myntos.integrations._http_safety import ResponseTooLargeError, send_bounded_request

from .errors import (
    _friendly_ztl_error_message,
    _is_daily_access_limit_detail,
    _is_expected_user_input_refusal,
    _parse_error_detail,
    _redact_log_message,
    _redact_log_path,
    is_ocr_rejection_detail,
)
from .types import (
    _HTTP_TIMEOUT,
    _TOKEN_REFRESH_MARGIN_SECONDS,
    PRODUCTION_API_BASE_URL,
    PRODUCTION_OAUTH_SCOPE,
    PRODUCTION_OIDC_BASE_URL,
    PRODUCTION_ONBOARDING_BASE_URL,
    SANDBOX_API_BASE_URL,
    SANDBOX_OAUTH_SCOPE,
    SANDBOX_OIDC_BASE_URL,
    SANDBOX_ONBOARDING_BASE_URL,
    PsuContext,
    ZtlAccountEntry,
    ZtlCredentials,
    ZtlErrorDetail,
    ZtlSupportedBank,
    ZtlSupportedCompanyType,
    logger,
)

MAX_PROGRESS_PDF_BYTES = 25 * 1024 * 1024  # 25 MiB cap for cross-border payment PDFs.
_MAX_JSON_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB cap for ZTL JSON API responses.
_MAX_TOKEN_RESPONSE_BYTES = 256 * 1024  # 256 KiB cap for OAuth2 token responses.
_MAX_ERROR_BODY_BYTES = 1024 * 1024


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"unsupported JSON numeric constant: {token}")


def _parse_json_decimal(content: bytes) -> Any:
    """Decode JSON with IEEE-754 floats parsed directly into :class:`Decimal`."""
    return json.loads(
        content.decode("utf-8"),
        parse_float=Decimal,
        parse_constant=_reject_json_constant,
    )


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
        _env_or_setting("ZTL_ONBOARDING_BASE_URL", settings.ztl_onboarding_base_url)
        or default_onboarding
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


def _compare_digest_utf8(left: str, right: str) -> bool:
    """Constant-time string comparison safe against non-ASCII or surrogate characters.

    ``hmac.compare_digest`` raises ``TypeError`` when given ``str`` containing
    non-ASCII code points (such as raw Latin-1 header bytes or UTF-8 text like
    ``æøå``). Comparing UTF-8 ``bytes`` refuses malformed input cleanly instead
    of causing a 500 server error.
    """
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeEncodeError:
        return False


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
        scheme, sep, token = auth.partition(" ")
        if (
            not sep
            or scheme.lower() != "bearer"
            or not _compare_digest_utf8(token.strip(), expected_bearer_token.strip())
        ):
            return False, "invalid_bearer_token"

    ts_raw = (timestamp_header or "").strip()
    sig_raw = (signature_header or "").strip()
    if not ts_raw or not sig_raw or not signing_secret:
        return False, "missing_signature_headers"

    if not ts_raw.isascii():
        return False, "invalid_timestamp"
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
    if not _compare_digest_utf8(provided_hex, expected_hex):
        return False, "signature_mismatch"
    return True, "ok"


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


class _ZtlTransportBase:
    """Core OAuth2 token caching, HTTP transport, 401 retry, and error mapping for ZTL V2."""

    def __init__(self) -> None:
        self._token: str | None = None
        self._token_expires_at: float = 0.0
        self._token_cache_key: tuple[str, str, str, str] | None = None
        self._token_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
            WeakKeyDictionary()
        )
        self._banks_cache: dict[tuple[str, str], tuple[float, tuple[ZtlSupportedBank, ...]]] = {}
        self._company_types_cache: dict[
            tuple[str, str], tuple[float, tuple[ZtlSupportedCompanyType, ...]]
        ] = {}

    def _get_token_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._token_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._token_locks[loop] = lock
        return lock

    def clear_caches(self) -> None:
        """Reset cached OAuth token, supported banks, and supported company types."""
        self._token = None
        self._token_expires_at = 0.0
        self._token_cache_key = None
        self._banks_cache.clear()
        self._company_types_cache.clear()

    def clear_cache(self) -> None:
        """Alias for :meth:`clear_caches`."""
        self.clear_caches()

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
        return httpx.AsyncClient(
            base_url=base_url, timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False
        )

    def _api_client(self, base_url: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=base_url, timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False
        )

    async def _get_access_token(self, creds: ZtlCredentials, *, force_refresh: bool = False) -> str:
        secret_digest = hashlib.sha256(creds.client_secret.encode("utf-8")).hexdigest()[:16]
        cache_key = (creds.oidc_base_url, creds.client_id, creds.oauth_scope, secret_digest)
        now = time.monotonic()
        if (
            not force_refresh
            and self._token is not None
            and self._token_cache_key == cache_key
            and now < self._token_expires_at
        ):
            return self._token

        async with self._get_token_lock():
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
                    response = await send_bounded_request(
                        client,
                        "POST",
                        "/v2/connect/token",
                        max_bytes=_MAX_TOKEN_RESPONSE_BYTES,
                        max_error_bytes=_MAX_TOKEN_RESPONSE_BYTES,
                        data={
                            "client_id": creds.client_id,
                            "client_secret": creds.client_secret,
                            "grant_type": "client_credentials",
                            "scope": creds.oauth_scope,
                        },
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    if not (200 <= response.status_code < 300):
                        response.raise_for_status()
                    body: Any = response.json()
            except ResponseTooLargeError as error:
                logger.error(
                    "ZTL OAuth2 token response exceeded %d bytes (%s, HTTP %d)",
                    error.max_bytes,
                    creds.environment,
                    error.status_code,
                )
                raise OpenBankingRemoteError(
                    "ZTL Payment returnerte et ugyldig autentiseringssvar."
                ) from error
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
            raw_expires = body.get("expires_in")
            try:
                expires_in = (
                    int(raw_expires)
                    if raw_expires is not None and not isinstance(raw_expires, bool)
                    else 3600
                )
            except (TypeError, ValueError):
                expires_in = 3600
            ttl = max(30, expires_in - _TOKEN_REFRESH_MARGIN_SECONDS)
            self._token = token
            self._token_expires_at = time.monotonic() + ttl
            self._token_cache_key = cache_key
            return token

    async def _send_request(
        self,
        method: str,
        path: str,
        *,
        action_nb: str,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        psu: PsuContext | None = None,
        expect_bytes: bool = False,
        max_bytes: int | None = None,
    ) -> tuple[httpx.Response, str | None, ZtlCredentials]:
        """Send an authenticated ZTL V2 HTTP request with single 401 refresh retry."""
        creds = self._require_credentials()
        response: httpx.Response | None = None
        ztl_req_id: str | None = None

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
            effective_max_bytes = max_bytes if max_bytes is not None else _MAX_JSON_RESPONSE_BYTES
            try:
                async with self._api_client(target_base) as client:
                    response = await send_bounded_request(
                        client,
                        method,
                        path,
                        max_bytes=effective_max_bytes,
                        max_error_bytes=_MAX_ERROR_BODY_BYTES,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )
            except ResponseTooLargeError as error:
                logger.error(
                    "ZTL API %s %s response exceeded %d bytes (%s)",
                    method,
                    _redact_log_path(path),
                    error.max_bytes,
                    creds.environment,
                )
                raise OpenBankingRemoteError(
                    f"Svaret fra ZTL Payment ved {action_nb} var for stort."
                ) from error
            except httpx.HTTPError as error:
                logger.error(
                    "ZTL API %s %s network failure (%s): %s",
                    method,
                    _redact_log_path(path),
                    creds.environment,
                    type(error).__name__,
                )
                raise OpenBankingRemoteError(
                    f"Fikk ikke kontakt med ZTL Payment ved {action_nb}. Prøv igjen om et øyeblikk."
                ) from error

            ztl_req_id = response.headers.get("ztl-request-id") or response.headers.get(
                "ztlrequestid"
            )
            if response.status_code == 401 and attempt == 0:
                self._token = None
                continue
            return response, ztl_req_id, creds

        if response is not None:
            return response, ztl_req_id, creds
        raise OpenBankingRemoteError(f"Uventet feil fra ZTL Payment ved {action_nb}.")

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
        max_bytes: int | None = None,
    ) -> tuple[Any, str | None]:
        """Execute an authenticated ZTL V2 API request with single 401 refresh retry."""
        response, ztl_req_id, creds = await self._send_request(
            method,
            path,
            action_nb=action_nb,
            params=params,
            json_body=json_body,
            extra_headers=extra_headers,
            psu=psu,
            expect_bytes=expect_bytes,
            max_bytes=max_bytes,
        )

        if 200 <= response.status_code < 300:
            if expect_no_content or response.status_code == 204 or not response.content:
                return None, ztl_req_id
            if expect_bytes:
                return response.content, ztl_req_id
            try:
                # Parse numbers directly to Decimal so bank balances, entries,
                # and FX rates never pass through binary IEEE-754 floats.
                return _parse_json_decimal(response.content), ztl_req_id
            except (UnicodeDecodeError, ValueError, RecursionError) as error:
                logger.error(
                    "ZTL API %s %s returned non-JSON response (ztl-request-id=%s)",
                    method,
                    _redact_log_path(path),
                    ztl_req_id,
                )
                raise OpenBankingRemoteError(
                    f"ZTL Payment returnerte et uleselig svar ved {action_nb}."
                ) from error

        last_error = _parse_error_detail(response)
        is_expected = _is_expected_user_input_refusal(last_error) or _is_daily_access_limit_detail(
            last_error
        )
        log_fn = logger.warning if is_expected else logger.error
        log_fn(
            "ZTL API %s %s failed (%s): HTTP %d failure=%s reason=%s ztl-request-id=%s",
            method,
            _redact_log_path(path),
            creds.environment,
            last_error.http_status,
            last_error.failure_code or "none",
            _redact_log_message(last_error.message),
            last_error.ztl_request_id or "none",
        )
        self._raise_for_ztl_error(last_error, action_nb=action_nb)
        raise OpenBankingRemoteError(f"Uventet feil fra ZTL Payment ved {action_nb}.")

    def _raise_for_ztl_error(self, detail: ZtlErrorDetail, *, action_nb: str) -> None:
        friendly = _friendly_ztl_error_message(detail, action_nb=action_nb)
        if _is_daily_access_limit_detail(detail):
            rate_err = OpenBankingRateLimitedError(friendly)
            rate_err.ztl_detail = detail  # type: ignore[attr-defined]
            raise rate_err
        if detail.http_status in (400, 422):
            bad_req: InvalidOpenBankingRequestError = (
                OpenBankingOcrNotSupportedError(friendly)
                if is_ocr_rejection_detail(detail)
                else InvalidOpenBankingRequestError(friendly)
            )
            bad_req.ztl_detail = detail  # type: ignore[attr-defined]
            raise bad_req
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
