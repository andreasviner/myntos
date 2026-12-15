"""Background SAF-T ledger reading, posting, and export archive preservation workers."""

from __future__ import annotations

import gzip
import json
from io import BytesIO
from typing import Any

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select, update

from myntos.auth import agent_keys
from myntos.core.clock import utc_now
from myntos.domain.identity.access import Permission
from myntos.domain.ledger.errors import ChartIncompleteError, LedgerError
from myntos.domain.ledger.models import Company
from myntos.saft import archive, compare, formats, intake, move, reader
from myntos.saft.errors import InvalidSaftFileError, SaftImportError
from myntos.saft.models import FileKind, ImportPurpose, ImportStatus, SaftImport, SaftImportFile
from myntos.saft.reader import SaftEntries
from myntos.storage.base import DocumentStorage, ObjectNotFoundError, StorageError
from myntos.storage.working import WorkingStore

from .reviews import _code, _sentence, comparison_review, move_review
from .state import (
    DOCUMENTS_NOT_KEPT,
    ImportNotFoundError,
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


class _PrefixedStream:
    """Re-prepend sniffed head bytes to a non-seekable gzip stream for XML streaming."""

    def __init__(self, prefix: bytes, rest: reader.Readable) -> None:
        self._prefix = prefix
        self._rest = rest

    def read(self, size: int = -1, /) -> bytes:
        if self._prefix:
            if size < 0 or size >= len(self._prefix):
                out = self._prefix
                self._prefix = b""
                if size < 0:
                    return out + self._rest.read()
                remaining = size - len(out)
                return out + (self._rest.read(remaining) if remaining > 0 else b"")
            out = self._prefix[:size]
            self._prefix = self._prefix[size:]
            return out
        return self._rest.read(size)


def _read_bounded(stream: reader.Readable, limit: int, filename: str) -> bytes:
    pieces: list[bytes] = []
    total = 0
    while chunk := stream.read(1024 * 1024):
        total += len(chunk)
        if total > limit:
            raise InvalidSaftFileError(
                f"«{filename}» pakker ut mer enn 200 MB og ble stoppet. Last opp ett år om gangen"
            )
        pieces.append(chunk)
    return b"".join(pieces)


def _read_stored(
    working: WorkingStore,
    key: str,
    *,
    filename: str,
    company_orgnr: str,
    company_name: str,
) -> list[SaftEntries]:
    """Parse a stored ledger file while it downloads. Blocking: runs in a worker thread.

    SAF-T XML streams directly into :func:`reader.read_entries_xml` without
    buffering. Non-SAF-T formats (Tripletex CSV dumps, SIE4, GBAT10, tabular
    Hovedbok CSV/XLSX) are converted via :func:`formats.parse_non_saft_ledger`
    and may yield one :class:`SaftEntries` per financial year.
    """
    with working.open(key) as raw, gzip.GzipFile(fileobj=raw) as stream:
        try:
            head = stream.read(64)
            if head.startswith(intake.META_PREFIX):
                after_prefix = head[len(intake.META_PREFIX) :]
                nl = after_prefix.find(b"\n")
                if nl != -1:
                    meta_raw = after_prefix[:nl]
                    tail_head = after_prefix[nl + 1 :]
                else:
                    rest_line = stream.readline()
                    meta_raw = after_prefix + rest_line
                    tail_head = b""
                try:
                    meta = json.loads(meta_raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    logger.exception("Could not parse metadata header of stored SAF-T working copy")
                    raise InvalidSaftFileError(
                        "kopien av filen hos Myntos kan ikke leses. Last den opp på nytt"
                    ) from error
                payload = tail_head + _read_bounded(
                    stream, max(0, reader.MAX_UPLOAD_BYTES - len(tail_head)), filename
                )
                return formats.parse_non_saft_ledger(
                    payload,
                    filename=filename,
                    company_orgnr=company_orgnr,
                    company_name=company_name,
                    format_hint=str(meta.get("format") or "auto"),
                    software_hint=(
                        str(meta["software"]) if meta.get("software") is not None else None
                    ),
                )
            if head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
                return [reader.read_entries_xml(_PrefixedStream(head, stream))]
            payload = head + _read_bounded(
                stream, max(0, reader.MAX_UPLOAD_BYTES - len(head)), filename
            )
            return formats.parse_non_saft_ledger(
                payload,
                filename=filename,
                company_orgnr=company_orgnr,
                company_name=company_name,
            )
        except (OSError, EOFError) as error:
            # A copy we compressed ourselves that does not decompress was
            # damaged on the way; the person can only upload it again.
            logger.exception("Could not decompress stored SAF-T working copy")
            raise InvalidSaftFileError(
                "kopien av filen hos Myntos kan ikke leses. Last den opp på nytt"
            ) from error


async def _parse(
    sessions: Sessions, working: WorkingStore, import_pk: int
) -> list[move.SourceFile]:
    """Every file of the import, read one at a time, each as it streams from the store."""
    files = await _files(sessions, import_pk)
    async with sessions() as db:
        company_row = (
            await db.execute(
                select(Company.orgnr, Company.name)
                .join(SaftImport, SaftImport.company_id == Company.id)
                .where(SaftImport.id == import_pk)
            )
        ).first()
    if company_row is None:
        raise ImportNotFoundError("finner ikke selskapet innlesingen gjelder")
    company_orgnr = str(company_row[0]) if company_row[0] is not None else ""
    company_name = str(company_row[1])
    parsed: list[move.SourceFile] = []
    for index, (file_pk, filename, key) in enumerate(files):
        await _progress(
            sessions, import_pk, f"Leser «{filename}» ({index + 1} av {len(files)})", index
        )
        try:
            if key is not None:
                entries_list: list[SaftEntries] = await run_in_threadpool(
                    _read_stored,
                    working,
                    key,
                    filename=filename,
                    company_orgnr=company_orgnr,
                    company_name=company_name,
                )
            else:
                content = await _legacy_content(sessions, file_pk)
                if content is None:
                    raise InvalidSaftFileError(_gone())
                entries_list = [await run_in_threadpool(reader.read_entries, BytesIO(content))]
                del content
        except ObjectNotFoundError as error:
            raise InvalidSaftFileError(_gone()) from error
        except InvalidSaftFileError as error:
            raise InvalidSaftFileError(f"«{filename}»: {error}") from error
        for entries in entries_list:
            label = (
                filename
                if len(entries_list) == 1
                else f"{filename} ({entries.balances.start.year})"
            )
            parsed.append(move.SourceFile(name=label, entries=entries))
        if entries_list:
            async with sessions() as db:
                await db.execute(
                    update(SaftImportFile)
                    .where(SaftImportFile.id == file_pk)
                    .values(year=entries_list[0].balances.start.year)
                )
                await db.commit()
    return parsed


async def _archives(
    sessions: Sessions, working: WorkingStore, import_pk: int
) -> list[dict[str, Any]]:
    """What keeping each export's documents will do, read from the ZIP directories alone."""
    found: list[dict[str, Any]] = []
    for _, filename, key in await _files(sessions, import_pk, FileKind.EXPORT):
        if key is None:
            raise InvalidSaftFileError(_gone())
        try:
            dump_review = await run_in_threadpool(
                formats.review_dump_archive, working, key, filename
            )
            if dump_review is not None:
                found.append(dump_review)
            else:
                found.append(await run_in_threadpool(archive.read_review, working, key, filename))
        except ObjectNotFoundError as error:
            raise InvalidSaftFileError(_gone()) from error
    return found


async def read(sessions: Sessions, working: WorkingStore, import_pk: int) -> None:
    """Read an import's files and store what they would do. Commits nothing to the books."""
    _running.add(import_pk)
    try:
        job = await _load(sessions, import_pk)
        if job is None:
            return
        try:
            files = await _parse(sessions, working, import_pk)
            await _progress(sessions, import_pk, "Går gjennom det som blir ført", len(files))
            async with sessions() as db:
                company = await _company(db, job)
                if job.purpose == ImportPurpose.SAMMENLIGNING.value:
                    if len(files) != 1:
                        raise InvalidSaftFileError(
                            "sammenligningen leser bare ett år om gangen. "
                            f"Filen inneholder {len(files)} år"
                        )
                    result = await compare.compare(
                        db, company=company, found=files[0].entries, til=job.til
                    )
                    review = comparison_review(result)
                else:
                    report = await move.apply(
                        db,
                        company=company,
                        files=files,
                        til=job.til,
                        created_by_user_id=job.created_by_user_id,
                    )
                    review = move_review(report)
                await db.rollback()
            if job.purpose == ImportPurpose.IMPORT.value:
                # After the move, which refuses another company's SAF-T files:
                # an export's documents are kept only with books that are
                # this company's.
                review["archives"] = await _archives(sessions, working, import_pk)
        except (SaftImportError, LedgerError) as error:
            if isinstance(error, ChartIncompleteError):
                logger.exception("SAF-T-innlesing %s feilet på ufullstendig kontoplan", import_pk)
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
            logger.exception("SAF-T-innlesing %s feilet", import_pk)
            await _finish(
                sessions,
                import_pk,
                status=ImportStatus.FAILED.value,
                step=None,
                error="Noe gikk galt hos oss mens filene ble lest. Prøv igjen, eller ta kontakt.",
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
        if job.purpose == ImportPurpose.SAMMENLIGNING.value:
            # Compared is done: there is nothing more to read the file for.
            await _empty_files(sessions, working, import_pk)
    except Exception:
        logger.exception("SAF-T-innlesing %s feilet i bakgrunnsjobb", import_pk)
    finally:
        _running.discard(import_pk)


async def post(
    sessions: Sessions, working: WorkingStore, import_pk: int, storage: DocumentStorage
) -> None:
    """Post a reviewed import, all of it or nothing, then keep the documents of its export."""
    _running.add(import_pk)
    try:
        job = await _load(sessions, import_pk)
        if job is None or job.status != ImportStatus.POSTING.value:
            return
        # Set in the books' own transaction (_post_books): a restart after it
        # carries on with the documents and does not post again.
        if job.posted_at is None and not await _post_books(sessions, working, job):
            return
        await _keep_documents(sessions, working, storage, import_pk)
    except Exception:
        logger.exception("Føring av SAF-T-innlesing %s feilet i bakgrunnsjobb", import_pk)
    finally:
        _running.discard(import_pk)


async def _post_books(sessions: Sessions, working: WorkingStore, job: SaftImport) -> bool:
    """The books, in one transaction that also marks the import as posted. False when stopped."""
    import_pk = job.id
    reviewed = job.review or {}
    try:
        files = await _parse(sessions, working, import_pk)
        await _progress(sessions, import_pk, "Fører regnskapet", len(files))
        async with sessions() as db:
            company = await _company(db, job)
            may_chart = await _may(db, job, Permission.LEDGER_CHART)
            if not await _may(db, job, Permission.LEDGER_WRITE):
                raise ImportNotPostableError(
                    "den som ba om føringen, har ikke lenger tilgang til å føre i dette regnskapet"
                )
            if job.posted_via_agent_key_id is not None:
                # No request is running, so the stamp a key's voucher carries
                # (docs/agents-and-api.md rule 6) is put on from here.
                db.info[agent_keys.AGENT_KEY_INFO] = job.posted_via_agent_key_id
            report = await move.apply(
                db,
                company=company,
                files=files,
                til=job.til,
                created_by_user_id=job.posted_by_user_id,
                may_chart=may_chart,
            )
            review = move_review(report)
            review["archives"] = reviewed.get("archives") or []
            # What the person said yes to: the books (and the documents with
            # them), or the documents alone. Anything else is not what they saw.
            if report.blocking or report.postable != bool(reviewed.get("postable")):
                await db.rollback()
                await _finish(
                    sessions,
                    import_pk,
                    status=ImportStatus.READY.value,
                    step=None,
                    review=review,
                    error="Ingenting ble ført: regnskapet har endret seg siden filene ble "
                    "lest. Se over gjennomgangen på nytt.",
                    error_code="review_changed",
                )
                return False
            if not report.postable:
                # The documents alone: the move wrote nothing worth keeping.
                await db.rollback()
            await db.execute(
                update(SaftImport)
                .where(SaftImport.id == import_pk)
                .values(result=review, posted_at=utc_now(), updated_at=utc_now())
            )
            await db.commit()
    except (SaftImportError, LedgerError) as error:
        if isinstance(error, ChartIncompleteError):
            logger.exception(
                "Føring av SAF-T-innlesing %s feilet på ufullstendig kontoplan", import_pk
            )
        await _finish(
            sessions,
            import_pk,
            status=ImportStatus.READY.value,
            step=None,
            error="Ingenting ble ført: " + _sentence(str(error)),
            error_code=_code(error),
        )
        return False
    except Exception:
        logger.exception("Føring av SAF-T-innlesing %s feilet", import_pk)
        await _finish(
            sessions,
            import_pk,
            status=ImportStatus.READY.value,
            step=None,
            error="Noe gikk galt hos oss, og ingenting ble ført. Prøv igjen, eller ta kontakt.",
            error_code="internal_error",
        )
        return False
    return True


async def _keep_documents(
    sessions: Sessions, working: WorkingStore, storage: DocumentStorage, import_pk: int
) -> None:
    """Copy the documents of the import's exports into the document store, then let the files go.

    Called once the books are posted. Each document is kept once
    (:func:`myntos.saft.archive.keep`), so a restart or a second try after a
    failure carries on where it stopped.
    """
    job = await _load(sessions, import_pk)
    if job is None:
        return
    result = dict(job.result or {})
    years = result.get("years") or []
    software = next((year["software"] for year in years if year.get("software")), None)
    exports = await _files(sessions, import_pk, FileKind.EXPORT)
    kept: list[dict[str, Any]] = []

    try:
        for _, filename, key in exports:
            if key is None:
                raise InvalidSaftFileError(_gone())

            async def progress(done: int, total: int, name: str = filename) -> None:
                await _progress(
                    sessions,
                    import_pk,
                    f"Tar vare på dokumentene i «{name}» ({done} av {total})",
                    done,
                    total,
                )

            dump_kept = await formats.restore_dump_artifacts(
                sessions,
                storage,
                working,
                key=key,
                file_name=filename,
                company_id=job.company_id,
                import_pk=import_pk,
                software=software,
                user_id=job.posted_by_user_id,
                progress=progress,
            )
            if dump_kept is not None:
                kept.append(dump_kept)
            else:
                kept.append(
                    await archive.keep(
                        sessions,
                        storage,
                        working,
                        key=key,
                        file_name=filename,
                        company_id=job.company_id,
                        import_pk=import_pk,
                        software=software,
                        user_id=job.posted_by_user_id,
                        progress=progress,
                    )
                )
    except StorageError as error:
        logger.exception(
            "Dokumentene i eksporten til innlesing %s ble ikke tatt vare på (lagerfeil)",
            import_pk,
        )
        await _documents_stopped(sessions, import_pk, result, _documents_reason(error))
        return
    except SaftImportError as error:
        logger.warning(
            "Dokumentene i eksporten til innlesing %s ble ikke tatt vare på",
            import_pk,
            exc_info=True,
        )
        await _documents_stopped(sessions, import_pk, result, _documents_reason(error))
        return
    except Exception:
        logger.exception(
            "Dokumentene i eksporten til innlesing %s ble ikke tatt vare på", import_pk
        )
        await _documents_stopped(
            sessions, import_pk, result, "Noe gikk galt hos oss. Prøv igjen, eller ta kontakt."
        )
        return
    if exports:
        result["archives"] = kept
    await _finish(
        sessions,
        import_pk,
        status=ImportStatus.POSTED.value,
        step=None,
        result=result,
        error=None,
        error_code=None,
    )
    await _empty_files(sessions, working, import_pk)


def _documents_reason(error: Exception) -> str:
    if isinstance(error, ObjectNotFoundError):
        return _sentence(_gone())
    if isinstance(error, StorageError):
        return "Lageret for dokumenter svarte ikke. Prøv igjen om litt."
    return _sentence(str(error))


async def _documents_stopped(
    sessions: Sessions, import_pk: int, result: dict[str, Any], reason: str
) -> None:
    """Posted, with documents left to keep: the files stay, and posting again keeps the rest."""
    first = (
        "Regnskapet er ført, men ikke alle dokumentene i eksporten ble tatt vare på"
        if result.get("postable")
        else "Ikke alle dokumentene i eksporten ble tatt vare på"
    )
    await _finish(
        sessions,
        import_pk,
        status=ImportStatus.POSTED.value,
        step=None,
        result=result,
        error=f"{first}. {reason} Det som er tatt vare på, blir ikke lagt inn to ganger.",
        error_code=DOCUMENTS_NOT_KEPT,
    )
