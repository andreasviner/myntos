"""The ID-porten login a submission to Skatteetaten requires.

Not a sign-in. The caller is already logged into Myntos; this is the *second*
authentication Skatteetaten insists on before anything may be filed in a
person's name, and it produces a short-lived authorization rather than a
session. A Myntos session is never evidence of anything to Skatteetaten, which
is why these are two flows and two tables.

Three endpoints, and the shape follows the federated sign-in in
:mod:`myntos.api.v1.auth` deliberately - same PKCE, same single-use state row,
same open-redirect guard - so there is one pattern to understand rather than
two:

``GET /skatt/idporten/start``
    Redirects the browser to ID-porten. Requires a Myntos login: the person who
    starts the flow is stamped on the attempt and is the only one who can finish
    it.

``GET /skatt/idporten/callback``
    ID-porten sends the browser here. Verifies the attempt, exchanges the code,
    checks the assurance level actually reached, seals the token and sends the
    browser back into the frontend.

``GET /skatt/status``
    Whether a usable government login exists, and who it belongs to. Never the
    token: nothing outside the server has any use for it.

The callback also leaves something behind that outlives the token it produced:
a row in ``user_government_identity`` saying which person this account belongs
to. That is a different fact from "can file right now" - an authorization
expires within the hour, and who somebody is does not - and it is what lets the
member list show a colleague as confirmed, and a company's styreliste in
Enhetsregisteret show which of those people can open the books
(:mod:`myntos.domain.identity.register_match`).

And one endpoint that spends the login rather than creating it:

``GET /skatt/altinn/authorized-parties``
    The companies the logged-in person may report for, straight from Altinn.
    The first thing the government login is good for that is not a submission,
    and the reason it is worth doing before anything can be filed: it turns
    "type your clients' organisasjonsnumre" into a list to pick from.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, cast
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import CursorResult, select, update

from myntos.api.deps import CurrentUser, DbSession, OptionalUser, bind_flow, started_here
from myntos.api.v1.skatt_helpers import (
    _MOBILE_LAUNCH_LIFETIME,
    _MOBILE_LAUNCHED,
    _MOBILE_PENDING,
    DEFAULT_RETURN_PATH,
    _active_attempt,
    _active_attempts,
    _attempt_scopes,
    _configured_scope_set,
    _failed,
    _frontend_url,
    _mobile_failed,
    _open_mobile_launch,
    _pick_attempt,
    _pkce_challenge,
    _public_api_base,
    _reportable,
    _safe_redirect_path,
    _seal_mobile_launch,
    _unavailable,
    mask_pid,
    open_attempt_pid,
)
from myntos.api.v1.skatt_schemas import (
    AuthorizedPartyResponse,
    DelegatedClientResponse,
    GovernmentLoginStatus,
    MobileIdPortenStartRequest,
    MobileIdPortenStartResponse,
)
from myntos.auth.idporten.client import (
    IDPORTEN_PURPOSES,
    IdPortenError,
    IdPortenPurpose,
    IdPortenScopeNotConfiguredError,
    get_client,
    is_configured,
    new_pkce_pair,
    resolve_scope_for_purpose,
    satisfied_purposes,
)
from myntos.auth.idporten.vault import (
    TokenVaultError,
    open_sealed,
    seal,
)
from myntos.auth.idporten.vault import is_configured as vault_is_configured
from myntos.auth.tokens import generate_token
from myntos.core import brand as core_brand
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.altinn.errors import ClientDelegationsScopeMissingError
from myntos.domain.identity import service
from myntos.domain.identity.models import GovernmentLoginAttempt, User
from myntos.domain.ledger import service as ledger_service
from myntos.integrations.altinn.authorized_parties import (
    AuthorizedParty,
    fetch_authorized_parties,
)
from myntos.integrations.altinn.client_delegations import (
    SCOPE as CLIENT_DELEGATIONS_SCOPE,
)
from myntos.integrations.altinn.client_delegations import (
    DelegatedClient,
    fetch_my_clients,
)
from myntos.integrations.altinn.tokens import (
    AltinnAuthError,
    AltinnError,
    exchange_id_porten_token,
)

__all__ = [
    "ATTEMPT_LIFETIME",
    "DEFAULT_RETURN_PATH",
    "authorized_parties_for",
    "delegated_clients_for",
    "government_login_for",
    "has_usable_login",
    "mask_pid",
    "open_attempt_pid",
    "router",
]

router = APIRouter(prefix="/skatt", tags=["skatt"])

# The round trip through ID-porten happens in one sitting. Shorter than the
# sign-in flow's window: this one ends at a BankID prompt the person is already
# holding their phone for, and a narrower window is a smaller replay target.
ATTEMPT_LIFETIME = timedelta(minutes=10)

logger = logging.getLogger(__name__)

# The only two ID-porten error codes that mean the person changed their mind.
# Everything else is our registration or our request being wrong, and reporting
# those as "innloggingen ble avbrutt" sends whoever has to fix it looking at the
# user's behaviour rather than at Samarbeidsportalen. That mistake cost an
# afternoon once already: an unregistered scope in IDPORTEN_SCOPES arrives here
# as invalid_scope and used to be indistinguishable from a cancelled BankID.
_USER_CANCELLED = frozenset({"access_denied", "user_cancel"})


@router.get("/status")
async def government_login_status(
    user: CurrentUser,
    db: DbSession,
    purpose: IdPortenPurpose | None = None,
) -> GovernmentLoginStatus:
    """Report whether this user currently holds a live ID-porten login for government filings.

    Returns whether ID-porten is configured in this deployment (``available``),
    whether a usable login token is active (``logged_in``), all purposes covered
    across active tokens (``purposes``), and whether the user's national
    identity is linked (``linked``). Pass ``purpose`` to check whether a live
    login covers that specific purpose. Browser sessions only; closed to API
    keys (403 ``not_for_agent_keys``).
    """
    available = is_configured() and vault_is_configured()
    # The link is reported whether or not ID-porten is configured *now*: a
    # deployment that turns the feature off does not un-prove what somebody
    # already showed, and the member list would otherwise blank out.
    identity = await service.government_identity_for(db, user.id)
    linked = identity is not None
    linked_name = identity.full_name if identity is not None else None
    linked_at = as_utc(identity.linked_at).isoformat() if identity is not None else None
    if not available:
        return GovernmentLoginStatus(
            available=False,
            logged_in=False,
            purposes=[],
            linked=linked,
            linked_name=linked_name,
            linked_at=linked_at,
        )
    live = await _active_attempts(db, user)
    configured = _configured_scope_set()
    covered: set[str] = set()
    for row in live:
        covered.update(satisfied_purposes(_attempt_scopes(row), configured_scopes=configured))
    purposes = [p for p in IDPORTEN_PURPOSES if p in covered]
    attempt = _pick_attempt(live, purpose=purpose, configured=configured)
    if attempt is None:
        return GovernmentLoginStatus(
            available=True,
            logged_in=False,
            purposes=purposes,
            linked=linked,
            linked_name=linked_name,
            linked_at=linked_at,
        )
    return GovernmentLoginStatus(
        available=True,
        logged_in=True,
        purposes=purposes,
        pid=mask_pid(open_attempt_pid(attempt)),
        acr=attempt.acr,
        expires_at=(
            as_utc(attempt.token_expires_at).isoformat()
            if attempt.token_expires_at is not None
            else None
        ),
        linked=linked,
        linked_name=linked_name,
        linked_at=linked_at,
    )


async def has_usable_login(
    db: DbSession,
    user: User,
    *,
    purpose: IdPortenPurpose | None = None,
) -> bool:
    """Whether ``user`` holds a government login a request could spend now.

    For approving what a key asked to send to Skatteetaten: checked before the
    request is claimed, so a person without a login (or with a login for an
    unrelated purpose) is asked to log in and the request still waits, rather
    than running and failing on the route's 409.
    """
    if not is_configured() or not vault_is_configured():
        return False
    return await _active_attempt(db, user, purpose=purpose) is not None


async def government_login_for(
    db: DbSession,
    user: User,
    *,
    missing: str,
    purpose: IdPortenPurpose | None = None,
) -> tuple[GovernmentLoginAttempt, str]:
    """The caller's usable government login and its unsealed ID-porten token.

    The one place a sealed token is opened, shared by everything that spends
    one: the Altinn party list here, and the MVA-melding's validation and
    submission. ``missing`` is the sentence the person sees when there is no
    login, because "log in to fetch your companies" and "log in to file" are
    different requests for the same thing. ``purpose`` ensures a token minted
    for a narrower flow (such as ``bekreft`` or ``identitet``) can never be
    spent on a filing endpoint.

    Raises :class:`HTTPException`: 503 when the deployment cannot do this at
    all, 409 when the person has to log in (again).
    """
    if not is_configured() or not vault_is_configured():
        raise _unavailable()
    attempt = await _active_attempt(db, user, purpose=purpose)
    if attempt is None or attempt.sealed_token is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=missing)
    try:
        return attempt, open_sealed(attempt.sealed_token)
    except TokenVaultError:
        # The key changed under a stored row or ciphertext is corrupted. Log at
        # ERROR so a misconfigured key reaches /drift/, while still asking the
        # user to log in again (which recovers the session).
        logger.exception("Could not unseal ID-porten token from vault")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="innloggingen i ID-porten må gjøres på nytt",
        ) from None


async def authorized_parties_for(db: DbSession, user: User) -> list[AuthorizedParty]:
    """Altinn's answer to "which parties may this person act for", for ``user``.

    The mechanics of spending a government login live here rather than being
    repeated by every caller: the ID-porten token is unsealed, exchanged for an
    Altinn token, and the list is fetched. ``used_at`` is left alone: reading
    who you may act for is not acting, and a person who looked at the list
    should not need a second BankID before confirming a company from it.

    Raises :class:`HTTPException` rather than a domain error because every
    failure here is about the *login*, which is an API-layer fact: unconfigured
    deployment (503), no usable government login (409), Altinn refusing (502).
    """
    _, government_token = await government_login_for(
        db,
        user,
        missing="logg inn med ID-porten for å hente selskapene fra Altinn",
        purpose="bekreft",
    )
    try:
        altinn_token = await exchange_id_porten_token(government_token)
        return await fetch_authorized_parties(altinn_token.value)
    except AltinnError as error:
        # Altinn's own words, not ours: every failure here is a scope or a
        # registration, and the message the integration writes names which.
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error


@router.get("/altinn/authorized-parties")
async def list_authorized_parties(
    user: CurrentUser, db: DbSession
) -> list[AuthorizedPartyResponse]:
    """The companies this person may report for, according to Altinn.

    Each returned company carries both legacy Altinn ``roles`` and Altinn 3
    ``access_packages`` (tilgangspakker). Tilgangspakker replace Altinn roles
    in access checks from 2026-12-01, so a company may be authorized solely via
    ``access_packages`` with an empty ``roles`` list.

    Requires the government login, and **does not spend it**: ``used_at`` stays
    empty. Reading who you are allowed to act for is not acting, and a person
    who looked at the list should not have to log in again before filing.

    409 rather than 401 when there is no government login: the caller *is*
    authenticated to Myntos, and a 401 would send the frontend to the sign-in
    page it just came from. The status the frontend actually branches on is
    ``GET /skatt/status``; this code is the answer to a race, not the normal
    path.
    """
    parties = await authorized_parties_for(db, user)
    offered = _reportable(parties, claimed=set())
    claimed = await ledger_service.claimed_elsewhere(
        db, [party.orgnr for party in offered], user_id=user.id
    )
    for party in offered:
        party.claimed = party.orgnr in claimed
    return offered


async def delegated_clients_for(db: DbSession, user: User) -> list[DelegatedClient]:
    """Fetch delegated client organisations from Altinn for ``user``.

    Requires an active ID-porten login (409 when absent, 503 when ID-porten is
    not configured) and leaves ``used_at`` untouched so inspecting the client
    list never spends the user's government login.

    Raises :class:`ClientDelegationsScopeMissingError` (502 with code
    ``client_delegations_scope_missing``) when the deployment's ID-porten
    client lacks ``altinn:clientdelegations/myclients.read`` or Altinn refuses
    authorization.
    """
    _, government_token = await government_login_for(
        db,
        user,
        missing="logg inn med ID-porten for å hente klienter fra Altinn",
        purpose="klienter",
    )
    configured_scopes = get_settings().idporten_scopes.split()
    if configured_scopes and CLIENT_DELEGATIONS_SCOPE not in configured_scopes:
        raise ClientDelegationsScopeMissingError(
            "Denne Myntos-installasjonen mangler Altinn-tilgangen "
            f"{CLIENT_DELEGATIONS_SCOPE} på ID-porten-klienten."
        )
    try:
        altinn_token = await exchange_id_porten_token(government_token)
        return await fetch_my_clients(altinn_token.value)
    except AltinnAuthError as error:
        raise ClientDelegationsScopeMissingError(
            "Altinn ga ikke tilgang til klientlisten. ID-porten-klienten må ha "
            f"tilgang til {CLIENT_DELEGATIONS_SCOPE}, eller du må logge inn med "
            "ID-porten på nytt."
        ) from error
    except AltinnError as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error


@router.get("/altinn/klienter")
async def list_altinn_clients(user: CurrentUser, db: DbSession) -> list[DelegatedClientResponse]:
    """Client organisations delegated to the signed-in person in Altinn 3.

    Calls Altinn Access Management's client delegations endpoint using the
    person's exchanged ID-porten token (scope
    ``altinn:clientdelegations/myclients.read``) without spending the login
    (``used_at`` stays empty).

    Each returned client is matched strictly against the caller's own active
    company memberships in Myntos to populate ``already_in_myntos`` and
    ``company_id``; books belonging to other users are never disclosed.

    Requires a human login session and an active ID-porten login (409 when
    missing, 503 when ID-porten is unconfigured, 502 with code
    ``client_delegations_scope_missing`` when the deployment lacks the client
    delegations scope). Agent keys always receive 403 ``not_for_agent_keys``.
    """
    clients = await delegated_clients_for(db, user)
    memberships = await ledger_service.list_companies(db, user_id=user.id)
    company_by_orgnr = {
        c.orgnr: c.id for c, _ in memberships if c.orgnr and not getattr(c, "is_test", False)
    }
    return [
        DelegatedClientResponse(
            orgnr=client.orgnr,
            name=client.name,
            unit_type=client.unit_type,
            provider_name=client.provider_name,
            provider_orgnr=client.provider_orgnr,
            access_packages=list(client.access_packages),
            roles=list(client.roles),
            already_in_myntos=client.orgnr in company_by_orgnr,
            company_id=company_by_orgnr.get(client.orgnr),
        )
        for client in clients
    ]


@router.get("/idporten/start")
async def idporten_start(
    user: CurrentUser,
    db: DbSession,
    redirect_to: str | None = None,
    purpose: IdPortenPurpose | None = None,
    lang: str | None = None,
) -> RedirectResponse:
    """Begin the ID-porten login that authorizes a submission or confirmation.

    Pass ``purpose`` (``identitet``, ``bekreft``, ``klienter``, ``mva``,
    ``skattemelding``, ``aarsregnskap``) to request only the scopes needed for
    that task. Omitting ``purpose`` requests the deployment's full configured
    scope set for backward compatibility.

    503 rather than a redirect when the feature is not configured: sending a
    person to BankID and failing afterwards wastes a real authentication.
    """
    if not is_configured() or not vault_is_configured():
        raise _unavailable()

    safe_redirect = _safe_redirect_path(redirect_to)
    try:
        scope_str = resolve_scope_for_purpose(purpose)
    except IdPortenScopeNotConfiguredError as err:
        logger.warning("ID-porten start refused for purpose=%s: %s", purpose, err)
        return _failed("innlogging_ikke_mulig", redirect_to=safe_redirect)

    pkce = new_pkce_pair()
    now = utc_now()
    attempt = GovernmentLoginAttempt(
        user_id=user.id,
        state=generate_token(),
        nonce=generate_token(),
        code_verifier=pkce.verifier,
        redirect_to=safe_redirect,
        requested_scope=scope_str,
        created_at=now,
        expires_at=now + ATTEMPT_LIFETIME,
    )
    db.add(attempt)
    await db.commit()

    from myntos.core.i18n import normalize_language, parse_language_tag, pick_language

    # Prefer explicit ?lang= from the page, then the account's saved language
    # over the browser's Accept-Language header on top-level GET navigations so
    # a Norwegian user in an English browser stays on Norwegian ID-porten.
    explicit_lang = parse_language_tag(lang)
    if explicit_lang is not None:
        ui_locales = pick_language(explicit_lang)
    elif user.preferred_language:
        ui_locales = pick_language(normalize_language(user.preferred_language))
    else:
        ui_locales = pick_language()
    client = get_client()
    if purpose is not None:
        if ui_locales != "nb":
            url = await client.authorization_url(
                state=attempt.state,
                nonce=attempt.nonce,
                code_challenge=pkce.challenge,
                ui_locales=ui_locales,
                scope=scope_str,
            )
        else:
            url = await client.authorization_url(
                state=attempt.state,
                nonce=attempt.nonce,
                code_challenge=pkce.challenge,
                scope=scope_str,
            )
    elif ui_locales != "nb":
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
    # 303: follow with GET however this was reached.
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    bind_flow(response, attempt.state, ATTEMPT_LIFETIME)
    return response


@router.post("/idporten/mobile/start")
async def idporten_mobile_start(
    request: Request,
    response: Response,
    user: CurrentUser,
    db: DbSession,
    body: MobileIdPortenStartRequest | None = None,
) -> MobileIdPortenStartResponse:
    """Start a mobile ID-porten flow for Bearer-authenticated native app clients.

    Returns a single-use, 2-minute encrypted ``launch_url`` that the mobile app
    opens inside ``ASWebAuthenticationSession`` / Chrome Custom Tabs. Opening
    ``launch_url`` binds the browser-side flow cookie to ``attempt.state`` and
    redirects to ID-porten; the existing ``/idporten/callback`` then stores the
    government token on ``user.id`` and redirects back to ``<scheme>://idporten/callback``.

    Optional JSON body ``{"purpose": ...}`` narrows the requested scopes to that
    purpose; omitting the body preserves full configured scopes for existing
    mobile binaries. Closed to agent keys (403 ``not_for_agent_keys``). Returns
    503 when ID-porten, the token vault, or the requested purpose's scopes are
    unconfigured.
    """
    if not is_configured() or not vault_is_configured():
        raise _unavailable()

    purpose = body.purpose if body is not None else None
    try:
        scope_str = resolve_scope_for_purpose(purpose)
    except IdPortenScopeNotConfiguredError as err:
        logger.warning("Mobile ID-porten start refused for purpose=%s: %s", purpose, err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="innlogging med ID-porten er ikke satt opp for dette formålet",
        ) from None

    from myntos.core.i18n import pick_language

    pkce = new_pkce_pair()
    now = utc_now()
    attempt = GovernmentLoginAttempt(
        user_id=user.id,
        state=generate_token(),
        nonce=generate_token(),
        code_verifier=pkce.verifier,
        redirect_to=_MOBILE_PENDING,
        requested_scope=scope_str,
        created_at=now,
        expires_at=now + ATTEMPT_LIFETIME,
    )
    db.add(attempt)
    await db.commit()

    ui_locales = pick_language(user_language=user.preferred_language)
    ticket = _seal_mobile_launch(attempt.state, user.id, ui_locales)
    base = _public_api_base(request)
    response.headers["Cache-Control"] = "private, no-store"
    return MobileIdPortenStartResponse(
        launch_url=f"{base}/api/v1/skatt/idporten/mobile/launch?t={quote(ticket, safe='')}",
        callback_url=core_brand.mobile_idporten_callback_uri(),
        expires_at=(now + _MOBILE_LAUNCH_LIFETIME).isoformat(),
    )


@router.get("/idporten/mobile/launch")
async def idporten_mobile_launch(
    db: DbSession,
    t: str | None = None,
) -> RedirectResponse:
    """Consume a one-time mobile launch ticket, bind the flow cookie, and redirect to ID-porten.

    A browser auth sheet is looking at this URL, so missing, short, overlong, or
    tampered tickets redirect back to the mobile callback with an error marker
    instead of triggering FastAPI's 422 ``RequestValidationError`` (which renders
    raw JSON in the auth sheet and logs an ERROR to ``/drift/``).
    """
    if not is_configured() or not vault_is_configured():
        return _mobile_failed("innlogging_ikke_mulig")

    if not t or not (16 <= len(t) <= 2048):
        return _mobile_failed("innlogging_utlopt")

    opened = _open_mobile_launch(t)
    if opened is None:
        return _mobile_failed("innlogging_utlopt")
    state, user_id, ui_locales = opened

    now = utc_now()
    claimed = await db.execute(
        update(GovernmentLoginAttempt)
        .where(
            GovernmentLoginAttempt.state == state,
            GovernmentLoginAttempt.user_id == user_id,
            GovernmentLoginAttempt.redirect_to == _MOBILE_PENDING,
            GovernmentLoginAttempt.consumed_at.is_(None),
            GovernmentLoginAttempt.expires_at > now,
        )
        .values(redirect_to=_MOBILE_LAUNCHED)
        .execution_options(synchronize_session=False)
    )
    if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
        return _mobile_failed("innlogging_utlopt")

    attempt = await db.scalar(
        select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state)
    )
    if attempt is None:
        return _mobile_failed("innlogging_utlopt")
    await db.commit()
    challenge = _pkce_challenge(attempt.code_verifier)
    client = get_client()
    try:
        if attempt.requested_scope:
            if ui_locales != "nb":
                url = await client.authorization_url(
                    state=attempt.state,
                    nonce=attempt.nonce,
                    code_challenge=challenge,
                    ui_locales=ui_locales,
                    scope=attempt.requested_scope,
                )
            else:
                url = await client.authorization_url(
                    state=attempt.state,
                    nonce=attempt.nonce,
                    code_challenge=challenge,
                    scope=attempt.requested_scope,
                )
        elif ui_locales != "nb":
            url = await client.authorization_url(
                state=attempt.state,
                nonce=attempt.nonce,
                code_challenge=challenge,
                ui_locales=ui_locales,
            )
        else:
            url = await client.authorization_url(
                state=attempt.state,
                nonce=attempt.nonce,
                code_challenge=challenge,
            )
    except IdPortenError:
        logger.exception("ID-porten mobile launch failed to build authorization URL")
        return _mobile_failed("innlogging_ikke_mulig")

    redirect = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    redirect.headers["Cache-Control"] = "private, no-store"
    bind_flow(redirect, attempt.state, ATTEMPT_LIFETIME)
    return redirect


@router.get("/idporten/callback")
async def idporten_callback(
    request: Request,
    db: DbSession,
    signed_in: OptionalUser,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> RedirectResponse:
    """Finish the login and store the authorization.

    No ``CurrentUser`` dependency, so a lapsed cookie still lands on a page
    that says what happened rather than on a bare 401. But the browser that
    comes back has to be signed in as the account that started the flow,
    exactly as a BankID link must (``auth._finish_link``). The authorize URL is
    an ordinary link: started on one account and finished by somebody else, the
    other person's ID-porten login, their name, their fødselsnummer, the
    companies they can represent and the right to file for them, would land on
    the first account, and the register would then show that account as them.
    """
    now = utc_now()

    # Looked up before anything is decided, because the attempt is what knows
    # where the flow started. ID-porten returns ``state`` even when it refuses,
    # which is the whole reason a failure can go back where it came from.
    attempt = None
    if state is not None:
        attempt = await db.scalar(
            select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state)
        )
    came_from = attempt.redirect_to if attempt is not None else None

    if error is not None:
        safe_error = "".join(ch for ch in error[:64] if ch.isalnum() or ch in ("_", "-", "."))
        safe_desc = (
            " ".join(error_description.splitlines())[:200] if error_description is not None else ""
        )
        verified_flow = (
            attempt is not None
            and state is not None
            and attempt.consumed_at is None
            and as_utc(attempt.expires_at) > now
            and started_here(request, state)
        )
        if verified_flow and attempt is not None:
            # Consume the attempt once so a leaked or held state cannot replay
            # error callbacks to inflate /drift/ counts or re-arm alert mail.
            claimed_err = await db.execute(
                update(GovernmentLoginAttempt)
                .where(
                    GovernmentLoginAttempt.id == attempt.id,
                    GovernmentLoginAttempt.consumed_at.is_(None),
                    GovernmentLoginAttempt.expires_at > now,
                )
                .values(consumed_at=now)
                .execution_options(synchronize_session=False)
            )
            verified_flow = (cast(CursorResult[Any], claimed_err).rowcount or 0) == 1
            if verified_flow:
                attempt.consumed_at = now
                await db.flush()
        # ``error_description`` is written by ID-porten for us, not for the
        # person: it names scopes and client ids. Only elevate to ERROR when
        # the callback matches a live, single-use browser-bound flow so probes
        # or replayed states cannot inject /drift/ rows or arm the alert window.
        if not verified_flow:
            logger.warning(
                "Ignored unverified ID-porten callback error: error=%s",
                safe_error or "<invalid>",
            )
            return _failed("innlogging_avbrutt", redirect_to=came_from)
        if error in _USER_CANCELLED:
            logger.warning(
                "ID-porten login cancelled by user: error=%s description=%s",
                safe_error,
                safe_desc,
            )
            return _failed("innlogging_avbrutt", redirect_to=came_from)
        logger.error(
            "ID-porten refused the authorization request: error=%s description=%s",
            safe_error or "<invalid>",
            safe_desc,
        )
        return _failed("innlogging_ikke_mulig", redirect_to=came_from)

    if code is None or state is None:
        logger.warning(
            "ID-porten callback carried neither an error nor a usable "
            "code/state pair (code=%s, state=%s)",
            code is not None,
            state is not None,
        )
        return _failed("innlogging_avbrutt", redirect_to=came_from)

    if attempt is None or attempt.consumed_at is not None or as_utc(attempt.expires_at) <= now:
        return _failed("innlogging_utlopt", redirect_to=came_from)

    # Atomically claim the attempt before the exchange so concurrent callbacks
    # with the same state cannot both pass the single-use check.
    claimed = await db.execute(
        update(GovernmentLoginAttempt)
        .where(
            GovernmentLoginAttempt.id == attempt.id,
            GovernmentLoginAttempt.consumed_at.is_(None),
            GovernmentLoginAttempt.expires_at > now,
        )
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
        return _failed("innlogging_utlopt", redirect_to=came_from)
    attempt.consumed_at = now
    await db.flush()

    # Before the exchange, so a login finished in the wrong browser is never
    # turned into a token at all. The attempt stays spent: its link has been
    # used by somebody, and that is reason enough not to honour it again. Both
    # checks, because each covers what the other cannot: the cookie that the
    # browser is the one that started (deps.bind_flow), the session that the
    # browser is still signed in as the account the token will be stored on.
    is_mobile = attempt.redirect_to == _MOBILE_LAUNCHED
    if not started_here(request, state):
        logger.warning("ID-porten login finished in a browser that did not start it")
        return _failed("innlogging_annen_nettleser", redirect_to=attempt.redirect_to)
    if not is_mobile and (signed_in is None or signed_in.id != attempt.user_id):
        logger.warning("ID-porten login finished in a browser not signed in as its starter")
        return _failed("innlogging_annen_konto", redirect_to=attempt.redirect_to)

    try:
        login = await get_client().exchange_code(
            code=code, code_verifier=attempt.code_verifier, nonce=attempt.nonce
        )
    except IdPortenError as failure:
        # The exception carries the token endpoint's own complaint, which is
        # usually about the client assertion (a wrong kid, an unregistered key)
        # and is the only place that says so.
        logger.error("ID-porten refused the code exchange: %s", failure, exc_info=failure)
        return _failed("innlogging_feilet", redirect_to=attempt.redirect_to)

    # The assurance level actually reached, not the one requested. Skatteetaten
    # requires high for a submission, and a token that did not reach it must not
    # be stored as though it had - the check belongs here, once, rather than at
    # every call site that later trusts the row.
    required = get_settings().idporten_acr_values.strip()
    if required and login.acr != required:
        logger.warning(
            "ID-porten login reached acr=%s but %s is required; storing nothing",
            login.acr,
            required,
        )
        return _failed("for_lav_sikkerhet", redirect_to=attempt.redirect_to)

    try:
        attempt.sealed_token = seal(login.access_token)
        attempt.sealed_pid = seal(login.pid) if login.pid else None
    except IdPortenError as failure:
        logger.error("ID-porten vault failed to seal token: %s", failure, exc_info=failure)
        return _failed("innlogging_feilet", redirect_to=attempt.redirect_to)
    attempt.token_expires_at = login.expires_at
    attempt.pid = None
    attempt.acr = login.acr
    attempt.granted_scope = login.scope or attempt.requested_scope
    # And remember *who this account belongs to*, beyond the hour this token
    # lives. The attempt is an authorization and expires like one; the link is a
    # fact about the account, and it is what lets the member list say a
    # colleague has confirmed who they are, and the board list in
    # Enhetsregisteret say which of those people can open the books. Written
    # only after the assurance check above: a login that fell short is not
    # evidence of anything.
    await service.link_government_identity(
        db,
        user_id=attempt.user_id,
        pid=login.pid,
        full_name=login.name,
        acr=login.acr,
    )
    await db.commit()

    if is_mobile:
        return RedirectResponse(
            f"{core_brand.mobile_idporten_callback_uri()}?status=ok",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    return RedirectResponse(
        _frontend_url(attempt.redirect_to or DEFAULT_RETURN_PATH),
        status_code=status.HTTP_303_SEE_OTHER,
    )
