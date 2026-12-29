"""Job lifecycle CRUD, posting guards, startup recovery, and daily working-store sweep."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from myntos import ext
from myntos.core.clock import utc_now
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.errors import CompanyNotFoundError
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

_PENDING_RUNNING_KEY = "myntos_saft_pending_running"
_IN_CHUNK_SIZE = 5_000
_MAX_PG_INT32 = 2_147_483_647


def _discard_pks(pks: set[int]) -> None:
    for pk in pks:
        _running.discard(pk)


def _on_running_after_commit(session: Session) -> None:
    pending: dict[int, set[int]] | None = session.info.get(_PENDING_RUNNING_KEY)
    if not pending:
        return
    if session.in_nested_transaction():
        nested_tx = session.get_nested_transaction()
        if nested_tx is not None:
            pks = pending.pop(id(nested_tx), None)
            if pks:
                parent_key = id(nested_tx.parent) if nested_tx.parent is not None else 0
                pending.setdefault(parent_key, set()).update(pks)
        if not pending:
            session.info.pop(_PENDING_RUNNING_KEY, None)
    else:
        session.info.pop(_PENDING_RUNNING_KEY, None)


def _on_running_after_rollback(session: Session) -> None:
    pending: dict[int, set[int]] | None = session.info.get(_PENDING_RUNNING_KEY)
    if not pending:
        return
    if session.in_nested_transaction():
        nested_tx = session.get_nested_transaction()
        if nested_tx is not None:
            _discard_pks(pending.pop(id(nested_tx), set()))
        if not pending:
            session.info.pop(_PENDING_RUNNING_KEY, None)
    else:
        for pks in pending.values():
            _discard_pks(pks)
        session.info.pop(_PENDING_RUNNING_KEY, None)


def _on_running_after_soft_rollback(
    session: Session, previous_transaction: SessionTransaction
) -> None:
    pending: dict[int, set[int]] | None = session.info.get(_PENDING_RUNNING_KEY)
    if not pending:
        return
    _discard_pks(pending.pop(id(previous_transaction), set()))
    if not previous_transaction.nested or not session.in_transaction():
        for pks in pending.values():
            _discard_pks(pks)
        session.info.pop(_PENDING_RUNNING_KEY, None)
    elif not pending:
        session.info.pop(_PENDING_RUNNING_KEY, None)


def _on_running_after_transaction_end(session: Session, transaction: SessionTransaction) -> None:
    """Discard uncommitted running PKs when a tx ends without committing (e.g. cancel/close)."""
    pending: dict[int, set[int]] | None = session.info.get(_PENDING_RUNNING_KEY)
    if not pending:
        return
    _discard_pks(pending.pop(id(transaction), set()))
    if not session.in_transaction():
        for pks in pending.values():
            _discard_pks(pks)
        session.info.pop(_PENDING_RUNNING_KEY, None)
    elif not pending:
        session.info.pop(_PENDING_RUNNING_KEY, None)


def _install_running_tx_listeners() -> None:
    for event_name, listener in (
        ("after_commit", _on_running_after_commit),
        ("after_rollback", _on_running_after_rollback),
        ("after_soft_rollback", _on_running_after_soft_rollback),
        ("after_transaction_end", _on_running_after_transaction_end),
    ):
        if not event.contains(Session, event_name, listener):
            event.listen(Session, event_name, listener)


_install_running_tx_listeners()


def _mark_running_in_tx(db: AsyncSession, import_pk: int) -> None:
    """Track ``import_pk`` in ``_running`` and auto-discard it if the enclosing tx rolls back."""
    sync_sess = getattr(db, "sync_session", None)
    if sync_sess is not None and db.in_transaction():
        tx = sync_sess.get_nested_transaction() or sync_sess.get_transaction()
        tx_key = id(tx) if tx is not None else 0
        pending = sync_sess.info.setdefault(_PENDING_RUNNING_KEY, {})
        pending.setdefault(tx_key, set()).add(import_pk)
    _running.add(import_pk)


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
    _mark_running_in_tx(db, job.id)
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
    if import_pk < 1 or import_pk > _MAX_PG_INT32:
        raise ImportNotFoundError("finner ikke innlesingen")
    stmt = select(SaftImport).where(
        SaftImport.id == import_pk,
        SaftImport.company_id == company.id,
        SaftImport.purpose.in_([purpose.value for purpose in purposes]),
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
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


async def _let_go_stale_imports(db: AsyncSession, stale: Sequence[int]) -> None:
    """Clear stored file keys for settled stale imports in asyncpg-safe ``IN`` chunks."""
    for offset in range(0, len(stale), _IN_CHUNK_SIZE):
        batch = stale[offset : offset + _IN_CHUNK_SIZE]
        settled_ids = select(SaftImport.id).where(
            SaftImport.id.in_(batch), SaftImport.status.in_(_SETTLED)
        )
        await db.execute(_let_go(SaftImportFile.import_id.in_(settled_ids)))


async def _expire(db: AsyncSession, jobs: Sequence[SaftImport]) -> None:
    """Let go of the files of imports uploaded more than :data:`FILE_LIFETIME` ago.

    Done when the imports are read, as a waiting approval's files are: the next
    person to look is the first one it matters to. The objects themselves are
    deleted by :func:`sweep`, which also does this for imports nobody looks at.
    """
    cutoff = utc_now() - _pkg_file_lifetime()
    stale = [
        job.id
        for job in jobs
        if job.status in _SETTLED and job.id not in _running and _aware(job.created_at) < cutoff
    ]
    if stale:
        await _let_go_stale_imports(db, stale)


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
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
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
    _mark_running_in_tx(db, job.id)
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
    # Serialize concurrent posting starts on the same open company before reading job state.
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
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
    _mark_running_in_tx(db, job.id)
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
        # Lock settled candidate rows FOR UPDATE SKIP LOCKED in canonical order
        # so an import transitioning READY -> POSTING under start_posting() is
        # never raced, and re-guard the UPDATE with status IN _SETTLED.
        settled = (
            await db.execute(
                select(SaftImport.id, SaftImport.created_at)
                .where(
                    SaftImport.status.in_(_SETTLED),
                    SaftImport.id.in_(select(SaftImportFile.import_id).where(_kept())),
                )
                .order_by(SaftImport.id.asc())
                .with_for_update(skip_locked=True)
            )
        ).tuples()
        stale = [
            import_pk
            for import_pk, created in settled
            if import_pk not in _running and _aware(created) < cutoff
        ]
        if stale:
            await _let_go_stale_imports(db, stale)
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
