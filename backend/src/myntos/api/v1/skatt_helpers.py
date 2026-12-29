"""Internal helpers for ID-porten government login and Altinn lookup routes."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from myntos.api.deps import DbSession
from myntos.api.v1.skatt_schemas import AuthorizedPartyResponse
from myntos.auth.idporten.client import (
    DEFAULT_ACR_VALUES,
    IdPortenError,
    IdPortenPurpose,
    required_scopes_for,
    satisfied_purposes,
)
from myntos.auth.idporten.vault import TokenVaultError, derive_domain_fernet_key, open_sealed
from myntos.auth.sessions import is_live as session_is_live
from myntos.core import brand as core_brand
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.identity.models import GovernmentLoginAttempt, User, UserSession
from myntos.integrations._http_safety import scrub_fnr_text
from myntos.integrations.altinn.authorized_parties import AuthorizedParty, flatten

logger = logging.getLogger(__name__)

# Mobile ID-porten handoff sentinels stored in ``redirect_to``. Because
# ``_safe_redirect_path`` only accepts paths starting with ``/``, no web caller
# can forge either sentinel.
_MOBILE_PENDING = "mobile:idporten:pending"
_MOBILE_LAUNCHED = "mobile:idporten:launched"
_MOBILE_LAUNCHED_PREFIX = f"{_MOBILE_LAUNCHED}:"
_MOBILE_LAUNCH_LIFETIME = timedelta(minutes=2)
_MOBILE_LAUNCH_HKDF_INFO = b"myntos.idporten.mobile_launch.v1"

# Where a government login lands when the attempt did not say. ``/skatt/`` used
# to be this value and is not a page: every failure went to a 404 carrying a
# query string nothing read, which is a good way to lose a bug report. The
# confirm-company flow is the only thing that starts this login today, so its
# page is the honest fallback.
DEFAULT_RETURN_PATH = "/organisasjon/"


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="innlogging med ID-porten er ikke satt opp",
    )


def _safe_redirect_path(candidate: str | None) -> str | None:
    """Keep only site-relative paths, for the reason auth.py spells out."""
    if not candidate or not candidate.startswith("/") or candidate.startswith(("//", "/\\")):
        return None
    if "\\" in candidate or any(
        ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F or char in "\u0085\u2028\u2029"
        for char in candidate
    ):
        return None
    parsed = urlparse(candidate)
    return None if (parsed.scheme or parsed.netloc) else candidate[:512]


def _frontend_url(path: str) -> str:
    return get_settings().frontend_base_url.rstrip("/") + path


def _mobile_launched_redirect(session_id: int | None) -> str:
    """Encode the initiating mobile session id into the internal launched sentinel."""
    if session_id is not None and session_id > 0:
        return f"{_MOBILE_LAUNCHED_PREFIX}{session_id}"
    return _MOBILE_LAUNCHED


def _parse_mobile_launched_session_id(redirect_to: str | None) -> tuple[bool, int | None]:
    """Return ``(is_mobile_launched, session_id)`` for a stored attempt ``redirect_to``."""
    if redirect_to == _MOBILE_LAUNCHED:
        return True, None
    if redirect_to is not None and redirect_to.startswith(_MOBILE_LAUNCHED_PREFIX):
        raw_sid = redirect_to.removeprefix(_MOBILE_LAUNCHED_PREFIX)
        if raw_sid.isascii() and raw_sid.isdigit():
            sid = int(raw_sid)
            if sid > 0:
                return True, sid
    return False, None


def _is_mobile_redirect(redirect_to: str | None) -> bool:
    return redirect_to == _MOBILE_PENDING or _parse_mobile_launched_session_id(redirect_to)[0]


async def _mobile_initiator_is_live(
    db: DbSession,
    *,
    user_id: int,
    session_id: int | None,
) -> bool:
    """Check whether the initiating mobile user and session stay live before code exchange."""
    owner = await db.get(User, user_id)
    mobile_session = (
        await db.scalar(
            select(UserSession).where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
            )
        )
        if session_id is not None
        else None
    )
    await release_db_before_io(db)
    if owner is None or not owner.is_active or owner.deleted_at is not None:
        return False
    return session_id is None or (
        mobile_session is not None and session_is_live(mobile_session, now=utc_now())
    )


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


def _seal_mobile_launch(
    state: str, user_id: int, ui_locales: str, *, session_id: int | None = None
) -> str:
    body: dict[str, object] = {"s": state, "u": user_id, "l": ui_locales}
    if session_id is not None:
        body["sid"] = session_id
    payload = json.dumps(body, separators=(",", ":"))
    return _mobile_launch_cipher().encrypt(payload.encode("utf-8")).decode("ascii")


def _open_mobile_launch(token: str) -> tuple[str, int, str, int | None] | None:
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
    session_id: int | None = None
    if "sid" in data:
        raw_sid = data.get("sid")
        if not isinstance(raw_sid, int) or isinstance(raw_sid, bool) or raw_sid <= 0:
            return None
        session_id = raw_sid
    return state, user_id, ui_locales, session_id


def _pkce_challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )


def _public_api_base(request: Request) -> str:
    settings = get_settings()
    if settings.environment == "production":
        return core_brand.public_api_url(settings)
    return str(request.base_url).rstrip("/")


def _sanitize_callback_desc(raw: str | None) -> str:
    """Strip control characters and scrub 11-digit fødselsnummer from callback error prose."""
    if raw is None:
        return ""
    cleaned = "".join(
        " " if (ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u0085\u2028\u2029") else ch
        for ch in raw
    )
    return scrub_fnr_text(" ".join(cleaned.split()), limit=200)


async def _build_authorization_url(
    client: Any,
    *,
    state: str,
    nonce: str,
    code_challenge: str,
    ui_locales: str,
    scope: str | None = None,
) -> str:
    """Call ``client.authorization_url`` passing optional kwargs only when non-default."""
    kwargs: dict[str, Any] = {
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
    }
    if ui_locales != "nb":
        kwargs["ui_locales"] = ui_locales
    if scope is not None:
        kwargs["scope"] = scope
    return str(await client.authorization_url(**kwargs))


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


def _can_unseal_token(blob: bytes | None) -> bool:
    """Whether ``blob`` decrypts cleanly under the active ``GOVERNMENT_TOKEN_KEY``."""
    if blob is None:
        return False
    try:
        return bool(open_sealed(blob))
    except TokenVaultError:
        logger.warning("Ignoring undecryptable stored ID-porten token (vault key changed?)")
        return False


async def _active_attempts(db: DbSession, user: User) -> list[GovernmentLoginAttempt]:
    """All live, unspent, decryptable government logins held by ``user``, newest first.

    No ``LIMIT`` cap: a user may hold concurrent purpose-scoped logins (for
    example ``bekreft`` and ``mva``) alongside earlier expired attempts within
    the same day, so capping the query could silently hide a still-valid token.
    Verifying decryptability here guarantees that a vault key rotation causes
    ``GET /skatt/status`` and ``has_usable_login`` to report ``logged_in=False``
    immediately (keeping held agent approvals pending) instead of advertising a
    dead token that fails mid-action.
    """
    now = utc_now()
    required_acr = get_settings().idporten_acr_values.strip() or DEFAULT_ACR_VALUES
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
        if row.token_expires_at is not None
        and as_utc(row.token_expires_at) > now
        and row.acr == required_acr
        and _can_unseal_token(row.sealed_token)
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
