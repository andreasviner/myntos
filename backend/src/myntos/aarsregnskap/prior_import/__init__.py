"""Import prior-year annual accounts comparative figures into Myntos.

Pure parsers (no DB or network I/O) supporting four practical sources an
auditor or accountant has on hand when switching to Myntos:

1. **Brønnøysundregistrene Regnskapsregisteret open API JSON**
   (``https://data.brreg.no/regnskapsregisteret/regnskap/{orgnr}``).
2. **Brønnøysund RR-0002 / RR-0002-U XML** (or a ZIP archive containing both
   Hovedskjema and Underskjema). Reads exact line-by-line figures by ORID and
   optional Hovedskjema/Note 2 metadata.
3. **Skatteetaten Næringsspesifikasjon XML** (standalone XML, Skatteetaten
   Request/Response envelope with base64 ``<dokument>``, or ZIP). Maps NS 4102
   næringsposter into Brønnøysund RR-0002-U lines using the company's custom
   ``account_mapping`` when set.
4. **Saldobalanse CSV/TSV** exported from any Norwegian accounting system
   (Tripletex, Fiken, PowerOffice, Visma, 24SevenOffice, etc.), classified
   through the same Brønnøysund account mapping.

Every monetary calculation uses :class:`decimal.Decimal` (never ``float``) and
XML inputs reject ``<!DOCTYPE`` / ``<!ENTITY`` declarations before parsing.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
import zlib
from xml.parsers import expat

from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.core import xml_safe
from myntos.saft.reader import ZipMemberTooLargeError, read_zip_member_bounded

from .brreg import parse_brreg_regnskap_json
from .csv_parser import _parse_saldobalanse_csv
from .nsp import _extract_embedded_nsp_xmls, _parse_naeringsspesifikasjon
from .rr0002 import _is_rr0002_root, _parse_rr0002_documents
from .types import (
    _MAX_UNPACKED_BYTES,
    _MAX_UPLOAD_FILES,
    _ZIP_CHUNK_BYTES,
    ZERO,
    ImportedAarsregnskapPrior,
    _digits,
    _effective_limit,
    _local,
    _parse_amount,
    _round_opt,
)


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    remaining_bytes: int,
    archive_name: str,
) -> bytes:
    """Stream-read a ZIP member without trusting its header ``file_size``."""
    if info.flag_bits & 0x1:
        raise InvalidAarsregnskapDataError(
            f"ZIP-arkivet «{archive_name}» inneholder passordbeskyttede filer."
        )
    if info.file_size > remaining_bytes:
        raise InvalidAarsregnskapDataError(
            "De opplastede filene er for store (maks 25 MB utpakket)."
        )
    try:
        return read_zip_member_bounded(
            zf, info, max_bytes=remaining_bytes, chunk_size=_ZIP_CHUNK_BYTES
        )
    except ZipMemberTooLargeError as err:
        raise InvalidAarsregnskapDataError(
            "De opplastede filene er for store (maks 25 MB utpakket)."
        ) from err
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as err:
        raise InvalidAarsregnskapDataError(
            f"Kunne ikke pakke ut «{info.filename}» fra ZIP-arkivet «{archive_name}»."
        ) from err


def _unpack_uploads(uploads: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    if not uploads:
        raise InvalidAarsregnskapDataError("Velg minst én fil å importere.")

    max_files = _effective_limit("_MAX_UPLOAD_FILES", _MAX_UPLOAD_FILES)
    max_unpacked = _effective_limit("_MAX_UNPACKED_BYTES", _MAX_UNPACKED_BYTES)
    out: list[tuple[str, bytes]] = []
    total_bytes = 0

    for filename, raw in uploads:
        lower = (filename or "").lower()
        if lower.endswith(".zip") or raw[:4] == b"PK\x03\x04":
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw))
            except zipfile.BadZipFile as err:
                raise InvalidAarsregnskapDataError(
                    f"Kunne ikke åpne ZIP-arkivet «{filename}»."
                ) from err
            with zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    inner = info.filename.replace("\\", "/")
                    base = inner.rsplit("/", 1)[-1]
                    if base.startswith(".") or inner.startswith("__MACOSX/"):
                        continue
                    if not base.lower().endswith((".xml", ".csv", ".tsv", ".txt")):
                        continue
                    if len(out) >= max_files:
                        raise InvalidAarsregnskapDataError(
                            f"ZIP-arkivet inneholder mer enn {max_files} filer."
                        )
                    remaining = max_unpacked - total_bytes
                    data = _read_zip_member_bounded(
                        zf,
                        info,
                        remaining_bytes=remaining,
                        archive_name=filename or "arkiv.zip",
                    )
                    total_bytes += len(data)
                    out.append((base, data))
        else:
            if len(out) >= max_files:
                raise InvalidAarsregnskapDataError(
                    f"For mange filer i samme import (maks {max_files})."
                )
            total_bytes += len(raw)
            if total_bytes > max_unpacked:
                raise InvalidAarsregnskapDataError(
                    "De opplastede filene er for store (maks 25 MB totalt)."
                )
            out.append((filename or "fil", raw))

    if not out:
        raise InvalidAarsregnskapDataError("Fant ingen XML- eller CSV-filer i opplastingen.")
    return out


def _parse_xml_root(data: bytes, filename: str) -> ET.Element:
    try:
        return xml_safe.parse_xml_bytes(data)
    except xml_safe.DeclarationRefusedError as err:
        raise InvalidAarsregnskapDataError(
            "XML-filen inneholder DOCTYPE/ENTITY-deklarasjoner og kan ikke importeres."
        ) from err
    except (expat.ExpatError, ET.ParseError) as err:
        raise InvalidAarsregnskapDataError(
            f"Kunne ikke lese XML-filen «{filename}»: {err}"
        ) from err


def _extract_envelope_orgnrs(root: ET.Element) -> list[str]:
    """Extract authoritative taxpayer TIN/orgnr from Skatteetaten envelopes or NSP roots."""
    found: list[str] = []
    for child in root:
        cloc = _local(child.tag)
        if cloc in ("tin", "organisasjonsnummer"):
            val = _digits(child.text)
            if val and val not in found:
                found.append(val)
        elif cloc in ("innsendingsinformasjon", "informasjonTilSkattelister"):
            for sub in child:
                if _local(sub.tag) in ("tin", "organisasjonsnummer"):
                    val = _digits(sub.text)
                    if val and val not in found:
                        found.append(val)
    return found


def parse_prior_year_uploads(
    uploads: list[tuple[str, bytes]],
    *,
    for_year: int,
    expected_orgnr: str | None = None,
    account_mapping: dict[str, str] | None = None,
) -> ImportedAarsregnskapPrior:
    """Detect and parse RR-0002 XML/ZIP, Næringsspesifikasjon XML/ZIP, or Saldobalanse CSV."""
    files = _unpack_uploads(uploads)

    rr0002_roots: list[ET.Element] = []
    nsp_roots: list[ET.Element] = []
    csv_files: list[tuple[str, bytes]] = []
    expected_digits = _digits(expected_orgnr) if expected_orgnr else ""

    for filename, data in files:
        stripped = data.removeprefix(b"\xef\xbb\xbf").lstrip()
        lower = filename.lower()
        if lower.endswith(".xml") or stripped.startswith(b"<"):
            root = _parse_xml_root(data, filename)
            if _is_rr0002_root(root):
                rr0002_roots.append(root)
            else:
                embedded = _extract_embedded_nsp_xmls(root)
                if embedded:
                    if expected_digits:
                        for candidate in (root, *embedded):
                            for doc_orgnr in _extract_envelope_orgnrs(candidate):
                                if doc_orgnr != expected_digits:
                                    raise InvalidAarsregnskapDataError(
                                        f"Næringsspesifikasjonen gjelder organisasjonsnummer "
                                        f"{doc_orgnr}, ikke {expected_digits}."
                                    )
                    nsp_roots.extend(embedded)
        elif lower.endswith((".csv", ".tsv", ".txt")):
            csv_files.append((filename, data))

    if rr0002_roots:
        return _parse_rr0002_documents(
            rr0002_roots,
            for_year=for_year,
            expected_orgnr=expected_orgnr,
        )
    if nsp_roots:
        return _parse_naeringsspesifikasjon(
            nsp_roots[0],
            for_year=for_year,
            account_mapping=account_mapping,
        )
    if csv_files:
        return _parse_saldobalanse_csv(
            csv_files[0][1],
            for_year=for_year,
            account_mapping=account_mapping,
        )

    raise InvalidAarsregnskapDataError(
        "Ukjent filformat. Last opp Brønnøysund RR-0002 / RR-0002-U XML (eller ZIP), "
        "Skatteetaten næringsspesifikasjon XML, eller en saldobalanse i CSV-format."
    )


__all__ = [
    "ZERO",
    "_MAX_UNPACKED_BYTES",
    "_MAX_UPLOAD_FILES",
    "ImportedAarsregnskapPrior",
    "_parse_amount",
    "_parse_xml_root",
    "_read_zip_member_bounded",
    "_round_opt",
    "_unpack_uploads",
    "parse_brreg_regnskap_json",
    "parse_prior_year_uploads",
]
