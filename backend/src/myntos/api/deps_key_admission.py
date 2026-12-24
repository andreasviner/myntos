"""Agent-key, integration-key, 2FA, and employee access-gate helpers for ``api.deps``."""

from __future__ import annotations

import json
from typing import NoReturn

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api import key_scopes as _key_scopes
from myntos.api.key_scopes import (
    KEY_ID_PORTEN_EXTENSION,
    approval_label_of,
    integration_purpose_of,
    key_scope_of,
    post_approval_label_of,
    post_when_of,
)
from myntos.api.psd2_gate import dynamic_psd2_label as _dynamic_psd2_label
from myntos.auth import agent_keys, approvals, idempotency, integration_keys
from myntos.auth.agent_keys import KeyAccess
from myntos.core.config import get_settings
from myntos.core.mail import Mailer
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.agent_key_mail import integration_key_stopped_mail, key_stopped_mail
from myntos.domain.identity.errors import (
    AgentRateLimitedError,
    IntegrationKeyWrongAddressError,
    MissingScopeError,
    NotForAgentKeysError,
    NotForIntegrationKeysError,
)
from myntos.domain.identity.models import (
    AgentKeyScope,
    AgentKeyStop,
    CompanyMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company


def _frontend_url(path: str) -> str:
    return get_settings().frontend_base_url.rstrip("/") + path


async def refuse_key(
    db: AsyncSession, post: Mailer, access: KeyAccess, error: Exception
) -> NoReturn:
    """Raise ``error``, and stop the key if it has been refused too often (rule 10).

    Only for the refusals an agent that read the documentation rarely meets:
    a route no key may call, a scope it was not given, another company's id.
    A burst of those is what a key being used to probe looks like. The stop is
    committed before the refusal goes out, because the request's transaction
    rolls back with the error, and the person is told at once, because a
    stopped key is something only they can replace.
    """
    key = access.key
    if agent_keys.count_refusal(key.id) and key.revoked_at is None:
        agent_keys.stop_key(key, AgentKeyStop.REFUSALS)
        await db.commit()
        if post.configured:
            from myntos.core.i18n import normalize_language

            mail = integration_key_stopped_mail if key.is_integration else key_stopped_mail
            section = "#integrasjoner" if key.is_integration else "#tilgang"
            await post.send(
                mail(
                    to=access.user.email,
                    full_name=access.user.full_name,
                    key_name=key.name,
                    company_name=access.company_name,
                    reason=AgentKeyStop.REFUSALS,
                    url=_frontend_url("/organisasjon/" + section),
                    language=normalize_language(access.user.preferred_language),
                )
            )
    raise error


def _is_allowed_employee_path(method: str, subpath: str) -> bool:
    """Whether ``OrganizationRole.EMPLOYEE`` (``ansatt``) may access ``subpath``."""
    return (
        (method == "GET" and subpath in ("", "/sikkerhet/2fa-policy"))
        or subpath in ("/timelister/meg", "/ansatt", "/min-lonn", "/agent-keys", "/godkjenninger")
        or subpath.startswith(
            ("/timelister/meg/", "/ansatt/", "/min-lonn/", "/agent-keys/", "/godkjenninger/")
        )
    )


async def _enforce_company_2fa(
    request: Request,
    db: AsyncSession,
    post: Mailer,
    *,
    company: Company,
    user: User,
    key_access: KeyAccess | None = None,
    session: UserSession | None = None,
) -> None:
    """Enforce per-company mandatory 2FA policy (SEC-02), preserving policy read exemption."""
    normalized_path = request.url.path.rstrip("/")
    policy_path = f"/api/v1/companies/{company.id}/sikkerhet/2fa-policy"
    if request.method == "GET" and normalized_path == policy_path:
        return
    from myntos.auth import passkeys as passkey_auth
    from myntos.domain.identity.errors import TwoFactorRequiredError

    try:
        await passkey_auth.assert_company_2fa_satisfied(db, company, user, session=session)
    except TwoFactorRequiredError as refusal:
        if key_access is not None:
            await refuse_key(db, post, key_access, refusal)
        raise


async def enforce_company_access_gates(
    request: Request,
    db: AsyncSession,
    post: Mailer,
    *,
    company: Company,
    membership: CompanyMembership,
    user: User,
    key_access: KeyAccess | None = None,
    session: UserSession | None = None,
) -> None:
    """Enforce mandatory company 2FA and the structural ``ansatt`` zero-books wall."""
    await _enforce_company_2fa(
        request,
        db,
        post,
        company=company,
        user=user,
        key_access=key_access,
        session=session,
    )
    if membership.role is OrganizationRole.EMPLOYEE:
        normalized_path = request.url.path.rstrip("/")
        company_prefix = f"/api/v1/companies/{company.id}"
        subpath = (
            normalized_path.removeprefix(company_prefix)
            if normalized_path.startswith(company_prefix)
            else normalized_path
        )
        if not _is_allowed_employee_path(request.method, subpath):
            from myntos.domain.identity.errors import PermissionDeniedError

            refusal_err = PermissionDeniedError("role 'ansatt' lacks access to accounting routes")
            if key_access is not None:
                await refuse_key(db, post, key_access, refusal_err)
            raise refusal_err


_FALSY_FLAG_STRINGS = frozenset({"", "0", "false", "f", "n", "no", "off"})


def _is_truthy_flag(value: object) -> bool:
    """Whether a query or JSON flag value evaluates to true (failing closed on truthy forms)."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() not in _FALSY_FLAG_STRINGS
    return bool(value)


async def resolve_effective_key_scope(
    request: Request, route: object
) -> tuple[AgentKeyScope | None, str | None]:
    """Effective scope and optional escalated approval label for ``request`` on ``route``.

    A ``key_write`` route that declares ``post_when_body`` or ``post_when_query``
    escalates to ``AgentKeyScope.POST`` whenever that flag is true, so a key
    holding only ``write`` can never post an immutable ledger voucher (such as a
    VAT settlement or reversal) and a key whose ``post`` scope is ask-first
    waits on ``/godkjenning/`` before anything is booked.
    """
    needed = key_scope_of(route)
    if needed is not AgentKeyScope.WRITE:
        return needed, None
    post_when = post_when_of(route)
    if post_when is None:
        return needed, None

    escalate = False
    query_field = post_when.get("query")
    if query_field is not None:
        for raw_val in request.query_params.getlist(query_field):
            if _is_truthy_flag(raw_val):
                escalate = True
                break

    body_field = post_when.get("body")
    if not escalate and body_field is not None:
        raw_ct = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if not raw_ct or raw_ct == "application/json" or raw_ct.endswith("+json"):
            content_length = request.headers.get("content-length")
            max_bytes = get_settings().agent_approval_max_bytes
            declared_ok = True
            if content_length is not None:
                try:
                    declared_ok = int(content_length.strip()) <= max_bytes
                except ValueError:
                    declared_ok = False
            if declared_ok:
                raw_body = await request.body()
                if raw_body and len(raw_body) <= max_bytes:
                    try:
                        parsed = json.loads(raw_body)
                    except (ValueError, UnicodeDecodeError):
                        parsed = None
                    if isinstance(parsed, dict) and body_field in parsed:
                        escalate = _is_truthy_flag(parsed[body_field])

    if escalate:
        return AgentKeyScope.POST, post_approval_label_of(route)
    return needed, None


async def admit_key(request: Request, db: AsyncSession, post: Mailer, access: KeyAccess) -> None:
    """Let a key through to this route, hold its request for approval, or say why not.

    Three outcomes for a route a key may call at all: the key holds the scope
    and the route runs; the key may only *ask* for it, and the request is
    stored to wait for its person (:func:`myntos.auth.approvals.hold`, rule
    13); or neither, and it is refused. A preview, which stores nothing, runs
    for a key that may only ask to write, because there is nothing to approve.
    A send is held even for a key that may post on its own (:func:`key_send`).
    """
    route = request.scope.get("route")
    needed, escalated_label = await resolve_effective_key_scope(request, route)
    key = access.key
    if needed is None:
        await refuse_key(
            db,
            post,
            access,
            NotForAgentKeysError(
                "dette kan ikke gjøres med en API-nøkkel, uansett hvilken tilgang den har. "
                "Personen må gjøre det selv, innlogget i Myntos."
            ),
        )
    may_ask = needed in key.approval_scope_set
    if needed not in key.scope_set and not may_ask:
        await refuse_key(
            db,
            post,
            access,
            MissingScopeError(
                f"nøkkelen har ikke tilgangen «{needed.value}». Personen kan lage en ny nøkkel "
                "med mer tilgang under Innstillinger for selskapet → Tilgang i Myntos."
            ),
        )
    rate = agent_keys.check_rate_limit(key.id)
    request.state.rate_limit = rate
    if not rate.allowed:
        raise AgentRateLimitedError(
            "for mange forespørsler med denne nøkkelen det siste minuttet. Vent litt og prøv igjen."
        )
    company_id = request.path_params.get("company_id")
    if company_id is not None and str(company_id) != str(key.company_id):
        await refuse_key(db, post, access, CompanyNotFoundError("finner ikke selskapet"))
    effective_role = access.role
    if company_id is not None:
        # Enforce mandatory company 2FA and the structural ``ansatt`` zero-books
        # wall BEFORE idempotency replay and BEFORE ``approvals.hold()`` so an
        # employee or non-2FA member can never queue approvals on forbidden routes.
        company, membership = await ledger_service.get_company_for_user(
            db, company_id=key.company_id, user_id=access.user.id
        )
        effective_role = membership.role
        await enforce_company_access_gates(
            request,
            db,
            post,
            company=company,
            membership=membership,
            user=access.user,
            key_access=access,
        )
    is_preview = _key_scopes.is_preview_route(route)
    is_send = _key_scopes.is_send_route(route)
    can_read_books = has_permission(effective_role, Permission.LEDGER_READ)
    if (not is_preview and not agent_keys.role_allows_scope(effective_role, needed)) or (
        is_send and not can_read_books
    ):
        from myntos.domain.identity.errors import PermissionDeniedError

        await refuse_key(
            db,
            post,
            access,
            PermissionDeniedError(
                f"role '{effective_role.value}' lacks permission for scope '{needed.value}'"
            ),
        )
    await idempotency.claim_or_replay(
        request, actor_key=f"key:{key.id}", company_scope=key.company_id
    )
    always_approve = _key_scopes.is_always_approve_route(route)
    is_psd2_route = _key_scopes.is_psd2_route(route)
    is_mottak_mail_route = _key_scopes.is_mottak_mail_route(route)
    psd2_hold_needed = is_psd2_route and not key.psd2_read_allowed and can_read_books
    mottak_mail_hold_needed = (
        is_mottak_mail_route and not key.mottak_mail_read_allowed and can_read_books
    )
    always_approve_hold = always_approve
    dynamic_psd2_label = (
        await _dynamic_psd2_label(request, db, key.company_id)
        if (not is_psd2_route and not key.psd2_read_allowed and can_read_books)
        else None
    )
    if (
        not psd2_hold_needed
        and not mottak_mail_hold_needed
        and dynamic_psd2_label is None
        and (is_preview or (needed in key.scope_set and not is_send and not always_approve_hold))
    ):
        return
    label = dynamic_psd2_label or escalated_label or approval_label_of(route)
    if label is None:
        # A writing, PSD2, or Mottatt-mail route without a label is a test failure
        # (test_every_writing_route_says_what_it_asks /
        # test_every_psd2_route_says_what_it_asks /
        # test_every_mottak_mail_route_says_what_it_asks), so this is the floor
        # under it rather than a path anybody takes.
        raise NotForAgentKeysError("denne handlingen kan ikke vente på godkjenning")
    await approvals.hold(
        request,
        db,
        key,
        scope=needed,
        label=label,
        is_psd2=is_psd2_route or dynamic_psd2_label is not None,
        is_mottak_mail=is_mottak_mail_route,
    )


async def admit_integration_key(
    request: Request, db: AsyncSession, post: Mailer, access: KeyAccess
) -> None:
    """Let a server's integration key through to this route, or say why not (rule 15).

    In this order, each for a reason. The address first, because a secret
    used from anywhere else is a copied secret, and it should learn nothing
    about which routes exist. Then the route, which must declare the key's
    purpose and must not be a send that goes with somebody's ID-porten login;
    a refusal for either counts towards the stop, as an agent key's probing
    does. Then the request limit. The company wall is
    :func:`get_company_context`'s, as for any key. There is no approval to
    hold for: an owner made this key so that the server need not ask.
    """
    key = access.key
    host = request.client.host if request.client is not None else None
    if not integration_keys.address_allowed(key.allowed_ips, host):
        await refuse_key(
            db,
            post,
            access,
            IntegrationKeyWrongAddressError(
                f"integrasjonsnøkkelen kan ikke brukes fra adressen {host or 'ukjent'}. En eier "
                "kan lage en ny nøkkel med riktig adresse under Innstillinger for selskapet → "
                "Integrasjoner i Myntos."
            ),
        )
    route = request.scope.get("route")
    purpose = integration_purpose_of(route)
    extra = getattr(route, "openapi_extra", None) or {}
    if (
        key.purpose is None
        or purpose != key.purpose.value
        or extra.get(KEY_ID_PORTEN_EXTENSION) is True
    ):
        await refuse_key(
            db,
            post,
            access,
            NotForIntegrationKeysError(
                "dette kan ikke gjøres med en integrasjonsnøkkel. Den kan bare lage, utstede og "
                "sende fakturaer, og lese hva som skjedde med dem."
            ),
        )
    rate = agent_keys.check_rate_limit(key.id)
    request.state.rate_limit = rate
    if not rate.allowed:
        raise AgentRateLimitedError(
            "for mange forespørsler med denne nøkkelen det siste minuttet. Vent litt og prøv igjen."
        )
    company_id = request.path_params.get("company_id")
    if company_id is not None and str(company_id) != str(key.company_id):
        await refuse_key(db, post, access, CompanyNotFoundError("finner ikke selskapet"))
    if company_id is not None:
        company, membership = await ledger_service.get_company_for_user(
            db, company_id=key.company_id, user_id=access.user.id
        )
        await enforce_company_access_gates(
            request,
            db,
            post,
            company=company,
            membership=membership,
            user=access.user,
            key_access=access,
        )
    await idempotency.claim_or_replay(
        request, actor_key=f"key:{key.id}", company_scope=key.company_id
    )
