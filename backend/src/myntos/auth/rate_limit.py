"""In-memory sliding-window rate limiters for public auth and invitation routes.

Single-process sliding windows keyed by caller IP (for unauthenticated routes
like registration and password reset) or by user/company id (for company
invitations). State stays strictly in bounded process memory with LRU eviction
so no client IP is ever persisted to the database or written into logs.
"""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import OrderedDict, deque

from fastapi import Request

from myntos.auth.tokens import hash_token
from myntos.core.config import get_settings
from myntos.domain.altinn.errors import SystemUserRateLimitedError
from myntos.domain.identity.errors import (
    AuthRateLimitedError,
    InvitationRateLimitedError,
)
from myntos.domain.mottak.errors import InboundEmailRateLimitedError
from myntos.domain.notifications.errors import PushDeviceRateLimitedError

_MINUTE_SECONDS = 60.0
_HOUR_SECONDS = 3600.0
_MAX_KEYS = 4096


class DocumentEmailRateLimitedError(AuthRateLimitedError):
    """Too many outbound document emails sent by one user or company."""


class SlidingWindowLimiter:
    """Thread-safe bounded sliding-window rate limiter."""

    def __init__(self, *, window_seconds: float = _HOUR_SECONDS, max_keys: int = _MAX_KEYS) -> None:
        self._window = window_seconds
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def is_limited(self, key: str, *, limit: int, now: float | None = None) -> tuple[bool, int]:
        """Check whether ``key`` has already reached ``limit`` without recording a new hit."""
        if limit <= 0:
            return False, 0
        ts = time.monotonic() if now is None else now
        cutoff = ts - self._window
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                return False, 0
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                self._hits.pop(key, None)
                return False, 0
            if len(bucket) >= limit:
                retry_after = max(1, int(bucket[0] + self._window - ts) + 1)
                return True, retry_after
            return False, 0

    def record(self, key: str, *, now: float | None = None) -> None:
        """Record one event timestamp for ``key`` inside the rolling window."""
        ts = time.monotonic() if now is None else now
        cutoff = ts - self._window
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                while len(self._hits) >= self._max_keys:
                    self._hits.popitem(last=False)
                bucket = deque()
                self._hits[key] = bucket
            else:
                self._hits.move_to_end(key)
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            bucket.append(ts)

    def allow(self, key: str, *, limit: int, now: float | None = None) -> tuple[bool, int]:
        """Record one attempt for ``key`` if under ``limit``.

        Returns ``(allowed, retry_after_seconds)``. A non-positive ``limit``
        disables enforcement for that check.
        """
        if limit <= 0:
            return True, 0
        ts = time.monotonic() if now is None else now
        cutoff = ts - self._window
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                while len(self._hits) >= self._max_keys:
                    self._hits.popitem(last=False)
                bucket = deque()
                self._hits[key] = bucket
            else:
                self._hits.move_to_end(key)
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(bucket[0] + self._window - ts) + 1)
                return False, retry_after
            bucket.append(ts)
            return True, 0


_LOGIN_FAILED_WINDOW_SECONDS = 15 * _MINUTE_SECONDS
_LOGIN_TOTAL_WINDOW_SECONDS = 5 * _MINUTE_SECONDS
_EMAIL_OTP_WINDOW_SECONDS = 15 * _MINUTE_SECONDS
_LOGIN_FAILED_MAX_PER_IP = 20
_LOGIN_TOTAL_MAX_PER_IP = 40

_DOC_MAIL_USER_WINDOW_SECONDS = 10 * _MINUTE_SECONDS
_DOC_MAIL_MAX_PER_USER = 20
_DOC_MAIL_MAX_PER_COMPANY_PER_HOUR = 50

_REGISTER_IP_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_PASSWORD_RESET_IP_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_LOGIN_FAILED_IP_LIMITER = SlidingWindowLimiter(window_seconds=_LOGIN_FAILED_WINDOW_SECONDS)
_LOGIN_TOTAL_IP_LIMITER = SlidingWindowLimiter(window_seconds=_LOGIN_TOTAL_WINDOW_SECONDS)
_EMAIL_OTP_USER_LIMITER = SlidingWindowLimiter(window_seconds=_EMAIL_OTP_WINDOW_SECONDS)
_OAUTH_DCR_IP_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_TOKEN_ENDPOINT_IP_LIMITER = SlidingWindowLimiter(window_seconds=_MINUTE_SECONDS)
_INVITATION_USER_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_INVITATION_COMPANY_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_DOC_MAIL_USER_LIMITER = SlidingWindowLimiter(window_seconds=_DOC_MAIL_USER_WINDOW_SECONDS)
_DOC_MAIL_COMPANY_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_SYSTEM_USER_USER_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_SYSTEM_USER_COMPANY_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_PUSH_DEVICE_CRED_LIMITER = SlidingWindowLimiter(window_seconds=_MINUTE_SECONDS)
_PUSH_DEVICE_IP_LIMITER = SlidingWindowLimiter(window_seconds=_MINUTE_SECONDS)
_INBOUND_EMAIL_WEBHOOK_IP_LIMITER = SlidingWindowLimiter(window_seconds=_MINUTE_SECONDS)
_PUBLIC_TOKEN_IP_LIMITER = SlidingWindowLimiter(window_seconds=_MINUTE_SECONDS)

_INBOUND_EMAIL_WEBHOOK_MAX_PER_IP_PER_MINUTE = 120
_PUBLIC_TOKEN_MAX_PER_IP_PER_MINUTE = 120


def reset_auth_rate_limits() -> None:
    """Clear all auth, invitation, document-mail, systembruker, webhook, and token limiters."""
    _REGISTER_IP_LIMITER.reset()
    _PASSWORD_RESET_IP_LIMITER.reset()
    _LOGIN_FAILED_IP_LIMITER.reset()
    _LOGIN_TOTAL_IP_LIMITER.reset()
    _EMAIL_OTP_USER_LIMITER.reset()
    _OAUTH_DCR_IP_LIMITER.reset()
    _TOKEN_ENDPOINT_IP_LIMITER.reset()
    _INVITATION_USER_LIMITER.reset()
    _INVITATION_COMPANY_LIMITER.reset()
    _DOC_MAIL_USER_LIMITER.reset()
    _DOC_MAIL_COMPANY_LIMITER.reset()
    _SYSTEM_USER_USER_LIMITER.reset()
    _SYSTEM_USER_COMPANY_LIMITER.reset()
    _PUSH_DEVICE_CRED_LIMITER.reset()
    _PUSH_DEVICE_IP_LIMITER.reset()
    _INBOUND_EMAIL_WEBHOOK_IP_LIMITER.reset()
    _PUBLIC_TOKEN_IP_LIMITER.reset()


def client_ip(request: Request) -> str:
    """Return the raw caller IP resolved by uvicorn's trusted proxy headers."""
    return request.client.host if request.client is not None else "unknown"


def normalize_rate_limit_ip(ip: str) -> str:
    """Normalise a client IP for per-IP rate-limit bucketing.

    IPv4 addresses stay host-exact (and IPv4-mapped IPv6 addresses such as
    ``::ffff:198.51.100.42`` collapse to their canonical IPv4 string so
    dual-stack listeners share one bucket). Native IPv6 addresses are masked to
    their ``/64`` network prefix so rotating interface IDs within one
    subscriber allocation cannot bypass per-IP rate limits.
    """
    cleaned = ip.strip()
    if not cleaned:
        return "unknown"
    zone_sep = cleaned.find("%")
    if zone_sep != -1:
        cleaned = cleaned[:zone_sep].strip()
    if not cleaned:
        return "unknown"
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return cleaned
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


def rate_limit_ip(request: Request) -> str:
    """Return the normalised rate-limit bucket key (IPv4 exact, IPv6 ``/64``)."""
    return normalize_rate_limit_ip(client_ip(request))


def check_register_rate_limit(request: Request) -> None:
    """Enforce the per-IP rolling-hour limit on ``POST /api/v1/auth/register``."""
    limit = get_settings().auth_register_max_per_ip_per_hour
    allowed, _retry = _REGISTER_IP_LIMITER.allow(rate_limit_ip(request), limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "for mange registreringsforsøk fra denne tilkoblingen. Vent litt og prøv igjen."
        )


def check_password_reset_rate_limit(request: Request) -> None:
    """Enforce the per-IP rolling-hour limit on ``POST /api/v1/auth/password/forgot``."""
    limit = get_settings().auth_password_reset_max_per_ip_per_hour
    allowed, _retry = _PASSWORD_RESET_IP_LIMITER.allow(rate_limit_ip(request), limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "for mange forespørsler om nytt passord. Vent litt og prøv igjen."
        )


def check_login_rate_limit(request: Request) -> None:
    """Enforce per-IP sliding-window limits on password and 2FA login endpoints.

    Stops password-spraying across distinct email addresses from one IP even
    when no single account reaches its per-account lockout threshold, and sheds
    high-frequency login floods before Argon2id verification runs.
    """
    ip = rate_limit_ip(request)
    failed_limited, _ = _LOGIN_FAILED_IP_LIMITER.is_limited(ip, limit=_LOGIN_FAILED_MAX_PER_IP)
    if failed_limited:
        raise AuthRateLimitedError(
            "for mange innloggingsforsøk fra denne tilkoblingen. Vent litt og prøv igjen."
        )
    allowed_total, _ = _LOGIN_TOTAL_IP_LIMITER.allow(ip, limit=_LOGIN_TOTAL_MAX_PER_IP)
    if not allowed_total:
        raise AuthRateLimitedError(
            "for mange innloggingsforsøk fra denne tilkoblingen. Vent litt og prøv igjen."
        )


def record_failed_login_attempt(request: Request) -> None:
    """Record a failed login or 2FA challenge attempt against the caller's IP."""
    _LOGIN_FAILED_IP_LIMITER.record(rate_limit_ip(request))


def check_email_otp_rate_limit(user_id: int) -> None:
    """Cap emailed 2FA login codes per account to prevent inbox flooding."""
    limit = get_settings().email_otp_max_per_user_per_15m
    allowed, _retry = _EMAIL_OTP_USER_LIMITER.allow(f"u:{user_id}", limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "du har bedt om for mange engangskoder på e-post. Vent litt og prøv igjen."
        )


def check_document_email_rate_limit(*, user_id: int, company_id: int) -> None:
    """Enforce per-user (20 / 10 min) and per-company (50 / hour) caps on outbound doc emails."""
    allowed_user, _ = _DOC_MAIL_USER_LIMITER.allow(f"u:{user_id}", limit=_DOC_MAIL_MAX_PER_USER)
    if not allowed_user:
        raise DocumentEmailRateLimitedError(
            "du har sendt for mange dokument-e-poster på kort tid. Vent litt og prøv igjen."
        )
    allowed_company, _ = _DOC_MAIL_COMPANY_LIMITER.allow(
        f"c:{company_id}", limit=_DOC_MAIL_MAX_PER_COMPANY_PER_HOUR
    )
    if not allowed_company:
        raise DocumentEmailRateLimitedError(
            "selskapet har sendt for mange dokument-e-poster den siste timen. "
            "Vent litt og prøv igjen."
        )


def check_oauth_dcr_rate_limit(request: Request) -> None:
    """Enforce the per-IP rolling-hour limit on ``POST /api/v1/oauth/register`` (RFC 7591)."""
    limit = get_settings().oauth_dcr_max_per_ip_per_hour
    allowed, _retry = _OAUTH_DCR_IP_LIMITER.allow(rate_limit_ip(request), limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "for mange OAuth-klientregistreringer fra denne tilkoblingen. Vent litt og prøv igjen."
        )


def check_token_endpoint_rate_limit(request: Request) -> None:
    """Enforce a pre-DB per-IP rolling-minute cap on public token/revoke routes.

    Runs ahead of ``DbSession`` on ``/oauth/token``, ``/agent/token``, and
    ``/agent/revoke`` so unauthenticated floods shed load in memory rather than
    acquiring PostgreSQL connections.
    """
    limit = get_settings().token_endpoint_max_per_ip_per_minute
    allowed, _retry = _TOKEN_ENDPOINT_IP_LIMITER.allow(rate_limit_ip(request), limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "for mange token-forespørsler fra denne tilkoblingen. Vent litt og prøv igjen."
        )


def check_invitation_rate_limit(
    *,
    user_id: int,
    company_id: int,
    email_verified: bool,
) -> None:
    """Enforce rolling-hour limits on company invitation creation and resends.

    Unverified accounts get a tighter per-user cap so a newly registered spam
    account cannot immediately use our sending domain to email strangers.
    """
    settings = get_settings()
    user_limit = (
        settings.invitation_max_per_user_per_hour
        if email_verified
        else settings.invitation_unverified_max_per_hour
    )
    allowed_user, _ = _INVITATION_USER_LIMITER.allow(f"u:{user_id}", limit=user_limit)
    if not allowed_user:
        if not email_verified:
            raise InvitationRateLimitedError(
                "bekreft e-postadressen din før du sender flere invitasjoner"
            )
        raise InvitationRateLimitedError(
            "du har sendt for mange invitasjoner den siste timen. Vent litt og prøv igjen."
        )

    allowed_company, _ = _INVITATION_COMPANY_LIMITER.allow(
        f"c:{company_id}", limit=settings.invitation_max_per_company_per_hour
    )
    if not allowed_company:
        raise InvitationRateLimitedError(
            "selskapet har sendt for mange invitasjoner den siste timen. Vent litt og prøv igjen."
        )


def check_system_user_rate_limit(*, user_id: int, company_id: int) -> None:
    """Enforce rolling-hour caps on Altinn 3 systembruker request creation.

    Because unverified companies may create a system-user request directly (and
    confirm ownership once Altinn approves it), per-user and per-company limits
    stop automated orgnr probing or flooding of Altinn's vendor request API.
    """
    settings = get_settings()
    allowed_user, _ = _SYSTEM_USER_USER_LIMITER.allow(
        f"u:{user_id}", limit=settings.system_user_max_per_user_per_hour
    )
    if not allowed_user:
        raise SystemUserRateLimitedError(
            "du har opprettet for mange forespørsler om Altinn-systembruker den siste timen. "
            "Vent litt og prøv igjen."
        )

    allowed_company, _ = _SYSTEM_USER_COMPANY_LIMITER.allow(
        f"c:{company_id}", limit=settings.system_user_max_per_company_per_hour
    )
    if not allowed_company:
        raise SystemUserRateLimitedError(
            "selskapet har opprettet for mange forespørsler om Altinn-systembruker den siste "
            "timen. Vent litt og prøv igjen."
        )


def _push_device_credential_key(request: Request) -> str | None:
    """Derive a zero-PII digest key from the caller's session bearer or cookie token."""
    auth_header = request.headers.get("authorization")
    if auth_header:
        scheme, _, value = auth_header.partition(" ")
        token = value.strip()
        if scheme.lower() == "bearer" and token:
            return f"cred:{hash_token(token)[:32]}"
    cookie_token = request.cookies.get(get_settings().session_cookie_name)
    if cookie_token:
        return f"cred:{hash_token(cookie_token)[:32]}"
    return None


def check_push_device_register_rate_limit(request: Request) -> None:
    """Enforce a pre-DB rolling-minute cap on ``PUT /api/v1/account/notifications/devices``.

    Runs as a route dependency *before* ``CurrentUser`` / ``DbSession`` queries
    Neon so a buggy mobile client stuck in a push-token listener loop (for
    example an un-updated iOS binary re-triggering ``addPushTokenListener`` on
    every ``getExpoPushTokenAsync`` call) sheds load in memory with HTTP 429
    rather than saturating the SQLAlchemy connection pool for all users.
    """
    limit = get_settings().push_device_register_max_per_minute
    if limit <= 0:
        return

    ip_key = f"ip:{rate_limit_ip(request)}"
    cred_key = _push_device_credential_key(request)
    if cred_key is not None:
        allowed_cred, retry_cred = _PUSH_DEVICE_CRED_LIMITER.allow(cred_key, limit=limit)
        if not allowed_cred:
            raise PushDeviceRateLimitedError(
                "For mange enhetsregistreringer for push-varsler. Vent litt og prøv igjen.",
                retry_after=retry_cred,
            )
        ip_limit = max(limit * 4, 60)
    else:
        ip_limit = limit

    allowed_ip, retry_ip = _PUSH_DEVICE_IP_LIMITER.allow(ip_key, limit=ip_limit)
    if not allowed_ip:
        raise PushDeviceRateLimitedError(
            "For mange enhetsregistreringer for push-varsler. Vent litt og prøv igjen.",
            retry_after=retry_ip,
        )


def check_inbound_email_webhook_rate_limit(request: Request) -> None:
    """Enforce a pre-body per-IP rolling-minute cap on ``POST /api/v1/webhooks/inbound-email``.

    Runs ahead of ``DbSession`` and ``read_bounded_body`` so unauthenticated
    callers cannot allocate 26 MiB buffers in memory before HMAC checks run.
    """
    allowed, _retry = _INBOUND_EMAIL_WEBHOOK_IP_LIMITER.allow(
        rate_limit_ip(request), limit=_INBOUND_EMAIL_WEBHOOK_MAX_PER_IP_PER_MINUTE
    )
    if not allowed:
        raise InboundEmailRateLimitedError(
            "for mange innkommende e-postforespørsler fra denne tilkoblingen"
        )


def check_public_token_rate_limit(request: Request) -> None:
    """Enforce a pre-DB per-IP rolling-minute cap on public unauthenticated token routes.

    Protects customer document portal links, iCal deadline feeds, and email/invitation
    token endpoints from unauthenticated DB/CPU floods while staying generous for
    legitimate browser sessions and calendar pollers.
    """
    allowed, _retry = _PUBLIC_TOKEN_IP_LIMITER.allow(
        rate_limit_ip(request), limit=_PUBLIC_TOKEN_MAX_PER_IP_PER_MINUTE
    )
    if not allowed:
        raise AuthRateLimitedError(
            "for mange forespørsler fra denne tilkoblingen. Vent litt og prøv igjen."
        )
