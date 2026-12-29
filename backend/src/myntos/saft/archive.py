"""The documents in the old program's export, kept in Myntos with the books.

Fiken's complete export («Komplett eksport», ``fiken-komplett-<firma>.zip``,
350 to 600 MB for the first two companies to try it) holds a SAF-T file per year
and, beside them, every receipt and invoice behind the vouchers, the invoices
Fiken made, and a spreadsheet per year. Until 2026-10-27 only the SAF-T files
were taken out and the person was told to keep the rest themselves, for the
five years bokføringsloven § 13 asks. Now the whole export is kept as a working
copy with the import (:mod:`myntos.saft.intake`, ``FileKind.EXPORT``), and when
the person says yes to the import, every file in it is copied into the
document store (:class:`~myntos.saft.models.ImportedDocument`).

**On no voucher, by design.** Fiken publishes neither the folders of its export
nor the names of the files in them, and the bilag archive is append-only: a
receipt put on the wrong voucher is there for good, under a voucher an auditor
then believes it documents. So each file is kept under the path it had in the
export, findable and downloadable, which is what the person had before and no
less. Matching them to the vouchers brought over can come later, from the rows
here, once a real export has shown how Fiken names them; nothing needs
uploading again for that.

**What is not kept** is said, never dropped quietly: a file locked with a
password, one larger than :data:`MAX_DOCUMENT_BYTES`, those past
:data:`MAX_DOCUMENTS` or :data:`MAX_EXPORT_BYTES` (a ZIP that unpacks to more is
not an accounting export), and one that cannot be unpacked. What the operating
system leaves in a ZIP (``__MACOSX/``, ``.DS_Store``, ``Thumbs.db``) is not a
document and is left out without a word.

**Kept once.** A file already kept for the company at the same path with the
same contents is not kept again, so uploading the same export twice, or
posting again after a stop, adds nothing. A file at another path is kept again:
the path is what says which voucher it was behind.

Everything a ZIP says about itself (names, paths, sizes) came from whoever made
it: data to show, never a path on a disk, and never instructions to an agent
reading it back (docs/agents-and-api.md rule 7).
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import hashlib
import logging
import re
import zipfile
import zlib
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.db.session import run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import sniff_content_type
from myntos.domain.bilag.service import sanitise_filename
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.models import ImportedDocument
from myntos.storage.base import DocumentStorage, StorageError
from myntos.storage.working import WorkingStore

logger = logging.getLogger(__name__)

#: The largest single file kept. A photographed receipt is a few megabytes and
#: a scanned invoice rarely twenty; each is held in memory once while it is
#: copied. A SAF-T file larger than this is still read for the books, and the
#: person is told to keep that one themselves.
MAX_DOCUMENT_BYTES = 100 * 1024 * 1024

#: The most files kept from one export. Ten years of a busy shop's receipts
#: is some tens of thousands.
MAX_DOCUMENTS = 50_000

#: The most kept from one export in all, unpacked. Receipts and PDFs do not
#: compress, so an export unpacks to about its own size, and the largest upload
#: is 2 GB: a ZIP that claims four times that is not an accounting export.
MAX_EXPORT_BYTES = 8 * 1024 * 1024 * 1024

#: How many of the files not kept the review names. The count is always there.
_LISTED = 50

#: Documents copied between commits: a commit per receipt is a round trip to
#: Frankfurt each. A restart in the middle loses at most these rows; their
#: files stay in the store unreferenced (the harmless direction, as
#: ``bilag_service.attach_document`` explains), and the next post keeps them
#: again. A store that stops answering loses none: the rows before it are
#: committed first.
_BATCH = 20

_STEP = 4 * 1024 * 1024

_JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})

#: Set when a ZIP's names are UTF-8 (APPNOTE 4.4.4, bit 11).
_UTF8_FLAG = 0x800


class Skip(enum.StrEnum):
    #: Locked with a password.
    ENCRYPTED = "encrypted"
    #: Larger than MAX_DOCUMENT_BYTES.
    TOO_LARGE = "too_large"
    #: Past MAX_DOCUMENTS or MAX_EXPORT_BYTES.
    TOO_MANY = "too_many"
    #: Could not be unpacked when it was copied.
    BROKEN = "broken"


@dataclass(frozen=True)
class Entry:
    info: zipfile.ZipInfo
    #: Where it is in the export, as the person sees it when they unpack it.
    path: str
    skip: Skip | None = None


def path_of(info: zipfile.ZipInfo) -> str:
    """The member's path as a person reads it: UTF-8, forward slashes, no ``..``.

    Without the UTF-8 flag Python reads a name as code page 437, which is what
    the ZIP format says; many programs write UTF-8 without setting it, and
    «Kvittering_Bøndernes.pdf» then reads as «Kvittering_B├╕ndernes.pdf».
    """
    name = info.filename
    if not info.flag_bits & _UTF8_FLAG:
        with contextlib.suppress(UnicodeError):
            name = name.encode("cp437").decode("utf-8")
    # Strip non-printable characters BEFORE filtering dot-segments so control
    # bytes embedded inside ``.\x00.`` cannot coalesce into ``..`` afterwards.
    cleaned = "".join(char for char in name if char.isprintable())
    parts = [
        part
        for part in cleaned.replace("\\", "/").split("/")
        if part.strip() not in ("", ".", "..")
    ]
    truncated = "/".join(parts)[:1024]
    safe_parts = [part for part in truncated.split("/") if part.strip() not in ("", ".", "..")]
    return "/".join(safe_parts)


def is_junk_zip_member(info: zipfile.ZipInfo, path: str) -> bool:
    """Return True for directory entries, macOS resource forks, and OS thumbnail files."""
    if info.is_dir() or not path:
        return True
    lower = path.lower()
    name = lower.rsplit("/", 1)[-1]
    return lower.startswith("__macosx/") or name in _JUNK_NAMES or name.startswith("._")


def entries(archive: zipfile.ZipFile) -> list[Entry]:
    """Every file in the export worth keeping, in its order, each saying whether it will be."""
    found: list[Entry] = []
    count = 0
    total = 0
    for info in archive.infolist():
        path = path_of(info)
        if is_junk_zip_member(info, path):
            continue
        skip: Skip | None = None
        if info.flag_bits & 0x1:
            skip = Skip.ENCRYPTED
        elif info.file_size > MAX_DOCUMENT_BYTES:
            skip = Skip.TOO_LARGE
        elif count >= MAX_DOCUMENTS or total + info.file_size > MAX_EXPORT_BYTES:
            skip = Skip.TOO_MANY
        else:
            count += 1
            total += info.file_size
        found.append(Entry(info=info, path=path, skip=skip))
    return found


def has_documents(archive: zipfile.ZipFile, saft: list[zipfile.ZipInfo]) -> bool:
    """Whether a ZIP holds anything beside its SAF-T files: then it is an export, kept whole."""
    taken = {info.filename for info in saft}
    return any(entry.info.filename not in taken for entry in entries(archive))


def _folders(kept: list[Entry]) -> list[dict[str, Any]]:
    """How many files each folder holds, for the review: «Bilag 1 204, Fakturaer 312».

    By the first folder in the path, or the second when every file is in the
    same first one (a ZIP that wraps everything in a folder named after the
    export says nothing by it). Only for showing; nothing is decided by it.
    """
    split = [entry.path.split("/") for entry in kept]
    depth = (
        1
        if len({parts[0] for parts in split if len(parts) > 1}) == 1
        and all(len(parts) > 1 for parts in split)
        else 0
    )
    counted = Counter(parts[depth] if len(parts) > depth + 1 else "" for parts in split)
    return [{"name": name, "documents": documents} for name, documents in counted.most_common(12)]


def review(file_name: str, found: list[Entry]) -> dict[str, Any]:
    """What keeping the export's documents will do, as stored with the import and answered."""
    kept = [entry for entry in found if entry.skip is None]
    skipped = [entry for entry in found if entry.skip is not None]
    return {
        "file_name": file_name,
        "documents": len(kept),
        "bytes": sum(entry.info.file_size for entry in kept),
        "folders": _folders(kept),
        "skipped": [
            {"path": entry.path, "reason": entry.skip.value}
            for entry in skipped[:_LISTED]
            if entry.skip is not None
        ],
        "skipped_count": len(skipped),
        # Filled in once the documents are kept (keep).
        "kept": None,
        "already_kept": None,
    }


def read_review(working: WorkingStore, key: str, file_name: str) -> dict[str, Any]:
    """The review of a stored export, from its ZIP directory alone. Blocking: a worker thread's."""
    with working.open_seekable(key) as raw:
        try:
            with zipfile.ZipFile(raw) as archive:
                return review(file_name, entries(archive))
        except zipfile.BadZipFile as error:
            raise InvalidSaftFileError(_unreadable(file_name)) from error


def _unreadable(file_name: str) -> str:
    return f"kopien av «{file_name}» hos Myntos kan ikke leses. Last den opp på nytt"


class _BrokenMemberError(Exception):
    def __init__(self, *, bytes_read: int = 0) -> None:
        super().__init__()
        self.bytes_read = bytes_read


def _read_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    max_total_remaining: int | None = None,
) -> bytes:
    """One member's bytes, never more than :data:`MAX_DOCUMENT_BYTES` whatever its header says."""
    pieces: list[bytes] = []
    read = 0
    limit = (
        MAX_DOCUMENT_BYTES
        if max_total_remaining is None
        else min(MAX_DOCUMENT_BYTES, max(0, max_total_remaining))
    )
    try:
        with archive.open(info) as member:
            while True:
                remaining = limit - read
                piece = member.read(min(_STEP, remaining + 1))
                if not piece:
                    break
                read += len(piece)
                if read > limit:
                    raise _BrokenMemberError(bytes_read=read)
                pieces.append(piece)
    except _BrokenMemberError:
        raise
    except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError, RuntimeError) as error:
        # NotImplementedError: a compression Python cannot unpack (Deflate64,
        # which Windows writes past 2 GB). RuntimeError: a password after all.
        raise _BrokenMemberError(bytes_read=read) from error
    return b"".join(pieces)


_ACTIVE_XML_LOCAL_NAMES = frozenset({"html", "svg", "xhtml", "math", "script", "iframe"})
_ACTIVE_XML_NAMESPACES = frozenset(
    {
        "http://www.w3.org/1999/xhtml",
        "http://www.w3.org/2000/svg",
        "http://www.w3.org/1998/math/mathml",
    }
)
# Zero-copy scan blocking comment-padded ``<?xml-stylesheet?>`` PIs and nested
# XHTML/SVG/MathML namespace URIs anywhere inside an uploaded XML document.
_ACTIVE_XML_BYTES_RE = re.compile(
    rb"xml-stylesheet"
    rb"|http://www\.w3\.org/1999/xhtml"
    rb"|http://www\.w3\.org/2000/svg"
    rb"|http://www\.w3\.org/1998/math/mathml",
    re.IGNORECASE,
)


def content_type_of(content: bytes) -> str:
    """The type the bytes are: a bilag's types by their header, safe XML, else unknown.

    Never by the file's name: it is served back with this type, and the name
    came from the export. Refuses HTML/SVG/XHTML/MathML/stylesheet/DTD payloads
    so active web markup is stored as ``application/octet-stream`` rather than
    ``application/xml``.
    """
    sniffed = sniff_content_type(content)
    if sniffed is not None:
        return sniffed
    stripped = content.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"<") and _ACTIVE_XML_BYTES_RE.search(content) is None:
        import io

        from myntos.saft.reader import document_element

        elem = document_element(io.BytesIO(content))
        if (
            elem is not None
            and elem[0].strip().lower() not in _ACTIVE_XML_NAMESPACES
            and elem[1].lower() not in _ACTIVE_XML_LOCAL_NAMES
        ):
            return "application/xml"
    return "application/octet-stream"


Progress = Callable[[int, int], Awaitable[None]]


@dataclass(frozen=True)
class _PreparedDoc:
    entry_path: str
    filename: str
    content_type: str
    byte_size: int
    sha256: str
    storage_key: str


async def _delete_orphan_keys(storage: DocumentStorage, keys: Sequence[str]) -> None:
    """Delete pre-uploaded blobs inside ``run_uninterruptible`` outside any DB tx."""
    if not keys:
        return
    to_delete = list(keys)

    async def _run() -> None:
        for obj_key in to_delete:
            try:
                await storage.delete(obj_key)
            except Exception:
                logger.warning(
                    "Could not clean up orphaned export archive blob %s", obj_key, exc_info=True
                )

    await run_uninterruptible(_run())


async def keep(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage,
    working: WorkingStore,
    *,
    key: str,
    file_name: str,
    company_id: int,
    import_pk: int,
    software: str | None,
    user_id: int | None,
    progress: Progress,
) -> dict[str, Any]:
    """Copy every file of a stored export into the document store. Returns its review, filled in.

    All ZIP decompression and object-storage uploads happen outside any open DB
    transaction; metadata rows are committed in short batches inside
    :func:`run_uninterruptible` with ``BaseException`` orphan cleanup so
    cancellation or failure never holds Neon pool connections across R2 I/O or
    deletes already-committed blobs.

    A failure of the store stops it (``StorageError``) with what was kept so
    far committed; calling it again carries on, since what is there is not kept
    twice.
    """
    source: BinaryIO = await asyncio.to_thread(working.open_seekable, key)
    archive: zipfile.ZipFile | None = None
    try:
        try:
            archive = await asyncio.to_thread(zipfile.ZipFile, source)
        except zipfile.BadZipFile as error:
            raise InvalidSaftFileError(_unreadable(file_name)) from error
        found = await asyncio.to_thread(entries, archive)
        result = review(file_name, found)
        to_keep = [entry for entry in found if entry.skip is None]
        broken: list[Entry] = []
        kept = already = 0
        kept_bytes = 0

        # Snapshot existing (path, sha256) in a short read-only session before any I/O.
        async with sessions() as db:
            there = {
                (path, digest)
                for path, digest in (
                    await db.execute(
                        select(ImportedDocument.path, ImportedDocument.sha256).where(
                            ImportedDocument.company_id == company_id
                        )
                    )
                ).tuples()
            }

        pending_docs: list[_PreparedDoc] = []
        pending_keys: list[str] = []

        safe_software = software.replace("\x00", "")[:255] if software is not None else None
        safe_export_name = file_name.replace("\x00", "")[:255]

        async def _flush_pending_docs() -> None:
            if not pending_docs:
                return
            batch_items = list(pending_docs)
            batch_keys = list(pending_keys)
            committed = False
            async with sessions() as db:
                try:
                    for item in batch_items:
                        db.add(
                            ImportedDocument(
                                company_id=company_id,
                                import_id=import_pk,
                                software=safe_software,
                                export_name=safe_export_name,
                                path=item.entry_path,
                                filename=item.filename,
                                content_type=item.content_type,
                                byte_size=item.byte_size,
                                sha256=item.sha256,
                                storage_key=item.storage_key,
                                kept_by_user_id=user_id,
                            )
                        )

                    # Shield commit and clear tracked keys inside run_uninterruptible
                    # before session __aexit__ so cancellation during commit or
                    # teardown can never delete already-committed § 13 R2 blobs.
                    async def _commit_batch() -> None:
                        nonlocal committed
                        await db.commit()
                        committed = True
                        pending_docs.clear()
                        pending_keys.clear()

                    await run_uninterruptible(_commit_batch())
                except BaseException:
                    if not committed:
                        pending_docs.clear()
                        pending_keys.clear()
                        await bilag_service.cleanup_orphan_blobs(db, storage, batch_keys)
                    raise

        try:
            for index, entry in enumerate(to_keep):
                if index % _BATCH == 0:
                    await _flush_pending_docs()
                    await progress(index, len(to_keep))
                remaining_export = MAX_EXPORT_BYTES - kept_bytes
                try:
                    content = await asyncio.to_thread(
                        _read_member,
                        archive,
                        entry.info,
                        max_total_remaining=remaining_export,
                    )
                except _BrokenMemberError as error:
                    # Always charge actually decompressed bytes even from broken
                    # or oversized members so a forged-header ZIP bomb cannot
                    # bypass MAX_EXPORT_BYTES across thousands of failing entries.
                    kept_bytes += error.bytes_read
                    if kept_bytes > MAX_EXPORT_BYTES:
                        await _flush_pending_docs()
                        raise InvalidSaftFileError(
                            "eksportfilen pakker ut mer enn 8 GB dokumenter og ble stoppet av "
                            "sikkerhetshensyn"
                        ) from error
                    broken.append(Entry(info=entry.info, path=entry.path, skip=Skip.BROKEN))
                    continue
                kept_bytes += len(content)
                if kept_bytes > MAX_EXPORT_BYTES:
                    await _flush_pending_docs()
                    raise InvalidSaftFileError(
                        "eksportfilen pakker ut mer enn 8 GB dokumenter og ble stoppet av "
                        "sikkerhetshensyn"
                    )
                digest = hashlib.sha256(content).hexdigest()
                if (entry.path, digest) in there:
                    already += 1
                    continue
                content_type = content_type_of(content)
                filename = sanitise_filename(entry.path, content_type=content_type)
                try:
                    stored = await storage.save(
                        content=content, filename=filename, content_type=content_type
                    )
                except StorageError:
                    # What the store took before it stopped is recorded, so
                    # the next post does not store it a second time.
                    await _flush_pending_docs()
                    raise
                pending_docs.append(
                    _PreparedDoc(
                        entry_path=entry.path,
                        filename=filename,
                        content_type=content_type,
                        byte_size=len(content),
                        sha256=digest,
                        storage_key=stored,
                    )
                )
                pending_keys.append(stored)
                there.add((entry.path, digest))
                kept += 1
                del content
            await _flush_pending_docs()
        except BaseException:
            await _delete_orphan_keys(storage, pending_keys)
            pending_docs.clear()
            pending_keys.clear()
            raise
        await progress(len(to_keep), len(to_keep))
    finally:
        try:
            if archive is not None:
                await asyncio.to_thread(archive.close)
        finally:
            await asyncio.to_thread(source.close)
    if broken:
        listed = result["skipped"]
        room = max(0, _LISTED - len(listed))
        listed.extend({"path": entry.path, "reason": Skip.BROKEN.value} for entry in broken[:room])
        result["skipped_count"] += len(broken)
        result["documents"] -= len(broken)
        result["bytes"] -= sum(entry.info.file_size for entry in broken)
    result["kept"] = kept
    result["already_kept"] = already
    return result


def unique_arcname(used: set[str], candidate: str) -> str:
    """Reserve a collision-free POSIX archive path inside ``used``."""
    if candidate not in used:
        used.add(candidate)
        return candidate
    pure = PurePosixPath(candidate)
    stem = pure.stem
    suffix = pure.suffix
    parent = "" if str(pure.parent) == "." else f"{pure.parent}/"
    counter = 2
    while True:
        attempt = f"{parent}{stem}-{counter}{suffix}"
        if attempt not in used:
            used.add(attempt)
            return attempt
        counter += 1


_MAX_SAFE_RELATIVE_PATH_LEN = 512
_SAFE_PATH_SEGMENT_RE = re.compile(r"[^A-Za-z0-9æøåÆØÅ._ -]+")


def safe_relative_path(raw: str, *, fallback: str) -> str:
    """Sanitise an imported export's relative path for safe placement inside a ZIP."""
    raw_parts = [
        piece
        for part in raw.replace("\\", "/").split("/")
        if (piece := part.strip()) and piece not in {".", ".."}
    ]
    cleaned_parts: list[str] = []
    for index, piece in enumerate(raw_parts):
        # Drop punctuation/dot-only directory segments (e.g. "..." or "!!!")
        # instead of letting sanitise_filename invent a "bilag.pdf/" directory.
        cleaned_segment = _SAFE_PATH_SEGMENT_RE.sub("_", piece).strip(" .")[:200]
        if not cleaned_segment or cleaned_segment in {".", ".."}:
            if index == len(raw_parts) - 1:
                cleaned_parts.append(sanitise_filename(fallback))
            continue
        cleaned_parts.append(cleaned_segment)
    if not cleaned_parts:
        return sanitise_filename(fallback)
    joined = "/".join(cleaned_parts)
    if len(joined) <= _MAX_SAFE_RELATIVE_PATH_LEN:
        return joined
    leaf = cleaned_parts[-1]
    budget = _MAX_SAFE_RELATIVE_PATH_LEN - len(leaf) - 1
    if budget <= 0:
        return leaf[:_MAX_SAFE_RELATIVE_PATH_LEN]
    kept_dirs: list[str] = []
    used_len = 0
    for directory in cleaned_parts[:-1]:
        need = len(directory) + (1 if kept_dirs else 0)
        if used_len + need > budget:
            break
        kept_dirs.append(directory)
        used_len += need
    return "/".join([*kept_dirs, leaf]) if kept_dirs else leaf


__all__ = [
    "MAX_DOCUMENTS",
    "MAX_DOCUMENT_BYTES",
    "MAX_EXPORT_BYTES",
    "Entry",
    "Skip",
    "content_type_of",
    "entries",
    "has_documents",
    "keep",
    "path_of",
    "read_review",
    "review",
    "safe_relative_path",
    "unique_arcname",
]
