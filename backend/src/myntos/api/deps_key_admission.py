"""Agent-key, integration-key, 2FA, and employee access-gate helpers for ``api.deps``."""

from __future__ import annotations

import json
import re
from typing import NoReturn

from fastapi import Request
from sqlalchemy import update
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
from myntos.api.psd2_gate import parse_int_path_param
from myntos.auth import agent_keys, approvals, idempotency, integration_keys
from myntos.auth.agent_keys import KeyAccess
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.mail import Mailer
from myntos.core.security import _exceeds_declared_content_length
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
    AgentKey,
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
        now = utc_now()
        stopped = await db.execute(
            update(AgentKey)
            .where(AgentKey.id == key.id, AgentKey.revoked_at.is_(None))
            .values(
                revoked_at=now,
                revoked_reason=AgentKeyStop.REFUSALS,
                psd2_read_allowed=False,
                mottak_mail_read_allowed=False,
            )
            .execution_options(synchronize_session=False)
        )
        agent_keys.stop_key(key, AgentKeyStop.REFUSALS, now=now)
        if getattr(stopped, "rowcount", 0) == 1:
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


_TILBUD_QUOTE_READ_RE = re.compile(r"^/tilbud(?:/\d+(?:/pdf)?)?$")
_TILBUD_PARTY_RE = re.compile(r"^/parties(?:/\d+)?$")
_TILBUD_PRODUCT_RE = re.compile(r"^/produkter(?:/\d+)?$")
_TILBUD_PAKKSEDDEL_RE = re.compile(r"^/utsendelse/tilbud/\d+/pakkseddel\.pdf$")
_TILBUD_SHARE_LINK_DELETE_RE = re.compile(r"^/utsendelse/delingslenker/\d+$")
_FAKTURA_DOC_GET_RE = re.compile(
    r"^/faktura/\d+(?:/(?:kontroll|ehf|pdf|pdf-med-vedlegg|forsendelse|purringer(?:/\d+/pdf)?))?$"
)
_FAKTURA_DOC_POST_RE = re.compile(
    r"^/faktura/\d+/(?:kopier|utsted|kreditnota|endre-dato(?:/forhandsvis)?|send|forsendelse/oppdater|purringer(?:/forhandsvis)?)$"
)
_FAKTURA_DOC_PATCH_RE = re.compile(r"^/faktura/\d+(?:/forfallsdato)?$")
_FAKTURA_DOC_ITEM_RE = re.compile(r"^/faktura/\d+$")
_FAKTURA_PEPPOL_SETTLE_RE = re.compile(r"^/peppol/sendinger/\d+/avklar$")
_FAKTURA_RECURRING_GET_RE = re.compile(
    r"^/faste-fakturaer/\d+/(?:forhandsvis|forhandsvis-pdf|historikk)$"
)
_FAKTURA_RECURRING_POST_RE = re.compile(r"^/faste-fakturaer/\d+/(?:generer|kjor)$")
_FAKTURA_RECURRING_ITEM_RE = re.compile(r"^/faste-fakturaer/\d+$")
_FAKTURA_RECURRING_AUTO_RE = re.compile(r"^/faste-fakturaer/\d+/automatisering$")
_FAKTURA_QUOTE_POST_RE = re.compile(r"^/tilbud/\d+/(?:status|til-faktura)$")
_FAKTURA_PAKKSEDDEL_RE = re.compile(r"^/utsendelse/(?:faktura|tilbud)/\d+/pakkseddel\.pdf$")
_FAKTURA_VEDLEGG_GET_RE = re.compile(r"^/utsendelse/faktura/\d+/vedlegg(?:/\d+)?$")
_FAKTURA_VEDLEGG_POST_RE = re.compile(r"^/utsendelse/faktura/\d+/vedlegg$")
_FAKTURA_VEDLEGG_DEL_RE = re.compile(r"^/utsendelse/faktura/\d+/vedlegg/\d+$")
_FAKTURA_GROUP_GET_RE = re.compile(r"^/utsendelse/kundegrupper(?:/\d+)?$")
_FAKTURA_GROUP_POST_RE = re.compile(r"^/utsendelse/kundegrupper/\d+/(?:medlemmer|massefakturer)$")
_FAKTURA_GROUP_PATCH_RE = re.compile(r"^/utsendelse/kundegrupper/\d+$")
_FAKTURA_GROUP_DEL_RE = re.compile(r"^/utsendelse/kundegrupper/\d+(?:/medlemmer/\d+)?$")


def _is_allowed_faktura_path(method: str, subpath: str) -> bool:
    """Whether ``OrganizationRole.FAKTURA`` (``faktura``) may access ``subpath``.

    Structural fail-closed wall for the zero-books sales & invoicing role:
    allows outgoing sales invoices, credit notes, reminders, recurring invoices,
    quotes/orders (including quote-to-invoice conversion), customers, products,
    and outbound delivery while blocking payment booking (``innbetalinger``,
    ``utbetalinger``), bad-debt write-offs (``tapsfor``), incoming EHF/Peppol
    registration, general ledger, bank/PSD2, suppliers, payroll, filings, and
    company settings before any handler runs.
    """
    verb = method.upper()
    if verb == "GET":
        return (
            subpath
            in (
                "",
                "/sikkerhet/2fa-policy",
                "/peppol",
                "/peppol/mottaker",
                "/faktura",
                "/faktura/logo",
                "/faktura/nummerserie",
                "/faktura/neste-nummer",
                "/faktura/valutakurs",
                "/faktura/utseende/eksempel",
                "/faktura/epost-utseende/eksempel",
                "/faste-fakturaer",
                "/faste-fakturaer/oppsett",
                "/utsendelse/delingslenker",
                "/utsendelse/epost/status",
                "/utsendelse/epost/logg",
                "/utsendelse/purreplan",
                "/utsendelse/purreplan/forfalte",
            )
            or bool(_FAKTURA_DOC_GET_RE.match(subpath))
            or bool(_FAKTURA_RECURRING_GET_RE.match(subpath))
            or bool(_TILBUD_QUOTE_READ_RE.match(subpath))
            or bool(_TILBUD_PARTY_RE.match(subpath))
            or bool(_TILBUD_PRODUCT_RE.match(subpath))
            or bool(_FAKTURA_PAKKSEDDEL_RE.match(subpath))
            or bool(_FAKTURA_VEDLEGG_GET_RE.match(subpath))
            or bool(_FAKTURA_GROUP_GET_RE.match(subpath))
        )
    if verb == "POST":
        return (
            subpath
            in (
                "/faktura",
                "/faste-fakturaer",
                "/faste-fakturaer/forhandsvis",
                "/faste-fakturaer/forhandsvis-pdf",
                "/faste-fakturaer/generer-forfalte",
                "/tilbud",
                "/parties",
                "/produkter",
                "/utsendelse/delingslenker",
                "/utsendelse/epost/send",
                "/utsendelse/kundegrupper",
                "/utsendelse/purreplan/kjor",
                "/utsendelse/inkasso/eksport",
            )
            or bool(_FAKTURA_DOC_POST_RE.match(subpath))
            or bool(_FAKTURA_PEPPOL_SETTLE_RE.match(subpath))
            or bool(_FAKTURA_RECURRING_POST_RE.match(subpath))
            or bool(_FAKTURA_QUOTE_POST_RE.match(subpath))
            or bool(_FAKTURA_VEDLEGG_POST_RE.match(subpath))
            or bool(_FAKTURA_GROUP_POST_RE.match(subpath))
        )
    if verb == "PATCH":
        return (
            bool(_FAKTURA_DOC_PATCH_RE.match(subpath))
            or bool(_FAKTURA_RECURRING_ITEM_RE.match(subpath))
            or bool(re.match(r"^/tilbud/\d+$", subpath))
            or bool(re.match(r"^/parties/\d+$", subpath))
            or bool(re.match(r"^/produkter/\d+$", subpath))
            or bool(_FAKTURA_GROUP_PATCH_RE.match(subpath))
        )
    if verb == "PUT":
        return bool(_FAKTURA_RECURRING_AUTO_RE.match(subpath))
    if verb == "DELETE":
        return (
            bool(_FAKTURA_DOC_ITEM_RE.match(subpath))
            or bool(_FAKTURA_RECURRING_ITEM_RE.match(subpath))
            or bool(re.match(r"^/tilbud/\d+$", subpath))
            or bool(re.match(r"^/produkter/\d+$", subpath))
            or bool(_TILBUD_SHARE_LINK_DELETE_RE.match(subpath))
            or bool(_FAKTURA_VEDLEGG_DEL_RE.match(subpath))
            or bool(_FAKTURA_GROUP_DEL_RE.match(subpath))
        )
    return False


def _is_allowed_tilbud_path(method: str, subpath: str) -> bool:
    """Whether ``OrganizationRole.TILBUD`` (``tilbud``) may access ``subpath``.

    Structural fail-closed wall mirroring ``_is_allowed_employee_path``: every
    company route outside quotes/order confirmations, customers, read-only
    products, and quote delivery is denied before any handler runs. Invoice
    conversion (``POST /tilbud/{id}/til-faktura``) is intentionally excluded.
    """
    verb = method.upper()
    if verb == "GET":
        return (
            subpath
            in (
                "",
                "/sikkerhet/2fa-policy",
                "/faktura/logo",
                "/utsendelse/delingslenker",
                "/utsendelse/epost/status",
                "/utsendelse/epost/logg",
            )
            or bool(_TILBUD_QUOTE_READ_RE.match(subpath))
            or bool(_TILBUD_PARTY_RE.match(subpath))
            or bool(_TILBUD_PRODUCT_RE.match(subpath))
            or bool(_TILBUD_PAKKSEDDEL_RE.match(subpath))
        )
    if verb == "POST":
        return subpath in (
            "/tilbud",
            "/parties",
            "/utsendelse/delingslenker",
            "/utsendelse/epost/send",
        ) or bool(re.match(r"^/tilbud/\d+/status$", subpath))
    if verb == "PATCH":
        return bool(re.match(r"^/tilbud/\d+$", subpath)) or bool(
            re.match(r"^/parties/\d+$", subpath)
        )
    if verb == "DELETE":
        return bool(re.match(r"^/tilbud/\d+$", subpath)) or bool(
            _TILBUD_SHARE_LINK_DELETE_RE.match(subpath)
        )
    return False


_EMPLOYEE_AGENT_KEY_DELETE_RE = re.compile(r"^/agent-keys/\d+$")
_MAX_PG_INT32 = 2_147_483_647


def _company_subpath(raw_path: str, company_id: int) -> str | None:
    """Extract the canonical subpath under ``/api/v1/companies/{company_id}``, or ``None``.

    Fails closed on duplicate slashes (``//``), backslashes, ASCII control
    characters (including trailing ``\\n`` which Python's ``$`` regex anchor
    otherwise matches), dot-segments (``.`` / ``..``), or non-matching/non-canonical
    company prefixes so zero-books path allowlists can never be tricked by path
    normalization edge cases or numeric prefix collisions.
    """
    if (
        "//" in raw_path
        or "\\" in raw_path
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_path)
    ):
        return None
    normalized = raw_path.rstrip("/")
    segments = normalized.split("/")
    if "." in segments or ".." in segments:
        return None
    prefix = f"/api/v1/companies/{company_id}"
    if normalized == prefix:
        return ""
    if normalized.startswith(prefix + "/"):
        return normalized[len(prefix) :]
    return None


def _is_allowed_employee_path(method: str, subpath: str) -> bool:
    """Whether ``OrganizationRole.EMPLOYEE`` (``ansatt``) may access ``subpath``."""
    verb = method.upper()
    if subpath == "/godkjenninger/innsending":
        return False
    return (
        (verb == "GET" and subpath in ("", "/sikkerhet/2fa-policy"))
        or (verb in ("GET", "POST") and subpath == "/agent-keys")
        or (verb == "DELETE" and bool(_EMPLOYEE_AGENT_KEY_DELETE_RE.match(subpath)))
        or subpath in ("/timelister/meg", "/ansatt", "/min-lonn", "/godkjenninger")
        or subpath.startswith(("/timelister/meg/", "/ansatt/", "/min-lonn/", "/godkjenninger/"))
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
    subpath = _company_subpath(request.url.path, company.id)
    if request.method.upper() == "GET" and subpath == "/sikkerhet/2fa-policy":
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
    """Enforce mandatory company 2FA and the structural zero-books role walls."""
    await _enforce_company_2fa(
        request,
        db,
        post,
        company=company,
        user=user,
        key_access=key_access,
        session=session,
    )
    role_check = {
        OrganizationRole.EMPLOYEE: ("ansatt", _is_allowed_employee_path),
        OrganizationRole.FAKTURA: ("faktura", _is_allowed_faktura_path),
        OrganizationRole.TILBUD: ("tilbud", _is_allowed_tilbud_path),
    }.get(membership.role)
    if role_check is None:
        return
    role_label, allow_fn = role_check
    subpath = _company_subpath(request.url.path, company.id)
    if subpath is None or not allow_fn(request.method, subpath):
        from myntos.domain.identity.errors import PermissionDeniedError

        refusal_err = PermissionDeniedError(
            f"role '{role_label}' lacks access to accounting routes"
        )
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
        # Inspect the body regardless of Content-Type so a write-only or ask-first
        # key sending a non-standard or duplicate Content-Type cannot bypass
        # post_when_body escalation or admission refusal counting.
        max_bytes = get_settings().agent_approval_max_bytes
        if _exceeds_declared_content_length(request.headers.getlist("content-length"), max_bytes):
            # Fail closed: if Content-Length is invalid, conflicting, or exceeds
            # max_bytes, escalate to POST rather than skipping post_when_body.
            escalate = True
        else:
            raw_body = await request.body()
            if len(raw_body) > max_bytes:
                escalate = True
            elif raw_body:
                try:
                    parsed = json.loads(raw_body)
                except (ValueError, UnicodeDecodeError, RecursionError):
                    parsed = None
                if isinstance(parsed, dict) and body_field in parsed:
                    escalate = _is_truthy_flag(parsed[body_field])

    if escalate:
        return AgentKeyScope.POST, post_approval_label_of(route)
    return needed, None


async def resolve_dynamic_key_scope(
    request: Request, db: AsyncSession, company_id: int
) -> tuple[AgentKeyScope, str] | None:
    """Escalate ``key_write`` routes to ``AgentKeyScope.POST`` based on target capabilities.

    For ``POST .../koblinger/{connection_id}/synkroniser``, direct bank
    connectors (:class:`~myntos.domain.koblinger.base.BankConnectorAdapter`)
    archive immutable bank statements into the bilag archive and therefore
    require ``post`` scope (direct or ask-first approval), whereas commerce/POS
    connectors only stage events and stay on ``write``.
    """
    if request.method.upper() != "POST":
        return None
    route = request.scope.get("route")
    raw_path = getattr(route, "path", None)
    if not isinstance(raw_path, str):
        return None
    normalized = raw_path.removeprefix("/api/v1")
    if normalized != "/companies/{company_id}/koblinger/{connection_id}/synkroniser":
        return None
    conn_id = parse_int_path_param(request.path_params.get("connection_id"))
    if conn_id is None or conn_id <= 0 or conn_id > _MAX_PG_INT32:
        return None
    from sqlalchemy import select

    from myntos.domain.koblinger.adapters import get_adapter
    from myntos.domain.koblinger.adapters.bank import BankConnectorAdapter
    from myntos.domain.koblinger.models import CommerceConnection

    provider = await db.scalar(
        select(CommerceConnection.provider).where(
            CommerceConnection.id == conn_id,
            CommerceConnection.company_id == company_id,
        )
    )
    if not provider:
        return None
    try:
        adapter = get_adapter(provider)
    except (KeyError, ValueError):
        return None
    if isinstance(adapter, BankConnectorAdapter):
        return AgentKeyScope.POST, "synkronisere banktransaksjoner fra tilkoblet bank"
    return None


async def _dynamic_mottak_mail_label(request: Request) -> str | None:
    """Return an approval label when an EHF booking attaches ``extra_mail_ids`` from Mottatt e-post.

    Fails closed on oversized/unreadable bodies or non-empty/malformed
    ``extra_mail_ids`` so an agent key without ``mottak_mail_read_allowed`` can
    never smuggle untrusted inbox documents into the bilag archive via direct
    ``post`` booking on incoming EHF invoices.
    """
    if request.method.upper() != "POST":
        return None
    route = request.scope.get("route")
    raw_path = getattr(route, "path", None)
    if not isinstance(raw_path, str):
        return None
    normalized = raw_path.removeprefix("/api/v1")
    if normalized != "/companies/{company_id}/peppol/innkommende/{incoming_id}/bokfor":
        return None

    label = "bokføre innkommende e-faktura med tilleggsvedlegg fra Mottatt e-post"
    max_bytes = get_settings().agent_approval_max_bytes
    if _exceeds_declared_content_length(request.headers.getlist("content-length"), max_bytes):
        return label
    raw_body = await request.body()
    if len(raw_body) > max_bytes:
        return label
    if not raw_body:
        return None
    try:
        parsed = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return label
    if not isinstance(parsed, dict):
        return label
    extra = parsed.get("extra_mail_ids")
    if extra is None or (isinstance(extra, list) and len(extra) == 0):
        return None
    return label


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
    company, membership = await ledger_service.get_company_for_user(
        db, company_id=key.company_id, user_id=access.user.id
    )
    effective_role = membership.role
    if company_id is not None:
        # Enforce mandatory company 2FA and the structural ``ansatt``/``tilbud``/``faktura``
        # zero-books walls BEFORE idempotency replay and BEFORE ``approvals.hold()`` so an
        # unauthorized or non-2FA member can never queue approvals on forbidden routes.
        await enforce_company_access_gates(
            request,
            db,
            post,
            company=company,
            membership=membership,
            user=access.user,
            key_access=access,
        )
    else:
        # Enforce mandatory company 2FA on non-company key-accessible routes too
        # (e.g. /agent/me, /enhetsregisteret*, /peppol/status, /cashflow/types, /faktura/katalog).
        await _enforce_company_2fa(
            request,
            db,
            post,
            company=company,
            user=access.user,
            key_access=access,
        )
    if needed is AgentKeyScope.WRITE:
        dynamic_scope = await resolve_dynamic_key_scope(request, db, key.company_id)
        if dynamic_scope is not None:
            needed, escalated_label = dynamic_scope
            if needed not in key.scope_set and needed not in key.approval_scope_set:
                await refuse_key(
                    db,
                    post,
                    access,
                    MissingScopeError(
                        "nøkkelen mangler tilgangen «post» for å synkronisere "
                        "banktransaksjoner inn i bilagsarkivet"
                    ),
                )
    is_preview = _key_scopes.is_preview_route(route)
    is_send = _key_scopes.is_send_route(route)
    can_read_books = has_permission(effective_role, Permission.LEDGER_READ)
    if not agent_keys.role_allows_scope(effective_role, needed) or (is_send and not can_read_books):
        from myntos.domain.identity.errors import PermissionDeniedError

        await refuse_key(
            db,
            post,
            access,
            PermissionDeniedError(
                f"role '{effective_role.value}' lacks permission for scope '{needed.value}'"
            ),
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
    dynamic_mottak_mail_label = (
        await _dynamic_mottak_mail_label(request)
        if (not is_mottak_mail_route and not key.mottak_mail_read_allowed and can_read_books)
        else None
    )
    direct_allowed = (
        not psd2_hold_needed
        and not mottak_mail_hold_needed
        and dynamic_psd2_label is None
        and dynamic_mottak_mail_label is None
        and (is_preview or (needed in key.scope_set and not is_send and not always_approve_hold))
    )
    await idempotency.claim_or_replay(
        request,
        actor_key=f"key:{key.id}",
        company_scope=key.company_id,
        require_approval_replay=not direct_allowed,
    )
    if direct_allowed:
        return
    label = (
        dynamic_psd2_label
        or dynamic_mottak_mail_label
        or escalated_label
        or approval_label_of(route)
    )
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
        is_mottak_mail=is_mottak_mail_route or dynamic_mottak_mail_label is not None,
        role=effective_role,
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
    company, membership = await ledger_service.get_company_for_user(
        db, company_id=key.company_id, user_id=access.user.id
    )
    if company_id is not None:
        await enforce_company_access_gates(
            request,
            db,
            post,
            company=company,
            membership=membership,
            user=access.user,
            key_access=access,
        )
    else:
        await _enforce_company_2fa(
            request,
            db,
            post,
            company=company,
            user=access.user,
            key_access=access,
        )
    await idempotency.claim_or_replay(
        request, actor_key=f"key:{key.id}", company_scope=key.company_id
    )
