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
from myntos.domain.identity.errors import BankidAccountError, PermissionDeniedError
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentKeyStop,
    AgentToken,
    AgentTokenKind,
    User,
    UserSession,
)
from myntos.domain.identity.service import is_bankid_account
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company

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
    # Strip only plain ASCII spaces so trailing CR/LF/TAB/NEL/Unicode line breaks
    # are rejected rather than silently discarded.
    cleaned = uri.strip(" ")
    if not cleaned or len(cleaned) > 512:
        raise InvalidOAuthRequestError("redirect_uri må være mellom 1 og 512 tegn")
    if (
        any(ord(ch) <= 0x20 or 0x7F <= ord(ch) <= 0x9F or ch.isspace() for ch in cleaned)
        or "\\" in cleaned
    ):
        raise InvalidOAuthRequestError("redirect_uri inneholder ugyldige tegn")
    if "#" in cleaned:
        raise InvalidOAuthRequestError("redirect_uri kan ikke inneholde fragment (#)")
    try:
        parsed = urlparse(cleaned)
        port = parsed.port
        host = (parsed.hostname or "").lower()
    except ValueError as err:
        msg = (
            "redirect_uri har ugyldig portnummer"
            if "port" in str(err).lower()
            else "redirect_uri må inneholde et gyldig vertsnavn"
        )
        raise InvalidOAuthRequestError(msg) from err
    if port is not None and port < 1:
        raise InvalidOAuthRequestError("redirect_uri har ugyldig portnummer")
    if parsed.fragment:
        raise InvalidOAuthRequestError("redirect_uri kan ikke inneholde fragment (#)")
    if parsed.username is not None or parsed.password is not None:
        raise InvalidOAuthRequestError("redirect_uri kan ikke inneholde brukernavn eller passord")
    scheme = parsed.scheme.lower()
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
    if "\x00" in name:
        raise InvalidOAuthRequestError("OAuth-klienten må ha et navn uten ugyldige tegn")
    cleaned_name = " ".join(name.split()).strip()
    if not cleaned_name:
        raise InvalidOAuthRequestError("OAuth-klienten må ha et navn")
    if not redirect_uris:
        raise InvalidOAuthRequestError("oppgi minst en gyldig redirect_uri")
    if len(redirect_uris) > 10:
        raise InvalidOAuthRequestError("maksimalt 10 redirect_uri per OAuth-klient")

    valid_uris = list(dict.fromkeys(validate_redirect_uri(u) for u in redirect_uris))
    # Lock User FOR UPDATE before checking MAX_OAUTH_CLIENTS_PER_USER so
    # concurrent registrations cannot race past the per-account cap.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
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

    if client_name is not None and "\x00" in client_name:
        raise InvalidOAuthRequestError("ugyldige klientmetadata")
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
    cleaned_id = client_id.strip()
    if not cleaned_id or "\x00" in cleaned_id:
        raise OAuthClientNotFoundError("ukjent eller tilbakekalt OAuth-klient")
    client = await db.scalar(
        select(OAuthClient).where(
            OAuthClient.client_id == cleaned_id,
            OAuthClient.revoked_at.is_(None),
        )
    )
    if client is None:
        raise OAuthClientNotFoundError("ukjent eller tilbakekalt OAuth-klient")
    return client


async def revoke_oauth_client(db: AsyncSession, user: User, *, client_id: str) -> None:
    """Revoke an OAuth client owned by ``user`` (404 if absent or owned by someone else)."""
    cleaned_id = client_id.strip()
    if not cleaned_id or "\x00" in cleaned_id:
        raise OAuthClientNotFoundError("fant ingen slik OAuth-klient på kontoen din")
    client = await db.scalar(
        select(OAuthClient)
        .where(
            OAuthClient.client_id == cleaned_id,
            OAuthClient.created_by_user_id == user.id,
            OAuthClient.revoked_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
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
            select(AgentKey.id)
            .where(
                AgentKey.oauth_client_id == client.client_id,
                AgentKey.revoked_at.is_(None),
            )
            .order_by(AgentKey.id.asc())
            .with_for_update()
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
    """Validate that an OAuth refresh token belongs to an active matching client (SEC-17).

    Queries scalar ``AgentKey.oauth_client_id`` rather than hydrating ORM
    ``AgentToken``/``AgentKey`` instances so the subsequent ``FOR UPDATE`` in
    :func:`myntos.auth.agent_keys.refresh` never sees stale identity-map state.
    """
    row = (
        await db.execute(
            select(AgentKey.id, AgentKey.oauth_client_id)
            .join(AgentToken, AgentToken.key_id == AgentKey.id)
            .where(
                AgentToken.token_hash == hash_token(refresh_token.strip()),
                AgentToken.kind == AgentTokenKind.REFRESH,
            )
        )
    ).first()
    if row is None:
        return
    _key_id, oauth_client_id = row
    clean_client_id = client_id.strip() if client_id is not None else ""
    if oauth_client_id is None:
        if clean_client_id:
            raise InvalidOAuthRequestError("client_id stemmer ikke med utstedt refresh_token")
        return
    if clean_client_id and clean_client_id != oauth_client_id:
        raise InvalidOAuthRequestError("client_id stemmer ikke med utstedt refresh_token")
    client = await db.scalar(
        select(OAuthClient)
        .where(
            OAuthClient.client_id == oauth_client_id,
            OAuthClient.revoked_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if client is None:
        raise OAuthClientNotFoundError("OAuth-klienten er tilbakekalt")


async def lock_active_oauth_client(db: AsyncSession, client_id: str) -> bool:
    """Lock ``OAuthClient`` ``FOR UPDATE`` by ``client_id`` and return whether active.

    Called by :func:`myntos.auth.agent_keys.refresh` BEFORE locking ``AgentKey``
    and ``AgentToken`` so canonical ``OAuthClient -> Company -> OAuthAuthCode ->
    AgentKey -> AgentToken`` lock order matches :func:`revoke_oauth_client` with
    zero AB-BA deadlock and closes the ``/api/v1/agent/token`` revocation gap (SEC-17).
    """
    active_id = await db.scalar(
        select(OAuthClient.id)
        .where(
            OAuthClient.client_id == client_id,
            OAuthClient.revoked_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return active_id is not None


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

    cleaned_client_id = client_id.strip()
    if not cleaned_client_id or "\x00" in cleaned_client_id:
        raise OAuthClientNotFoundError("ukjent eller tilbakekalt OAuth-klient")
    # Lock User -> OAuthClient -> Company in canonical order (matching erasure.py,
    # oidc_callback.py, and passwords.py) so concurrent BankID switch, password
    # change/reset, session revocation, or 2FA removal serializes with consent.
    locked_user, live_session = await agent_keys.lock_active_user_and_session(
        db, user_id=user.id, session=session, action="godkjenne OAuth-tilgang"
    )
    client = await db.scalar(
        select(OAuthClient)
        .where(
            OAuthClient.client_id == cleaned_client_id,
            OAuthClient.revoked_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if client is None:
        raise OAuthClientNotFoundError("ukjent eller tilbakekalt OAuth-klient")
    cleaned_uri = validate_redirect_uri(redirect_uri)
    allowed_uris = parse_redirect_uris(client)
    if cleaned_uri not in allowed_uris:
        raise InvalidOAuthRequestError("redirect_uri er ikke registrert for denne OAuth-klienten")

    # Enforce BankID account restriction under User FOR UPDATE before minting an
    # auth code rather than letting consent race past a BankID switch.
    if await is_bankid_account(db, locked_user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og kan ikke utstede API- eller OAuth-nøkler"
        )

    company, _membership = await ledger_service.get_company_for_user(
        db, company_id=company_id, user_id=locked_user.id
    )
    # Lock Company FOR UPDATE (canonical User -> OAuthClient -> Company order,
    # matching exchange_oauth_code -> issue_key) so concurrent PUT /agent-access
    # {enabled: false}, role demotions, or 2FA policy updates serialize cleanly.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None or not locked_company.agent_access_enabled:
        raise InvalidOAuthRequestError(
            "nøkler for KI-agenter og API er ikke slått på for dette selskapet. "
            "Slå på API-tilgang under Innstillinger for selskapet → Tilgang først."
        )
    live_role = await agent_keys.live_member_role(
        db, company_id=locked_company.id, user_id=locked_user.id
    )
    if live_role is None:
        raise PermissionDeniedError("personen har ikke lenger tilgang til dette selskapet")
    await agent_keys.assert_fresh_company_2fa(
        db, company=locked_company, user=locked_user, session=live_session
    )
    require_permission(live_role, Permission.AGENT_KEY_CREATE)

    parsed_scopes = agent_keys.parse_scopes(scopes)
    parsed_approval = agent_keys.parse_approval_scopes(approval_scopes, scopes=parsed_scopes)
    agent_keys.require_role_allows(live_role, parsed_scopes | parsed_approval)

    now = utc_now()
    raw_code = "myntos_ac_" + generate_token()
    expires_at = now + OAUTH_CODE_LIFETIME
    db.add(
        OAuthAuthCode(
            code_hash=hash_token(raw_code),
            client_id=client.client_id,
            user_id=locked_user.id,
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
        or auth_row.redirect_uri != redirect_uri.strip(" ")
    ):
        raise InvalidAuthCodeError("autorisasjonskoden er ugyldig, utløpt eller allerede brukt")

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

    # Lock User -> OAuthClient -> Company -> OAuthAuthCode -> AgentKey in canonical
    # order (matching erasure.py, oidc_callback.py, authorize_oauth,
    # revoke_oauth_client, and PUT /agent-access) so concurrent BankID switches,
    # password resets, 2FA removals, client revocations, or disabling agent access
    # cannot AB-BA deadlock or race with code exchange (SEC-17).
    user = await db.scalar(
        select(User)
        .where(User.id == auth_row.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    client = await db.scalar(
        select(OAuthClient)
        .where(
            OAuthClient.client_id == auth_row.client_id,
            OAuthClient.revoked_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if client is None:
        raise OAuthClientNotFoundError("ukjent eller tilbakekalt OAuth-klient")

    if user is None or not user.is_active or user.deleted_at is not None:
        raise InvalidAuthCodeError("brukerkontoen er ikke lenger aktiv")

    company, membership = await ledger_service.get_company_for_user(
        db, company_id=auth_row.company_id, user_id=user.id
    )
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None or not locked_company.agent_access_enabled:
        from myntos.domain.identity.errors import AgentAccessDisabledError

        raise AgentAccessDisabledError(
            "nøkler for KI-agenter og API er ikke slått på for dette selskapet. En eier eller "
            "administrator slår dem på under Tilgang."
        )
    live_role = await agent_keys.live_member_role(db, company_id=locked_company.id, user_id=user.id)
    if live_role is None:
        raise InvalidAuthCodeError("brukerkontoen er ikke lenger aktiv")
    require_permission(live_role, Permission.AGENT_KEY_CREATE)
    direct_scopes, approval_scopes = _decode_oauth_scopes(auth_row.scopes)
    agent_keys.require_role_allows(live_role, direct_scopes | approval_scopes)
    # Re-verify mandatory company 2FA with fresh policy/membership rows in case
    # policy changed, role was promoted, or the user removed 2FA between consent
    # and code exchange.
    await agent_keys.assert_fresh_company_2fa(db, company=locked_company, user=user)

    # Atomically consume the authorization code so concurrent replays cannot mint two keys.
    spent = await db.execute(
        update(OAuthAuthCode)
        .where(OAuthAuthCode.id == auth_row.id, OAuthAuthCode.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise InvalidAuthCodeError("autorisasjonskoden ble nettopp brukt et annet sted")

    key_name = f"OAuth: {client.name}"[:64]

    issued = await agent_keys.issue_key(
        db,
        company=locked_company,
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
