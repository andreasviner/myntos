"""Password, TOTP, biometric, provider discovery, session, and password-change routes."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request, Response, status

from myntos.api.deps import (
    CurrentSession,
    CurrentUser,
    DbSession,
    OutgoingMail,
    clear_session_cookie,
)
from myntos.auth import agent_keys, idempotency, rate_limit
from myntos.auth.oidc import configured_providers
from myntos.auth.sessions import revoke_all_sessions, revoke_session
from myntos.core.config import get_settings
from myntos.core.i18n import current_language, normalize_language
from myntos.core.turnstile import verify_turnstile
from myntos.domain.identity import biometric_service, email_tokens, service, totp_service
from myntos.domain.identity.account_mail import security_event_mail
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AccountLockedError,
    InvalidCredentialsError,
    InvalidTotpChallengeError,
    InvalidTotpCodeError,
)
from myntos.domain.identity.models import AgentKeyKind, AgentKeyStop

from .helpers import (
    _frontend_url,
    _send_quietly,
    _session_response,
    _sign_in,
    _verification_message,
)
from .schemas import (
    BiometricChallengeRequest,
    BiometricChallengeResponse,
    BiometricVerifyRequest,
    ChangePasswordRequest,
    LoginRequest,
    ProviderResponse,
    ProvidersResponse,
    RegisterRequest,
    SessionResponse,
    TotpChallengeResponse,
    TotpLoginRequest,
)

router = APIRouter(tags=["auth"])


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
    return await _sign_in(
        db,
        request,
        response,
        user,
        want_token=payload.issue_bearer_token,
        auth_method="password",
        mfa_verified=False,
    )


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
    - 429 ``auth_rate_limited``: too many login attempts from this client IP
      address in a short window (stops password spraying across accounts).
    - 403 ``account_disabled``: the account is deactivated.
    - 409 ``bankid_account``: the account signs in with BankID and nothing
      else, so even the right password is not a way in. Sign in with BankID
      (the browser goes to ``/api/v1/auth/bankid/start``).
    """
    rate_limit.check_login_rate_limit(request)
    try:
        user = await service.authenticate_with_password(
            db, email=payload.email, password=payload.password
        )
    except (InvalidCredentialsError, AccountLockedError, AccountDisabledError):
        rate_limit.record_failed_login_attempt(request)
        raise
    if await totp_service.has_confirmed_totp(db, user.id):
        challenge = await totp_service.issue_login_challenge(
            db, user, issue_bearer_token=payload.issue_bearer_token
        )
        await db.commit()
        return TotpChallengeResponse(
            totp_required=True,
            challenge_token=challenge.token,
            expires_at=challenge.expires_at,
        )
    return await _sign_in(
        db,
        request,
        response,
        user,
        want_token=payload.issue_bearer_token,
        auth_method="password",
        mfa_verified=False,
    )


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
    - 429 ``auth_rate_limited``: too many login attempts from this client IP
      address in a short window.
    - 403 ``account_disabled``: the account is deactivated.
    - 409 ``bankid_account``: the account switched to BankID since step 1.
    - 503 ``totp_not_available``: ``TOTP_ENCRYPTION_KEY`` is missing or could
      not decrypt the stored secret; fails closed rather than bypassing 2FA.
    """
    rate_limit.check_login_rate_limit(request)
    try:
        verified = await totp_service.verify_login_challenge(
            db, challenge_token=payload.challenge_token, code=payload.code
        )
    except (
        InvalidTotpCodeError,
        InvalidTotpChallengeError,
        AccountLockedError,
        AccountDisabledError,
    ):
        rate_limit.record_failed_login_attempt(request)
        raise
    want_token = (
        verified.issue_bearer_token
        if payload.issue_bearer_token is None
        else payload.issue_bearer_token
    )
    return await _sign_in(
        db,
        request,
        response,
        verified.user,
        want_token=want_token,
        auth_method="password_totp",
        mfa_verified=True,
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
    """
    issued = await biometric_service.issue_login_challenge(db, device_key_id=payload.device_key_id)
    await db.commit()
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
      toward challenge attempt exhaustion and password-login lockout; password
      lockout does not DoS cryptographic biometric sign-in, SEC-20).
    - 403 ``account_disabled``: account is deactivated.
    - 409 ``bankid_account``: account switched to BankID.
    """
    user = await biometric_service.verify_login_challenge(
        db,
        device_key_id=payload.device_key_id,
        challenge_token=payload.challenge_token,
        signature=payload.signature,
    )
    return await _sign_in(
        db,
        request,
        response,
        user,
        want_token=payload.issue_bearer_token,
        auth_method="biometric",
        mfa_verified=False,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(session: CurrentSession, db: DbSession, response: Response) -> None:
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
    await db.commit()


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
    await db.commit()
