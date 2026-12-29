"""Keys for agents and integrations, from both ends.

**An agent's end** is three routes and no session: exchange a connection key or
a refresh token for tokens (``POST /agent/token``), stop the key
(``POST /agent/revoke``), and ask what the key is (``GET /agent/me``).
``llms.txt`` and the ``myntos-connect`` skill teach them in that order.

**A person's end** is the Tilgang section on /organisasjon/: switch keys on for
a company, make one, see them, stop one. Those routes are under
``/companies/{company_id}/`` like every other thing about one set of books, and
declare no key scope, because a key managing keys is access management, and no
key may do that (docs/agents-and-api.md rule 5).

The rules are in docs/agents-and-api.md; the mechanism in
:mod:`myntos.auth.agent_keys`.
"""

from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qsl

from fastapi import APIRouter, BackgroundTasks, Depends, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, select, update

from myntos import ext
from myntos.api.deps import (
    KEY_READ,
    NO_KEY_NEEDED,
    CurrentCaller,
    CurrentCompany,
    CurrentUser,
    DbSession,
    OutgoingMail,
    refuse_key,
)
from myntos.api.v1.auth.helpers import send_mail_quietly as _send_quietly
from myntos.api.v1.companies import CompanyResponse, _company_response_with_counts
from myntos.auth import agent_keys, idempotency, rate_limit
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.security import is_portal_origin
from myntos.domain.identity.access import (
    Permission,
    has_permission,
    permissions_for,
    require_permission,
)
from myntos.domain.identity.agent_key_mail import (
    key_created_mail,
    key_first_used_mail,
    key_stopped_mail,
)
from myntos.domain.identity.errors import (
    AgentKeyNotFoundError,
    AgentKeyRequiredError,
    AgentKeyStoppedError,
    InvalidGrantError,
    NotYourAgentError,
    PermissionDeniedError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import AgentKey, AgentKeyKind, AgentKeyStop, OrganizationRole
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company

router = APIRouter(tags=["agent"])


def _tilgang_url() -> str:
    return get_settings().frontend_base_url.rstrip("/") + "/organisasjon/#tilgang"


def _seconds_until(moment: datetime) -> int:
    return max(0, int((as_utc(moment) - utc_now()).total_seconds()))


# --- An agent's end ---------------------------------------------------------------


class TokenRequest(BaseModel):
    grant_type: Literal["connection_key", "refresh_token"]
    connection_key: str | None = None
    refresh_token: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - the scheme name, not a secret
    # Seconds, as OAuth has it.
    expires_in: int
    refresh_token: str
    refresh_token_expires_in: int
    # Space-separated, as OAuth has it: "read", "read write", "post read write".
    # What the key may do on its own.
    scope: str
    # The same, for what it may only ask to do: each such call is stored and
    # answered 202 approval_pending, and runs when its person approves it.
    approval_scope: str
    company_id: int
    company_name: str


@router.post(
    "/agent/token",
    openapi_extra=NO_KEY_NEEDED,
    dependencies=[Depends(rate_limit.check_token_endpoint_rate_limit)],
)
async def exchange_token(
    payload: TokenRequest,
    request: Request,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> TokenResponse:
    """Exchange a connection key or a refresh token for an access token and a new refresh token.

    This is the first call an agent makes and the one it makes every fifteen
    minutes after that. No Authorization header: the credential is in the body.

    **The first time**, send the connection key the person pasted
    (``myntos_ck_…``) with ``grant_type: "connection_key"``. It works once. The
    copy in the conversation is worthless afterwards, which is the point: chat
    transcripts are stored by the model provider and are not a safe place for a
    password.

    **Afterwards**, send the refresh token (``myntos_rt_…``) with
    ``grant_type: "refresh_token"``. Every refresh returns a *new* refresh token
    and spends the old one. Store the new one before doing anything else. A
    spent refresh token presented again more than 30 seconds after it was spent
    means somebody else has a copy, so the whole key is stopped and the person
    is e-mailed (``refresh_token_reused``).

    Use the access token (``myntos_at_…``) as ``Authorization: Bearer …`` on
    every other call, until it expires (``expires_in`` seconds, 15 minutes) or
    a call answers 401 ``invalid_agent_token``; then refresh once and retry.
    Refresh once, not once per parallel request.

    Refusals, all 400 unless noted, and what to do:

    - ``invalid_grant``: unknown, mistyped or wrong kind of token. The detail
      says which.
    - ``connection_key_spent``: the connection key was already exchanged. Use
      the refresh token from that exchange, or ask the person for a new key.
    - ``connection_key_expired``: not used within 24 hours. Ask for a new key.
    - ``refresh_token_reused``: the key has been stopped. Ask for a new key.
    - ``agent_key_stopped``: the key is revoked, older than a year, unused for
      30 days, or its person lost access to the books. Ask for a new key.
    - 403 ``agent_access_disabled``: the company switched keys off. Only an
      owner or admin can switch them back on.

    "Ask the person for a new key" always means: in Myntos, «Innstillinger
    for selskapet» → «Tilgang» → «Inviter en KI», then paste what it shows
    into the conversation.
    """
    client = request.headers.get("user-agent")
    if payload.grant_type == "connection_key":
        if not payload.connection_key:
            raise InvalidGrantError("connection_key mangler")
        pair = await agent_keys.exchange_connection_key(
            db, payload.connection_key.strip(), client=client
        )
        # The one moment a key changes hands, so the one message about it.
        from myntos.core.i18n import normalize_language

        person = pair.person
        if post.configured:
            background.add_task(
                _send_quietly,
                post,
                key_first_used_mail(
                    to=person.email,
                    full_name=person.full_name,
                    key_name=pair.key.name,
                    company_name=pair.company.name,
                    client=agent_keys.client_name(client),
                    url=_tilgang_url(),
                    language=normalize_language(person.preferred_language),
                ),
            )
    else:
        if not payload.refresh_token:
            raise InvalidGrantError("refresh_token mangler")
        outcome = await agent_keys.refresh(db, payload.refresh_token.strip(), client=client)
        if isinstance(outcome, agent_keys.StoppedForReuse):
            # Committed before the refusal, which rolls the request back, and
            # mailed inline, because a background task belongs to a response
            # and this request ends in an error.
            await db.commit()
            if post.configured:
                from myntos.core.i18n import normalize_language

                await post.send(
                    key_stopped_mail(
                        to=outcome.person.email,
                        full_name=outcome.person.full_name,
                        key_name=outcome.key.name,
                        company_name=outcome.company.name,
                        reason=AgentKeyStop.REUSE,
                        url=_tilgang_url(),
                        language=normalize_language(outcome.person.preferred_language),
                    )
                )
            raise agent_keys.reused_error()
        pair = outcome
    if pair.key.oauth_client_id is not None:
        oauth_client = await db.scalar(
            select(OAuthClient)
            .where(OAuthClient.client_id == pair.key.oauth_client_id)
            .execution_options(populate_existing=True)
        )
        if oauth_client is None or oauth_client.revoked_at is not None:
            await db.rollback()
            raise InvalidGrantError("nøkkelen er stoppet eller refresh_token er ugyldig")
    response = TokenResponse(
        access_token=pair.access_token,
        expires_in=_seconds_until(pair.access_expires_at),
        refresh_token=pair.refresh_token,
        refresh_token_expires_in=_seconds_until(pair.refresh_expires_at),
        scope=pair.key.scopes,
        approval_scope=pair.key.approval_scopes,
        company_id=pair.company.id,
        company_name=pair.company.name,
    )
    # Commit before returning so immediate Bearer calls never race with BackgroundTasks mail.
    await db.commit()
    return response


class RevokeRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)


async def _parse_revoke_request(request: Request) -> RevokeRequest:
    """Parse JSON or RFC 7009 ``application/x-www-form-urlencoded`` revocation payloads."""
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    data: dict[str, Any]
    if content_type == "application/x-www-form-urlencoded":
        raw_bytes = await request.body()
        try:
            raw_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RequestValidationError(
                [{"loc": ("body",), "msg": "invalid UTF-8 body", "type": "value_error"}]
            ) from exc
        data = dict(parse_qsl(raw_text, keep_blank_values=False))
    else:
        try:
            parsed_json = await request.json()
        except (ValueError, UnicodeDecodeError, RecursionError) as exc:
            raise RequestValidationError(
                [{"loc": ("body",), "msg": "invalid JSON body", "type": "json_invalid"}]
            ) from exc
        if not isinstance(parsed_json, dict):
            raise RequestValidationError(
                [{"loc": ("body",), "msg": "JSON object expected", "type": "dict_type"}]
            )
        data = dict(parsed_json)
    try:
        return RevokeRequest.model_validate(data)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc


@router.post(
    "/agent/revoke",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=NO_KEY_NEEDED,
    dependencies=[Depends(rate_limit.check_token_endpoint_rate_limit)],
)
async def revoke_token(request: Request, db: DbSession) -> None:
    """Stop the key a token belongs to. Any of its tokens will do.

    Accepts both JSON (``{"token": "..."}``) and RFC 7009
    ``application/x-www-form-urlencoded`` (``token=...&token_type_hint=...``).
    For an agent that suspects a leak: a token pasted somewhere it should not
    be, a refresh that answered something unexpected, a person who says "stop".
    Send any credential of the key (connection key, refresh token or access
    token) and the whole key stops working at once. No Authorization header:
    whoever holds a credential may always destroy it.

    Always 204, also for a token that does not exist, so the answer cannot be
    used to test which tokens are real. Afterwards, tell the person, and ask
    for a new key if they want to go on.
    """
    payload = await _parse_revoke_request(request)
    await agent_keys.stop_by_token(db, payload.token.strip())
    await db.commit()


class CompanyFeaturesResponse(BaseModel):
    vat_registered: bool = Field(
        description="Whether the company is registered for Norwegian VAT (mva)."
    )
    landbruk: bool = Field(description="Whether the agriculture add-on (landbruk) is enabled.")
    ki_enabled: bool = Field(
        description="Whether built-in KI features are switched on for these books."
    )
    custom_ki_backend: bool = Field(
        description="Whether the company uses its own configured KI backend."
    )
    is_test: bool = Field(
        default=False,
        description="Whether this is a practice test company (external filings and sends blocked).",
    )


class AgentSelfResponse(BaseModel):
    key_id: int
    name: str
    # ``agent`` for an exchanged agent/program key (``myntos_at_…``).
    key_kind: Literal["agent", "integration"] = "agent"
    # What the key may do on its own.
    scopes: list[str]
    # What it may only ask to do: a call needing one of these answers 202
    # approval_pending and waits for its person (myntos-godkjenning).
    approval_scopes: list[str]
    # Whether this key may fetch Open Banking / PSD2 bank details directly
    # without waiting for per-request approval on /godkjenning/.
    psd2_read_allowed: bool = False
    # Whether this key may read Mottatt email / Søppelpost contents and files
    # directly without waiting for per-request approval on /godkjenning/.
    mottak_mail_read_allowed: bool = False
    company_id: int
    company_name: str
    orgnr: str | None
    # Whose permissions the key works with. Every write is registered in
    # their name, "via" the key.
    person_name: str
    # The person's role on these books right now. A key never does more than
    # its scopes, and never more than this role allows either.
    role: str
    # Exact backend permission strings held by ``role`` (CLAUDE.md rule 2).
    permissions: list[str]
    # Rolling-minute request cap for this key (also reported in X-RateLimit-Limit).
    rate_limit_per_minute: int
    company_features: CompanyFeaturesResponse
    expires_at: datetime


@router.get("/agent/me", openapi_extra=KEY_READ)
async def who_am_i(caller: CurrentCaller, db: DbSession, post: OutgoingMail) -> AgentSelfResponse:
    """What this key is: which company, whose permissions, which scopes, and key limits.

    The second call an agent or program makes, after the exchange. Use
    ``company_id`` to build every other path (``/api/v1/companies/{company_id}/…``):
    a key works in exactly one company, and any other id answers 404.

    ``scopes`` decides what the key may do on its own: ``read`` reads,
    ``write`` makes drafts and other changes that can be undone, ``post`` does
    what cannot be undone (posting vouchers, issuing invoices).
    ``approval_scopes`` is what it may only *ask* to do: a call needing one of
    those is not carried out but stored, answered 202 ``approval_pending``, and
    run when the person approves it in Myntos (the skill myntos-godkjenning
    says how to follow it up). A scope in neither list answers 403
    ``missing_scope``. ``permissions`` lists the exact backend permissions held
    by ``role`` right now, ``rate_limit_per_minute`` states the rolling-minute
    request budget (also echoed in ``X-RateLimit-*`` response headers), and
    ``company_features`` summarizes active company flags (VAT, landbruk, KI).
    Some things no key can do whatever it holds: move money or change a bank
    account number, manage who has access, or delete the account. Those answer
    403 ``not_for_agent_keys``; tell the person to do them in Myntos.
    """
    if caller.key is None:
        raise AgentKeyRequiredError(
            "denne adressen svarer bare for en API-nøkkel, ikke for en innlogging"
        )
    key = caller.key.key
    company, membership = await ledger_service.get_company_for_user(
        db, company_id=key.company_id, user_id=key.user_id
    )
    from myntos.auth import passkeys as passkey_auth

    try:
        await passkey_auth.assert_company_2fa_satisfied(db, company, caller.key.user)
    except TwoFactorRequiredError as refusal:
        await refuse_key(db, post, caller.key, refusal)
    can_read_books = has_permission(membership.role, Permission.LEDGER_READ)
    has_custom_ki = await ext.has_custom_ki_backend(db, company.id) if can_read_books else False
    return AgentSelfResponse(
        key_id=key.id,
        name=key.name,
        key_kind="agent",
        scopes=sorted(scope.value for scope in key.scope_set),
        approval_scopes=sorted(scope.value for scope in key.approval_scope_set),
        psd2_read_allowed=bool(key.psd2_read_allowed),
        mottak_mail_read_allowed=bool(key.mottak_mail_read_allowed),
        company_id=company.id,
        company_name=company.name,
        orgnr=company.orgnr,
        person_name=caller.key.user.full_name,
        role=membership.role.value,
        permissions=sorted(perm.value for perm in permissions_for(membership.role)),
        rate_limit_per_minute=get_settings().agent_key_requests_per_minute,
        company_features=CompanyFeaturesResponse(
            vat_registered=bool(company.vat_registered) if can_read_books else False,
            landbruk=bool(company.landbruk) if can_read_books else False,
            ki_enabled=bool(company.ki_enabled),
            custom_ki_backend=has_custom_ki,
            is_test=bool(getattr(company, "is_test", False)),
        ),
        expires_at=agent_keys.year_end(key),
    )


# --- A person's end ---------------------------------------------------------------


class AgentKeyResponse(BaseModel):
    id: int
    company_id: int
    name: str
    scopes: list[str]
    # What the key may only ask to do, each request waiting for its person.
    approval_scopes: list[str]
    # Whether this key has ongoing permission to fetch Open Banking / PSD2
    # bank details without per-request approval on /godkjenning/.
    psd2_read_allowed: bool = False
    # Whether this key has ongoing permission to read Mottatt email /
    # Søppelpost contents and attachments without per-request approval.
    mottak_mail_read_allowed: bool = False
    # waiting: made, not yet taken into use. active: in use. stopped: revoked,
    # by a person or by Myntos (revoked_reason says which). expired: past a
    # deadline nobody had to act on.
    state: Literal["waiting", "active", "stopped", "expired"]
    person_name: str
    is_own: bool
    created_at: datetime
    expires_at: datetime
    connection_key_expires_at: datetime
    exchanged_at: datetime | None
    last_used_at: datetime | None
    # The agent's software, coarsely ("python-httpx"), never the whole
    # User-Agent string.
    last_used_client: str | None
    revoked_at: datetime | None
    revoked_reason: str | None


def _optional(moment: datetime | None) -> datetime | None:
    return None if moment is None else as_utc(moment)


def _key_response(key: AgentKey, *, user_id: int) -> AgentKeyResponse:
    return AgentKeyResponse(
        id=key.id,
        company_id=key.company_id,
        name=key.name,
        scopes=sorted(scope.value for scope in key.scope_set),
        approval_scopes=sorted(scope.value for scope in key.approval_scope_set),
        psd2_read_allowed=bool(key.psd2_read_allowed),
        mottak_mail_read_allowed=bool(key.mottak_mail_read_allowed),
        state=agent_keys.key_state(key, now=utc_now()),
        person_name=key.user.full_name,
        is_own=key.user_id == user_id,
        created_at=as_utc(key.created_at),
        expires_at=agent_keys.year_end(key),
        connection_key_expires_at=agent_keys.connection_deadline(key),
        exchanged_at=_optional(key.exchanged_at),
        last_used_at=_optional(key.last_used_at),
        last_used_client=agent_keys.client_name(key.last_used_client),
        revoked_at=_optional(key.revoked_at),
        revoked_reason=None if key.revoked_reason is None else key.revoked_reason.value,
    )


@router.get("/companies/{company_id}/agent-keys")
async def list_agent_keys(
    request: Request, context: CurrentCompany, user: CurrentUser, db: DbSession
) -> list[AgentKeyResponse]:
    """The keys made for these books, newest first, stopped and expired ones included.

    Everybody sees their own. Somebody with ``member:manage`` sees everyone's,
    because a key is access to the books and deciding who has access is
    theirs; it is also how an owner finds the key a colleague who left forgot
    to stop. Separated portal origins (``ansatt``/``timelister``) may only list
    own ``EMPLOYEE`` keys.
    """
    if not has_permission(context.membership.role, Permission.LEDGER_READ):
        require_permission(context.membership.role, Permission.AGENT_KEY_CREATE)
    if is_portal_origin(request) and context.membership.role is not OrganizationRole.EMPLOYEE:
        raise PermissionDeniedError(
            "agentnøkler for roller med regnskapstilgang må administreres under "
            "Innstillinger og Tilgang i Myntos, ikke fra ansatt- eller timelisteportalen."
        )
    everyone = not is_portal_origin(request) and has_permission(
        context.membership.role, Permission.MEMBER_MANAGE
    )
    keys = await agent_keys.list_keys(
        db, company_id=context.company.id, user_id=None if everyone else user.id
    )
    return [_key_response(key, user_id=user.id) for key in keys]


class CreateAgentKeyRequest(BaseModel):
    # What the person calls it: the agent, the machine, the purpose.
    name: str = Field(min_length=1, max_length=64)
    # "read" is always included. "write" and "post" need ledger:write.
    scopes: list[str] = Field(default_factory=lambda: ["read"], max_length=16)
    # What the key may only ask to do: "write", "post" or both, never one it
    # already holds in ``scopes``, and never "post" further than "write".
    approval_scopes: list[str] = Field(default_factory=list, max_length=16)

    @field_validator("name")
    @classmethod
    def _one_line(cls, value: str) -> str:
        # Shown in a list and inside «» in a sentence, so it is one line with
        # single spaces, and something has to be left once that is done.
        if "\x00" in value:
            raise ValueError("nøkkelnavnet inneholder ugyldige tegn")
        tidy = " ".join(value.split())
        if not tidy:
            raise ValueError("nøkkelen må ha et navn")
        return tidy


class IssuedAgentKeyResponse(BaseModel):
    company_id: int
    key: AgentKeyResponse
    # Shown once. Only its digest is stored, so it cannot be shown again.
    connection_key: str


@router.post("/companies/{company_id}/agent-keys", status_code=status.HTTP_201_CREATED)
async def create_agent_key(
    payload: CreateAgentKeyRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> IssuedAgentKeyResponse:
    """Make a key for an agent or a program, and show its connection key once.

    The key works with the caller's own permissions, narrowed to ``scopes``,
    in this company only. ``approval_scopes`` is what it may only ask to do:
    each such request waits for the caller on /godkjenning/ (rule 13). For
    each of ``write`` and ``post`` the choice is one of three, on its own,
    only with approval, or not at all, and posting never reaches further than
    writing (422 ``invalid_agent_scope``). Refused while the company has keys switched off
    (403 ``agent_access_disabled``), for a scope the caller's role cannot give
    (422 ``invalid_agent_scope``), and for an account that signs in with
    BankID (409 ``bankid_account``), until BankID says its terms allow it.

    The caller is mailed, so a key made with a stolen session does not go
    unnoticed. Requires ``agent_key:create`` (403 ``permission_denied`` for
    ``revisor``, whose access is read-only audit inspection without agent keys).
    """
    require_permission(context.membership.role, Permission.AGENT_KEY_CREATE)
    if is_portal_origin(request) and context.membership.role is not OrganizationRole.EMPLOYEE:
        raise PermissionDeniedError(
            "agentnøkler for roller med regnskapstilgang må opprettes under "
            "Innstillinger og Tilgang i Myntos, ikke fra ansatt- eller timelisteportalen."
        )
    scopes = agent_keys.parse_scopes(payload.scopes)
    issued = await agent_keys.issue_key(
        db,
        company=context.company,
        membership=context.membership,
        user=user,
        name=payload.name,
        scopes=scopes,
        approval_scopes=agent_keys.parse_approval_scopes(payload.approval_scopes, scopes=scopes),
        lock_user=True,
        session=context.session,
    )
    if post.configured:
        from myntos.core.i18n import pick_language

        background.add_task(
            _send_quietly,
            post,
            key_created_mail(
                to=user.email,
                full_name=user.full_name,
                key_name=issued.key.name,
                company_name=context.company.name,
                url=_tilgang_url(),
                language=pick_language(user_language=user.preferred_language),
            ),
        )
    issued.key.user = user
    response = IssuedAgentKeyResponse(
        company_id=context.company.id,
        key=_key_response(issued.key, user_id=user.id),
        connection_key=issued.connection_key,
    )
    # Commit before returning so immediate key exchange never races with BackgroundTasks mail.
    await db.commit()
    return response


@router.delete(
    "/companies/{company_id}/agent-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def stop_agent_key(
    key_id: int, request: Request, context: CurrentCompany, user: CurrentUser, db: DbSession
) -> None:
    """Stop a key at once. Its tokens stop working on their next request.

    Your own, always. Anybody's, with ``member:manage``. Somebody else's key,
    without it, is a 404, the same as a key that does not exist, because you
    cannot see it in the list either. Separated portal origins
    (``ansatt``/``timelister``) may only stop own ``EMPLOYEE`` keys.
    """
    if is_portal_origin(request) and context.membership.role is not OrganizationRole.EMPLOYEE:
        raise PermissionDeniedError(
            "agentnøkler for roller med regnskapstilgang må administreres under "
            "Innstillinger og Tilgang i Myntos, ikke fra ansatt- eller timelisteportalen."
        )
    key = await agent_keys.get_key(db, company_id=context.company.id, key_id=key_id)
    can_manage_others = not is_portal_origin(request) and has_permission(
        context.membership.role, Permission.MEMBER_MANAGE
    )
    if key.user_id != user.id and not can_manage_others:
        raise AgentKeyNotFoundError("fant ingen slik nøkkel")
    if key.revoked_at is not None:
        return
    # Atomic conditional UPDATE so concurrent security revocations (REUSE / REFUSALS)
    # keep their original revoked_reason instead of being overwritten with PERSON.
    await db.execute(
        update(AgentKey)
        .where(
            AgentKey.id == key.id,
            AgentKey.company_id == context.company.id,
            AgentKey.kind == AgentKeyKind.AGENT,
            AgentKey.revoked_at.is_(None),
        )
        .values(
            revoked_at=utc_now(),
            revoked_reason=AgentKeyStop.PERSON,
            psd2_read_allowed=False,
            mottak_mail_read_allowed=False,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()


class AgentKeyPsd2Request(BaseModel):
    """Enable or disable ongoing direct Open Banking / PSD2 bank access for one agent key."""

    allowed: bool


_READ_GATE_CONFIG: dict[
    Literal["psd2_read_allowed", "mottak_mail_read_allowed"], tuple[str, str, str]
] = {
    "psd2_read_allowed": (
        "direkte PSD2-banktilgang for agentnøkler må administreres i Myntos, "
        "ikke fra ansatt- eller timelisteportalen.",
        "bare den som laget nøkkelen kan gi direkte PSD2-banktilgang",
        "nøkkelen er stoppet eller utløpt, så direkte banktilgang kan ikke slås på",
    ),
    "mottak_mail_read_allowed": (
        "direkte lesetilgang til e-post i Innboks for agentnøkler må administreres i Myntos, "
        "ikke fra ansatt- eller timelisteportalen.",
        "bare den som laget nøkkelen kan gi direkte lesetilgang til e-post i Innboks",
        "nøkkelen er stoppet eller utløpt, så direkte e-postlesing kan ikke slås på",
    ),
}


async def _set_agent_key_read_gate(
    key_id: int,
    allowed: bool,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    *,
    attr: Literal["psd2_read_allowed", "mottak_mail_read_allowed"],
) -> AgentKeyResponse:
    portal_err, not_owner_err, stopped_err = _READ_GATE_CONFIG[attr]
    if is_portal_origin(request):
        raise PermissionDeniedError(portal_err)
    require_permission(context.membership.role, Permission.LEDGER_READ)
    key = await agent_keys.get_key(
        db, company_id=context.company.id, key_id=key_id, for_update=True
    )
    # Re-verify live role under AgentKey FOR UPDATE so a concurrent demotion
    # (e.g. member -> revisor/ansatt, which does not stop agent keys) or member
    # removal cannot race to enable direct PSD2 or Mottatt-mail access.
    live_role = await agent_keys.live_member_role(
        db, company_id=context.company.id, user_id=user.id
    )
    if live_role is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    require_permission(live_role, Permission.LEDGER_READ)
    if key.user_id != user.id and not has_permission(live_role, Permission.MEMBER_MANAGE):
        raise AgentKeyNotFoundError("fant ingen slik nøkkel")
    if allowed:
        if key.user_id != user.id:
            raise NotYourAgentError(not_owner_err)
        require_permission(live_role, Permission.AGENT_KEY_CREATE)
        company_enabled = await db.scalar(
            select(Company.agent_access_enabled).where(
                Company.id == context.company.id,
                Company.closed_at.is_(None),
            )
        )
        if not company_enabled or agent_keys.key_state(key, now=utc_now()) not in {
            "waiting",
            "active",
        }:
            raise AgentKeyStoppedError(stopped_err)
    setattr(key, attr, allowed)
    if not allowed:
        await idempotency.purge_for_key(db, key_id=key.id)
    await db.flush()
    return _key_response(key, user_id=user.id)


@router.put("/companies/{company_id}/agent-keys/{key_id}/psd2")
async def set_agent_key_psd2_access(
    key_id: int,
    payload: AgentKeyPsd2Request,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AgentKeyResponse:
    """Turn ongoing direct PSD2 bank access on or off for one agent key.

    Off by default on every newly created key so PSD2 bank details wait on
    /godkjenning/. Turning it **off** (``allowed=false``) is allowed for the
    key's owner or anyone with ``member:manage`` and immediately causes future
    PSD2 requests from this key to wait on /godkjenning/ again. Turning it
    **on** (``allowed=true``) is restricted to the key's own owner on a live
    key with ``ledger:read`` and ``agent_key:create`` (403 ``not_your_agent``
    for colleagues; 400 ``agent_key_stopped`` for a stopped or expired key).

    Closed to API keys (403 ``not_for_agent_keys``, rule 5).
    """
    return await _set_agent_key_read_gate(
        key_id, payload.allowed, request, context, user, db, attr="psd2_read_allowed"
    )


class AgentKeyMottakMailRequest(BaseModel):
    """Enable or disable ongoing direct Mottatt email reading for one agent key."""

    allowed: bool


@router.put("/companies/{company_id}/agent-keys/{key_id}/mottak-epost")
async def set_agent_key_mottak_mail_access(
    key_id: int,
    payload: AgentKeyMottakMailRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AgentKeyResponse:
    """Turn ongoing direct Mottatt email / Søppelpost reading on or off for one agent key.

    Off by default on every newly created key so Mottatt email contents and
    Søppelpost wait on /godkjenning/ (while count endpoints like
    ``GET …/mottak/antall`` work without approval). Turning it **off**
    (``allowed=false``) is allowed for the key's owner or anyone with
    ``member:manage`` and immediately causes future email reads from this key
    to wait on /godkjenning/ again. Turning it **on** (``allowed=true``) is
    restricted to the key's own owner on a live key with ``ledger:read`` and
    ``agent_key:create`` (403 ``not_your_agent`` for colleagues; 400
    ``agent_key_stopped`` for a stopped or expired key).

    Closed to API keys (403 ``not_for_agent_keys``, rule 5).
    """
    return await _set_agent_key_read_gate(
        key_id, payload.allowed, request, context, user, db, attr="mottak_mail_read_allowed"
    )


class AgentAccessRequest(BaseModel):
    enabled: bool


@router.put("/companies/{company_id}/agent-access")
async def set_agent_access(
    payload: AgentAccessRequest, context: CurrentCompany, db: DbSession
) -> CompanyResponse:
    """Switch keys for agents and integrations on or off for these books.

    Off by default. Owners and admins only (``member:manage``): letting a tool
    of somebody's own choosing read the books, with whatever model is behind
    it and wherever that model runs, is a decision about access, and the page
    says what it means before the switch is offered.

    Switching off stops every key at once, for good. Switching on again later
    brings none of them back, so nobody's forgotten key wakes up with it.

    Integration keys are not this switch's (rule 15): an owner made each one on
    its own, for a server, and stops each one on its own under Integrasjoner.
    """
    require_permission(context.membership.role, Permission.MEMBER_MANAGE)
    # Lock Company FOR UPDATE (matching agent_keys.issue_key) and re-verify
    # open company + live MEMBER_MANAGE role so concurrent closure or demotion
    # cannot re-enable agent access on a closed company or without permission.
    company = await db.scalar(
        select(Company)
        .where(Company.id == context.company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    live_role = await agent_keys.live_member_role(
        db, company_id=company.id, user_id=context.membership.user_id
    )
    if live_role is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    require_permission(live_role, Permission.MEMBER_MANAGE)
    if not payload.enabled:
        # Canonical Company -> OAuthAuthCode -> AgentKey order (matches revoke_oauth_client).
        await db.execute(
            delete(OAuthAuthCode).where(
                OAuthAuthCode.company_id == company.id, OAuthAuthCode.consumed_at.is_(None)
            )
        )
        stopped = await agent_keys.stop_keys(
            db, reason=AgentKeyStop.ACCESS_OFF, company_id=company.id, kind=AgentKeyKind.AGENT
        )
        if stopped:
            await idempotency.purge_for_keys(db, key_ids=[k.id for k in stopped])
    company.agent_access_enabled = payload.enabled
    await db.flush()
    return await _company_response_with_counts(db, company, context.membership)
