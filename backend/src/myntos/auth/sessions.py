"""Login session lifecycle.

A session is a row in :class:`~myntos.domain.identity.models.UserSession` plus
an opaque token the client returns on every request. The database is the
authority on whether it is still valid, which is the whole reason for not using
a self-contained JWT here: revocation has to be immediate.

Expiry is evaluated in Python rather than in the ``WHERE`` clause on purpose.
The lookup is by token hash (a unique index), so the row is fetched either way,
and doing the checks in code lets each one be named and tested instead of
collapsing into one unreadable predicate.

Sessions are deliberately *not* hard-bound to client IP address, exact
``User-Agent``, or ``Accept-Language``: mobile networks, VPNs, roaming laptops,
browser auto-updates, iOS desktop-mode toggles, and UI language changes mutate
those fields during normal use. Instead, :func:`resolve_session` enforces a
coarse client-class invariant (:func:`~myntos.auth.devices.client_class`): a
browser session replayed by a CLI/script or native app (or vice versa) is
immediately revoked and rejected without risking false logouts on normal use.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.devices import client_class
from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.db.session import retry_first_read_on_disconnect
from myntos.domain.identity.errors import SessionNotFoundError
from myntos.domain.identity.models import User, UserSession

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IssuedSession:
    """A newly created session and the token to hand to the client.

    The token exists only here and in the response. It is not recoverable from
    ``session``, which holds nothing but its digest.
    """

    token: str
    session: UserSession


async def issue_session(
    db: AsyncSession,
    user: User,
    *,
    user_agent: str | None = None,
    ip_address: str | None = None,
    auth_method: str | None = None,
    mfa_verified_at: datetime | None = None,
) -> IssuedSession:
    """Create a session for ``user`` and return it with its plaintext token."""
    settings = get_settings()
    now = utc_now()
    token = generate_token()
    session = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=settings.session_lifetime_days),
        # Long user-agent strings exist; the column is for recognising a device,
        # so truncating is better than failing the login.
        user_agent=user_agent[:255] if user_agent else None,
        ip_address=ip_address[:45] if ip_address else None,
        auth_method=auth_method[:32] if auth_method else None,
        mfa_verified_at=mfa_verified_at,
    )
    db.add(session)
    await db.flush()
    return IssuedSession(token=token, session=session)


async def resolve_session(
    db: AsyncSession,
    token: str,
    *,
    user_agent: str | None = None,
) -> UserSession | None:
    """Return the live session ``token`` identifies, or ``None``.

    Sliding the idle window is a write on a read path, so it only happens when
    the stored value is more than a minute stale. Without that guard a busy
    client would issue an ``UPDATE`` per request and every session row would
    become a write hotspot.
    """
    query = select(UserSession).where(UserSession.token_hash == hash_token(token))
    # The engine skips pool_pre_ping to avoid an extra round trip per request
    # (see myntos.db.session.get_engine). Retry once on a fresh connection if a
    # half-open pooled socket died on this request's very first read.
    session: UserSession | None = await retry_first_read_on_disconnect(
        db, partial(db.scalar, query)
    )
    if session is None:
        return None
    if session.revoked_at is not None:
        return None

    now = utc_now()
    if as_utc(session.expires_at) <= now:
        return None

    settings = get_settings()
    idle_deadline = as_utc(session.last_seen_at) + timedelta(
        hours=settings.session_idle_timeout_hours
    )
    if idle_deadline <= now:
        # Retire it explicitly and commit immediately so the caller's 401
        # response rollback does not undo retirement of the idle session.
        session.revoked_at = now
        await db.commit()
        return None

    stored_class = client_class(session.user_agent)
    current_class = client_class(user_agent)
    if stored_class is not None and current_class is not None and stored_class != current_class:
        # Cross-class replay (e.g. a browser cookie pasted into curl/Python, or
        # a native mobile token replayed from a browser). Revoke immediately and
        # commit so a 401 rollback cannot leave the compromised token alive.
        logger.warning(
            "Session %s revoked due to client-class mismatch (%s -> %s)",
            session.id,
            stored_class,
            current_class,
        )
        session.revoked_at = now
        await db.commit()
        return None

    if now - as_utc(session.last_seen_at) > timedelta(minutes=1):
        session.last_seen_at = now
        # At once, not when the request is over: until then the row is locked,
        # and other requests from the same browser wait behind a slow one. On
        # SQLite the request even waited for itself, where an ``Idempotency-Key``
        # is claimed in a session of its own, and answered 500.
        await db.commit()
    return session


def revoke_session(session: UserSession) -> None:
    """Mark one session as logged out. Idempotent."""
    if session.revoked_at is None:
        session.revoked_at = utc_now()


async def revoke_all_sessions(
    db: AsyncSession, user_id: int, *, except_session_id: int | None = None
) -> None:
    """Log a user out everywhere, optionally sparing the session in hand.

    Used after a password change: whoever changed it keeps their session, and
    anyone who was signed in with the old password loses theirs.
    """
    statement = (
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utc_now())
    )
    if except_session_id is not None:
        statement = statement.where(UserSession.id != except_session_id)
    await db.execute(statement)


def is_live(session: UserSession, *, now: datetime) -> bool:
    """Whether ``session`` would still authenticate at ``now``.

    The same three deadlines :func:`resolve_session` applies, without its side
    effects: listing somebody's sessions must not retire the idle ones as it
    reads them, and must not slide the window of every row it touches.
    """
    if session.revoked_at is not None or as_utc(session.expires_at) <= now:
        return False
    idle_deadline = as_utc(session.last_seen_at) + timedelta(
        hours=get_settings().session_idle_timeout_hours
    )
    return idle_deadline > now


async def list_live_sessions(db: AsyncSession, user_id: int) -> list[UserSession]:
    """The sessions ``user_id`` could still be signed in with, latest use first.

    Revoked and expired rows stay in the table for their audit value (see
    :class:`UserSession`) but are not offered here: a list of "your logins"
    that included the ones already ended would invite ending them again.
    """
    now = utc_now()
    rows = await db.scalars(
        select(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .order_by(UserSession.last_seen_at.desc(), UserSession.id.desc())
    )
    return [session for session in rows if is_live(session, now=now)]


async def get_own_session(db: AsyncSession, *, user_id: int, session_id: int) -> UserSession:
    """One of the caller's own sessions, by id.

    Looked up with the owner in the ``WHERE`` clause, never by primary key
    alone: a session id belonging to somebody else is answered exactly like
    one that does not exist, so the endpoint can neither sign other people out
    nor tell anybody which ids are live.
    """
    session = await db.scalar(
        select(UserSession).where(UserSession.id == session_id, UserSession.user_id == user_id)
    )
    if session is None:
        raise SessionNotFoundError("fant ingen slik innlogging")
    return session
