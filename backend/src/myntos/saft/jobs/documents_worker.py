"""Background printout reading and bilag archive attachment workers for SAF-T jobs."""

from __future__ import annotations

from typing import Any

from myntos.core.clock import utc_now
from myntos.domain.identity.access import Permission
from myntos.domain.ledger.errors import ChartIncompleteError, LedgerError
from myntos.saft import documents, printout
from myntos.saft.errors import InvalidPrintoutError, SaftImportError
from myntos.saft.models import ImportStatus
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
        if job is None:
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


async def post_documents(
    sessions: Sessions, working: WorkingStore, import_pk: int, storage: DocumentStorage
) -> None:
    """Put a reviewed upload's documents in the bilag archive, all of them or none.

    The plan is made again from the files and the books as they are now, and
    must be the one the person saw: a voucher brought over since, or a document
    put on one by hand, changes what goes where, and then nothing is put on and
    the upload is ``ready`` again with the new review. The rows go in one
    transaction; a file written to the store before a failure is left there
    unreferenced, the harmless direction (``bilag_service.attach_document``).
    """
    _running.add(import_pk)
    try:
        job = await _load(sessions, import_pk)
        if job is None or job.status != ImportStatus.POSTING.value:
            return
        try:
            files = await _printouts(sessions, working, import_pk)
            await _progress(sessions, import_pk, "Legger dokumentene i bilagsarkivet", len(files))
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
                for index, (file_pk, _, key, _) in enumerate(files):
                    content = await _printout_content(sessions, working, file_pk, key)
                    await documents.attach(
                        db,
                        storage,
                        company=company,
                        plan=planned,
                        file_index=index,
                        content=content,
                        user_id=job.posted_by_user_id,
                    )
                    del content
                await db.commit()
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
            logger.exception("Dokumentene fra utskrift %s kunne ikke legges på", import_pk)
            await _finish(
                sessions,
                import_pk,
                status=ImportStatus.READY.value,
                step=None,
                error="Noe gikk galt hos oss, og ingenting ble lagt i bilagsarkivet. Prøv igjen, "
                "eller ta kontakt.",
                error_code="internal_error",
            )
            return
        await _finish(
            sessions,
            import_pk,
            status=ImportStatus.POSTED.value,
            step=None,
            done=len(files),
            result=review,
            posted_at=utc_now(),
            error=None,
            error_code=None,
        )
        await _empty_files(sessions, working, import_pk)
    except Exception:
        logger.exception("Dokumentene fra utskrift %s feilet i bakgrunnsjobb", import_pk)
    finally:
        _running.discard(import_pk)
