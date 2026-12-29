"""Safe request retries via the ``Idempotency-Key`` HTTP header.

Developers and AI agents automating bookkeeping need to retry writes after a
timeout without risking duplicate vouchers or draft invoices (bokføringsloven
makes posted vouchers permanent). Sending ``Idempotency-Key: <unique-id>`` on
any authenticated ``POST``, ``PUT`` or ``PATCH`` activates this mechanism:

1. :func:`claim_or_replay` runs inside :func:`myntos.api.deps.get_caller` (after
   auth, scope, IP and rate-limit checks, and before ``approvals.hold`` or any
   route body). It hashes ``method + path + query + body`` and atomically claims
   ``(actor_key, company_scope, method, path, idempotency_key)`` in
   ``idempotency_record``.
   - Completed record with matching hash -> raises :class:`IdempotencyReplayedError`
     so the original 2xx response replays immediately with
     ``Idempotency-Replayed: true``.
   - Completed or in-flight record with different hash -> raises
     :class:`IdempotencyConflictError` (409 ``idempotency_conflict``).
   - Live in-flight record with matching hash -> raises
     :class:`IdempotencyInProgressError` (409 ``idempotency_in_progress``).
2. :class:`IdempotencyMiddleware` captures the response after the route's own
   database session commits:
   - ``200 <= status_code < 300`` and body <= 2 MiB -> stores the exact status,
     content-type, optional ``Location``, and bytes, marking ``completed``, and
     then sends the answer. Background tasks run after that, so they never hold
     the answer back, and one that fails leaves the stored answer in place.
   - Any error (``status_code >= 400`` or exception) -> deletes the in-progress
     claim so the caller can fix the issue and retry with the same key.

Secret-minting endpoints (creating API keys, integration keys, webhooks,
rotating secrets, TOTP setup, auth) and multipart file uploads are never cached
so one-time secrets cannot be replayed out of the idempotency table.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Request
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity.errors import (
    IdempotencyConflictError,
    IdempotencyInProgressError,
    IdempotencyNotSupportedError,
    InvalidIdempotencyKeyError,
)
from myntos.domain.identity.models import IdempotencyRecord

logger = logging.getLogger(__name__)

IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_REPLAYED_HEADER = "Idempotency-Replayed"

#: How long a completed idempotent response stays replayable.
IDEMPOTENCY_TTL = timedelta(hours=24)

#: An ``in_progress`` row older than this with no heartbeat renewal is treated
#: as an abandoned crash lock and replaced so a server crash never permanently
#: wedges a key. Actively running requests renew their lease every
#: :data:`LOCK_HEARTBEAT_INTERVAL` and are tracked in memory as well, so a
#: long-running request (> 2 minutes) can never be re-executed concurrently.
STALE_LOCK_AFTER = timedelta(minutes=15)

#: How often an actively running idempotent request refreshes ``created_at`` so
#: even multi-worker peers never mistake a slow request for a crashed process.
LOCK_HEARTBEAT_INTERVAL = timedelta(seconds=60)

#: Process-local set of ``IdempotencyRecord.id`` rows currently executing in
#: this worker; never treated as stale while present.
_ACTIVE_IN_PROGRESS_IDS: set[int] = set()

#: Maximum response body cached for replay (matches the JSON body size cap).
MAX_CACHED_BODY_BYTES = 2 * 1024 * 1024

#: Matches ``IdempotencyRecord.path`` (``String(512)``) so overlong paths never
#: trigger a PostgreSQL ``StringDataRightTruncationError`` (500).
MAX_IDEMPOTENCY_PATH_LENGTH = 512

_VALID_KEY = re.compile(r"^[!-~]{1,128}$")
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH"})
WRITE_METHODS = _WRITE_METHODS

# Endpoints that return one-time secrets, tokens, or auth cookies must never
# store their raw response body in ``idempotency_record``.
_FORBIDDEN_PREFIXES = (
    "/api/v1/auth/",
    "/api/v1/oauth/",
    "/api/v1/mcp",
    "/api/v1/idporten/",
    "/api/v1/skatt/idporten/",
    "/api/v1/agent/token",
    "/api/v1/agent/revoke",
    "/api/v1/account/totp",
    "/api/v1/account/devices",
    "/api/v1/account/notifications",
    "/api/v1/account/passkeys",
    "/api/v1/account/email-change",
    "/api/v1/account/erasure",
    "/api/v1/account/switch-to-email",
    "/api/v1/account/password",
    "/api/v1/klienter/api-nokler/",
    "/api/v1/drift/",
    "/api/v1/klientfeil",
    "/api/v1/webhooks/",
)
_FORBIDDEN_SUFFIXES = (
    "/agent-keys",
    "/integrasjonsnokler",
    "/webhooks",
    "/roter",
    "/roter-webhook",
    "/koblinger",
    "/kalender",
    "/delingslenker",
    "/utsendelse/epost/send",
    "/invitations",
    "/send-again",
    "/ki/backend",
    "/sletting",
    "/bankkobling/onboarding",
    "/bankkobling/samtykke",
    "/bankkobling/betalinger/godkjenn",
)
_FORBIDDEN_SEGMENTS = ("/koblinger/oauth/", "/bankkobling/onboarding/", "/godkjenninger/")
# Routes returning live BankID SCA challenge URLs/tokens must never be cached in plaintext.
_FORBIDDEN_PATTERNS = (
    re.compile(r"/bankkobling/betalinger/[^/]+/avbryt$"),
    re.compile(r"/bankkobling/samtykke/[^/]+/oppdater$"),
)


@dataclass(frozen=True)
class PendingIdempotency:
    """Handle carried on ``request.state`` from claim to response capture."""

    record_id: int
    sessions: async_sessionmaker[AsyncSession]
    heartbeat: asyncio.Task[None] | None = None


async def _renew_lock_heartbeat(record_id: int, sessions: async_sessionmaker[AsyncSession]) -> None:
    """Refresh ``created_at`` periodically while an idempotent request is actively executing."""
    while True:
        await asyncio.sleep(LOCK_HEARTBEAT_INTERVAL.total_seconds())
        try:
            async with sessions() as store:
                await store.execute(
                    update(IdempotencyRecord)
                    .where(
                        IdempotencyRecord.id == record_id,
                        IdempotencyRecord.state == "in_progress",
                    )
                    .values(created_at=utc_now())
                    .execution_options(synchronize_session=False)
                )
                await store.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                "Could not refresh idempotency lock heartbeat %d",
                record_id,
                exc_info=True,
            )


async def _stop_pending_tracking(pending: PendingIdempotency) -> None:
    """Cancel any running heartbeat task and remove ``pending.record_id`` from active locks."""
    _ACTIVE_IN_PROGRESS_IDS.discard(pending.record_id)
    if pending.heartbeat is not None and not pending.heartbeat.done():
        pending.heartbeat.cancel()
        try:
            await pending.heartbeat
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.warning(
                "Idempotency heartbeat task %d ended with error",
                pending.record_id,
                exc_info=True,
            )


class IdempotencyReplayedError(Exception):
    """Short-circuit exception carrying a cached 2xx response to replay."""

    def __init__(
        self,
        *,
        status_code: int,
        content_type: str | None,
        location: str | None,
        body: bytes,
    ) -> None:
        super().__init__("idempotency_replayed")
        self.status_code = status_code
        self.content_type = content_type
        self.location = location
        self.body = body


def _session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    # Imported lazily so ``api.deps`` can import this module without a cycle.
    from myntos.api.v1.saft_innlesing import get_import_sessions

    provider = request.app.dependency_overrides.get(get_import_sessions, get_import_sessions)
    factory: async_sessionmaker[AsyncSession] = provider()
    return factory


def is_forbidden_path(path: str) -> bool:
    """Return whether ``path`` must never cache responses in ``idempotency_record``."""
    normalized = re.sub(r"/+", "/", path).rstrip("/")
    return (
        normalized.startswith(_FORBIDDEN_PREFIXES)
        or normalized.endswith(_FORBIDDEN_SUFFIXES)
        or any(segment in normalized for segment in _FORBIDDEN_SEGMENTS)
        or any(pattern.search(normalized) is not None for pattern in _FORBIDDEN_PATTERNS)
    )


def _validate_header(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or not _VALID_KEY.match(cleaned):
        raise InvalidIdempotencyKeyError(
            "Idempotency-Key må være 1-128 synlige ASCII-tegn uten mellomrom (f.eks. en UUID)."
        )
    return cleaned


def _request_fingerprint(method: str, path: str, query: str, body: bytes) -> str:
    digest = hashlib.sha256()
    digest.update(method.upper().encode("ascii"))
    digest.update(b"\n")
    digest.update(path.encode("utf-8"))
    digest.update(b"\n")
    digest.update(query.encode("utf-8"))
    digest.update(b"\n")
    digest.update(body)
    return digest.hexdigest()


async def claim_or_replay(
    request: Request,
    *,
    actor_key: str,
    company_scope: int,
    require_approval_replay: bool = False,
) -> None:
    """Check ``Idempotency-Key`` on an authenticated write: replay, refuse, or claim.

    No-op when the header is absent or the request is a read/DELETE. Runs in a
    short-lived session of its own so the ``in_progress`` lock commits before
    the route handler begins and never holds an open write lock alongside the
    route's main database session.
    """
    raw_key = request.headers.get(IDEMPOTENCY_HEADER)
    if raw_key is None:
        return
    method = request.method.upper()
    if method not in _WRITE_METHODS:
        return

    key = _validate_header(raw_key)
    path = request.url.path
    content_type = (request.headers.get("content-type") or "").strip().lower()
    if (
        len(path) > MAX_IDEMPOTENCY_PATH_LENGTH
        or any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in path)
        or content_type.startswith("multipart/")
        or is_forbidden_path(path)
    ):
        raise IdempotencyNotSupportedError(
            "Idempotency-Key støttes ikke for filopplastinger eller "
            "endepunkter som utsteder hemmeligheter."
        )

    body = await request.body()
    fingerprint = _request_fingerprint(method, path, request.url.query, body)
    sessions = _session_factory(request)
    now = utc_now()

    for _attempt in range(3):
        async with sessions() as store:
            existing = await store.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.actor_key == actor_key,
                    IdempotencyRecord.company_scope == company_scope,
                    IdempotencyRecord.method == method,
                    IdempotencyRecord.path == path,
                    IdempotencyRecord.idempotency_key == key,
                )
            )
            if existing is not None:
                expired = as_utc(existing.expires_at) <= now
                is_active_local = existing.id in _ACTIVE_IN_PROGRESS_IDS
                stale_lock = (
                    existing.state == "in_progress"
                    and not is_active_local
                    and now - as_utc(existing.created_at) >= STALE_LOCK_AFTER
                )
                if expired:
                    await store.execute(
                        delete(IdempotencyRecord)
                        .where(
                            IdempotencyRecord.id == existing.id,
                            IdempotencyRecord.expires_at <= now,
                        )
                        .execution_options(synchronize_session=False)
                    )
                    await store.commit()
                    continue
                if stale_lock:
                    stale_cutoff = now - STALE_LOCK_AFTER
                    await store.execute(
                        delete(IdempotencyRecord)
                        .where(
                            IdempotencyRecord.id == existing.id,
                            IdempotencyRecord.state == "in_progress",
                            IdempotencyRecord.created_at <= stale_cutoff,
                        )
                        .execution_options(synchronize_session=False)
                    )
                    await store.commit()
                    continue
                if (
                    require_approval_replay
                    and existing.state == "completed"
                    and existing.status_code != 202
                ):
                    # A previously direct-executed 200/201 response (for example
                    # before PSD2 or Mottatt-mail read access was revoked) must
                    # never replay once this route requires human approval.
                    await store.execute(
                        delete(IdempotencyRecord)
                        .where(
                            IdempotencyRecord.id == existing.id,
                            IdempotencyRecord.state == "completed",
                            or_(
                                IdempotencyRecord.status_code.is_(None),
                                IdempotencyRecord.status_code != 202,
                            ),
                        )
                        .execution_options(synchronize_session=False)
                    )
                    await store.commit()
                    continue
                if existing.request_hash != fingerprint:
                    raise IdempotencyConflictError(
                        "Denne Idempotency-Key er allerede brukt med et annet innhold. "
                        "Bruk en ny nøkkel for nye forespørsler."
                    )
                if existing.state == "in_progress":
                    raise IdempotencyInProgressError(
                        "En identisk forespørsel med denne Idempotency-Key behandles fortsatt. "
                        "Vent litt og prøv igjen."
                    )
                raise IdempotencyReplayedError(
                    status_code=existing.status_code or 200,
                    content_type=existing.content_type,
                    location=existing.location,
                    body=existing.response_body or b"",
                )

            record = IdempotencyRecord(
                actor_key=actor_key,
                company_scope=company_scope,
                method=method,
                path=path,
                idempotency_key=key,
                request_hash=fingerprint,
                state="in_progress",
                created_at=now,
                expires_at=now + IDEMPOTENCY_TTL,
            )
            store.add(record)
            try:
                await store.commit()
            except IntegrityError:
                await store.rollback()
                continue
            _ACTIVE_IN_PROGRESS_IDS.add(record.id)
            heartbeat = asyncio.create_task(_renew_lock_heartbeat(record.id, sessions))
            request.state.idempotency_pending = PendingIdempotency(
                record_id=record.id,
                sessions=sessions,
                heartbeat=heartbeat,
            )
            return

    raise IdempotencyInProgressError(
        "En identisk forespørsel med denne Idempotency-Key behandles fortsatt. "
        "Vent litt og prøv igjen."
    )


async def _delete_claim(pending: PendingIdempotency) -> None:
    await _stop_pending_tracking(pending)
    try:
        async with pending.sessions() as store:
            await store.execute(
                delete(IdempotencyRecord).where(IdempotencyRecord.id == pending.record_id)
            )
            await store.commit()
    except Exception:
        logger.exception("Could not clear idempotency claim %d", pending.record_id)


async def _complete_claim(
    pending: PendingIdempotency,
    *,
    status_code: int,
    content_type: str | None,
    location: str | None,
    body: bytes,
) -> None:
    await _stop_pending_tracking(pending)
    try:
        async with pending.sessions() as store:
            record = await store.get(IdempotencyRecord, pending.record_id)
            if record is None:
                return
            record.state = "completed"
            record.status_code = status_code
            record.content_type = content_type[:128] if content_type else None
            record.location = location[:512] if location else None
            record.response_body = body
            await store.commit()
    except Exception:
        logger.exception("Could not persist idempotency result %d", pending.record_id)


def _pending_from_scope(scope: Scope) -> PendingIdempotency | None:
    state = scope.get("state")
    if not isinstance(state, dict):
        return None
    pending = state.get("idempotency_pending")
    return pending if isinstance(pending, PendingIdempotency) else None


class IdempotencyMiddleware:
    """Pure ASGI middleware persisting 2xx responses for claimed ``Idempotency-Key`` writes.

    Replaces Starlette's ``BaseHTTPMiddleware`` so non-idempotent requests pay
    zero buffering/task-group overhead and clean ``ClientDisconnect`` returns
    never fail with ``RuntimeError("No response returned.")``.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        buffering = False
        passthrough = False
        claim_finalized = False
        start_message: Message | None = None
        status_code = 0
        content_type: str | None = None
        location: str | None = None
        chunks: list[bytes] = []
        total = 0

        async def _release_claim_once() -> None:
            nonlocal claim_finalized
            if claim_finalized:
                return
            claim_finalized = True
            pending = _pending_from_scope(scope)
            if pending is not None:
                await asyncio.shield(_delete_claim(pending))

        async def _flush_buffered() -> None:
            nonlocal buffering, passthrough
            buffering = False
            passthrough = True
            # Drop the in-progress lock BEFORE forwarding an oversized 2xx body
            # so a client retrying immediately never observes a stale lock.
            await _release_claim_once()
            if start_message is not None:
                await send(start_message)
            for buffered in chunks:
                await send({"type": "http.response.body", "body": buffered, "more_body": True})
            chunks.clear()

        async def _store_and_answer(start: Message) -> None:
            nonlocal buffering, passthrough, claim_finalized
            buffering = False
            passthrough = True
            raw_body = b"".join(chunks)
            chunks.clear()
            # The route's session has committed by now. From here the claim is
            # never deleted: a retry must replay, not run the write again.
            claim_finalized = True
            pending = _pending_from_scope(scope)
            if pending is not None:
                await asyncio.shield(
                    _complete_claim(
                        pending,
                        status_code=status_code,
                        content_type=content_type,
                        location=location,
                        body=raw_body,
                    )
                )
            await send(start)
            await send({"type": "http.response.body", "body": raw_body, "more_body": False})

        async def wrapped_send(message: Message) -> None:
            nonlocal buffering, passthrough
            nonlocal start_message, status_code, content_type, location, total

            msg_type = message["type"]
            if msg_type == "http.response.start":
                pending_now = _pending_from_scope(scope)
                if pending_now is None:
                    passthrough = True
                    await send(message)
                    return
                status_code = int(message["status"])
                resp_headers = Headers(raw=message.get("headers", ()))
                content_type = resp_headers.get("content-type")
                location = resp_headers.get("location")
                if not (200 <= status_code < 300) or (
                    content_type is not None and "text/event-stream" in content_type.lower()
                ):
                    passthrough = True
                    # Delete the in-progress claim BEFORE transmitting error or
                    # SSE headers so an immediate client retry (e.g. fixing a
                    # 422 payload on Neon) cannot race ahead of cleanup and hit
                    # a spurious 409 idempotency_conflict / idempotency_in_progress.
                    await _release_claim_once()
                    await send(message)
                    return
                buffering = True
                start_message = message
                return

            if msg_type == "http.response.body":
                if not buffering or passthrough:
                    await send(message)
                    return
                raw_chunk = message.get("body", b"")
                piece = raw_chunk if isinstance(raw_chunk, bytes) else bytes(raw_chunk)
                more_body = bool(message.get("more_body", False))
                if total + len(piece) > MAX_CACHED_BODY_BYTES:
                    await _flush_buffered()
                    await send(
                        {"type": "http.response.body", "body": piece, "more_body": more_body}
                    )
                    return
                total += len(piece)
                if piece:
                    chunks.append(piece)
                if not more_body and start_message is not None:
                    await _store_and_answer(start_message)
                return

            if buffering:
                await _flush_buffered()
            await send(message)

        try:
            await self.app(scope, receive, wrapped_send)
        except BaseException:
            await _release_claim_once()
            raise

        await _release_claim_once()


async def purge_for_user(
    db: AsyncSession, *, user_id: int, company_scope: int | None = None
) -> int:
    """Drop cached idempotency responses for ``user_id`` and all of their agent keys."""
    from myntos.domain.identity.models import AgentKey

    key_stmt = select(AgentKey.id).where(AgentKey.user_id == user_id)
    if company_scope is not None:
        key_stmt = key_stmt.where(AgentKey.company_id == company_scope)
    key_ids = list(await db.scalars(key_stmt))
    actors = [f"user:{user_id}", *(f"key:{kid}" for kid in key_ids)]
    stmt = delete(IdempotencyRecord).where(IdempotencyRecord.actor_key.in_(actors))
    if company_scope is not None:
        stmt = stmt.where(IdempotencyRecord.company_scope == company_scope)
    result = await db.execute(stmt.execution_options(synchronize_session=False))
    return int(getattr(result, "rowcount", 0) or 0)


async def purge_for_keys(db: AsyncSession, *, key_ids: Sequence[int]) -> int:
    """Drop cached idempotency responses for specific agent/integration keys."""
    actors = [f"key:{kid}" for kid in key_ids]
    if not actors:
        return 0
    result = await db.execute(
        delete(IdempotencyRecord)
        .where(IdempotencyRecord.actor_key.in_(actors))
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def purge_for_key(db: AsyncSession, *, key_id: int) -> int:
    """Drop cached idempotency responses for one agent/integration key."""
    return await purge_for_keys(db, key_ids=(key_id,))


async def purge_for_company(db: AsyncSession, company_id: int) -> int:
    """Drop cached idempotency responses when a company is closed or purged."""
    result = await db.execute(
        delete(IdempotencyRecord)
        .where(IdempotencyRecord.company_scope == company_id)
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def prune_expired(db: AsyncSession) -> int:
    """Delete expired ``idempotency_record`` rows; called from ``_purge_daily``."""
    now = utc_now()
    result = await db.execute(
        delete(IdempotencyRecord)
        .where(IdempotencyRecord.expires_at <= now)
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)
