"""Federated OIDC callback handlers (Google, Microsoft, BankID, and Apple form_post)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, cast

from fastapi import APIRouter, BackgroundTasks, Form, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import CursorResult, select, update

from myntos.api.deps import (
    DbSession,
    OptionalSession,
    OptionalUser,
    OutgoingMail,
    set_session_cookie,
    started_here,
)
from myntos.api.deps_cookies import clear_flow
from myntos.api.errors import error_code
from myntos.auth import agent_keys, idempotency
from myntos.auth.oidc import OidcClient, OidcError, OidcProfile
from myntos.auth.oidc.apple import parse_apple_form_user
from myntos.auth.oidc.providers import LABELS
from myntos.auth.sessions import issue_session, resolve_session, revoke_all_sessions
from myntos.auth.tokens import generate_token, hash_token
from myntos.core import brand as core_brand
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import normalize_language
from myntos.core.mail import Mailer
from myntos.domain.identity import (
    biometric_service,
    provider_signup,
    service,
    totp_service,
)
from myntos.domain.identity.account_mail import security_event_mail, switched_to_bankid_mail
from myntos.domain.identity.errors import IdentityError, NoLinkedAccountError
from myntos.domain.identity.models import (
    AgentKeyStop,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    User,
    UserSession,
)

from .helpers import (
    _APPLE_NATIVE_REPLAY_NONCE,
    _FAILURE_PAGE,
    _MOBILE_EXCHANGE_LIFETIME,
    _MOBILE_EXCHANGE_NONCE,
    AppleWebClient,
    ProviderClient,
    _extract_mobile_challenge,
    _failed,
    _frontend_url,
    _mobile_failed,
    _resolve_provider,
    _send_quietly,
    logger,
)

router = APIRouter(tags=["auth"])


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
        current.auth_method = IdentityProvider.BANKID.value
        current.mfa_verified_at = utc_now()
        await revoke_all_sessions(db, signed_in.id, except_session_id=current.id)
        # A BankID account holds no keys until BankID says its terms allow it
        # (docs/integrations/bankid.md), so the ones it made before go too.
        await agent_keys.stop_keys(db, reason=AgentKeyStop.BANKID, user_id=signed_in.id)
        await idempotency.purge_for_user(db, user_id=signed_in.id)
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
    redirect_url = _frontend_url(attempt.redirect_to or "/konto/")
    await db.commit()
    return RedirectResponse(redirect_url, status_code=status.HTTP_303_SEE_OTHER)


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
    await db.commit()
    return RedirectResponse(
        _frontend_url(f"/fullfor-registrering/#token={token}"),
        status_code=status.HTTP_303_SEE_OTHER,
    )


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

    is_apple = identity_provider is IdentityProvider.APPLE
    has_flow_cookie = state is not None and started_here(request, state)

    def _finish(resp: RedirectResponse) -> RedirectResponse:
        if state is not None and has_flow_cookie:
            clear_flow(resp, state, cross_site_post=is_apple)
        return resp

    def _fail(marker: str, *, clear_cookie: bool = False) -> RedirectResponse:
        resp = _mobile_failed(marker) if mobile_challenge is not None else _failed(marker, page)
        return _finish(resp) if clear_cookie else resp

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
        return _fail("innlogging_avbrutt", clear_cookie=verified_flow)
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
        return _fail("innlogging_feilet", clear_cookie=True)

    if full_name_override and not profile.full_name:
        profile = replace(profile, full_name=full_name_override)

    reclaimed = False
    created = False
    try:
        if attempt.intent is OAuthIntent.LINK:
            return _finish(
                await _finish_link(
                    db, attempt, identity_provider, profile, signed_in, current, post, background
                )
            )
        if client.asserts_email:
            # Mobile companion OAuth flows only sign into existing accounts and
            # never register new accounts or organizations on-device.
            signed = await service.sign_in_with_provider(
                db, identity_provider, profile, allow_create=mobile_challenge is None
            )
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
                return _finish(await _unlinked(db, attempt, identity_provider, profile))
            user = linked
    except ValueError:
        logger.exception(
            "a %s sign-in failed while processing the profile", identity_provider.value
        )
        return _fail("innlogging_feilet", clear_cookie=True)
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
        return _fail(error_code(type(rejected)), clear_cookie=True)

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
        await db.commit()
        if mobile_challenge is not None:
            return _finish(
                RedirectResponse(
                    f"{core_brand.mobile_callback_uri()}#totp_challenge={challenge.token}",
                    status_code=status.HTTP_303_SEE_OTHER,
                )
            )
        return _finish(
            RedirectResponse(
                _frontend_url(f"/logg-inn/#totp_challenge={challenge.token}"),
                status_code=status.HTTP_303_SEE_OTHER,
            )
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
        await db.commit()
        return _finish(
            RedirectResponse(
                f"{core_brand.mobile_callback_uri()}#code={exchange_code}",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        )

    issued = await issue_session(
        db,
        user,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
        auth_method=identity_provider.value,
        mfa_verified_at=now if identity_provider is IdentityProvider.BANKID else None,
    )
    target = attempt.redirect_to or "/"
    if created and target == "/":
        # Send brand-new OAuth accounts straight to company setup instead of
        # landing on an empty overview; returning sign-ins and explicit
        # redirect targets (such as invitations) keep their destination.
        target = "/nytt-selskap/"
    response = RedirectResponse(_frontend_url(target), status_code=status.HTTP_303_SEE_OTHER)
    set_session_cookie(response, issued.token)
    await db.commit()
    return _finish(response)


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
