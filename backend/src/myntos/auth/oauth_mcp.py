"""OAuth 2.1 + PKCE (S256), Streamable HTTP Remote MCP Server, and Developer Sandboxes.

Three cohesive developer-platform primitives:

1. **OAuth 2.1 + PKCE (S256 mandatory)**: public clients (MCP clients, desktop
   assistants, developer apps) authenticate through a human browser consent
   screen bound to one specific ``company_id`` and explicit scopes, then
   exchange ``code + code_verifier`` for a real Myntos :class:`AgentKey` token
   pair (``myntos_at_…`` + rotating ``myntos_rt_…``). Every Myntos agent rule
   (rule 5, approval gates, company pin, rate limit, voucher stamp) applies
   automatically.
2. **Streamable HTTP Remote MCP Server** (:func:`handle_mcp_jsonrpc`): JSON-RPC
   2.0 handler supporting ``initialize``, ``ping``, ``tools/list``, and
   ``tools/call`` over Bearer ``myntos_at_…`` tokens, strictly pinned to the
   token's ``company_id`` and never bypassing approval gates or rule 5.
3. **Developer Sandbox Companies**: creates real, isolated synthetic Norwegian AS
   demo companies tagged in ``sandbox_company`` with deterministic demo data
   (kontoplan, 3 parties, 2 products, 5 cash-flow vouchers, 2 invoice drafts)
   plus safe 1-click reset and deletion that can never touch production books.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth import agent_keys
from myntos.auth.agent_keys import KeyAccess, TokenPair
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient, SandboxCompany
from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import FakturaError
from myntos.domain.faktura.models import (
    DocumentSeries,
    DocumentYearSeries,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.models import AbsenceRecord

# Import frister AFTER ledger.service to respect module initialization order.
from myntos.domain.frister import service as frister_service
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    BankidAccountError,
    IdentityError,
    PermissionDeniedError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentKeyStop,
    AgentToken,
    CompanyMembership,
    Organization,
    OrganizationMembership,
    User,
)
from myntos.domain.identity.service import is_bankid_account
from myntos.domain.kontohjelp import service as kontohjelp_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import report as report_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError, InvalidOrgnrError, LedgerError
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.lonn.models import PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.domain.produkter import service as produkter_service
from myntos.domain.produkter.models import Product
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.errors import TimerError
from myntos.domain.timer.models import TimeEntryKind
from myntos.domain.vaktplan.models import WorkShift, WorkShiftStatus

_OSLO_TZ = ZoneInfo("Europe/Oslo")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

OAUTH_CLIENT_PREFIX: Final[str] = "myntos_oc_"
OAUTH_CODE_LIFETIME: Final[timedelta] = timedelta(minutes=5)
MAX_OAUTH_CLIENTS_PER_USER: Final[int] = 25
MAX_SANDBOX_COMPANIES_PER_USER: Final[int] = 5
MCP_PROTOCOL_VERSION: Final[str] = "2025-03-26"
SUPPORTED_MCP_PROTOCOL_VERSIONS: Final[tuple[str, ...]] = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
)
_SUPPORTED_OAUTH_GRANT_TYPES: Final[frozenset[str]] = frozenset(
    {"authorization_code", "refresh_token"}
)
SANDBOX_BANK_ACCOUNT: Final[str] = "12345678903"

_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")
_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9\-_]{43,128}$")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


# --- Domain errors ------------------------------------------------------------


class OAuthMcpError(Exception):
    """Base error for OAuth 2.1, Remote MCP, and Sandbox operations."""


class OAuthClientNotFoundError(OAuthMcpError):
    """No active OAuth client with that client_id was found."""


class InvalidOAuthRequestError(OAuthMcpError):
    """OAuth 2.1 request parameters, redirect URI, or PKCE challenge are invalid."""


class InvalidPkceVerifierError(OAuthMcpError):
    """PKCE S256 code_verifier did not match the authorized code_challenge."""


class InvalidAuthCodeError(OAuthMcpError):
    """The authorization code is unknown, expired, already used, or mismatched."""


class SandboxNotFoundError(OAuthMcpError):
    """No sandbox company with that id belongs to the caller."""


class SandboxLimitError(OAuthMcpError):
    """The user has reached the maximum number of active developer sandboxes."""


class InvalidSandboxRequestError(OAuthMcpError):
    """Invalid sandbox template or parameters."""


# --- OAuth 2.1 + PKCE helpers -------------------------------------------------


def validate_redirect_uri(uri: str) -> str:
    """Validate an OAuth 2.1 redirect URI (HTTPS or RFC 8252 loopback HTTP, no fragments)."""
    cleaned = uri.strip()
    if not cleaned or len(cleaned) > 512:
        raise InvalidOAuthRequestError("redirect_uri må være mellom 1 og 512 tegn")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned) or "\\" in cleaned:
        raise InvalidOAuthRequestError("redirect_uri inneholder ugyldige tegn")
    parsed = urlparse(cleaned)
    if parsed.fragment:
        raise InvalidOAuthRequestError("redirect_uri kan ikke inneholde fragment (#)")
    if parsed.username is not None or parsed.password is not None:
        raise InvalidOAuthRequestError("redirect_uri kan ikke inneholde brukernavn eller passord")
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host:
        raise InvalidOAuthRequestError("redirect_uri må inneholde et gyldig vertsnavn")
    if scheme == "https":
        return cleaned
    if scheme == "http" and host in _LOOPBACK_HOSTS:
        return cleaned
    raise InvalidOAuthRequestError(
        "redirect_uri må bruke https:// "
        "(eller http://localhost / http://127.0.0.1 for lokal utvikling)"
    )


def parse_redirect_uris(client: OAuthClient) -> list[str]:
    """Decode ``redirect_uris_json`` safely into a list of strings."""
    try:
        loaded = json.loads(client.redirect_uris_json)
    except json.JSONDecodeError:
        return []
    return [str(u) for u in loaded if isinstance(u, str)] if isinstance(loaded, list) else []


def compute_pkce_s256_challenge(code_verifier: str) -> str:
    """Compute RFC 7636 ``BASE64URL(SHA256(ASCII(code_verifier)))`` without padding."""
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    """Constant-time PKCE S256 verification per OAuth 2.1 / RFC 7636."""
    if not _PKCE_VERIFIER_RE.match(code_verifier):
        return False
    expected = compute_pkce_s256_challenge(code_verifier)
    return hmac.compare_digest(expected, code_challenge)


def _encode_oauth_scopes(
    scopes: frozenset[AgentKeyScope],
    approval_scopes: frozenset[AgentKeyScope],
) -> str:
    tokens = sorted(s.value for s in scopes) + sorted(
        f"approval:{s.value}" for s in approval_scopes
    )
    return " ".join(tokens)


def _decode_oauth_scopes(
    raw_scope: str,
) -> tuple[frozenset[AgentKeyScope], frozenset[AgentKeyScope]]:
    direct_words: list[str] = []
    approval_words: list[str] = []
    for word in raw_scope.split():
        cleaned = word.strip().lower()
        if not cleaned:
            continue
        if cleaned.startswith("approval:"):
            approval_words.append(cleaned.removeprefix("approval:"))
        else:
            direct_words.append(cleaned)
    direct = agent_keys.parse_scopes(direct_words)
    approval = agent_keys.parse_approval_scopes(approval_words, scopes=direct)
    return direct, approval


# --- OAuth 2.1 client & flow operations ---------------------------------------


async def register_oauth_client(
    db: AsyncSession,
    user: User,
    *,
    name: str,
    redirect_uris: Sequence[str],
) -> OAuthClient:
    """Register a new OAuth 2.1 public client owned by ``user``."""
    cleaned_name = " ".join(name.split()).strip()
    if not cleaned_name:
        raise InvalidOAuthRequestError("OAuth-klienten må ha et navn")
    if not redirect_uris:
        raise InvalidOAuthRequestError("oppgi minst en gyldig redirect_uri")
    if len(redirect_uris) > 10:
        raise InvalidOAuthRequestError("maksimalt 10 redirect_uri per OAuth-klient")

    valid_uris = list(dict.fromkeys(validate_redirect_uri(u) for u in redirect_uris))
    existing = await list_oauth_clients(db, user)
    if len(existing) >= MAX_OAUTH_CLIENTS_PER_USER:
        raise InvalidOAuthRequestError(
            f"kontoen har allerede maks antall OAuth-klienter ({MAX_OAUTH_CLIENTS_PER_USER})"
        )

    client_id = OAUTH_CLIENT_PREFIX + generate_token()[:24]
    client = OAuthClient(
        client_id=client_id,
        name=cleaned_name[:120],
        redirect_uris_json=json.dumps(valid_uris),
        created_by_user_id=user.id,
        created_at=utc_now(),
    )
    db.add(client)
    await db.flush()
    return client


async def register_dynamic_oauth_client(
    db: AsyncSession,
    *,
    client_name: str | None,
    redirect_uris: Sequence[str],
    grant_types: Sequence[str] | None = None,
    response_types: Sequence[str] | None = None,
    token_endpoint_auth_method: str | None = None,
) -> OAuthClient:
    """Register a public OAuth 2.1 + PKCE client via RFC 7591 Dynamic Client Registration.

    Used automatically by remote MCP clients (such as Claude, Claude Code, and
    Cursor) when connecting without a pre-registered ``client_id``. Public DCR
    grants zero access on its own: every token still requires an interactive
    human login, company selection, ``agent_access_enabled``, and consent on
    ``/oauth-godkjenn/`` with exact ``redirect_uri`` and PKCE S256 verification.
    """
    if not redirect_uris:
        raise InvalidOAuthRequestError("oppgi minst en gyldig redirect_uri")
    if len(redirect_uris) > 10:
        raise InvalidOAuthRequestError("maksimalt 10 redirect_uri per OAuth-klient")

    valid_uris = list(dict.fromkeys(validate_redirect_uri(u) for u in redirect_uris))

    if token_endpoint_auth_method is not None:
        cleaned_method = token_endpoint_auth_method.strip().lower()
        if cleaned_method and cleaned_method != "none":
            raise InvalidOAuthRequestError(
                "Myntos støtter bare offentlige OAuth 2.1 + PKCE-klienter "
                "(token_endpoint_auth_method=none)"
            )

    if grant_types is not None:
        cleaned_grants = [g.strip() for g in grant_types if g.strip()]
        if (
            not cleaned_grants
            or any(g not in _SUPPORTED_OAUTH_GRANT_TYPES for g in cleaned_grants)
            or "authorization_code" not in cleaned_grants
        ):
            raise InvalidOAuthRequestError(
                "støttede grant_types er authorization_code og refresh_token"
            )

    if response_types is not None:
        cleaned_responses = [r.strip() for r in response_types if r.strip()]
        if cleaned_responses != ["code"]:
            raise InvalidOAuthRequestError('bare response_types=["code"] støttes')

    cleaned_name = " ".join((client_name or "").split()).strip()
    if not cleaned_name:
        cleaned_name = urlparse(valid_uris[0]).hostname or "MCP-klient"

    client_id = OAUTH_CLIENT_PREFIX + generate_token()[:24]
    client = OAuthClient(
        client_id=client_id,
        name=cleaned_name[:120],
        redirect_uris_json=json.dumps(valid_uris),
        created_by_user_id=None,
        created_at=utc_now(),
    )
    db.add(client)
    await db.flush()
    return client


async def prune_unused_dynamic_oauth_clients(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    unused_after: timedelta = timedelta(days=30),
) -> int:
    """Delete stale unowned DCR ``OAuthClient`` rows with no keys or pending auth codes."""
    cutoff = (now or utc_now()) - unused_after
    active_key_clients = select(AgentKey.oauth_client_id).where(
        AgentKey.oauth_client_id.is_not(None)
    )
    active_code_clients = select(OAuthAuthCode.client_id)
    result = await db.execute(
        delete(OAuthClient).where(
            OAuthClient.created_by_user_id.is_(None),
            OAuthClient.created_at <= cutoff,
            OAuthClient.client_id.not_in(active_key_clients),
            OAuthClient.client_id.not_in(active_code_clients),
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def list_oauth_clients(db: AsyncSession, user: User) -> list[OAuthClient]:
    """List active OAuth 2.1 clients created by ``user``."""
    return list(
        await db.scalars(
            select(OAuthClient)
            .where(
                OAuthClient.created_by_user_id == user.id,
                OAuthClient.revoked_at.is_(None),
            )
            .order_by(OAuthClient.created_at.desc(), OAuthClient.id.desc())
        )
    )


async def get_active_oauth_client(db: AsyncSession, client_id: str) -> OAuthClient:
    """Look up an active OAuth client by public ``client_id``."""
    client = await db.scalar(
        select(OAuthClient).where(
            OAuthClient.client_id == client_id.strip(),
            OAuthClient.revoked_at.is_(None),
        )
    )
    if client is None:
        raise OAuthClientNotFoundError("ukjent eller tilbakekalt OAuth-klient")
    return client


async def revoke_oauth_client(db: AsyncSession, user: User, *, client_id: str) -> None:
    """Revoke an OAuth client owned by ``user`` (404 if absent or owned by someone else)."""
    client = await db.scalar(
        select(OAuthClient).where(
            OAuthClient.client_id == client_id.strip(),
            OAuthClient.created_by_user_id == user.id,
            OAuthClient.revoked_at.is_(None),
        )
    )
    if client is None:
        raise OAuthClientNotFoundError("fant ingen slik OAuth-klient på kontoen din")
    now = utc_now()
    client.revoked_at = now
    # Immediately invalidate any unconsumed authorization codes issued for this client.
    await db.execute(
        delete(OAuthAuthCode).where(
            OAuthAuthCode.client_id == client.client_id,
            OAuthAuthCode.consumed_at.is_(None),
        )
    )
    # Immediately revoke all AgentKeys (and purge their active access/refresh tokens)
    # minted by this OAuth client so revoking the client terminates all sessions (SEC-17).
    child_key_ids = list(
        await db.scalars(
            select(AgentKey.id).where(
                AgentKey.oauth_client_id == client.client_id,
                AgentKey.revoked_at.is_(None),
            )
        )
    )
    if child_key_ids:
        await db.execute(
            update(AgentKey)
            .where(AgentKey.id.in_(child_key_ids), AgentKey.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=AgentKeyStop.PERSON)
            .execution_options(synchronize_session="fetch")
        )
        await db.execute(delete(AgentToken).where(AgentToken.key_id.in_(child_key_ids)))
    await db.flush()


async def verify_oauth_refresh_client(
    db: AsyncSession,
    *,
    refresh_token: str,
    client_id: str | None,
) -> None:
    """Validate that an OAuth refresh token belongs to an active matching client (SEC-17)."""
    token_row = await db.scalar(
        select(AgentToken).where(AgentToken.token_hash == hash_token(refresh_token.strip()))
    )
    if token_row is None:
        return
    key = await db.get(AgentKey, token_row.key_id)
    if key is None or key.oauth_client_id is None:
        return
    if client_id is not None and client_id.strip() and client_id.strip() != key.oauth_client_id:
        raise InvalidOAuthRequestError("client_id stemmer ikke med utstedt refresh_token")
    client = await db.scalar(
        select(OAuthClient).where(
            OAuthClient.client_id == key.oauth_client_id,
            OAuthClient.revoked_at.is_(None),
        )
    )
    if client is None:
        raise OAuthClientNotFoundError("OAuth-klienten er tilbakekalt")


async def verify_oauth_authorize_client(
    db: AsyncSession,
    *,
    client_id: str,
    redirect_uri: str,
) -> tuple[OAuthClient, str]:
    """Validate ``client_id`` and exact registered ``redirect_uri`` before showing consent.

    OAuth 2.1 §4.1.2.1 requires verifying both before rendering the consent UI
    or ever redirecting back to ``redirect_uri`` (including on Cancel).
    """
    client = await get_active_oauth_client(db, client_id)
    cleaned_uri = validate_redirect_uri(redirect_uri)
    allowed_uris = parse_redirect_uris(client)
    if cleaned_uri not in allowed_uris:
        raise InvalidOAuthRequestError("redirect_uri er ikke registrert for denne OAuth-klienten")
    return client, cleaned_uri


@dataclass(frozen=True)
class IssuedAuthCode:
    """Single-use OAuth 2.1 authorization code returned to the consent page."""

    code: str
    redirect_uri: str
    expires_at: datetime
    company_id: int
    scopes: list[str]
    approval_scopes: list[str]


async def authorize_oauth(
    db: AsyncSession,
    user: User,
    *,
    client_id: str,
    company_id: int,
    redirect_uri: str,
    scopes: Sequence[str],
    approval_scopes: Sequence[str] = (),
    code_challenge: str,
    code_challenge_method: str = "S256",
) -> IssuedAuthCode:
    """Issue a 5-minute single-use OAuth 2.1 authorization code after user consent.

    Enforces exact redirect URI match, mandatory PKCE ``S256``, company membership,
    ``agent_access_enabled``, BankID restriction, and role permission bounds so
    OAuth never weakens any Myntos agent security invariant.
    """
    if code_challenge_method != "S256":
        raise InvalidOAuthRequestError("OAuth 2.1 krever PKCE med code_challenge_method «S256»")
    cleaned_challenge = code_challenge.strip()
    if not _PKCE_CHALLENGE_RE.match(cleaned_challenge):
        raise InvalidOAuthRequestError("ugyldig PKCE code_challenge (forventet base64url SHA-256)")

    client = await get_active_oauth_client(db, client_id)
    cleaned_uri = validate_redirect_uri(redirect_uri)
    allowed_uris = parse_redirect_uris(client)
    if cleaned_uri not in allowed_uris:
        raise InvalidOAuthRequestError("redirect_uri er ikke registrert for denne OAuth-klienten")

    # Enforce BankID account restriction before minting an auth code rather than
    # letting consent succeed and fail only later at token exchange.
    if await is_bankid_account(db, user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og kan ikke utstede API- eller OAuth-nøkler"
        )

    company, membership = await ledger_service.get_company_for_user(
        db, company_id=company_id, user_id=user.id
    )
    from myntos.auth import passkeys as passkey_auth

    await passkey_auth.assert_company_2fa_satisfied(db, company, user)
    require_permission(membership.role, Permission.AGENT_KEY_CREATE)
    if not company.agent_access_enabled:
        raise InvalidOAuthRequestError(
            "nøkler for KI-agenter og API er ikke slått på for dette selskapet. "
            "Slå på API-tilgang under Innstillinger for selskapet → Tilgang først."
        )

    parsed_scopes = agent_keys.parse_scopes(scopes)
    parsed_approval = agent_keys.parse_approval_scopes(approval_scopes, scopes=parsed_scopes)
    agent_keys.require_role_allows(membership.role, parsed_scopes | parsed_approval)

    now = utc_now()
    raw_code = "myntos_ac_" + generate_token()
    expires_at = now + OAUTH_CODE_LIFETIME
    db.add(
        OAuthAuthCode(
            code_hash=hash_token(raw_code),
            client_id=client.client_id,
            user_id=user.id,
            company_id=company.id,
            redirect_uri=cleaned_uri,
            scopes=_encode_oauth_scopes(parsed_scopes, parsed_approval),
            code_challenge=cleaned_challenge,
            code_challenge_method="S256",
            created_at=now,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return IssuedAuthCode(
        code=raw_code,
        redirect_uri=cleaned_uri,
        expires_at=expires_at,
        company_id=company.id,
        scopes=sorted(s.value for s in parsed_scopes),
        approval_scopes=sorted(s.value for s in parsed_approval),
    )


async def exchange_oauth_code(
    db: AsyncSession,
    *,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    client_ua: str | None = None,
) -> TokenPair:
    """Exchange an OAuth 2.1 auth code + PKCE S256 verifier for a rotating AgentKey pair."""
    now = utc_now()
    auth_row = await db.scalar(
        select(OAuthAuthCode).where(OAuthAuthCode.code_hash == hash_token(code.strip()))
    )
    if (
        auth_row is None
        or auth_row.consumed_at is not None
        or as_utc(auth_row.expires_at) <= now
        or auth_row.client_id != client_id.strip()
        or auth_row.redirect_uri != redirect_uri.strip()
    ):
        raise InvalidAuthCodeError("autorisasjonskoden er ugyldig, utløpt eller allerede brukt")

    client = await get_active_oauth_client(db, auth_row.client_id)

    if not verify_pkce_s256(code_verifier.strip(), auth_row.code_challenge):
        # Single-use even on PKCE failure so a leaked code cannot be brute-forced (SEC-17).
        await db.execute(
            update(OAuthAuthCode)
            .where(OAuthAuthCode.id == auth_row.id, OAuthAuthCode.consumed_at.is_(None))
            .values(consumed_at=now)
        )
        await db.commit()
        raise InvalidPkceVerifierError(
            "PKCE code_verifier samsvarer ikke med code_challenge (S256)"
        )

    # Atomically consume the authorization code so concurrent replays cannot mint two keys.
    spent = await db.execute(
        update(OAuthAuthCode)
        .where(OAuthAuthCode.id == auth_row.id, OAuthAuthCode.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise InvalidAuthCodeError("autorisasjonskoden ble nettopp brukt et annet sted")

    user = await db.get(User, auth_row.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise InvalidAuthCodeError("brukerkontoen er ikke lenger aktiv")

    company, membership = await ledger_service.get_company_for_user(
        db, company_id=auth_row.company_id, user_id=user.id
    )
    direct_scopes, approval_scopes = _decode_oauth_scopes(auth_row.scopes)
    key_name = f"OAuth: {client.name}"[:64]

    issued = await agent_keys.issue_key(
        db,
        company=company,
        membership=membership,
        user=user,
        name=key_name,
        scopes=direct_scopes,
        approval_scopes=approval_scopes,
        oauth_client_id=client.client_id,
    )
    return await agent_keys.exchange_connection_key(
        db,
        issued.connection_key,
        client=client_ua or f"oauth:{client.name}",
    )


# --- Streamable HTTP Remote MCP Server (JSON-RPC 2.0) -------------------------


ACCOUNTING_MCP_TOOLS: Final[list[dict[str, Any]]] = [
    {
        "name": "get_company_overview",
        "description": (
            "Return company profile, active features, and current-year cash-flow summary "
            "(total_in, total_out, net, cash_position, vat_position) for the pinned company."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {
                    "type": "integer",
                    "description": "Financial year to summarize (defaults to current year).",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_vouchers",
        "description": (
            "List posted cash-flow vouchers for the token's pinned company, newest first."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {"type": "integer", "description": "Optional financial year filter."},
                "search": {"type": "string", "description": "Optional description/party search."},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 25,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_resultat_balanse",
        "description": (
            "Compute Norwegian Resultatregnskap (P&L) and Balanse (Balance Sheet) for a date range "
            "or financial year directly from the immutable double-entry ledger."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {"type": "integer", "description": "Full calendar year (e.g. 2026)."},
                "from_date": {"type": "string", "description": "Start date YYYY-MM-DD."},
                "to_date": {"type": "string", "description": "End date YYYY-MM-DD."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_invoices",
        "description": (
            "List sales invoices, credit notes, and drafts for the token's pinned company."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["utkast", "utstedt"],
                    "description": "Optional invoice status filter.",
                },
                "search": {"type": "string", "description": "Optional search by number or buyer."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_deadlines",
        "description": (
            "List upcoming and overdue Norwegian statutory deadlines (MVA, a-melding, "
            "skattemelding, aksjonærregisteroppgave, årsregnskap) for the pinned company."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "search_kontohjelp",
        "description": (
            "Search Norwegian NS 4102 accounting guidance, booking scenarios, and glossary terms "
            "tailored to the pinned company's chart of accounts, org form, and VAT status."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Norwegian search query (e.g. 'kaffe', '6540').",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_invoice_draft",
        "description": (
            "Create an editable sales invoice draft (utkast) in the pinned company. Requires "
            "direct write scope and ledger:write permission; never issues or sends an invoice."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "buyer_name": {"type": "string", "description": "Customer name (if no party_id)."},
                "party_id": {"type": "integer", "description": "Existing customer party id."},
                "due_date": {"type": "string", "description": "Optional due date YYYY-MM-DD."},
                "note": {"type": "string", "description": "Optional note on invoice."},
                "lines": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "description": {"type": "string"},
                            "quantity": {
                                "type": "string",
                                "description": "Decimal string, e.g. '2'",
                            },
                            "unit_price": {
                                "type": "string",
                                "description": "Unit price NOK excl. VAT, e.g. '1250.00'",
                            },
                            "tax_code": {
                                "type": "string",
                                "description": "SAF-T sales VAT code ('3','31','33','5','6','0').",
                                "default": "3",
                            },
                        },
                        "required": ["description", "quantity", "unit_price"],
                    },
                },
            },
            "required": ["lines"],
            "additionalProperties": False,
        },
    },
]

EMPLOYEE_MCP_TOOLS: Final[list[dict[str, Any]]] = [
    {
        "name": "list_my_projects",
        "description": (
            "List active projects and activity presets the signed-in user is allowed to log hours "
            "on in the pinned company. Returns project id, code, name, and activities only, with "
            "zero billing rates, budgets, or customer financials."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_my_week",
        "description": (
            "Return the signed-in user's own ISO weekly timesheet (Mon-Sun), Norwegian public "
            "holidays, flexitime balance, arbeidsmiljøloven § 10-4 warnings, and period status, "
            "strictly non-financial and scoped to the caller alone."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "week_date": {
                    "type": "string",
                    "description": (
                        "Any date YYYY-MM-DD inside the desired ISO week (defaults to today)."
                    ),
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "log_my_hours",
        "description": (
            "Log a time entry strictly for the signed-in user on an allowed active project. "
            "Requires direct write scope and time:self:write permission. Provide either `hours` "
            "or both `started_at` and `ended_at` (`HH:MM` Norwegian time or ISO-8601)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Allowed active project id."},
                "worked_on": {"type": "string", "description": "Work date YYYY-MM-DD."},
                "hours": {"type": "string", "description": "Decimal hours, e.g. '7.50'."},
                "started_at": {
                    "type": "string",
                    "description": "Optional start time HH:MM or ISO-8601.",
                },
                "ended_at": {
                    "type": "string",
                    "description": "Optional end time HH:MM or ISO-8601.",
                },
                "break_minutes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 480,
                    "default": 0,
                },
                "activity": {"type": "string", "description": "Activity label, e.g. 'Utvikling'."},
                "description": {"type": "string", "description": "Optional work description."},
                "entry_kind": {
                    "type": "string",
                    "enum": ["normal", "overtid_50", "overtid_100", "kveld_helg", "avspasering"],
                    "default": "normal",
                },
                "billable": {"type": "boolean", "default": True},
            },
            "required": ["project_id", "worked_on"],
            "additionalProperties": False,
        },
    },
    {
        "name": "start_my_clock",
        "description": (
            "Start the signed-in user's live stopwatch on an allowed active project. "
            "Requires direct write scope and time:self:write permission."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Allowed active project id."},
                "activity": {"type": "string", "default": ""},
                "description": {"type": "string", "default": ""},
                "entry_kind": {
                    "type": "string",
                    "enum": ["normal", "overtid_50", "overtid_100", "kveld_helg", "avspasering"],
                    "default": "normal",
                },
                "billable": {"type": "boolean", "default": True},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "stop_my_clock",
        "description": (
            "Stop the signed-in user's active stopwatch and record the elapsed time as a time "
            "entry. Requires direct write scope and time:self:write permission."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "break_minutes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 480,
                    "default": 0,
                },
                "activity": {"type": "string"},
                "description": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_my_shifts",
        "description": (
            "List the signed-in employee's own published shifts and open unassigned published "
            "shifts in a date range. Zero staffing costs and zero colleagues' shifts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_from": {"type": "string", "description": "Start date YYYY-MM-DD."},
                "date_to": {"type": "string", "description": "End date YYYY-MM-DD."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_my_vacation_balance",
        "description": (
            "Return the signed-in employee's own annual vacation balance and own absence records. "
            "Zero colleagues' data."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {"type": "integer", "description": "Calendar year (defaults to current)."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_my_payslips",
        "description": (
            "List posted payslip summaries belonging solely to the signed-in employee. "
            "Zero colleagues' salary data."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]

MCP_TOOLS: Final[list[dict[str, Any]]] = [*ACCOUNTING_MCP_TOOLS, *EMPLOYEE_MCP_TOOLS]


def _tools_for_role(role: Any) -> list[dict[str, Any]]:
    """Return only the MCP tools the caller's role is actually permitted to use."""
    tools: list[dict[str, Any]] = []
    if has_permission(role, Permission.LEDGER_READ):
        tools.extend(ACCOUNTING_MCP_TOOLS)
    employee_perm_by_tool: dict[str, Permission] = {
        "list_my_projects": Permission.TIME_SELF_READ,
        "get_my_week": Permission.TIME_SELF_READ,
        "log_my_hours": Permission.TIME_SELF_WRITE,
        "start_my_clock": Permission.TIME_SELF_WRITE,
        "stop_my_clock": Permission.TIME_SELF_WRITE,
        "get_my_shifts": Permission.EMPLOYEE_SELF_READ,
        "get_my_vacation_balance": Permission.EMPLOYEE_SELF_READ,
        "list_my_payslips": Permission.EMPLOYEE_SELF_READ,
    }
    for tool in EMPLOYEE_MCP_TOOLS:
        needed = employee_perm_by_tool.get(tool["name"])
        if needed is not None and has_permission(role, needed):
            tools.append(tool)
    return tools


def _parse_mcp_clock_or_iso(raw: Any, *, worked_on: date) -> datetime | None:
    if raw is None or raw == "":
        return None
    text = str(raw).strip()
    match = _HHMM_RE.match(text)
    if match:
        return datetime.combine(
            worked_on, time(int(match.group(1)), int(match.group(2))), tzinfo=_OSLO_TZ
        )
    dt = datetime.fromisoformat(text)
    return dt.replace(tzinfo=_OSLO_TZ) if dt.tzinfo is None else dt


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _mcp_tool_ok(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": False,
    }


def _mcp_tool_err(message: str, code: str) -> dict[str, Any]:
    payload = {"error": code, "detail": message}
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": True,
    }


def _parse_decimal_arg(raw: Any, field: str) -> Decimal:
    if isinstance(raw, bool):
        raise ValueError(f"{field} må være et desimaltall")
    try:
        return Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"{field} må være et gyldig desimaltall") from exc


async def _call_mcp_tool(
    db: AsyncSession,
    *,
    access: KeyAccess,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    # Never let a tool argument break company pinning.
    if "company_id" in arguments and str(arguments["company_id"]) != str(access.key.company_id):
        return _mcp_tool_err(
            "tilgangsnøkkelen er låst til ett selskap og kan ikke hente data for et annet selskap",
            "company_scope_violation",
        )

    try:
        company, membership = await ledger_service.get_company_for_user(
            db, company_id=access.key.company_id, user_id=access.user.id
        )
    except CompanyNotFoundError:
        return _mcp_tool_err("finner ikke selskapet for nøkkelen", "company_not_found")

    key = access.key

    if tool_name == "get_company_overview":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        year = int(arguments.get("year") or utc_now().year)
        summary = await ledger_service.summarise(db, company=company, financial_year=year)
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "name": company.name,
                "orgnr": company.orgnr,
                "organisation_form": company.organisation_form,
                "vat_registered": bool(company.vat_registered),
                "financial_year": summary.financial_year,
                "total_in": str(summary.total_in),
                "total_out": str(summary.total_out),
                "net": str(summary.net),
                "cash_position": str(summary.cash_position),
                "vat_position": str(summary.vat_position),
                "entry_count": summary.entry_count,
            }
        )

    if tool_name == "list_vouchers":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        limit = min(max(int(arguments.get("limit") or 25), 1), 100)
        year_arg = arguments.get("year")
        search_arg = arguments.get("search")
        views = await ledger_service.list_cash_flows(
            db,
            company=company,
            financial_year=int(year_arg) if year_arg is not None else None,
            search=str(search_arg) if search_arg else None,
            limit=limit,
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(views),
                "vouchers": [
                    {
                        "id": v.id,
                        "voucher_no": v.voucher_no,
                        "occurred_on": v.occurred_on.isoformat(),
                        "direction": v.direction.value,
                        "type_code": v.type_code,
                        "gross_amount": str(v.gross_amount),
                        "net_amount": str(v.net_amount),
                        "vat_amount": str(v.vat_amount),
                        "account_number": v.account_number,
                        "description": v.description,
                        "party_name": v.party_name,
                        "is_reversal": v.is_reversal,
                    }
                    for v in views
                ],
            }
        )

    if tool_name == "get_resultat_balanse":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        if arguments.get("from_date") and arguments.get("to_date"):
            try:
                start = date.fromisoformat(str(arguments["from_date"]))
                end = date.fromisoformat(str(arguments["to_date"]))
            except ValueError:
                return _mcp_tool_err("ugyldig datoformat (bruk YYYY-MM-DD)", "invalid_date")
        else:
            year = int(arguments.get("year") or utc_now().year)
            start = date(year, 1, 1)
            end = date(year, 12, 31)
        period = await report_service.for_period(
            db, company=company, start_date=start, end_date=end
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "start_date": period.start_date.isoformat(),
                "end_date": period.end_date.isoformat(),
                "voucher_count": period.voucher_count,
                "resultat": [
                    {
                        "key": ln.key,
                        "label": ln.label,
                        "kind": ln.kind.value,
                        "amount": str(ln.amount),
                    }
                    for ln in period.result_lines
                ],
                "balanse": [
                    {
                        "key": ln.key,
                        "label": ln.label,
                        "kind": ln.kind.value,
                        "amount": str(ln.amount),
                    }
                    for ln in period.balance_lines
                ],
            }
        )

    if tool_name == "list_invoices":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        limit = min(max(int(arguments.get("limit") or 25), 1), 100)
        status_arg = arguments.get("status")
        inv_status = InvoiceStatus(str(status_arg)) if status_arg in {"utkast", "utstedt"} else None
        docs = await faktura_service.list_documents(
            db,
            company=company,
            status=inv_status,
            search=str(arguments["search"]) if arguments.get("search") else None,
            limit=limit,
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(docs),
                "invoices": [
                    {
                        "id": doc.id,
                        "document_type": doc.document_type.value,
                        "status": doc.status.value,
                        "document_number": doc.document_number,
                        "buyer_name": doc.buyer_name,
                        "issue_date": doc.issue_date.isoformat() if doc.issue_date else None,
                        "due_date": doc.due_date.isoformat() if doc.due_date else None,
                        "currency_code": doc.currency_code,
                        "payable": str(invoice_totals(doc).payable),
                    }
                    for doc in docs
                ],
            }
        )

    if tool_name == "list_deadlines":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        today = utc_now().date()
        frister = await frister_service.for_company(db, company, today)
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "today": today.isoformat(),
                "deadlines": [
                    {
                        "kind": f.kind.value,
                        "label": f.label,
                        "deadline": f.deadline.isoformat(),
                        "year": f.year,
                        "recipient": f.recipient.value,
                        "done": f.done,
                        "overdue": f.is_overdue(today),
                    }
                    for f in frister.frister
                ],
            }
        )

    if tool_name == "search_kontohjelp":
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _mcp_tool_err("manglende lesetilgang til selskapet", "permission_denied")
        query_text = str(arguments.get("query") or "").strip()
        if not query_text:
            return _mcp_tool_err("query mangler", "invalid_params")
        limit = min(max(int(arguments.get("limit") or 5), 1), 20)
        accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
        res = kontohjelp_service.search_kontohjelp(
            query_text,
            company_accounts=accounts,
            company_id=company.id,
            organisation_form=company.organisation_form,
            vat_registered=bool(company.vat_registered),
            landbruk=bool(company.landbruk),
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "query": query_text,
                "scenarios": [
                    {
                        "id": s.id,
                        "title": s.title,
                        "recommended_account": s.recommended_account,
                        "recommended_account_name": s.recommended_account_name,
                        "vat_rule": s.vat_rule,
                        "summary": s.summary,
                    }
                    for s in res.scenarios[:limit]
                ],
                "accounts": [
                    {
                        "number": a.number,
                        "description": a.description,
                        "account_type": a.account_type.value,
                    }
                    for a in res.accounts[:limit]
                ],
            }
        )

    if tool_name == "create_invoice_draft":
        if not has_permission(membership.role, Permission.LEDGER_WRITE):
            return _mcp_tool_err("rollen din mangler ledger:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            if AgentKeyScope.WRITE in key.approval_scope_set:
                return _mcp_tool_err(
                    "denne nøkkelen krever menneskelig godkjenning for «write». "
                    f"Kall POST /api/v1/companies/{company.id}/faktura direkte slik at "
                    "forespørselen havner i godkjenningskøen på /godkjenning/.",
                    "approval_required",
                )
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å opprette fakturautkast",
                "missing_scope",
            )
        raw_lines = arguments.get("lines")
        if not isinstance(raw_lines, list) or not raw_lines:
            return _mcp_tool_err("lines må inneholde minst en fakturalinje", "invalid_params")
        line_inputs: list[faktura_service.LineInput] = []
        try:
            for item in raw_lines:
                if not isinstance(item, dict):
                    raise ValueError("hver linje må være et objekt")
                desc = str(item.get("description") or "").strip()
                if not desc:
                    raise ValueError("beskrivelse mangler på fakturalinje")
                qty = _parse_decimal_arg(item.get("quantity"), "quantity")
                price = _parse_decimal_arg(item.get("unit_price"), "unit_price")
                tax_code = str(item.get("tax_code") or ("3" if company.vat_registered else "0"))
                line_inputs.append(
                    faktura_service.LineInput(
                        description=desc,
                        quantity=qty,
                        unit_price=price,
                        tax_code=tax_code,
                    )
                )
        except ValueError as exc:
            return _mcp_tool_err(str(exc), "invalid_params")

        due_date: date | None = None
        if arguments.get("due_date"):
            try:
                due_date = date.fromisoformat(str(arguments["due_date"]))
            except ValueError:
                return _mcp_tool_err("ugyldig due_date (bruk YYYY-MM-DD)", "invalid_date")

        party_pk = int(arguments["party_id"]) if arguments.get("party_id") is not None else None
        buyer_name = str(arguments["buyer_name"]).strip() if arguments.get("buyer_name") else None
        note = str(arguments["note"]).strip() if arguments.get("note") else None
        doc = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=party_pk,
            buyer_name=buyer_name,
            due_date=due_date,
            note=note,
            lines=line_inputs,
        )
        doc_totals = invoice_totals(doc)
        return _mcp_tool_ok(
            {
                "id": doc.id,
                "company_id": company.id,
                "status": doc.status.value,
                "buyer_name": doc.buyer_name,
                "currency_code": doc.currency_code,
                "net_total": str(doc_totals.tax_exclusive),
                "vat_total": str(doc_totals.tax_total),
                "payable": str(doc_totals.payable),
                "line_count": len(doc.lines),
            }
        )

    # --- Self-scoped employee & timelister tools (zero books/colleagues) -------------

    if tool_name == "list_my_projects":
        if not has_permission(membership.role, Permission.TIME_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egne prosjekter", "permission_denied")
        projects = await timer_self_service.list_allowed_projects(
            db, company=company, user=access.user, role=membership.role
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(projects),
                "projects": [
                    {
                        "id": p.id,
                        "code": p.code,
                        "name": p.name,
                        "active": p.active,
                        "activities": [
                            {"id": a.id, "name": a.name, "default_billable": a.default_billable}
                            for a in p.activities
                        ],
                    }
                    for p in projects
                ],
            }
        )

    if tool_name == "get_my_week":
        if not has_permission(membership.role, Permission.TIME_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egen timeliste", "permission_denied")
        target_day = utc_now().astimezone(_OSLO_TZ).date()
        if arguments.get("week_date"):
            try:
                target_day = date.fromisoformat(str(arguments["week_date"]))
            except ValueError:
                return _mcp_tool_err("ugyldig week_date (bruk YYYY-MM-DD)", "invalid_date")
        week = await timer_self_service.get_self_weekly_timesheet(
            db, company=company, user=access.user, week_date=target_day
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "iso_year": week.iso_year,
                "iso_week": week.iso_week,
                "week_start": week.week_start.isoformat(),
                "week_end": week.week_end.isoformat(),
                "normal_hours_per_week": str(week.normal_hours_per_week),
                "total_worked_hours": str(week.total_worked_hours),
                "normal_hours": str(week.normal_hours),
                "overtime_50_hours": str(week.overtime_50_hours),
                "overtime_100_hours": str(week.overtime_100_hours),
                "evening_weekend_hours": str(week.evening_weekend_hours),
                "avspasering_hours": str(week.avspasering_hours),
                "flexitime_balance_hours": str(week.flexitime_balance_hours),
                "period_status": week.period.period.status if week.period else None,
                "warnings": list(week.warnings),
                "days": [
                    {
                        "worked_on": d.worked_on.isoformat(),
                        "is_public_holiday": d.is_public_holiday,
                        "holiday_name": d.holiday_name,
                        "expected_hours": str(d.expected_hours),
                        "total_worked_hours": str(d.total_worked_hours),
                        "entries": [
                            {
                                "id": e.id,
                                "project_id": e.project_id,
                                "project_code": e.project.code if e.project else "",
                                "project_name": e.project.name if e.project else "",
                                "hours": str(e.hours),
                                "activity": e.activity,
                                "description": e.description,
                                "entry_kind": e.entry_kind,
                                "billable": e.billable,
                                "locked": e.invoiced_document_id is not None,
                            }
                            for e in d.entries
                        ],
                    }
                    for d in week.days
                ],
            }
        )

    if tool_name == "log_my_hours":
        if not has_permission(membership.role, Permission.TIME_SELF_WRITE):
            return _mcp_tool_err("rollen din mangler time:self:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            if AgentKeyScope.WRITE in key.approval_scope_set:
                return _mcp_tool_err(
                    "denne nøkkelen krever menneskelig godkjenning for «write». "
                    f"Kall POST /api/v1/companies/{company.id}/timelister/meg/registreringer "
                    "direkte slik at forespørselen havner i godkjenningskøen.",
                    "approval_required",
                )
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å registrere timer", "missing_scope"
            )
        try:
            project_id = int(arguments["project_id"])
            worked_on = date.fromisoformat(str(arguments["worked_on"]))
            hours_arg = (
                _parse_decimal_arg(arguments["hours"], "hours")
                if arguments.get("hours") is not None and arguments.get("hours") != ""
                else None
            )
            started_dt = _parse_mcp_clock_or_iso(arguments.get("started_at"), worked_on=worked_on)
            ended_dt = _parse_mcp_clock_or_iso(arguments.get("ended_at"), worked_on=worked_on)
            break_minutes = int(arguments.get("break_minutes") or 0)
            entry_kind = str(arguments.get("entry_kind") or TimeEntryKind.NORMAL.value)
            activity = str(arguments.get("activity") or "").strip()
            description = str(arguments.get("description") or "").strip()
            billable = bool(arguments.get("billable", True))
        except (KeyError, ValueError, TypeError) as exc:
            return _mcp_tool_err(f"ugyldige parametre: {exc}", "invalid_params")

        try:
            entry = await timer_self_service.create_self_time_entry(
                db,
                company=company,
                user=access.user,
                role=membership.role,
                project_id=project_id,
                worked_on=worked_on,
                hours=hours_arg,
                activity=activity,
                description=description,
                billable=billable,
                started_at=started_dt,
                ended_at=ended_dt,
                break_minutes=break_minutes,
                entry_kind=entry_kind,
            )
        except TimerError as exc:
            return _mcp_tool_err(str(exc), "timer_error")
        return _mcp_tool_ok(
            {
                "id": entry.id,
                "company_id": company.id,
                "project_id": entry.project_id,
                "project_code": entry.project.code if entry.project else "",
                "project_name": entry.project.name if entry.project else "",
                "worked_on": entry.worked_on.isoformat(),
                "hours": str(entry.hours),
                "activity": entry.activity,
                "description": entry.description,
                "entry_kind": entry.entry_kind,
                "billable": entry.billable,
            }
        )

    if tool_name == "start_my_clock":
        if not has_permission(membership.role, Permission.TIME_SELF_WRITE):
            return _mcp_tool_err("rollen din mangler time:self:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å starte stempling", "missing_scope"
            )
        try:
            project_id = int(arguments["project_id"])
            activity = str(arguments.get("activity") or "").strip()
            description = str(arguments.get("description") or "").strip()
            entry_kind = str(arguments.get("entry_kind") or TimeEntryKind.NORMAL.value)
            billable = bool(arguments.get("billable", True))
        except (KeyError, ValueError, TypeError) as exc:
            return _mcp_tool_err(f"ugyldige parametre: {exc}", "invalid_params")
        try:
            await timer_self_service.assert_project_allowed(
                db, company=company, user=access.user, role=membership.role, project_id=project_id
            )
            own_emp = await timer_self_service.resolve_own_employee(
                db, company_id=company.id, user_id=access.user.id
            )
            clock = await timelister_service.start_clock(
                db,
                company=company,
                user=access.user,
                project_id=project_id,
                employee_id=own_emp.id if own_emp is not None else None,
                activity=activity,
                description=description,
                billable=billable,
                entry_kind=entry_kind,
            )
        except TimerError as exc:
            return _mcp_tool_err(str(exc), "timer_error")
        return _mcp_tool_ok(
            {
                "id": clock.id,
                "company_id": company.id,
                "project_id": clock.project_id,
                "project_code": clock.project.code if clock.project else "",
                "project_name": clock.project.name if clock.project else "",
                "started_at": as_utc(clock.started_at).isoformat(),
                "activity": clock.activity,
                "entry_kind": clock.entry_kind,
            }
        )

    if tool_name == "stop_my_clock":
        if not has_permission(membership.role, Permission.TIME_SELF_WRITE):
            return _mcp_tool_err("rollen din mangler time:self:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å stoppe stempling", "missing_scope"
            )
        try:
            break_minutes = int(arguments.get("break_minutes") or 0)
            stop_activity = (
                str(arguments["activity"]).strip()
                if arguments.get("activity") is not None
                else None
            )
            stop_description = (
                str(arguments["description"]).strip()
                if arguments.get("description") is not None
                else None
            )
            own_emp = await timer_self_service.resolve_own_employee(
                db, company_id=company.id, user_id=access.user.id
            )
            entry = await timelister_service.stop_clock(
                db,
                company=company,
                user=access.user,
                employee_id=own_emp.id if own_emp is not None else None,
                break_minutes=break_minutes,
                activity=stop_activity,
                description=stop_description,
                own_only=True,
            )
        except (ValueError, TypeError, TimerError) as exc:
            return _mcp_tool_err(str(exc), "timer_error")
        return _mcp_tool_ok(
            {
                "id": entry.id,
                "company_id": company.id,
                "project_id": entry.project_id,
                "project_code": entry.project.code if entry.project else "",
                "project_name": entry.project.name if entry.project else "",
                "worked_on": entry.worked_on.isoformat(),
                "hours": str(entry.hours),
                "activity": entry.activity,
                "entry_kind": entry.entry_kind,
            }
        )

    if tool_name == "get_my_shifts":
        if not has_permission(membership.role, Permission.EMPLOYEE_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egne vakter", "permission_denied")
        today = utc_now().astimezone(_OSLO_TZ).date()
        try:
            d_from = (
                date.fromisoformat(str(arguments["date_from"]))
                if arguments.get("date_from")
                else today
            )
            d_to = (
                date.fromisoformat(str(arguments["date_to"]))
                if arguments.get("date_to")
                else d_from + timedelta(days=28)
            )
        except ValueError:
            return _mcp_tool_err("ugyldig datoformat (bruk YYYY-MM-DD)", "invalid_date")
        if d_to < d_from:
            return _mcp_tool_err("date_to må være lik eller etter date_from", "invalid_date")
        if (d_to - d_from).days > 366:
            d_to = d_from + timedelta(days=366)
        own_emp = await timer_self_service.resolve_own_employee(
            db, company_id=company.id, user_id=access.user.id
        )
        if own_emp is None:
            return _mcp_tool_ok(
                {
                    "company_id": company.id,
                    "has_employee_profile": False,
                    "my_shifts": [],
                    "open_shifts": [],
                }
            )
        my_shifts = list(
            await db.scalars(
                select(WorkShift)
                .where(
                    WorkShift.company_id == company.id,
                    WorkShift.employee_id == own_emp.id,
                    WorkShift.shift_date >= d_from,
                    WorkShift.shift_date <= d_to,
                    WorkShift.status.in_(
                        (WorkShiftStatus.PUBLISERT.value, WorkShiftStatus.BYTTE_ONSKET.value)
                    ),
                )
                .order_by(WorkShift.shift_date.asc(), WorkShift.start_time.asc())
                .limit(200)
            )
        )
        open_shifts = list(
            await db.scalars(
                select(WorkShift)
                .where(
                    WorkShift.company_id == company.id,
                    WorkShift.employee_id.is_(None),
                    WorkShift.shift_date >= d_from,
                    WorkShift.shift_date <= d_to,
                    WorkShift.status == WorkShiftStatus.PUBLISERT.value,
                )
                .order_by(WorkShift.shift_date.asc(), WorkShift.start_time.asc())
                .limit(200)
            )
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "has_employee_profile": True,
                "date_from": d_from.isoformat(),
                "date_to": d_to.isoformat(),
                "my_shifts": [
                    {
                        "id": s.id,
                        "shift_date": s.shift_date.isoformat(),
                        "start_time": s.start_time,
                        "end_time": s.end_time,
                        "break_minutes": s.break_minutes,
                        "planned_hours": str(s.planned_hours),
                        "role_label": s.role_label,
                        "status": s.status,
                    }
                    for s in my_shifts
                ],
                "open_shifts": [
                    {
                        "id": s.id,
                        "shift_date": s.shift_date.isoformat(),
                        "start_time": s.start_time,
                        "end_time": s.end_time,
                        "break_minutes": s.break_minutes,
                        "planned_hours": str(s.planned_hours),
                        "role_label": s.role_label,
                        "status": s.status,
                    }
                    for s in open_shifts
                ],
            }
        )

    if tool_name == "get_my_vacation_balance":
        if not has_permission(membership.role, Permission.EMPLOYEE_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egen feriesaldo", "permission_denied")
        year = int(arguments.get("year") or utc_now().astimezone(_OSLO_TZ).year)
        own_emp = await timer_self_service.resolve_own_employee(
            db, company_id=company.id, user_id=access.user.id
        )
        if own_emp is None:
            return _mcp_tool_ok(
                {
                    "company_id": company.id,
                    "year": year,
                    "has_employee_profile": False,
                    "balance": None,
                    "absences": [],
                }
            )
        balances = await fravaer_service.get_vacation_balances(db, company, year)
        own_bal = next((b for b in balances if b.employee_id == own_emp.id), None)
        absences = list(
            await db.scalars(
                select(AbsenceRecord)
                .where(
                    AbsenceRecord.company_id == company.id,
                    AbsenceRecord.employee_id == own_emp.id,
                )
                .order_by(AbsenceRecord.start_date.desc(), AbsenceRecord.id.desc())
                .limit(20)
            )
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "year": year,
                "has_employee_profile": True,
                "balance": (
                    {
                        "entitled_days": own_bal.entitled_days,
                        "transferred_days": own_bal.transferred_days,
                        "total_available_days": str(own_bal.total_available_days),
                        "used_days": str(own_bal.used_days),
                        "planned_days": str(own_bal.planned_days),
                        "remaining_days": str(own_bal.remaining_days),
                    }
                    if own_bal is not None
                    else None
                ),
                "absences": [
                    {
                        "id": a.id,
                        "kind": a.kind,
                        "status": a.status,
                        "start_date": a.start_date.isoformat(),
                        "end_date": a.end_date.isoformat(),
                        "workdays": str(a.workdays),
                    }
                    for a in absences
                ],
            }
        )

    if tool_name == "list_my_payslips":
        if not has_permission(membership.role, Permission.EMPLOYEE_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egne lønnsslipper", "permission_denied")
        own_emp = await timer_self_service.resolve_own_employee(
            db, company_id=company.id, user_id=access.user.id
        )
        if own_emp is None:
            return _mcp_tool_ok(
                {
                    "company_id": company.id,
                    "has_employee_profile": False,
                    "payslips": [],
                }
            )
        rows = (
            await db.execute(
                select(PayrollRun, PayrollRunLine)
                .join(PayrollRunLine, PayrollRunLine.payroll_run_id == PayrollRun.id)
                .where(
                    PayrollRun.company_id == company.id,
                    PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                    PayrollRunLine.company_id == company.id,
                    PayrollRunLine.employee_id == own_emp.id,
                )
                .order_by(PayrollRun.year.desc(), PayrollRun.month.desc(), PayrollRun.id.desc())
                .limit(24)
            )
        ).all()
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "has_employee_profile": True,
                "payslips": [
                    {
                        "run_id": run.id,
                        "period": run.period,
                        "payday": run.payday.isoformat(),
                        "gross_salary": str(ln.gross_salary),
                        "forskuddstrekk": str(ln.forskuddstrekk),
                        "net_pay": str(ln.net_pay),
                    }
                    for run, ln in rows
                ],
            }
        )

    return _mcp_tool_err(f"ukjent MCP-verktøy: {tool_name}", "unknown_tool")


async def handle_mcp_jsonrpc(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    access: KeyAccess,
    rate_limit: agent_keys.RateLimitState | None = None,
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 Remote MCP request authenticated by ``access``."""
    if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        return _jsonrpc_error(payload.get("id"), -32600, "Invalid JSON-RPC 2.0 request")

    req_id = payload.get("id")
    method = payload["method"]
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, -32602, "params must be an object")

    rate = rate_limit if rate_limit is not None else agent_keys.check_rate_limit(access.key.id)
    if not rate.allowed:
        return _jsonrpc_error(
            req_id,
            -32029,
            "For mange forespørsler det siste minuttet. Vent litt og prøv igjen.",
        )

    if method.startswith("notifications/") or "id" not in payload:
        return None

    if method == "ping":
        return _jsonrpc_ok(req_id, {})

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        negotiated_version = (
            requested_version
            if isinstance(requested_version, str)
            and requested_version in SUPPORTED_MCP_PROTOCOL_VERSIONS
            else MCP_PROTOCOL_VERSION
        )
        has_books = False
        try:
            _, membership = await ledger_service.get_company_for_user(
                db, company_id=access.key.company_id, user_id=access.user.id
            )
            has_books = has_permission(membership.role, Permission.LEDGER_READ)
        except CompanyNotFoundError:
            has_books = False
        instructions = (
            (
                f"Tilkoblet Myntos-selskap #{access.key.company_id} ({access.company_name}). "
                "Alle verktøy er strengt låst til dette selskapet. Bokførte bilag er "
                "uforanderlige etter bokføringsloven og kan bare rettes med reversering."
            )
            if has_books
            else (
                f"Tilkoblet Myntos Timelister & Ansattportal for {access.company_name} "
                f"(selskap #{access.key.company_id}). Kun tilgang til egne timer, tildelte "
                "prosjekter og egne ansattdata, uten innsyn i regnskap eller kolleger."
            )
        )
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": negotiated_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "myntos-mcp", "version": "1.0.0"},
                "instructions": instructions,
            },
        )

    if method == "tools/list":
        try:
            _, membership = await ledger_service.get_company_for_user(
                db, company_id=access.key.company_id, user_id=access.user.id
            )
        except CompanyNotFoundError:
            return _jsonrpc_ok(req_id, {"tools": []})
        return _jsonrpc_ok(req_id, {"tools": _tools_for_role(membership.role)})

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return _jsonrpc_error(
                req_id, -32602, "tools/call requires string name and object arguments"
            )
        try:
            result = await _call_mcp_tool(
                db, access=access, tool_name=tool_name, arguments=arguments
            )
        except (
            ValueError,
            TypeError,
            InvalidOperation,
            LedgerError,
            FakturaError,
            IdentityError,
            TimerError,
            OAuthMcpError,
        ) as exc:
            from myntos.api.errors import status_for

            # Roll back any partial flushes made before the domain error so the
            # JSON-RPC 200 error response never commits half-written state.
            await db.rollback()
            _mcp_logger = logging.getLogger(__name__)
            if (
                isinstance(exc, (LedgerError, FakturaError, IdentityError, TimerError))
                and status_for(exc) >= 500
            ):
                _mcp_logger.error(
                    "MCP tool %s failed with 5xx domain error (%s)",
                    tool_name,
                    type(exc).__name__,
                    exc_info=exc,
                )
            elif isinstance(exc, TypeError):
                _mcp_logger.error(
                    "MCP tool %s raised unexpected TypeError",
                    tool_name,
                    exc_info=exc,
                )
            else:
                _mcp_logger.warning(
                    "MCP tool %s refused request (%s)",
                    tool_name,
                    type(exc).__name__,
                )
            result = _mcp_tool_err(str(exc), "invalid_arguments")
        return _jsonrpc_ok(req_id, result)

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


# --- Developer Sandbox Companies ----------------------------------------------


@dataclass(frozen=True)
class SandboxSummary:
    """View model for one developer sandbox company."""

    company_id: int
    name: str
    orgnr: str | None
    template: str
    agent_access_enabled: bool
    created_at: datetime
    last_reset_at: datetime | None


def _next_synthetic_orgnr(taken: set[str]) -> str:
    """Return a unique, Mod-11-valid synthetic Norwegian orgnr in the 999xxxxxx test range."""
    for candidate in range(999000010, 999999999):
        raw = str(candidate)
        if raw in taken:
            continue
        try:
            return validate_orgnr(raw)
        except InvalidOrgnrError:
            continue
    raise RuntimeError("fant ikke ledig syntetisk sandkasse-orgnr")


async def _find_user_organization(db: AsyncSession, user: User) -> Organization:
    """Return an organization where ``user`` may create companies (owner/admin)."""
    rows = (
        await db.execute(
            select(Organization, OrganizationMembership)
            .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
            .where(OrganizationMembership.user_id == user.id)
            .order_by(Organization.id)
        )
    ).all()
    for org, membership in rows:
        if isinstance(org, Organization) and has_permission(
            membership.role, Permission.ORGANIZATION_MANAGE
        ):
            return org
    raise PermissionDeniedError("kontoen din mangler tillatelse til å opprette sandkasseselskap")


async def _seed_sandbox_data(db: AsyncSession, *, company: Company, user: User) -> None:
    """Populate deterministic synthetic Norwegian AS demo data in ``company``."""
    company.agent_access_enabled = True
    year = utc_now().year
    today = utc_now().date()

    # Ensure primary synthetic bank account exists.
    existing_bank = await db.scalar(
        select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
    )
    if existing_bank is None:
        db.add(
            CompanyBankAccount(
                company_id=company.id,
                account=SANDBOX_BANK_ACCOUNT,
                is_primary=True,
            )
        )
        await db.flush()

    # 3 synthetic parties (2 customers, 1 supplier)
    c1 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Nordlys Konsult AS",
        orgnr="999000029",
        address_line="Storgata 12",
        postal_code="0155",
        city="Oslo",
    )
    c2 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Fjord Design AS",
        orgnr="999000037",
        address_line="Bryggen 8",
        postal_code="5003",
        city="Bergen",
    )
    s1 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name="Sky Infrastruktur AS",
        orgnr="999000045",
        address_line="Teknologiveien 4",
        postal_code="7030",
        city="Trondheim",
    )

    # 2 synthetic products
    await produkter_service.create_product(
        db,
        company=company,
        name="Rådgivningstime",
        description="Utvikling og regnskapsrådgivning (sandkasseprodukt)",
        unit="time",
        unit_price=Decimal("1250.00"),
        tax_code="3",
    )
    await produkter_service.create_product(
        db,
        company=company,
        name="Månedlig driftsavtale",
        description="Fast månedlig sky- og driftsavtale (sandkasseprodukt)",
        unit="mnd",
        unit_price=Decimal("8900.00"),
        tax_code="3",
    )

    # 5 sample cash-flow vouchers (dated safely in the current financial year)
    d1 = min(date(year, 1, 15), today)
    d2 = min(date(year, 2, 10), today)
    d3 = min(date(year, 2, 24), today)
    d4 = min(date(year, 3, 5), today)
    d5 = min(date(year, 3, 18), today)

    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="egenkapitalinnskudd",
        occurred_on=d1,
        gross_amount=Decimal("100000.00"),
        description="Innskudd aksjekapital (sandkasse)",
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="salg_hoy_sats",
        occurred_on=d2,
        gross_amount=Decimal("31250.00"),
        description="Rådgivningshonorar - Nordlys Konsult AS",
        party_pk=c1.id,
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="salg_hoy_sats",
        occurred_on=d3,
        gross_amount=Decimal("18750.00"),
        description="Designleveranse - Fjord Design AS",
        party_pk=c2.id,
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="datakostnad",
        occurred_on=d4,
        gross_amount=Decimal("4500.00"),
        description="Skytjenester og serverdrift - Sky Infrastruktur AS",
        party_pk=s1.id,
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="kontorrekvisita",
        occurred_on=d5,
        gross_amount=Decimal("1850.00"),
        description="Kontorutstyr og testverktøy",
        created_by_user_id=user.id,
    )

    # 2 sample sales invoice drafts
    await faktura_service.create_draft(
        db,
        company=company,
        party_pk=c1.id,
        due_date=today + timedelta(days=14),
        note="Sandkassefaktura - kan trygt testes med API/MCP",
        lines=[
            faktura_service.LineInput(
                description="Rådgivningstime - mars",
                quantity=Decimal("10"),
                unit_price=Decimal("1250.00"),
                tax_code="3",
            )
        ],
        today=today,
    )
    await faktura_service.create_draft(
        db,
        company=company,
        party_pk=c2.id,
        due_date=today + timedelta(days=14),
        note="Sandkassefaktura - månedlig driftsavtale",
        lines=[
            faktura_service.LineInput(
                description="Månedlig driftsavtale",
                quantity=Decimal("1"),
                unit_price=Decimal("8900.00"),
                tax_code="3",
            )
        ],
        today=today,
    )
    await db.flush()


async def list_sandbox_companies(db: AsyncSession, user: User) -> list[SandboxSummary]:
    """List all sandbox companies the signed-in user belongs to."""
    rows = (
        await db.execute(
            select(SandboxCompany, Company)
            .join(Company, Company.id == SandboxCompany.company_id)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                CompanyMembership.user_id == user.id,
                Company.closed_at.is_(None),
            )
            .order_by(SandboxCompany.created_at.desc(), SandboxCompany.id.desc())
        )
    ).all()
    return [
        SandboxSummary(
            company_id=company.id,
            name=company.name,
            orgnr=company.orgnr,
            template=sb.template,
            agent_access_enabled=bool(company.agent_access_enabled),
            created_at=as_utc(sb.created_at),
            last_reset_at=as_utc(sb.last_reset_at) if sb.last_reset_at is not None else None,
        )
        for sb, company in rows
    ]


async def create_sandbox_company(
    db: AsyncSession,
    user: User,
    *,
    name: str | None = None,
    template: str = "as_demo",
) -> SandboxSummary:
    """Create a real, isolated synthetic sandbox company pre-seeded with demo accounting data."""
    cleaned_template = template.strip().lower() or "as_demo"
    if cleaned_template != "as_demo":
        raise InvalidSandboxRequestError("støttet sandkassemal er «as_demo»")

    existing = await list_sandbox_companies(db, user)
    if len(existing) >= MAX_SANDBOX_COMPANIES_PER_USER:
        raise SandboxLimitError(
            f"du kan ha maks {MAX_SANDBOX_COMPANIES_PER_USER} aktive sandkasseselskaper samtidig. "
            "Nullstill eller slett et eksisterende sandkasseselskap først."
        )

    org = await _find_user_organization(db, user)
    taken_orgnrs: set[str] = {
        value
        for value in (
            await db.scalars(
                select(Company.orgnr).where(
                    Company.organization_id == org.id,
                    Company.orgnr.is_not(None),
                )
            )
        ).all()
        if value is not None
    }
    # Reserve party demo orgnrs too so company orgnr never matches a demo counterparty.
    taken_orgnrs.update({"999000029", "999000037", "999000045"})
    orgnr = _next_synthetic_orgnr(taken_orgnrs)

    resolved_name = (name or "").strip() or f"Sandkasse Demo AS #{len(existing) + 1}"
    company = await ledger_service.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=orgnr,
        name=resolved_name[:200],
        first_financial_year=utc_now().year,
        address_line="Sandkasseveien 1",
        postal_code="0150",
        city="Oslo",
        vat_registered=True,
        in_foretaksregisteret=True,
        organisation_form="AS",
        bank_account=SANDBOX_BANK_ACCOUNT,
    )
    now = utc_now()
    sb = SandboxCompany(
        company_id=company.id,
        created_by_user_id=user.id,
        template=cleaned_template,
        created_at=now,
    )
    db.add(sb)
    await db.flush()

    await _seed_sandbox_data(db, company=company, user=user)
    return SandboxSummary(
        company_id=company.id,
        name=company.name,
        orgnr=company.orgnr,
        template=sb.template,
        agent_access_enabled=bool(company.agent_access_enabled),
        created_at=as_utc(sb.created_at),
        last_reset_at=None,
    )


async def _load_owned_sandbox(
    db: AsyncSession, user: User, company_id: int
) -> tuple[SandboxCompany, Company, CompanyMembership]:
    row = (
        await db.execute(
            select(SandboxCompany, Company, CompanyMembership)
            .join(Company, Company.id == SandboxCompany.company_id)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                SandboxCompany.company_id == company_id,
                CompanyMembership.user_id == user.id,
                Company.closed_at.is_(None),
            )
        )
    ).first()
    if row is None:
        raise SandboxNotFoundError("fant ikke sandkasseselskapet")
    sb, company, membership = row
    from myntos.auth import passkeys as passkey_auth

    await passkey_auth.assert_company_2fa_satisfied(db, company, user)
    require_permission(membership.role, Permission.ORGANIZATION_MANAGE)
    return sb, company, membership


async def _clear_sandbox_transactional_data(db: AsyncSession, company_id: int) -> None:
    """Remove seeded & user-created transactional rows in a sandbox before re-seeding."""
    doc_ids = list(
        await db.scalars(select(SalesDocument.id).where(SalesDocument.company_id == company_id))
    )
    if doc_ids:
        await db.execute(
            delete(SalesDocumentLine).where(SalesDocumentLine.document_pk.in_(doc_ids))
        )
        await db.execute(delete(SalesDocument).where(SalesDocument.id.in_(doc_ids)))
    await db.execute(delete(DocumentYearSeries).where(DocumentYearSeries.company_id == company_id))
    await db.execute(delete(DocumentSeries).where(DocumentSeries.company_id == company_id))
    await db.execute(delete(Product).where(Product.company_id == company_id))

    journal_ids = list(await db.scalars(select(Journal.id).where(Journal.company_id == company_id)))
    if journal_ids:
        tx_ids = list(
            await db.scalars(select(Transaction.id).where(Transaction.journal_id.in_(journal_ids)))
        )
        if tx_ids:
            line_ids = list(
                await db.scalars(
                    select(TransactionLine.id).where(TransactionLine.transaction_pk.in_(tx_ids))
                )
            )
            if line_ids:
                await db.execute(
                    delete(TransactionLineAnalysis).where(
                        TransactionLineAnalysis.line_id.in_(line_ids)
                    )
                )
            await db.execute(
                delete(TransactionLine).where(TransactionLine.transaction_pk.in_(tx_ids))
            )
            await db.execute(delete(Transaction).where(Transaction.id.in_(tx_ids)))
    await db.execute(delete(Party).where(Party.company_id == company_id))
    await db.flush()


async def reset_sandbox_company(db: AsyncSession, user: User, *, company_id: int) -> SandboxSummary:
    """Wipe transactional data in a sandbox company and re-seed fresh deterministic demo data."""
    sb, company, _ = await _load_owned_sandbox(db, user, company_id)
    await _clear_sandbox_transactional_data(db, company.id)
    await _seed_sandbox_data(db, company=company, user=user)
    sb.last_reset_at = utc_now()
    await db.flush()
    return SandboxSummary(
        company_id=company.id,
        name=company.name,
        orgnr=company.orgnr,
        template=sb.template,
        agent_access_enabled=bool(company.agent_access_enabled),
        created_at=as_utc(sb.created_at),
        last_reset_at=as_utc(sb.last_reset_at),
    )


async def delete_sandbox_company(db: AsyncSession, user: User, *, company_id: int) -> None:
    """Permanently delete a synthetic sandbox company and all of its demo data."""
    sb, company, membership = await _load_owned_sandbox(db, user, company_id)
    require_permission(membership.role, Permission.ORGANIZATION_DELETE)

    await agent_keys.stop_keys(db, reason=AgentKeyStop.COMPANY_CLOSED, company_id=company.id)
    await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.company_id == company.id))
    await db.execute(delete(SandboxCompany).where(SandboxCompany.id == sb.id))
    await db.flush()
    # Reuse closure's authoritative RESTRICT-ordered company purge so sandbox
    # deletion succeeds even after payroll, HR, supplier, webhook, or approval rows exist.
    from myntos.domain.identity import closure as closure_service

    await closure_service._delete_books(db, company.id)
    await db.flush()
