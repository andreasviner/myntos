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
2. :func:`idempotency_middleware` captures the response after the route's own
   database session commits:
   - ``200 <= status_code < 300`` and body <= 2 MiB -> stores the exact status,
     content-type, optional ``Location``, and bytes, marking ``completed``.
   - Any error (``status_code >= 400`` or exception) -> deletes the in-progress
     claim so the caller can fix the issue and retry with the same key.

Secret-minting endpoints (creating API keys, integration keys, webhooks,
rotating secrets, TOTP setup, auth) and multipart file uploads are never cached
so one-time secrets cannot be replayed out of the idempotency table.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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

#: An ``in_progress`` row older than this is treated as an abandoned crash lock
#: and replaced so a server restart never permanently wedges a key.
STALE_LOCK_AFTER = timedelta(minutes=2)

#: Maximum response body cached for replay (matches the JSON body size cap).
MAX_CACHED_BODY_BYTES = 2 * 1024 * 1024

_VALID_KEY = re.compile(r"^[!-~]{1,128}$")
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH"})

# Endpoints that return one-time secrets, tokens, or auth cookies must never
# store their raw response body in ``idempotency_record``.
_FORBIDDEN_PREFIXES = (
    "/api/v1/auth/",
    "/api/v1/oauth/",
    "/api/v1/idporten/",
    "/api/v1/agent/token",
    "/api/v1/agent/revoke",
    "/api/v1/account/totp",
    "/api/v1/account/devices",
    "/api/v1/account/notifications",
    "/api/v1/account/passkeys",
    "/api/v1/account/switch-to-email",
    "/api/v1/account/password",
    "/api/v1/drift/",
    "/api/v1/klientfeil",
    "/api/v1/webhooks/",
)
_FORBIDDEN_SUFFIXES = (
    "/agent-keys",
    "/integrasjonsnokler",
    "/webhooks",
    "/roter",
    "/kalender",
    "/delingslenker",
    "/utsendelse/epost/send",
    "/invitations",
    "/send-again",
    "/ki/backend",
)


@dataclass(frozen=True)
class PendingIdempotency:
    """Handle carried on ``request.state`` from claim to response capture."""

    record_id: int
    sessions: async_sessionmaker[AsyncSession]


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


def _is_forbidden_path(path: str) -> bool:
    normalized = path.rstrip("/")
    return normalized.startswith(_FORBIDDEN_PREFIXES) or normalized.endswith(_FORBIDDEN_SUFFIXES)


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
    content_type = (request.headers.get("content-type") or "").lower()
    if content_type.startswith("multipart/") or _is_forbidden_path(path):
        raise IdempotencyNotSupportedError(
            "Idempotency-Key støttes ikke for filopplastinger eller "
            "endepunkter som utsteder hemmeligheter."
        )

    body = await request.body()
    fingerprint = _request_fingerprint(method, path, request.url.query, body)
    sessions = _session_factory(request)
    now = utc_now()

    for _attempt in range(2):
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
                stale_lock = (
                    existing.state == "in_progress"
                    and now - as_utc(existing.created_at) >= STALE_LOCK_AFTER
                )
                if expired or stale_lock:
                    await store.delete(existing)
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
            request.state.idempotency_pending = PendingIdempotency(
                record_id=record.id,
                sessions=sessions,
            )
            return

    raise IdempotencyInProgressError(
        "En identisk forespørsel med denne Idempotency-Key behandles fortsatt. "
        "Vent litt og prøv igjen."
    )


async def _delete_claim(pending: PendingIdempotency) -> None:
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


async def idempotency_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Persist 2xx responses for claimed ``Idempotency-Key`` requests and clean up errors."""
    try:
        response = await call_next(request)
    except BaseException:
        pending = getattr(request.state, "idempotency_pending", None)
        if isinstance(pending, PendingIdempotency):
            import asyncio

            await asyncio.shield(_delete_claim(pending))
        raise

    pending = getattr(request.state, "idempotency_pending", None)
    if not isinstance(pending, PendingIdempotency):
        return response

    if not (200 <= response.status_code < 300):
        await _delete_claim(pending)
        return response

    content_type = response.headers.get("content-type")
    if content_type and "text/event-stream" in content_type.lower():
        # Streaming SSE responses (e.g. KI chat) are never buffered for replay.
        await _delete_claim(pending)
        return response

    try:
        chunks: list[bytes] = []
        total = 0
        too_large = False
        body_iterator = getattr(response, "body_iterator", None)
        if body_iterator is not None:
            it = body_iterator.__aiter__()
            async for chunk in it:
                piece = chunk if isinstance(chunk, bytes) else bytes(chunk)
                total += len(piece)
                chunks.append(piece)
                if total > MAX_CACHED_BODY_BYTES:
                    too_large = True
                    break
            if too_large:
                await _delete_claim(pending)

                async def _passthrough() -> AsyncIterator[bytes]:
                    for buffered in chunks:
                        yield buffered
                    chunks.clear()
                    async for rest in it:
                        yield rest if isinstance(rest, bytes) else bytes(rest)

                streamed = StreamingResponse(
                    _passthrough(),
                    status_code=response.status_code,
                    background=response.background,
                )
                existing_lower = {k.decode("latin-1").lower() for k, _ in streamed.raw_headers}
                for k, v in response.raw_headers:
                    name = k.decode("latin-1").lower()
                    if name == "content-length":
                        continue
                    if name == "content-type" and "content-type" in existing_lower:
                        continue
                    streamed.raw_headers.append((k, v))
                return streamed
            raw_body = b"".join(chunks)
        else:
            raw_body = bytes(getattr(response, "body", b""))
            too_large = len(raw_body) > MAX_CACHED_BODY_BYTES
    except BaseException:
        # Post-header commit / background / streaming error or cancellation
        # surfaced through body_iterator: release the claim so the key is not
        # wedged for 2 minutes.
        import asyncio

        await asyncio.shield(_delete_claim(pending))
        raise

    if too_large:
        await _delete_claim(pending)
    else:
        await _complete_claim(
            pending,
            status_code=response.status_code,
            content_type=content_type,
            location=response.headers.get("location"),
            body=raw_body,
        )

    # Rebuild the response with the buffered bytes, preserving every header/cookie
    # verbatim without duplicating Content-Length or Content-Type.
    rebuilt = Response(
        content=raw_body,
        status_code=response.status_code,
        background=response.background,
    )
    existing_lower = {k.decode("latin-1").lower() for k, _ in rebuilt.raw_headers}
    for k, v in response.raw_headers:
        name = k.decode("latin-1").lower()
        if name == "content-length":
            continue
        if name == "content-type" and "content-type" in existing_lower:
            continue
        rebuilt.raw_headers.append((k, v))
    return rebuilt


async def purge_for_actor(
    db: AsyncSession, *, actor_key: str, company_scope: int | None = None
) -> int:
    """Drop cached idempotency responses when a member's access or role changes."""
    stmt = delete(IdempotencyRecord).where(IdempotencyRecord.actor_key == actor_key)
    if company_scope is not None:
        stmt = stmt.where(IdempotencyRecord.company_scope == company_scope)
    result = await db.execute(stmt.execution_options(synchronize_session=False))
    return int(getattr(result, "rowcount", 0) or 0)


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
