"""Top-level content-based dispatcher for accounting export auto-detection."""

from __future__ import annotations

import io
from typing import BinaryIO

from myntos.saft import formats, reader
from myntos.saft.detect.archives import _detect_pdf, _detect_zip, _sniff_saft_header
from myntos.saft.detect.tabular import (
    _detect_invoices_or_expenses,
    _detect_parties_or_products,
    _looks_like_saldobalanse,
    _sniff_years_from_journal_rows,
)
from myntos.saft.detect.types import (
    _EXPORT_LABELS,
    _PDF_MAGIC,
    _SNIFF_HEAD_BYTES,
    _YEAR_RE,
    _ZIP_MAGIC,
    DetectedFile,
    _infer_program_from_banner,
    _orgnr_warning,
    _years_label,
)
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import (
    decode_text_bytes,
    identify_program,
    parse_csv_matrix,
    parse_date,
)


def detect_file(
    filename: str,
    stream: BinaryIO,
    *,
    company_orgnr: str | None,
    size: int | None = None,
) -> DetectedFile:
    """Auto-detect export type, accounting program, and target route from ``stream``."""
    stream.seek(0)
    if size is None:
        stream.seek(0, io.SEEK_END)
        size = stream.tell()
        stream.seek(0)

    if size == 0:
        return DetectedFile(
            filename=filename,
            size=0,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="high",
            summary="Filen er tom.",
        )

    head = stream.read(_SNIFF_HEAD_BYTES)
    stream.seek(0)

    # 1. PDF
    if head.startswith(_PDF_MAGIC):
        return _detect_pdf(filename, stream, size, company_orgnr)

    # 2. ZIP or XLSX
    if head.startswith(_ZIP_MAGIC):
        return _detect_zip(filename, stream, size, company_orgnr, detect_fn=detect_file)

    # 3. XML (SAF-T, camt.053, EHF)
    element = reader.document_element(io.BytesIO(head))
    if element is not None:
        namespace, local = element
        if local == "AuditFile":
            meta = _sniff_saft_header(io.BytesIO(head))
            prog = identify_program(
                software=meta.software, software_id=meta.software_id, filename=filename
            )
            years = [meta.year] if meta.year is not None else []
            org_ok, warn = _orgnr_warning(meta.orgnr, company_orgnr)
            who = (
                f" fra {prog.name}"
                if prog is not None
                else (f" fra {meta.software}" if meta.software else "")
            )
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="saft_xml",
                export_type_label=_EXPORT_LABELS["saft_xml"],
                target_route="ledger_import",
                ledger_format="saft",
                confidence="high",
                program_slug=prog.slug if prog is not None else None,
                program_name=prog.name if prog is not None else meta.software,
                years=years,
                orgnr=meta.orgnr,
                orgnr_matches=org_ok,
                summary=f"SAF-T Financial-fil{who}{_years_label(years)}.{warn}",
                details={
                    "audit_file_version": meta.audit_file_version,
                    "software_raw": meta.software,
                    "software_id": meta.software_id,
                },
            )
        if local == "Document" and "camt.05" in namespace:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="bank_camt",
                export_type_label=_EXPORT_LABELS["bank_camt"],
                target_route="bank",
                confidence="high",
                summary="Kontoutskrift fra bank (ISO 20022 camt.053). Importeres under Bank.",
            )
        if local in {"Invoice", "CreditNote"}:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="ehf_invoice",
                export_type_label=_EXPORT_LABELS["ehf_invoice"],
                target_route="ehf",
                confidence="high",
                summary="EHF-faktura eller kreditnota. Importeres under Innkommende fakturaer.",
            )
        if local == "mvaMeldingDto" or ("skattemeldingformerverdiavgift" in namespace.lower()):
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="mva_melding_xml",
                export_type_label=_EXPORT_LABELS["mva_melding_xml"],
                target_route="mva",
                confidence="high",
                summary=(
                    "Mva-melding (XML) fra Altinn / Skatteetaten. Importeres under Mva-melding."
                ),
            )
        if local in {"A07AOrdningenAvstemmingsinformasjon", "avstemmingsinformasjon"} or (
            local == "melding" and "a-ordningen" in namespace.lower()
        ):
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="a07_avstemming",
                export_type_label=_EXPORT_LABELS["a07_avstemming"],
                target_route="amelding",
                confidence="high",
                summary="Avstemmingsrapport for a-melding (A07). Importeres under A-melding.",
            )
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="medium",
            summary=(
                f"XML-fil med rotelement «{local[:80]}» "
                "(ikke SAF-T, camt.053, EHF, mva-melding eller A07)."
            ),
        )

    # 4. SIE4 (.se / .si)
    if formats.is_sie4(head):
        meta_sie = formats.sniff_sie4_metadata(head)
        raw_prog = meta_sie.get("program")
        software = raw_prog if isinstance(raw_prog, str) else None
        raw_org = meta_sie.get("orgnr")
        orgnr = raw_org if isinstance(raw_org, str) else None
        raw_year = meta_sie.get("year")
        years_sie: list[int] = [raw_year] if isinstance(raw_year, int) else []
        prog = identify_program(software=software, filename=filename)
        org_ok, warn = _orgnr_warning(orgnr, company_orgnr)
        who = f" fra {prog.name}" if prog is not None else (f" fra {software}" if software else "")
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="sie4",
            export_type_label=_EXPORT_LABELS["sie4"],
            target_route="ledger_import",
            ledger_format="sie4",
            confidence="high",
            program_slug=prog.slug if prog is not None else None,
            program_name=prog.name if prog is not None else software,
            years=years_sie,
            orgnr=orgnr,
            orgnr_matches=org_ok,
            summary=(
                f"SIE4 regnskapsfil{who}{_years_label(years_sie)}. "
                f"Klar for gjennomgang og import.{warn}"
            ),
            details={"program_raw": software},
        )

    # 5. GBAT10
    if formats.is_gbat10(head):
        years_gbat = formats.sniff_gbat10_years(head)
        prog = identify_program(filename=filename)
        who = f" ({prog.name})" if prog is not None else ""
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="gbat10",
            export_type_label=_EXPORT_LABELS["gbat10"],
            target_route="ledger_import",
            ledger_format="gbat10",
            confidence="high",
            program_slug=prog.slug if prog is not None else None,
            program_name=prog.name if prog is not None else None,
            years=years_gbat,
            summary=(
                f"Norsk GBAT10 regnskapsfil{who}{_years_label(years_gbat)}. "
                "Klar for gjennomgang og import."
            ),
        )

    # 6. Tripletex standalone Kontospesifikasjon / Bilagsoversikt CSV
    if formats.is_tripletex_ledger_csv(head):
        if formats.is_tripletex_subledger_filename(filename):
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="unsupported",
                export_type_label=_EXPORT_LABELS["unsupported"],
                target_route="unsupported",
                confidence="high",
                program_slug="tripletex",
                program_name="Tripletex",
                summary=(
                    "Dette er en reskontrospesifikasjon fra Tripletex som dupliserer linjer "
                    "fra hovedboken. Last opp Kontospesifikasjon, Bilagsoversikt eller hele "
                    "Årsregnskap-ZIP-en i stedet."
                ),
            )
        years_ttx: set[int] = set()
        for m in _YEAR_RE.finditer(filename):
            yr = int(m.group(1))
            if 2000 <= yr <= 2100:
                years_ttx.add(yr)
        if not years_ttx:
            csv_head = head
            if size > len(head):
                last_nl = csv_head.rfind(b"\n")
                if last_nl > 0:
                    csv_head = csv_head[:last_nl]
            try:
                rows_ttx = parse_csv_matrix(csv_head)
            except InvalidSaftFileError:
                rows_ttx = []
            for row in rows_ttx[1:50]:
                for cell in row[:5]:
                    d = parse_date(cell)
                    if d is not None and 2000 <= d.year <= 2100:
                        years_ttx.add(d.year)
        years_sorted = sorted(years_ttx)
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
            years=years_sorted,
            summary=(
                f"Tripletex hovedbok/bilagsoversikt CSV{_years_label(years_sorted)}. "
                "Har du flere månedsfiler eller Saldobalanse fra samme år, slipp alle sammen."
            ),
        )

    # 7. Tabular CSV: Journal, Saldobalanse, Parties, or Products
    csv_sample = head
    if size > len(head):
        last_nl = csv_sample.rfind(b"\n")
        if last_nl > 0:
            csv_sample = csv_sample[:last_nl]
    try:
        rows = parse_csv_matrix(csv_sample)
    except InvalidSaftFileError:
        rows = []
    if len(rows) >= 2:
        col_map = formats.detect_journal_columns(rows)
        if col_map is not None and formats.has_parseable_journal_rows(rows, col_map):
            years_csv = _sniff_years_from_journal_rows(rows, col_map.date, col_map.header_row_index)
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            if prog_slug is None and col_map.vendor_hint:
                found_vendor = identify_program(software=col_map.vendor_hint)
                if found_vendor is not None:
                    prog_slug, prog_name = found_vendor.slug, found_vendor.name
                else:
                    prog_name = col_map.vendor_hint
            who = f" fra {prog_name}" if prog_name else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="journal_csv",
                export_type_label=_EXPORT_LABELS["journal_csv"],
                target_route="ledger_import",
                ledger_format="journal_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=years_csv,
                summary=(
                    f"Hovedbok / bilagsjournal (CSV){who}{_years_label(years_csv)}. "
                    "Klar for gjennomgang og import."
                ),
            )

        if _looks_like_saldobalanse(rows):
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            who = f" fra {prog_name}" if prog_name else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="saldobalanse_csv",
                export_type_label=_EXPORT_LABELS["saldobalanse_csv"],
                target_route="saldobalanse",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=f"Saldobalanse (CSV){who}. Kan brukes til å opprette inngående balanse.",
            )

        sheet_kind_csv, sheet_years_csv, sheet_meta_csv = _detect_invoices_or_expenses(rows)
        if sheet_kind_csv == "invoices":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="invoices_csv",
                export_type_label=_EXPORT_LABELS["invoices_csv"],
                target_route="invoices_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years_csv,
                summary=(
                    f"Salgsfakturaer (CSV){_years_label(sheet_years_csv)}. "
                    "Kan forhåndsvises og importeres som fakturautkast eller utstedte fakturaer."
                ),
                details=sheet_meta_csv,
            )
        if sheet_kind_csv == "expenses":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="expenses_csv",
                export_type_label=_EXPORT_LABELS["expenses_csv"],
                target_route="expenses_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years_csv,
                summary=(
                    f"Utgifter eller leverandørfakturaer (CSV){_years_label(sheet_years_csv)}. "
                    "Kan forhåndsvises og importeres som betalte utgifter eller ubetalte fakturaer."
                ),
                details=sheet_meta_csv,
            )

        kind, meta_pp = _detect_parties_or_products(rows)
        if kind == "parties":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="parties_csv",
                export_type_label=_EXPORT_LABELS["parties_csv"],
                target_route="parties",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    "Kunde- eller leverandørliste (CSV). "
                    "Kan importeres direkte til kontaktregisteret."
                ),
                details=meta_pp,
            )
        if kind == "products":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="products_csv",
                export_type_label=_EXPORT_LABELS["products_csv"],
                target_route="products",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary="Produktliste (CSV). Kan importeres direkte til produktregisteret.",
                details=meta_pp,
            )

    # Check if text looks like an unknown plain text file
    _ = decode_text_bytes(head[:256])
    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="low",
        summary=(
            "Filen ble ikke gjenkjent som SAF-T, Tripletex CSV, SIE4, GBAT10, hovedbok, "
            "saldobalanse, faktura-/utgiftsliste, kontakt-/produktliste eller bilagsarkiv."
        ),
    )
