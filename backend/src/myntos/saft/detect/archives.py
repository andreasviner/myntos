"""SAF-T header sniffing, PDF cover detection, and ZIP archive inspection."""

from __future__ import annotations

import io
import zipfile
import zlib
from typing import BinaryIO, Protocol
from xml.etree import ElementTree as ET
from xml.parsers import expat

from pypdf import PdfReader

from myntos.core.xml_safe import DeclarationRefusedError, make_safe_parser
from myntos.core.xml_safe import local_name as _local
from myntos.saft import archive as export_archive
from myntos.saft import formats, reader
from myntos.saft.detect.tabular import _detect_xlsx
from myntos.saft.detect.types import (
    _DOC_EXTS,
    _EXPORT_LABELS,
    _MAX_PDF_SNIFF_BYTES,
    _MAX_XLSX_SNIFF_BYTES,
    _PDF_ERRORS,
    _PDF_ORGNR,
    _PDF_TRIPLETEX_HEADER,
    _SAFT_HEADER_READ_BYTES,
    _SNIFF_HEAD_BYTES,
    _YEAR_RE,
    DetectedFile,
    ExportType,
    _HeaderDoneError,
    _orgnr_warning,
    _SaftHeaderMeta,
    _years_label,
)
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import clean_orgnr, identify_program, parse_date


class _DetectFileFn(Protocol):
    def __call__(
        self,
        filename: str,
        stream: BinaryIO,
        *,
        company_orgnr: str | None,
        size: int | None = None,
    ) -> DetectedFile: ...


def _sniff_saft_header(stream: reader.Readable) -> _SaftHeaderMeta:
    """Read ONLY ``<Header>`` of a SAF-T XML stream safely with Expat (no DTD)."""
    builder = ET.TreeBuilder()
    in_header = False
    header_root: ET.Element | None = None

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal in_header, header_root
        local = _local(tag)
        if local == "Header":
            in_header = True
            header_root = builder.start(tag, attrs)
        elif in_header:
            builder.start(tag, attrs)
        elif local in {"MasterFiles", "GeneralLedgerEntries"}:
            raise _HeaderDoneError

    def end(tag: str) -> None:
        nonlocal in_header
        if in_header:
            builder.end(tag)
            if _local(tag) == "Header":
                in_header = False
                raise _HeaderDoneError

    def data(text: str) -> None:
        if in_header:
            builder.data(text)

    parser = make_safe_parser()
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data

    try:
        chunk = stream.read(_SAFT_HEADER_READ_BYTES)
        if chunk:
            parser.Parse(chunk, False)
    except _HeaderDoneError:
        pass
    except (DeclarationRefusedError, expat.ExpatError, EOFError, zipfile.BadZipFile):
        return _SaftHeaderMeta()

    if header_root is None:
        return _SaftHeaderMeta()

    def find_text(el: ET.Element | None, *path: str) -> str | None:
        cur = el
        for name in path:
            if cur is None:
                return None
            cur = next((c for c in cur if _local(c.tag) == name), None)
        if cur is None or cur.text is None:
            return None
        return cur.text.strip() or None

    software = find_text(header_root, "SoftwareCompanyName")
    software_id = find_text(header_root, "SoftwareID")
    version = find_text(header_root, "AuditFileVersion")
    orgnr = clean_orgnr(find_text(header_root, "Company", "RegistrationNumber"))
    start_raw = find_text(header_root, "SelectionCriteria", "SelectionStartDate")
    period_year_raw = find_text(header_root, "SelectionCriteria", "PeriodStartYear")
    year: int | None = None
    if start_raw:
        parsed_date = parse_date(start_raw)
        if parsed_date is not None:
            year = parsed_date.year
    if year is None and period_year_raw and period_year_raw.isdigit():
        year = int(period_year_raw)
    return _SaftHeaderMeta(
        software=software,
        software_id=software_id,
        orgnr=orgnr,
        year=year,
        audit_file_version=version,
    )


def _detect_pdf(
    filename: str, stream: BinaryIO, size: int, company_orgnr: str | None
) -> DetectedFile:
    if size > _MAX_PDF_SNIFF_BYTES:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="PDF-filen er større enn 200 MB. Skriv ut en kortere periode om gangen.",
        )
    try:
        stream.seek(0)
        pdf = PdfReader(stream, strict=False)
        if pdf.is_encrypted and pdf.decrypt("") == 0:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="unsupported",
                export_type_label=_EXPORT_LABELS["unsupported"],
                target_route="unsupported",
                confidence="low",
                summary=(
                    "PDF-filen er passordbeskyttet og kan ikke leses. "
                    "Fjern passordbeskyttelsen og prøv igjen."
                ),
            )
        page_count = len(pdf.pages)
        sample_text = ""
        for page in pdf.pages[:3]:
            sample_text += "\n" + (page.extract_text() or "").replace("\u00a0", " ")
    except _PDF_ERRORS:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary=(
                "PDF-filen kunne ikke leses. Kontroller at den ikke er passordbeskyttet "
                "eller skadet."
            ),
        )

    header_match = _PDF_TRIPLETEX_HEADER.search(sample_text)
    if header_match is not None and "Konteringssammendrag" in sample_text:
        year = int(header_match.group(2))
        org_match = _PDF_ORGNR.search(sample_text)
        orgnr = org_match.group(1) if org_match is not None else None
        org_ok, warn = _orgnr_warning(orgnr, company_orgnr)
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="tripletex_printout_pdf",
            export_type_label=_EXPORT_LABELS["tripletex_printout_pdf"],
            target_route="printout_vedlegg",
            confidence="high",
            program_slug="tripletex",
            program_name="Tripletex",
            years=[year],
            orgnr=orgnr,
            orgnr_matches=org_ok,
            summary=(
                f"Bilagsutskrift fra Tripletex ({page_count} sider, {year}). "
                f"Myntos deler opp PDF-en og knytter vedleggene til riktige bilag.{warn}"
            ),
            details={"pages": page_count},
        )
    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="medium",
        summary=(
            "Dette er en vanlig PDF, ikke en bilagsutskrift fra Tripletex. "
            "Enkeltfakturaer og kvitteringer lastes opp under Innkommende eller direkte på bilaget."
        ),
        details={"pages": page_count},
    )


def _detect_zip(
    filename: str,
    stream: BinaryIO,
    size: int,
    company_orgnr: str | None,
    *,
    detect_fn: _DetectFileFn | None = None,
) -> DetectedFile:
    stream.seek(0)
    try:
        archive = zipfile.ZipFile(stream)
    except zipfile.BadZipFile:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="ZIP-filen er skadet og kan ikke åpnes. Last den ned på nytt.",
        )

    with archive:
        lower_names = [info.filename.lower() for info in archive.infolist()]
        if "xl/workbook.xml" in lower_names:
            return _detect_xlsx(filename, stream, size)

        # 0. Portable Kronel or Myntos regnskap-dump v1.0 ZIP (no SAF-T needed)
        dump_meta = formats.inspect_regnskap_dump_zip(archive)
        if dump_meta is not None:
            is_kronel = dump_meta.source_program == "kronel"
            dump_type: ExportType = "kronel_dump" if is_kronel else "myntos_dump"
            prog_slug = "kronel" if is_kronel else "myntos-dump"
            prog_name = "Kronel" if is_kronel else "Myntos (regnskapsdump)"
            org_ok, warn = _orgnr_warning(dump_meta.company_orgnr or None, company_orgnr)
            years_list = list(dump_meta.fiscal_years)
            att_note = (
                f" og {dump_meta.attachment_count} bilagsvedlegg (PDF/bilder) "
                "som legges rett på bilagene"
                if dump_meta.attachment_count
                else ""
            )
            return DetectedFile(
                filename=filename,
                size=size,
                export_type=dump_type,
                export_type_label=_EXPORT_LABELS[dump_type],
                target_route="ledger_import",
                ledger_format=dump_type,
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=years_list,
                orgnr=dump_meta.company_orgnr or None,
                orgnr_matches=org_ok,
                summary=(
                    f"Regnskapsdump fra {dump_meta.source_program_name}{_years_label(years_list)} "
                    f"med {dump_meta.voucher_count} bilag{att_note}.{warn}"
                ),
                details={
                    "source_program": dump_meta.source_program,
                    "vouchers": dump_meta.voucher_count,
                    "attachments": dump_meta.attachment_count,
                    "invoices": dump_meta.invoice_count,
                    "products": dump_meta.product_count,
                },
            )

        # 1. SAF-T XML members directly inside ZIP or one level nested inside inner ZIPs
        try:
            direct = reader.saft_members(archive)
            nested = [] if direct else reader.nested_saft_members(archive)
        except InvalidSaftFileError as error:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="unsupported",
                export_type_label=_EXPORT_LABELS["unsupported"],
                target_route="unsupported",
                confidence="medium",
                summary=str(error),
            )

        if direct or nested:
            metas: list[_SaftHeaderMeta] = []
            for info in direct:
                with archive.open(info) as member:
                    metas.append(_sniff_saft_header(member))
            for item in nested:
                try:
                    outer_bytes = reader.read_zip_member_bounded(
                        archive, item.outer, max_bytes=reader.MAX_UPLOAD_BYTES
                    )
                    with (
                        zipfile.ZipFile(io.BytesIO(outer_bytes)) as inner_zf,
                        inner_zf.open(item.inner_name) as member,
                    ):
                        metas.append(_sniff_saft_header(member))
                except (
                    zipfile.BadZipFile,
                    KeyError,
                    EOFError,
                    RuntimeError,
                    zlib.error,
                    NotImplementedError,
                    reader.ZipMemberTooLargeError,
                ):
                    continue
            years = sorted({m.year for m in metas if m.year is not None})
            software = next((m.software for m in metas if m.software), None)
            software_id = next((m.software_id for m in metas if m.software_id), None)
            orgnr = next((m.orgnr for m in metas if m.orgnr), None)
            prog = identify_program(software=software, software_id=software_id, filename=filename)
            taken = direct or [item.outer for item in nested]
            has_docs = export_archive.has_documents(archive, taken)
            export_type: ExportType = "complete_export_zip" if has_docs else "saft_zip"
            org_ok, warn = _orgnr_warning(orgnr, company_orgnr)
            who = (
                f" fra {prog.name}"
                if prog is not None
                else (f" fra {software}" if software else "")
            )
            saft_count = len(direct) + len(nested)
            if has_docs:
                doc_count = max(0, len(export_archive.entries(archive)) - len(taken))
                summary = (
                    f"Komplett eksport{who} med {saft_count} SAF-T-fil(er){_years_label(years)} "
                    f"og {doc_count} vedlegg/dokumenter.{warn}"
                )
            else:
                summary = f"SAF-T-eksport{who}{_years_label(years)} ({saft_count} fil(er)).{warn}"
            return DetectedFile(
                filename=filename,
                size=size,
                export_type=export_type,
                export_type_label=_EXPORT_LABELS[export_type],
                target_route="ledger_import",
                ledger_format="saft",
                confidence="high",
                program_slug=prog.slug if prog is not None else None,
                program_name=prog.name if prog is not None else software,
                years=years,
                orgnr=orgnr,
                orgnr_matches=org_ok,
                summary=summary,
                details={
                    "saft_files": saft_count,
                    "has_documents": has_docs,
                    "nested_saft": bool(nested),
                    "software_raw": software,
                    "software_id": software_id,
                },
            )

        # 2. Tripletex Årsregnskap CSV dump ZIP
        if formats.is_tripletex_dump_zip(archive):
            csv_infos = [
                info
                for info in archive.infolist()
                if not info.is_dir()
                and info.filename.lower().endswith(".csv")
                and "__MACOSX/" not in info.filename
            ]
            years_set: set[int] = set()
            for info in csv_infos:
                for m in _YEAR_RE.finditer(info.filename):
                    yr = int(m.group(1))
                    if 2000 <= yr <= 2100:
                        years_set.add(yr)
            years = sorted(years_set)
            has_konto = any("kontospesifikasjon" in i.filename.lower() for i in csv_infos)
            has_bilag = any("bilagsoversikt" in i.filename.lower() for i in csv_infos)
            has_saldo = any("saldobalanse" in i.filename.lower() for i in csv_infos)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="tripletex_csv_dump",
                export_type_label=_EXPORT_LABELS["tripletex_csv_dump"],
                target_route="ledger_import",
                ledger_format="tripletex_csv",
                confidence="high",
                program_slug="tripletex",
                program_name="Tripletex",
                years=years,
                summary=(
                    f"Tripletex Årsregnskap CSV-eksport{_years_label(years)} "
                    f"({len(csv_infos)} CSV-filer). "
                    "Myntos leser bilag, mva-koder og inngående balanse samlet."
                ),
                details={
                    "csv_files": len(csv_infos),
                    "has_kontospesifikasjon": has_konto,
                    "has_bilagsoversikt": has_bilag,
                    "has_saldobalanse": has_saldo,
                },
            )

        # 3. Non-SAF-T ledger file inside a ZIP (SIE4, GBAT10, Journal CSV/XLSX),
        # capped to at most 20 probed members and 64 MiB total decompressed bytes (SEC-11).
        probed_ledger = 0
        sniffed_total = 0
        max_sniff_total = 64 * 1024 * 1024
        for info in sorted(archive.infolist(), key=lambda i: i.filename):
            if info.is_dir() or "__MACOSX/" in info.filename or info.flag_bits & 0x1:
                continue
            low = info.filename.lower()
            if not low.endswith((".se", ".si", ".gbat", ".txt", ".csv", ".xlsx")):
                continue
            if info.file_size == 0 or info.file_size > _MAX_XLSX_SNIFF_BYTES:
                continue
            if probed_ledger >= 20 or sniffed_total >= max_sniff_total:
                break
            probed_ledger += 1
            try:
                with archive.open(info) as member:
                    if low.endswith(".xlsx"):
                        budget = min(_MAX_XLSX_SNIFF_BYTES, max_sniff_total - sniffed_total)
                        sample = member.read(budget + 1)
                        if len(sample) > budget:
                            continue
                    else:
                        sample = member.read(_SNIFF_HEAD_BYTES)
            except (zipfile.BadZipFile, EOFError, RuntimeError, zlib.error, NotImplementedError):
                continue
            sniffed_total += len(sample)
            fmt = formats.can_parse_as_ledger(sample)
            if fmt is not None:
                if detect_fn is None:
                    from myntos.saft.detect.detector import detect_file as _default_detect

                    resolver: _DetectFileFn = _default_detect
                else:
                    resolver = detect_fn
                inner = resolver(
                    info.filename.rsplit("/", 1)[-1],
                    io.BytesIO(sample),
                    company_orgnr=company_orgnr,
                    size=info.file_size,
                )
                member_base = info.filename.rsplit("/", 1)[-1]
                return DetectedFile(
                    filename=filename,
                    size=size,
                    export_type=inner.export_type,
                    export_type_label=inner.export_type_label,
                    target_route="ledger_import",
                    ledger_format=fmt,
                    confidence=inner.confidence,
                    program_slug=inner.program_slug,
                    program_name=inner.program_name,
                    years=inner.years,
                    orgnr=inner.orgnr,
                    orgnr_matches=inner.orgnr_matches,
                    summary=(
                        f"ZIP-arkiv med {inner.export_type_label.lower()} "
                        f"(«{member_base}»). {inner.summary}"
                    ),
                    details={"inner_ledger_file": info.filename, **inner.details},
                )

        # 4. Standalone Bilag ZIP (PDFs and/or images)
        doc_infos = [
            info
            for info in archive.infolist()
            if not info.is_dir()
            and "__MACOSX/" not in info.filename
            and info.filename.lower().endswith(_DOC_EXTS)
        ]
        if doc_infos:
            prog = identify_program(filename=filename)
            who = f" fra {prog.name}" if prog is not None else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="bilag_zip",
                export_type_label=_EXPORT_LABELS["bilag_zip"],
                target_route="bilag_zip",
                confidence="high",
                program_slug=prog.slug if prog is not None else None,
                program_name=prog.name if prog is not None else None,
                summary=(
                    f"Bilagsarkiv{who} med {len(doc_infos)} PDF/bilde-filer. "
                    "Myntos kobler dem til importerte bilag og lagrer resten trygt "
                    "i dokumentarkivet."
                ),
                details={"document_files": len(doc_infos)},
            )

    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="medium",
        summary="ZIP-arkivet inneholder verken SAF-T, hovedbok eller gjenkjennelige bilagsvedlegg.",
    )
