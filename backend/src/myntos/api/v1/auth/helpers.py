"""Shared session builders, mail helpers, redirect guards, and OIDC dependencies for auth."""

from __future__ import annotations

import base64
import hashlib
import logging
import re
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from myntos import ext
from myntos.api.deps import DbSession, set_session_cookie
from myntos.auth.oidc import (
    AppleIdentityVerifier,
    OidcClient,
    ProviderMisconfiguredError,
    ProviderNotConfiguredError,
    get_apple_verifier,
    get_oidc_client,
)
from myntos.auth.oidc.providers import LABELS
from myntos.auth.sessions import issue_session
from myntos.core import brand as core_brand
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import Language, normalize_language
from myntos.core.mail import Delivery, Mail, Mailer
from myntos.core.security import is_insecure_production_origin
from myntos.domain.identity import email_tokens, service, totp_service
from myntos.domain.identity.access import permissions_for
from myntos.domain.identity.account_mail import verification_mail
from myntos.domain.identity.email_tokens import IssuedLink
from myntos.domain.identity.favorites import parse_favorite_nav_paths
from myntos.domain.identity.models import (
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    OrganizationMembership,
    User,
    UserIdentity,
)

from .schemas import MembershipResponse, SessionResponse, UserResponse

logger = logging.getLogger("myntos.api.v1.auth")

# The redirect to Google and back has to complete in one sitting; anything older
# than this is an abandoned attempt (or a replay).
OAUTH_ATTEMPT_LIFETIME = timedelta(minutes=15)

# Mobile app OAuth handoff: the callback redirects to the active brand's custom
# scheme (`<scheme>://auth/callback`) with a single-use 2-minute PKCE-bound
# exchange code (never a live session token).
_MOBILE_REDIRECT_PREFIX = "mobile:"
_LINK_SESSION_PREFIX = "link:"
_MOBILE_EXCHANGE_NONCE = "mobile_exchange_v1"
_MOBILE_EXCHANGE_LIFETIME = timedelta(minutes=2)
_APPLE_NATIVE_REPLAY_NONCE = "apple_native_replay_v1"
_APPLE_NATIVE_REPLAY_LIFETIME = timedelta(minutes=30)
_PKCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_MOBILE_OAUTH_PROVIDERS = frozenset(
    {IdentityProvider.GOOGLE, IdentityProvider.MICROSOFT, IdentityProvider.APPLE}
)

# Where a failed flow goes back to, by what it was started for: the page with
# the button that was pressed, so the message is read where it makes sense.
_FAILURE_PAGE: dict[OAuthIntent, str] = {
    OAuthIntent.LOGIN: "/logg-inn/",
    OAuthIntent.SIGNUP: "/registrer/",
    OAuthIntent.LINK: "/konto/",
}


def _user_response(
    user: User, providers: list[IdentityProvider], *, totp_enabled: bool
) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        email_verified=user.email_verified,
        email_released=email_tokens.is_released_placeholder_email(user.email),
        has_password=user.has_password,
        providers=providers,
        totp_enabled=totp_enabled,
        preferred_language=normalize_language(user.preferred_language),
        hide_agent_invite_warning=bool(user.hide_agent_invite_warning),
        hide_psd2_payment_fee_confirm=bool(user.hide_psd2_payment_fee_confirm),
        mottak_direct_account=bool(user.mottak_direct_account),
        favorite_nav_paths=parse_favorite_nav_paths(user.favorite_nav_paths),
    )


async def build_user_response(db: DbSession, user: User) -> UserResponse:
    """Build a :class:`UserResponse` with the user's providers and TOTP state."""
    # Queried rather than reached through ``user.identities``: a lazy load on an
    # AsyncSession raises, and eager-loading it on every request that only needs
    # the user is waste.
    providers = list(
        await db.scalars(select(UserIdentity.provider).where(UserIdentity.user_id == user.id))
    )
    totp_enabled = await totp_service.has_confirmed_totp(db, user.id)
    return _user_response(user, providers, totp_enabled=totp_enabled)


def _membership_response(membership: OrganizationMembership) -> MembershipResponse:
    return MembershipResponse(
        organization_id=membership.organization_id,
        role=membership.role.value,
        permissions=sorted(permission.value for permission in permissions_for(membership.role)),
    )


async def _session_response(
    db: DbSession, user: User, *, session_token: str | None = None
) -> SessionResponse:
    memberships = await service.list_memberships(db, user.id)
    return SessionResponse(
        user=await build_user_response(db, user),
        memberships=[_membership_response(membership) for membership in memberships],
        session_token=session_token,
        features=ext.health_features(),
    )


async def _sign_in(
    db: DbSession,
    request: Request,
    response: Response,
    user: User,
    *,
    want_token: bool,
    auth_method: str = "password",
    mfa_verified: bool = False,
) -> SessionResponse:
    """Issue a session for ``user``, commit it, and build the response body."""
    issued = await issue_session(
        db,
        user,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
        auth_method=auth_method,
        mfa_verified_at=utc_now() if mfa_verified else None,
    )
    set_session_cookie(response, issued.token)
    body = await _session_response(db, user, session_token=issued.token if want_token else None)
    await db.commit()
    return body


def _frontend_link(path: str, token: str) -> str:
    """A link to a frontend page carrying ``token`` in the fragment.

    The fragment rather than the query string, unlike the older invitation
    link: a fragment never leaves the browser, so the token is not in the
    frontend host's access log, not in a Referer header, and not in anything a
    proxy records. A reset link is a password for thirty minutes, and the page
    reads it from ``location.hash`` and posts it, which is all it needs.
    """
    return f"{get_settings().frontend_base_url.rstrip('/')}{path}#token={token}"


def verification_message(link: IssuedLink, *, language: Language | None = None) -> Mail:
    """Build the confirmation email for ``link`` in the account's language."""
    lang = language or normalize_language(link.user.preferred_language)
    return verification_mail(
        to=link.user.email,
        full_name=link.user.full_name,
        url=_frontend_link("/bekreft-epost/", link.token),
        expires_at=as_utc(link.row.expires_at),
        language=lang,
    )


_verification_message = verification_message


async def send_mail_quietly(post: Mailer, mail: Mail) -> Delivery:
    """Send from a background task, where nobody is waiting for the answer.

    The mailers already log and return every failure rather than raising, so
    this exists only to give the task a name in a traceback.
    """
    return await post.send(mail)


_send_quietly = send_mail_quietly


def _resolve_provider(provider: str) -> IdentityProvider:
    """Turn the path segment into a provider, or 404.

    404 rather than 422: ``/auth/nonsense/start`` is simply not a route this
    deployment serves, and a validation error would invite probing for which
    names exist.
    """
    try:
        return IdentityProvider(provider)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="ukjent innloggingsmetode"
        ) from error


def _client_for(provider: str) -> OidcClient:
    """Resolve a provider's client, or answer 503 rather than 500.

    A dependency rather than a direct call, so tests can substitute a stub and
    an unconfigured deployment reports "this sign-in method is unavailable"
    instead of an internal error.
    """
    identity_provider = _resolve_provider(provider)
    try:
        return get_oidc_client(identity_provider)
    except ProviderMisconfiguredError as error:
        # Keep the broken-key cause attached so http_error_handler records it at
        # ERROR on /drift/, while returning a generic localized message without
        # internal filesystem or PEM parsing details.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"innlogging med {LABELS[identity_provider]} er ikke satt opp "
                "i denne installasjonen"
            ),
        ) from error
    except ProviderNotConfiguredError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)
        ) from error


ProviderClient = Annotated[OidcClient, Depends(_client_for)]


def _bankid_client() -> OidcClient:
    """BankID's client, answering 503 when the deployment has none."""
    return _client_for(IdentityProvider.BANKID.value)


BankidClient = Annotated[OidcClient, Depends(_bankid_client)]


def _apple_web_client() -> OidcClient:
    """Sign in with Apple web client, answering 503 when not configured."""
    return _client_for(IdentityProvider.APPLE.value)


AppleWebClient = Annotated[OidcClient, Depends(_apple_web_client)]


def _apple_verifier() -> AppleIdentityVerifier:
    return get_apple_verifier()


AppleVerifier = Annotated[AppleIdentityVerifier, Depends(_apple_verifier)]


def _trusted_redirect_origins() -> frozenset[str]:
    """Origins a post-login redirect may legally target (never open-redirect)."""
    settings = get_settings()
    origins: set[str] = set()
    # ``all_cors_origins`` already includes ``timelister_base_url`` and
    # ``ansatt_base_url`` (and ``frontend_base_url`` when HTTPS in production)
    # while stripping insecure HTTP/loopback URLs in production, keeping
    # redirect targets aligned with CORS/WebAuthn policy.
    frontend_candidate: str | None = settings.frontend_base_url
    if (
        settings.environment == "production"
        and frontend_candidate
        and is_insecure_production_origin(frontend_candidate)
    ):
        frontend_candidate = None
    for raw in (
        frontend_candidate,
        *settings.all_cors_origins,
    ):
        if not raw or raw == "*":
            continue
        parsed = urlparse(raw)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            origins.add(f"{parsed.scheme}://{parsed.netloc}".lower())
    return frozenset(origins)


def _safe_redirect_path(candidate: str | None) -> str | None:
    """Keep only site-relative paths or full URLs on a trusted Myntos portal origin.

    ``/dashboard`` and ``https://timelister.myntos.no/`` (when configured) are
    fine; ``https://evil.example`` and ``//evil.example`` are not. Without this
    the sign-in endpoint would be an open redirect that borrows our domain's
    credibility, and one that carries a fresh session cookie at the moment it
    fires.
    """
    if candidate is None:
        return None
    if "\\" in candidate or any(
        ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F or char in "\u0085\u2028\u2029"
        for char in candidate
    ):
        return None
    if candidate.startswith("/"):
        if candidate.startswith(("//", "/\\")):
            return None
        parsed_rel = urlparse(candidate)
        if parsed_rel.scheme or parsed_rel.netloc:
            return None
        return candidate[:512]
    try:
        parsed = urlparse(candidate)
        _ = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme in {"http", "https"}
        and parsed.netloc
        and parsed.username is None
        and parsed.password is None
    ):
        origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        if origin in _trusted_redirect_origins():
            return parsed._replace(scheme=parsed.scheme.lower()).geturl()[:512]
    return None


def _origin_of_redirect(candidate: str | None) -> str | None:
    """Return a trusted portal origin (scheme://host) for ``candidate``, or ``None``."""
    if not candidate or not candidate.lower().startswith(("http://", "https://")):
        return None
    safe = _safe_redirect_path(candidate)
    if safe is None:
        return None
    parsed = urlparse(safe)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        if origin in _trusted_redirect_origins():
            return f"{parsed.scheme}://{parsed.netloc}"
    return None


def _encode_link_redirect(session_id: int, redirect_to: str | None) -> str:
    """Bind a LINK attempt's ``redirect_to`` column to the initiating ``session_id``."""
    safe = _safe_redirect_path(redirect_to) or "/konto/"
    return f"{_LINK_SESSION_PREFIX}{session_id}:{safe}"[:512]


def _decode_link_redirect(attempt: OAuthLoginAttempt | None) -> tuple[int | None, str | None]:
    """Decode ``(session_id, clean_redirect)`` from a LINK attempt's ``redirect_to``."""
    if attempt is None or not attempt.redirect_to:
        return None, None
    raw = attempt.redirect_to
    if not raw.startswith(_LINK_SESSION_PREFIX):
        return None, raw
    rest = raw[len(_LINK_SESSION_PREFIX) :]
    sid_str, sep, path = rest.partition(":")
    if not sep or not sid_str.isdigit():
        return None, None
    return int(sid_str), _safe_redirect_path(path) or "/konto/"


def _attempt_origin(attempt: OAuthLoginAttempt | None) -> str | None:
    """Return the trusted portal origin that started ``attempt``, if any."""
    if attempt is None or not attempt.redirect_to:
        return None
    if attempt.redirect_to.startswith(_MOBILE_REDIRECT_PREFIX):
        return None
    if attempt.redirect_to.startswith(_LINK_SESSION_PREFIX):
        _, clean = _decode_link_redirect(attempt)
        return _origin_of_redirect(clean)
    return _origin_of_redirect(attempt.redirect_to)


def _frontend_url(path: str, *, origin: str | None = None) -> str:
    """Build a trusted redirect URL from either a site-relative path or trusted portal URL."""
    if path.lower().startswith(("http://", "https://")):
        safe = _safe_redirect_path(path)
        if safe is not None:
            return safe
        return f"{get_settings().frontend_base_url.rstrip('/')}/"
    base = get_settings().frontend_base_url.rstrip("/")
    if origin is not None:
        safe_origin = _origin_of_redirect(origin)
        if safe_origin is not None:
            base = safe_origin.rstrip("/")
    return f"{base}{path}"


def _failed(
    marker: str,
    page: str = "/logg-inn/",
    *,
    origin: str | None = None,
) -> RedirectResponse:
    """Send the browser back to ``page`` with a fixed error marker.

    Never the provider's own message: that text is attacker-influenced and
    would end up reflected in our page.
    """
    return RedirectResponse(
        _frontend_url(f"{page}?error={marker}", origin=origin),
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _mobile_failed(marker: str) -> RedirectResponse:
    """Send the mobile authentication session back with a fixed error marker."""
    return RedirectResponse(
        f"{core_brand.mobile_callback_uri()}?error={marker}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _extract_mobile_challenge(attempt: OAuthLoginAttempt | None) -> str | None:
    """Return the PKCE challenge stored for a mobile OAuth flow, or ``None``."""
    if attempt is None or not attempt.redirect_to:
        return None
    if not attempt.redirect_to.startswith(_MOBILE_REDIRECT_PREFIX):
        return None
    challenge = attempt.redirect_to[len(_MOBILE_REDIRECT_PREFIX) :]
    return challenge if _PKCE_PATTERN.match(challenge) else None


def _clean_optional_org_name(raw: str | None) -> str | None:
    """Strip C0/C1/DEL control chars and Unicode line breaks from optional signup org names."""
    if raw is None:
        return None
    sanitized = "".join(
        " " if (ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u0085\u2028\u2029") else ch
        for ch in raw
    )
    cleaned = " ".join(sanitized.split()).strip()[:255]
    return cleaned or None


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
