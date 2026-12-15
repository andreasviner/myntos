"""In-memory sliding-window rate limiters for public auth and invitation routes.

Single-process sliding windows keyed by caller IP (for unauthenticated routes
like registration and password reset) or by user/company id (for company
invitations). State stays strictly in bounded process memory with LRU eviction
so no client IP is ever persisted to the database or written into logs.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque

from fastapi import Request

from myntos.core.config import get_settings
from myntos.domain.altinn.errors import SystemUserRateLimitedError
from myntos.domain.identity.errors import (
    AuthRateLimitedError,
    InvitationRateLimitedError,
)

_HOUR_SECONDS = 3600.0
_MAX_KEYS = 4096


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


_REGISTER_IP_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_PASSWORD_RESET_IP_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_OAUTH_DCR_IP_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_INVITATION_USER_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_INVITATION_COMPANY_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_SYSTEM_USER_USER_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)
_SYSTEM_USER_COMPANY_LIMITER = SlidingWindowLimiter(window_seconds=_HOUR_SECONDS)


def reset_auth_rate_limits() -> None:
    """Clear all auth, invitation, and systembruker sliding-window counters (for tests)."""
    _REGISTER_IP_LIMITER.reset()
    _PASSWORD_RESET_IP_LIMITER.reset()
    _OAUTH_DCR_IP_LIMITER.reset()
    _INVITATION_USER_LIMITER.reset()
    _INVITATION_COMPANY_LIMITER.reset()
    _SYSTEM_USER_USER_LIMITER.reset()
    _SYSTEM_USER_COMPANY_LIMITER.reset()


def client_ip(request: Request) -> str:
    """Return the caller IP resolved by uvicorn's trusted proxy headers."""
    return request.client.host if request.client is not None else "unknown"


def check_register_rate_limit(request: Request) -> None:
    """Enforce the per-IP rolling-hour limit on ``POST /api/v1/auth/register``."""
    limit = get_settings().auth_register_max_per_ip_per_hour
    allowed, _retry = _REGISTER_IP_LIMITER.allow(client_ip(request), limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "for mange registreringsforsøk fra denne tilkoblingen. Vent litt og prøv igjen."
        )


def check_password_reset_rate_limit(request: Request) -> None:
    """Enforce the per-IP rolling-hour limit on ``POST /api/v1/auth/password/forgot``."""
    limit = get_settings().auth_password_reset_max_per_ip_per_hour
    allowed, _retry = _PASSWORD_RESET_IP_LIMITER.allow(client_ip(request), limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "for mange forespørsler om nytt passord. Vent litt og prøv igjen."
        )


def check_oauth_dcr_rate_limit(request: Request) -> None:
    """Enforce the per-IP rolling-hour limit on ``POST /api/v1/oauth/register`` (RFC 7591)."""
    limit = get_settings().oauth_dcr_max_per_ip_per_hour
    allowed, _retry = _OAUTH_DCR_IP_LIMITER.allow(client_ip(request), limit=limit)
    if not allowed:
        raise AuthRateLimitedError(
            "for mange OAuth-klientregistreringer fra denne tilkoblingen. Vent litt og prøv igjen."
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
