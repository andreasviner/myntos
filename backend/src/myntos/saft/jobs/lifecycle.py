"""Job lifecycle CRUD, posting guards, startup recovery, and daily working-store sweep."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.clock import utc_now
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.models import Account, Company
from myntos.saft import intake
from myntos.saft.mapping import serialize_mappings, validate_account_mappings
from myntos.saft.models import (
    SAFT_PURPOSES,
    ImportPurpose,
    ImportStatus,
    SaftImport,
    SaftImportFile,
)
from myntos.storage.base import DocumentStorage
from myntos.storage.working import WorkingStore

from .documents_worker import post_documents, read_documents
from .ledger_worker import post, read
from .state import (
    _ACTIVE,
    _ORPHAN_GRACE,
    _SETTLED,
    DOCUMENTS_NOT_KEPT,
    ImportBusyError,
    ImportNotFoundError,
    ImportNotPostableError,
    Sessions,
    _aware,
    _kept,
    _keys,
    _let_go,
    _pkg_file_lifetime,
    _resumed,
    _running,
    logger,
)


async def create(
    db: AsyncSession,
    *,
    company: Company,
    purpose: ImportPurpose,
    files: Sequence[intake.KeptFile],
    til: date | None,
    user_id: int | None,
    key_id: int | None,
    fra_aar: int | None = None,
) -> SaftImport:
    """Record the files ``intake`` stored and mark the import as being read. Reads nothing yet.

    The files were checked as they were stored (:mod:`myntos.saft.intake`):
    how many, how large, and that a ZIP had SAF-T files in it.
    """
    job = SaftImport(
        company_id=company.id,
        purpose=purpose.value,
        status=ImportStatus.READING.value,
        fra_aar=fra_aar,
        til=til,
        created_by_user_id=user_id,
        created_via_agent_key_id=key_id,
        step="Venter på å lese filene",
        done=0,
        total=len(files),
        files=[
            SaftImportFile(
                position=index,
                filename=file.filename[:255],
                size=file.size,
                storage_key=file.key,
                kind=file.kind.value,
            )
            for index, file in enumerate(files)
        ],
    )
    db.add(job)
    await db.flush()
    _running.add(job.id)
    return job


async def get(
    db: AsyncSession,
    *,
    company: Company,
    import_pk: int,
    purposes: Sequence[ImportPurpose] = SAFT_PURPOSES,
    for_update: bool = False,
) -> SaftImport:
    """One of ``company``'s imports, looked up with the company, never by id alone.

    Only of the kinds ``purposes`` names: the SAF-T routes and the documents'
    each see their own, so one cannot read, post or throw away the other's.
    """
    stmt = select(SaftImport).where(
        SaftImport.id == import_pk,
        SaftImport.company_id == company.id,
        SaftImport.purpose.in_([purpose.value for purpose in purposes]),
    )
    if for_update:
        stmt = stmt.with_for_update()
    job = await db.scalar(stmt)
    if job is None:
        raise ImportNotFoundError("finner ikke innlesingen")
    await _expire(db, [job])
    return job


async def list_for(
    db: AsyncSession,
    *,
    company: Company,
    purposes: Sequence[ImportPurpose] = SAFT_PURPOSES,
    limit: int = 20,
) -> list[SaftImport]:
    """The company's imports of the kinds ``purposes`` names, newest first."""
    jobs = list(
        await db.scalars(
            select(SaftImport)
            .where(
                SaftImport.company_id == company.id,
                SaftImport.purpose.in_([purpose.value for purpose in purposes]),
            )
            .order_by(SaftImport.id.desc())
            .limit(limit)
        )
    )
    await _expire(db, jobs)
    return jobs


async def _expire(db: AsyncSession, jobs: Sequence[SaftImport]) -> None:
    """Let go of the files of imports uploaded more than :data:`FILE_LIFETIME` ago.

    Done when the imports are read, as a waiting approval's files are: the next
    person to look is the first one it matters to. The objects themselves are
    deleted by :func:`sweep`, which also does this for imports nobody looks at.
    """
    cutoff = utc_now() - _pkg_file_lifetime()
    stale = [job.id for job in jobs if job.status in _SETTLED and _aware(job.created_at) < cutoff]
    if stale:
        await db.execute(_let_go(SaftImportFile.import_id.in_(stale)))


async def files_kept(db: AsyncSession, job: SaftImport) -> bool:
    """Whether the uploaded files are still here to be read or posted from."""
    found = await db.scalar(
        select(SaftImportFile.id).where(SaftImportFile.import_id == job.id, _kept()).limit(1)
    )
    return found is not None


def is_running(job: SaftImport) -> bool:
    return job.id in _running


def documents_in(review: dict[str, Any] | None) -> int:
    """How many files the review says the export's documents (and bilag attachments) will keep."""
    return sum(
        int(item.get("documents") or 0) + int(item.get("voucher_attachments") or 0)
        for item in (review or {}).get("archives") or []
    )


def postable(review: dict[str, Any] | None) -> bool:
    """Whether the review may be posted: books to post, or only the export's documents to keep.

    Documents alone when the books are already in Myntos (brought over before
    the documents were kept) and nothing in the review stops it. A ``feil``
    stops both: the documents are kept with the books they came with.
    """
    review = review or {}
    if review.get("postable"):
        return True
    findings = review.get("findings") or []
    return documents_in(review) > 0 and not any(item.get("severity") == "feil" for item in findings)


def documents_left(job: SaftImport) -> bool:
    """Whether a posted import still has documents to keep, posting it again."""
    return job.status == ImportStatus.POSTED.value and job.error_code == DOCUMENTS_NOT_KEPT


async def discard(
    db: AsyncSession,
    *,
    company: Company,
    import_pk: int,
    purposes: Sequence[ImportPurpose] = SAFT_PURPOSES,
) -> list[str]:
    """Throw an import away, files and all. Not one being worked on, and not a posted one.

    A posted import is the record of what was brought over and when; it stays,
    without its files. Returns the stored files' keys, for the caller to delete
    once this is committed (:func:`forget`): deleted first, a failed commit
    would leave an import whose files are gone.
    """
    job = await get(db, company=company, import_pk=import_pk, purposes=purposes, for_update=True)
    if job.status in _ACTIVE:
        raise ImportBusyError("innlesingen er i gang og kan ikke forkastes nå")
    if job.status == ImportStatus.POSTED.value:
        raise ImportBusyError("innlesingen er ført, og står som et spor av hva som ble hentet inn")
    keys = await _keys(db, SaftImportFile.import_id == job.id)
    await db.delete(job)
    await db.flush()
    return keys


async def start_mapping_update(
    db: AsyncSession,
    *,
    company: Company,
    import_pk: int,
    raw_entries: Sequence[tuple[str, str, str | None, bool | None]],
) -> SaftImport:
    """Validate and save explicit account mappings on a ready import, then re-read.

    Validates synchronously before changing ``status`` so invalid numbers,
    locked reskontro/VAT accounts, or deactivated targets answer 422 right away
    without discarding the existing review.
    """
    lifetime_days = _pkg_file_lifetime().days
    job = await get(db, company=company, import_pk=import_pk, for_update=True)
    if job.purpose != ImportPurpose.IMPORT.value:
        raise ImportNotPostableError("kontokobling gjelder bare ved import, ikke sammenligning")
    if job.status != ImportStatus.READY.value or job.review is None:
        raise ImportBusyError(
            "innlesingen er i gang og kan ikke endres nå"
            if job.status in _ACTIVE
            else "kontokobling kan bare endres før regnskapet føres"
        )
    if not await files_kept(db, job):
        raise ImportNotPostableError(
            f"filene ble slettet etter {lifetime_days} dager uten at noe ble ført. Last "
            "dem opp på nytt"
        )
    existing_accounts = {
        account.account_number: account
        for account in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    reviewed_sources = job.review.get("source_accounts")
    known_sources: dict[str, tuple[str | None, str | None]] | None = None
    if isinstance(reviewed_sources, list) and reviewed_sources:
        known_sources = {}
        for item in reviewed_sources:
            if isinstance(item, dict) and isinstance(item.get("source_id"), str):
                known_sources[item["source_id"]] = (
                    item.get("default_target")
                    if isinstance(item.get("default_target"), str)
                    else None,
                    item.get("locked_reason")
                    if isinstance(item.get("locked_reason"), str)
                    else None,
                )
    validated = validate_account_mappings(
        raw_entries,
        existing_accounts=existing_accounts,
        known_sources=known_sources,
        is_farm=landbruk.is_enabled(company),
    )
    job.account_mappings = serialize_mappings(validated)
    job.status = ImportStatus.READING.value
    job.error = None
    job.error_code = None
    job.step = "Oppdaterer gjennomgang med ny kontokobling"
    job.done = 0
    job.total = len(job.files)
    job.updated_at = utc_now()
    await db.flush()
    _running.add(job.id)
    return job


async def start_posting(
    db: AsyncSession,
    *,
    company: Company,
    import_pk: int,
    user_id: int,
    key_id: int | None,
    may_chart: bool,
    purposes: Sequence[ImportPurpose] = SAFT_PURPOSES,
) -> SaftImport:
    """Mark a reviewed import as being posted. :func:`post` does the posting.

    For documents (``vedlegg``) "posting" is putting them in the bilag archive,
    which :func:`post_documents` does; the same states and the same guards.
    """
    lifetime_days = _pkg_file_lifetime().days
    # Serialize concurrent posting starts on the same company before reading job state.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    job = await get(db, company=company, import_pk=import_pk, purposes=purposes, for_update=True)
    if job.purpose == ImportPurpose.SAMMENLIGNING.value:
        raise ImportNotPostableError("en sammenligning fører ingenting")
    if documents_left(job):
        # The books are posted; this keeps the documents the first try did not.
        if not await files_kept(db, job):
            raise ImportNotPostableError(
                f"eksporten ble slettet etter {lifetime_days} dager. Last den opp på nytt "
                "for å ta vare på resten av dokumentene"
            )
        return await _mark_posting(db, job, user_id=user_id, key_id=key_id)
    if job.status != ImportStatus.READY.value or job.review is None:
        raise ImportBusyError(
            "innlesingen er ikke klar til å føres"
            if job.status in _ACTIVE
            else "innlesingen kan ikke føres slik den står"
        )
    reviewed = (
        postable(job.review)
        if job.purpose == ImportPurpose.IMPORT.value
        else bool(job.review.get("postable"))
    )
    if not reviewed:
        raise ImportNotPostableError(
            "gjennomgangen har funn som stopper føringen, eller ingenting nytt å føre"
        )
    if job.review.get("accounts_to_add") and not may_chart:
        raise ImportNotPostableError(
            "filene fører på kontoer som ikke er i kontoplanen, og bare en administrator "
            "eller eier kan legge dem til. Be en av dem om å føre regnskapet fra filene"
        )
    # The same for avdelinger: setting them up is ledger:chart too, and the
    # post would add them (move.apply refuses it again, as the last word).
    if job.review.get("dimensions_to_add") and not may_chart:
        raise ImportNotPostableError(
            "filene fører på avdelinger eller produkter som ikke er satt opp, og bare en "
            "administrator eller eier kan legge dem til. Be en av dem om å føre regnskapet fra "
            "filene"
        )
    if not await files_kept(db, job):
        raise ImportNotPostableError(
            f"filene ble slettet etter {lifetime_days} dager uten at noe ble ført. Last "
            "dem opp på nytt"
        )
    return await _mark_posting(db, job, user_id=user_id, key_id=key_id)


async def _mark_posting(
    db: AsyncSession, job: SaftImport, *, user_id: int, key_id: int | None
) -> SaftImport:
    other = await db.scalar(
        select(SaftImport.id).where(
            SaftImport.company_id == job.company_id,
            SaftImport.status == ImportStatus.POSTING.value,
            SaftImport.id != job.id,
        )
    )
    if other is not None:
        raise ImportBusyError("en annen innlesing føres akkurat nå. Vent til den er ferdig")
    review = job.review or {}
    if job.posted_at is None:
        # Who posted the books. Keeping the rest of the documents afterwards
        # does not make somebody else that person.
        job.posted_by_user_id = user_id
        job.posted_via_agent_key_id = key_id
    job.status = ImportStatus.POSTING.value
    job.error = None
    job.error_code = None
    job.step = "Venter på å føre"
    job.done = 0
    job.total = (
        len(job.files)
        if job.purpose == ImportPurpose.VEDLEGG.value
        else len(review.get("years", [])) + 1
    )
    job.updated_at = utc_now()
    await db.flush()
    _running.add(job.id)
    return job


async def resume(sessions: Sessions, storage: DocumentStorage, working: WorkingStore) -> None:
    """Start again whatever a restart stopped halfway. Called once, at startup."""
    pkg = sys.modules.get("myntos.saft.jobs")
    read_fn = getattr(pkg, "read", read)
    post_fn = getattr(pkg, "post", post)
    read_docs_fn = getattr(pkg, "read_documents", read_documents)
    post_docs_fn = getattr(pkg, "post_documents", post_documents)

    async with sessions() as db:
        stopped = list(
            (
                await db.execute(
                    select(SaftImport.id, SaftImport.status, SaftImport.purpose).where(
                        SaftImport.status.in_(_ACTIVE)
                    )
                )
            ).tuples()
        )
    for import_pk, status, purpose in stopped:
        if import_pk in _running:
            continue
        reading = status == ImportStatus.READING.value
        if purpose == ImportPurpose.VEDLEGG.value:
            if reading:
                await read_docs_fn(sessions, working, import_pk)
            else:
                await post_docs_fn(sessions, working, import_pk, storage)
        elif reading:
            await read_fn(sessions, working, import_pk)
        else:
            await post_fn(sessions, working, import_pk, storage)


def resume_in_background(
    factory: Callable[[], Sessions],
    storage: Callable[[], DocumentStorage],
    working: Callable[[], WorkingStore],
) -> asyncio.Task[None]:
    """Schedule :func:`resume` without holding up startup."""

    async def run() -> None:
        try:
            pkg = sys.modules.get("myntos.saft.jobs")
            resume_fn = getattr(pkg, "resume", resume)
            await resume_fn(factory(), storage(), working())
        except Exception:
            logger.exception("Kunne ikke gjenoppta SAF-T-innlesinger etter omstart")

    task = asyncio.get_running_loop().create_task(run())
    _resumed.add(task)
    task.add_done_callback(_resumed.discard)
    return task


async def sweep(sessions: Sessions, working: WorkingStore) -> int:
    """Delete the stored files nothing needs any more. Once a day, from ``main._purge_daily``.

    First the files of every import uploaded more than :data:`FILE_LIFETIME`
    ago and not being worked on are let go, as :func:`_expire` does for the
    imports somebody looks at; the rest nobody may look at again. Then every
    object in the store that no row points at is deleted: those just let go, an
    import thrown away whose delete failed, the files of books deleted from
    Myntos (their rows went with the company, or were emptied by
    ``closure.close_company``), and an upload whose client left halfway. One
    younger than :data:`_ORPHAN_GRACE` is left alone: a file is stored before
    the row naming it is committed. Returns how many objects were deleted.
    """
    cutoff = utc_now() - _pkg_file_lifetime()
    async with sessions() as db:
        settled = (
            await db.execute(
                select(SaftImport.id, SaftImport.created_at).where(
                    SaftImport.status.in_(_SETTLED),
                    SaftImport.id.in_(select(SaftImportFile.import_id).where(_kept())),
                )
            )
        ).tuples()
        stale = [import_pk for import_pk, created in settled if _aware(created) < cutoff]
        if stale:
            await db.execute(_let_go(SaftImportFile.import_id.in_(stale)))
            await db.commit()
        referenced = set(await _keys(db))
        referenced.update(await ext.collect_working_storage_keys(db))
    young = utc_now() - _ORPHAN_GRACE
    orphans = [
        item.key
        for item in await working.listing()
        if item.key not in referenced and item.modified < young
    ]
    return await intake.forget(working, orphans, raise_on_error=True)
