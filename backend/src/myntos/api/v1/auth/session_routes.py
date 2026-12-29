"""Password, TOTP, biometric, provider discovery, session, and password-change routes."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from sqlalchemy import delete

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
from myntos.auth.tokens import hash_token
from myntos.core.config import get_settings
from myntos.core.i18n import current_language, normalize_language
from myntos.core.turnstile import verify_turnstile
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.identity import biometric_service, email_tokens, service, totp_service
from myntos.domain.identity.account_mail import login_code_mail, security_event_mail
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AccountLockedError,
    EmailDeliveryUnavailableError,
    InvalidBiometricChallengeError,
    InvalidBiometricDeviceError,
    InvalidBiometricSignatureError,
    InvalidCredentialsError,
    InvalidTotpChallengeError,
    InvalidTotpCodeError,
)
from myntos.domain.identity.models import AgentKeyKind, AgentKeyStop, TotpLoginChallenge

from .helpers import (
    _clean_optional_org_name,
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
        await release_db_before_io(db)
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
        organization_name=_clean_optional_org_name(payload.organization_name),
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
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    post: OutgoingMail,
) -> SessionResponse | TotpChallengeResponse:
    """Sign a person in with their e-mail address and password («Logg inn»).

    A person's way into the web app, and only a person's: it opens a session
    on the whole account, every company the person can open, until it is
    signed out. An agent or a program does not sign in. It works with a key
    the person makes for one company and exchanges at
    ``POST /api/v1/agent/token`` (the myntos-connect skill). That is why this
    route declares no key scope and reads no ``Authorization`` header at all:
    a key is never exchanged for a session (docs/agents-and-api.md rule 3).

    Two-factor authentication applies automatically to normal email+password
    sign-ins whenever possible (never to Google, Microsoft, Apple, or Passkey
    sign-ins):

    - For accounts **with confirmed TOTP**, returns
      ``{"totp_required": true, "method": "totp", "challenge_token": "...", "expires_at": "..."}``.
    - Otherwise, for accounts **with a verified email address** when outgoing
      mail is configured and ``email_login_2fa_enabled`` is true (default),
      emails a single-use 6-digit login code valid for 10 minutes and returns
      ``{"totp_required": true, "method": "email", "challenge_token": "...", "expires_at": "..."}``.
    - Complete step 2 by posting ``challenge_token`` and ``code`` to
      ``POST /api/v1/auth/login/totp``.
    - For unverified email accounts (for example a signup typo needing login to
      correct their address on ``/konto/``) or deployments without outgoing
      mail, the session is issued immediately as ``myntos_session`` (httpOnly).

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
    - 429 ``auth_rate_limited``: too many login attempts or email code requests
      in a short window.
    - 403 ``account_disabled``: the account is deactivated.
    - 409 ``bankid_account``: the account signs in with BankID and nothing
      else, so even the right password is not a way in. Sign in with BankID
      (the browser goes to ``/api/v1/auth/bankid/start``).
    - 503 ``email_delivery_unavailable``: the 6-digit email login code could
      not be sent; fails closed without issuing a session.
    """
    rate_limit.check_login_rate_limit(request)
    settings = get_settings()
    email_otp_enabled = settings.email_login_2fa_enabled and post.configured
    try:
        user = await service.authenticate_with_password(
            db,
            email=payload.email,
            password=payload.password,
            expect_email_otp=email_otp_enabled,
        )
        if user.deleted_at is not None:
            raise AccountDisabledError("kontoen er deaktivert")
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
            method="totp",
        )
    if (
        email_otp_enabled
        and user.email_verified
        and not email_tokens.is_released_placeholder_email(user.email)
    ):
        rate_limit.check_email_otp_rate_limit(user.id)
        email_challenge = await totp_service.issue_email_otp_challenge(
            db, user, issue_bearer_token=payload.issue_bearer_token
        )
        user_id = user.id
        user_email = user.email
        user_full_name = user.full_name
        mail_lang = normalize_language(user.preferred_language)
        if current_language() == "en":
            mail_lang = "en"
        challenge_token_hash = hash_token(email_challenge.token)
        # Commit challenge BEFORE external mail delivery so no write tx/row
        # lock is held across SMTP/HTTP I/O; retire it if delivery fails.
        await db.commit()

        async def _retire_challenge() -> None:
            await db.rollback()
            await db.execute(
                delete(TotpLoginChallenge).where(
                    TotpLoginChallenge.user_id == user_id,
                    TotpLoginChallenge.token_hash == challenge_token_hash,
                )
            )
            await db.commit()

        try:
            delivery = await post.send(
                login_code_mail(
                    to=user_email,
                    full_name=user_full_name,
                    code=email_challenge.code,
                    minutes=settings.email_otp_lifetime_minutes,
                    language=mail_lang,
                )
            )
        except BaseException:
            await run_uninterruptible(_retire_challenge())
            raise
        if not delivery.sent:
            await run_uninterruptible(_retire_challenge())
            raise EmailDeliveryUnavailableError(
                "vi fikk ikke sendt engangskoden på e-post. Prøv igjen om litt."
            )
        return TotpChallengeResponse(
            totp_required=True,
            challenge_token=email_challenge.token,
            expires_at=email_challenge.expires_at,
            method="email",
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
    """Finish password sign-in with a 2FA code («Bekreft kode»).

    Called after ``POST /api/v1/auth/login`` answered ``totp_required: true``:

    - For ``method: "totp"`` (5-minute lifetime), accepts either a current
      6-digit RFC 6238 authenticator code (allowing one 30-second step of clock
      skew on either side, and rejecting any code from the same or an earlier
      step already accepted) or one of the account's unused single-use recovery
      codes.
    - For ``method: "email"`` (10-minute lifetime, default 2FA for verified
      password accounts without TOTP), accepts the single-use 6-digit code
      emailed to the account's verified address.

    On success, consumes the challenge and issues the real ``myntos_session``
    cookie (and ``session_token`` if requested). Not callable by agent keys.

    Refusals, and what to do about each:

    - 401 ``invalid_totp_code``: the code did not match, was already used in
      this 30-second window (replay protection), or the recovery code was
      already spent. Each failure counts toward both the 5-attempt challenge
      cap and the account's login lockout.
    - 401 ``invalid_totp_challenge``: the challenge token is unknown, expired,
      already used, or exhausted after 5 failed attempts. Sign in again from
      ``POST /api/v1/auth/login``.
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
        if verified.user.deleted_at is not None:
            raise AccountDisabledError("kontoen er deaktivert")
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
        auth_method="password_email_otp" if verified.method == "email" else "password_totp",
        mfa_verified=verified.method == "totp",
    )


@router.post(
    "/biometric/challenge",
    dependencies=[Depends(rate_limit.check_login_rate_limit)],
)
async def biometric_challenge(
    payload: BiometricChallengeRequest, request: Request, db: DbSession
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
    try:
        issued = await biometric_service.issue_login_challenge(
            db, device_key_id=payload.device_key_id
        )
    except (InvalidBiometricDeviceError, AccountDisabledError):
        rate_limit.record_failed_login_attempt(request)
        raise
    await db.commit()
    return BiometricChallengeResponse(
        challenge_token=issued.challenge_token,
        nonce=issued.nonce,
        expires_at=issued.expires_at,
    )


@router.post(
    "/biometric/verify",
    dependencies=[Depends(rate_limit.check_login_rate_limit)],
)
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
    try:
        user = await biometric_service.verify_login_challenge(
            db,
            device_key_id=payload.device_key_id,
            challenge_token=payload.challenge_token,
            signature=payload.signature,
        )
    except (
        InvalidBiometricDeviceError,
        InvalidBiometricChallengeError,
        InvalidBiometricSignatureError,
        AccountDisabledError,
    ):
        rate_limit.record_failed_login_attempt(request)
        raise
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
