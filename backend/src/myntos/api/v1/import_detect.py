"""Auto-detection and supported-formats catalogue for accounting program imports.

``POST /companies/{id}/import/gjenkjenn``
    Inspect one or more uploaded files by their actual contents (XML headers,
    ZIP directories, Excel sheets, CSV columns, SIE4/GBAT10 markers, PDF cover
    pages) and report each file's export type, source accounting program,
    years, company orgnr match, and recommended Myntos import route. Stores and
    posts nothing.
``GET  /companies/{id}/import/formater``
    Return the machine-readable catalogue of all supported accounting programs
    and export formats.
"""

from __future__ import annotations

import asyncio
import io
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from myntos.api.deps import KEY_PREVIEW, KEY_READ, CurrentCompany, DbSession
from myntos.core.error_messages_en import localize_text
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.saft import detect
from myntos.saft.errors import InvalidSaftFileError

router = APIRouter(tags=["saft"])

MAX_DETECT_FILES = 100
# Cumulative PDF byte budget per /import/gjenkjenn call so a single multi-file
# upload cannot pin the isolated PDF parser semaphore across gigabytes of PDFs.
_MAX_TOTAL_PDF_DETECT_BYTES = 250 * 1024 * 1024
_PDF_MAGIC = b"%PDF"


def _upload_pdf_size(upload: UploadFile, name: str) -> int | None:
    """Return byte length if ``upload`` is a PDF (by extension or magic), else ``None``."""
    stream = upload.file
    try:
        stream.seek(0)
        head = stream.read(len(_PDF_MAGIC))
        is_pdf = head.startswith(_PDF_MAGIC) or name.lower().endswith(".pdf")
        if not is_pdf:
            stream.seek(0)
            return None
        if upload.size is not None:
            stream.seek(0)
            return int(upload.size)
        stream.seek(0, io.SEEK_END)
        length = int(stream.tell())
        stream.seek(0)
        return length
    except (AttributeError, io.UnsupportedOperation, OSError, ValueError):
        return None


_DETECT_BODY: dict[str, Any] = {
    "required": True,
    "content": {
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["files"],
                "properties": {
                    "files": {
                        "type": "array",
                        "items": {"type": "string", "format": "binary"},
                        "description": "One or more accounting export files to auto-detect.",
                    },
                },
            }
        }
    },
}


class DetectedFileResponse(BaseModel):
    filename: str
    size: int
    export_type: detect.ExportType
    export_type_label: str
    target_route: detect.TargetRoute
    ledger_format: str | None = None
    program_slug: str | None = None
    program_name: str | None = None
    confidence: detect.Confidence
    years: list[int] = Field(default_factory=list)
    orgnr: str | None = None
    orgnr_matches: bool | None = None
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class DetectImportResponse(BaseModel):
    company_id: int
    files: list[DetectedFileResponse]
    #: Suggested source program across all uploaded files when consistent.
    detected_program_slug: str | None = None
    detected_program_name: str | None = None
    #: Grouping of indices/counts per target route for unified UI routing.
    routes: dict[str, int] = Field(default_factory=dict)


class SupportedProgramResponse(BaseModel):
    slug: str
    name: str
    region: str
    recommended_format: str
    supported_formats: list[str]
    has_complete_export: bool
    export_guide: str


class SupportedFormatResponse(BaseModel):
    code: str
    label: str
    extensions: list[str]
    target_route: str
    description: str


class SupportedFormatsCatalogueResponse(BaseModel):
    company_id: int
    programs: list[SupportedProgramResponse]
    formats: list[SupportedFormatResponse]


@router.post(
    "/companies/{company_id}/import/gjenkjenn",
    summary="Auto-detect accounting program and export format for uploaded files",
    openapi_extra={**KEY_PREVIEW, "requestBody": _DETECT_BODY},
)
async def detect_import_files(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> DetectImportResponse:
    """Auto-detect accounting program, export format, years, and target route for uploaded files.

    Inspects real file contents without storing or posting anything:

    - **SAF-T Financial** (``saft_xml``, ``saft_zip``, ``complete_export_zip``,
      including Fiken's «Komplett eksport» and Visma eAccounting's nested SAF-T
      ZIPs): reads ``Header/SoftwareCompanyName``, ``Header/SoftwareID``,
      ``RegistrationNumber`` (checked against this company's orgnr), and
      selection year.
    - **Tripletex Årsregnskap CSV dumps** (``tripletex_csv_dump``: ZIP or loose
      monthly CSVs) and **Tripletex printout PDFs** (``tripletex_printout_pdf``).
    - **Nordic SIE4** (``sie4``: ``.se``/``.si``) and **Norwegian GBAT10**
      (``gbat10``).
    - **Hovedbok / General Ledger**, **Saldobalanse / Trial Balance**,
      **Salgsfakturaer** (``invoices_csv``, ``invoices_xlsx``),
      **Utgifter / leverandørfakturaer** (``expenses_csv``, ``expenses_xlsx``),
      **Kunder/leverandører**, and **Produkter** in both CSV and Excel
      (``.xlsx``) from Tripletex, Fiken, PowerOffice Go, Conta, Visma, DNB,
      SpareBank 1, Uni Economy, 24SevenOffice, Duett, Xledger, Luca, Systima,
      Agro, Fortnox, Xero, and QuickBooks.
    - **Standalone Bilag ZIP archives** (``bilag_zip``), **bank camt.053**
      (``bank_camt``), **EHF invoices** (``ehf_invoice``), **Altinn MVA-melding
      XML** (``mva_melding_xml``), and **Altinn A07 reconciliation reports**
      (``a07_avstemming``).

    Each file reports ``target_route`` (``ledger_import``, ``printout_vedlegg``,
    ``bilag_zip``, ``saldobalanse``, ``parties``, ``products``,
    ``invoices_csv``, ``expenses_csv``, ``bank``, ``ehf``, ``mva``,
    ``amelding``, or ``unsupported``) and optional ``ledger_format`` to forward
    to ``POST /api/v1/companies/{company_id}/saft/innlesing``.

    Refusals: 422 ``invalid_saft_file`` when no files or more than 100 files
    are sent. Preview-only (stores nothing); requires ``ledger:write``.
    """
    # Check permissions before spooling potentially large export archives, and
    # release the DB connection before reading multipart uploads or running
    # threadpool format detection.
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company_id = context.company.id
    company_orgnr = context.company.orgnr
    await release_db_before_io(db)
    detected: list[DetectedFileResponse] = []
    program_votes: list[tuple[str, str]] = []
    route_counts: dict[str, int] = {}

    async with request.form(max_files=MAX_DETECT_FILES + 20, max_fields=20) as form:
        uploads = [value for value in form.getlist("files") if isinstance(value, UploadFile)]
        if not uploads:
            raise InvalidSaftFileError("velg minst en fil for å gjenkjenne eksportformatet")
        if len(uploads) > MAX_DETECT_FILES:
            raise InvalidSaftFileError(
                f"Myntos gjenkjenner høyst {MAX_DETECT_FILES} filer om gangen"
            )
        pdf_bytes_inspected = 0
        for upload in uploads:
            raw_name = "".join(ch for ch in (upload.filename or "") if ch.isprintable()).strip()
            name = raw_name[:255] or "fil"
            pdf_size = _upload_pdf_size(upload, name)
            if pdf_size is not None:
                if pdf_bytes_inspected + pdf_size > _MAX_TOTAL_PDF_DETECT_BYTES:
                    detected.append(
                        DetectedFileResponse(
                            filename=name,
                            size=pdf_size,
                            export_type="unsupported",
                            export_type_label=localize_text("Ikke gjenkjent format"),
                            target_route="unsupported",
                            confidence="low",
                            summary=localize_text(
                                "Samlet størrelse på PDF-filer i ett søk overstiger 250 MB. "
                                "Last opp færre PDF-filer om gangen."
                            ),
                        )
                    )
                    route_counts["unsupported"] = route_counts.get("unsupported", 0) + 1
                    continue
                pdf_bytes_inspected += pdf_size
            result = await asyncio.to_thread(
                detect.detect_file,
                name,
                upload.file,
                company_orgnr=company_orgnr,
                size=upload.size,
            )
            detected.append(
                DetectedFileResponse(
                    filename=result.filename,
                    size=result.size,
                    export_type=result.export_type,
                    export_type_label=localize_text(result.export_type_label),
                    target_route=result.target_route,
                    ledger_format=result.ledger_format,
                    program_slug=result.program_slug,
                    program_name=result.program_name,
                    confidence=result.confidence,
                    years=result.years,
                    orgnr=result.orgnr,
                    orgnr_matches=result.orgnr_matches,
                    summary=localize_text(result.summary),
                    details=result.details,
                )
            )
            route_counts[result.target_route] = route_counts.get(result.target_route, 0) + 1
            if result.program_slug and result.program_name:
                program_votes.append((result.program_slug, result.program_name))

    detected_program_slug: str | None = None
    detected_program_name: str | None = None
    if program_votes:
        # Pick the most frequently identified source program across the batch.
        best_slug, best_name = max(set(program_votes), key=program_votes.count)
        detected_program_slug, detected_program_name = best_slug, best_name

    return DetectImportResponse(
        company_id=company_id,
        files=detected,
        detected_program_slug=detected_program_slug,
        detected_program_name=detected_program_name,
        routes=route_counts,
    )


@router.get(
    "/companies/{company_id}/import/formater",
    summary="List all supported accounting programs and export formats",
    openapi_extra=KEY_READ,
)
async def list_import_formats(context: CurrentCompany) -> SupportedFormatsCatalogueResponse:
    """Return all supported accounting programs and export formats for migrating books into Myntos.

    Lists 18 Norwegian, Nordic, and international accounting programs
    (Tripletex, Fiken, PowerOffice Go, Conta, Visma eAccounting/Spiris, Visma
    Business/Global/.net/Mamut, DNB Regnskap, SpareBank 1 Regnskap, Uni Economy,
    24SevenOffice/Finago, Duett, Xledger, Luca Regnskap, Systima, Agro Økonomi,
    Fortnox, Xero, QuickBooks) together with their recommended and secondary
    export formats and Norwegian export instructions.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    catalogue = detect.supported_programs_catalogue()
    return SupportedFormatsCatalogueResponse(
        company_id=context.company.id,
        programs=[SupportedProgramResponse(**p) for p in catalogue["programs"]],
        formats=[SupportedFormatResponse(**f) for f in catalogue["formats"]],
    )
