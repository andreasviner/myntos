"""Sign-up, sign-in and sign-out.

Several ways in, one account model behind them: an email/password pair, a
Google or Microsoft account, or BankID through a broker. Every way ends with a
session cookie and a membership in at least one organization: signing up
creates one, and an invitation link joins an existing one.

This is Myntos' own login. It says nothing to Skatteetaten: submitting an
MVA-melding still requires a separate ID-porten login by a real person
(:mod:`myntos.auth.idporten`), and that holds for a BankID sign-in too, which is
bought from a broker and is not ID-porten. ID-porten itself is never a way in
here: Digdir's terms do not allow it as a private service's own login.

An account that signs in with BankID signs in with nothing else, because
BankID's terms forbid using a BankID login to set up or restore a sign-in of our
own (docs/integrations/bankid.md). That is why the BankID link starts with a
POST that asks for the password, why a reset request for a BankID account gets
a notice instead of a link, and why leaving BankID goes through a mailed link
(:func:`confirm_switch_to_email`).
"""

import base64
import hashlib
import hmac
import logging
import re
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlparse

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import CursorResult, select, update
from sqlalchemy.exc import IntegrityError

from myntos import ext
from myntos.api.deps import (
    CurrentSession,
    CurrentUser,
    DbSession,
    OptionalSession,
    OptionalUser,
    OutgoingMail,
    bind_flow,
    clear_session_cookie,
    set_session_cookie,
    started_here,
)
from myntos.api.errors import error_code
from myntos.auth import agent_keys, idempotency, rate_limit
from myntos.auth.oidc import (
    AppleIdentityVerifier,
    OidcClient,
    OidcError,
    OidcProfile,
    ProviderNotConfiguredError,
    configured_providers,
    get_apple_verifier,
    get_oidc_client,
    new_pkce_pair,
)
from myntos.auth.oidc.apple import parse_apple_form_user
from myntos.auth.oidc.providers import LABELS
from myntos.auth.sessions import (
    issue_session,
    resolve_session,
    revoke_all_sessions,
    revoke_session,
)
from myntos.auth.tokens import generate_token, hash_token
from myntos.core import brand as core_brand
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import Language, current_language, normalize_language
from myntos.core.mail import Delivery, Mail, Mailer
from myntos.core.turnstile import verify_turnstile
from myntos.domain.identity import (
    biometric_service,
    email_tokens,
    provider_signup,
    service,
    totp_service,
)
from myntos.domain.identity.access import permissions_for
from myntos.domain.identity.account_mail import (
    bankid_sign_in_mail,
    password_reset_mail,
    security_event_mail,
    switched_to_bankid_mail,
    verification_mail,
)
from myntos.domain.identity.email_tokens import BankidNotice, IssuedLink
from myntos.domain.identity.errors import (
    AccountDisabledError,
    BankidAccountError,
    EmailDeliveryUnavailableError,
    IdentityAlreadyLinkedError,
    IdentityError,
    InvalidCredentialsError,
    NoLinkedAccountError,
)
from myntos.domain.identity.models import (
    AgentKeyKind,
    AgentKeyStop,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    OrganizationMembership,
    User,
    UserIdentity,
    UserSession,
)

router = APIRouter(prefix="/auth", tags=["auth"])

logger = logging.getLogger(__name__)

# The redirect to Google and back has to complete in one sitting; anything older
# than this is an abandoned attempt (or a replay).
OAUTH_ATTEMPT_LIFETIME = timedelta(minutes=15)

# Mobile app OAuth handoff: the callback redirects to the active brand's custom
# scheme (`<scheme>://auth/callback`) with a single-use 2-minute PKCE-bound
# exchange code (never a live session token).
_MOBILE_REDIRECT_PREFIX = "mobile:"
_MOBILE_EXCHANGE_NONCE = "mobile_exchange_v1"
_MOBILE_EXCHANGE_LIFETIME = timedelta(minutes=2)
_APPLE_NATIVE_REPLAY_NONCE = "apple_native_replay_v1"
_APPLE_NATIVE_REPLAY_LIFETIME = timedelta(minutes=30)
_PKCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_MOBILE_OAUTH_PROVIDERS = frozenset(
    {IdentityProvider.GOOGLE, IdentityProvider.MICROSOFT, IdentityProvider.APPLE}
)


class UserResponse(BaseModel):
    id: int
    # Plain str rather than EmailStr: a live BankID account whose unconfirmed
    # address was released by the address's real owner holds a synthetic
    # ``@released.invalid`` placeholder until its owner sets a new address on
    # ``/konto/``, and Pydantic's EmailStr refuses RFC 2606 ``.invalid``.
    email: str
    full_name: str
    email_verified: bool
    # True when an unconfirmed BankID email address was released and replaced
    # with an ``@released.invalid`` placeholder until the user enters a real one.
    email_released: bool = False
    # Which ways this account can sign in. The frontend needs it to decide
    # whether to offer "change password" or "set a password".
    has_password: bool
    providers: list[IdentityProvider]
    # Whether confirmed TOTP two-factor authentication is active on this account.
    totp_enabled: bool = False
    # Preferred interface, email, and AI response language ('nb' or 'en').
    preferred_language: Language = "nb"
    # Whether the user chose "Don't show again" on the external-AI invite warning.
    # Never suppresses the separate PSD2 bank-data approval warning.
    hide_agent_invite_warning: bool = False
    # Whether the user chose "Don't show again" on the per-payment PSD2
    # transaction fee confirmation popup (never bypasses the fee agreement gate).
    hide_psd2_payment_fee_confirm: bool = False


class MembershipResponse(BaseModel):
    """The caller's standing on one account.

    Deliberately thin, and it used to be the centre of everything. The account
    is not shown to anybody any more: what a person may do with a set of books
    comes back with the books (``role`` and ``permissions`` on
    :class:`~myntos.api.v1.companies.CompanyResponse`), and what those books
    cost is on them too.

    What is left is the pair the frontend genuinely needs: which account new
    companies would be added to, and whether this caller may add them. The
    name is not here on purpose. An account is routinely called after the first
    company set up under it, and a name like that printed anywhere near a
    different company reads as that company's data having crossed over.
    """

    organization_id: int
    role: str
    permissions: list[str]


class SessionResponse(BaseModel):
    """What the frontend needs after a successful sign-in."""

    user: UserResponse
    memberships: list[MembershipResponse]
    # Populated only when the caller asked for a bearer token. Browser clients
    # get the httpOnly cookie instead and must never see the token in a body
    # their own scripts can read.
    session_token: str | None = None
    # Optional capabilities provided by installed in-process plugins (e.g. ``{"ki": true}``).
    # Mirrors ``GET /api/v1/health`` so signed-in frontends know what is mounted
    # without an extra round trip.
    features: dict[str, bool] = Field(default_factory=ext.health_features)


class RegisterRequest(BaseModel):
    # Email syntax and non-blank full_name are validated in
    # domain/identity/service.py (like password below), so user input mistakes
    # on our novalidate registration form return localized 422 domain refusals
    # (WARNING) instead of English Pydantic 422s logged at ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    # Hard ceiling at 1024 chars before NFKC/Argon2 (SEC-38); finer 256-char
    # policy and localized messages still live in validate_password.
    password: str = Field(max_length=1024)
    full_name: str = Field(max_length=255)
    # Optional: signup creates an organization either way, and most users have
    # no name in mind for it yet.
    organization_name: str | None = Field(default=None, max_length=255)
    preferred_language: Language | None = Field(
        default=None,
        description="Optional preferred language (`nb` or `en`); defaults to request language.",
    )
    issue_bearer_token: bool = False
    invitation_token: str | None = Field(
        default=None,
        max_length=256,
        description=(
            "Optional live company invitation token matching `email`; exempts the "
            "invited signup from Cloudflare Turnstile without consuming the invitation."
        ),
    )
    turnstile_token: str | None = Field(
        default=None,
        max_length=4096,
        description=(
            "Optional Cloudflare Turnstile token, required for open signups when "
            "Turnstile is configured."
        ),
    )


class LoginRequest(BaseModel):
    # Email syntax is validated in domain/identity/service.py so user input
    # mistakes on novalidate login forms return localized 422 domain refusals
    # (WARNING) instead of English Pydantic 422s logged at ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    password: str = Field(max_length=1024)
    issue_bearer_token: bool = False


class TotpChallengeResponse(BaseModel):
    """Returned by ``POST /auth/login`` when the account requires a TOTP code.

    No session cookie is issued yet. The caller submits ``challenge_token`` and
    a 6-digit authenticator code (or single-use recovery code) to
    ``POST /api/v1/auth/login/totp`` before ``expires_at``.
    """

    totp_required: Literal[True] = True
    challenge_token: str
    expires_at: datetime


class TotpLoginRequest(BaseModel):
    """Step 2 of password login for accounts with two-factor authentication."""

    challenge_token: str = Field(min_length=1, max_length=256)
    # 6-digit authenticator code or one of the 10-character recovery codes.
    code: str = Field(min_length=1, max_length=64)
    # Optional override; defaults to whatever ``POST /auth/login`` requested.
    issue_bearer_token: bool | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class InvitationLookupResponse(BaseModel):
    """What a live invitation says about itself, for the welcome page."""

    # The books being shared, which is what an invitation is for. Never the
    # account: the invitee gets access to this company and to nothing else on
    # it.
    company_name: str
    # The address the invitation was sent to. Shown so the recipient knows which
    # account to sign in with; the acceptance is refused for any other.
    email: EmailStr
    role: str
    expires_at: datetime
    # None when the person who sent it has since deleted their account.
    inviter_name: str | None = None
    # Who the inviter addressed it to, when they named somebody. Offered as the
    # name on the account being created, so a person invited by name does not
    # retype what the invitation already says.
    full_name: str | None = None


class ProviderResponse(BaseModel):
    """One federated sign-in method the interface may offer."""

    # Matches the path segment in /auth/{code}/start.
    code: str
    label: str


class ProvidersResponse(BaseModel):
    """Which sign-in methods this deployment offers."""

    password: bool
    # The policy's own number, so the sign-up form can state the rule instead of
    # repeating a literal that drifts the day the setting changes.
    password_min_length: int
    providers: list[ProviderResponse]
    # Whether this deployment sends mail at all. Address confirmation and
    # "forgot your password" are both a link only an inbox can carry, so the
    # interface offers neither when this is false, rather than offering a
    # button that can only fail.
    email_delivery: bool = False
    # Cloudflare Turnstile public site key when bot protection is enabled on
    # this deployment; None when inactive.
    turnstile_site_key: str | None = None


class EmailTokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class ForgotPasswordRequest(BaseModel):
    # Email syntax is validated in domain/identity/email_tokens.py so user
    # input mistakes on the novalidate password-reset form return localized
    # 422 domain refusals (WARNING) instead of English Pydantic 422s logged at
    # ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    turnstile_token: str | None = Field(
        default=None,
        max_length=4096,
        description="Optional Cloudflare Turnstile token, required when Turnstile is configured.",
    )


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(max_length=1024)


class MailSentResponse(BaseModel):
    """Whether a message the caller asked for actually left."""

    sent: bool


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
    db: DbSession, request: Request, response: Response, user: User, *, want_token: bool
) -> SessionResponse:
    """Issue a session for ``user`` and build the response body."""
    issued = await issue_session(
        db,
        user,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
    )
    set_session_cookie(response, issued.token)
    return await _session_response(db, user, session_token=issued.token if want_token else None)


@router.get("/providers")
async def providers(post: OutgoingMail) -> ProvidersResponse:
    """Report the configured sign-in methods, so the UI can hide what is absent.

    Deliberately unauthenticated: the login page has to render before anyone is
    signed in. It reveals only which buttons exist, never a client id.
    """
    settings = get_settings()
    return ProvidersResponse(
        password=True,
        password_min_length=settings.password_min_length,
        providers=[
            ProviderResponse(code=provider.value, label=label)
            for provider, label in configured_providers()
        ],
        # Asked of the mailer the endpoints will actually use, not of the
        # settings, so this can never promise a button the send then refuses.
        email_delivery=post.configured,
        turnstile_site_key=settings.turnstile_site_key if settings.turnstile_configured else None,
    )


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


async def _send_quietly(post: Mailer, mail: Mail) -> Delivery:
    """Send from a background task, where nobody is waiting for the answer.

    The mailers already log and return every failure rather than raising, so
    this exists only to give the task a name in a traceback.
    """
    return await post.send(mail)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> SessionResponse:
    """Create an account with a password, plus the organization that owns its data.

    When the deployment sends mail, a confirmation link goes to the address as
    well. Off the request: signing up must not wait on a mail relay, and the
    account works either way (see :mod:`myntos.domain.identity.email_tokens`
    for what confirming changes).
    """
    rate_limit.check_register_rate_limit(request)
    has_valid_invitation = bool(
        payload.invitation_token
        and await service.invitation_matches_email(
            db, token=payload.invitation_token, email=payload.email
        )
    )
    if not has_valid_invitation:
        await verify_turnstile(
            payload.turnstile_token,
            remote_ip=rate_limit.client_ip(request),
        )
    chosen_lang = payload.preferred_language or current_language()
    user, _ = await service.register_with_password(
        db,
        email=payload.email,
        full_name=payload.full_name,
        password=payload.password,
        organization_name=payload.organization_name,
        preferred_language=chosen_lang,
    )
    if post.configured:
        link = await email_tokens.issue_verification_link(db, user)
        background.add_task(_send_quietly, post, _verification_message(link))
    return await _sign_in(db, request, response, user, want_token=payload.issue_bearer_token)


@router.post("/login")
async def login(
    payload: LoginRequest, request: Request, response: Response, db: DbSession
) -> SessionResponse | TotpChallengeResponse:
    """Sign a person in with their e-mail address and password («Logg inn»).

    A person's way into the web app, and only a person's: it opens a session
    on the whole account, every company the person can open, until it is
    signed out. An agent or a program does not sign in. It works with a key
    the person makes for one company and exchanges at
    ``POST /api/v1/agent/token`` (the myntos-connect skill). That is why this
    route declares no key scope and reads no ``Authorization`` header at all:
    a key is never exchanged for a session (docs/agents-and-api.md rule 3).

    For accounts **without** two-factor authentication, the session comes back
    at once as the ``myntos_session`` cookie, httpOnly, so no script on the
    page can read it. ``issue_bearer_token: true`` also returns the token in
    the body as ``session_token``, for a script or a test that sends
    ``Authorization: Bearer ...`` instead; a browser should never ask for it,
    for the same reason. The rest of the body is what ``GET /api/v1/auth/me``
    answers.

    For accounts **with confirmed TOTP two-factor authentication**, no session
    cookie is issued yet. Instead this route returns
    ``{"totp_required": true, "challenge_token": "...", "expires_at": "..."}``.
    Complete sign-in within five minutes by sending ``challenge_token`` and a
    6-digit authenticator code (or single-use recovery code) to
    ``POST /api/v1/auth/login/totp``.

    Refusals, and what to do about each:

    - 401 ``invalid_credentials``: the address is unknown, the password is
      wrong, or the account has no password (it signs in with Google,
      Microsoft or BankID). One answer for all three, so the route cannot be
      used to find out who has an account. Check the address, or reset the
      password with «Glemt passordet?» on /logg-inn/.
    - 429 ``account_locked``: too many wrong passwords or 2FA codes in a row
      (ten, for fifteen minutes, by default). The right password is refused too
      until the lock runs out, because the lock is on the account and not on
      the guess; a password reset lifts it at once.
    - 403 ``account_disabled``: the account is deactivated.
    - 409 ``bankid_account``: the account signs in with BankID and nothing
      else, so even the right password is not a way in. Sign in with BankID
      (the browser goes to ``/api/v1/auth/bankid/start``).
    """
    user = await service.authenticate_with_password(
        db, email=payload.email, password=payload.password
    )
    if await totp_service.has_confirmed_totp(db, user.id):
        challenge = await totp_service.issue_login_challenge(
            db, user, issue_bearer_token=payload.issue_bearer_token
        )
        return TotpChallengeResponse(
            totp_required=True,
            challenge_token=challenge.token,
            expires_at=challenge.expires_at,
        )
    return await _sign_in(db, request, response, user, want_token=payload.issue_bearer_token)


@router.post("/login/totp")
async def login_totp(
    payload: TotpLoginRequest, request: Request, response: Response, db: DbSession
) -> SessionResponse:
    """Finish password sign-in with a 6-digit TOTP code or recovery code («Bekreft kode»).

    Called after ``POST /api/v1/auth/login`` answered ``totp_required: true``.
    Accepts either a current 6-digit RFC 6238 authenticator code (allowing one
    30-second step of clock skew on either side, and rejecting any code from
    the same or an earlier step already accepted) or one of the account's
    unused single-use recovery codes.

    On success, consumes the challenge and issues the real ``myntos_session``
    cookie (and ``session_token`` if requested). Not callable by agent keys.

    Refusals, and what to do about each:

    - 401 ``invalid_totp_code``: the code did not match, was already used in
      this 30-second window (replay protection), or the recovery code was
      already spent. Each failure counts toward both the 5-attempt challenge
      cap and the account's login lockout.
    - 401 ``invalid_totp_challenge``: the challenge token is unknown, expired
      (5-minute lifetime), already used, or exhausted after 5 failed attempts.
      Sign in again from ``POST /api/v1/auth/login``.
    - 429 ``account_locked``: too many failed login or 2FA attempts; wait for
      the lockout window to pass.
    - 403 ``account_disabled``: the account is deactivated.
    - 409 ``bankid_account``: the account switched to BankID since step 1.
    - 503 ``totp_not_available``: ``TOTP_ENCRYPTION_KEY`` is missing or could
      not decrypt the stored secret; fails closed rather than bypassing 2FA.
    """
    verified = await totp_service.verify_login_challenge(
        db, challenge_token=payload.challenge_token, code=payload.code
    )
    want_token = (
        verified.issue_bearer_token
        if payload.issue_bearer_token is None
        else payload.issue_bearer_token
    )
    return await _sign_in(db, request, response, verified.user, want_token=want_token)


class BiometricChallengeRequest(BaseModel):
    """Request a single-use cryptographic challenge for an enrolled mobile device."""

    device_key_id: str = Field(min_length=16, max_length=256)


class BiometricChallengeResponse(BaseModel):
    """Short-lived challenge the mobile app signs after Face ID / Biometrics succeeds."""

    challenge_token: str
    nonce: str
    expires_at: datetime


class BiometricVerifyRequest(BaseModel):
    """Signed biometric challenge proving possession of the enrolled device key."""

    device_key_id: str = Field(min_length=16, max_length=256)
    challenge_token: str = Field(min_length=16, max_length=256)
    signature: str = Field(
        min_length=32,
        max_length=256,
        description=(
            "Base64-encoded ECDSA-SHA256 signature (ASN.1 DER or 64-byte raw r||s) over "
            "'myntos-biometric-login-v1\\n{device_key_id}\\n{nonce}'."
        ),
    )
    issue_bearer_token: bool = Field(
        default=True,
        description="Return ``session_token`` in the response body for Authorization: Bearer use.",
    )


@router.post("/biometric/challenge")
async def biometric_challenge(
    payload: BiometricChallengeRequest, db: DbSession
) -> BiometricChallengeResponse:
    """Issue a 2-minute single-use challenge for mobile Face ID / Android Biometric sign-in.

    Called by the Myntos mobile app when unlocking or renewing an expired
    session using an enrolled biometric device key. Returns a fresh 256-bit
    ``nonce`` and opaque ``challenge_token``. Not callable by agent keys.

    Refusals:

    - 401 ``invalid_biometric_device``: device key id is unknown or revoked.
    - 403 ``account_disabled``: account is deactivated.
    - 409 ``bankid_account``: account uses BankID only.
    - 429 ``account_locked``: account temporarily locked after too many failed attempts.
    """
    issued = await biometric_service.issue_login_challenge(db, device_key_id=payload.device_key_id)
    return BiometricChallengeResponse(
        challenge_token=issued.challenge_token,
        nonce=issued.nonce,
        expires_at=issued.expires_at,
    )


@router.post("/biometric/verify")
async def biometric_verify(
    payload: BiometricVerifyRequest, request: Request, response: Response, db: DbSession
) -> SessionResponse:
    """Verify a signed biometric challenge and mint a fresh revocable Myntos session.

    Verifies the ECDSA-SHA256 signature against the device's registered NIST
    P-256 public key, consumes the challenge atomically so it can never be
    replayed, and returns the same :class:`SessionResponse` as ``POST /api/v1/
    auth/login`` (with ``session_token`` when ``issue_bearer_token`` is true).
    Not callable by agent keys.

    Refusals:

    - 401 ``invalid_biometric_device``: device key id is unknown or revoked.
    - 401 ``invalid_biometric_challenge``: challenge is unknown, expired, spent,
      or exhausted after 3 failed attempts.
    - 401 ``invalid_biometric_signature``: signature verification failed (counts
      toward both challenge attempts and account lockout).
    - 403 ``account_disabled``: account is deactivated.
    - 409 ``bankid_account``: account switched to BankID.
    - 429 ``account_locked``: account temporarily locked after too many failed attempts.
    """
    user = await biometric_service.verify_login_challenge(
        db,
        device_key_id=payload.device_key_id,
        challenge_token=payload.challenge_token,
        signature=payload.signature,
    )
    return await _sign_in(db, request, response, user, want_token=payload.issue_bearer_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(session: CurrentSession, response: Response) -> None:
    """Sign out: end the session this request was made with («Logg ut»).

    Only this one. The person's other sessions go on, and so does every key
    they made: ending all the others is
    ``POST /api/v1/account/sessions/revoke-others``, and a key is stopped
    with ``POST /api/v1/agent/revoke`` or on the Tilgang page. The cookie is
    cleared in the same answer, 204 with no body.

    Without a live session the answer is 401 with no ``code``. So is a second
    sign-out with the same session, which is already gone; a client can take
    either as signed out. A cookie sent from an origin that is not Myntos's
    own frontend is refused 403 with no ``code``, so another site cannot sign
    a person out. A key is refused (403 ``not_for_agent_keys``): it has no
    session to end, and stops itself with ``POST /api/v1/agent/revoke``.
    """
    revoke_session(session)
    clear_session_cookie(response)


@router.get("/me")
async def me(user: CurrentUser, db: DbSession) -> SessionResponse:
    """Who is signed in: the person, and the accounts they belong to.

    The web app asks this as a page loads, to know whether anybody is signed
    in. 401 with no ``code`` means nobody is: the session expired, was signed
    out, or was never there, and the person signs in again. The body is the
    one ``POST /api/v1/auth/login`` answers, without ``session_token``, which
    is only ever handed out at sign-in.

    ``user.has_password`` and ``user.providers`` say which ways in the account
    has, so a page knows whether to offer changing the password or setting
    one. ``memberships`` are accounts, not companies: the account that owns
    companies is shown to nobody and carries no name here on purpose (see
    ``GET /api/v1/organizations/{organization_id}``). What the person may do
    in a set of books comes with the books, from ``GET /api/v1/companies``.

    A key is refused (403 ``not_for_agent_keys``): this is a session's
    question. A key asks ``GET /api/v1/agent/me``, which names its one
    company, its scopes and its person.
    """
    return await _session_response(db, user)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    payload: ChangePasswordRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> None:
    """Change the password, end every other session, and revoke agent keys & biometric devices.

    Ending other sessions, agent keys (SEC-18), and mobile biometric devices
    (SEC-06) ensures a password change after a suspected compromise actually
    locks an attacker out.

    Refused with 409 ``bankid_account`` for an account that signs in with
    BankID, which has no password and may not be given one this way.
    """
    await service.change_password(
        db, user, current=payload.current_password, new=payload.new_password
    )
    await revoke_all_sessions(db, user.id, except_session_id=session.id)
    await agent_keys.stop_keys(
        db,
        reason=AgentKeyStop.PASSWORD_RESET,
        user_id=user.id,
        kind=AgentKeyKind.AGENT,
    )
    await biometric_service.revoke_all_devices(db, user.id)
    await idempotency.purge_for_user(db, user_id=user.id)
    if post.configured:
        background.add_task(
            _send_quietly,
            post,
            security_event_mail(
                to=user.email,
                full_name=user.full_name,
                event_nb="passordet ditt ble endret",
                event_en="your password was changed",
                url=_frontend_url("/konto/"),
                language=normalize_language(user.preferred_language),
            ),
        )


# --- The address: confirming it, and getting back in through it ---------------
#
# What an unconfirmed account may do is deliberately almost everything. It signs
# in, keeps books, invites and accepts invitations exactly as before this
# existed, because every password account made before it is unconfirmed and
# none of them may be locked out by a feature they never had the chance to use.
# What it does not get is its address vouched for to somebody else: an
# invitation from an unconfirmed account does not name the inviter's address
# (see myntos.api.v1.members), because a question should never go to an address
# nobody has shown is theirs.


@router.post("/email/verify", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(payload: EmailTokenRequest, db: DbSession) -> None:
    """Confirm an address with the link that was mailed to it.

    No session required and none issued: the link may be opened in another
    browser, or fetched by a mail scanner, and neither should end up signed in.
    POST with the token in the body, for the reason the invitation lookup gives.
    """
    await email_tokens.verify_email(db, token=payload.token)


@router.post(
    "/email/release",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Release an unconfirmed email address from a BankID account",
)
async def release_unconfirmed_email(payload: EmailTokenRequest, db: DbSession) -> None:
    """Release an unconfirmed email address held by a BankID signup («Frigjør e-postadresse»).

    Used by the real owner of an email inbox who received a BankID sign-in
    notice with a single-use release link from ``POST /api/v1/auth/password/forgot``
    because someone typed their email address during a BankID registration and
    never confirmed it.

    Replaces the BankID account's unconfirmed email with a unique
    ``@released.invalid`` placeholder and retires every open email token for
    that account, freeing the original address immediately so its real owner
    can sign up with password, Google, Microsoft, Apple, or BankID.

    Honors BankID Merchant Terms § 7.2 (no ID-veksling): requires no session,
    issues no session, sets no password, reveals nothing about the BankID
    account, and leaves the BankID account's identity, memberships, and books
    untouched. The BankID user can enter their own email address later via
    ``PUT /api/v1/account/email`` on ``/konto/``. Closed to API keys.

    Refusals:

    - 400 ``invalid_email_token``: the link is unknown, expired, already used,
      superseded, belongs to another purpose, or the email address has since
      been confirmed (verified BankID addresses can never be released).
    """
    await email_tokens.release_unconfirmed_bankid_email(db, token=payload.token)


@router.post("/email/verification", status_code=status.HTTP_202_ACCEPTED)
async def send_verification(
    user: CurrentUser, db: DbSession, post: OutgoingMail
) -> MailSentResponse:
    """Mail the signed-in account a fresh confirmation link.

    Inline, unlike the one sent at signup: the person pressed a button and is
    waiting to hear whether it went, which is the invitation's reasoning. The
    previous link stops working, so only the newest message is live.
    """
    if not post.configured:
        raise EmailDeliveryUnavailableError("denne installasjonen sender ikke e-post")
    link = await email_tokens.issue_verification_link(db, user, enforce_cooldown=True)
    delivery = await post.send(_verification_message(link))
    return MailSentResponse(sent=delivery.sent)


@router.post(
    "/password/forgot",
    status_code=status.HTTP_202_ACCEPTED,
    response_class=Response,
)
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> Response:
    """Mail a reset link to ``email`` if it has an account. Never say whether it does.

    The same 202 and the same empty body for an address with an account, one
    without, a deactivated one and one that has hit the hourly cap. The message
    is sent in a background task, after the response, so the time a relay takes
    to answer is not a second way of saying the same thing. The remaining
    difference is spelled out in
    :func:`myntos.domain.identity.email_tokens.request_password_reset`.

    Returns an explicit empty :class:`Response` rather than ``None`` because
    FastAPI serialises ``None`` on a 202 into JSON ``null`` instead of an empty
    body.

    A deployment that sends no mail answers 503 before looking anything up:
    that is a fact about the deployment, the same for every address.

    An account that signs in with BankID gets the same 202 and a message that
    says so, with a link to the login page and nothing that sets a password
    (:func:`myntos.domain.identity.account_mail.bankid_sign_in_mail`). If that
    BankID account's email address has never been confirmed, the message also
    includes a single-use link to ``/frigjor-epost/`` so the real owner of the
    inbox can release their address without gaining access to the BankID
    account.
    """
    if not post.configured:
        raise EmailDeliveryUnavailableError("denne installasjonen sender ikke e-post")
    rate_limit.check_password_reset_rate_limit(request)
    await verify_turnstile(
        payload.turnstile_token,
        remote_ip=rate_limit.client_ip(request),
    )
    link = await email_tokens.request_password_reset(db, email=payload.email)
    if link is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)
    if isinstance(link, BankidNotice):
        mail_lang = normalize_language(link.user.preferred_language)
        if current_language() == "en":
            mail_lang = "en"
        release_url = (
            _frontend_link("/frigjor-epost/", link.release_token)
            if link.release_token is not None
            else None
        )
        release_minutes = (
            get_settings().password_reset_lifetime_minutes
            if link.release_token is not None
            else None
        )
        background.add_task(
            _send_quietly,
            post,
            bankid_sign_in_mail(
                to=link.user.email,
                # Do not disclose the BankID holder's name to an unconfirmed inbox.
                full_name=None if link.release_token is not None else link.user.full_name,
                url=_frontend_url("/logg-inn/"),
                release_url=release_url,
                release_minutes=release_minutes,
                language=mail_lang,
            ),
        )
        return Response(status_code=status.HTTP_202_ACCEPTED)
    mail_lang = normalize_language(link.user.preferred_language)
    if current_language() == "en":
        mail_lang = "en"
    background.add_task(
        _send_quietly,
        post,
        password_reset_mail(
            to=link.user.email,
            full_name=link.user.full_name,
            url=_frontend_link("/nytt-passord/", link.token),
            minutes=get_settings().password_reset_lifetime_minutes,
            language=mail_lang,
        ),
    )
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(payload: ResetPasswordRequest, db: DbSession) -> None:
    """Set a new password with a reset link, and sign the account out everywhere.

    Every session ends, with no exception for the caller's own: unlike a
    password change, nobody here has proved they were the one signed in. A
    reset is what somebody does when they think another person has their
    password, and leaving that person's session alive would make it theatre.
    No session is issued either; the person signs in with the new password,
    which is also the proof that they typed what they meant to. Two-factor
    authentication (TOTP and recovery codes) stays active after a password
    reset so a compromised email inbox cannot bypass 2FA; only pending login
    challenges from the old password are discarded.

    A link for an account that signs in with BankID is refused with 409
    ``bankid_account``, however it came to exist.
    """
    user = await email_tokens.reset_password(
        db, token=payload.token, new_password=payload.new_password
    )
    await revoke_all_sessions(db, user.id)
    # Revoke enrolled mobile biometric devices as well as sessions and agent keys
    # so a compromise-driven password reset invalidates every credential.
    await biometric_service.revoke_all_devices(db, user.id)
    # And every key, for the same reason: whoever had the password could have
    # made one, and a key outlives the session it was made in.
    await agent_keys.stop_keys(db, reason=AgentKeyStop.PASSWORD_RESET, user_id=user.id)
    await idempotency.purge_for_user(db, user_id=user.id)


@router.post("/switch-to-email/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_switch_to_email(payload: ResetPasswordRequest, db: DbSession) -> None:
    """Finish moving a BankID account to e-mail and password, with the mailed link.

    The link from ``POST /account/switch-to-email``, opened at /bytt-til-epost/.
    This, and not the request, is when BankID stops working: the password is
    set, the BankID link deleted and the address confirmed together, because
    the link is the proof that the inbox is the person's, and BankID must not
    be what makes the password (docs/integrations/bankid.md).

    Every session ends, the caller's included, for the reason a reset gives:
    nobody here proved they were the one signed in, and the sessions BankID
    opened were opened by a way in that no longer exists. No session is issued;
    the person signs in with the new password. Same body as a reset, because
    it is the same question: which link, and which password.
    """
    user = await email_tokens.complete_switch_to_email(
        db, token=payload.token, new_password=payload.new_password
    )
    await revoke_all_sessions(db, user.id)
    await biometric_service.revoke_all_devices(db, user.id)
    await agent_keys.stop_keys(
        db,
        reason=AgentKeyStop.PASSWORD_RESET,
        user_id=user.id,
        kind=AgentKeyKind.AGENT,
    )
    await idempotency.purge_for_user(db, user_id=user.id)


@router.post("/invitations/lookup")
async def lookup_invitation(
    payload: AcceptInvitationRequest, db: DbSession
) -> InvitationLookupResponse:
    """Describe an invitation without accepting it, and without a session.

    The page an invitation link opens has to say who is asking and into what
    before it asks anybody to create an account. Everything it answers is
    already in the email the reader is holding, so the token buys no information
    it did not carry; an unusable token gets one refusal for every reason, so a
    guessed one cannot be told from a spent one.

    POST rather than GET, with the token in the body, for the reason the
    acceptance is a POST: a secret in a query string ends up in access logs,
    browser history and Referer headers.
    """
    described = await service.describe_invitation(db, token=payload.token)
    return InvitationLookupResponse(
        company_name=described.company_name,
        email=described.email,
        role=described.role.value,
        expires_at=described.expires_at,
        inviter_name=described.inviter_name,
        full_name=described.full_name,
    )


@router.post("/invitations/accept")
async def accept_invitation(
    payload: AcceptInvitationRequest, user: CurrentUser, db: DbSession, post: OutgoingMail
) -> SessionResponse:
    """Take up an invitation to one company's books.

    Requires being signed in: the invitation grants access *to an account of
    your own*, so that account has to exist first. A recipient without one
    registers (or signs in with Google) using the invited address, then comes
    back here.

    What it grants is the invited company and nothing else. The invitee does
    not join the sender's account, cannot see its other companies, and cannot
    add companies to it.
    """
    await service.accept_invitation(
        db,
        token=payload.token,
        user=user,
        require_verified_email=post.configured,
    )
    return await _session_response(db, user)


# --- Federated sign-in (Google, Microsoft, BankID) -------------------------------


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
    try:
        return get_oidc_client(_resolve_provider(provider))
    except ProviderNotConfiguredError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)
        ) from error


ProviderClient = Annotated[OidcClient, Depends(_client_for)]


def _trusted_redirect_origins() -> frozenset[str]:
    """Origins a post-login redirect may legally target (never open-redirect)."""
    settings = get_settings()
    origins: set[str] = set()
    for raw in (
        settings.frontend_base_url,
        settings.timelister_base_url,
        settings.ansatt_base_url,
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
    if "\\" in candidate or any(ord(char) < 0x20 or ord(char) == 0x7F for char in candidate):
        return None
    if candidate.startswith("/"):
        if candidate.startswith(("//", "/\\")):
            return None
        return candidate[:512]
    parsed = urlparse(candidate)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        if origin in _trusted_redirect_origins():
            return candidate[:512]
    return None


@router.get("/{provider}/start")
async def provider_start(
    provider: str,
    client: ProviderClient,
    db: DbSession,
    signed_in: OptionalUser,
    redirect_to: str | None = None,
    intent: OAuthIntent = OAuthIntent.LOGIN,
    lang: Language | None = None,
    mobile_challenge: str | None = None,
) -> RedirectResponse:
    """Begin a federated sign-in flow, a BankID signup, or a link from /konto/.

    The browser is sent to the provider; ``state``, ``nonce`` and the PKCE
    verifier are parked in the database so the callback can be matched to this
    attempt, and to this provider, so a callback cannot be replayed against a
    different one.

    When ``mobile_challenge`` (an RFC 7636 S256 PKCE challenge) is provided for
    a Google or Microsoft ``login`` flow, the callback redirects back to the
    mobile app (``myntos://auth/callback``) with a short-lived single-use
    exchange code instead of setting a web session cookie.

    ``intent=link`` needs somebody signed in, and records who: the callback
    attaches the identity to that account and to no other. Without a session
    it goes back to /konto/, which sends a signed-out visitor to the login page.

    Two links are refused here rather than at the callback, so nobody is sent
    through a provider only to be told no. **BankID**, because linking it
    removes the password and every other way in, and a GET is something anybody
    can put in front of a signed-in browser: it starts from
    :func:`start_bankid_link` instead, which asks for the password first. And
    **anything on a BankID account**, which signs in with BankID and nothing
    else.
    """
    identity_provider = _resolve_provider(provider)
    owner_id: int | None = None
    is_mobile = mobile_challenge is not None
    if is_mobile:
        if (
            intent is not OAuthIntent.LOGIN
            or identity_provider not in _MOBILE_OAUTH_PROVIDERS
            or not _PKCE_PATTERN.match(mobile_challenge or "")
        ):
            return _mobile_failed("innlogging_ikke_mulig")
    elif intent is OAuthIntent.LINK:
        if signed_in is None:
            return _failed("innlogging_utlopt", _FAILURE_PAGE[intent])
        # Linking any external identity provider requires POST + re-authentication
        # (POST /api/v1/auth/{provider}/link), never a bare GET redirect (SEC-06).
        return _failed("bytte_ikke_bekreftet", _FAILURE_PAGE[intent])

    ui_locales = lang or (
        normalize_language(signed_in.preferred_language)
        if signed_in is not None
        else current_language()
    )
    try:
        url, state = await _begin(
            db,
            client,
            identity_provider,
            intent=intent,
            owner_id=owner_id,
            redirect_to=redirect_to,
            ui_locales=ui_locales,
            raw_redirect_to=(f"{_MOBILE_REDIRECT_PREFIX}{mobile_challenge}" if is_mobile else None),
        )
    except OidcError:
        # The provider's discovery document could not be read. Roll back the
        # flushed attempt row so failed starts do not leave orphaned rows.
        await db.rollback()
        logger.exception("could not start a %s sign-in", identity_provider.value)
        if is_mobile:
            return _mobile_failed("innlogging_ikke_mulig")
        return _failed("innlogging_ikke_mulig", _FAILURE_PAGE[intent])
    # 303: the browser must follow this with GET regardless of how it arrived.
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    bind_flow(
        response,
        state,
        OAUTH_ATTEMPT_LIFETIME,
        cross_site_post=(identity_provider is IdentityProvider.APPLE),
    )
    return response


async def _begin(
    db: DbSession,
    client: OidcClient,
    provider: IdentityProvider,
    *,
    intent: OAuthIntent,
    owner_id: int | None,
    redirect_to: str | None,
    ui_locales: Language = "nb",
    raw_redirect_to: str | None = None,
) -> tuple[str, str]:
    """Park a new attempt and return the provider URL to send the browser to.

    And the attempt's ``state``, which the caller ties to the browser
    (:func:`myntos.api.deps.bind_flow`) on whatever response it sends.

    Raises :class:`OidcError` when the provider's discovery document cannot be
    read; what to answer then depends on whether a browser is being redirected
    or a page is waiting for JSON.
    """
    pkce = new_pkce_pair()
    now = utc_now()
    attempt = OAuthLoginAttempt(
        provider=provider,
        state=generate_token(),
        nonce=generate_token(),
        code_verifier=pkce.verifier,
        redirect_to=(
            raw_redirect_to if raw_redirect_to is not None else _safe_redirect_path(redirect_to)
        ),
        created_at=now,
        expires_at=now + OAUTH_ATTEMPT_LIFETIME,
        intent=intent,
        user_id=owner_id,
    )
    db.add(attempt)
    await db.flush()
    if ui_locales != "nb":
        url = await client.authorization_url(
            state=attempt.state,
            nonce=attempt.nonce,
            code_challenge=pkce.challenge,
            ui_locales=ui_locales,
        )
    else:
        url = await client.authorization_url(
            state=attempt.state,
            nonce=attempt.nonce,
            code_challenge=pkce.challenge,
        )
    return url, attempt.state


class BankidLinkRequest(BaseModel):
    # Required when the account has a password, ignored when it has none, as
    # for deleting the account: see myntos.domain.identity.service.confirm_identity.
    password: str | None = Field(default=None, max_length=1024)
    # Required when confirmed TOTP is enabled on the account (SEC-06).
    totp_code: str | None = Field(default=None, max_length=64)
    # Where the browser goes once the switch is done. Kept only if site-relative.
    redirect_to: str | None = Field(default=None, max_length=512)


class AuthorizationUrlResponse(BaseModel):
    """Where to send the browser next: the provider's own page."""

    authorization_url: str


def _bankid_client() -> OidcClient:
    """BankID's client, answering 503 when the deployment has none."""
    return _client_for(IdentityProvider.BANKID.value)


BankidClient = Annotated[OidcClient, Depends(_bankid_client)]


@router.post("/bankid/link")
async def start_bankid_link(
    payload: BankidLinkRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    client: BankidClient,
    response: Response,
) -> AuthorizationUrlResponse:
    """Begin switching the signed-in account to BankID, once its owner has proved it.

    Linking BankID is a switch: when the callback completes, the password and
    every other provider are gone and every other session is ended, and from
    then on the account signs in with BankID only (docs/integrations/bankid.md).
    The page says so before this is called and asks for a confirmation.

    The proof is the deletion's, because the stakes are: a hijacked session
    that could do this would link its own BankID, wipe the owner's password and
    sign the owner out everywhere, and the account would be the attacker's for
    good. So the password is required on an account that has one, and a login
    in the last ten minutes on one that does not. A POST, so the cookie's
    origin check applies, which a GET to ``/auth/bankid/start`` would not.

    Answers with the BankID URL for the page to send the browser to, rather
    than a redirect a fetch would follow invisibly. Refused with 409
    ``identity_already_linked`` for an account that signs in with BankID already.
    """
    if await service.is_bankid_account(db, user.id):
        raise IdentityAlreadyLinkedError("kontoen logger allerede inn med BankID")
    await service.confirm_identity(
        db, user, password=payload.password, session=session, action="bytte til BankID"
    )
    await totp_service.verify_second_factor(db, user, code=payload.totp_code)
    try:
        url, state = await _begin(
            db,
            client,
            IdentityProvider.BANKID,
            intent=OAuthIntent.LINK,
            owner_id=user.id,
            redirect_to=payload.redirect_to,
            ui_locales=normalize_language(user.preferred_language),
        )
    except OidcError as error:
        logger.exception("could not start a bankid link")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "innloggingen med BankID kunne ikke starte. Det er en feil hos oss, ikke hos deg."
            ),
        ) from error
    bind_flow(response, state, OAUTH_ATTEMPT_LIFETIME)
    return AuthorizationUrlResponse(authorization_url=url)


@router.post("/{provider}/link")
async def start_provider_link(
    provider: str,
    payload: BankidLinkRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    client: ProviderClient,
    response: Response,
) -> AuthorizationUrlResponse:
    """Begin linking a Google or Microsoft identity after re-authentication (SEC-06).

    Requires password (or recent login for passwordless accounts) plus active
    TOTP when 2FA is enabled, binds the OAuth state to the browser cookie, and
    returns the provider authorization URL for redirect. Closed to API keys.
    """
    identity_provider = _resolve_provider(provider)
    if identity_provider is IdentityProvider.BANKID:
        return await start_bankid_link(payload, user, session, db, client, response)
    if await service.is_bankid_account(db, user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID, og bare med BankID, så ingen annen innlogging kan "
            "kobles til. Vil du heller bruke e-post, velg «Bytt til innlogging med e-post» først."
        )
    await service.confirm_identity(
        db,
        user,
        password=payload.password,
        session=session,
        action=f"koble til {LABELS[identity_provider]}",
    )
    await totp_service.verify_second_factor(db, user, code=payload.totp_code)
    try:
        url, state = await _begin(
            db,
            client,
            identity_provider,
            intent=OAuthIntent.LINK,
            owner_id=user.id,
            redirect_to=payload.redirect_to,
            ui_locales=normalize_language(user.preferred_language),
        )
    except OidcError as error:
        logger.exception("could not start a %s link", identity_provider.value)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="innloggingen kunne ikke starte. Det er en feil hos oss, ikke hos deg.",
        ) from error
    bind_flow(
        response,
        state,
        OAUTH_ATTEMPT_LIFETIME,
        cross_site_post=(identity_provider is IdentityProvider.APPLE),
    )
    return AuthorizationUrlResponse(authorization_url=url)


def _frontend_url(path: str) -> str:
    """Build a trusted redirect URL from either a site-relative path or trusted portal URL."""
    if path.startswith(("http://", "https://")):
        safe = _safe_redirect_path(path)
        if safe is not None:
            return safe
        return f"{get_settings().frontend_base_url.rstrip('/')}/"
    return f"{get_settings().frontend_base_url.rstrip('/')}{path}"


# Where a failed flow goes back to, by what it was started for: the page with
# the button that was pressed, so the message is read where it makes sense.
_FAILURE_PAGE: dict[OAuthIntent, str] = {
    OAuthIntent.LOGIN: "/logg-inn/",
    OAuthIntent.SIGNUP: "/registrer/",
    OAuthIntent.LINK: "/konto/",
}


def _failed(marker: str, page: str = "/logg-inn/") -> RedirectResponse:
    """Send the browser back to ``page`` with a fixed error marker.

    Never the provider's own message: that text is attacker-influenced and
    would end up reflected in our page.
    """
    return RedirectResponse(
        _frontend_url(f"{page}?error={marker}"), status_code=status.HTTP_303_SEE_OTHER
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


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _apple_web_client() -> OidcClient:
    """Sign in with Apple web client, answering 503 when not configured."""
    return _client_for(IdentityProvider.APPLE.value)


AppleWebClient = Annotated[OidcClient, Depends(_apple_web_client)]


async def _complete_provider_callback(
    *,
    identity_provider: IdentityProvider,
    client: OidcClient,
    request: Request,
    db: DbSession,
    signed_in: User | None,
    current: UserSession | None,
    post: Mailer,
    background: BackgroundTasks,
    code: str | None,
    state: str | None,
    error: str | None,
    full_name_override: str | None = None,
) -> RedirectResponse:
    # Looked up before anything is decided, because the attempt is what knows
    # which page the flow started on, and a refusal belongs there.
    attempt = None
    if state is not None:
        attempt = await db.scalar(
            select(OAuthLoginAttempt).where(
                OAuthLoginAttempt.state == state,
                # Matched on the provider too: an attempt started for one
                # provider must not be completable with another's code.
                OAuthLoginAttempt.provider == identity_provider,
                # Never match single-use mobile exchange rows as OAuth states.
                OAuthLoginAttempt.nonce != _MOBILE_EXCHANGE_NONCE,
                OAuthLoginAttempt.nonce != _APPLE_NATIVE_REPLAY_NONCE,
            )
        )
    page = _FAILURE_PAGE[attempt.intent] if attempt is not None else "/logg-inn/"
    mobile_challenge = _extract_mobile_challenge(attempt)

    def _fail(marker: str) -> RedirectResponse:
        if mobile_challenge is not None:
            return _mobile_failed(marker)
        return _failed(marker, page)

    is_mobile_pkce_login = (
        attempt is not None and mobile_challenge is not None and attempt.intent is OAuthIntent.LOGIN
    )

    if error is not None:
        now = utc_now()
        safe_error = "".join(ch for ch in error[:64] if ch.isalnum() or ch in ("_", "-", "."))
        verified_flow = (
            attempt is not None
            and state is not None
            and attempt.consumed_at is None
            and as_utc(attempt.expires_at) > now
            and (is_mobile_pkce_login or started_here(request, state))
        )
        if verified_flow and attempt is not None:
            # Consume the attempt once so a leaked state cannot replay error
            # callbacks to inflate /drift/ counts or trigger alert mail twice.
            claimed_err = await db.execute(
                update(OAuthLoginAttempt)
                .where(
                    OAuthLoginAttempt.id == attempt.id,
                    OAuthLoginAttempt.consumed_at.is_(None),
                    OAuthLoginAttempt.expires_at > now,
                )
                .values(consumed_at=now)
                .execution_options(synchronize_session=False)
            )
            verified_flow = (cast(CursorResult[Any], claimed_err).rowcount or 0) == 1
            if verified_flow:
                attempt.consumed_at = now
                await db.flush()
        if not verified_flow:
            # Unsolicited or forged callback: log at WARNING only so bots cannot
            # inject /drift/ rows or arm the 1-hour error alert quiet window.
            logger.warning(
                "Ignored unverified OAuth callback error on %s: error=%s",
                identity_provider.value,
                safe_error or "<invalid>",
            )
        elif error in {"access_denied", "user_cancel", "cancelled", "user_cancelled_authorize"}:
            logger.warning(
                "OAuth login cancelled by user on %s: error=%s",
                identity_provider.value,
                safe_error,
            )
        else:
            logger.error(
                "OAuth provider %s refused authorization: error=%s",
                identity_provider.value,
                safe_error or "<invalid>",
            )
        return _fail("innlogging_avbrutt")
    if code is None or state is None:
        return _fail("innlogging_avbrutt")

    now = utc_now()
    if attempt is None or attempt.consumed_at is not None or as_utc(attempt.expires_at) <= now:
        logger.warning(
            "OAuth callback rejected: missing, consumed, or expired attempt on %s (mobile=%s)",
            identity_provider.value,
            mobile_challenge is not None,
        )
        return _fail("innlogging_utlopt")

    # Atomically claim the attempt before the exchange so concurrent callbacks
    # with the same state cannot both pass the single-use check.
    claimed = await db.execute(
        update(OAuthLoginAttempt)
        .where(
            OAuthLoginAttempt.id == attempt.id,
            OAuthLoginAttempt.consumed_at.is_(None),
            OAuthLoginAttempt.expires_at > now,
        )
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
        return _fail("innlogging_utlopt")
    attempt.consumed_at = now
    await db.flush()

    # Web flows bind the callback to the browser that started /start via a
    # short-lived flow cookie (login-CSRF defence; see bind_flow). Spent all
    # the same if the cookie is missing: somebody else holds the link, and it
    # must not be honoured again.
    #
    # Mobile OAuth logins (mobile_challenge + intent=login) never set a session
    # cookie in the callback: they return only a 2-minute single-use exchange
    # code bound to the native app's in-memory RFC 7636 S256 PKCE verifier
    # (POST /api/v1/auth/mobile/exchange), or a TOTP challenge requiring the
    # account's 2FA code. iOS ASWebAuthenticationSession routinely drops
    # redirect-only Set-Cookie headers on first visit or cross-app 2FA switches,
    # so PKCE binds mobile login flows without requiring the browser cookie.
    if is_mobile_pkce_login:
        if not started_here(request, state):
            logger.info(
                "Mobile OAuth callback on %s proceeding via PKCE without flow cookie",
                identity_provider.value,
            )
    elif not started_here(request, state):
        logger.error(
            "OAuth callback rejected: missing or mismatched flow cookie on %s (intent=%s)",
            identity_provider.value,
            attempt.intent.value,
        )
        return _fail("innlogging_annen_nettleser")

    try:
        profile = await client.exchange_code(
            code=code, code_verifier=attempt.code_verifier, nonce=attempt.nonce
        )
    except OidcError:
        logger.exception("a %s sign-in failed at the token exchange", identity_provider.value)
        return _fail("innlogging_feilet")

    if full_name_override and not profile.full_name:
        profile = replace(profile, full_name=full_name_override)

    reclaimed = False
    created = False
    try:
        if attempt.intent is OAuthIntent.LINK:
            return await _finish_link(
                db, attempt, identity_provider, profile, signed_in, current, post, background
            )
        if client.asserts_email:
            signed = await service.sign_in_with_provider(db, identity_provider, profile)
            user = signed.user
            created = signed.created
            reclaimed = signed.reclaimed
            if signed.reclaimed:
                # Whoever made the account before its owner confirmed the
                # address goes now, with everything they could have left behind.
                await revoke_all_sessions(db, user.id)
                await biometric_service.revoke_all_devices(db, user.id)
                await agent_keys.stop_keys(db, reason=AgentKeyStop.RECLAIMED, user_id=user.id)
                await idempotency.purge_for_user(db, user_id=user.id)
        else:
            linked = await service.sign_in_with_linked_identity(
                db, identity_provider, profile.subject
            )
            if linked is None:
                return await _unlinked(db, attempt, identity_provider, profile)
            user = linked
    except ValueError:
        logger.exception(
            "a %s sign-in failed while processing the profile", identity_provider.value
        )
        return _fail("innlogging_feilet")
    except IdentityError as rejected:
        # A refusal the user needs to understand: an unverified provider email
        # on an address that already has an account, a Google login whose
        # address is a BankID account's, a BankID that belongs to somebody
        # else, or a deactivated account. The marker is our own error code, so
        # nothing from the provider is reflected into the page.
        logger.warning(
            "OAuth sign-in refused on %s: code=%s",
            identity_provider.value,
            error_code(type(rejected)),
        )
        return _fail(error_code(type(rejected)))

    # Signing in via Google/Microsoft/Apple must never silently bypass confirmed
    # Myntos TOTP two-factor authentication (SEC-19).
    if (
        client.asserts_email
        and not reclaimed
        and await totp_service.has_confirmed_totp(db, user.id)
    ):
        challenge = await totp_service.issue_login_challenge(
            db, user, issue_bearer_token=mobile_challenge is not None
        )
        if mobile_challenge is not None:
            return RedirectResponse(
                f"{core_brand.mobile_callback_uri()}#totp_challenge={challenge.token}",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        return RedirectResponse(
            _frontend_url(f"/logg-inn/#totp_challenge={challenge.token}"),
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if mobile_challenge is not None:
        # Hand off a 2-minute, single-use, PKCE-bound exchange code in the URL
        # fragment; never put a live session token in a custom-scheme URL and
        # never leave a web session cookie inside the system auth sheet.
        exchange_code = generate_token()
        db.add(
            OAuthLoginAttempt(
                provider=identity_provider,
                state=hash_token(exchange_code),
                nonce=_MOBILE_EXCHANGE_NONCE,
                code_verifier=mobile_challenge,
                redirect_to="mobile_exchange",
                created_at=now,
                expires_at=now + _MOBILE_EXCHANGE_LIFETIME,
                intent=OAuthIntent.LOGIN,
                user_id=user.id,
            )
        )
        await db.flush()
        return RedirectResponse(
            f"{core_brand.mobile_callback_uri()}#code={exchange_code}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    issued = await issue_session(
        db,
        user,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
    )
    target = attempt.redirect_to or "/"
    if created and target == "/":
        # Dedicated zero-accounting hand-off page so opt-in Google Ads
        # conversion measurement can run for newly created OAuth accounts
        # without ever loading gtm.js on the signed-in `/` dashboard (SEC-31).
        # The fragment is never sent to servers or Referer and is stripped
        # before any script loads; returning sign-ins skip `/registrert/`.
        target = f"/registrert/#ny-konto={identity_provider.value}"
    response = RedirectResponse(_frontend_url(target), status_code=status.HTTP_303_SEE_OTHER)
    set_session_cookie(response, issued.token)
    return response


@router.post("/apple/callback")
async def apple_form_post_callback(
    client: AppleWebClient,
    request: Request,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
    code: str | None = Form(default=None),
    state: str | None = Form(default=None),
    error: str | None = Form(default=None),
    user: str | None = Form(default=None),
) -> RedirectResponse:
    """Finish a web Sign in with Apple ``response_mode=form_post`` callback.

    Apple requires ``form_post`` whenever ``name`` or ``email`` scopes are
    requested. Browsers do not send ``SameSite=Lax`` session cookies on this
    cross-site POST, so the flow is bound by the ``SameSite=None; Secure``
    ``__Host-`` flow cookie set by :func:`bind_flow`. Closed to API keys.
    """
    current: UserSession | None = None
    signed_in: User | None = None
    cookie_token = request.cookies.get(get_settings().session_cookie_name)
    if cookie_token:
        current = await resolve_session(
            db, cookie_token, user_agent=request.headers.get("User-Agent")
        )
        if current is not None:
            candidate = await db.get(User, current.user_id)
            if candidate is not None and candidate.is_active:
                signed_in = candidate

    return await _complete_provider_callback(
        identity_provider=IdentityProvider.APPLE,
        client=client,
        request=request,
        db=db,
        signed_in=signed_in,
        current=current,
        post=post,
        background=background,
        code=code,
        state=state,
        error=error,
        full_name_override=parse_apple_form_user(user),
    )


@router.get("/{provider}/callback")
async def provider_callback(
    provider: str,
    client: ProviderClient,
    request: Request,
    db: DbSession,
    signed_in: OptionalUser,
    current: OptionalSession,
    post: OutgoingMail,
    background: BackgroundTasks,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Finish a federated flow and redirect into the frontend or mobile app.

    A browser is looking at this URL, so failures redirect to the page the flow
    started from with a marker instead of returning JSON nobody will render.
    """
    return await _complete_provider_callback(
        identity_provider=_resolve_provider(provider),
        client=client,
        request=request,
        db=db,
        signed_in=signed_in,
        current=current,
        post=post,
        background=background,
        code=code,
        state=state,
        error=error,
    )


class MobileOAuthExchangeRequest(BaseModel):
    """Redeem a single-use mobile OAuth handoff code with its PKCE verifier."""

    code: str = Field(min_length=16, max_length=256)
    code_verifier: str = Field(min_length=43, max_length=128)
    issue_bearer_token: bool = True


@router.post("/mobile/exchange")
async def exchange_mobile_oauth(
    payload: MobileOAuthExchangeRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> SessionResponse:
    """Exchange a one-time mobile Google/Microsoft OAuth code for a Myntos session.

    Verifies the RFC 7636 S256 PKCE verifier against the challenge submitted at
    ``GET /api/v1/auth/{provider}/start?mobile_challenge=...``, atomically
    consumes the 2-minute handoff record, and mints a revocable session carrying
    the mobile client's User-Agent. Closed to API keys.
    """
    if not _PKCE_PATTERN.match(payload.code_verifier):
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    now = utc_now()
    code_hash = hash_token(payload.code.strip())
    row = await db.scalar(
        select(OAuthLoginAttempt).where(
            OAuthLoginAttempt.state == code_hash,
            OAuthLoginAttempt.nonce == _MOBILE_EXCHANGE_NONCE,
        )
    )
    if (
        row is None
        or row.user_id is None
        or row.consumed_at is not None
        or as_utc(row.expires_at) <= now
    ):
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    claimed = await db.execute(
        update(OAuthLoginAttempt)
        .where(
            OAuthLoginAttempt.id == row.id,
            OAuthLoginAttempt.consumed_at.is_(None),
            OAuthLoginAttempt.expires_at > now,
        )
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    expected_challenge = _pkce_s256(payload.code_verifier)
    if not hmac.compare_digest(row.code_verifier, expected_challenge):
        # Burn the stolen code permanently even though the request fails.
        await db.commit()
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    user = await db.get(User, row.user_id)
    if user is None:
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")
    if not user.is_active:
        raise AccountDisabledError("kontoen er deaktivert")
    if await service.is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")

    return await _sign_in(db, request, response, user, want_token=payload.issue_bearer_token)


class AppleNativeLoginRequest(BaseModel):
    """Native Sign in with Apple credential from the Myntos iOS app."""

    identity_token: str = Field(min_length=32, max_length=8192)
    raw_nonce: str = Field(min_length=16, max_length=256)
    full_name: str | None = Field(default=None, max_length=255)
    issue_bearer_token: bool = True


def _apple_verifier() -> AppleIdentityVerifier:
    return get_apple_verifier()


AppleVerifier = Annotated[AppleIdentityVerifier, Depends(_apple_verifier)]


@router.post("/apple/native")
async def login_apple_native(
    payload: AppleNativeLoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    verifier: AppleVerifier,
) -> SessionResponse | TotpChallengeResponse:
    """Verify a native iOS Sign in with Apple token and mint a Myntos session.

    Validates the RS256 signature against Apple's published JWKS, checks
    ``iss``, ``aud``, ``exp``, and ``sha256(raw_nonce) == nonce``, enforces all
    Myntos identity rules (verified email linking, BankID-only protection,
    reclamation of unconfirmed accounts, and confirmed TOTP 2FA), and returns a
    revocable Bearer session token. Closed to API keys.
    """
    try:
        profile = await verifier.verify(
            identity_token=payload.identity_token,
            raw_nonce=payload.raw_nonce,
            full_name=payload.full_name,
        )
    except OidcError:
        logger.warning("Native Apple sign-in token verification failed", exc_info=True)
        raise InvalidCredentialsError(
            "vi fikk ikke bekreftet innloggingen med Apple. Prøv igjen."
        ) from None

    # Enforce single-use replay protection for the verified Apple identity JWT so
    # an intercepted token cannot mint additional sessions within Apple's exp window.
    replay_now = utc_now()
    replay_marker = hash_token(f"apple_native_v1:{payload.identity_token}")
    try:
        async with db.begin_nested():
            db.add(
                OAuthLoginAttempt(
                    provider=IdentityProvider.APPLE,
                    state=replay_marker,
                    nonce=_APPLE_NATIVE_REPLAY_NONCE,
                    code_verifier="consumed",
                    redirect_to=None,
                    created_at=replay_now,
                    expires_at=replay_now + _APPLE_NATIVE_REPLAY_LIFETIME,
                    consumed_at=replay_now,
                    intent=OAuthIntent.LOGIN,
                    user_id=None,
                )
            )
            await db.flush()
    except IntegrityError:
        raise InvalidCredentialsError(
            "innloggingen med Apple er allerede brukt. Prøv igjen."
        ) from None

    try:
        signed = await service.sign_in_with_provider(db, IdentityProvider.APPLE, profile)
    except ValueError:
        raise InvalidCredentialsError(
            "Apple delte ikke e-postadressen din. Prøv igjen og tillat deling av e-post."
        ) from None

    user = signed.user
    if signed.reclaimed:
        await revoke_all_sessions(db, user.id)
        await biometric_service.revoke_all_devices(db, user.id)
        await agent_keys.stop_keys(db, reason=AgentKeyStop.RECLAIMED, user_id=user.id)
        await idempotency.purge_for_user(db, user_id=user.id)

    if not signed.reclaimed and await totp_service.has_confirmed_totp(db, user.id):
        challenge = await totp_service.issue_login_challenge(
            db, user, issue_bearer_token=payload.issue_bearer_token
        )
        return TotpChallengeResponse(
            totp_required=True,
            challenge_token=challenge.token,
            expires_at=challenge.expires_at,
        )

    return await _sign_in(db, request, response, user, want_token=payload.issue_bearer_token)


async def _finish_link(
    db: DbSession,
    attempt: OAuthLoginAttempt,
    provider: IdentityProvider,
    profile: OidcProfile,
    signed_in: User | None,
    current: UserSession | None,
    post: Mailer,
    background: BackgroundTasks,
) -> RedirectResponse:
    """Attach the identity to the account that asked, if it is still the one here.

    The session that comes back has to belong to the account that started the
    flow. Without that check, a link started on one account and completed
    in somebody else's browser would attach *their* BankID to the first
    account, and from then on their BankID login would open books that are not
    theirs, under a name they would recognise as their own. No new session is
    issued: the person was signed in already, and still is.

    When the link was BankID, the account has just become a BankID account
    (:func:`myntos.domain.identity.service.link_provider`), and two things
    follow here, where sessions and mail live. Every other session ends: each
    was opened with a password or a provider that no longer works, and a
    switch is exactly what somebody would do to lock the owner out. And the
    account's address is told, after the response, because the person who did
    not do this has to hear it somewhere other than a login page that no
    longer lets them in.
    """
    if (
        provider is IdentityProvider.APPLE
        and signed_in is None
        and current is None
        and attempt.user_id is not None
    ):
        # Apple's cross-site form_post callback does not receive SameSite=Lax
        # session cookies; started_here(request, state) already proved this
        # exact browser ran re-authenticated POST /api/v1/auth/apple/link.
        candidate = await db.get(User, attempt.user_id)
        if candidate is not None and candidate.is_active:
            signed_in = candidate

    if (
        signed_in is None
        or (provider is not IdentityProvider.APPLE and current is None)
        or signed_in.id != attempt.user_id
    ):
        return _failed("kobling_annen_konto", _FAILURE_PAGE[OAuthIntent.LINK])
    _identity, became_bankid = await service.link_provider(db, signed_in, provider, profile)
    if became_bankid:
        assert current is not None  # noqa: S101 - BankID always has a live session
        await revoke_all_sessions(db, signed_in.id, except_session_id=current.id)
        # A BankID account holds no keys until BankID says its terms allow it
        # (docs/integrations/bankid.md), so the ones it made before go too.
        await agent_keys.stop_keys(db, reason=AgentKeyStop.BANKID, user_id=signed_in.id)
        if post.configured:
            background.add_task(
                _send_quietly,
                post,
                switched_to_bankid_mail(
                    to=signed_in.email,
                    full_name=signed_in.full_name,
                    url=_frontend_url("/konto/"),
                    language=normalize_language(signed_in.preferred_language),
                ),
            )
    elif post.configured:
        label = LABELS[provider]
        background.add_task(
            _send_quietly,
            post,
            security_event_mail(
                to=signed_in.email,
                full_name=signed_in.full_name,
                event_nb=f"innlogging med {label} ble koblet til kontoen",
                event_en=f"{label} sign-in was linked to your account",
                url=_frontend_url("/konto/"),
                language=normalize_language(signed_in.preferred_language),
            ),
        )
    return RedirectResponse(
        _frontend_url(attempt.redirect_to or "/konto/"), status_code=status.HTTP_303_SEE_OTHER
    )


async def _unlinked(
    db: DbSession,
    attempt: OAuthLoginAttempt,
    provider: IdentityProvider,
    profile: OidcProfile,
) -> RedirectResponse:
    """A BankID that opens no account: refuse a login, hold a signup.

    A login button never creates an account. The signup button does, but not
    yet: BankID gave no address, so the identity is held and the browser goes
    to the page that asks for one, with the token in the fragment, where no
    server log or Referer can see it.
    """
    if attempt.intent is not OAuthIntent.SIGNUP:
        return _failed(error_code(NoLinkedAccountError), _FAILURE_PAGE[attempt.intent])
    token = await provider_signup.hold(db, provider, profile, redirect_to=attempt.redirect_to)
    return RedirectResponse(
        _frontend_url(f"/fullfor-registrering/#token={token}"),
        status_code=status.HTTP_303_SEE_OTHER,
    )


# --- Finishing a BankID signup: the address BankID does not have ---------------
#
# The identity was held by the callback (myntos.domain.identity.provider_signup);
# these two endpoints are the page that asks for an address. Neither needs a
# session, because the token is the proof, and both take it in a POST body for
# the reason the invitation lookup gives.


class ProviderSignupLookupResponse(BaseModel):
    """What the page asking for an address says before it asks."""

    provider: IdentityProvider
    provider_label: str
    # The name the account will have, from BankID. Shown, not offered for
    # editing: that BankID vouched for it is the point.
    full_name: str
    expires_at: datetime
    # Where to go once the account exists: an invitation, typically.
    redirect_to: str | None


class CompleteProviderSignupRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    # Email syntax is validated in domain/identity/provider_signup.py so user
    # input mistakes on the novalidate provider-signup form return localized
    # 422 domain refusals (WARNING) instead of English Pydantic 422s logged at
    # ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    organization_name: str | None = Field(default=None, max_length=255)
    preferred_language: Language | None = Field(
        default=None,
        description="Optional preferred language (`nb` or `en`); defaults to request language.",
    )
    issue_bearer_token: bool = False
    turnstile_token: str | None = Field(
        default=None,
        max_length=4096,
        description=(
            "Optional legacy field accepted for backwards compatibility; ignored "
            "because the single-use BankID-backed signup token already proves a "
            "verified human without loading third-party scripts onto `/fullfor-registrering/`."
        ),
    )


@router.post("/provider-signup/lookup")
async def lookup_provider_signup(
    payload: EmailTokenRequest, db: DbSession
) -> ProviderSignupLookupResponse:
    """Describe a held BankID signup, so the page can greet the person by name.

    Reads the short-lived signup token placed in the URL fragment after a BankID
    login for a person who has no Myntos account yet, returning their verified
    name, provider label, expiry timestamp, and post-signup redirect path.
    Refused with 400 ``invalid_provider_signup`` if the token is unknown or expired.
    """
    held = await provider_signup.describe(db, token=payload.token)
    return ProviderSignupLookupResponse(
        provider=held.provider,
        provider_label=LABELS[held.provider],
        full_name=held.full_name,
        expires_at=held.expires_at,
        redirect_to=held.redirect_to,
    )


@router.post("/provider-signup", status_code=status.HTTP_201_CREATED)
async def complete_provider_signup(
    payload: CompleteProviderSignupRequest,
    request: Request,
    response: Response,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> SessionResponse:
    """Create the account a BankID signup was waiting for, and sign it in.

    Refused with 409 ``email_already_registered`` when the address has an
    account: that account is reached by signing in to it and linking BankID
    from /konto/, never by typing its address here. The confirmation mail goes
    out exactly as it does for a password signup.
    """
    rate_limit.check_register_rate_limit(request)
    # No Turnstile check here: `payload.token` is a single-use, 30-minute
    # cryptographic hold issued only after a live BankID authentication, and
    # `/fullfor-registrering/` intentionally loads zero third-party scripts
    # while `#token=` is in the URL fragment.
    chosen_lang = payload.preferred_language or current_language()
    user = await provider_signup.complete_signup(
        db,
        token=payload.token,
        email=payload.email,
        organization_name=(payload.organization_name or "").strip() or None,
        preferred_language=chosen_lang,
    )
    if post.configured:
        link = await email_tokens.issue_verification_link(db, user)
        background.add_task(_send_quietly, post, _verification_message(link))
    return await _sign_in(db, request, response, user, want_token=payload.issue_bearer_token)
