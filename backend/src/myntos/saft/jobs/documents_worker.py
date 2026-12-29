"""Background printout reading and bilag archive attachment workers for SAF-T jobs."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select, update

from myntos.core.clock import utc_now
from myntos.db.session import run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.identity.access import Permission
from myntos.domain.ledger.errors import ChartIncompleteError, LedgerError
from myntos.domain.ledger.models import Company
from myntos.saft import documents, printout
from myntos.saft.errors import InvalidPrintoutError, SaftImportError
from myntos.saft.models import ImportStatus, SaftImport
from myntos.saft.printout import Printout
from myntos.storage.base import DocumentStorage, ObjectNotFoundError
from myntos.storage.working import WorkingStore

from .reviews import _code, _sentence, documents_review
from .state import (
    ImportNotPostableError,
    Sessions,
    _company,
    _empty_files,
    _files,
    _finish,
    _gone,
    _legacy_content,
    _live_progress,
    _load,
    _may,
    _progress,
    _running,
    logger,
)


async def _printout_content(
    sessions: Sessions, working: WorkingStore, file_pk: int, key: str | None
) -> bytes:
    """A printout's bytes, whole: pypdf reads a PDF from its end."""
    try:
        content = (
            await working.load(key) if key is not None else await _legacy_content(sessions, file_pk)
        )
    except ObjectNotFoundError as error:
        raise InvalidPrintoutError(_gone()) from error
    if content is None:
        raise InvalidPrintoutError(_gone())
    return content


async def _printouts(
    sessions: Sessions, working: WorkingStore, import_pk: int
) -> list[tuple[int, str, str | None, Printout]]:
    """Every printout of the upload, read, one at a time so only one is in memory as bytes.

    What is kept of each is the vouchers and their documents' digests, never the
    documents: :func:`post_documents` cuts them again file by file.
    """
    files = await _files(sessions, import_pk)
    parsed: list[tuple[int, str, str | None, Printout]] = []
    for index, (file_pk, filename, key) in enumerate(files):
        await _progress(
            sessions, import_pk, f"Leser «{filename}» ({index + 1} av {len(files)})", index
        )
        content = await _printout_content(sessions, working, file_pk, key)
        found = await printout.read_isolated(content, name=filename)
        del content
        parsed.append((file_pk, filename, key, found))
    return parsed


def _reviewed(review: dict[str, Any] | None) -> frozenset[tuple[int, str]]:
    """What the review the person saw said would go into the archive."""
    return frozenset(
        (int(target["voucher_id"]), voucher.get("sha256") or "")
        for voucher in (review or {}).get("vouchers", [])
        if voucher.get("action") == documents.Action.ATTACH.value
        for target in voucher.get("targets", [])
        if not target.get("already")
    )


async def read_documents(sessions: Sessions, working: WorkingStore, import_pk: int) -> None:
    """Read an upload's printouts and store what putting them in the archive would do."""
    _running.add(import_pk)
    try:
        job = await _load(sessions, import_pk)
        if job is None or job.status != ImportStatus.READING.value:
            return
        try:
            files = await _printouts(sessions, working, import_pk)
            await _progress(sessions, import_pk, "Finner bilagene i Myntos", len(files))
            async with sessions() as db:
                company = await _company(db, job)
                planned = await documents.plan(
                    db, company=company, printouts=[(name, read) for _, name, _, read in files]
                )
                review = documents_review(planned)
        except (SaftImportError, LedgerError) as error:
            if isinstance(error, ChartIncompleteError):
                logger.exception("Utskrift av bilag %s feilet på ufullstendig kontoplan", import_pk)
            await _finish(
                sessions,
                import_pk,
                status=ImportStatus.FAILED.value,
                step=None,
                error=_sentence(str(error)),
                error_code=_code(error),
            )
            return
        except Exception:
            logger.exception("Utskrift av bilag %s kunne ikke leses", import_pk)
            await _finish(
                sessions,
                import_pk,
                status=ImportStatus.FAILED.value,
                step=None,
                error="Noe gikk galt hos oss mens utskriftene ble lest. Prøv igjen, eller ta "
                "kontakt.",
                error_code="internal_error",
            )
            return
        await _finish(
            sessions,
            import_pk,
            status=ImportStatus.READY.value,
            step=None,
            done=len(files),
            review=review,
            error=None,
            error_code=None,
        )
    except Exception:
        logger.exception("Utskrift av bilag %s feilet i bakgrunnsjobb", import_pk)
    finally:
        _running.discard(import_pk)


async def _delete_orphan_keys(storage: DocumentStorage, keys: list[str]) -> None:
    if not keys:
        return
    to_delete = list(keys)
    keys.clear()

    async def _run() -> None:
        for obj_key in to_delete:
            try:
                await storage.delete(obj_key)
            except Exception:
                logger.warning(
                    "Could not clean up orphaned printout blob %s", obj_key, exc_info=True
                )

    await run_uninterruptible(_run())


async def post_documents(
    sessions: Sessions, working: WorkingStore, import_pk: int, storage: DocumentStorage
) -> None:
    """Put a reviewed upload's documents in the bilag archive, all of them or none.

    Phase 1 builds the plan in a short read-only session and closes it; Phase 2
    fetches working-store PDFs, runs ``printout.cut_isolated`` subprocesses, and
    uploads prepared blobs to object storage outside any DB transaction; Phase 3
    re-checks the review and links all rows in one short atomic transaction with
    ``BaseException`` orphan cleanup.
    """
    _running.add(import_pk)
    try:
        job = await _load(sessions, import_pk)
        if job is None or job.status != ImportStatus.POSTING.value:
            return
        uploaded_keys: list[str] = []
        committed = False
        try:
            files = await _printouts(sessions, working, import_pk)
            await _progress(sessions, import_pk, "Legger dokumentene i bilagsarkivet", len(files))

            # Phase 1: Verify permission and build plan in a short read-only session.
            async with sessions() as db:
                company = await _company(db, job)
                if not await _may(db, job, Permission.LEDGER_WRITE):
                    raise ImportNotPostableError(
                        "den som ba om det, har ikke lenger tilgang til å føre i dette regnskapet"
                    )
                planned = await documents.plan(
                    db, company=company, printouts=[(name, read) for _, name, _, read in files]
                )
                review = documents_review(planned)
                if not planned.postable or planned.attachments() != _reviewed(job.review):
                    await db.rollback()
                    await _finish(
                        sessions,
                        import_pk,
                        status=ImportStatus.READY.value,
                        step=None,
                        review=review,
                        error="Ingenting ble lagt i bilagsarkivet: bilagene i Myntos eller "
                        "arkivet har endret seg siden utskriftene ble lest. Se over "
                        "gjennomgangen på nytt.",
                        error_code="review_changed",
                    )
                    return

            # Phase 2: Fetch working-store PDFs, cut in subprocesses, and upload
            # blobs to object storage strictly OUTSIDE any open DB transaction.
            all_prepared: list[tuple[int, str, bilag_service.PreparedAttachment]] = []
            try:
                for index, (file_pk, _, key, _) in enumerate(files):
                    if not any(v.file_index == index and v.attach_to for v in planned.vouchers):
                        continue
                    content = await _printout_content(sessions, working, file_pk, key)
                    file_prepared = await documents.prepare_attachments(
                        storage,
                        plan=planned,
                        file_index=index,
                        content=content,
                    )
                    del content
                    all_prepared.extend(file_prepared)
                    uploaded_keys.extend(p.storage_key for _, _, p in file_prepared)

                # Phase 3: Lock Company FOR UPDATE (canonical lock order), re-verify
                # job state + review, and commit Attachment rows atomically with
                # SaftImport.status=POSTED in one short DB tx (matching ledger_worker).
                review_changed_payload: dict[str, Any] | None = None
                already_finished = False
                async with sessions() as db:
                    try:
                        await db.execute(
                            select(Company.id)
                            .where(Company.id == job.company_id, Company.closed_at.is_(None))
                            .with_for_update()
                        )
                        current_job = await db.scalar(
                            select(SaftImport)
                            .where(
                                SaftImport.id == import_pk,
                                SaftImport.company_id == job.company_id,
                            )
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                        if (
                            current_job is None
                            or current_job.status != ImportStatus.POSTING.value
                            or current_job.posted_at is not None
                        ):
                            keys_to_clean = list(uploaded_keys)
                            uploaded_keys.clear()
                            if keys_to_clean:
                                await bilag_service.cleanup_orphan_blobs(db, storage, keys_to_clean)
                            else:
                                await db.rollback()
                            already_finished = True
                        else:
                            company = await _company(db, current_job)
                            if not await _may(db, current_job, Permission.LEDGER_WRITE):
                                raise ImportNotPostableError(
                                    "den som ba om det, har ikke lenger tilgang til å føre i dette "
                                    "regnskapet"
                                )
                            rechecked = await documents.plan(
                                db,
                                company=company,
                                printouts=[(name, read) for _, name, _, read in files],
                            )
                            review = documents_review(rechecked)
                            if not rechecked.postable or rechecked.attachments() != _reviewed(
                                current_job.review
                            ):
                                keys_to_clean = list(uploaded_keys)
                                uploaded_keys.clear()
                                if keys_to_clean:
                                    await bilag_service.cleanup_orphan_blobs(
                                        db, storage, keys_to_clean
                                    )
                                else:
                                    await db.rollback()
                                review_changed_payload = review
                            else:
                                await documents.link_prepared_attachments(
                                    db,
                                    company=company,
                                    prepared_items=all_prepared,
                                    user_id=current_job.posted_by_user_id,
                                )
                                now = utc_now()
                                await db.execute(
                                    update(SaftImport)
                                    .where(SaftImport.id == import_pk)
                                    .values(
                                        status=ImportStatus.POSTED.value,
                                        step=None,
                                        done=len(files),
                                        result=review,
                                        posted_at=now,
                                        error=None,
                                        error_code=None,
                                        updated_at=now,
                                    )
                                )

                                # Shield commit and clear tracked keys before session __aexit__
                                # so cancellation during commit/teardown never deletes blobs.
                                async def _commit_phase3() -> None:
                                    nonlocal committed
                                    await db.commit()
                                    committed = True
                                    uploaded_keys.clear()
                                    _live_progress.pop(import_pk, None)

                                await run_uninterruptible(_commit_phase3())
                    except BaseException:
                        if not committed:
                            keys_to_clean = list(uploaded_keys)
                            uploaded_keys.clear()
                            await bilag_service.cleanup_orphan_blobs(db, storage, keys_to_clean)
                        raise
                if already_finished:
                    return
                if review_changed_payload is not None:
                    await _finish(
                        sessions,
                        import_pk,
                        status=ImportStatus.READY.value,
                        step=None,
                        review=review_changed_payload,
                        error="Ingenting ble lagt i bilagsarkivet: bilagene i Myntos eller "
                        "arkivet har endret seg siden utskriftene ble lest. Se over "
                        "gjennomgangen på nytt.",
                        error_code="review_changed",
                    )
                    return
            except BaseException:
                if not committed:
                    await _delete_orphan_keys(storage, uploaded_keys)
                raise
        except (SaftImportError, LedgerError) as error:
            if isinstance(error, ChartIncompleteError):
                logger.exception(
                    "Dokumentene fra utskrift %s feilet på ufullstendig kontoplan", import_pk
                )
            await _finish(
                sessions,
                import_pk,
                status=ImportStatus.READY.value,
                step=None,
                error="Ingenting ble lagt i bilagsarkivet: " + _sentence(str(error)),
                error_code=_code(error),
            )
            return
        except Exception:
            if committed:
                logger.exception(
                    "Dokumentene fra utskrift %s ble lagret, men opprydding etter commit feilet",
                    import_pk,
                )
            else:
                logger.exception("Dokumentene fra utskrift %s kunne ikke legges på", import_pk)
                await _finish(
                    sessions,
                    import_pk,
                    status=ImportStatus.READY.value,
                    step=None,
                    error="Noe gikk galt hos oss, og ingenting ble lagt i bilagsarkivet. Prøv "
                    "igjen, eller ta kontakt.",
                    error_code="internal_error",
                )
                return
        await _empty_files(sessions, working, import_pk)
    except Exception:
        logger.exception("Dokumentene fra utskrift %s feilet i bakgrunnsjobb", import_pk)
    finally:
        _running.discard(import_pk)
