"""Idempotency support for state-changing Remote MCP tools (``idempotency_key``).

Reuses the existing :class:`~myntos.domain.identity.models.IdempotencyRecord` table
(zero schema migration) scoped strictly to ``(company_id, user_id, tool_name)``:

- ``actor_key = f"user:{user_id}"`` so access-token rotation or re-auth for the
  same user in the same company still deduplicates, and ``purge_for_user`` /
  ``purge_for_company`` / ``prune_expired`` clean up MCP rows automatically.
- ``company_scope = company_id``
- ``method = "MCP"``
- ``path = f"mcp:{tool_name}"``

Claims are inserted inside a savepoint (``db.begin_nested()``) **before** the
domain write executes:
- On PostgreSQL (READ COMMITTED), a concurrent caller with the same key waits on
  the unique index until the first transaction commits, then catches
  ``IntegrityError``, re-queries the committed ``completed`` record, verifies
  ``request_hash``, and replays the exact original payload (or returns
  ``idempotency_conflict`` if the canonical payload differed).
- If the domain write raises a validation/business error, the savepoint rolls
  back both the domain write and the ``IdempotencyRecord`` claim so failed calls
  never poison a key.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.idempotency import _VALID_KEY, IDEMPOTENCY_TTL, STALE_LOCK_AFTER
from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity.errors import InvalidIdempotencyKeyError
from myntos.domain.identity.models import IdempotencyRecord

MCP_IDEMPOTENCY_METHOD = "MCP"
_MAX_CONCURRENCY_RETRIES = 6
_SQLITE_LOCK_BACKOFF_SECONDS = 0.02

_INVALID_KEY_DETAIL = (
    "idempotency_key må være 1-128 synlige ASCII-tegn uten mellomrom (for eksempel en UUID)."
)
_CONFLICT_DETAIL = (
    "Denne idempotency_key er allerede brukt med et annet innhold. "
    "Bruk en ny nøkkel for en ny registrering."
)
_IN_PROGRESS_DETAIL = (
    "En forespørsel med denne idempotency_key behandles fortsatt. Vent litt og prøv igjen."
)


def validate_mcp_idempotency_key(raw: Any) -> str | None:
    """Validate an optional MCP ``idempotency_key`` argument.

    Returns ``None`` when omitted (``None``). Rejects non-strings, blank strings,
    whitespace, non-ASCII characters, or keys longer than 128 characters.
    """
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise InvalidIdempotencyKeyError(_INVALID_KEY_DETAIL)
    cleaned = raw.strip()
    if not cleaned or not _VALID_KEY.match(cleaned):
        raise InvalidIdempotencyKeyError(_INVALID_KEY_DETAIL)
    return cleaned


def canonical_decimal(value: Decimal) -> str:
    """Render a finite ``Decimal`` canonically without trailing zeros or exponent."""
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def canonical_mcp_request_hash(canonical_request: dict[str, Any]) -> str:
    """Return the SHA-256 hex digest of a normalized MCP tool input dict."""
    encoded = json.dumps(
        canonical_request,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _is_sqlite_locked_error(exc: OperationalError) -> bool:
    msg = str(exc).lower()
    return "database is locked" in msg or "database table is locked" in msg


def _parse_saved_payload(raw_body: bytes | None) -> dict[str, Any] | None:
    if not raw_body:
        return None
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def run_idempotent_mcp_tool(
    db: AsyncSession,
    *,
    company_id: int,
    user_id: int,
    tool_name: str,
    raw_idempotency_key: Any,
    canonical_request: dict[str, Any],
    execute: Callable[[], Awaitable[dict[str, Any]]],
    ok_fn: Callable[..., dict[str, Any]],
    err_fn: Callable[[str, str], dict[str, Any]],
    meta: dict[str, Any] | None = None,
    refresh_objects: Sequence[object] = (),
) -> dict[str, Any]:
    """Run an MCP write tool with optional ``idempotency_key`` deduplication."""
    try:
        key = validate_mcp_idempotency_key(raw_idempotency_key)
    except InvalidIdempotencyKeyError as exc:
        return err_fn(str(exc), "invalid_idempotency_key")

    if key is None:
        payload = await execute()
        return ok_fn(payload, meta=meta)

    actor_key = f"user:{user_id}"
    path = f"mcp:{tool_name}"
    request_hash = canonical_mcp_request_hash(canonical_request)
    rolled_back = False

    for attempt in range(_MAX_CONCURRENCY_RETRIES):
        now = utc_now()
        existing = await db.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.actor_key == actor_key,
                IdempotencyRecord.company_scope == company_id,
                IdempotencyRecord.method == MCP_IDEMPOTENCY_METHOD,
                IdempotencyRecord.path == path,
                IdempotencyRecord.idempotency_key == key,
            )
            .execution_options(populate_existing=True)
        )

        replace_existing: IdempotencyRecord | None = None
        if existing is not None:
            expired = as_utc(existing.expires_at) <= now
            stale_lock = (
                existing.state == "in_progress"
                and (now - as_utc(existing.created_at)) >= STALE_LOCK_AFTER
            )
            if expired or stale_lock:
                replace_existing = existing
            else:
                if existing.request_hash != request_hash:
                    return err_fn(_CONFLICT_DETAIL, "idempotency_conflict")
                if existing.state == "in_progress":
                    return err_fn(_IN_PROGRESS_DETAIL, "idempotency_in_progress")
                saved_payload = _parse_saved_payload(existing.response_body)
                if saved_payload is not None:
                    return ok_fn({**saved_payload, "idempotency_replayed": True}, meta=meta)
                replace_existing = existing

        if rolled_back and refresh_objects:
            for obj in refresh_objects:
                state = sa_inspect(obj)
                if state is not None and state.expired:
                    await db.refresh(obj)
            rolled_back = False

        record_claimed = False
        try:
            async with db.begin_nested():
                if replace_existing is not None:
                    await db.delete(replace_existing)
                    await db.flush()
                record = IdempotencyRecord(
                    actor_key=actor_key,
                    company_scope=company_id,
                    method=MCP_IDEMPOTENCY_METHOD,
                    path=path,
                    idempotency_key=key,
                    request_hash=request_hash,
                    state="in_progress",
                    created_at=now,
                    expires_at=now + IDEMPOTENCY_TTL,
                )
                db.add(record)
                await db.flush()
                record_claimed = True

                payload = await execute()
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                record.state = "completed"
                record.status_code = 200
                record.content_type = "application/json"
                record.response_body = encoded
                await db.flush()
                return ok_fn(payload, meta=meta)
        except IntegrityError:
            if record_claimed:
                raise
            # Another concurrent caller inserted the unique idempotency key first.
            # Roll back our read snapshot so the next query sees its committed outcome.
            await db.rollback()
            rolled_back = True
            continue
        except OperationalError as exc:
            if not _is_sqlite_locked_error(exc) or attempt + 1 >= _MAX_CONCURRENCY_RETRIES:
                raise
            # SQLite raises immediately when two sessions upgrade read->write simultaneously;
            # releasing our read lock lets the winning writer commit before we re-query.
            await db.rollback()
            rolled_back = True
            await asyncio.sleep(_SQLITE_LOCK_BACKOFF_SECONDS * (attempt + 1))
            continue

    return err_fn(_IN_PROGRESS_DETAIL, "idempotency_in_progress")
