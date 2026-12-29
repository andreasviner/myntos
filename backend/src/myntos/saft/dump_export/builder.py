"""Top-level portable ``regnskap-dump`` v1.0 ZIP builder and metadata/manifest assembly."""

from __future__ import annotations

import json
import tempfile
import zipfile
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from myntos import __version__
from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import utc_now
from myntos.core.clock import zip_datetime as _zip_datetime
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.db.session import release_db_before_io
from myntos.domain.faktura.models import (
    DEFAULT_DOCUMENT_NUMBER_FORMAT,
    DocumentSeries,
    DocumentYearSeries,
)
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.saft.dump_export.common import (
    _SPOOL_MAX_MEMORY,
    DUMP_FORMAT,
    DUMP_FORMAT_VERSION,
    RegnskapDump,
    _DumpWriter,
    dump_filename,
)
from myntos.saft.dump_export.documents import (
    _export_bank,
    _export_fixed_assets,
    _export_incoming,
    _export_payroll,
    _export_sales_invoices,
    _export_supplier_invoices,
)
from myntos.saft.dump_export.filings import (
    _export_filings,
    _export_imported_docs_and_logo,
)
from myntos.saft.dump_export.ledger import _export_vouchers_and_reports
from myntos.saft.dump_export.master_data import (
    _export_accounts,
    _export_dimensions,
    _export_parties,
    _export_products,
)
from myntos.saft.dump_export.snapshot import load_dump_snapshot
from myntos.storage.base import DocumentStorage


def _export_company_metadata(
    writer: _DumpWriter,
    *,
    company: Company,
    series: DocumentSeries | None,
    year_series_rows: list[DocumentYearSeries],
    logo_arc: str | None,
    bank_accounts_json: list[dict[str, Any]],
    fiscal_years: list[int],
    fy_by_year: dict[int, FinancialYear],
) -> None:
    """Write ``data/selskap.json`` with company settings, invoice series, and fiscal years."""
    vat_period_map = {
        "toMaaneder": "alminnelig",
        "maaned": "maanedlig",
        "aar": "aarstermin",
    }
    company_json = {
        "name": company.name,
        "orgnr": company.orgnr,
        "org_form": (company.organisation_form or ("PRIVAT" if company.is_private else "AS")),
        "address": company.address_line or "",
        "postal_code": company.postal_code or "",
        "city": company.city or "",
        "country": company.country or "NO",
        "email": company.email or "",
        "phone": company.phone or "",
        "website": company.website or "",
        "currency_code": company.currency_code or "NOK",
        "in_foretaksregisteret": company.in_foretaksregisteret,
        "vat_registered": company.vat_registered,
        "vat_registered_from": (
            company.vat_registered_from.isoformat() if company.vat_registered_from else None
        ),
        "vat_registered_until": (
            company.vat_registered_until.isoformat() if company.vat_registered_until else None
        ),
        "vat_period_type": (
            "primaernaering"
            if company.vat_category == "primaernaering"
            else vat_period_map.get(company.vat_period_type, "alminnelig")
        ),
        "industry_code": company.industry_code or "",
        "landbruk": bool(company.landbruk),
        "next_invoice_number": series.next_number if series is not None else 1,
        "invoice_number_format": (
            series.number_format.value
            if series is not None
            else DEFAULT_DOCUMENT_NUMBER_FORMAT.value
        ),
        "invoice_year_series": [
            {"year": row.year, "next_number": row.next_number} for row in year_series_rows
        ],
        "first_financial_year": min(fiscal_years) if fiscal_years else None,
        "logo_path": logo_arc,
        "bank_accounts": bank_accounts_json,
        "fiscal_years": [
            {
                "year": fy,
                "start_date": (
                    fy_by_year[fy].start_date.isoformat() if fy in fy_by_year else f"{fy}-01-01"
                ),
                "end_date": (
                    fy_by_year[fy].end_date.isoformat() if fy in fy_by_year else f"{fy}-12-31"
                ),
                "status": (
                    "closed"
                    if (fy in fy_by_year and fy_by_year[fy].closed_at is not None)
                    else "open"
                ),
            }
            for fy in fiscal_years
        ],
    }
    writer.add_json("data/selskap.json", company_json)


def _write_readme_and_manifest(
    archive: zipfile.ZipFile,
    writer: _DumpWriter,
    *,
    company: Company,
    moment: datetime,
    fiscal_years: list[int],
    counts: dict[str, int],
) -> None:
    """Write ``README.txt`` (with SHA-256 checksums) and root ``manifest.json``."""
    local_stamp = moment.astimezone(_OSLO).strftime("%d.%m.%Y kl. %H:%M")
    years_label = ", ".join(str(y) for y in fiscal_years) if fiscal_years else "Ingen posteringer"
    readme_lines = [
        "REGNSKAPSDUMP FRA MYNTOS",
        "========================",
        "",
        f"Selskap: {company.name}" if company.orgnr else f"Navn: {company.name}",
        (
            f"Organisasjonsnummer: {_fmt_orgnr(company.orgnr)}"
            if company.orgnr
            else "Type: Privatperson uten organisasjonsnummer"
        ),
        f"Eksportert fra: Myntos {__version__}",
        f"Eksportert: {local_stamp} (norsk tid)",
        f"Regnskapsår: {years_label}",
        *(
            ["MERKNAD: TESTFORETAK - kun for testing, ikke gyldig regnskapsmateriale."]
            if getattr(company, "is_test", False)
            else []
        ),
        "",
        "INNHOLD I ARKIVET",
        "-----------------",
        f"- Kontoer: {counts['accounts']}",
        f"- Kunder og leverandører: {counts['parties']}",
        f"- Produkter: {counts['products']}",
        f"- Bilag: {counts['vouchers']} ({counts['voucher_lines']} posteringslinjer)",
        f"- Bilagsvedlegg (PDF/bilder): {counts['attachments']}",
        f"- Utgående fakturaer / kreditnotaer: {counts['sales_invoices']}",
        f"- Leverandørfakturaer: {counts['supplier_invoices']}",
        f"- Anleggsmidler: {counts['fixed_assets']}",
        f"- Mottatte dokumenter: {counts['incoming_documents']}",
        "",
        "MAPPESTRUKTUR",
        "-------------",
        "- bilag/: Alle opplastede bilagsvedlegg (PDF og bilder) sortert på år og bilag.",
        "- fakturaer/: Utstedte fakturaer og kreditnotaer (PDF, EHF XML, vedlegg, purringer).",
        "- rapporter/: Norske CSV-rapporter (saldobalanse, hovedbok, bilagsjournal, lister).",
        "- bank/: Arkiverte kontoutskrifter (camt.053) og OCR-filer.",
        "- mottatt/: Mottatte EHF-fakturaer og e-postvedlegg.",
        "- lonn/: Arkiverte lønnsslipper som PDF (uten fødselsnummer).",
        "- innleveringer/: Arkiverte XML-filer og kvitteringer for offentlige oppgaver.",
        "- data/: Strukturerte JSON-filer for tapsfri import til Myntos eller Kronel.",
        "- manifest.json: Maskinlesbar innholdsfortegnelse med SHA-256-kontrollsummer.",
        "",
        "Arkivet kan importeres direkte i Myntos (Hent regnskapet fra et annet program) "
        "og Kronel (Flytt fra Myntos).",
        "Inneholder personopplysninger og regnskapsdokumentasjon "
        "(bokføringsloven § 13). Oppbevar filen trygt.",
    ]
    if writer.warnings:
        readme_lines.extend(["", "MERKNADER", "---------", *[f"- {w}" for w in writer.warnings]])
    readme_lines.extend(["", "SHA-256 KONTROLLSUMMER", "----------------------"])
    for path, meta in sorted(writer.files_meta.items()):
        readme_lines.append(f"{meta['sha256']}  {path}")
    readme_lines.append("")
    writer.add_bytes("README.txt", "\n".join(readme_lines).encode("utf-8"))

    manifest = {
        "format": DUMP_FORMAT,
        "format_version": DUMP_FORMAT_VERSION,
        "source_program": "myntos",
        "source_program_name": "Myntos",
        "source_version": __version__,
        "exported_at": moment.isoformat(),
        "includes_saft": False,
        "company": {
            "name": company.name,
            "orgnr": company.orgnr,
            "org_form": (company.organisation_form or ("PRIVAT" if company.is_private else "AS")),
            "currency_code": company.currency_code or "NOK",
        },
        "fiscal_years": fiscal_years,
        "counts": counts,
        "warnings": writer.warnings,
        "files": writer.files_meta,
    }
    manifest_info = zipfile.ZipInfo(filename="manifest.json", date_time=writer.zip_time)
    manifest_info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(
        manifest_info, json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
    )


async def build_regnskap_dump(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    year: int | None = None,
    exported_at: datetime | None = None,
    include_unmasked_fnr_filings: bool = True,
) -> RegnskapDump:
    """Assemble a complete portable ``regnskap-dump`` v1.0 ZIP for ``company``.

    Every database query filters explicitly on ``company.id`` so another
    company's vouchers, attachments, invoices, bank statements, filings, or
    imported documents can never enter the archive. When
    ``include_unmasked_fnr_filings`` is ``False``, raw-fødselsnummer filing XMLs
    (``a02.xml``, RF-1086 ``underskjema_*``, and ENK ``skattemelding`` files)
    are omitted from the archive.
    """
    moment = exported_at or utc_now()
    zip_time = _zip_datetime(moment)

    # Phase 1: Snapshot every company-scoped DB table & derived opening balance
    # before releasing the DB connection for multi-file R2/PDF/ZIP I/O.
    snapshot = await load_dump_snapshot(
        db,
        company=company,
        year=year,
        include_unmasked_fnr_filings=include_unmasked_fnr_filings,
    )
    await release_db_before_io(db)

    spool: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(  # noqa: SIM115
        max_size=_SPOOL_MAX_MEMORY
    )

    try:
        with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            writer = _DumpWriter(archive, zip_time)

            # 1-4. Master data: accounts, dimensions, parties, products
            accounts_json = _export_accounts(
                writer,
                accounts=snapshot.accounts,
                year=year,
                fiscal_years=snapshot.fiscal_years,
                derived_account_openings=snapshot.openings.account_by_year,
            )
            dimensions_json = _export_dimensions(writer, dim_types=snapshot.dim_types)
            party_key_by_id, parties_json = _export_parties(
                writer,
                parties=snapshot.parties,
                year=year,
                fiscal_years=snapshot.fiscal_years,
                derived_party_openings=snapshot.openings.party_by_year,
            )
            products_json = _export_products(writer, products=snapshot.products)

            # 5. Posted vouchers, attachments, explanations, and per-year CSV reports
            ledger = await _export_vouchers_and_reports(
                storage,
                writer,
                snapshot=snapshot,
                accounts_json=accounts_json,
                party_key_by_id=party_key_by_id,
            )

            # 6-11. Invoices, fixed assets, bank, incoming docs, payroll
            invoices_json = await _export_sales_invoices(
                storage,
                writer,
                snapshot=snapshot,
                moment=moment,
                party_key_by_id=party_key_by_id,
                tx_key_by_pk=ledger.tx_key_by_pk,
            )
            si_json = _export_supplier_invoices(
                writer,
                snapshot=snapshot,
                party_key_by_id=party_key_by_id,
                tx_key_by_pk=ledger.tx_key_by_pk,
            )
            assets_json = _export_fixed_assets(writer, snapshot=snapshot)
            bank_accounts_json = await _export_bank(storage, writer, snapshot=snapshot)
            incoming_json = await _export_incoming(
                storage,
                writer,
                snapshot=snapshot,
                tx_key_by_pk=ledger.tx_key_by_pk,
            )
            await _export_payroll(
                storage,
                writer,
                snapshot=snapshot,
                tx_key_by_pk=ledger.tx_key_by_pk,
            )

            # 12-13. Statutory filings, previously imported documents, and company logo
            await _export_filings(
                storage,
                writer,
                company=company,
                snapshot=snapshot,
                include_unmasked_fnr_filings=include_unmasked_fnr_filings,
            )
            logo_arc = await _export_imported_docs_and_logo(
                storage, writer, company=company, snapshot=snapshot
            )

            # 14. Company & fiscal years metadata
            _export_company_metadata(
                writer,
                company=company,
                series=snapshot.document_series,
                year_series_rows=snapshot.document_year_series,
                logo_arc=logo_arc,
                bank_accounts_json=bank_accounts_json,
                fiscal_years=ledger.fiscal_years,
                fy_by_year=ledger.fy_by_year,
            )

            counts = {
                "accounts": len(accounts_json),
                "dimensions": len(dimensions_json),
                "parties": len(parties_json),
                "products": len(products_json),
                "vouchers": ledger.vouchers_count,
                "voucher_lines": ledger.total_lines,
                "attachments": ledger.attachments_exported,
                "sales_invoices": len(invoices_json),
                "supplier_invoices": len(si_json),
                "fixed_assets": len(assets_json),
                "bank_accounts": len(bank_accounts_json),
                "incoming_documents": len(incoming_json),
            }

            # 15-16. README.txt and root manifest.json
            _write_readme_and_manifest(
                archive,
                writer,
                company=company,
                moment=moment,
                fiscal_years=ledger.fiscal_years,
                counts=counts,
            )

        spool.seek(0)
        return RegnskapDump(
            filename=dump_filename(company.orgnr, moment, year=year, company_id=company.id),
            spool=spool,
            file_count=len(writer.files_meta) + 1,
        )
    except BaseException:
        spool.close()
        raise
