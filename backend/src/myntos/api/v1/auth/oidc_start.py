"""Federated OIDC start, account linking initiation, and BankID signup completion routes."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from myntos.api.deps import (
    CurrentSession,
    CurrentUser,
    DbSession,
    OptionalUser,
    OutgoingMail,
    bind_flow,
)
from myntos.auth import rate_limit
from myntos.auth.oidc import OidcClient, OidcError, new_pkce_pair
from myntos.auth.oidc.providers import LABELS
from myntos.auth.tokens import generate_token
from myntos.core.clock import utc_now
from myntos.core.i18n import Language, current_language, normalize_language
from myntos.db.session import release_db_before_io
from myntos.domain.identity import email_tokens, provider_signup, service, totp_service
from myntos.domain.identity.errors import BankidAccountError, IdentityAlreadyLinkedError
from myntos.domain.identity.models import (
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
)

from .helpers import (
    _FAILURE_PAGE,
    _MOBILE_OAUTH_PROVIDERS,
    _MOBILE_REDIRECT_PREFIX,
    _PKCE_PATTERN,
    OAUTH_ATTEMPT_LIFETIME,
    BankidClient,
    ProviderClient,
    _clean_optional_org_name,
    _encode_link_redirect,
    _failed,
    _mobile_failed,
    _origin_of_redirect,
    _resolve_provider,
    _safe_redirect_path,
    _send_quietly,
    _sign_in,
    _verification_message,
    logger,
)
from .schemas import (
    AuthorizationUrlResponse,
    BankidLinkRequest,
    CompleteProviderSignupRequest,
    EmailTokenRequest,
    ProviderSignupLookupResponse,
    SessionResponse,
)

router = APIRouter(tags=["auth"])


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
    state = generate_token()
    nonce = generate_token()
    # Resolve OIDC discovery/authorization URL with zero DB connection held,
    # and persist the login attempt only after URL construction succeeds.
    await release_db_before_io(db)
    if ui_locales != "nb":
        url = await client.authorization_url(
            state=state,
            nonce=nonce,
            code_challenge=pkce.challenge,
            ui_locales=ui_locales,
        )
    else:
        url = await client.authorization_url(
            state=state,
            nonce=nonce,
            code_challenge=pkce.challenge,
        )
    now = utc_now()
    attempt = OAuthLoginAttempt(
        provider=provider,
        state=state,
        nonce=nonce,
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
    return url, attempt.state


@router.get(
    "/{provider}/start",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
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
        origin = _origin_of_redirect(redirect_to)
        if signed_in is None:
            return _failed("innlogging_utlopt", _FAILURE_PAGE[intent], origin=origin)
        # Linking any external identity provider requires POST + re-authentication
        # (POST /api/v1/auth/{provider}/link), never a bare GET redirect (SEC-06).
        return _failed("bytte_ikke_bekreftet", _FAILURE_PAGE[intent], origin=origin)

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
        return _failed(
            "innlogging_ikke_mulig", _FAILURE_PAGE[intent], origin=_origin_of_redirect(redirect_to)
        )
    # 303: the browser must follow this with GET regardless of how it arrived.
    await db.commit()
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    bind_flow(
        response,
        state,
        OAUTH_ATTEMPT_LIFETIME,
        cross_site_post=(identity_provider is IdentityProvider.APPLE),
    )
    return response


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
    # Commit unconditionally so both a consumed TOTP step/recovery code AND the
    # ``User FOR UPDATE`` row lock taken inside ``verify_second_factor`` (even
    # when TOTP is disabled) are released before ``_begin`` performs external
    # OIDC discovery HTTP I/O.
    await db.commit()
    try:
        url, state = await _begin(
            db,
            client,
            IdentityProvider.BANKID,
            intent=OAuthIntent.LINK,
            owner_id=user.id,
            redirect_to=payload.redirect_to,
            ui_locales=normalize_language(user.preferred_language),
            raw_redirect_to=_encode_link_redirect(session.id, payload.redirect_to),
        )
    except OidcError as error:
        logger.exception("could not start a bankid link")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "innloggingen med BankID kunne ikke starte. Det er en feil hos oss, ikke hos deg."
            ),
        ) from error
    await db.commit()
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
    # Commit unconditionally so both a consumed TOTP step/recovery code AND the
    # ``User FOR UPDATE`` row lock taken inside ``verify_second_factor`` (even
    # when TOTP is disabled) are released before ``_begin`` performs external
    # OIDC discovery HTTP I/O.
    await db.commit()
    try:
        url, state = await _begin(
            db,
            client,
            identity_provider,
            intent=OAuthIntent.LINK,
            owner_id=user.id,
            redirect_to=payload.redirect_to,
            ui_locales=normalize_language(user.preferred_language),
            raw_redirect_to=_encode_link_redirect(session.id, payload.redirect_to),
        )
    except OidcError as error:
        logger.exception("could not start a %s link", identity_provider.value)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="innloggingen kunne ikke starte. Det er en feil hos oss, ikke hos deg.",
        ) from error
    await db.commit()
    bind_flow(
        response,
        state,
        OAUTH_ATTEMPT_LIFETIME,
        cross_site_post=(identity_provider is IdentityProvider.APPLE),
    )
    return AuthorizationUrlResponse(authorization_url=url)


@router.post(
    "/provider-signup/lookup",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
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
        organization_name=_clean_optional_org_name(payload.organization_name),
        preferred_language=chosen_lang,
    )
    if post.configured:
        link = await email_tokens.issue_verification_link(db, user)
        background.add_task(_send_quietly, post, _verification_message(link))
    is_bankid = await service.is_bankid_account(db, user.id)
    return await _sign_in(
        db,
        request,
        response,
        user,
        want_token=payload.issue_bearer_token,
        auth_method=IdentityProvider.BANKID.value if is_bankid else "oauth",
        mfa_verified=is_bankid,
    )
