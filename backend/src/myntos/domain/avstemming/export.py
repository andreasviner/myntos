"""Auditor documentation ZIP package for period and year-end reconciliation.

Builds a self-contained ZIP archive in pure Python with zero external PDF or
spreadsheet dependencies:

- ``avstemming-sammendrag-{year}.pdf``: multi-page A4 landscape PDF summary
  reusing :class:`myntos.domain.ledger.report_pdf._ReportWriter` and
  :mod:`myntos.domain.faktura.pdf` WinAnsi primitives
- ``avstemming-oversikt.csv``: 6-area summary table (UTF-8 BOM, ``;``, ``,``)
- ``bank-avvik.csv``: bank reconciliation totals and unmatched bank lines
- ``kunder-apne.csv``: open customer receivables reconciling to 1500
- ``leverandorer-apne.csv``: open supplier payables reconciling to 2400
- ``skatt-og-mva.csv``: VAT clearing accounts, MVA terms, payroll/A-melding
  and feriepenger balances, tax accounts 2500/2540, and optional live
  Skatteetaten claims
- ``manifest.json``: package metadata and exact SHA-256 hex checksums for every
  included document
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import as_utc, utc_now
from myntos.core.clock import zip_datetime as _zip_datetime
from myntos.core.formatting import filename_orgnr
from myntos.domain.avstemming.service import CheckStatus, ReconciliationReport
from myntos.domain.faktura.pdf import _kroner, wrap
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.report_csv import (
    _company_header,
    _encode_csv,
    _fmt_amount,
    _safe_text,
)
from myntos.domain.ledger.report_csv import _fmt_date as _csv_date
from myntos.domain.ledger.report_pdf import _fit, _ReportWriter
from myntos.domain.ledger.report_pdf import _fmt_date as _pdf_date

STATUS_LABELS: dict[CheckStatus, str] = {
    "avstemt": "Avstemt",
    "avvik": "Avvik",
    "mangler_grunnlag": "Mangler grunnlag",
    "ikke_relevant": "Ikke relevant",
}


@dataclass(frozen=True)
class ReconciliationZipPackage:
    """Built ZIP bytes ready to stream with ``Content-Disposition: attachment``."""

    filename: str
    content: bytes
    file_count: int


def zip_filename(company: Company, report: ReconciliationReport) -> str:
    """``avstemming-<orgnr>-<year>-<yyyymmdd>.zip``."""
    return (
        f"avstemming-{filename_orgnr(company.orgnr, company_id=company.id)}"
        f"-{report.year}-{report.as_of.strftime('%Y%m%d')}.zip"
    )


def _fmt_opt_amount(value: Decimal | None) -> str:
    return "-" if value is None else _kroner(value)


def _fmt_csv_dt(value: datetime | None) -> str:
    if value is None:
        return ""
    local = as_utc(value).astimezone(_OSLO)
    return f"{local:%d.%m.%Y %H:%M}"


# --- 1. Pure-Python PDF summary --------------------------------------------------


def render_reconciliation_pdf(
    report: ReconciliationReport,
    company: Company,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render the reconciliation summary as an A4 landscape WinAnsi PDF 1.4."""
    doc = _ReportWriter(
        company=company,
        title=f"Avstemmingsdokumentasjon {report.year}",
        period_label=f"Per {_pdf_date(report.as_of)}",
        landscape=True,
        generated_on=generated_on,
    )

    doc.section("Sammendrag av kontroller", space_before=4)
    doc.note(
        f"Avstemt: {report.summary.avstemt_antall}   |   "
        f"Avvik: {report.summary.avvik_antall}   |   "
        f"Mangler grunnlag: {report.summary.mangler_grunnlag_antall}   |   "
        f"Ikke relevant: {report.summary.ikke_relevant_antall}",
        size=8.5,
    )
    doc.y -= 4

    x_area = doc.left_x
    x_acc = doc.left_x + 195
    x_gl = doc.left_x + 410
    x_ref = doc.left_x + 515
    x_diff = doc.left_x + 620
    x_status = doc.left_x + 650

    def _head(w: _ReportWriter) -> None:
        w.page.text(x_area, w.y, "Område", size=8, bold=True)
        w.page.text(x_acc, w.y, "Kontoer", size=8, bold=True)
        w.page.right(x_gl, w.y, "Hovedbok", size=8, bold=True)
        w.page.right(x_ref, w.y, "Referanse", size=8, bold=True)
        w.page.right(x_diff, w.y, "Differanse", size=8, bold=True)
        w.page.text(x_status, w.y, "Status", size=8, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.6, grey=0.45)
        w.y -= 14

    _head(doc)
    doc.set_table_header(_head)

    for item in report.checks:
        doc.ensure(15)
        doc.page.text(
            x_area,
            doc.y,
            _fit(item.title, 8, x_acc - x_area - 8, bold=True),
            size=8,
            bold=True,
        )
        doc.page.text(
            x_acc,
            doc.y,
            _fit(", ".join(item.accounts), 8, x_gl - x_acc - 95),
            size=8,
        )
        doc.page.right(x_gl, doc.y, _fmt_opt_amount(item.gl_balance), size=8)
        doc.page.right(x_ref, doc.y, _fmt_opt_amount(item.reference_balance), size=8)
        doc.page.right(x_diff, doc.y, _fmt_opt_amount(item.difference), size=8)
        doc.page.text(x_status, doc.y, STATUS_LABELS[item.status], size=8, bold=True)
        doc.y -= 13

    doc.set_table_header(None)

    max_line_width = doc.right_x - doc.left_x - 16
    for item in report.checks:
        doc.section(f"{item.title} - {STATUS_LABELS[item.status]}", space_before=8)
        for line in wrap(item.summary, 8.5, max_line_width):
            doc.ensure(12)
            doc.page.text(doc.left_x, doc.y, line, size=8.5)
            doc.y -= 11.5

        if item.metrics:
            doc.y -= 2
            metric_value_budget = max(120.0, doc.right_x - (doc.left_x + 440))
            for metric in item.metrics:
                doc.ensure(12)
                doc.page.text(
                    doc.left_x + 10,
                    doc.y,
                    _fit(metric.label, 8, 420),
                    size=8,
                )
                doc.page.right(
                    doc.right_x,
                    doc.y,
                    _fit(metric.value, 8, metric_value_budget),
                    size=8,
                )
                doc.y -= 11

        if item.issues:
            doc.y -= 2
            for issue in item.issues:
                for line in wrap(f"* {issue}", 8, max_line_width - 10):
                    doc.ensure(12)
                    doc.page.text(doc.left_x + 10, doc.y, line, size=8)
                    doc.y -= 11

    doc.y -= 6
    doc.note(
        "Dokumentasjonen er generert automatisk fra bokførte bilag i Myntos per angitt "
        "avstemmingsdato. Se vedlagte CSV-filer og manifest.json for underliggende poster "
        "og SHA-256-sjekksummer.",
        size=7.5,
    )
    return doc.finalize()


# --- 2. Norwegian Excel CSV exports ----------------------------------------------


def _render_overview_csv(report: ReconciliationReport, company: Company) -> bytes:
    rows = _company_header(
        company,
        f"Avstemmingsoversikt {report.year}",
        f"Per {_csv_date(report.as_of)}",
    )
    rows.append(
        [
            "Område",
            "Status",
            "Kontoer",
            "Hovedbok (NOK)",
            "Referanse (NOK)",
            "Differanse (NOK)",
            "Oppsummering",
        ]
    )
    for item in report.checks:
        rows.append(
            [
                _safe_text(item.title),
                STATUS_LABELS[item.status],
                _safe_text(", ".join(item.accounts)),
                _fmt_amount(item.gl_balance),
                _fmt_amount(item.reference_balance),
                _fmt_amount(item.difference),
                _safe_text(item.summary),
            ]
        )
    rows.append([])
    rows.append(["SAMMENDRAG", "Avstemt", str(report.summary.avstemt_antall), "", "", "", ""])
    rows.append(["SAMMENDRAG", "Avvik", str(report.summary.avvik_antall), "", "", "", ""])
    rows.append(
        [
            "SAMMENDRAG",
            "Mangler grunnlag",
            str(report.summary.mangler_grunnlag_antall),
            "",
            "",
            "",
            "",
        ]
    )
    rows.append(
        [
            "SAMMENDRAG",
            "Ikke relevant",
            str(report.summary.ikke_relevant_antall),
            "",
            "",
            "",
            "",
        ]
    )
    return _encode_csv(rows)


def _render_bank_csv(report: ReconciliationReport, company: Company) -> bytes:
    bd = report.bank_details
    rows = _company_header(
        company,
        f"Bankavstemming og uavstemte banklinjer ({report.year})",
        f"Per {_csv_date(report.as_of)}",
    )
    rows.append(["Nøkkeltall", "Verdi"])
    rows.append(["Saldo hovedbok (1920)", _fmt_amount(bd.gl_1920_balance)])
    rows.append(["Utgående saldo siste kontoutskrift", _fmt_amount(bd.statement_closing_balance)])
    rows.append(
        [
            "Dato siste kontoutskrift",
            _csv_date(bd.statement_date) if bd.statement_date is not None else "Ingen",
        ]
    )
    diff = (
        bd.gl_1920_balance - bd.statement_closing_balance
        if bd.statement_closing_balance is not None
        else None
    )
    rows.append(["Differanse (hovedbok minus bank)", _fmt_amount(diff)])
    rows.append(["Antall uavstemte banklinjer", str(bd.unmatched_count)])
    rows.append([])
    rows.append(
        [
            "Bokføringsdato",
            "Retning",
            "Beløp (NOK)",
            "Motpart",
            "Tekst",
            "KID",
            "Bankreferanse",
        ]
    )
    for line in bd.unmatched_lines:
        rows.append(
            [
                _csv_date(line.booking_date),
                "Inn" if line.direction == "inn" else "Ut",
                _fmt_amount(line.amount),
                _safe_text(line.counterparty_name),
                _safe_text(line.remittance),
                _safe_text(line.kid),
                _safe_text(line.bank_reference),
            ]
        )
    return _encode_csv(rows)


def _render_psd2_bank_csv(report: ReconciliationReport, company: Company) -> bytes:
    """Export live PSD2 bank connection status and balances per connected account."""
    bd = report.bank_details
    rows = _company_header(
        company,
        f"PSD2 bankstatus og sanntidssaldo ({report.year})",
        f"Per {_csv_date(report.as_of)}",
    )
    rows.append(["Nøkkeltall", "Verdi"])
    rows.append(["Tilkoblede PSD2-kontoer", str(bd.psd2_connected_count)])
    rows.append(["Sum bokført saldo i bank (NOK)", _fmt_amount(bd.psd2_booked_total)])
    rows.append(["Sum disponibel saldo i bank (NOK)", _fmt_amount(bd.psd2_available_total)])
    rows.append(["Sist synkronisert (PSD2)", _fmt_csv_dt(bd.psd2_last_synced_at) or "Aldri"])
    rows.append(["Samtykker som utløper / er utløpt", str(bd.psd2_expiring_consents)])
    rows.append([])
    rows.append(
        [
            "Kontonummer",
            "Kontonavn",
            "Valuta",
            "Bokført saldo",
            "Disponibel saldo",
            "Saldo hentet",
            "Sist synkronisert",
            "Samtykkestatus",
        ]
    )
    for acct in bd.psd2_accounts:
        rows.append(
            [
                _safe_text(acct.account),
                _safe_text(acct.name),
                _safe_text(acct.currency),
                _fmt_amount(acct.booked_balance),
                _fmt_amount(acct.available_balance),
                _fmt_csv_dt(acct.balance_fetched_at),
                _fmt_csv_dt(acct.last_synced_at),
                _safe_text(acct.consent_status),
            ]
        )
    return _encode_csv(rows)


def _render_open_subledger_csv(
    report: ReconciliationReport,
    company: Company,
    *,
    is_customer: bool,
) -> bytes:
    sub = report.customer_subledger if is_customer else report.supplier_subledger
    title = (
        f"Åpne kundefordringer (1500) {report.year}"
        if is_customer
        else f"Åpen leverandørgjeld (2400) {report.year}"
    )
    party_col = "Kundenr." if is_customer else "Leverandørnr."
    name_col = "Kunde" if is_customer else "Leverandør"

    rows = _company_header(company, title, f"Per {_csv_date(report.as_of)}")
    rows.append(["Avstemming", "Beløp (NOK)"])
    rows.append(
        [
            f"Saldo hovedbok ({', '.join(sub.control_accounts)})",
            _fmt_amount(sub.control_account_balance),
        ]
    )
    rows.append(["Sum åpne poster per part", _fmt_amount(sub.totals.closing_balance)])
    rows.append(["Ufordelt på samlekonto", _fmt_amount(sub.unallocated_balance)])
    rows.append([])
    rows.append(
        [
            party_col,
            name_col,
            "Org.nr.",
            "Referanse",
            "Dokumentdato",
            "Forfallsdato",
            "Dager over forfall",
            "Beskrivelse",
            "Åpent beløp (NOK)",
        ]
    )
    for party in sub.parties:
        for item in party.open_items:
            rows.append(
                [
                    _safe_text(party.party_number),
                    _safe_text(party.name),
                    _safe_text(party.orgnr),
                    _safe_text(item.reference),
                    _csv_date(item.document_date),
                    _csv_date(item.due_date),
                    str(item.days_overdue),
                    _safe_text(item.description),
                    _fmt_amount(item.amount),
                ]
            )
    return _encode_csv(rows)


def _render_tax_and_vat_csv(report: ReconciliationReport, company: Company) -> bytes:
    md = report.mva_details
    pd = report.payroll_details
    td = report.tax_details

    rows = _company_header(
        company,
        f"MVA, lønn og skatt ({report.year})",
        f"Per {_csv_date(report.as_of)}",
    )

    rows.append(["MVA-kontoer", "Beløp (NOK)"])
    rows.append(["Mva-registrert", "Ja" if md.vat_registered else "Nei"])
    rows.append(["2700 Utgående merverdiavgift", _fmt_amount(md.balance_2700)])
    rows.append(["2710 Inngående merverdiavgift", _fmt_amount(md.balance_2710)])
    rows.append(["2711 Inngående merverdiavgift (ekstra)", _fmt_amount(md.balance_2711)])
    rows.append(["2740 Oppgjørskonto merverdiavgift", _fmt_amount(md.balance_2740)])
    rows.append(["Netto mva-balanse i hovedbok", _fmt_amount(md.net_vat_gl)])
    rows.append(["Forventet ikke-forfalt 2740", _fmt_amount(md.expected_open_2740)])
    rows.append(["Kodeavvik mva i perioden", _fmt_amount(md.coding_difference)])
    rows.append([])

    if md.terms:
        rows.append(
            [
                "MVA-terminer",
                "Næring",
                "Sluttdato",
                "Avsluttet",
                "Levert",
                "Endret",
                "Fastsatt mva (NOK)",
            ]
        )
        for term in md.terms:
            rows.append(
                [
                    _safe_text(term.label),
                    _safe_text(term.naering),
                    _csv_date(term.end_date),
                    "Ja" if term.is_ended else "Nei",
                    "Ja" if term.closed else "Nei",
                    "Ja" if term.changed_since_filed else "Nei",
                    _fmt_amount(term.fastsatt_mva),
                ]
            )
        rows.append([])

    rows.append(["Lønn, skattetrekk, AGA og feriepenger", "Beløp (NOK)"])
    rows.append(["Relevant for selskapet", "Ja" if pd.relevant else "Nei"])
    rows.append(["5000 Bruttolønn (LONN-journal)", _fmt_amount(pd.ledger_5000)])
    rows.append(["Innrapportert bruttolønn (A07/A-melding)", _fmt_amount(pd.reported_gross)])
    rows.append(["Differanse bruttolønn", _fmt_amount(pd.diff_gross)])
    rows.append(["2600 Forskuddstrekk (saldo)", _fmt_amount(pd.closing_2600)])
    rows.append(["Differanse forskuddstrekk (periode)", _fmt_amount(pd.diff_forskuddstrekk)])
    rows.append(["2770 Skyldig AGA (saldo)", _fmt_amount(pd.closing_2770)])
    rows.append(["Differanse AGA (periode)", _fmt_amount(pd.diff_aga)])
    rows.append(["2940 Skyldige feriepenger (hovedbok)", _fmt_amount(pd.closing_2940)])
    rows.append(["Opptjente feriepenger fra lønnskjøringer", _fmt_amount(pd.expected_2940)])
    rows.append(["Differanse feriepenger (2940)", _fmt_amount(pd.diff_2940)])
    rows.append([])

    rows.append(["Skatt og Skatteetaten", "Beløp (NOK)"])
    rows.append(["2500 Betalbar skatt, ikke fastsatt", _fmt_amount(td.balance_2500)])
    rows.append(["2540 Forskuddsskatt", _fmt_amount(td.balance_2540)])
    rows.append(["Netto skattebalanse (2500 - 2540)", _fmt_amount(td.net_tax_gl)])
    if td.skatteetaten is not None:
        rows.append(["Skatteetaten status", _safe_text(td.skatteetaten.status)])
        if td.skatteetaten.status_melding:
            rows.append(["Skatteetaten merknad", _safe_text(td.skatteetaten.status_melding)])
        if td.skatteetaten.tilgjengelig:
            rows.append(
                ["Skatteetaten utestående krav", _fmt_amount(td.skatteetaten.sum_utestaaende)]
            )
            rows.append(["Skatteetaten forfalt", _fmt_amount(td.skatteetaten.sum_forfalt)])
            rows.append(["Skatteetaten til gode", _fmt_amount(td.skatteetaten.sum_tilgode)])
            rows.append(["Skatteetaten netto saldo", _fmt_amount(td.skatteetaten.netto_saldo)])
    return _encode_csv(rows)


# --- 3. Assemble ZIP with SHA-256 manifest.json ----------------------------------


def build_reconciliation_zip(
    report: ReconciliationReport,
    company: Company,
    *,
    generated_at: datetime | None = None,
) -> ReconciliationZipPackage:
    """Build the auditor documentation ZIP with PDF, CSVs, and SHA-256 ``manifest.json``."""
    now = as_utc(generated_at or utc_now())
    generated_date = now.astimezone(_OSLO).date()
    stamp = _zip_datetime(now)

    artifacts: list[tuple[str, str, bytes]] = [
        (
            f"avstemming-sammendrag-{report.year}.pdf",
            "application/pdf",
            render_reconciliation_pdf(report, company, generated_on=generated_date),
        ),
        (
            "avstemming-oversikt.csv",
            "text/csv; charset=utf-8",
            _render_overview_csv(report, company),
        ),
        (
            "bank-avvik.csv",
            "text/csv; charset=utf-8",
            _render_bank_csv(report, company),
        ),
        (
            "kunder-apne.csv",
            "text/csv; charset=utf-8",
            _render_open_subledger_csv(report, company, is_customer=True),
        ),
        (
            "leverandorer-apne.csv",
            "text/csv; charset=utf-8",
            _render_open_subledger_csv(report, company, is_customer=False),
        ),
        (
            "skatt-og-mva.csv",
            "text/csv; charset=utf-8",
            _render_tax_and_vat_csv(report, company),
        ),
    ]
    if report.bank_details.psd2_connected_count > 0:
        artifacts.append(
            (
                "psd2-bankstatus.csv",
                "text/csv; charset=utf-8",
                _render_psd2_bank_csv(report, company),
            )
        )

    manifest_files = [
        {
            "filename": name,
            "content_type": content_type,
            "byte_size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for name, content_type, data in artifacts
    ]
    manifest = {
        "format": "myntos-avstemmingspakke-v1",
        "company_id": company.id,
        "company_name": company.name,
        "orgnr": company.orgnr,
        "year": report.year,
        "as_of": report.as_of.isoformat(),
        "generated_at": now.isoformat(),
        "summary": {
            "avstemt_antall": report.summary.avstemt_antall,
            "avvik_antall": report.summary.avvik_antall,
            "mangler_grunnlag_antall": report.summary.mangler_grunnlag_antall,
            "ikke_relevant_antall": report.summary.ikke_relevant_antall,
        },
        "files": manifest_files,
    }
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, _, data in artifacts:
            info = zipfile.ZipInfo(filename=name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
        manifest_info = zipfile.ZipInfo(filename="manifest.json", date_time=stamp)
        manifest_info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(manifest_info, manifest_bytes)

    return ReconciliationZipPackage(
        filename=zip_filename(company, report),
        content=buf.getvalue(),
        file_count=len(artifacts) + 1,
    )
