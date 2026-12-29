"""Request-scoped dependencies: the database session, the caller, the cookie.

Two ways to present a session token, for two kinds of client:

- the ``myntos_session`` cookie, for the browser frontend; and
- ``Authorization: Bearer <token>``, for scripts, tests and any future CLI.

They carry the same token and are equally valid. The difference that matters is
CSRF: a cookie is attached by the browser automatically, so a cookie-authorised
state-changing request must additionally prove it came from our own frontend
(see :func:`_require_trusted_origin`). A bearer token has to be added by the
caller and is therefore immune to the same attack.

And a third credential, which is not a session at all: an access token from a
key a person made for their agent (``myntos_at_``, docs/agents-and-api.md). It
arrives as a bearer token and is told apart by its prefix. Everything a key may
and may not do is decided in one place, :func:`get_caller`, before any route
body runs:

- **the route must say a key may call it**, and with which scope
  (:data:`KEY_READ`, :func:`key_write`, :func:`key_post`, :func:`key_send`,
  :data:`KEY_PREVIEW` in its ``openapi_extra``). A route that says nothing is
  closed to keys, so a new route is safe before anybody has thought about
  agents, and rule 5 (no money, no access management) holds by those routes
  never saying so;
- **the key must carry that scope**, and the route's own permission check then
  runs against the person's role as it stands now, so a key is always the
  intersection of the two. A key that may only *ask* for the scope has its
  request stored to wait for its person instead (rule 13,
  :mod:`myntos.auth.approvals`), and a request the person approved comes back
  through here marked in the ASGI scope, and runs;
- **what leaves Myntos always waits** (:func:`key_send`): a filing, a check
  with Skatteetaten. It is held for the key's person even when the key may
  post on its own, because what has been sent cannot be called back;
- **the key's company is the only company**: any other id in the path is the
  same 404 a stranger gets (:func:`get_company_context`).

A fourth kind of bearer is a server's integration key (``myntos_ik_``,
:mod:`myntos.auth.integration_keys`, rule 15): a static secret an owner made
for one purpose. It is admitted here too, by checks of its own and in this
order (:func:`_admit_integration_key`): the request must come from one of its
addresses, the route must declare its purpose (:data:`INTEGRATION_EXTENSION`,
which no ID-porten send may carry), the request limit, and the company wall
as for any key. Then the route runs, a send included, with no approval: the
owner's decision of 2026-11-26.

And a fifth, which belongs to no company and no person: the operator key
(:mod:`myntos.auth.operator`), read by :func:`require_operator` on the routes
under ``/api/v1/drift`` and nowhere else. Those routes read no session and no
agent key, so neither can open them.
"""

import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps_cookies import (
    bind_flow as bind_flow,
)
from myntos.api.deps_cookies import (
    clear_session_cookie as clear_session_cookie,
)
from myntos.api.deps_cookies import (
    set_session_cookie as set_session_cookie,
)
from myntos.api.deps_cookies import (
    started_here as started_here,
)
from myntos.api.deps_key_admission import (
    admit_integration_key as _admit_integration_key,
)
from myntos.api.deps_key_admission import (
    admit_key as _admit_key,
)
from myntos.api.deps_key_admission import (
    enforce_company_access_gates as _enforce_company_access_gates,
)
from myntos.api.deps_key_admission import (
    refuse_key as refuse_key,
)
from myntos.api.deps_key_admission import (
    resolve_dynamic_key_scope as _resolve_dynamic_key_scope,
)
from myntos.api.deps_key_admission import (
    resolve_effective_key_scope as _resolve_effective_key_scope,
)
from myntos.api.key_scopes import (
    ATTACH_TO_VOUCHER as ATTACH_TO_VOUCHER,
)
from myntos.api.key_scopes import (
    FAKTURA_INTEGRATION as FAKTURA_INTEGRATION,
)
from myntos.api.key_scopes import (
    INTEGRATION_EXTENSION as INTEGRATION_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_ALWAYS_APPROVE_EXTENSION as KEY_ALWAYS_APPROVE_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_APPROVAL_ATTACHMENTS_EXTENSION as KEY_APPROVAL_ATTACHMENTS_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_APPROVAL_LABEL_EXTENSION as KEY_APPROVAL_LABEL_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_ID_PORTEN_EXTENSION as KEY_ID_PORTEN_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_ID_PORTEN_PURPOSE_EXTENSION as KEY_ID_PORTEN_PURPOSE_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_MOTTAK_MAIL_EXTENSION as KEY_MOTTAK_MAIL_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_POST_LABEL_EXTENSION as KEY_POST_LABEL_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_POST_WHEN_EXTENSION as KEY_POST_WHEN_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_PREVIEW as KEY_PREVIEW,
)
from myntos.api.key_scopes import (
    KEY_PREVIEW_EXTENSION as KEY_PREVIEW_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_PSD2_EXTENSION as KEY_PSD2_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_READ as KEY_READ,
)
from myntos.api.key_scopes import (
    KEY_SCOPE_EXTENSION as KEY_SCOPE_EXTENSION,
)
from myntos.api.key_scopes import (
    KEY_SEND_EXTENSION as KEY_SEND_EXTENSION,
)
from myntos.api.key_scopes import (
    NO_KEY_NEEDED as NO_KEY_NEEDED,
)
from myntos.api.key_scopes import (
    key_mottak_mail_read as key_mottak_mail_read,
)
from myntos.api.key_scopes import (
    key_post as key_post,
)
from myntos.api.key_scopes import (
    key_psd2_read as key_psd2_read,
)
from myntos.api.key_scopes import (
    key_send as key_send,
)
from myntos.api.key_scopes import (
    key_write as key_write,
)
from myntos.auth import agent_keys, approvals, idempotency, integration_keys
from myntos.auth.agent_keys import KeyAccess
from myntos.auth.operator import NotTheOperatorError, OperatorPageOffError, is_operator_key
from myntos.auth.sessions import resolve_session
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import current_language, set_language_from_user
from myntos.core.mail import Mailer, build_mailer
from myntos.core.security import origin_allowed_for_path
from myntos.db.session import get_session
from myntos.domain.identity import service
from myntos.domain.identity.errors import (
    AgentKeyStoppedError,
    IntegrationKeyStoppedError,
    InvalidAgentTokenError,
    MissingScopeError,
    NotForAgentKeysError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    OrganizationMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.storage import DocumentStorage, WorkingStore, get_storage, get_working_store

# Methods that cannot change server state, and so need no CSRF defence.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# Function-scoped so ``get_session()`` commits *before* FastAPI transmits the
# HTTP response; a failed commit raises 500 instead of returning 200/201 for
# data that never reached the database.
DbSession = Annotated[AsyncSession, Depends(get_session, scope="function")]
# Request-scoped strictly for SSE ``StreamingResponse`` routes whose async
# generator reads or writes the database while streaming frames.
StreamDbSession = Annotated[AsyncSession, Depends(get_session, scope="request")]


def _unauthenticated() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not signed in." if current_language() == "en" else "ikke innlogget",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization")
    if header is None:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def require_operator(request: Request) -> None:
    """Let the request through only with the operator key (docs/operator.md).

    A bearer token, never a cookie, so there is no CSRF to guard against and
    the browser's session goes along unread. 404 when the deployment has no
    operator key, or something in its place that is not a digest; 401 for a
    missing or wrong key. No lockout: the key is 256 random bits, so guessing
    is not a way in.
    """
    settings = get_settings()
    digest = settings.operator_key_digest
    if digest is None and settings.operator_key_sha256 is not None:
        raise OperatorPageOffError(
            "OPERATOR_KEY_SHA256 i .env er ikke en sjekksum, så driftssiden er av. Kjør "
            "python -m myntos.auth.operator og bruk linjen den skriver."
        )
    if digest is None:
        raise OperatorPageOffError(
            "Driftssiden er ikke slått på: OPERATOR_KEY_SHA256 mangler i .env, eller backend er "
            "ikke startet på nytt etter at den ble lagt inn."
        )
    presented = _bearer_token(request)
    if presented is None or not is_operator_key(presented, digest):
        raise NotTheOperatorError("Det er ikke driftsnøkkelen.")


def _require_trusted_origin(request: Request) -> None:
    """Reject cookie-authorised writes that did not come from our frontend.

    ``SameSite=Lax`` already stops a cross-site form POST from carrying the
    cookie, so this is the second layer rather than the only one: it covers
    clients where the cookie policy is weaker than we assume, and it fails
    closed when a browser sends no ``Origin`` on a state-changing request.

    ``Origin`` is set by the browser and cannot be forged by page script, which
    is what makes it usable as evidence. Separated portal origins
    (``ansatt``/``timelister``) are restricted to their portal endpoints (SEC-31).
    """
    settings = get_settings()
    origin = request.headers.get("Origin")
    if not origin_allowed_for_path(origin, request.url.path, settings, method=request.method):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="forespørselen kom fra et ukjent opphav",
        )


def get_mailer() -> Mailer:
    """Where outgoing mail goes, as a dependency for the same reason storage is.

    A test that asserts what an invitation says must not need an SMTP server,
    and a test that asserts what happens when sending *fails* must be able to
    make it fail on purpose.
    """
    return build_mailer()


OutgoingMail = Annotated[Mailer, Depends(get_mailer)]


@dataclass(frozen=True)
class Caller:
    """Who is making this request, and with what: a session or a key, never both."""

    session: UserSession | None
    key: KeyAccess | None
    #: The session's account. Held here because the database session only keeps
    #: what somebody still refers to, and would fetch it again for the route.
    user: User | None = None


async def get_caller(request: Request, db: DbSession, post: OutgoingMail) -> Caller:
    """The session or key behind this request, or 401.

    A key is admitted here or nowhere, so every route that knows who is
    calling, by any of the dependencies below, has been through the same gate.
    """
    settings = get_settings()
    replay = request.scope.get(approvals.REPLAY_SCOPE)
    if isinstance(replay, approvals.Replay):
        # A request the key's person approved on /godkjenning/, sent again by
        # myntos.auth.approvals.run. Bound to the exact approved method, path,
        # matched route template, scope, and company as defense-in-depth; every
        # company-wall and role permission check still runs as for any key.
        route = request.scope.get("route")
        needed, _ = await _resolve_effective_key_scope(request, route)
        if needed is AgentKeyScope.WRITE:
            dynamic_scope = await _resolve_dynamic_key_scope(request, db, replay.company_id)
            if dynamic_scope is not None:
                needed, _ = dynamic_scope
        if needed is None:
            raise NotForAgentKeysError("dette kan ikke gjøres med en API-nøkkel")
        if (
            request.method.upper() != replay.method.upper()
            or request.scope.get("path") != replay.path
        ):
            raise NotForAgentKeysError("godkjenningen gjelder ikke denne forespørselen")
        if replay.route_template is not None:
            matched_path = getattr(route, "path", None)
            expected_paths = {replay.route_template}
            if replay.route_template.startswith("/api/v1/"):
                expected_paths.add(replay.route_template.removeprefix("/api/v1"))
            if matched_path not in expected_paths:
                raise NotForAgentKeysError("godkjenningen gjelder ikke dette endepunktet")
        if replay.scope is not None and needed.value != replay.scope:
            raise NotForAgentKeysError("godkjenningen gjelder ikke denne tilgangen")
        access = await agent_keys.resolve_key_for_replay(db, replay.key_id)
        if not access.user.is_active or access.user.deleted_at is not None:
            raise AgentKeyStoppedError(
                "personen bak nøkkelen har ikke lenger tilgang til nøkler i regnskapet"
            )
        set_language_from_user(access.user.preferred_language)
        if access.key.company_id != replay.company_id:
            raise NotForAgentKeysError("godkjenningen gjelder ikke dette selskapet")
        path_company_id = request.path_params.get("company_id")
        if path_company_id is not None and str(path_company_id) != str(replay.company_id):
            raise CompanyNotFoundError("finner ikke selskapet")
        db.info[agent_keys.AGENT_KEY_INFO] = access.key.id
        return Caller(session=None, key=access)

    token = _bearer_token(request)
    if token is not None and integration_keys.is_integration_key(token):
        access = await integration_keys.resolve_integration_key(db, token, record_use=False)
        if not access.user.is_active or access.user.deleted_at is not None:
            raise IntegrationKeyStoppedError(
                "eieren som laget integrasjonsnøkkelen er ikke lenger eier av selskapet, så "
                "nøkkelen virker ikke. En eier må lage en ny under Innstillinger for selskapet → "
                "Integrasjoner."
            )
        set_language_from_user(access.user.preferred_language)
        await _admit_integration_key(request, db, post, access)
        if agent_keys.note_use(access.key, None, utc_now()):
            await db.commit()
        db.info[agent_keys.AGENT_KEY_INFO] = access.key.id
        return Caller(session=None, key=access)

    if token is not None and agent_keys.is_agent_credential(token):
        access = await agent_keys.resolve_access_token(db, token, record_use=False)
        if not access.user.is_active or access.user.deleted_at is not None:
            raise InvalidAgentTokenError(
                "tilgangsnøkkelen er ukjent eller utløpt. Forny den med fornyelsesnøkkelen "
                "(POST /api/v1/agent/token, grant_type «refresh_token») og prøv igjen."
            )
        set_language_from_user(access.user.preferred_language)
        await _admit_key(request, db, post, access)
        if agent_keys.note_use(access.key, None, utc_now()):
            await db.commit()
        # For the voucher stamp: see myntos.auth.agent_keys._stamp_vouchers.
        db.info[agent_keys.AGENT_KEY_INFO] = access.key.id
        return Caller(session=None, key=access)

    from_cookie = False
    if token is None:
        token = request.cookies.get(settings.session_cookie_name)
        from_cookie = token is not None
    if not token:
        raise _unauthenticated()

    if from_cookie and request.method not in SAFE_METHODS:
        _require_trusted_origin(request)

    session = await resolve_session(db, token, user_agent=request.headers.get("User-Agent"))
    if session is None:
        raise _unauthenticated()
    user = await db.get(User, session.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise _unauthenticated()
    set_language_from_user(user.preferred_language)
    raw_company = request.path_params.get("company_id")
    company_scope = 0
    if isinstance(raw_company, int):
        company_scope = max(0, raw_company)
    elif isinstance(raw_company, str):
        try:
            parsed_company = int(raw_company.strip())
        except ValueError:
            parsed_company = 0
        if parsed_company > 0:
            company_scope = parsed_company

    canonical_path = re.sub(r"/+", "/", request.url.path)
    has_write_idempotency = (
        request.headers.get("idempotency-key") is not None
        and request.method.upper() in idempotency.WRITE_METHODS
    )
    if has_write_idempotency and company_scope > 0:
        if canonical_path.startswith("/api/v1/companies/slettede/"):
            # Verify owner access (whether still closed or already reopened on a
            # legitimate idempotent retry) and mandatory 2FA BEFORE replaying a
            # cached 200 CompanyResponse from ``gjenapne``.
            from myntos.auth import passkeys as passkey_auth
            from myntos.domain.identity import closure

            try:
                company, _ = await closure.get_closed(
                    db, company_id=company_scope, user_id=session.user_id
                )
            except CompanyNotFoundError:
                company, membership = await ledger_service.get_company_for_user(
                    db, company_id=company_scope, user_id=session.user_id
                )
                if membership.role is not OrganizationRole.OWNER:
                    raise CompanyNotFoundError("finner ikke selskapet") from None
            await passkey_auth.assert_company_2fa_satisfied(db, company, user, session=session)
        else:
            # Verify active membership, non-closed company, and mandatory 2FA BEFORE
            # idempotency replay so removed members, non-2FA members, or closed
            # companies can never replay cached 2xx bodies.
            company, membership = await ledger_service.get_company_for_user(
                db, company_id=company_scope, user_id=session.user_id
            )
            await _enforce_company_access_gates(
                request,
                db,
                post,
                company=company,
                membership=membership,
                user=user,
                session=session,
            )
    elif has_write_idempotency and "organization_id" in request.path_params:
        raw_org = request.path_params.get("organization_id")
        org_id = 0
        if isinstance(raw_org, int):
            org_id = max(0, raw_org)
        elif isinstance(raw_org, str):
            try:
                org_id = max(0, int(raw_org.strip()))
            except ValueError:
                org_id = 0
        if org_id > 0:
            await service.get_membership(db, organization_id=org_id, user_id=session.user_id)

    await idempotency.claim_or_replay(
        request, actor_key=f"user:{session.user_id}", company_scope=company_scope
    )
    return Caller(session=session, key=None, user=user)


CurrentCaller = Annotated[Caller, Depends(get_caller)]


def has_key_post_scope(caller: Caller, request: Request) -> bool:
    """Whether the caller may perform ``post``-level bookings (human, ``post`` key, or replay)."""
    if caller.key is None:
        return True
    replay = request.scope.get(approvals.REPLAY_SCOPE)
    if isinstance(replay, approvals.Replay):
        return replay.scope == AgentKeyScope.POST.value
    return AgentKeyScope.POST in caller.key.key.scope_set


def require_key_post_scope(caller: Caller, request: Request) -> None:
    """Defense-in-depth check ensuring an agent key holds ``post`` (or a ``post`` approval).

    Called inside ``key_write`` routes whose optional flags (such as
    ``book_settlement`` or ``reverse_settlement``) or target adapter
    capabilities post immutable vouchers or archive bank statements.
    ``admit_key`` already enforces this before the handler runs; this guard
    ensures a malformed or edge-case payload can never bypass ``post``.
    """
    if has_key_post_scope(caller, request):
        return
    raise MissingScopeError(
        "nøkkelen har ikke tilgangen «post». Personen kan lage en ny nøkkel "
        "med mer tilgang under Innstillinger for selskapet → Tilgang i Myntos."
    )


async def get_current_session(caller: CurrentCaller) -> UserSession:
    """The caller's live session, or 401; never a key.

    Only reachable with a key on a route that declared a key scope and then
    asked for a session anyway, which is a mistake in the route, so it is
    refused rather than guessed at.
    """
    if caller.session is None:
        raise NotForAgentKeysError("dette kan bare gjøres innlogget i Myntos, ikke med en nøkkel.")
    return caller.session


CurrentSession = Annotated[UserSession, Depends(get_current_session)]


async def get_current_user(caller: CurrentCaller, db: DbSession) -> User:
    """The person behind the request: the session's account, or the key's person."""
    if caller.key is not None:
        set_language_from_user(caller.key.user.preferred_language)
        return caller.key.user
    assert caller.session is not None  # noqa: S101 - Caller holds exactly one
    user = caller.user or await db.get(User, caller.session.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise _unauthenticated()
    set_language_from_user(user.preferred_language)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_optional_session(
    request: Request, db: DbSession, post: OutgoingMail
) -> UserSession | None:
    """The caller's live session, or ``None`` for somebody who is not signed in.

    For the federated sign-in redirects, which a browser navigates to whether
    or not it holds a session. The switch to BankID needs the session itself,
    not only its account: it ends every other session and must spare this one.

    A key is not "nobody": these routes declare no key scope, so a key is
    refused here with the reason, rather than quietly treated as a visitor.
    """
    try:
        caller = await get_caller(request, db, post)
    except HTTPException:
        return None
    return caller.session


OptionalSession = Annotated[UserSession | None, Depends(get_optional_session)]


async def get_optional_user(session: OptionalSession, db: DbSession) -> User | None:
    """The signed-in caller, or ``None`` for somebody who is not signed in.

    For the federated sign-in redirects, which a browser navigates to whether
    or not it holds a session, and which have to know which: linking a provider
    to an account needs the account. Only ever on GET, so the origin check that
    guards cookie-authorised writes has nothing to do here. Built on
    :func:`get_optional_session` rather than beside it, so a route that asks
    for both resolves the session once.
    """
    if session is None:
        return None
    user = await db.get(User, session.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        return None
    return user


OptionalUser = Annotated[User | None, Depends(get_optional_user)]


async def get_current_membership(
    organization_id: int, user: CurrentUser, db: DbSession
) -> OrganizationMembership:
    """The caller's membership in the path's organization.

    Raises :class:`~myntos.domain.identity.errors.NotAMemberError`, which the
    error handler renders as 404: a non-member gets the same answer whether or
    not the organization exists.
    """
    return await service.get_membership(db, organization_id=organization_id, user_id=user.id)


CurrentMembership = Annotated[OrganizationMembership, Depends(get_current_membership)]


@dataclass(frozen=True)
class CompanyContext:
    """A company the caller may see, plus the role they hold over it.

    The two always travel together: no endpoint should be able to load a
    company without having also resolved what the caller is allowed to do with
    it, because that is exactly the pair a missing check separates.

    ``membership`` is a :class:`CompanyMembership`, one row per person per
    company. Access is not account-wide: somebody invited to help with one
    client's books has a row for that company and nothing for the twenty next
    to it, and can hold a different role on each.
    """

    company: Company
    membership: CompanyMembership
    # The key the request was made with, when it was. The person is still
    # ``membership``; this is only how they are acting.
    agent_key: AgentKey | None = None
    # Active browser/bearer session when invoked by a signed-in person.
    session: UserSession | None = None


async def get_company_context(
    request: Request,
    company_id: int,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
    post: OutgoingMail,
) -> CompanyContext:
    """Resolve the path's company through the caller's company memberships.

    Raises :class:`~myntos.domain.ledger.errors.CompanyNotFoundError` (404)
    both when the company does not exist and when the caller has no membership
    on it. The same answer for both, so the API cannot be used to find out
    which company ids are real.

    A key adds one wall before that: its own company and no other, even one its
    person is a member of (docs/agents-and-api.md rule 9). The same 404, so a
    key cannot tell its person's other companies from ids nobody holds.
    """
    if caller.key is not None and company_id != caller.key.key.company_id:
        await refuse_key(db, post, caller.key, CompanyNotFoundError("finner ikke selskapet"))
    company, membership = await ledger_service.get_company_for_user(
        db, company_id=company_id, user_id=user.id
    )
    await _enforce_company_access_gates(
        request,
        db,
        post,
        company=company,
        membership=membership,
        user=user,
        key_access=caller.key,
        session=caller.session,
    )
    return CompanyContext(
        company=company,
        membership=membership,
        agent_key=caller.key.key if caller.key is not None else None,
        session=caller.session,
    )


CurrentCompany = Annotated[CompanyContext, Depends(get_company_context)]


def can_see_psd2(request: Request, context: CompanyContext) -> bool:
    """Whether the current caller may receive Open Banking / PSD2 bank details.

    Humans (browser/bearer sessions) always see PSD2 data their role permits.
    An agent key sees PSD2 data only when its person enabled ongoing PSD2 bank
    access on the key (``psd2_read_allowed``) or when this request is the
    replayed execution of a PSD2 approval the person just accepted.
    """
    if context.agent_key is None:
        return True
    if context.agent_key.psd2_read_allowed:
        return True
    replay = request.scope.get(approvals.REPLAY_SCOPE)
    return isinstance(replay, approvals.Replay) and replay.is_psd2


def can_see_mottak_mail(request: Request, context: CompanyContext) -> bool:
    """Whether the current caller may see Mottatt email / Søppelpost details.

    Human sessions (including built-in site KI) always see Mottatt email and
    Søppelpost details their role permits. External agent keys only see raw
    email details or external Søppelpost sender addresses once their person
    enabled ongoing Mottatt email reading (``mottak_mail_read_allowed``) or
    during a single approved replay (``Replay.is_mottak_mail``).
    """
    if context.agent_key is None:
        return True
    if context.agent_key.mottak_mail_read_allowed:
        return True
    replay = request.scope.get(approvals.REPLAY_SCOPE)
    return isinstance(replay, approvals.Replay) and replay.is_mottak_mail


def get_document_storage() -> DocumentStorage:
    """The bilag storage backend, as a dependency so tests can substitute one."""
    return get_storage()


Storage = Annotated[DocumentStorage, Depends(get_document_storage)]


def get_working_files() -> WorkingStore:
    """Where uploads a job reads and then deletes are kept, as a dependency for the same reason."""
    return get_working_store()


Working = Annotated[WorkingStore, Depends(get_working_files)]
