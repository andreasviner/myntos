"""OAuth 2.1 + PKCE (S256) client registration, authorization, and token exchange."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from urllib.parse import urlparse

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth import agent_keys, idempotency
from myntos.auth.agent_keys import TokenPair
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient
from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import BankidAccountError
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentKeyStop,
    AgentToken,
    User,
    UserSession,
)
from myntos.domain.identity.service import is_bankid_account
from myntos.domain.ledger import service as ledger_service

from .errors import (
    InvalidAuthCodeError,
    InvalidOAuthRequestError,
    InvalidPkceVerifierError,
    OAuthClientNotFoundError,
)

OAUTH_CLIENT_PREFIX: Final[str] = "myntos_oc_"
OAUTH_CODE_LIFETIME: Final[timedelta] = timedelta(minutes=5)
MAX_OAUTH_CLIENTS_PER_USER: Final[int] = 25
_SUPPORTED_OAUTH_GRANT_TYPES: Final[frozenset[str]] = frozenset(
    {"authorization_code", "refresh_token"}
)
_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")
_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9\-_]{43,128}$")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def validate_redirect_uri(uri: str) -> str:
    """Validate an OAuth 2.1 redirect URI (HTTPS or RFC 8252 loopback HTTP, no fragments)."""
    cleaned = uri.strip()
    if not cleaned or len(cleaned) > 512:
        raise InvalidOAuthRequestError("redirect_uri må være mellom 1 og 512 tegn")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned) or "\\" in cleaned:
        raise InvalidOAuthRequestError("redirect_uri inneholder ugyldige tegn")
    parsed = urlparse(cleaned)
    try:
        _ = parsed.port
    except ValueError as err:
        raise InvalidOAuthRequestError("redirect_uri har ugyldig portnummer") from err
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
    return hmac.compare_digest(expected.encode("utf-8"), code_challenge.encode("utf-8"))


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
                "bare offentlige OAuth 2.1 + PKCE-klienter støttes "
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
            .values(
                revoked_at=now,
                revoked_reason=AgentKeyStop.PERSON,
                psd2_read_allowed=False,
                mottak_mail_read_allowed=False,
            )
            .execution_options(synchronize_session="fetch")
        )
        await db.execute(delete(AgentToken).where(AgentToken.key_id.in_(child_key_ids)))
        await idempotency.purge_for_keys(db, key_ids=child_key_ids)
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
    if key is None:
        return
    clean_client_id = client_id.strip() if client_id is not None else ""
    if key.oauth_client_id is None:
        if clean_client_id:
            raise InvalidOAuthRequestError("client_id stemmer ikke med utstedt refresh_token")
        return
    if clean_client_id and clean_client_id != key.oauth_client_id:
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
    session: UserSession | None = None,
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

    await passkey_auth.assert_company_2fa_satisfied(db, company, user, session=session)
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
    from myntos.auth import passkeys as passkey_auth

    # Re-verify mandatory company 2FA at exchange time in case policy changed
    # or the user removed 2FA between consent and code exchange.
    await passkey_auth.assert_company_2fa_satisfied(db, company, user)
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
