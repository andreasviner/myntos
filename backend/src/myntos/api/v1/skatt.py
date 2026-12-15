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

import base64
import hashlib
import json
import logging
from datetime import timedelta
from typing import Any, cast
from urllib.parse import quote, urlparse

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import CursorResult, select, update

from myntos.api.deps import CurrentUser, DbSession, OptionalUser, bind_flow, started_here
from myntos.auth.idporten.client import (
    IDPORTEN_PURPOSES,
    IdPortenError,
    IdPortenPurpose,
    IdPortenScopeNotConfiguredError,
    get_client,
    is_configured,
    new_pkce_pair,
    required_scopes_for,
    resolve_scope_for_purpose,
    satisfied_purposes,
)
from myntos.auth.idporten.vault import (
    TokenVaultError,
    derive_domain_fernet_key,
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
    flatten,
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

router = APIRouter(prefix="/skatt", tags=["skatt"])

# The round trip through ID-porten happens in one sitting. Shorter than the
# sign-in flow's window: this one ends at a BankID prompt the person is already
# holding their phone for, and a narrower window is a smaller replay target.
ATTEMPT_LIFETIME = timedelta(minutes=10)

# Mobile ID-porten handoff sentinels stored in ``redirect_to``. Because
# ``_safe_redirect_path`` only accepts paths starting with ``/``, no web caller
# can forge either sentinel.
_MOBILE_PENDING = "mobile:idporten:pending"
_MOBILE_LAUNCHED = "mobile:idporten:launched"
_MOBILE_LAUNCH_LIFETIME = timedelta(minutes=2)
_MOBILE_LAUNCH_HKDF_INFO = b"myntos.idporten.mobile_launch.v1"


class MobileIdPortenStartRequest(BaseModel):
    """Optional purpose narrowing the scopes asked of ID-porten from mobile."""

    purpose: IdPortenPurpose | None = None


class MobileIdPortenStartResponse(BaseModel):
    """One-time launch URL for completing ID-porten in a mobile auth sheet."""

    launch_url: str
    callback_url: str
    expires_at: str


class GovernmentLoginStatus(BaseModel):
    """What the frontend needs to decide whether to offer a submission."""

    # False when ID-porten or the token key is unconfigured. The UI must not
    # offer a login it cannot complete.
    available: bool
    # Whether a usable authorization exists right now (matching ``purpose`` when
    # the caller asked for a specific purpose).
    logged_in: bool
    # Ordered list of ID-porten purposes covered across all live unspent logins
    # currently held by this user (e.g. ``["identitet", "bekreft"]``).
    purposes: list[str] = Field(default_factory=list)
    # The person who authorized, when there is one. Shown so a user can see
    # *who* is about to file - a regnskapsforer may hold several logins.
    pid: str | None = None
    acr: str | None = None
    expires_at: str | None = None
    # The durable link, which outlives the authorization above. ``linked`` stays
    # true after the token expires: the question "have you shown us who you
    # are" has a different answer from "can you file right now", and the
    # interface asks both.
    linked: bool = False
    # The name ID-porten gave, when the deployment requests the ``profile``
    # scope. Null otherwise, and the interface says "bekreftet" without a name
    # rather than inventing one.
    linked_name: str | None = None
    linked_at: str | None = None


logger = logging.getLogger(__name__)

# Where a government login lands when the attempt did not say. ``/skatt/`` used
# to be this value and is not a page: every failure went to a 404 carrying a
# query string nothing read, which is a good way to lose a bug report. The
# confirm-company flow is the only thing that starts this login today, so its
# page is the honest fallback.
DEFAULT_RETURN_PATH = "/organisasjon/"

# The only two ID-porten error codes that mean the person changed their mind.
# Everything else is our registration or our request being wrong, and reporting
# those as "innloggingen ble avbrutt" sends whoever has to fix it looking at the
# user's behaviour rather than at Samarbeidsportalen. That mistake cost an
# afternoon once already: an unregistered scope in IDPORTEN_SCOPES arrives here
# as invalid_scope and used to be indistinguishable from a cancelled BankID.
_USER_CANCELLED = frozenset({"access_denied", "user_cancel"})


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="innlogging med ID-porten er ikke satt opp",
    )


def _safe_redirect_path(candidate: str | None) -> str | None:
    """Keep only site-relative paths, for the reason auth.py spells out."""
    if not candidate or not candidate.startswith("/") or candidate.startswith(("//", "/\\")):
        return None
    if "\\" in candidate or any(ord(char) < 0x20 or ord(char) == 0x7F for char in candidate):
        return None
    parsed = urlparse(candidate)
    return None if (parsed.scheme or parsed.netloc) else candidate[:512]


def _frontend_url(path: str) -> str:
    return f"{get_settings().frontend_base_url.rstrip('/')}{path}"


def _is_mobile_redirect(redirect_to: str | None) -> bool:
    return redirect_to in (_MOBILE_PENDING, _MOBILE_LAUNCHED)


def _mobile_failed(marker: str) -> RedirectResponse:
    return RedirectResponse(
        f"{core_brand.mobile_idporten_callback_uri()}?error={marker}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _mobile_launch_cipher() -> Fernet:
    key = get_settings().government_token_key.strip()
    if not key:
        raise _unavailable()
    derived = derive_domain_fernet_key(key.encode(), info=_MOBILE_LAUNCH_HKDF_INFO)
    return Fernet(derived)


def _seal_mobile_launch(state: str, user_id: int, ui_locales: str) -> str:
    payload = json.dumps({"s": state, "u": user_id, "l": ui_locales}, separators=(",", ":"))
    return _mobile_launch_cipher().encrypt(payload.encode("utf-8")).decode("ascii")


def _open_mobile_launch(token: str) -> tuple[str, int, str] | None:
    try:
        raw = _mobile_launch_cipher().decrypt(
            token.encode("ascii"), ttl=int(_MOBILE_LAUNCH_LIFETIME.total_seconds())
        )
        data = json.loads(raw.decode("utf-8"))
    except (InvalidToken, UnicodeError, ValueError, HTTPException):
        return None
    if not isinstance(data, dict):
        return None
    state = data.get("s")
    user_id = data.get("u")
    ui_locales = data.get("l")
    if (
        not isinstance(state, str)
        or not state
        or not isinstance(user_id, int)
        or isinstance(user_id, bool)
        or not isinstance(ui_locales, str)
    ):
        return None
    return state, user_id, ui_locales


def _pkce_challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )


def _public_api_base(request: Request) -> str:
    settings = get_settings()
    if settings.environment == "production":
        return core_brand.active_brand().public_api_url.rstrip("/")
    return str(request.base_url).rstrip("/")


def _failed(marker: str, *, redirect_to: str | None = None) -> RedirectResponse:
    """Back to the frontend with our own error code, never ID-porten's text.

    ``redirect_to`` is where the flow started, carried on the attempt row. The
    success path has always honoured it; losing it here dropped somebody who was
    confirming a company onto an unrelated page, holding a message about
    something they had not done.
    """
    if _is_mobile_redirect(redirect_to):
        return _mobile_failed(marker)
    safe_path = _safe_redirect_path(redirect_to) or DEFAULT_RETURN_PATH
    path, _, fragment = safe_path.partition("#")
    query = "&" if "?" in path else "?"
    target = f"{path}{query}error={marker}" + (f"#{fragment}" if fragment else "")
    return RedirectResponse(_frontend_url(target), status_code=status.HTTP_303_SEE_OTHER)


def _attempt_scopes(attempt: GovernmentLoginAttempt) -> set[str] | None:
    if attempt.granted_scope is None:
        return None
    return set(attempt.granted_scope.split())


def _configured_scope_set() -> set[str]:
    return set(get_settings().idporten_scopes.split())


async def _active_attempts(db: DbSession, user: User) -> list[GovernmentLoginAttempt]:
    """All live, unspent government logins held by ``user``, newest first.

    No ``LIMIT`` cap: a user may hold concurrent purpose-scoped logins (for
    example ``bekreft`` and ``mva``) alongside earlier expired attempts within
    the same day, so capping the query could silently hide a still-valid token.
    """
    now = utc_now()
    rows = await db.scalars(
        select(GovernmentLoginAttempt)
        .where(
            GovernmentLoginAttempt.user_id == user.id,
            GovernmentLoginAttempt.sealed_token.is_not(None),
            GovernmentLoginAttempt.used_at.is_(None),
        )
        .order_by(GovernmentLoginAttempt.id.desc())
    )
    return [
        row
        for row in rows
        if row.token_expires_at is not None and as_utc(row.token_expires_at) > now
    ]


def _pick_attempt(
    attempts: list[GovernmentLoginAttempt],
    *,
    purpose: IdPortenPurpose | None = None,
    configured: set[str] | None = None,
) -> GovernmentLoginAttempt | None:
    if not attempts:
        return None
    if purpose is None:
        return attempts[0]
    required = required_scopes_for(purpose)
    cfg = _configured_scope_set() if configured is None else configured
    for row in attempts:
        granted = _attempt_scopes(row)
        if granted is None:
            if purpose in satisfied_purposes(None, configured_scopes=cfg):
                return row
        elif required <= granted:
            return row
    return None


async def _active_attempt(
    db: DbSession,
    user: User,
    *,
    purpose: IdPortenPurpose | None = None,
) -> GovernmentLoginAttempt | None:
    """The caller's newest usable government login, optionally narrowed to ``purpose``.

    "Usable" is four conditions, and every one of them has to hold: a token was
    stored, it has not been spent, ID-porten's own expiry has not passed, and it
    belongs to this user. When ``purpose`` is given, the token's ``granted_scope``
    must also cover every scope required for that purpose (legacy rows with
    ``granted_scope IS NULL`` count as full-scope).
    """
    attempts = await _active_attempts(db, user)
    return _pick_attempt(attempts, purpose=purpose)


def open_attempt_pid(attempt: GovernmentLoginAttempt | None) -> str | None:
    """Return the 11-digit fødselsnummer from ``attempt``, decrypting ``sealed_pid``."""
    if attempt is None:
        return None
    sealed = getattr(attempt, "sealed_pid", None)
    if sealed:
        try:
            return open_sealed(sealed)
        except IdPortenError:
            logger.warning("Could not decrypt stored ID-porten pid for attempt", exc_info=True)
            return None
    legacy = getattr(attempt, "pid", None)
    return str(legacy) if legacy else None


def mask_pid(pid: str | None) -> str | None:
    """Return ``DDMMYY *****`` so browser status responses never expose full national IDs."""
    if not pid:
        return None
    digits = pid.strip()
    if len(digits) == 11 and digits.isascii() and digits.isdigit():
        return f"{digits[:6]} *****"
    return "****** *****"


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


class AuthorizedPartyResponse(BaseModel):
    """One company the logged-in person may report for.

    Deliberately narrower than what Altinn returns. Three things are dropped on
    the way through:

    - **``personId``.** Altinn lists person parties too, and identifies them by
      fødselsnummer. A picker of companies has no use for one, and a
      fødselsnummer that reaches a browser is a fødselsnummer in a screenshot,
      a bug report and a proxy log.
    - **Parties with no organisasjonsnummer.** Myntos keeps books for entities
      that have one. Everything else in the list is a person, and a person's
      skattemelding is not a set of books.
    - **Parties the person cannot actually act for**: the hierarchy
      placeholders Altinn includes solely so a tree can be drawn
      (``onlyHierarchyElementWithNoAccess``). Offering those would be offering
      a 403 dressed up as a choice. Deleted organizations the person still
      holds rights for *are* kept, marked with ``is_deleted=True``, because a
      dissolved company still owes its final skattemelding (forhåndsfastsetting).

    ``roles`` is passed on as Altinn's own role codes (``DAGL``, ``REGN``,
    ``LEDE``...), kept for backward compatibility alongside Altinn 3
    ``access_packages`` (tilgangspakker). Untranslated on purpose: both are
    what Altinn shows the same person in its own interface, and a helpful
    paraphrase here would be a second vocabulary for one fact. From 2026-12-01
    Altinn roles stop counting in access checks and tilgangspakker replace
    them, so a party may carry ``access_packages`` with an empty ``roles``
    list.
    """

    orgnr: str
    name: str
    # Altinn's own key for the party. The instance a filing eventually lands in
    # is created under it, so it travels with the choice rather than being
    # looked up again later.
    party_id: int
    # "AS", "ENK", "BEDR"... the same code Enhetsregisteret uses, when Altinn
    # knows it. Shown next to the name because a main unit and its subunit
    # frequently share one.
    unit_type: str | None
    # The main unit this is a subunit of, when it is one. A regnskapsfører
    # engaged for one department of a group needs to see which.
    parent_orgnr: str | None
    roles: list[str] = Field(
        description=(
            "Altinn role codes held for this party (for example DAGL, REGN, LEDE). "
            "Kept untranslated for backward compatibility alongside Altinn 3 "
            "access_packages (tilgangspakker)."
        ),
    )
    access_packages: list[str] = Field(
        default_factory=list,
        description=(
            "Altinn 3 access packages (tilgangspakker) held for this party "
            "(for example merverdiavgift, skatt-naering). Tilgangspakker replace "
            "Altinn roles in access checks from 2026-12-01, so a party may have "
            "access_packages even when roles is empty."
        ),
    )
    is_deleted: bool = Field(
        default=False,
        description=(
            "True when Altinn marks this company as deleted (isDeleted). Kept "
            "so dissolved companies can still be set up and confirmed for "
            "their final tax return, while being clearly marked in the picker."
        ),
    )
    # True when another organization has already confirmed ownership of this
    # orgnr: the "selskapet har allerede et regnskap registrert" case. Said
    # here, next to the choice, so the person is warned when they pick it
    # rather than when the confirmation asks afterwards. Which organization
    # holds the claim is never disclosed: the
    # caller is not a member of it, and the way in is to ask them, not us.
    claimed: bool = False


def _authorized_party_response(
    party: AuthorizedParty, *, parent_orgnr: str | None, claimed: bool
) -> AuthorizedPartyResponse:
    return AuthorizedPartyResponse(
        orgnr=party.orgnr or "",
        name=party.name,
        party_id=party.party_id,
        unit_type=party.unit_type,
        parent_orgnr=parent_orgnr,
        roles=list(party.authorized_roles),
        access_packages=list(party.authorized_access_packages),
        is_deleted=party.is_deleted,
        claimed=claimed,
    )


def _reportable(
    parties: list[AuthorizedParty], *, claimed: set[str]
) -> list[AuthorizedPartyResponse]:
    """The parties worth offering, flattened, each knowing its main unit.

    The parent is tracked here rather than in the integration because it is a
    presentation fact: Altinn's tree already says it by nesting, and this is the
    one place that turns the tree into a list and therefore has to say it in
    words instead.
    """
    offered: list[AuthorizedPartyResponse] = []
    for main_unit in parties:
        for party in flatten([main_unit]):
            if not party.is_usable or not party.is_organization:
                continue
            parent = main_unit.orgnr if party is not main_unit else None
            offered.append(
                _authorized_party_response(
                    party, parent_orgnr=parent, claimed=(party.orgnr or "") in claimed
                )
            )
    return offered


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


class DelegatedClientResponse(BaseModel):
    """One client organisation delegated to the signed-in person in Altinn."""

    orgnr: str
    name: str
    unit_type: str | None = None
    provider_name: str | None = None
    provider_orgnr: str | None = None
    access_packages: list[str] = Field(
        default_factory=list,
        description="Altinn 3 access packages (tilgangspakker) delegated for this client.",
    )
    roles: list[str] = Field(
        default_factory=list,
        description="Altinn role codes delegated for this client, when present.",
    )
    already_in_myntos: bool = False
    company_id: int | None = None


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
    company_by_orgnr = {company.orgnr: company.id for company, _ in memberships if company.orgnr}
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
    await db.flush()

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
    await db.flush()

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
            and started_here(request, state)
        )
        # ``error_description`` is written by ID-porten for us, not for the
        # person: it names scopes and client ids. Only elevate to ERROR when
        # the callback matches a live browser-bound flow so unauthenticated
        # probes cannot inject /drift/ rows or arm the 1-hour alert window.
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
    await db.flush()

    if is_mobile:
        return RedirectResponse(
            f"{core_brand.mobile_idporten_callback_uri()}?status=ok",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    return RedirectResponse(
        _frontend_url(attempt.redirect_to or DEFAULT_RETURN_PATH),
        status_code=status.HTTP_303_SEE_OTHER,
    )
