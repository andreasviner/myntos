"""Background SAF-T ledger reading, posting, and export archive preservation workers."""

from __future__ import annotations

import gzip
import io
import json
import zipfile
from collections.abc import Awaitable, Callable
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
from myntos.saft.mapping import parse_stored_mappings, save_company_mappings
from myntos.saft.models import FileKind, ImportPurpose, ImportStatus, SaftImport, SaftImportFile
from myntos.saft.reader import SaftBalances, SaftEntries
from myntos.saft.xlsx_reader import is_xlsx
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
    _live_progress,
    _load,
    _may,
    _progress,
    _running,
    _set_live_progress,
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


#: Hard byte ceiling on the internal ``META_PREFIX`` JSON header line written by
#: :func:`intake._meta_header`. Prevents an unbounded ``stream.readline()`` OOM
#: if a working-store blob lacks a terminating newline.
_MAX_META_HEADER_BYTES = 4096

#: Blocking review findings that point to an unsupported vendor export shape
#: rather than user ledger state (closed years, existing vouchers, permissions).
_VENDOR_BLOCKING_CODES = frozenset(
    {"flere_mva_koder", "bilag_i_ubalanse", "ukjent_konto", "mva_kode_ukjent"}
)


def _classify_unknown_vat_code_shape(raw_code: str) -> str:
    """Classify an unknown VAT code token into a static zero-PII shape label."""
    token = raw_code.strip()
    if not token:
        return "empty"
    upper = token.upper()
    if upper.endswith("-K") or (upper.endswith("K") and upper[:-1].isdigit()):
        return "comp_k"
    if upper in {"NA", "N/A", "NONE", "NOTAPPLICABLE", "NOTAVAILABLE", "-", "\u2013", "\u2014"}:
        return "placeholder"
    if "%" in token:
        return "percent"
    if token.isdigit():
        return "numeric_1_2" if len(token) <= 2 else "numeric_3plus"
    if token.isalnum():
        return "alnum"
    return "text"


def _unknown_vat_code_shapes(findings: list[move.YearFinding]) -> list[str]:
    """Extract static zero-PII VAT-code shape tokens from ``mva_kode_ukjent`` findings."""
    prefix = "Bilagene bruker mva-koder Myntos ikke fører: "
    suffix = ". Koder for kompensasjon"
    shapes: set[str] = set()
    for item in findings:
        if item.finding.code != "mva_kode_ukjent":
            continue
        msg = item.finding.message
        if not msg.startswith(prefix):
            shapes.add("other")
            continue
        body = msg[len(prefix) :]
        cut = body.find(suffix)
        if cut != -1:
            body = body[:cut]
        for token in body.split(","):
            shapes.add(_classify_unknown_vat_code_shape(token))
    return sorted(shapes)


def _read_bounded(stream: reader.Readable, limit: int, filename: str) -> bytes:
    pieces: list[bytes] = []
    total = 0
    while chunk := stream.read(1024 * 1024):
        total += len(chunk)
        if total > limit:
            logger.error(
                "SAF-T import rejected: non-SAF-T payload exceeded MAX_UPLOAD_BYTES "
                "(bytes=%d, limit=%d)",
                total,
                limit,
            )
            raise InvalidSaftFileError(
                f"«{filename}» pakker ut mer enn 200 MB og ble stoppet. Last opp ett år om gangen"
            )
        pieces.append(chunk)
    return b"".join(pieces)


_ZIP_MAGIC = b"PK\x03\x04"


def _looks_like_xml_head(head: bytes) -> bool:
    """Whether ``head`` starts an XML document (UTF-8/ASCII, UTF-8 BOM, or UTF-16 LE/BE)."""
    if head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        return True
    if head.startswith(b"\xff\xfe"):
        body = head[2 : len(head) - (len(head) % 2)]
        return body.decode("utf-16-le", errors="ignore").lstrip(" \t\r\n").startswith("<")
    if head.startswith(b"\xfe\xff"):
        body = head[2 : len(head) - (len(head) % 2)]
        return body.decode("utf-16-be", errors="ignore").lstrip(" \t\r\n").startswith("<")
    return head.startswith(b"\x00<")


def _classify_non_saft_payload_kind(payload: bytes) -> str:
    """Static zero-PII payload class for non-SAF-T parse diagnostics."""
    if not payload:
        return "empty"
    if _looks_like_xml_head(payload[:64]):
        return "xml"
    if payload.startswith(_ZIP_MAGIC):
        if is_xlsx(payload):
            return "xlsx"
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive_zip:
                if formats.is_regnskap_dump_zip(archive_zip):
                    return "regnskap_dump"
                if formats.is_tripletex_dump_zip(archive_zip):
                    return "tripletex_zip"
        except zipfile.BadZipFile:
            return "bad_zip"
        return "zip_other"
    if formats.is_sie4(payload):
        return "sie4"
    if formats.is_gbat10(payload):
        return "gbat10"
    if formats.is_tripletex_ledger_csv(payload):
        return "tripletex_csv"
    return "tabular_csv"


def _classify_non_saft_error_reason(error: InvalidSaftFileError) -> str:
    """Map an ``InvalidSaftFileError`` to a static zero-PII reason token."""
    msg = str(error).lower()
    if "gyldige bilagslinjer" in msg:
        return "no_valid_voucher_lines"
    if "hovedbok eller bilagsjournal i excel" in msg:
        return "no_journal_sheet"
    if "kolonnene for hovedbok/bilagsjournal" in msg:
        return "missing_journal_columns"
    if "bilagslinjer i tripletex" in msg:
        return "no_tripletex_lines"
    if "regnskapsår i tripletex" in msg:
        return "no_tripletex_years"
    if "nul-tegn" in msg:
        return "nul_bytes"
    if "anførselstegn" in msg:
        return "csv_error"
    if "rader og kan ikke leses" in msg or "linjer og kan ikke leses" in msg:
        return "row_limit"
    if "kan ikke åpnes som zip" in msg or "zip-filen er skadet" in msg:
        return "bad_zip"
    if "ingen gjenkjent regnskapseksport" in msg:
        return "unrecognized_zip"
    if "excel-filen" in msg or "excel-arket" in msg or "excel-regneark" in msg:
        return "xlsx_error"
    if "sie4" in msg:
        return "sie4_error"
    if "gbat10" in msg:
        return "gbat10_error"
    if "regnskapsdump" in msg or "kronel-dump" in msg or "myntos-dump" in msg:
        return "dump_error"
    if "tripletex" in msg:
        return "tripletex_error"
    return "other"


def _with_filename(filename: str, error: InvalidSaftFileError) -> InvalidSaftFileError:
    """Prefix ``error`` with ``«filename»: `` once, avoiding duplicate filename prefixes."""
    msg = str(error)
    prefix = f"«{filename}»"
    if msg.startswith(prefix):
        return error
    return InvalidSaftFileError(f"{prefix}: {msg}")


def _parse_non_saft_logged(
    payload: bytes,
    *,
    filename: str,
    company_orgnr: str,
    company_name: str,
    format_hint: str = "auto",
    software_hint: str | None = None,
) -> list[SaftEntries]:
    try:
        return formats.parse_non_saft_ledger(
            payload,
            filename=filename,
            company_orgnr=company_orgnr,
            company_name=company_name,
            format_hint=format_hint,
            software_hint=software_hint,
        )
    except InvalidSaftFileError as error:
        safe_fmt = format_hint if format_hint in formats.LEDGER_FORMAT_OVERRIDES else "unknown"
        logger.error(
            "SAF-T non-SAF-T ledger parse failed (format_hint=%s, payload_kind=%s, reason=%s)",
            safe_fmt,
            _classify_non_saft_payload_kind(payload),
            _classify_non_saft_error_reason(error),
        )
        raise


def _inspect_stored(
    working: WorkingStore,
    key: str,
    *,
    filename: str,
    company_orgnr: str,
    company_name: str,
) -> SaftBalances | list[SaftEntries]:
    """Inspect a stored ledger file. Blocking: runs in a worker thread.

    Pure SAF-T XML reads ONLY ``<Header>`` and ``<MasterFiles>`` via
    :func:`reader.read_balances_xml` (returning :class:`SaftBalances`) so each
    year's vouchers can stream on demand later. Non-SAF-T formats (Tripletex
    CSV dumps, SIE4, GBAT10, tabular Hovedbok CSV/XLSX, Kronel/Myntos dumps)
    are converted via :func:`formats.parse_non_saft_ledger` and yield one
    :class:`SaftEntries` per financial year.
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
                    remaining_budget = max(0, _MAX_META_HEADER_BYTES - len(after_prefix))
                    rest_line = stream.readline(remaining_budget + 1)
                    if not rest_line.endswith(b"\n") or len(after_prefix) + len(rest_line) > (
                        _MAX_META_HEADER_BYTES + 1
                    ):
                        logger.error(
                            "Stored SAF-T working copy metadata header exceeded %d bytes "
                            "or lacked newline terminator",
                            _MAX_META_HEADER_BYTES,
                        )
                        raise InvalidSaftFileError(
                            "kopien av filen hos Myntos kan ikke leses. Last den opp på nytt"
                        )
                    meta_raw = after_prefix + rest_line[:-1]
                    tail_head = b""
                try:
                    meta = json.loads(meta_raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    logger.exception("Could not parse metadata header of stored SAF-T working copy")
                    raise InvalidSaftFileError(
                        "kopien av filen hos Myntos kan ikke leses. Last den opp på nytt"
                    ) from error
                if not isinstance(meta, dict):
                    logger.error("Stored SAF-T working copy metadata header was not a JSON object")
                    raise InvalidSaftFileError(
                        "kopien av filen hos Myntos kan ikke leses. Last den opp på nytt"
                    )
                payload = tail_head + _read_bounded(
                    stream, max(0, reader.MAX_UPLOAD_BYTES - len(tail_head)), filename
                )
                return _parse_non_saft_logged(
                    payload,
                    filename=filename,
                    company_orgnr=company_orgnr,
                    company_name=company_name,
                    format_hint=str(meta.get("format") or "auto"),
                    software_hint=(
                        str(meta["software"]) if meta.get("software") is not None else None
                    ),
                )
            if _looks_like_xml_head(head):
                return reader.read_balances_xml(_PrefixedStream(head, stream))
            payload = head + _read_bounded(
                stream, max(0, reader.MAX_UPLOAD_BYTES - len(head)), filename
            )
            return _parse_non_saft_logged(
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


def _read_stored_xml(working: WorkingStore, key: str) -> SaftEntries:
    """Stream one stored gzip-compressed SAF-T XML into :class:`SaftEntries`."""
    with working.open(key) as raw, gzip.GzipFile(fileobj=raw) as stream:
        try:
            return reader.read_entries_xml(stream)
        except (OSError, EOFError) as error:
            logger.exception("Could not decompress stored SAF-T working copy")
            raise InvalidSaftFileError(
                "kopien av filen hos Myntos kan ikke leses. Last den opp på nytt"
            ) from error


def _make_xml_loader(
    working: WorkingStore, key: str, filename: str
) -> Callable[[], Awaitable[SaftEntries]]:
    async def load() -> SaftEntries:
        try:
            return await run_in_threadpool(_read_stored_xml, working, key)
        except ObjectNotFoundError as error:
            logger.error("SAF-T working copy missing from object store during streaming read")
            raise InvalidSaftFileError(_gone()) from error
        except InvalidSaftFileError as error:
            raise _with_filename(filename, error) from error

    return load


def _make_legacy_loader(
    sessions: Sessions, file_pk: int, filename: str
) -> Callable[[], Awaitable[SaftEntries]]:
    async def load() -> SaftEntries:
        content = await _legacy_content(sessions, file_pk)
        if content is None:
            raise InvalidSaftFileError(_gone())
        try:
            entries = await run_in_threadpool(reader.read_entries, BytesIO(content))
        except InvalidSaftFileError as error:
            raise _with_filename(filename, error) from error
        finally:
            del content
        return entries

    return load


async def _prepare_sources(
    sessions: Sessions, working: WorkingStore, import_pk: int
) -> list[move.SourceFile]:
    """Index every file of the import from headers; vouchers load one year at a time."""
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
    sources: list[move.SourceFile] = []
    for index, (file_pk, filename, key) in enumerate(files):
        await _progress(
            sessions, import_pk, f"Leser «{filename}» ({index + 1} av {len(files)})", index
        )
        first_year: int | None = None
        try:
            if key is not None:
                inspected = await run_in_threadpool(
                    _inspect_stored,
                    working,
                    key,
                    filename=filename,
                    company_orgnr=company_orgnr,
                    company_name=company_name,
                )
                if isinstance(inspected, SaftBalances):
                    first_year = inspected.start.year
                    sources.append(
                        move.SourceFile(
                            name=filename,
                            balances_only=inspected,
                            load_entries=_make_xml_loader(working, key, filename),
                        )
                    )
                else:
                    if inspected:
                        first_year = inspected[0].balances.start.year
                    for entries in inspected:
                        label = (
                            filename
                            if len(inspected) == 1
                            else f"{filename} ({entries.balances.start.year})"
                        )
                        sources.append(move.SourceFile(name=label, entries=entries))
            else:
                content = await _legacy_content(sessions, file_pk)
                if content is None:
                    raise InvalidSaftFileError(_gone())
                balances = await run_in_threadpool(reader.read, BytesIO(content))
                del content
                first_year = balances.start.year
                sources.append(
                    move.SourceFile(
                        name=filename,
                        balances_only=balances,
                        load_entries=_make_legacy_loader(sessions, file_pk, filename),
                    )
                )
        except ObjectNotFoundError as error:
            logger.error("SAF-T working copy missing from object store during header read")
            raise InvalidSaftFileError(_gone()) from error
        except InvalidSaftFileError as error:
            raise _with_filename(filename, error) from error
        if first_year is not None:
            async with sessions() as db:
                await db.execute(
                    update(SaftImportFile)
                    .where(SaftImportFile.id == file_pk)
                    .values(year=first_year)
                )
                await db.commit()
    return sources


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
            files = await _prepare_sources(sessions, working, import_pk)
            await _progress(sessions, import_pk, "Går gjennom det som blir ført", len(files))

            async def _on_read_year(year: int, index: int, total: int, _filename: str) -> None:
                _set_live_progress(
                    import_pk,
                    f"Går gjennom {year} ({index + 1} av {total})",
                    index,
                    total,
                )

            async with sessions() as db:
                company = await _company(db, job)
                if job.purpose == ImportPurpose.SAMMENLIGNING.value:
                    if len(files) != 1:
                        raise InvalidSaftFileError(
                            "sammenligningen leser bare ett år om gangen. "
                            f"Filen inneholder {len(files)} år"
                        )
                    entries = await files[0].load()
                    result = await compare.compare(db, company=company, found=entries, til=job.til)
                    review = comparison_review(result)
                else:
                    report = await move.apply(
                        db,
                        company=company,
                        files=files,
                        fra_aar=job.fra_aar,
                        til=job.til,
                        created_by_user_id=job.created_by_user_id,
                        on_year=_on_read_year,
                        account_mappings=parse_stored_mappings(job.account_mappings),
                    )
                    vendor_findings = [
                        item
                        for item in report.blocking
                        if item.finding.code in _VENDOR_BLOCKING_CODES
                    ]
                    if vendor_findings:
                        vendor_codes = sorted({item.finding.code for item in vendor_findings})
                        source_kind = (
                            "saft_xml"
                            if any(f.balances_only is not None for f in files)
                            else "non_saft"
                        )
                        prog = next(
                            (
                                matched
                                for yr in report.years
                                if (
                                    matched := formats.identify_program(
                                        software=yr.software,
                                        software_id=yr.software_id,
                                    )
                                )
                                is not None
                            ),
                            None,
                        )
                        vat_shapes = _unknown_vat_code_shapes(vendor_findings)
                        logger.warning(
                            "SAF-T vendor blocker diagnostics "
                            "(source_kind=%s, software=%s, codes=%s, vat_shapes=%s)",
                            source_kind,
                            prog.slug if prog is not None else "unknown",
                            ",".join(vendor_codes),
                            ",".join(vat_shapes) if vat_shapes else "none",
                        )
                        logger.error(
                            "SAF-T review blocked by vendor format finding (codes=%s, count=%d)",
                            ",".join(vendor_codes),
                            len(vendor_findings),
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
            elif isinstance(error, LedgerError) and not isinstance(error, SaftImportError):
                logger.error(
                    "SAF-T background read failed on ledger error (code=%s, exc=%s)",
                    _code(error),
                    type(error).__name__,
                )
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
        _live_progress.pop(import_pk, None)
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
        _live_progress.pop(import_pk, None)
        _running.discard(import_pk)


async def _post_books(sessions: Sessions, working: WorkingStore, job: SaftImport) -> bool:
    """The books, in one transaction that also marks the import as posted. False when stopped."""
    import_pk = job.id
    reviewed = job.review or {}
    try:
        files = await _prepare_sources(sessions, working, import_pk)
        await _progress(sessions, import_pk, "Fører regnskapet", len(files))

        async def _on_post_year(year: int, index: int, total: int, _filename: str) -> None:
            _set_live_progress(
                import_pk,
                f"Fører {year} ({index + 1} av {total})",
                index,
                total,
            )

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
            # Lock posting to the exact account mappings the user reviewed:
            # explicit user choice on the job first, else the snapshot shown in review.
            post_mappings = (
                parse_stored_mappings(job.account_mappings)
                if job.account_mappings is not None
                else parse_stored_mappings(reviewed.get("account_mappings"))
            )
            report = await move.apply(
                db,
                company=company,
                files=files,
                fra_aar=job.fra_aar,
                til=job.til,
                created_by_user_id=job.posted_by_user_id,
                may_chart=may_chart,
                on_year=_on_post_year,
                account_mappings=post_mappings,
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
            else:
                software = next(
                    (year.software for year in report.years if year.software),
                    None,
                )
                await save_company_mappings(
                    db,
                    company,
                    report.account_mappings,
                    source_ids_in_import={acct.source_id for acct in report.source_accounts},
                    software=software,
                )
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
        elif not isinstance(error, ImportNotPostableError):
            logger.error(
                "SAF-T background post stopped on domain error (code=%s, exc=%s)",
                _code(error),
                type(error).__name__,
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
