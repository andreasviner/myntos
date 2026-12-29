"""Shared Altinn in-flight reservation markers and post-commit blob cleanup helpers.

All markers encode a UTC epoch timestamp inside existing string columns
(``altinn_instance_id`` for MVA/Skattemelding; ``error`` for Årsregnskap signing)
so stale crashes auto-recover after :data:`STALE_INFLIGHT_ALTINN_TIMEOUT` without
adding database columns or migrations.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import Storage
from myntos.core.clock import as_utc, utc_now
from myntos.db.session import run_uninterruptible as run_uninterruptible

logger = logging.getLogger("myntos.api.v1.altinn_inflight")

PENDING_ALTINN_INSTANCE_MARKER = "pending"
_PENDING_ALTINN_INSTANCE_PREFIX = f"{PENDING_ALTINN_INSTANCE_MARKER}:"
STALE_INFLIGHT_ALTINN_TIMEOUT = timedelta(minutes=10)

SIGNING_INFLIGHT_PREFIX = "__signing_inflight__:"

STALE_PENDING_ERROR_NB = "Tidligere innsendingsforsøk ble avbrutt før Altinn-instans ble opprettet."
UNSUBMITTED_INSTANCE_ERROR_NB = "Altinn-instansen ble opprettet, men aldri sendt inn."
STALE_PREPARE_ERROR_NB = "Tidligere klargjøring ble avbrutt før Altinn-instans ble opprettet."
SIGNING_INFLIGHT_CONFLICT_NB = (
    "Signering av denne innsendingen pågår allerede. Vent litt eller oppdater status fra Altinn."
)


def make_pending_instance_marker(*, now: datetime | None = None) -> str:
    """Return a timestamped in-flight marker that fits ``String(80)``."""
    ts = int(as_utc(now or utc_now()).timestamp())
    return f"{_PENDING_ALTINN_INSTANCE_PREFIX}{ts}"


def is_pending_instance_marker(value: str | None) -> bool:
    """Whether ``value`` is a bare or timestamped in-flight Altinn instance marker."""
    return value == PENDING_ALTINN_INSTANCE_MARKER or (
        value is not None and value.startswith(_PENDING_ALTINN_INSTANCE_PREFIX)
    )


def _parse_epoch_suffix(value: str, prefix: str) -> datetime | None:
    raw = value.removeprefix(prefix)
    try:
        return datetime.fromtimestamp(int(raw), tz=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def is_stale_pending_instance_marker(
    value: str | None,
    *,
    fallback_started_at: datetime | None = None,
    now: datetime | None = None,
) -> bool:
    """Whether ``value`` is an orphaned in-flight marker past the recovery TTL."""
    if not is_pending_instance_marker(value):
        return False
    current = as_utc(now or utc_now())
    if value is not None and value.startswith(_PENDING_ALTINN_INSTANCE_PREFIX):
        started = _parse_epoch_suffix(value, _PENDING_ALTINN_INSTANCE_PREFIX)
        if started is None:
            return True
        return (current - started) >= STALE_INFLIGHT_ALTINN_TIMEOUT
    if fallback_started_at is not None:
        return (current - as_utc(fallback_started_at)) >= STALE_INFLIGHT_ALTINN_TIMEOUT
    return False


def make_signing_inflight_marker(*, now: datetime | None = None) -> str:
    """Return a timestamped signing lock marker stored in ``AarsregnskapFiling.error``."""
    ts = int(as_utc(now or utc_now()).timestamp())
    return f"{SIGNING_INFLIGHT_PREFIX}{ts}"


def is_signing_inflight_marker(value: str | None) -> bool:
    """Whether ``value`` is an internal in-flight signing marker."""
    return value is not None and value.startswith(SIGNING_INFLIGHT_PREFIX)


def is_active_signing_inflight_marker(
    value: str | None,
    *,
    now: datetime | None = None,
) -> bool:
    """Whether ``value`` is a live (non-stale) in-flight signing reservation."""
    if value is None or not value.startswith(SIGNING_INFLIGHT_PREFIX):
        return False
    started = _parse_epoch_suffix(value, SIGNING_INFLIGHT_PREFIX)
    if started is None:
        return False
    return (as_utc(now or utc_now()) - started) < STALE_INFLIGHT_ALTINN_TIMEOUT


async def _delete_orphan_keys(
    storage: Storage,
    keys: list[str],
    *,
    context: str,
) -> None:
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:
            logger.warning("Failed to delete orphaned blob %s (%s)", key, context, exc_info=True)


async def delete_orphan_blobs(
    storage: Storage,
    keys: Iterable[str],
    *,
    context: str,
) -> None:
    """Best-effort deletion of pre-uploaded blobs outside any DB transaction/lock.

    Runs inside :func:`run_uninterruptible` so caller cancellation (e.g. client
    disconnect during an ``except BaseException`` abort handler) cannot leave
    orphaned blobs behind in object storage.
    """
    key_list = list(keys)
    if not key_list:
        return
    await run_uninterruptible(_delete_orphan_keys(storage, key_list, context=context))


async def rollback_and_delete_orphan_blobs(
    db: AsyncSession,
    storage: Storage,
    keys: Iterable[str],
    *,
    context: str,
) -> None:
    """Roll back an active root transaction, then delete orphaned blobs uninterruptibly.

    Mirrors :func:`myntos.domain.bilag.service.cleanup_orphan_blobs`: both the
    DB rollback and subsequent object-storage deletions complete inside a single
    :func:`run_uninterruptible` block so client disconnect or repeated task
    cancellation cannot leave a transaction open or orphan blobs behind in R2.
    """
    key_list = list(keys)

    async def _cleanup() -> None:
        try:
            if db.in_transaction() and not db.in_nested_transaction():
                await db.rollback()
        except Exception:
            logger.warning(
                "Failed to roll back DB transaction before orphan cleanup (%s)",
                context,
                exc_info=True,
            )
        if key_list:
            await _delete_orphan_keys(storage, key_list, context=context)

    await run_uninterruptible(_cleanup())
