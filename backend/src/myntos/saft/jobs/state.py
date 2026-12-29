"""Shared state, exceptions, constants, and database helpers for SAF-T background import jobs."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.core.clock import utc_now
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.saft import intake
from myntos.saft.models import FileKind, ImportStatus, SaftImport, SaftImportFile
from myntos.storage.working import WorkingStore

logger = logging.getLogger("myntos.saft.jobs")

Sessions = async_sessionmaker[AsyncSession]

#: How long uploaded files are kept when nothing is done with them. Long enough
#: for an accountant to be asked and to answer; short enough that a file
#: somebody forgot does not stay with us. Counted from the upload, as the
#: working store's own lifecycle rule counts (myntos.storage.working), so the
#: two can never disagree about whether a file should still be there.
FILE_LIFETIME = timedelta(days=14)

#: How old an object no row points at must be before the sweep deletes it.
#: A file is stored before the row that names it is committed, so a younger
#: one may be an upload still under way.
_ORPHAN_GRACE = timedelta(hours=1)

#: The imports this process is working on now. See the package docstring.
_running: set[int] = set()

#: Transient per-year progress updated while a database transaction is open,
#: avoiding nested write transactions (which lock SQLite and tie up extra
#: pool connections on PostgreSQL). Cleared on finish and in job ``finally``.
_live_progress: dict[int, tuple[str, int, int]] = {}

#: The tasks :func:`resume` started, held so they are not collected mid-run.
_resumed: set[asyncio.Task[None]] = set()

_ACTIVE = (ImportStatus.READING.value, ImportStatus.POSTING.value)

#: The imports whose files are let go after FILE_LIFETIME: not being worked
#: on, and either never posted or posted with documents still to keep.
_SETTLED = (ImportStatus.READY.value, ImportStatus.FAILED.value, ImportStatus.POSTED.value)

#: ``error_code`` of a posted import whose export's documents were not all
#: kept. Posting it again keeps the rest.
DOCUMENTS_NOT_KEPT = "documents_not_kept"


class ImportNotFoundError(LedgerError):
    """No such import in these books (another company's is not found either)."""


class ImportedDocumentNotFoundError(LedgerError):
    """No document kept from an export in these books by that id (another company's neither)."""


class ImportBusyError(LedgerError):
    """The import is being read or posted, or another one is being posted."""


class ImportNotPostableError(LedgerError):
    """The review has a finding that stops it, or there is nothing to post."""


def _pkg_file_lifetime() -> timedelta:
    """Resolve ``FILE_LIFETIME`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.saft.jobs")
    value = getattr(pkg, "FILE_LIFETIME", FILE_LIFETIME)
    return value if isinstance(value, timedelta) else FILE_LIFETIME


def _let_go(*where: Any) -> Any:
    """The update that empties files: neither the stored copy nor an old in-database one."""
    return (
        update(SaftImportFile)
        .where(*where, _kept())
        .values(content=None, storage_key=None)
        .execution_options(synchronize_session=False)
    )


def _kept() -> Any:
    return SaftImportFile.storage_key.is_not(None) | SaftImportFile.content.is_not(None)


def _aware(value: datetime) -> datetime:
    # SQLite hands back naive datetimes for timezone-aware columns.
    return value if value.tzinfo is not None else value.replace(tzinfo=utc_now().tzinfo)


async def _keys(db: AsyncSession, *where: Any) -> list[str]:
    return [
        key
        for key in await db.scalars(select(SaftImportFile.storage_key).where(*where))
        if key is not None
    ]


async def forget(working: WorkingStore, keys: Sequence[str]) -> None:
    """Delete stored files no row points at any more; what fails here, :func:`sweep` deletes."""
    await intake.forget(working, keys)


def _set_live_progress(import_pk: int, step: str, done: int, total: int) -> None:
    """Update in-memory per-year progress while a job holds its main DB transaction."""
    _live_progress[import_pk] = (step, done, total)


def live_progress(job: SaftImport) -> tuple[str | None, int, int]:
    """Current ``(step, done, total)`` for ``job``, preferring live in-flight state."""
    current = _live_progress.get(job.id)
    if current is not None:
        return current
    return job.step, job.done, job.total


async def _progress(
    sessions: Sessions, import_pk: int, step: str, done: int, total: int | None = None
) -> None:
    """Say how far the work has come, in a transaction of its own so the page sees it now."""
    _live_progress.pop(import_pk, None)
    values: dict[str, Any] = {"step": step, "done": done, "updated_at": utc_now()}
    if total is not None:
        values["total"] = total
    async with sessions() as db:
        await db.execute(update(SaftImport).where(SaftImport.id == import_pk).values(**values))
        await db.commit()


async def _finish(sessions: Sessions, import_pk: int, **values: Any) -> None:
    _live_progress.pop(import_pk, None)
    async with sessions() as db:
        await db.execute(
            update(SaftImport)
            .where(SaftImport.id == import_pk)
            .values(updated_at=utc_now(), **values)
        )
        await db.commit()


async def _empty_files(sessions: Sessions, working: WorkingStore, import_pk: int) -> None:
    async with sessions() as db:
        keys = await _keys(db, SaftImportFile.import_id == import_pk)
        await db.execute(_let_go(SaftImportFile.import_id == import_pk))
        await db.commit()
    await forget(working, keys)


async def _company(db: AsyncSession, job: SaftImport) -> Company:
    # By the id on the import's own row, which a company-checked request wrote;
    # nothing a caller sends reaches this lookup (docs/company-isolation.md).
    company = await db.scalar(
        select(Company).where(Company.id == job.company_id, Company.closed_at.is_(None))
    )
    if company is None:
        raise ImportNotFoundError("finner ikke selskapet innlesingen gjelder")
    return company


async def _files(
    sessions: Sessions, import_pk: int, kind: FileKind = FileKind.READ
) -> list[tuple[int, str, str | None]]:
    """The import's files of ``kind`` in upload order: id, name and where the stored copy is."""
    async with sessions() as db:
        return list(
            (
                await db.execute(
                    select(SaftImportFile.id, SaftImportFile.filename, SaftImportFile.storage_key)
                    .where(SaftImportFile.import_id == import_pk, SaftImportFile.kind == kind.value)
                    .order_by(SaftImportFile.position)
                )
            ).tuples()
        )


def _gone() -> str:
    return f"filene ble slettet etter {_pkg_file_lifetime().days} dager. Last dem opp på nytt"


async def _legacy_content(sessions: Sessions, file_pk: int) -> bytes | None:
    """A file kept in the database, as uploads were before the working store."""
    async with sessions() as db:
        content: bytes | None = await db.scalar(
            select(SaftImportFile.content).where(SaftImportFile.id == file_pk)
        )
        return content


async def _load(sessions: Sessions, import_pk: int) -> SaftImport | None:
    async with sessions() as db:
        job: SaftImport | None = await db.scalar(
            select(SaftImport).where(SaftImport.id == import_pk)
        )
        return job


async def _may(db: AsyncSession, job: SaftImport, permission: Permission) -> bool:
    """Whether the person who asked for the post still holds ``permission`` in these books."""
    if job.posted_by_user_id is None:
        return False
    role = await db.scalar(
        select(CompanyMembership.role).where(
            CompanyMembership.company_id == job.company_id,
            CompanyMembership.user_id == job.posted_by_user_id,
        )
    )
    return role is not None and has_permission(role, permission)
