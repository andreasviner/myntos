"""SAF-T Financial: check a financial year, then download it.

SAF-T is not a periodic filing. The file is produced when Skatteetaten asks for
it at a bokettersyn and uploaded by hand through Altinn form RF-1363, so there is
nothing here to submit, only a file to hand over:

``GET /companies/{id}/saft/kontroll?aar=&versjon=``
    What the cross-reference check finds in the year, without producing a file.
    This is what the page shows before offering the download.

``GET /companies/{id}/saft/fil?aar=&versjon=``
    The file itself, named the way RF-1363 wants it. Refused with the findings
    when any of them would fail at the auditor: a file that is wrong in ways the
    XSD does not see looks like compliance and is not.

Reading the books is all either route needs (``LEDGER_READ``), deliberately: the
person most likely to want this file is a revisor who was given read access and
nothing else.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, cast
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from myntos import __version__
from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, Storage
from myntos.api.files import FILE_SECURITY_HEADERS, content_disposition, file_response
from myntos.api.v1._findings import FindingResponse as FindingResponse
from myntos.api.v1._findings import localize_findings as _findings
from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.saft import dump_export, export, repatriation, service, xlsx_export
from myntos.saft.check import Severity
from myntos.saft.errors import UnsupportedSaftVersionError

router = APIRouter(tags=["saft"])

_Year = Annotated[int, Query(ge=2000, le=2100)]
_Version = Annotated[export.SaftVersion | None, Query()]


class CheckResponse(BaseModel):
    # Named, like every company-scoped answer, so the frontend's company wall
    # can refuse it if it ever arrives for the wrong set of books.
    company_id: int
    year: int
    version: str
    versions: list[str]
    exportable: bool
    number_of_entries: int
    total_debit: Decimal
    total_credit: Decimal
    findings: list[FindingResponse]


def _version(year: int, asked: export.SaftVersion | None) -> export.SaftVersion:
    if year < export.FIRST_EXPORTABLE_YEAR:
        raise UnsupportedSaftVersionError(
            f"SAF-T for {year} skal leveres i et eldre format enn Myntos lager; "
            f"Myntos eksporterer fra {export.FIRST_EXPORTABLE_YEAR}"
        )
    version = asked or export.version_for_year(year)
    if version not in export.allowed_versions(year):
        raise UnsupportedSaftVersionError(
            f"SAF-T for {year} må leveres i versjon "
            + " eller ".join(v.value for v in export.allowed_versions(year))
        )
    return version


@router.get("/companies/{company_id}/saft/kontroll", openapi_extra=KEY_READ)
async def check_year(
    aar: _Year,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    versjon: _Version = None,
) -> CheckResponse:
    """Check one year's SAF-T file before making it: the findings and totals, no file.

    SAF-T Financial is the standard XML export of a company's whole general
    ledger for one financial year, in a format set by Skatteetaten (the
    Norwegian Tax Administration). It is not filed on a schedule: a company
    produces it when Skatteetaten asks for it, usually at a tax audit
    (bokettersyn), and the person uploads it themselves in Altinn on form
    RF-1363. It is also how books move to another accounting program.

    Altinn checks only the XML schema. This runs the cross-reference check an
    auditor would: every account, customer, supplier, VAT code and dimension a
    line points to is in the file's master data, every account has a reporting
    code (næringsspesifikasjon) from the year's published list, vouchers and
    the ledger balance, the opening balance sums to zero, and no identifier is
    longer than the schema allows. ``exportable`` is false while any finding
    has severity ``feil``, and ``GET /saft/fil`` then refuses. A ``merknad`` is
    a note, such as ``udisponert_resultat`` (an earlier year was not closed in
    Myntos) or ``inngaende_balanse_fra_bilag`` (the opening voucher appears as
    opening balances rather than as an entry). Messages are Norwegian and may
    quote names from the books; decide from ``code``.

    ``aar`` is the year, 2025 or later: earlier years belong to an older format
    Myntos never had data for. ``versjon`` is optional; ``1.30`` is the default
    up to 2026 with ``1.40`` allowed beside it, and from 2027 only ``1.40`` is
    accepted. ``versions`` lists what the year allows. Refusals: 404
    ``saft_year_not_found`` (no books for the year) and 422
    ``unsupported_saft_version``. Needs read access only, on purpose: the
    person who most often needs the file is an auditor with read access.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    version = _version(aar, versjon)
    snapshot = await service.load(
        db,
        company=context.company,
        year=aar,
        exported_by=user,
        software_version=__version__,
        created_at=utc_now(),
    )
    findings = service.findings(snapshot)
    return CheckResponse(
        company_id=context.company.id,
        year=aar,
        version=version.value,
        versions=[v.value for v in export.allowed_versions(aar)],
        exportable=not any(f.severity is Severity.FEIL for f in findings),
        number_of_entries=len(snapshot.audit.entries),
        total_debit=snapshot.audit.total_debit,
        total_credit=snapshot.audit.total_credit,
        findings=_findings(findings),
    )


@router.get("/companies/{company_id}/saft/fil", response_model=None, openapi_extra=KEY_READ)
async def download_year(
    aar: _Year,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    versjon: _Version = None,
) -> Response:
    """The SAF-T Financial XML file for one financial year, as a download.

    Same ``aar`` and ``versjon`` as ``GET /saft/kontroll``, which should be
    called first and shown. The body is ``application/xml``, named in
    ``Content-Disposition`` the way RF-1363 requires,
    ``SAF-T Financial_<orgnr>_<yyyymmddhhmmss>_1_1.xml`` in Oslo time, so keep
    the name. It holds the company's whole ledger for the year, with names and
    addresses of customers and suppliers and the name of the person who made
    it: personal data, to be handed only to whoever asked for it.

    Nothing is submitted anywhere; uploading to Altinn is the person's job.
    The check runs again here, and the file is refused with 422
    ``saft_not_exportable`` and the blocking ``findings`` when it finds an
    error: a file that passes the schema and fails at the auditor looks like
    compliance and is not. Also 404 ``saft_year_not_found`` and 422
    ``unsupported_saft_version``. Needs read access only.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    version = _version(aar, versjon)
    created_at = utc_now()
    snapshot = await service.load(
        db,
        company=context.company,
        year=aar,
        exported_by=user,
        software_version=__version__,
        created_at=created_at,
    )
    findings = service.findings(snapshot)
    blocking = [f for f in findings if f.severity is Severity.FEIL]
    if blocking:
        # Answered here rather than raised: the generic handler renders a
        # message and a code, and what the person needs is the list.
        detail = (
            "SAF-T Financial XML krever et 9-sifret organisasjonsnummer. "
            "Bruk portabel regnskapsdump (ZIP) eller Excel-eksport (.xlsx) i stedet."
            if not context.company.has_orgnr
            else "SAF-T-filen ville ikke holdt ved et bokettersyn. Se funnene."
        )
        from myntos.api.errors import localized_error_detail

        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": localized_error_detail("saft_not_exportable", detail),
                "code": "saft_not_exportable",
                "findings": [f.model_dump() for f in _findings(blocking)],
            },
        )
    orgnr = require_company_orgnr(context.company, feature="SAF-T Financial XML")
    # Release the DB connection before CPU-bound XML tree serialization on a
    # worker thread (snapshot.audit is an immutable dataclass tree with zero
    # ORM/session references).
    await release_db_before_io(db)
    content = await asyncio.to_thread(export.build_xml, snapshot.audit, version)
    name = export.filename(orgnr, created_at)
    return file_response(
        content,
        media_type="application/xml",
        filename=name,
        disposition="attachment",
        fallback="SAF-T.xml",
    )


_ExportFormat = Annotated[Literal["pdf", "txt"], Query(alias="format")]
_STREAM_CHUNK_BYTES = 256 * 1024


@router.get(
    "/companies/{company_id}/eksport/komplett",
    response_model=None,
)
async def download_complete_export(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download a complete repatriation ZIP of the company's entire accounting archive.

    Norwegian bookkeeping law (bokføringsloven § 13 and bokføringsforskriften
    § 7-5) requires a company to keep all primary accounting material for five
    years and be able to produce or repatriate it on demand, even when leaving
    an accounting program. SAF-T Financial alone carries the general ledger and
    balances, never the receipts or PDFs behind the vouchers.

    This endpoint builds and streams a single ZIP archive named
    ``myntos-eksport-<orgnr>-<yyyymmdd>.zip`` containing:

    - ``README.txt``: Norwegian manifest with company details, export timestamp,
      folder counts, and a SHA-256 checksum for every file in the archive.
    - ``saft/``: SAF-T Financial XML (v1.30 up to 2026, v1.40 from 2027) for
      every financial year with posted entries. If a year has blocking SAF-T
      errors (or predates 2025), a ``.txt`` note explaining why is included
      instead of failing the entire export.
    - ``bilag/``: every archived voucher attachment (receipts, invoices,
      photos) plus any manual voucher explanations (§ 5-12).
    - ``fakturaer/``: rendered PDF and frozen EHF XML for every issued sales
      invoice and credit note.
    - ``bank/``: every archived bank statement file (camt.053).
    - ``innleveringer/``: archived MVA, skattemelding, RF-1086, and årsregnskap
      filing XMLs and receipts (filings carrying unmasked fødselsnummer, such as
      A-melding A02, RF-1086 underskjema, and ENK skattemelding XMLs, are
      included only for callers with ``ledger:write``).
    - ``importerte-dokumenter/``: archived documents kept from a previous
      program's export (such as Fiken's complete export).
    - ``mottatt/``: received incoming EHF XMLs and emailed bilag attachments.

    Strictly scoped to ``company_id``; another company's files can never enter
    the ZIP. Contains personal data (names, addresses, receipts) and should be
    handled accordingly. Human-only in the browser (403 ``not_for_agent_keys``
    for API keys); needs ``ledger:read`` (with ``ledger:write`` required for
    unmasked-fnr statutory filing XMLs).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company_id = context.company.id
    built = await repatriation.build_complete_export(
        db,
        storage,
        company=context.company,
        exported_by=user,
        exported_at=utc_now(),
        include_unmasked_fnr_filings=has_permission(
            context.membership.role, Permission.LEDGER_WRITE
        ),
    )
    # Release the database connection back to the pool before streaming a
    # potentially multi-hundred-MB ZIP archive to a slow client, ensuring the
    # spooled archive is closed if teardown fails or is cancelled.
    try:
        await release_db_before_io(db)
        await db.close()
    except BaseException:
        built.spool.close()
        raise

    def _chunks() -> Iterator[bytes]:
        try:
            while chunk := built.spool.read(_STREAM_CHUNK_BYTES):
                yield chunk
        except Exception:
            logging.getLogger(__name__).exception(
                "Could not stream complete export archive for company %s", company_id
            )
            raise
        finally:
            built.spool.close()

    headers = dict(FILE_SECURITY_HEADERS)
    headers["Content-Disposition"] = content_disposition(
        "attachment", built.filename, fallback="myntos-eksport.zip"
    )
    return StreamingResponse(
        _chunks(),
        media_type="application/zip",
        headers=headers,
    )


@router.get(
    "/companies/{company_id}/eksport/dump",
    response_model=None,
)
async def download_regnskap_dump(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Download a portable regnskap dump (ZIP with PDFs, images, CSVs, and JSON; no SAF-T).

    Unlike ``GET /eksport/komplett`` and ``GET /saft/fil``, this endpoint does
    not generate or require SAF-T Financial XML and never blocks on SAF-T
    grouping codes or pre-2025 fiscal years. It streams a single ZIP archive
    named ``myntos-dump-<orgnr>-<yyyymmdd>.zip`` (or
    ``myntos-dump-<orgnr>-<aar>-<yyyymmdd>.zip`` when ``aar`` is specified)
    following the portable ``regnskap-dump`` v1.0 specification shared with
    sister program Kronel:

    - ``manifest.json`` and ``README.txt``: source metadata
      (``source_program: "myntos"``), fiscal years, counts, and SHA-256
      checksums for every file in the archive.
    - ``bilag/``: every uploaded voucher attachment (PDFs and images) plus
      § 5-12 manual voucher explanations (``bilag/begrunnelser.txt``).
    - ``fakturaer/``: rendered PDFs, frozen EHF XMLs, extra attachments, and
      payment-reminder PDFs for every issued sales invoice and credit note.
    - ``rapporter/``: Norwegian Excel-friendly CSV reports (chart of accounts,
      customers, suppliers, products, invoices, supplier invoices, and per-year
      saldobalanse, bilagsjournal, and hovedbok).
    - ``bank/``, ``mottatt/``, ``lonn/``, ``innleveringer/``, ``selskap/``, and
      ``importerte-dokumenter/``: archived bank statements, incoming EHF and
      emailed bilag, payslip PDFs (with masked national IDs only), statutory
      filing XMLs and receipts (unmasked-fnr filing XMLs are included only for
      callers with ``ledger:write``), company logo, and previously imported files.
    - ``data/``: exact-Decimal JSON tables for lossless import back into Myntos
      (auto-detected under «Hent regnskapet fra et annet program») or directly
      into Kronel («Flytt fra Myntos»), binding every bilag PDF and image to
      its voucher.

    Pass optional ``aar`` (2000 to 2100) to limit vouchers, invoices, and reports
    to one financial year; omit it to export the entire company archive.
    Strictly scoped to ``company_id``; human-only in the browser (403
    ``not_for_agent_keys`` for API keys); requires ``ledger:read`` (with
    ``ledger:write`` required for unmasked-fnr statutory filing XMLs).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company_id = context.company.id
    built = await dump_export.build_regnskap_dump(
        db,
        storage,
        company=context.company,
        year=aar,
        exported_at=utc_now(),
        include_unmasked_fnr_filings=has_permission(
            context.membership.role, Permission.LEDGER_WRITE
        ),
    )
    try:
        await release_db_before_io(db)
        await db.close()
    except BaseException:
        built.spool.close()
        raise

    def _chunks() -> Iterator[bytes]:
        try:
            while chunk := built.spool.read(_STREAM_CHUNK_BYTES):
                yield chunk
        except Exception:
            logging.getLogger(__name__).exception(
                "Could not stream regnskap dump archive for company %s", company_id
            )
            raise
        finally:
            built.spool.close()

    headers = dict(FILE_SECURITY_HEADERS)
    headers["Content-Disposition"] = content_disposition(
        "attachment", built.filename, fallback="myntos-dump.zip"
    )
    return StreamingResponse(
        _chunks(),
        media_type="application/zip",
        headers=headers,
    )


@router.get(
    "/companies/{company_id}/eksport/paragraf-7-5",
    response_model=None,
    openapi_extra=KEY_READ,
)
async def download_section_7_5_letter(
    context: CurrentCompany,
    db: DbSession,
    fmt: _ExportFormat = "pdf",
) -> Response:
    """Download a ready-to-send bokføringsforskriften § 7-5 EEA storage notification letter.

    Since 2025-01-27, bokføringsforskriften § 7-5 allows Norwegian companies to
    store electronic accounting material inside the EEA without applying for
    dispensation, provided the company notifies Skatteetaten (skattekontoret)
    in writing about what is stored abroad, where it is stored, and how control
    authorities get readable and printable access from Norway.

    Returns a pre-filled Norwegian bokmål letter addressed to Skatteetaten for
    this company (name, orgnr, address, Myntos's EEA infrastructure: PostgreSQL
    in EU/EEA, Cloudflare R2 with ``jurisdiction=eu``, API in Norway, and access
    via SAF-T and full ZIP export), leaving placeholders only for date and
    signature.

    Query parameter ``format`` selects ``pdf`` (default, printable A4 PDF) or
    ``txt`` (plain UTF-8 text). Nothing is sent to Skatteetaten by Myntos; the
    company signs and submits the letter itself. Needs ``ledger:read`` only
    (any role) and ``read`` scope for agent keys.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    name = repatriation.section_7_5_filename(
        context.company.orgnr, fmt, company_id=context.company.id
    )
    if fmt == "txt":
        body = repatriation.render_section_7_5_text(context.company).encode("utf-8")
        return file_response(
            body,
            media_type="text/plain; charset=utf-8",
            filename=name,
            disposition="attachment",
            fallback="paragraf-7-5.txt",
        )

    @dataclass(frozen=True)
    class _LetterCompany:
        name: str
        orgnr: str | None
        address_line: str | None
        postal_code: str | None
        city: str | None

    company_snap = _LetterCompany(
        name=context.company.name,
        orgnr=context.company.orgnr,
        address_line=context.company.address_line,
        postal_code=context.company.postal_code,
        city=context.company.city,
    )
    await release_db_before_io(db)
    pdf_bytes = await asyncio.to_thread(
        repatriation.render_section_7_5_pdf, cast(Any, company_snap)
    )
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=name,
        disposition="attachment",
        fallback="paragraf-7-5.pdf",
    )


def _today_norway() -> date:
    return utc_now().astimezone(ZoneInfo("Europe/Oslo")).date()


@router.get(
    "/companies/{company_id}/eksport/excel",
    response_model=None,
    openapi_extra=KEY_READ,
)
async def download_excel_workbook(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Download a single-workbook Excel (``.xlsx``) export of one financial year.

    Generates a standards-compliant OOXML ``.xlsx`` file containing seven sheets
    (``Oversikt``, ``Saldobalanse``, ``Resultatregnskap``, ``Balanse``,
    ``Hovedbok``, ``Kunder``, ``Leverandoerer``) directly from the company's
    ledger for ``year`` (defaulting to the current calendar year in Norway).
    All text cells are sanitized against spreadsheet formula injection and all
    amounts are written directly from exact ``Decimal`` balances.

    Refusals: 404 ``saft_year_not_found`` when the company has no financial year
    for ``year``. Strictly scoped to ``company_id``. Needs ``ledger:read`` only
    (any role) and ``read`` scope for agent keys.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    target_year = year or _today_norway().year
    snapshot = await service.load(
        db,
        company=context.company,
        year=target_year,
        exported_by=user,
        software_version=__version__,
        created_at=utc_now(),
    )
    # Release the DB connection before CPU-bound 7-sheet OOXML + ZIP compression
    # on a worker thread (snapshot.audit is a pure frozen dataclass tree).
    await release_db_before_io(db)
    content = await asyncio.to_thread(xlsx_export.build_workbook, snapshot.audit)
    name = xlsx_export.workbook_filename(
        context.company.orgnr, target_year, company_id=context.company.id
    )
    return file_response(
        content,
        media_type=xlsx_export.XLSX_MEDIA_TYPE,
        filename=name,
        disposition="attachment",
        fallback=f"regnskap_{target_year}.xlsx",
    )
