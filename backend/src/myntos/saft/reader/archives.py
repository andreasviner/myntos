"""ZIP archive inspection, split-part detection, and DTD-safe XML sniffing for SAF-T."""

from __future__ import annotations

import contextlib
import io
import logging
import re
import tempfile
import zipfile
import zlib
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import date
from typing import BinaryIO
from xml.etree import ElementTree as ET
from xml.parsers import expat

from myntos.core.xml_safe import (
    DEFAULT_MAX_XML_DEPTH,
    DeclarationRefusedError,
    XmlDepthExceededError,
    local_name,
    make_safe_parser,
)
from myntos.saft.errors import InvalidSaftFileError, PrintoutNotSaftError
from myntos.saft.reader.types import (
    _CHUNK,
    _SNIFF_BYTES,
    _ZIP_MAGIC,
    MAX_DOCUMENT_BYTES,
    MAX_SPLIT_PARTS,
    MAX_UPLOAD_BYTES,
    NestedSaftMember,
    Readable,
    ZipMemberTooLargeError,
)

logger = logging.getLogger(__name__)

#: Skatteetaten names a file delivered in parts ``…_2_3.xml`` (part 2 of 3) and
#: an unsplit file ``…_1_1.xml`` (Tripletex, Myntos). Neither number is zero-
#: padded, and both are at most two digits so 4-digit years, 8-digit dates,
#: 9-digit orgnrs, and 14-digit timestamps (such as Conta's
#: ``…_<orgnr>_20261216112507.xml``) never match.
_SPLIT_SUFFIX = re.compile(r"^(.*)_([1-9]\d?)_([1-9]\d?)\.xml$", re.IGNORECASE | re.ASCII)
#: Standalone 4-digit calendar year at the end of a filename stem (not an
#: 8-digit date or 14-digit timestamp), used to avoid mistaking a single
#: ``SAFT_2024_1_12.xml`` (year + month range) for part 1 of 12.
_TRAILING_YEAR = re.compile(r"(?:^|[_\-\s/])(?:19|20)\d{2}$", re.ASCII)

_MAX_NESTED_ZIPS = 100
_MAX_XML_SNIFF_ENTRIES = 2_000
_MAX_XML_SNIFF_BYTES = 64 * 1024 * 1024
_MAX_NESTED_ZIP_TOTAL_BYTES = 250 * 1024 * 1024
_SPOOLED_INNER_ZIP_MEMORY = 16 * 1024 * 1024
_HEADER_SNIFF_CHUNK = 16 * 1024
_MAX_HEADER_SNIFF_BYTES = 256 * 1024


@dataclass
class _XmlSniffBudget:
    """Cumulative XML-sniff entry and byte ceiling across an archive and its inner ZIPs."""

    max_entries: int
    max_bytes: int
    entries: int = 0
    bytes_read: int = 0


def _has_split_sibling(
    filename: str,
    stem: str,
    part: int,
    total: int,
    sibling_names: Collection[str],
) -> bool:
    stem_lower = stem.lower()
    for other in sibling_names:
        if other == filename:
            continue
        other_match = _SPLIT_SUFFIX.match(other)
        if other_match is None:
            continue
        other_part = int(other_match.group(2))
        other_total = int(other_match.group(3))
        if (
            other_match.group(1).lower() == stem_lower
            and other_total == total
            and 1 <= other_part <= total
            and other_part != part
        ):
            return True
    return False


def split_saft_part(
    filename: str, *, sibling_names: Collection[str] = ()
) -> tuple[int, int] | None:
    """Return ``(part, total)`` when ``filename`` is a Skatteetaten multi-part SAF-T member.

    Returns ``None`` for single-part ``_1_1.xml`` files, Conta's
    ``_<orgnr>_<yyyymmddhhmmss>.xml`` exports, date/year pairs
    (``_2024_2025.xml``, ``_1_2024.xml``, ``_20240101_20241231.xml``),
    zero-padded month ranges (``_01_12.xml``), and lone year+month ranges
    (``SAFT_2024_1_12.xml``) when no sibling part exists in the archive.
    """
    match = _SPLIT_SUFFIX.match(filename)
    if match is None:
        return None
    stem = match.group(1)
    part = int(match.group(2))
    total = int(match.group(3))
    if total <= 1 or part < 1 or part > total or total > MAX_SPLIT_PARTS:
        return None
    if _has_split_sibling(filename, stem, part, total, sibling_names):
        return part, total
    if _TRAILING_YEAR.search(stem) and total <= 12:
        return None
    return part, total


def _split_part_error(total_parts: int) -> InvalidSaftFileError:
    return InvalidSaftFileError(
        f"SAF-T-filen er delt i {total_parts} deler, og bilagene leses bare fra en fil "
        "som ikke er delt. Ta ut filen for en kortere periode, for eksempel et halvår"
    )


@contextlib.contextmanager
def _xml_stream(upload: BinaryIO, *, whole: bool = False) -> Iterator[Readable]:
    """The XML inside ``upload``: the upload itself, or the one file in its ZIP.

    ``whole`` when the vouchers are wanted: a file delivered in parts has them
    spread across the parts, and reading the first alone would be a year with
    months missing.
    """
    head = upload.read(4)
    upload.seek(0)
    if head != _ZIP_MAGIC:
        refuse_unless_saft(upload, "Filen")
        yield upload
        return
    try:
        archive = zipfile.ZipFile(upload)
    except zipfile.BadZipFile as error:
        raise InvalidSaftFileError("ZIP-filen kan ikke åpnes. Last den ned på nytt") from error
    with archive:
        xml_infos = [
            info
            for info in archive.infolist()
            if not info.is_dir()
            and not info.filename.startswith("__MACOSX/")
            and info.filename.lower().endswith(".xml")
        ]
        sniff_budget = _XmlSniffBudget(
            max_entries=_MAX_XML_SNIFF_ENTRIES,
            max_bytes=_MAX_XML_SNIFF_BYTES,
        )
        if len(xml_infos) > _MAX_XML_SNIFF_ENTRIES:
            logger.error(
                "SAF-T ZIP rejected: too many XML members to sniff (count=%d, limit=%d)",
                len(xml_infos),
                _MAX_XML_SNIFF_ENTRIES,
            )
            raise InvalidSaftFileError(
                "ZIP-filen inneholder for mange XML-filer til å kunne leses av sikkerhetshensyn"
            )
        single_confirmed_saft = False
        if len(xml_infos) > 1:
            # Fiken's complete export, or any ZIP with documents beside the file:
            # only the XML whose document element is AuditFile is a SAF-T file.
            xml_infos = [info for info in xml_infos if _saft(archive, info, budget=sniff_budget)]
        elif len(xml_infos) == 1:
            if not _saft(archive, xml_infos[0], budget=sniff_budget):
                # A lone non-SAF-T XML (e.g. metadata or EHF invoice) must not mask a
                # nested SAF-T ZIP sitting beside it in a complete export archive; if
                # no nested SAF-T ZIP exists, report without_saft(archive) unless the
                # lone XML is password-encrypted (whose root element cannot be sniffed).
                nested = nested_saft_members(archive, _sniff_budget=sniff_budget)
                if len(nested) == 1:
                    with open_nested_saft_stream(archive, nested[0]) as nested_stream:
                        yield nested_stream
                    return
                if len(nested) > 1:
                    raise InvalidSaftFileError(
                        f"ZIP-filen har {len(nested)} SAF-T-filer, en for hvert år. Her leses en "
                        "fil om gangen: pakk ut og last opp den for riktig år, eller hent alle "
                        "årene samlet under «Hent regnskapet fra et annet program»"
                    )
                if xml_infos[0].flag_bits & 0x1:
                    raise InvalidSaftFileError(
                        "SAF-T-filen i ZIP-arkivet er kryptert med passord og kan ikke leses"
                    )
                raise InvalidSaftFileError(f"ZIP-filen {without_saft(archive)}")
            single_confirmed_saft = True
        names = [info.filename for info in xml_infos]
        if len(xml_infos) > 1:
            # A file too big for one part is delivered as several, each a whole
            # SAF-T document; the first one is the one with the master data.
            parsed_parts = [
                (info, part_info)
                for info in xml_infos
                if (part_info := split_saft_part(info.filename, sibling_names=names)) is not None
            ]
            if len(parsed_parts) == len(xml_infos):
                totals = {total for _, (_, total) in parsed_parts}
                first_parts = [info for info, (part, _) in parsed_parts if part == 1]
                if len(totals) == 1 and first_parts:
                    total_parts = next(iter(totals))
                    if whole:
                        logger.error(
                            "SAF-T ZIP rejected multi-part AuditFile archive "
                            "(member_count=%d, total=%d)",
                            len(xml_infos),
                            total_parts,
                        )
                        raise _split_part_error(total_parts)
                    xml_infos = first_parts
        elif len(xml_infos) == 1 and whole:
            single_part = split_saft_part(xml_infos[0].filename)
            if single_part is not None and (
                single_confirmed_saft or _saft(archive, xml_infos[0], budget=sniff_budget)
            ):
                part_no, total_parts = single_part
                logger.error(
                    "SAF-T ZIP rejected single AuditFile member as split "
                    "(part=%d, total=%d, xml_count=%d)",
                    part_no,
                    total_parts,
                    1,
                )
                raise _split_part_error(total_parts)
        if not xml_infos:
            nested = nested_saft_members(archive, _sniff_budget=sniff_budget)
            if len(nested) == 1:
                with open_nested_saft_stream(archive, nested[0]) as nested_stream:
                    yield nested_stream
                return
            if len(nested) > 1:
                raise InvalidSaftFileError(
                    f"ZIP-filen har {len(nested)} SAF-T-filer, en for hvert år. Her leses en "
                    "fil om gangen: pakk ut og last opp den for riktig år, eller hent alle årene "
                    "samlet under «Hent regnskapet fra et annet program»"
                )
            raise InvalidSaftFileError(f"ZIP-filen {without_saft(archive)}")
        if len(xml_infos) > 1:
            raise InvalidSaftFileError(
                f"ZIP-filen har {len(xml_infos)} SAF-T-filer, en for hvert år. Her leses en fil om "
                "gangen: pakk ut og last opp den for riktig år, eller hent alle årene samlet "
                "under «Hent regnskapet fra et annet program»"
            )
        chosen = xml_infos[0]
        if chosen.flag_bits & 0x1:
            raise InvalidSaftFileError(
                "SAF-T-filen i ZIP-arkivet er kryptert med passord og kan ikke leses"
            )
        try:
            member_stream = archive.open(chosen)
        except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as err:
            raise InvalidSaftFileError(
                "SAF-T-filen i ZIP-arkivet kan ikke leses. Last den ned på nytt"
            ) from err
        with member_stream:
            yield member_stream


def _saft(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    budget: _XmlSniffBudget | None = None,
) -> bool:
    if info.flag_bits & 0x1:
        # Locked: nothing can be read from it, so it is not taken for one.
        return False
    if budget is not None:
        budget.entries += 1
        if budget.entries > budget.max_entries:
            logger.error(
                "SAF-T ZIP rejected: too many XML members to sniff (count=%d, limit=%d)",
                budget.entries,
                budget.max_entries,
            )
            raise InvalidSaftFileError(
                "ZIP-filen inneholder for mange XML-filer til å kunne leses av sikkerhetshensyn"
            )
        remaining = budget.max_bytes - budget.bytes_read
        if remaining <= 0:
            logger.error(
                "SAF-T ZIP rejected: cumulative XML sniff bytes exceeded (bytes=%d, limit=%d)",
                budget.bytes_read,
                budget.max_bytes,
            )
            raise InvalidSaftFileError(
                "ZIP-filen inneholder for mange XML-filer til å kunne leses av sikkerhetshensyn"
            )
        read_limit = min(_SNIFF_BYTES, remaining + 1)
    else:
        read_limit = _SNIFF_BYTES
    try:
        with archive.open(info) as member:
            head = member.read(read_limit)
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as error:
        logger.error("SAF-T ZIP XML member sniff failed (exc=%s)", type(error).__name__)
        return False
    if budget is not None:
        budget.bytes_read += len(head)
        if budget.bytes_read > budget.max_bytes:
            logger.error(
                "SAF-T ZIP rejected: cumulative XML sniff bytes exceeded (bytes=%d, limit=%d)",
                budget.bytes_read,
                budget.max_bytes,
            )
            raise InvalidSaftFileError(
                "ZIP-filen inneholder for mange XML-filer til å kunne leses av sikkerhetshensyn"
            )
    return _is_audit_file(io.BytesIO(head))


def without_saft(archive: zipfile.ZipFile) -> str:
    """Why a ZIP with no SAF-T file in it is not one, finishing a sentence about it.

    Fiken alone offers four ZIPs and an Excel workbook (itself a ZIP) on the
    page the SAF-T files are on, and the person picks one of the others.
    """
    names = [info.filename.lower() for info in archive.infolist()]
    if "xl/workbook.xml" in names:
        return "er et regneark, ikke en SAF-T-fil. Last opp SAF-T-filen (XML eller ZIP)"
    if any(name.endswith((".pdf", ".jpg", ".jpeg", ".png")) for name in names):
        return (
            "har dokumenter, men ingen SAF-T-fil. Last opp SAF-T-filen for hvert år, eller en "
            "eksport som har dem med"
        )
    return "har ingen SAF-T-fil i seg. Last opp SAF-T-filen for hvert år fra det gamle programmet"


def refuse_unless_saft(upload: BinaryIO, name: str) -> None:
    """Refuse a file that is not XML with ``AuditFile`` at the top, saying what it is instead.

    From its first bytes, before anything is read or stored: a printout, a bank
    statement or an invoice sent where a SAF-T file goes is told so by name,
    and a printout with a code of its own (:class:`PrintoutNotSaftError`) so a
    program can send it to the printout's route. ``name`` starts the sentence
    («Filen», «2025.pdf»). Leaves the stream at the start.
    """
    head = upload.read(_SNIFF_BYTES)
    upload.seek(0)
    if head.startswith(b"%PDF"):
        raise PrintoutNotSaftError(
            f"{name} er en PDF, ikke en SAF-T-fil. Utskriften av bilagene fra Tripletex lastes "
            "opp under «Vedlegg fra Tripletex»"
        )
    element = document_element(io.BytesIO(head))
    if element is None:
        raise InvalidSaftFileError(
            f"{name} er ikke en SAF-T-fil. Last opp XML- eller ZIP-filen det gamle programmet "
            "laget som SAF-T"
        )
    namespace, local = element
    if local == "AuditFile":
        return
    if local == "Document" and "camt.05" in namespace:
        raise InvalidSaftFileError(
            f"{name} er en kontoutskrift fra banken (camt), ikke en SAF-T-fil"
        )
    if local in ("Invoice", "CreditNote"):
        raise InvalidSaftFileError(f"{name} er en EHF-faktura, ikke en SAF-T-fil")
    raise InvalidSaftFileError(
        f"{name} er en XML-fil, men ikke en SAF-T-fil (den begynner med «{local}», ikke "
        "«AuditFile»)"
    )


def saft_members(
    archive: zipfile.ZipFile,
    *,
    _sniff_budget: _XmlSniffBudget | None = None,
) -> list[zipfile.ZipInfo]:
    """The SAF-T Financial files in a ZIP, found by what they are rather than what they are called.

    Tripletex's ZIP holds one. Fiken's complete export («Komplett eksport»,
    ``fiken-komplett-<firma>.zip``) holds one per year beside every document in
    the books, and Fiken publishes neither its folders nor its file names. A
    document can be XML too (an EHF invoice), so each ``.xml`` is opened and the
    ones whose document element is ``AuditFile`` are taken, reading at most
    :data:`_SNIFF_BYTES` of each. In name order.

    A file delivered in parts (``…_2_3.xml``) is refused here, as
    :func:`read_entries` refuses it: the vouchers are spread across the parts.
    """
    found: list[zipfile.ZipInfo] = []
    budget = _sniff_budget or _XmlSniffBudget(
        max_entries=_MAX_XML_SNIFF_ENTRIES,
        max_bytes=_MAX_XML_SNIFF_BYTES,
    )
    for info in sorted(archive.infolist(), key=lambda item: item.filename):
        name = info.filename
        if info.is_dir() or not name.lower().endswith(".xml") or "__MACOSX/" in name:
            continue
        budget.entries += 1
        if budget.entries > budget.max_entries:
            logger.error(
                "SAF-T ZIP rejected: too many XML members to sniff (count=%d, limit=%d)",
                budget.entries,
                budget.max_entries,
            )
            raise InvalidSaftFileError(
                "ZIP-filen inneholder for mange XML-filer til å kunne leses av sikkerhetshensyn"
            )
        if info.flag_bits & 0x1:
            raise InvalidSaftFileError(
                f"«{name.rsplit('/', 1)[-1]}» i ZIP-filen er låst med passord. Last den ned uten "
                "passord"
            )
        remaining_bytes = budget.max_bytes - budget.bytes_read
        if remaining_bytes <= 0:
            logger.error(
                "SAF-T ZIP rejected: cumulative XML sniff bytes exceeded (bytes=%d, limit=%d)",
                budget.bytes_read,
                budget.max_bytes,
            )
            raise InvalidSaftFileError(
                "ZIP-filen inneholder for mange XML-filer til å kunne leses av sikkerhetshensyn"
            )
        try:
            with archive.open(info) as member:
                head = member.read(min(_SNIFF_BYTES, remaining_bytes + 1))
                budget.bytes_read += len(head)
                if budget.bytes_read > budget.max_bytes:
                    logger.error(
                        "SAF-T ZIP rejected: cumulative XML sniff bytes exceeded "
                        "(bytes=%d, limit=%d)",
                        budget.bytes_read,
                        budget.max_bytes,
                    )
                    raise InvalidSaftFileError(
                        "ZIP-filen inneholder for mange XML-filer til å kunne leses av "
                        "sikkerhetshensyn"
                    )
                if not _is_audit_file(io.BytesIO(head)):
                    continue
        except (
            zipfile.BadZipFile,
            EOFError,
            zlib.error,
            RuntimeError,
            NotImplementedError,
        ) as error:
            logger.error("SAF-T ZIP XML member sniff failed (exc=%s)", type(error).__name__)
            raise InvalidSaftFileError(
                f"«{name.rsplit('/', 1)[-1]}» i ZIP-filen kan ikke pakkes ut. "
                "Last ZIP-filen ned på nytt"
            ) from error
        found.append(info)

    audit_names = [info.filename for info in found]
    for info in found:
        part_info = split_saft_part(info.filename, sibling_names=audit_names)
        if part_info is not None:
            part_no, total_parts = part_info
            match = _SPLIT_SUFFIX.match(info.filename)
            has_siblings = match is not None and _has_split_sibling(
                info.filename, match.group(1), part_no, total_parts, audit_names
            )
            if has_siblings:
                logger.error(
                    "SAF-T ZIP rejected multi-part AuditFile archive (member_count=%d, total=%d)",
                    len(audit_names),
                    total_parts,
                )
            else:
                logger.error(
                    "SAF-T ZIP rejected single AuditFile member as split "
                    "(part=%d, total=%d, xml_count=%d)",
                    part_no,
                    total_parts,
                    len(audit_names),
                )
            raise _split_part_error(total_parts)
    return found


def read_zip_member_bounded(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    max_bytes: int,
    chunk_size: int = _CHUNK,
) -> bytes:
    """Decompress one ZIP member in chunks, aborting immediately past ``max_bytes``.

    Never trusts ``info.file_size`` from the central directory, which can be
    forged in a ZIP bomb to bypass pre-read size checks.
    """
    if max_bytes < 0:
        raise ZipMemberTooLargeError("ZIP-medlem overstiger tillatt størrelse")
    pieces: list[bytes] = []
    total = 0
    with archive.open(info) as stream:
        while True:
            remaining = max_bytes - total
            chunk = stream.read(min(chunk_size, remaining + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ZipMemberTooLargeError("ZIP-medlem overstiger tillatt størrelse")
            pieces.append(chunk)
    return b"".join(pieces)


class _BoundedStream:
    """File-like wrapper that aborts if decompressed reads exceed ``max_bytes`` (SEC-11)."""

    def __init__(self, inner: Readable, *, max_bytes: int, display_name: str) -> None:
        self._inner = inner
        self._max_bytes = max_bytes
        self._display_name = display_name
        self._read_total = 0

    def read(self, size: int = -1) -> bytes:
        remaining = max(0, self._max_bytes - self._read_total)
        # Never allow an unbounded ``read(-1)`` to decompress an entire archive
        # entry into RAM before tripping ``_max_bytes``.
        bounded_size = remaining + 1 if size < 0 else min(size, remaining + 1)
        chunk = self._inner.read(bounded_size)
        if chunk:
            self._read_total += len(chunk)
            if self._read_total > self._max_bytes:
                logger.error(
                    "SAF-T import rejected: nested XML exceeded MAX_DOCUMENT_BYTES "
                    "(bytes=%d, limit=%d)",
                    self._read_total,
                    self._max_bytes,
                )
                raise InvalidSaftFileError(
                    f"«{self._display_name}» er mer enn 1 GB XML, og så mye leser ikke Myntos "
                    "fra en SAF-T-fil. Ta ut SAF-T-filen for en kortere periode"
                )
        return chunk


@contextlib.contextmanager
def open_nested_saft_stream(
    archive: zipfile.ZipFile, member: NestedSaftMember
) -> Iterator[Readable]:
    """Stream one nested SAF-T XML member without materialising 2+ GB in RAM (SEC-11)."""
    with tempfile.SpooledTemporaryFile(max_size=_SPOOLED_INNER_ZIP_MEMORY) as spooled:
        total_zip = 0
        try:
            with archive.open(member.outer) as outer_stream:
                while True:
                    remaining = MAX_UPLOAD_BYTES - total_zip
                    chunk = outer_stream.read(min(_CHUNK, remaining + 1))
                    if not chunk:
                        break
                    total_zip += len(chunk)
                    if total_zip > MAX_UPLOAD_BYTES:
                        logger.error(
                            "SAF-T import rejected: nested ZIP exceeded MAX_UPLOAD_BYTES "
                            "(bytes=%d, limit=%d)",
                            total_zip,
                            MAX_UPLOAD_BYTES,
                        )
                        raise InvalidSaftFileError(
                            f"«{member.display_name}» i det indre ZIP-arkivet er større enn "
                            "tillatt grense"
                        )
                    spooled.write(chunk)
            spooled.seek(0)
            inner_archive = zipfile.ZipFile(spooled)
        except (
            zipfile.BadZipFile,
            EOFError,
            zlib.error,
            RuntimeError,
            NotImplementedError,
        ) as error:
            logger.error("SAF-T nested ZIP open failed (exc=%s)", type(error).__name__)
            raise InvalidSaftFileError(
                "SAF-T-filen i ZIP-arkivet kan ikke leses. Last den ned på nytt"
            ) from error
        with inner_archive:
            try:
                inner_info = inner_archive.getinfo(member.inner_name)
            except KeyError as error:
                raise InvalidSaftFileError(
                    "SAF-T-filen i ZIP-arkivet kan ikke leses. Last den ned på nytt"
                ) from error
            if inner_info.flag_bits & 0x1:
                raise InvalidSaftFileError(
                    "SAF-T-filen i ZIP-arkivet er kryptert med passord og kan ikke leses"
                )
            if inner_info.file_size > MAX_DOCUMENT_BYTES:
                logger.error(
                    "SAF-T import rejected: nested XML exceeded MAX_DOCUMENT_BYTES "
                    "(bytes=%d, limit=%d)",
                    inner_info.file_size,
                    MAX_DOCUMENT_BYTES,
                )
                raise InvalidSaftFileError(
                    f"«{member.display_name}» er mer enn 1 GB XML, og så mye leser ikke Myntos "
                    "fra en SAF-T-fil. Ta ut SAF-T-filen for en kortere periode"
                )
            try:
                inner_stream = inner_archive.open(inner_info)
            except (
                zipfile.BadZipFile,
                EOFError,
                zlib.error,
                RuntimeError,
                NotImplementedError,
            ) as error:
                logger.error("SAF-T nested XML member open failed (exc=%s)", type(error).__name__)
                raise InvalidSaftFileError(
                    "SAF-T-filen i ZIP-arkivet kan ikke leses. Last den ned på nytt"
                ) from error
            with inner_stream:
                yield _BoundedStream(
                    inner_stream,
                    max_bytes=MAX_DOCUMENT_BYTES,
                    display_name=member.display_name,
                )


def nested_saft_members(
    archive: zipfile.ZipFile,
    *,
    _sniff_budget: _XmlSniffBudget | None = None,
) -> list[NestedSaftMember]:
    """Find SAF-T Financial XML files one level deep inside nested ``.zip`` entries.

    Caps inner ZIP count, cumulative decompressed inner-ZIP bytes, and
    cumulative XML-sniff entry/byte budgets across all inner ZIPs to block
    decompression amplification DoS (SEC-11).
    """
    found: list[NestedSaftMember] = []
    inspected_zips = 0
    total_inner_bytes = 0
    sniff_budget = _sniff_budget or _XmlSniffBudget(
        max_entries=_MAX_XML_SNIFF_ENTRIES,
        max_bytes=_MAX_XML_SNIFF_BYTES,
    )
    for info in sorted(archive.infolist(), key=lambda item: item.filename):
        name = info.filename
        if info.is_dir() or not name.lower().endswith(".zip") or "__MACOSX/" in name:
            continue
        if info.flag_bits & 0x1 or info.file_size > MAX_UPLOAD_BYTES:
            continue
        if inspected_zips >= _MAX_NESTED_ZIPS or total_inner_bytes >= _MAX_NESTED_ZIP_TOTAL_BYTES:
            logger.error(
                "SAF-T import truncated: nested ZIP inspection cap reached "
                "(zips=%d, max_zips=%d, bytes=%d)",
                inspected_zips,
                _MAX_NESTED_ZIPS,
                total_inner_bytes,
            )
            break
        inspected_zips += 1
        budget = min(MAX_UPLOAD_BYTES, _MAX_NESTED_ZIP_TOTAL_BYTES - total_inner_bytes)
        try:
            with tempfile.SpooledTemporaryFile(max_size=_SPOOLED_INNER_ZIP_MEMORY) as spooled:
                member_total = 0
                with archive.open(info) as outer_stream:
                    while True:
                        remaining = budget - member_total
                        chunk = outer_stream.read(min(_CHUNK, remaining + 1))
                        if not chunk:
                            break
                        member_total += len(chunk)
                        # Charge every actually decompressed byte immediately so
                        # repeated oversized/corrupt inner ZIP bombs cannot bypass
                        # ``_MAX_NESTED_ZIP_TOTAL_BYTES`` by tripping an exception.
                        total_inner_bytes += len(chunk)
                        if member_total > budget or total_inner_bytes > _MAX_NESTED_ZIP_TOTAL_BYTES:
                            raise ZipMemberTooLargeError("ZIP-medlem overstiger tillatt størrelse")
                        spooled.write(chunk)
                spooled.seek(0)
                with zipfile.ZipFile(spooled) as inner_archive:
                    inner_members = saft_members(inner_archive, _sniff_budget=sniff_budget)
        except ZipMemberTooLargeError:
            continue
        except (
            zipfile.BadZipFile,
            EOFError,
            RuntimeError,
            zlib.error,
            NotImplementedError,
        ) as error:
            logger.error("SAF-T nested ZIP inspection failed (exc=%s)", type(error).__name__)
            continue
        for inner in inner_members:
            display = inner.filename.rsplit("/", 1)[-1]
            found.append(
                NestedSaftMember(
                    outer=info,
                    inner_name=inner.filename,
                    display_name=display,
                    uncompressed_size=inner.file_size,
                )
            )
    return found


class _FirstElementError(Exception):
    def __init__(self, name: str) -> None:
        self.name = name


class _HeaderDoneError(Exception):
    pass


def _is_audit_file(stream: Readable) -> bool:
    """Whether the document element in ``stream`` is ``AuditFile``, from its first bytes."""
    element = document_element(stream)
    return element is not None and element[1] == "AuditFile"


def saft_header_year_span(stream: Readable) -> tuple[int, int] | None:
    """Read ONLY ``<Header>`` of a SAF-T XML stream to return ``(start_year, end_year)``.

    Used during upload intake to skip years before an explicit ``fra_aar``
    without decompressing or storing older annual files. Returns ``None`` if
    the period cannot be read cleanly so the regular background reader reports
    any structural error instead of silently dropping the file.
    """
    builder = ET.TreeBuilder()
    in_header = False
    header_root: ET.Element | None = None
    depth = 0

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal in_header, header_root, depth
        depth += 1
        if depth > DEFAULT_MAX_XML_DEPTH:
            raise XmlDepthExceededError(f"XML nesting depth exceeds {DEFAULT_MAX_XML_DEPTH}")
        local = local_name(tag)
        if local == "Header":
            in_header = True
            header_root = builder.start(tag, attrs)
        elif in_header:
            builder.start(tag, attrs)
        elif local in {"MasterFiles", "GeneralLedgerEntries"}:
            raise _HeaderDoneError

    def end(tag: str) -> None:
        nonlocal in_header, depth
        depth -= 1
        if in_header:
            builder.end(tag)
            if local_name(tag) == "Header":
                in_header = False
                raise _HeaderDoneError

    def data(text: str) -> None:
        if in_header:
            builder.data(text)

    parser = make_safe_parser()
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data

    read = 0
    try:
        while read < _MAX_HEADER_SNIFF_BYTES:
            chunk = stream.read(min(_HEADER_SNIFF_CHUNK, _MAX_HEADER_SNIFF_BYTES - read))
            if not chunk:
                parser.Parse(b"", True)
                break
            read += len(chunk)
            parser.Parse(chunk, False)
    except _HeaderDoneError:
        pass
    except (
        DeclarationRefusedError,
        expat.ExpatError,
        zipfile.BadZipFile,
        EOFError,
        zlib.error,
        RuntimeError,
        NotImplementedError,
    ):
        return None

    if header_root is None:
        return None

    def find_text(*path: str) -> str | None:
        cur: ET.Element | None = header_root
        for name in path:
            if cur is None:
                return None
            cur = next((child for child in cur if local_name(child.tag) == name), None)
        if cur is None or cur.text is None:
            return None
        return cur.text.strip() or None

    start_raw = find_text("SelectionCriteria", "SelectionStartDate")
    end_raw = find_text("SelectionCriteria", "SelectionEndDate")
    if start_raw is not None or end_raw is not None:
        if start_raw is None or end_raw is None:
            return None
        try:
            start_date = date.fromisoformat(start_raw)
            end_date = date.fromisoformat(end_raw)
        except ValueError:
            return None
        if start_date > end_date:
            return None
        return start_date.year, end_date.year

    start_year_raw = find_text("SelectionCriteria", "PeriodStartYear")
    end_year_raw = find_text("SelectionCriteria", "PeriodEndYear")
    if (
        start_year_raw
        and end_year_raw
        and len(start_year_raw) <= 4
        and len(end_year_raw) <= 4
        and start_year_raw.isascii()
        and start_year_raw.isdigit()
        and end_year_raw.isascii()
        and end_year_raw.isdigit()
    ):
        start_year = int(start_year_raw)
        end_year = int(end_year_raw)
        if 1 <= start_year <= 9999 and 1 <= end_year <= 9999 and start_year <= end_year:
            return start_year, end_year
    return None


def document_element(stream: Readable) -> tuple[str, str] | None:
    """The namespace and local name of the document element, from the first bytes of ``stream``.

    None for what is not XML, or declares a DTD, which no file read here has.
    """
    parser = make_safe_parser()

    def first(tag: str, _: dict[str, str]) -> None:
        raise _FirstElementError(tag)

    parser.StartElementHandler = first
    try:
        parser.Parse(stream.read(_SNIFF_BYTES), False)
    except _FirstElementError as element:
        namespace, _, local = element.name.rpartition("}")
        return namespace, local
    except (
        DeclarationRefusedError,
        expat.ExpatError,
        zipfile.BadZipFile,
        EOFError,
        zlib.error,
        RuntimeError,
        NotImplementedError,
    ):
        return None
    return None
