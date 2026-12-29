"""Pure-Python VSME Sustainability Summary A4 PDF & Norwegian Excel CSV exports."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from myntos.core.formatting import format_decimal as _fmt_dec
from myntos.domain.faktura.pdf import _kroner, truncate
from myntos.domain.klima.service import ClimateReport
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.report_csv import _encode_csv, _fmt_amount, _safe_text
from myntos.domain.ledger.report_pdf import _ReportWriter

_SCOPE_LABELS: dict[str, str] = {
    "scope_1": "Scope 1 (direkte utslipp)",
    "scope_2": "Scope 2 (innkjøpt energi)",
    "scope_3": "Scope 3 (verdikjede)",
}


_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_pdf_text(value: str) -> str:
    return " ".join(_CONTROL_CHARS_RE.sub(" ", value).split())


def _fmt_kg(value: Decimal) -> str:
    return f"{_kroner(value)} kg"


def render_vsme_pdf(
    company: Company,
    report: ClimateReport,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render EFRAG VSME Basic Module Sustainability Summary (B1 & B3) as A4 portrait PDF."""
    doc = _ReportWriter(
        company=company,
        title="Klimaregnskap og ESG (VSME)",
        period_label=f"Regnskapsår {report.financial_year}",
        landscape=False,
        generated_on=generated_on,
    )

    doc.section("VSME B1 - Grunnlag for rapportering", space_before=4)
    doc.note(
        "Utarbeidet etter GHG Protocol Corporate Standard og EFRAG VSME Basic Module "
        "(B1 og B3) for små og mellomstore foretak.",
        size=8.5,
    )
    doc.note(
        "Metode: Kombinasjon av regnskapsbaserte utslippsfaktorer per NS 4102-konto "
        "(lokasjonsbasert norsk strømmiks, Miljødirektoratet/NVE/EXIOBASE) og "
        "aktivitetsbaserte målinger (kWh, liter drivstoff, km), der målte aktivitetsdata "
        "erstatter regnskapsbaserte estimater i tilsvarende kategori.",
        size=8,
    )

    doc.section("VSME B3 - Klimagassutslipp (CO2e)", space_before=8)
    sx_label = doc.left_x
    sx_kg = doc.left_x + 340
    sx_tonnes = doc.right_x

    def _draw_kpi_row(label: str, kg: Decimal, *, bold: bool = False) -> None:
        doc.ensure(14)
        tonnes = (kg / Decimal("1000")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        doc.page.text(sx_label, doc.y, label, size=8.5, bold=bold)
        doc.page.right(sx_kg, doc.y, f"{_kroner(kg)} kg CO2e", size=8.5, bold=bold)
        doc.page.right(
            sx_tonnes,
            doc.y,
            f"{str(tonnes).replace('.', ',')} tonn",
            size=8.5,
            bold=bold,
        )
        doc.y -= 13

    doc.page.text(sx_label, doc.y, "Kategori", size=8, bold=True)
    doc.page.right(sx_kg, doc.y, "Utslipp (kg)", size=8, bold=True)
    doc.page.right(sx_tonnes, doc.y, "Utslipp (tonn)", size=8, bold=True)
    doc.page.line(doc.left_x, doc.y - 4, doc.right_x, width=0.5, grey=0.5)
    doc.y -= 14

    _draw_kpi_row("Scope 1 - Direkte utslipp (drivstoff, egne kjøretøy)", report.scope_1_kg)
    _draw_kpi_row("Scope 2 - Indirekte utslipp fra innkjøpt energi (strøm)", report.scope_2_kg)
    _draw_kpi_row("Scope 3 - Øvrige indirekte utslipp i verdikjeden", report.scope_3_kg)
    doc.page.line(doc.left_x, doc.y + 8, doc.right_x, width=0.5, grey=0.45)
    _draw_kpi_row("Totalt klimagassutslipp (Scope 1 + 2 + 3)", report.total_co2e_kg, bold=True)

    yoy_str = (
        f"{_kroner(report.yoy_change_kg)} kg ({report.yoy_change_percent} %)"
        if report.yoy_change_percent is not None
        else f"{_kroner(report.yoy_change_kg)} kg (ingen fjorårstall)"
    )
    intensity_str = (
        f"{_kroner(report.intensity_kg_per_mnok)} kg CO2e per MNOK omsetning"
        if report.intensity_kg_per_mnok is not None
        else "Ikke beregnet (omsetning 0 kr)"
    )
    doc.y -= 4
    doc.note(
        f"Sammenligning med {report.prior_year}: {_fmt_kg(report.prior_year_total_kg)} -> "
        f"Endring: {yoy_str}",
        size=8,
    )
    doc.note(
        f"Driftsinntekter: {_kroner(report.revenue_nok)} kr   |   "
        f"Utslippsintensitet: {intensity_str}",
        size=8,
    )

    if report.categories:
        doc.section("Fordeling per utslippskategori", space_before=10)
        cx_cat = doc.left_x
        cx_sc = doc.left_x + 230
        cx_kg = doc.left_x + 415
        cx_pct = doc.right_x

        def _cat_head(w: _ReportWriter) -> None:
            w.page.text(cx_cat, w.y, "Kategori", size=8, bold=True)
            w.page.text(cx_sc, w.y, "Scope", size=8, bold=True)
            w.page.right(cx_kg, w.y, "kg CO2e", size=8, bold=True)
            w.page.right(cx_pct, w.y, "Andel", size=8, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.5)
            w.y -= 13

        _cat_head(doc)
        doc.set_table_header(_cat_head)
        for cat in report.categories:
            doc.ensure(13)
            doc.page.text(cx_cat, doc.y, truncate(_clean_pdf_text(cat.label), 8, 222), size=8)
            doc.page.text(cx_sc, doc.y, _SCOPE_LABELS.get(cat.scope, cat.scope), size=7.5)
            doc.page.right(cx_kg, doc.y, _kroner(cat.co2e_kg), size=8)
            doc.page.right(cx_pct, doc.y, f"{_fmt_dec(cat.share_percent)} %", size=8)
            doc.y -= 11.5
        doc.set_table_header(None)

    if report.overrides:
        doc.section("Aktivitetsbaserte registreringer (kWh, drivstoff, km)", space_before=10)
        ax_desc = doc.left_x
        ax_sc = doc.left_x + 220
        ax_qty = doc.left_x + 395
        ax_kg = doc.right_x

        def _ov_head(w: _ReportWriter) -> None:
            w.page.text(ax_desc, w.y, "Beskrivelse", size=8, bold=True)
            w.page.text(ax_sc, w.y, "Scope / kategori", size=8, bold=True)
            w.page.right(ax_qty, w.y, "Mengde", size=8, bold=True)
            w.page.right(ax_kg, w.y, "kg CO2e", size=8, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.5)
            w.y -= 13

        _ov_head(doc)
        doc.set_table_header(_ov_head)
        for ov in report.overrides:
            doc.ensure(13)
            doc.page.text(ax_desc, doc.y, truncate(_clean_pdf_text(ov.description), 8, 212), size=8)
            doc.page.text(
                ax_sc,
                doc.y,
                truncate(_clean_pdf_text(f"{ov.scope} / {ov.category}"), 7.5, 110),
                size=7.5,
            )
            doc.page.right(
                ax_qty, doc.y, f"{_fmt_dec(ov.activity_amount)} {ov.activity_unit}", size=8
            )
            doc.page.right(ax_kg, doc.y, _kroner(ov.co2e_kg), size=8)
            doc.y -= 11.5
        doc.set_table_header(None)

    if report.spend_lines:
        doc.section("Regnskapsbasert utslipp per NS 4102-konto", space_before=10)
        bx_acc = doc.left_x
        bx_sc = doc.left_x + 235
        bx_sp = doc.left_x + 355
        bx_fac = doc.left_x + 430
        bx_kg = doc.right_x

        def _sp_head(w: _ReportWriter) -> None:
            w.page.text(bx_acc, w.y, "Konto og navn", size=7.5, bold=True)
            w.page.text(bx_sc, w.y, "Scope", size=7.5, bold=True)
            w.page.right(bx_sp, w.y, "Kostnad NOK", size=7.5, bold=True)
            w.page.right(bx_fac, w.y, "kg/1000 kr", size=7.5, bold=True)
            w.page.right(bx_kg, w.y, "kg CO2e", size=7.5, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.5)
            w.y -= 13

        _sp_head(doc)
        doc.set_table_header(_sp_head)
        for ln in report.spend_lines:
            doc.ensure(12)
            doc.page.text(
                bx_acc,
                doc.y,
                truncate(
                    _clean_pdf_text(f"{ln.account_number} {ln.account_description}"), 7.5, 226
                ),
                size=7.5,
            )
            doc.page.text(bx_sc, doc.y, ln.scope.replace("_", " ").title(), size=7.5)
            doc.page.right(bx_sp, doc.y, _kroner(ln.spend_nok), size=7.5)
            doc.page.right(bx_fac, doc.y, _kroner(ln.factor_kg_per_1000_nok), size=7.5)
            doc.page.right(bx_kg, doc.y, _kroner(ln.co2e_kg), size=7.5)
            doc.y -= 11
        doc.set_table_header(None)

    return doc.finalize()


def render_klima_csv(company: Company, report: ClimateReport) -> bytes:
    """Export Scope 1/2/3 climate & ESG report as Norwegian Excel CSV."""
    company_row = (
        ["Selskap", _safe_text(company.name), "Org.nr.", _safe_text(company.orgnr)]
        if company.orgnr
        else ["Navn", _safe_text(company.name)]
    )
    rows: list[list[str]] = [
        ["Klimaregnskap og ESG (VSME)"],
        company_row,
        ["Regnskapsår", str(report.financial_year)],
        [],
        ["Sammendrag (kg CO2e)"],
        ["Post", "Beløp / mengde"],
        ["Scope 1 (kg CO2e)", _fmt_amount(report.scope_1_kg)],
        ["Scope 2 (kg CO2e)", _fmt_amount(report.scope_2_kg)],
        ["Scope 3 (kg CO2e)", _fmt_amount(report.scope_3_kg)],
        ["Totalt utslipp (kg CO2e)", _fmt_amount(report.total_co2e_kg)],
        [f"Fjoråret {report.prior_year} (kg CO2e)", _fmt_amount(report.prior_year_total_kg)],
        ["Endring mot fjoråret (kg CO2e)", _fmt_amount(report.yoy_change_kg)],
        ["Driftsinntekter (NOK)", _fmt_amount(report.revenue_nok)],
        ["Intensitet (kg CO2e per MNOK)", _fmt_amount(report.intensity_kg_per_mnok)],
        [],
        ["Regnskapsbasert utslipp per konto"],
        ["Konto", "Kontonavn", "Scope", "Kategori", "Kostnad NOK", "Faktor kg/1000 kr", "kg CO2e"],
    ]
    for ln in report.spend_lines:
        rows.append(
            [
                _safe_text(ln.account_number),
                _safe_text(ln.account_description),
                ln.scope,
                _safe_text(ln.category_label),
                _fmt_amount(ln.spend_nok),
                _fmt_amount(ln.factor_kg_per_1000_nok),
                _fmt_amount(ln.co2e_kg),
            ]
        )

    rows.append([])
    rows.append(["Aktivitetsbaserte registreringer"])
    rows.append(["Scope", "Kategori", "Beskrivelse", "Mengde", "Enhet", "kg CO2e"])
    for ov in report.overrides:
        rows.append(
            [
                ov.scope,
                _safe_text(ov.category),
                _safe_text(ov.description),
                str(ov.activity_amount).replace(".", ","),
                ov.activity_unit,
                _fmt_amount(ov.co2e_kg),
            ]
        )
    return _encode_csv(rows)
