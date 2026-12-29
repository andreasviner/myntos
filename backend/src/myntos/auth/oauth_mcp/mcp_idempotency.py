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
import math
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.idempotency import _VALID_KEY, IDEMPOTENCY_TTL, STALE_LOCK_AFTER
from myntos.core.clock import as_utc, utc_now
from myntos.db.session import run_uninterruptible
from myntos.domain.identity.errors import InvalidIdempotencyKeyError
from myntos.domain.identity.models import IdempotencyRecord

MCP_IDEMPOTENCY_METHOD = "MCP"
_MAX_CONCURRENCY_RETRIES = 6
_SQLITE_LOCK_BACKOFF_SECONDS = 0.02
_MAX_DECIMAL_STR_LEN = 64
_MAX_DECIMAL_EXPONENT = 20
_MAX_INT_STR_LEN = 32
_MIN_INT64 = -(1 << 63)
_MAX_INT64 = (1 << 63) - 1
MAX_PG_INT32 = 2_147_483_647
_MIN_MCP_YEAR = 1900
_MAX_MCP_YEAR = 2100


def reject_nonstandard_json_constant(token: str) -> Any:
    """Reject ``NaN``, ``Infinity``, and ``-Infinity`` when parsing JSON."""
    raise ValueError(f"ugyldig JSON-konstant: {token}")


def parse_mcp_decimal_arg(raw: Any, field: str) -> Decimal:
    """Parse a bounded finite ``Decimal`` MCP argument, preventing exponent OOM/DoS."""
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"{field} må være et desimaltall")
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise ValueError(f"{field} må være et gyldig desimaltall")
    elif isinstance(raw, int):
        if raw.bit_length() > 80:
            raise ValueError(f"{field} er utenfor gyldig område")
    elif not isinstance(raw, (str, Decimal)):
        raise ValueError(f"{field} må være et gyldig desimaltall")
    text = str(raw).strip()
    if not text or len(text) > _MAX_DECIMAL_STR_LEN:
        raise ValueError(f"{field} må være et gyldig desimaltall")
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} må være et gyldig desimaltall") from exc
    if not value.is_finite() or abs(value.adjusted()) > _MAX_DECIMAL_EXPONENT:
        raise ValueError(f"{field} er utenfor gyldig område")
    return value


def parse_mcp_int_arg(
    raw: Any,
    field: str,
    *,
    min_value: int = _MIN_INT64,
    max_value: int = _MAX_INT64,
) -> int:
    """Parse a bounded integer MCP argument, rejecting bools, floats, Infinity, and huge ints."""
    if isinstance(raw, (bool, float)):
        raise ValueError(f"{field} må være et heltall")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text or len(text) > _MAX_INT_STR_LEN:
            raise ValueError(f"{field} må være et heltall")
        try:
            value = int(text)
        except ValueError as exc:
            raise ValueError(f"{field} må være et heltall") from exc
    else:
        raise ValueError(f"{field} må være et heltall")
    if value < min_value or value > max_value:
        raise ValueError(f"{field} er utenfor gyldig område ({min_value}-{max_value})")
    return value


def parse_mcp_year_arg(
    raw: Any,
    *,
    default: int,
    min_value: int = _MIN_MCP_YEAR,
    max_value: int = _MAX_MCP_YEAR,
) -> int:
    """Parse an optional MCP calendar/financial year bounded to ``[min_value, max_value]``."""
    if raw is None or raw == "":
        return default
    return parse_mcp_int_arg(raw, "year", min_value=min_value, max_value=max_value)


def parse_mcp_bool_arg(raw: Any, field: str, *, default: bool) -> bool:
    """Parse an optional boolean MCP argument strictly, rejecting strings like ``"false"``."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise ValueError(f"{field} må være true eller false")


def parse_mcp_limit_arg(raw: Any, *, default: int, maximum: int) -> int:
    """Parse an optional MCP pagination limit safely and clamp to ``[1, maximum]``."""
    if raw is None or raw == "":
        return default
    value = parse_mcp_int_arg(raw, "limit")
    return min(max(value, 1), maximum)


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
    """Render a bounded finite ``Decimal`` canonically without trailing zeros or exponent."""
    if not value.is_finite() or abs(value.adjusted()) > _MAX_DECIMAL_EXPONENT:
        raise ValueError("desimaltallet er utenfor gyldig område")
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    if abs(normalized.adjusted()) > _MAX_DECIMAL_EXPONENT:
        raise ValueError("desimaltallet er utenfor gyldig område")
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
        parsed = json.loads(
            raw_body.decode("utf-8"),
            parse_constant=reject_nonstandard_json_constant,
        )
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
    commit_claim_before_execute: bool = False,
    on_rollback: Callable[[], Coroutine[Any, Any, None]] | None = None,
) -> dict[str, Any]:
    """Run an MCP write tool with optional ``idempotency_key`` deduplication.

    When ``commit_claim_before_execute=True`` (for tools that perform external
    object-storage, subprocess, or HTTP I/O inside ``execute``), the
    ``in_progress`` claim is committed in its own short transaction before
    calling ``execute()`` outside any savepoint so ``release_db_before_io(db)``
    and rollback-before-orphan-blob cleanup work cleanly; finalization and
    failure cleanup both run inside :func:`run_uninterruptible`. When
    ``on_rollback`` is provided alongside ``commit_claim_before_execute=True``,
    it runs inside :func:`run_uninterruptible` only if execution or commit
    fails before the DB transaction commits (never deleting committed blobs).
    """
    try:
        key = validate_mcp_idempotency_key(raw_idempotency_key)
    except InvalidIdempotencyKeyError as exc:
        return err_fn(str(exc), "invalid_idempotency_key")

    if key is None:
        if commit_claim_before_execute and on_rollback is not None:
            committed = False
            try:
                payload = await execute()

                async def _commit_unkeyed() -> None:
                    nonlocal committed
                    await db.commit()
                    committed = True

                await run_uninterruptible(_commit_unkeyed())
                return ok_fn(payload, meta=meta)
            except BaseException:
                if not committed:
                    try:
                        await run_uninterruptible(db.rollback())
                    finally:
                        await run_uninterruptible(on_rollback())
                raise
        payload = await execute()
        return ok_fn(payload, meta=meta)

    actor_key = f"user:{user_id}"
    path = f"mcp:{tool_name}"
    request_hash = canonical_mcp_request_hash(canonical_request)
    rolled_back = False

    async def _finalize_committed_claim(record_id: int, payload: dict[str, Any]) -> bool:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        claimed_row = await db.scalar(
            select(IdempotencyRecord)
            .where(IdempotencyRecord.id == record_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if claimed_row is None or claimed_row.state != "in_progress":
            # Claim was evicted (e.g. stale-lock takeover or company/user purge);
            # abort without committing duplicate rows.
            await db.rollback()
            return False
        claimed_row.state = "completed"
        claimed_row.status_code = 200
        claimed_row.content_type = "application/json"
        claimed_row.response_body = encoded
        await db.commit()
        return True

    async def _release_committed_claim(record_id: int) -> None:
        await db.rollback()
        await db.execute(
            delete(IdempotencyRecord).where(
                IdempotencyRecord.id == record_id,
                IdempotencyRecord.state == "in_progress",
            )
        )
        await db.commit()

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
        replace_mode: Literal["expired", "stale_lock", "corrupt"] | None = None
        if existing is not None:
            expired = as_utc(existing.expires_at) <= now
            stale_lock = (
                existing.state == "in_progress"
                and (now - as_utc(existing.created_at)) >= STALE_LOCK_AFTER
            )
            if expired:
                replace_existing = existing
                replace_mode = "expired"
            elif stale_lock:
                replace_existing = existing
                replace_mode = "stale_lock"
            else:
                if existing.request_hash != request_hash:
                    return err_fn(_CONFLICT_DETAIL, "idempotency_conflict")
                if existing.state == "in_progress":
                    return err_fn(_IN_PROGRESS_DETAIL, "idempotency_in_progress")
                saved_payload = _parse_saved_payload(existing.response_body)
                if saved_payload is not None:
                    return ok_fn({**saved_payload, "idempotency_replayed": True}, meta=meta)
                replace_existing = existing
                replace_mode = "corrupt"

        def _conditional_delete_stmt(
            target: IdempotencyRecord,
            mode: Literal["expired", "stale_lock", "corrupt"] | None,
            cutoff: Any,
        ) -> Any:
            stmt = delete(IdempotencyRecord).where(IdempotencyRecord.id == target.id)
            if mode == "expired":
                return stmt.where(IdempotencyRecord.expires_at <= cutoff)
            if mode == "stale_lock":
                # Preserve a row that another worker just transitioned to "completed"
                # or refreshed so the following INSERT hits IntegrityError and replays cleanly.
                return stmt.where(
                    IdempotencyRecord.state == "in_progress",
                    IdempotencyRecord.created_at <= cutoff - STALE_LOCK_AFTER,
                )
            return stmt.where(IdempotencyRecord.state == "completed")

        if rolled_back and refresh_objects:
            for obj in refresh_objects:
                state = sa_inspect(obj)
                if state is not None and state.expired:
                    await db.refresh(obj)
            rolled_back = False

        if commit_claim_before_execute:
            record_id: int | None = None
            try:
                if replace_existing is not None:
                    await db.execute(
                        _conditional_delete_stmt(
                            replace_existing, replace_mode, now
                        ).execution_options(synchronize_session=False)
                    )
                    db.expunge(replace_existing)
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
                record_id = record.id
                await db.commit()
            except IntegrityError:
                await db.rollback()
                rolled_back = True
                continue
            except OperationalError as exc:
                if not _is_sqlite_locked_error(exc) or attempt + 1 >= _MAX_CONCURRENCY_RETRIES:
                    raise
                await db.rollback()
                rolled_back = True
                await asyncio.sleep(_SQLITE_LOCK_BACKOFF_SECONDS * (attempt + 1))
                continue

            finalized = False
            try:
                payload = await execute()
                if record_id is not None:

                    async def _finish(claimed_id: int, out_payload: dict[str, Any]) -> None:
                        nonlocal finalized
                        finalized = await _finalize_committed_claim(claimed_id, out_payload)

                    await run_uninterruptible(_finish(record_id, payload))
                    if not finalized:
                        if on_rollback is not None:
                            await run_uninterruptible(on_rollback())
                        rolled_back = True
                        continue
                return ok_fn(payload, meta=meta)
            except BaseException:
                if not finalized:
                    try:
                        if record_id is not None:
                            await run_uninterruptible(_release_committed_claim(record_id))
                    finally:
                        if on_rollback is not None:
                            await run_uninterruptible(on_rollback())
                raise

        record_claimed = False
        try:
            async with db.begin_nested():
                if replace_existing is not None:
                    await db.execute(
                        _conditional_delete_stmt(
                            replace_existing, replace_mode, now
                        ).execution_options(synchronize_session=False)
                    )
                    db.expunge(replace_existing)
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
            if (
                record_claimed
                or not _is_sqlite_locked_error(exc)
                or attempt + 1 >= _MAX_CONCURRENCY_RETRIES
            ):
                raise
            # SQLite raises immediately when two sessions upgrade read->write simultaneously;
            # releasing our read lock lets the winning writer commit before we re-query.
            await db.rollback()
            rolled_back = True
            await asyncio.sleep(_SQLITE_LOCK_BACKOFF_SECONDS * (attempt + 1))
            continue

    return err_fn(_IN_PROGRESS_DETAIL, "idempotency_in_progress")
