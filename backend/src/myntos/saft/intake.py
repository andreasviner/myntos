"""What an upload becomes before an import reads it: files in the working store, and nothing else.

The routes that bring the old program's books over (``api/v1/saft_innlesing.py``)
and its printouts (``api/v1/saft_vedlegg.py``) hand their uploads here, and get
back the files as kept in :mod:`myntos.storage.working`, one per row of
``saft_import_file``.

**A SAF-T file is kept as its XML, gzip-compressed, whatever was uploaded.** A
plain XML is compressed as it is copied; a ZIP has its SAF-T files taken out
(:func:`myntos.saft.reader.saft_members`), each kept as a file of its own. That
is how Fiken's complete export comes over: one ZIP of 350 to 600 MB with a SAF-T
file per year beside every document in the books, which is what the first
person to try uploaded (2026-10-27) and what was refused for its size and would
have been refused for its contents.

**A ZIP with more than SAF-T files in it is also kept whole** (``FileKind.EXPORT``),
for the documents beside them: when the person says yes to the import, every
file in it is copied into the document store (:mod:`myntos.saft.archive`), and
the person no longer has to keep the export for five years themselves. Until
then it is a working copy like the rest, gone with the import if it is thrown
away or left for two weeks. Not for a comparison, which keeps nothing.

Gzip at level 1: the copy keeps up with the upload, SAF-T XML still shrinks
around tenfold at that level, and the reader streams it back without seeking
(:func:`myntos.saft.reader.read_entries_xml`).

**Where the upload is while this runs.** In Starlette's spool: memory up to a
megabyte, then a temporary file in ``/tmp``, which on the production host is
tmpfs under the unit's ``PrivateTmp``, so the bytes never reach a disk. It is
read a few megabytes at a time in a worker thread, and each piece goes to the
store as it is ready.

**A failure keeps nothing.** What was already stored for the request is deleted
before the refusal goes back. A client that leaves halfway cancels the request
instead, and the sweep deletes what it left (:func:`myntos.saft.jobs.sweep`).
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import zipfile
import zlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import IO, BinaryIO

from starlette.datastructures import UploadFile

from myntos.db.session import run_uninterruptible
from myntos.saft import archive as export_archive
from myntos.saft import formats, move, printout, reader
from myntos.saft.errors import InvalidPrintoutError, InvalidSaftFileError, SaftNotPrintoutError
from myntos.saft.models import FileKind, ImportPurpose
from myntos.storage.working import Stored, WorkingStore

logger = logging.getLogger(__name__)
_SAFT_NAME_RE = re.compile(r"saf[-_]?t", re.IGNORECASE)

#: The largest upload the import of several years takes, and so the largest
#: file. Fiken's complete export was 350 MB for one company and nearly 600 MB
#: for another; this is room for a company some years older. What bounds the
#: work is not this but the reader's ceilings on the XML (1 GB) and the voucher
#: lines (300 000) per file, which the documents in such a ZIP do not count
#: towards. The route checks who is asking before it reads a byte of it.
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024

#: Read, compressed and handed to the store this much at a time.
_STEP = 4 * 1024 * 1024

_ZIP = b"PK\x03\x04"

#: Prefix written ahead of every non-SAF-T ledger payload in the working store
#: so ``jobs.read`` and ``jobs.post`` (including after a restart) parse with
#: the caller's hints without a schema column, and user bytes starting with
#: ``META_PREFIX`` can never be mistaken for an internal header. Pure SAF-T XML
#: never carries this prefix.
META_PREFIX = b"\x1eMYNTOS_META:"

_NON_SAFT_LEDGER_EXTS = (".se", ".si", ".gbat", ".txt", ".csv", ".xlsx")
_DOC_EXTS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif")
_TRIPLETEX_REPORT_PREFIXES = (
    "kontospesifikasjon",
    "bilagsoversikt",
    "saldobalanse",
    "kundespesifikasjon",
    "leverandørspesifikasjon",
    "leverandorspesifikasjon",
    "ansattspesifikasjon",
)
_MAX_SNIFF_XLSX_BYTES = 50 * 1024 * 1024


def _clean_filename(raw: str | None, fallback: str) -> str:
    """Strip NUL/C0/control bytes from untrusted filenames before DB/JSONB storage."""
    if not raw:
        return fallback
    cleaned = "".join(ch for ch in raw if ch.isprintable()).strip()
    return cleaned[:255] or fallback


@dataclass(frozen=True)
class KeptFile:
    #: The name the person knows it by: the upload's, or the SAF-T file's inside a ZIP.
    filename: str
    key: str
    #: The file's size as the person knows it: the upload's, or the XML's inside a ZIP.
    size: int
    #: A file the import reads, or an export kept whole for its documents.
    kind: FileKind = FileKind.READ


async def keep_saft_files(
    store: WorkingStore,
    purpose: ImportPurpose,
    uploads: Sequence[UploadFile],
    *,
    format_override: str = "auto",
    software_hint: str | None = None,
    fra_aar: int | None = None,
) -> list[KeptFile]:
    """Store every ledger export in ``uploads`` (SAF-T, Tripletex CSV, SIE4, GBAT10, CSV/XLSX)."""
    if not uploads:
        raise InvalidSaftFileError("velg regnskapsfilene fra det gamle programmet først")
    fmt = (format_override or "auto").strip().lower()
    if fmt not in formats.LEDGER_FORMAT_OVERRIDES:
        raise InvalidSaftFileError(f"ukjent eksportformat: «{format_override}»")
    for upload in uploads:
        _check_size(upload, MAX_UPLOAD_BYTES, InvalidSaftFileError)
    kept: list[KeptFile] = []
    skipped_years: list[int] = []
    try:
        remaining = list(uploads)
        # If the user unpacked Tripletex's «Årsregnskap» ZIP and dropped the
        # loose monthly CSVs together, bundle them into one ZIP so
        # Kontospesifikasjon, Bilagsoversikt and Saldobalanse cross-join cleanly.
        if fmt in {"auto", "tripletex_csv"} and len(remaining) > 1:
            remaining = await _bundle_loose_tripletex_csvs(
                store, purpose, remaining, kept, format_override=fmt, software_hint=software_hint
            )
        for upload in remaining:
            await _keep_saft(
                store,
                purpose,
                upload,
                kept,
                format_override=fmt,
                software_hint=software_hint,
                fra_aar=fra_aar,
                skipped_years=skipped_years,
            )
        if _read(kept) == 0 and skipped_years and fra_aar is not None:
            first_y, last_y = min(skipped_years), max(skipped_years)
            span = str(first_y) if first_y == last_y else f"{first_y}\u2013{last_y}"
            raise InvalidSaftFileError(
                f"ingen av SAF-T-filene gjelder fra og med {fra_aar} (filene gjelder {span}). "
                "Velg et tidligere startår, eller la startår stå tomt"
            )
        _check_count(purpose, _read(kept))
    except BaseException:
        await run_uninterruptible(forget(store, [file.key for file in kept]))
        raise
    return kept


async def keep_printouts(store: WorkingStore, uploads: Sequence[UploadFile]) -> list[KeptFile]:
    """The printouts as they came, PDFs for pypdf to read whole later."""
    if not uploads:
        raise InvalidPrintoutError("velg utskriften av bilagene først")
    if len(uploads) > printout.MAX_FILES:
        raise InvalidPrintoutError(
            f"Myntos leser høyst {printout.MAX_FILES} utskrifter i samme opplasting. Last opp "
            "resten etterpå"
        )
    known_total = 0
    for upload in uploads:
        _check_size(upload, printout.MAX_UPLOAD_BYTES, InvalidPrintoutError)
        if upload.size is not None:
            known_total += upload.size
            if known_total > printout.MAX_UPLOAD_BYTES:
                name = upload.filename or "utskriften"
                raise InvalidPrintoutError(
                    f"«{name}» er større enn {_size(printout.MAX_UPLOAD_BYTES)}. "
                    "Skriv ut en kortere periode om gangen"
                )
        await asyncio.to_thread(_refuse_unless_pdf, upload.file, upload.filename or "Filen")
    kept: list[KeptFile] = []
    total_stored = 0
    try:
        for index, upload in enumerate(uploads):
            filename = _clean_filename(upload.filename, f"utskrift-{index + 1}.pdf")
            remaining = max(0, printout.MAX_UPLOAD_BYTES - total_stored)
            stored = await store.save(
                _pieces(
                    upload.file,
                    max_bytes=remaining,
                    error_cls=InvalidPrintoutError,
                    name=filename,
                )
            )
            total_stored += stored.size
            kept.append(
                KeptFile(
                    filename=filename,
                    key=stored.key,
                    size=stored.size,
                )
            )
    except BaseException:
        await run_uninterruptible(forget(store, [file.key for file in kept]))
        raise
    return kept


async def forget(store: WorkingStore, keys: Sequence[str], *, raise_on_error: bool = False) -> int:
    """Delete ``keys`` from the store, returning how many were removed.

    Interactive callers leave ``raise_on_error=False`` because the daily sweep
    retries failed deletes; the daily sweep itself sets ``raise_on_error=True``
    so a broken R2 delete permission reaches ``/drift/``.
    """
    deleted = 0
    first_error: Exception | None = None
    for key in keys:
        try:
            await store.delete(key)
            deleted += 1
        except Exception as error:
            if raise_on_error:
                if first_error is None:
                    first_error = error
            else:
                logger.warning(
                    "Could not delete working copy %s; the sweep will", key, exc_info=True
                )
    if first_error is not None:
        raise first_error
    return deleted


def _check_size(
    upload: UploadFile, limit: int, error: type[InvalidSaftFileError | InvalidPrintoutError]
) -> None:
    name = upload.filename or "filen"
    if upload.size is not None and upload.size > limit:
        logger.error(
            "SAF-T upload rejected: file size exceeded limit (kind=%s, bytes=%d, limit=%d)",
            "printout" if error is InvalidPrintoutError else "saft",
            upload.size,
            limit,
        )
        if error is InvalidPrintoutError:
            raise error(
                f"«{name}» er større enn {_size(limit)}. Skriv ut en kortere periode om gangen"
            )
        raise error(f"«{name}» er større enn {_size(limit)}, det største Myntos tar imot")
    if upload.size == 0:
        raise error(f"«{name}» er tom")


def _size(limit: int) -> str:
    gigabytes, rest = divmod(limit, 1024**3)
    return f"{gigabytes} GB" if gigabytes and not rest else f"{limit // 1024**2} MB"


def _read(kept: Sequence[KeptFile]) -> int:
    """How many of ``kept`` the import reads: the SAF-T files, not an export kept whole."""
    return sum(1 for file in kept if file.kind is FileKind.READ)


def _check_count(purpose: ImportPurpose, count: int) -> None:
    if purpose is ImportPurpose.SAMMENLIGNING and count != 1:
        raise InvalidSaftFileError(
            "sammenligningen leser bare ett år: SAF-T-filen for året det gamle programmet "
            f"fører nå. Her er det {count}"
        )
    if count > move.MAX_FILES:
        logger.error(
            "SAF-T upload rejected: file count exceeded MAX_FILES (count=%d, limit=%d)",
            count,
            move.MAX_FILES,
        )
        raise InvalidSaftFileError(
            f"Myntos leser høyst {move.MAX_FILES} SAF-T-filer, en for hvert år. "
            "Velg et startår under «Flere valg» for å hente inn nyere år"
        )


def _meta_header(format_override: str, software_hint: str | None) -> bytes:
    # Always emit a header for non-SAF-T payloads (even when auto/None) so raw
    # user bytes beginning with META_PREFIX can never spoof format/software hints
    # or trigger unbounded header scanning in ledger_worker.
    payload = json.dumps(
        {"format": format_override, "software": software_hint}, ensure_ascii=True
    ).encode("utf-8")
    return META_PREFIX + payload + b"\n"


def _is_tripletex_companion_csv(name: str, sample: bytes) -> bool:
    if formats.is_tripletex_ledger_csv(sample):
        return True
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return base.endswith(".csv") and base.startswith(_TRIPLETEX_REPORT_PREFIXES)


async def _bundle_loose_tripletex_csvs(
    store: WorkingStore,
    purpose: ImportPurpose,
    uploads: list[UploadFile],
    kept: list[KeptFile],
    *,
    format_override: str,
    software_hint: str | None,
) -> list[UploadFile]:
    """Bundle loose Tripletex report CSVs uploaded together into one ZIP."""
    tagged: list[tuple[UploadFile, bool, bool]] = []
    for upload in uploads:
        name = upload.filename or ""
        head = await asyncio.to_thread(_peek, upload.file, 8192)
        if head.startswith((_ZIP, b"%PDF")):
            tagged.append((upload, False, False))
            continue
        is_ledger = formats.is_tripletex_ledger_csv(
            head
        ) and not formats.is_tripletex_subledger_filename(name)
        is_companion = is_ledger or _is_tripletex_companion_csv(name, head)
        tagged.append((upload, is_ledger, is_companion))
    has_ledger = any(is_ledger for _, is_ledger, _ in tagged)
    companions = [u for u, _, is_comp in tagged if is_comp]
    if not has_ledger or len(companions) < 2:
        return uploads
    _check_count(purpose, _read(kept) + 1)
    buf = io.BytesIO()
    total_raw = 0
    used_names: set[str] = set()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, upload in enumerate(companions):
            raw_base = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
            base = _clean_filename(raw_base, f"tripletex-{idx + 1}.csv")
            if base in {".", ".."}:
                base = f"tripletex-{idx + 1}.csv"
            if not base.lower().endswith(".csv"):
                base = f"{base}.csv"
            member_name = base
            suffix_num = idx + 1
            while member_name.lower() in used_names:
                member_name = f"{base[:-4]}-{suffix_num}.csv"
                suffix_num += 1
            used_names.add(member_name.lower())
            remaining = reader.MAX_UPLOAD_BYTES - total_raw
            data = await asyncio.to_thread(_read_bounded_seek0, upload.file, remaining)
            if data is None:
                raise InvalidSaftFileError(
                    "Tripletex CSV-filene er til sammen større enn 200 MB. "
                    "Last opp ett år om gangen"
                )
            total_raw += len(data)
            zf.writestr(member_name, data)
    buf.seek(0)
    prefix = _meta_header(
        "tripletex_csv" if format_override == "tripletex_csv" else "auto",
        software_hint,
    )
    stored, size = await _gzipped_into(store, buf, "tripletex-csv-eksport.zip", prefix=prefix)
    kept.append(KeptFile(filename="tripletex-csv-eksport.zip", key=stored.key, size=size))
    companion_ids = {id(u) for u in companions}
    return [u for u in uploads if id(u) not in companion_ids]


def _has_binary_documents(archive: zipfile.ZipFile) -> bool:
    for info in archive.infolist():
        if info.is_dir() or "__MACOSX/" in info.filename:
            continue
        if info.filename.lower().endswith(_DOC_EXTS):
            return True
    return False


_MAX_SNIFF_MEMBERS = 100
_MAX_SNIFF_TOTAL_BYTES = 64 * 1024 * 1024


def _read_bounded_seek0(file: BinaryIO, max_bytes: int) -> bytes | None:
    """Read ``file`` in 64 KiB chunks, aborting immediately past ``max_bytes`` (SEC-11)."""
    file.seek(0)
    pieces: list[bytes] = []
    total = 0
    while chunk := file.read(65536):
        total += len(chunk)
        if total > max_bytes:
            file.seek(0)
            return None
        pieces.append(chunk)
    file.seek(0)
    return b"".join(pieces)


def _non_saft_zip_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Find non-SAF-T ledger files inside a ZIP (SIE4, GBAT10, journal CSV/XLSX)."""
    found: list[zipfile.ZipInfo] = []
    probed = 0
    total_sniffed = 0
    for info in sorted(archive.infolist(), key=lambda item: item.filename):
        name = info.filename
        if info.is_dir() or "__MACOSX/" in name or info.flag_bits & 0x1:
            continue
        if not name.lower().endswith(_NON_SAFT_LEDGER_EXTS):
            continue
        if info.file_size == 0 or info.file_size > _MAX_SNIFF_XLSX_BYTES:
            continue
        if probed >= _MAX_SNIFF_MEMBERS or total_sniffed >= _MAX_SNIFF_TOTAL_BYTES:
            logger.error(
                "SAF-T intake truncated: non-SAF-T ZIP sniff cap reached "
                "(probed=%d, max_members=%d, bytes=%d)",
                probed,
                _MAX_SNIFF_MEMBERS,
                total_sniffed,
            )
            break
        probed += 1
        try:
            with archive.open(info) as member:
                if name.lower().endswith(".xlsx"):
                    budget = min(_MAX_SNIFF_XLSX_BYTES, _MAX_SNIFF_TOTAL_BYTES - total_sniffed)
                    sample = member.read(budget + 1)
                    if len(sample) > budget:
                        continue
                else:
                    sample = member.read(65536)
        except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError):
            continue
        total_sniffed += len(sample)
        detected_fmt = formats.can_parse_as_ledger(sample)
        if detected_fmt == "tripletex_csv" and formats.is_tripletex_subledger_filename(name):
            continue
        if detected_fmt is not None:
            found.append(info)
            if len(found) > move.MAX_FILES:
                break
    return found


def _before_start_year(span: tuple[int, int] | None, fra_aar: int | None) -> bool:
    return fra_aar is not None and span is not None and span[0] < fra_aar and span[1] < fra_aar


def _filter_saft_members_by_year(
    archive: zipfile.ZipFile, members: list[zipfile.ZipInfo], fra_aar: int
) -> tuple[list[zipfile.ZipInfo], list[int]]:
    selected: list[zipfile.ZipInfo] = []
    skipped: list[int] = []
    for info in members:
        try:
            with archive.open(info) as member:
                span = reader.saft_header_year_span(member)
        except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError):
            span = None
        if span is not None and _before_start_year(span, fra_aar):
            skipped.append(span[0])
            if span[1] != span[0]:
                skipped.append(span[1])
            continue
        selected.append(info)
    return selected, skipped


def _filter_nested_saft_by_year(
    archive: zipfile.ZipFile, nested: list[reader.NestedSaftMember], fra_aar: int
) -> tuple[list[reader.NestedSaftMember], list[int]]:
    selected: list[reader.NestedSaftMember] = []
    skipped: list[int] = []
    for item in nested:
        try:
            with reader.open_nested_saft_stream(archive, item) as nested_stream:
                span = reader.saft_header_year_span(nested_stream)
        except (
            InvalidSaftFileError,
            zipfile.BadZipFile,
            EOFError,
            zlib.error,
            RuntimeError,
            NotImplementedError,
        ):
            span = None
        if span is not None and _before_start_year(span, fra_aar):
            skipped.append(span[0])
            if span[1] != span[0]:
                skipped.append(span[1])
            continue
        selected.append(item)
    return selected, skipped


async def _keep_saft(
    store: WorkingStore,
    purpose: ImportPurpose,
    upload: UploadFile,
    kept: list[KeptFile],
    *,
    format_override: str = "auto",
    software_hint: str | None = None,
    fra_aar: int | None = None,
    skipped_years: list[int] | None = None,
) -> None:
    """Store the ledger files of one upload, appending each to ``kept`` as it is stored."""
    name = _clean_filename(upload.filename, "saft.xml")
    head = await asyncio.to_thread(_head, upload.file)
    if not head:
        raise InvalidSaftFileError(f"«{name}» er tom")
    if head != _ZIP:
        if format_override in {"kronel_dump", "myntos_dump"}:
            raise InvalidSaftFileError(f"«{name}» er ikke en gyldig regnskapsdump (.zip)")
        if head == b"%PDF":
            # Printouts go to «Vedlegg fra Tripletex» with printout_not_saft.
            await asyncio.to_thread(reader.refuse_unless_saft, upload.file, f"«{name}»")
            return
        element = await asyncio.to_thread(_sniff_xml_root, upload.file)
        if element is not None:
            # XML file: must be AuditFile (SAF-T). Camt / EHF / other XML
            # produce their specific Norwegian refusals.
            await asyncio.to_thread(reader.refuse_unless_saft, upload.file, f"«{name}»")
            if fra_aar is not None:
                span = await asyncio.to_thread(_sniff_saft_year_span, upload.file)
                if span is not None and _before_start_year(span, fra_aar):
                    if skipped_years is not None:
                        skipped_years.append(span[0])
                        if span[1] != span[0]:
                            skipped_years.append(span[1])
                    return
            _check_count(purpose, _read(kept) + 1)
            stored, size = await _gzipped_into(store, upload.file, name)
            kept.append(KeptFile(filename=name, key=stored.key, size=size))
            return
        if format_override != "saft":
            sample = await asyncio.to_thread(_peek, upload.file, 65536)
            detected = await asyncio.to_thread(formats.can_parse_as_ledger, sample)
            if detected == "tripletex_csv" and formats.is_tripletex_subledger_filename(name):
                detected = None
            explicit_text = format_override in {"tripletex_csv", "sie4", "gbat10", "journal_csv"}
            if detected is not None or explicit_text:
                _check_size(upload, reader.MAX_UPLOAD_BYTES, InvalidSaftFileError)
                _check_count(purpose, _read(kept) + 1)
                prefix = _meta_header(format_override, software_hint)
                stored, size = await _gzipped_into(
                    store,
                    upload.file,
                    name,
                    prefix=prefix,
                    max_bytes=reader.MAX_UPLOAD_BYTES,
                )
                kept.append(KeptFile(filename=name, key=stored.key, size=size))
                return
        # Not XML and not a recognised non-SAF-T ledger export: keep exact refusal.
        await asyncio.to_thread(reader.refuse_unless_saft, upload.file, f"«{name}»")
        return

    try:
        archive = await asyncio.to_thread(zipfile.ZipFile, upload.file)
    except zipfile.BadZipFile as error:
        raise InvalidSaftFileError(
            f"«{name}» kan ikke åpnes som ZIP. Last den ned på nytt"
        ) from error

    try:
        # 0. Portable Kronel or Myntos regnskap-dump v1.0 ZIP (no SAF-T needed).
        # Checked before SAF-T so explicit format overrides fail fast with a clear
        # message and the lightweight JSON tables go to FileKind.READ while the
        # full ZIP (with PDFs/images) streams untouched to FileKind.EXPORT.
        if format_override != "saft":
            dump_meta = await asyncio.to_thread(formats.inspect_regnskap_dump_zip, archive)
            if dump_meta is not None or format_override in {"kronel_dump", "myntos_dump"}:
                if dump_meta is None:
                    raise InvalidSaftFileError(
                        f"«{name}» er ikke en gyldig regnskapsdump (mangler manifest.json "
                        "eller data/bilag.json)"
                    )
                if format_override == "kronel_dump" and dump_meta.source_program != "kronel":
                    raise InvalidSaftFileError(
                        f"«{name}» er en Myntos-dump, ikke en Kronel-dump. "
                        "Bruk «Automatisk gjenkjenning» eller velg «Myntos regnskapsdump (ZIP)» "
                        "under Eksportformat i stedet"
                    )
                if format_override == "myntos_dump" and dump_meta.source_program != "myntos":
                    raise InvalidSaftFileError(
                        f"«{name}» er en Kronel-dump, ikke en Myntos-dump. "
                        "Bruk «Automatisk gjenkjenning» eller velg «Kronel regnskapsdump (ZIP)» "
                        "under Eksportformat i stedet"
                    )
                _check_count(purpose, _read(kept) + 1)
                bundle = await asyncio.to_thread(formats.extract_ledger_bundle, archive)
                eff_fmt = "kronel_dump" if dump_meta.source_program == "kronel" else "myntos_dump"
                prefix = _meta_header(eff_fmt, dump_meta.source_program_name)
                stored, size = await _gzipped_into(
                    store,
                    io.BytesIO(bundle),
                    name,
                    prefix=prefix,
                    max_bytes=reader.MAX_UPLOAD_BYTES,
                )
                kept.append(KeptFile(filename=name, key=stored.key, size=size))
                if purpose is ImportPurpose.IMPORT:
                    await asyncio.to_thread(upload.file.seek, 0)
                    exp_stored = await store.save(
                        _pieces(
                            upload.file,
                            max_bytes=MAX_UPLOAD_BYTES,
                            error_cls=InvalidSaftFileError,
                            name=name,
                        )
                    )
                    kept.append(
                        KeptFile(
                            filename=name,
                            key=exp_stored.key,
                            size=exp_stored.size,
                            kind=FileKind.EXPORT,
                        )
                    )
                return

        # 1. Standard SAF-T XML(s) directly inside the ZIP (Tripletex, Fiken, etc.)
        members = await asyncio.to_thread(reader.saft_members, archive)
        if members:
            selected_members = members
            if fra_aar is not None:
                selected_members, skipped = await asyncio.to_thread(
                    _filter_saft_members_by_year, archive, members, fra_aar
                )
                if skipped_years is not None:
                    skipped_years.extend(skipped)
                if not selected_members:
                    return
            # Counted before anything is unpacked: a ZIP of a thousand SAF-T files is
            # refused for being a thousand, not after the first batch is stored.
            _check_count(purpose, _read(kept) + len(selected_members))
            for info in selected_members:
                member_name = _clean_filename(info.filename.rsplit("/", 1)[-1], "saft.xml")
                try:
                    member = await asyncio.to_thread(archive.open, info)
                    with member:
                        stored, size = await _gzipped_into(store, member, member_name)
                except (
                    zipfile.BadZipFile,
                    EOFError,
                    zlib.error,
                    RuntimeError,
                    NotImplementedError,
                ) as error:
                    logger.error(
                        "SAF-T ZIP extraction failed during intake (stage=%s, exc=%s)",
                        "saft_member",
                        type(error).__name__,
                    )
                    raise InvalidSaftFileError(
                        f"«{member_name}» i «{name}» kan ikke pakkes ut. Last ZIP-filen ned på nytt"
                    ) from error
                kept.append(KeptFile(filename=member_name, key=stored.key, size=size))
            if purpose is ImportPurpose.IMPORT and await asyncio.to_thread(
                export_archive.has_documents, archive, members
            ):
                # After the SAF-T files, so a ZIP refused for them is never copied.
                # Pass all SAF-T ``members`` (not only ``selected_members``) so a
                # SAF-T-only ZIP with earlier years skipped by ``fra_aar`` is not
                # mistaken for an export containing non-SAF-T documents.
                await asyncio.to_thread(upload.file.seek, 0)
                stored = await store.save(
                    _pieces(
                        upload.file,
                        max_bytes=MAX_UPLOAD_BYTES,
                        error_cls=InvalidSaftFileError,
                        name=name,
                    )
                )
                kept.append(
                    KeptFile(filename=name, key=stored.key, size=stored.size, kind=FileKind.EXPORT)
                )
            return

        # 2. One-level nested SAF-T ZIPs (e.g. Visma eAccounting complete export)
        nested = await asyncio.to_thread(reader.nested_saft_members, archive)
        if nested:
            selected_nested = nested
            if fra_aar is not None:
                selected_nested, skipped = await asyncio.to_thread(
                    _filter_nested_saft_by_year, archive, nested, fra_aar
                )
                if skipped_years is not None:
                    skipped_years.extend(skipped)
                if not selected_nested:
                    return
            _check_count(purpose, _read(kept) + len(selected_nested))
            for item in selected_nested:
                display_name = _clean_filename(item.display_name, "saft.xml")
                try:
                    ctx = reader.open_nested_saft_stream(archive, item)
                    nested_stream = await asyncio.to_thread(ctx.__enter__)
                    try:
                        stored, size = await _gzipped_into(store, nested_stream, display_name)
                    finally:
                        await asyncio.to_thread(ctx.__exit__, None, None, None)
                except (
                    zipfile.BadZipFile,
                    EOFError,
                    zlib.error,
                    RuntimeError,
                    NotImplementedError,
                ) as error:
                    logger.error(
                        "SAF-T ZIP extraction failed during intake (stage=%s, exc=%s)",
                        "nested_saft_member",
                        type(error).__name__,
                    )
                    raise InvalidSaftFileError(
                        f"«{display_name}» i «{name}» kan ikke pakkes ut. "
                        "Last ZIP-filen ned på nytt"
                    ) from error
                kept.append(KeptFile(filename=display_name, key=stored.key, size=size))
            outer_taken = [item.outer for item in nested]
            if purpose is ImportPurpose.IMPORT and await asyncio.to_thread(
                export_archive.has_documents, archive, outer_taken
            ):
                await asyncio.to_thread(upload.file.seek, 0)
                stored = await store.save(
                    _pieces(
                        upload.file,
                        max_bytes=MAX_UPLOAD_BYTES,
                        error_cls=InvalidSaftFileError,
                        name=name,
                    )
                )
                kept.append(
                    KeptFile(filename=name, key=stored.key, size=stored.size, kind=FileKind.EXPORT)
                )
            return

        # 3. Non-SAF-T ledger formats packaged as ZIP/OOXML (XLSX, Tripletex CSV, zipped ledger)
        if format_override != "saft":
            lower_names = [info.filename.lower() for info in archive.infolist()]
            is_workbook = "xl/workbook.xml" in lower_names
            if is_workbook:
                raw_xlsx = await asyncio.to_thread(
                    _read_bounded_seek0, upload.file, _MAX_SNIFF_XLSX_BYTES
                )
                if raw_xlsx is not None:
                    detected = await asyncio.to_thread(formats.can_parse_as_ledger, raw_xlsx)
                    if detected == "journal_xlsx" or format_override == "journal_xlsx":
                        _check_count(purpose, _read(kept) + 1)
                        prefix = _meta_header(format_override, software_hint)
                        stored, size = await _gzipped_into(
                            store,
                            io.BytesIO(raw_xlsx),
                            name,
                            prefix=prefix,
                            max_bytes=reader.MAX_UPLOAD_BYTES,
                        )
                        kept.append(KeptFile(filename=name, key=stored.key, size=size))
                        return
            elif format_override == "tripletex_csv" or await asyncio.to_thread(
                formats.is_tripletex_dump_zip, archive
            ):
                _check_size(upload, reader.MAX_UPLOAD_BYTES, InvalidSaftFileError)
                _check_count(purpose, _read(kept) + 1)
                await asyncio.to_thread(upload.file.seek, 0)
                prefix = _meta_header(format_override, software_hint)
                stored, size = await _gzipped_into(
                    store,
                    upload.file,
                    name,
                    prefix=prefix,
                    max_bytes=reader.MAX_UPLOAD_BYTES,
                )
                kept.append(KeptFile(filename=name, key=stored.key, size=size))
                if purpose is ImportPurpose.IMPORT and await asyncio.to_thread(
                    _has_binary_documents, archive
                ):
                    await asyncio.to_thread(upload.file.seek, 0)
                    exp_stored = await store.save(
                        _pieces(
                            upload.file,
                            max_bytes=MAX_UPLOAD_BYTES,
                            error_cls=InvalidSaftFileError,
                            name=name,
                        )
                    )
                    kept.append(
                        KeptFile(
                            filename=name,
                            key=exp_stored.key,
                            size=exp_stored.size,
                            kind=FileKind.EXPORT,
                        )
                    )
                return
            else:
                ledger_members = await asyncio.to_thread(_non_saft_zip_members, archive)
                if ledger_members:
                    _check_count(purpose, _read(kept) + len(ledger_members))
                    prefix = _meta_header(format_override, software_hint)
                    for info in ledger_members:
                        member_name = _clean_filename(info.filename.rsplit("/", 1)[-1], "fil")
                        try:
                            member = await asyncio.to_thread(archive.open, info)
                            with member:
                                stored, size = await _gzipped_into(
                                    store,
                                    member,
                                    member_name,
                                    prefix=prefix,
                                    max_bytes=reader.MAX_UPLOAD_BYTES,
                                )
                        except (
                            zipfile.BadZipFile,
                            EOFError,
                            zlib.error,
                            RuntimeError,
                            NotImplementedError,
                        ) as error:
                            logger.error(
                                "SAF-T ZIP extraction failed during intake (stage=%s, exc=%s)",
                                "non_saft_ledger_member",
                                type(error).__name__,
                            )
                            raise InvalidSaftFileError(
                                f"«{member_name}» i «{name}» kan ikke pakkes ut. "
                                "Last ZIP-filen ned på nytt"
                            ) from error
                        kept.append(KeptFile(filename=member_name, key=stored.key, size=size))
                    if purpose is ImportPurpose.IMPORT and await asyncio.to_thread(
                        export_archive.has_documents, archive, ledger_members
                    ):
                        await asyncio.to_thread(upload.file.seek, 0)
                        exp_stored = await store.save(
                            _pieces(
                                upload.file,
                                max_bytes=MAX_UPLOAD_BYTES,
                                error_cls=InvalidSaftFileError,
                                name=name,
                            )
                        )
                        kept.append(
                            KeptFile(
                                filename=name,
                                key=exp_stored.key,
                                size=exp_stored.size,
                                kind=FileKind.EXPORT,
                            )
                        )
                    return

        reason = reader.without_saft(archive)
        if _SAFT_NAME_RE.search(name):
            infos = [
                info
                for info in archive.infolist()
                if not info.is_dir() and "__MACOSX/" not in info.filename
            ]
            lower_info_names = {info.filename.lower() for info in infos}
            xml_infos = [info for info in infos if info.filename.lower().endswith(".xml")]
            nested_zip_count = sum(1 for info in infos if info.filename.lower().endswith(".zip"))
            if "xl/workbook.xml" not in lower_info_names and not any(
                bool(info.flag_bits & 0x1) for info in xml_infos
            ):
                logger.error(
                    "SAF-T-named ZIP archive rejected during intake "
                    "(members=%d, xml_count=%d, nested_zip_count=%d)",
                    len(infos),
                    len(xml_infos),
                    nested_zip_count,
                )
        if name.lower().startswith("fiken-"):
            # Fiken's own names: fiken-bilag-…, fiken-dokumenter-…, fiken-lønn-…
            # sit beside fiken-komplett-… on the page the person was on.
            reason += (
                ". Fra Fiken er det «Komplett eksport» og SAF-T-filen for hvert år som har "
                "regnskapet i seg"
            )
        raise InvalidSaftFileError(f"«{name}» {reason}")
    finally:
        await asyncio.to_thread(archive.close)


def _head(source: IO[bytes]) -> bytes:
    head = source.read(4)
    source.seek(0)
    return head


def _peek(source: IO[bytes], size: int) -> bytes:
    data = source.read(size)
    source.seek(0)
    return data


def _sniff_xml_root(source: IO[bytes]) -> tuple[str, str] | None:
    element = reader.document_element(source)
    source.seek(0)
    return element


def _sniff_saft_year_span(source: IO[bytes]) -> tuple[int, int] | None:
    span = reader.saft_header_year_span(source)
    source.seek(0)
    return span


def _refuse_unless_pdf(source: IO[bytes], name: str) -> None:
    """A printout is a PDF. A SAF-T file sent here is told where it goes, with a code of its own."""
    head = _head(source)
    if head == b"%PDF":
        return
    element = None if head == _ZIP else reader.document_element(source)
    source.seek(0)
    if head == _ZIP or (element is not None and element[1] == "AuditFile"):
        raise SaftNotPrintoutError(
            f"«{name}» er en SAF-T-fil eller en ZIP, ikke en utskrift av bilag. SAF-T-filene "
            "lastes opp under «Last opp SAF-T-filene»"
        )
    raise InvalidPrintoutError(f"«{name}» er ikke en PDF. Last opp utskriften av bilagene som PDF")


async def _gzipped_into(
    store: WorkingStore,
    source: reader.Readable,
    name: str,
    *,
    prefix: bytes = b"",
    max_bytes: int = reader.MAX_DOCUMENT_BYTES,
) -> tuple[Stored, int]:
    """Copy ``source`` into the store gzip-compressed: stored copy and uncompressed size."""
    read = 0

    async def pieces() -> AsyncIterator[bytes]:
        nonlocal read
        compressor = zlib.compressobj(1, zlib.DEFLATED, 31)
        if prefix and (head_piece := await asyncio.to_thread(compressor.compress, prefix)):
            yield head_piece
        while raw := await asyncio.to_thread(source.read, _STEP):
            read += len(raw)
            if read > max_bytes:
                # The reader would stop here too, after the copy; a ZIP's
                # member can unpack to far more than its upload.
                logger.error(
                    "SAF-T upload rejected: payload exceeded max_bytes during intake "
                    "(bytes=%d, limit=%d)",
                    read,
                    max_bytes,
                )
                if max_bytes == reader.MAX_DOCUMENT_BYTES:
                    raise InvalidSaftFileError(
                        f"«{name}» er mer enn 1 GB XML, og så mye leser ikke Myntos fra en "
                        "SAF-T-fil. Ta ut SAF-T-filen for en kortere periode"
                    )
                raise InvalidSaftFileError(
                    f"«{name}» er større enn {_size(max_bytes)}, det største Myntos tar imot "
                    "for dette filformatet"
                )
            if piece := await asyncio.to_thread(compressor.compress, raw):
                yield piece
        yield compressor.flush()

    stored = await store.save(pieces())
    return stored, read


async def _pieces(
    source: IO[bytes],
    *,
    max_bytes: int | None = None,
    error_cls: type[InvalidSaftFileError | InvalidPrintoutError] = InvalidSaftFileError,
    name: str = "filen",
) -> AsyncIterator[bytes]:
    total = 0
    while piece := await asyncio.to_thread(source.read, _STEP):
        total += len(piece)
        if max_bytes is not None and total > max_bytes:
            logger.error(
                "SAF-T upload rejected: file size exceeded limit (kind=%s, bytes=%d, limit=%d)",
                "printout" if error_cls is InvalidPrintoutError else "saft",
                total,
                max_bytes,
            )
            if error_cls is InvalidPrintoutError:
                raise error_cls(
                    f"«{name}» er større enn {_size(max_bytes)}. "
                    "Skriv ut en kortere periode om gangen"
                )
            raise error_cls(
                f"«{name}» er større enn {_size(max_bytes)}, det største Myntos tar imot"
            )
        yield piece
