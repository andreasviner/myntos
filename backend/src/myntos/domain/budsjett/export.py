"""Pure-Python PDF and Norwegian Excel CSV exports for Budgets vs. Actual.

CSV reuses :mod:`myntos.domain.ledger.report_csv`'s UTF-8 BOM, semicolon
delimiter, comma decimals, CRLF endings, and spreadsheet formula-injection
guard. PDF reuses :mod:`myntos.domain.ledger.report_pdf`'s paginated A4
landscape ``_ReportWriter`` with repeating headers and ``Side X av Y`` footers.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from myntos.domain.budsjett.models import DEFAULT_SCENARIO, BudgetKind
from myntos.domain.budsjett.service import BudgetComparison, VarianceFigure
from myntos.domain.faktura.pdf import _kroner, truncate
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.report_csv import (
    _company_header,
    _encode_csv,
    _fmt_amount,
    _safe_text,
)
from myntos.domain.ledger.report_pdf import _ReportWriter

_MONTH_NAMES_NB = (
    "Januar",
    "Februar",
    "Mars",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Desember",
)


def _fmt_pct_csv(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value, "f").replace(".", ",") + " %"


def _fmt_pct_pdf(value: Decimal | None) -> str:
    if value is None:
        return "-"
    prefix = "+" if value > 0 else ""
    return f"{prefix}{format(value, 'f').replace('.', ',')} %"


def _ytd_label(comparison: BudgetComparison) -> str:
    if comparison.ytd_month <= 0:
        return "Ingen måneder påbegynt"
    if comparison.ytd_month == 12:
        return f"Hele {comparison.year}"
    return f"Januar-{_MONTH_NAMES_NB[comparison.ytd_month - 1].lower()} {comparison.year}"


def _side_label(side: str) -> str:
    return {
        "inntekt": "Inntekt",
        "kostnad": "Kostnad",
        "eiendel": "Eiendel",
        "gjeld_ek": "Egenkapital/gjeld",
    }.get(side, side)


_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_pdf_text(value: str) -> str:
    return " ".join(_CONTROL_CHARS_RE.sub(" ", value).split())


def _scope_suffix(comparison: BudgetComparison) -> str:
    bits: list[str] = []
    if comparison.scenario != DEFAULT_SCENARIO:
        bits.append(f"Scenario: {comparison.scenario}")
    if comparison.budget_kind is not BudgetKind.RESULTAT:
        kind_lbl = "Balanse" if comparison.budget_kind is BudgetKind.BALANSE else "Likviditet"
        bits.append(f"Type: {kind_lbl}")
    if comparison.dimension_label:
        bits.append(f"Dimensjon: {comparison.dimension_label}")
    return ("  |  " + "  |  ".join(bits)) if bits else ""


def render_budget_csv(company: Company, comparison: BudgetComparison) -> bytes:
    """Export budget vs. actual variance and monthly breakdown as Norwegian Excel CSV."""
    period_label = _safe_text(
        f"Budsjettår {comparison.year} (hittil i år: {_ytd_label(comparison)})"
        f"{_scope_suffix(comparison)}"
    )
    rows = _company_header(company, f"Budsjett mot regnskap - {comparison.name}", period_label)
    if comparison.notes:
        rows.append(["Notat", _safe_text(comparison.notes)])
        rows.append([])

    rows.append(["Sammendrag"])
    rows.append(
        [
            "Linje",
            "Budsjett hittil",
            "Regnskap hittil",
            "Avvik hittil kr",
            "Avvik hittil %",
            "Årsbudsjett",
            "Årsregnskap",
            "Avvik år kr",
            "Avvik år %",
        ]
    )
    for label, ytd_fig, ar_fig in (
        ("Inntekter", comparison.ytd.inntekter, comparison.ar.inntekter),
        ("Kostnader", comparison.ytd.kostnader, comparison.ar.kostnader),
        ("Resultat før skatt", comparison.ytd.resultat, comparison.ar.resultat),
    ):
        rows.append(
            [
                label,
                _fmt_amount(ytd_fig.budsjett),
                _fmt_amount(ytd_fig.regnskap),
                _fmt_amount(ytd_fig.avvik_kr),
                _fmt_pct_csv(ytd_fig.avvik_prosent),
                _fmt_amount(ar_fig.budsjett),
                _fmt_amount(ar_fig.regnskap),
                _fmt_amount(ar_fig.avvik_kr),
                _fmt_pct_csv(ar_fig.avvik_prosent),
            ]
        )

    rows.append([])
    rows.append(["Per kontogruppe og konto"])
    rows.append(
        [
            "Type",
            "Konto",
            "Navn",
            "Side",
            "Budsjett hittil",
            "Regnskap hittil",
            "Avvik hittil kr",
            "Avvik hittil %",
            "Årsbudsjett",
            "Årsregnskap",
            "Avvik år kr",
            "Avvik år %",
        ]
    )
    for group in comparison.groups:
        side_label = _side_label(group.side)
        rows.append(
            [
                "Gruppe",
                "",
                _safe_text(group.label),
                side_label,
                _fmt_amount(group.ytd.budsjett),
                _fmt_amount(group.ytd.regnskap),
                _fmt_amount(group.ytd.avvik_kr),
                _fmt_pct_csv(group.ytd.avvik_prosent),
                _fmt_amount(group.ar.budsjett),
                _fmt_amount(group.ar.regnskap),
                _fmt_amount(group.ar.avvik_kr),
                _fmt_pct_csv(group.ar.avvik_prosent),
            ]
        )
        for acc in group.accounts:
            rows.append(
                [
                    "Konto",
                    _safe_text(acc.account_number),
                    _safe_text(acc.description),
                    side_label,
                    _fmt_amount(acc.ytd.budsjett),
                    _fmt_amount(acc.ytd.regnskap),
                    _fmt_amount(acc.ytd.avvik_kr),
                    _fmt_pct_csv(acc.ytd.avvik_prosent),
                    _fmt_amount(acc.ar.budsjett),
                    _fmt_amount(acc.ar.regnskap),
                    _fmt_amount(acc.ar.avvik_kr),
                    _fmt_pct_csv(acc.ar.avvik_prosent),
                ]
            )

    rows.append([])
    rows.append(["Per måned"])
    rows.append(
        [
            "Måned",
            "Inntekt budsjett",
            "Inntekt regnskap",
            "Inntekt avvik",
            "Kostnad budsjett",
            "Kostnad regnskap",
            "Kostnad avvik",
            "Resultat budsjett",
            "Resultat regnskap",
            "Resultat avvik",
        ]
    )
    for m in comparison.months:
        rows.append(
            [
                f"{_MONTH_NAMES_NB[m.month - 1]} {comparison.year}",
                _fmt_amount(m.inntekter.budsjett),
                _fmt_amount(m.inntekter.regnskap),
                _fmt_amount(m.inntekter.avvik_kr),
                _fmt_amount(m.kostnader.budsjett),
                _fmt_amount(m.kostnader.regnskap),
                _fmt_amount(m.kostnader.avvik_kr),
                _fmt_amount(m.resultat.budsjett),
                _fmt_amount(m.resultat.regnskap),
                _fmt_amount(m.resultat.avvik_kr),
            ]
        )

    return _encode_csv(rows)


def render_budget_pdf(
    company: Company,
    comparison: BudgetComparison,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render Budget vs. Actual report as A4 landscape PDF."""
    safe_title = truncate(f"Budsjett mot regnskap - {_clean_pdf_text(comparison.name)}", 14, 540)
    period_label = truncate(
        _clean_pdf_text(
            f"Budsjettår {comparison.year}  |  Hittil i år: {_ytd_label(comparison)}"
            f"{_scope_suffix(comparison)}"
        ),
        9,
        420,
    )
    doc = _ReportWriter(
        company=company,
        title=safe_title,
        period_label=period_label,
        landscape=True,
        generated_on=generated_on,
    )

    if comparison.notes:
        note_text = truncate(_clean_pdf_text(comparison.notes), 8, doc.right_x - doc.left_x - 36)
        doc.note(f"Notat: {note_text}", size=8)

    # Columns for variance tables
    x_name = doc.left_x
    x_ytd_b = doc.left_x + 286
    x_ytd_r = doc.left_x + 372
    x_ytd_a = doc.left_x + 458
    x_ar_b = doc.left_x + 548
    x_ar_r = doc.left_x + 634
    x_ar_a = doc.left_x + 716
    x_pct = doc.right_x

    def _draw_row(
        label: str,
        ytd_fig: VarianceFigure,
        ar_fig: VarianceFigure,
        *,
        indent: float = 0.0,
        bold: bool = False,
        size: float = 8.0,
    ) -> None:
        doc.ensure(13)
        max_w = x_ytd_b - (x_name + indent) - 62
        doc.page.text(
            x_name + indent, doc.y, truncate(label, size, max(80.0, max_w)), size=size, bold=bold
        )
        doc.page.right(x_ytd_b, doc.y, _kroner(ytd_fig.budsjett), size=size, bold=bold)
        doc.page.right(x_ytd_r, doc.y, _kroner(ytd_fig.regnskap), size=size, bold=bold)
        doc.page.right(x_ytd_a, doc.y, _kroner(ytd_fig.avvik_kr), size=size, bold=bold)
        doc.page.right(x_ar_b, doc.y, _kroner(ar_fig.budsjett), size=size, bold=bold)
        doc.page.right(x_ar_r, doc.y, _kroner(ar_fig.regnskap), size=size, bold=bold)
        doc.page.right(x_ar_a, doc.y, _kroner(ar_fig.avvik_kr), size=size, bold=bold)
        doc.page.right(x_pct, doc.y, _fmt_pct_pdf(ar_fig.avvik_prosent), size=size, bold=bold)
        doc.y -= 13 if bold else 11.5

    def _variance_head(w: _ReportWriter) -> None:
        w.page.text(x_name, w.y, "Gruppe / konto", size=7.5, bold=True)
        w.page.right(x_ytd_b, w.y, "Budsjett hittil", size=7.5, bold=True)
        w.page.right(x_ytd_r, w.y, "Regnskap hittil", size=7.5, bold=True)
        w.page.right(x_ytd_a, w.y, "Avvik hittil", size=7.5, bold=True)
        w.page.right(x_ar_b, w.y, "Årsbudsjett", size=7.5, bold=True)
        w.page.right(x_ar_r, w.y, "Årsregnskap", size=7.5, bold=True)
        w.page.right(x_ar_a, w.y, "Avvik år", size=7.5, bold=True)
        w.page.right(x_pct, w.y, "Avvik %", size=7.5, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.6, grey=0.45)
        w.y -= 13

    doc.section("Sammendrag", space_before=4)
    _variance_head(doc)
    doc.set_table_header(_variance_head)
    _draw_row(
        "Sum inntekter", comparison.ytd.inntekter, comparison.ar.inntekter, bold=True, size=8.5
    )
    _draw_row(
        "Sum kostnader", comparison.ytd.kostnader, comparison.ar.kostnader, bold=True, size=8.5
    )
    doc.page.line(doc.left_x, doc.y + 8, doc.right_x, width=0.5, grey=0.55)
    _draw_row(
        "Resultat før skatt",
        comparison.ytd.resultat,
        comparison.ar.resultat,
        bold=True,
        size=9.0,
    )

    doc.section("Per kontogruppe og konto", space_before=8)
    _variance_head(doc)
    doc.set_table_header(_variance_head)
    if not comparison.groups:
        doc.note("Ingen budsjettlinjer eller bokførte resultatposter i dette året.")
    else:
        for group in comparison.groups:
            _draw_row(group.label, group.ytd, group.ar, bold=True, size=8.0)
            for acc in group.accounts:
                _draw_row(
                    _clean_pdf_text(f"{acc.account_number} {acc.description}"),
                    acc.ytd,
                    acc.ar,
                    indent=12.0,
                    bold=False,
                    size=7.5,
                )

    doc.section("Månedsoversikt", space_before=10)
    mx_m = doc.left_x
    mx_ib = doc.left_x + 150
    mx_ir = doc.left_x + 232
    mx_ia = doc.left_x + 314
    mx_kb = doc.left_x + 404
    mx_kr = doc.left_x + 486
    mx_ka = doc.left_x + 568
    mx_rb = doc.left_x + 654
    mx_rr = doc.right_x

    def _month_head(w: _ReportWriter) -> None:
        w.page.text(mx_m, w.y, "Måned", size=7.5, bold=True)
        w.page.right(mx_ib, w.y, "Innt. bud.", size=7.5, bold=True)
        w.page.right(mx_ir, w.y, "Innt. regn.", size=7.5, bold=True)
        w.page.right(mx_ia, w.y, "Innt. avvik", size=7.5, bold=True)
        w.page.right(mx_kb, w.y, "Kost. bud.", size=7.5, bold=True)
        w.page.right(mx_kr, w.y, "Kost. regn.", size=7.5, bold=True)
        w.page.right(mx_ka, w.y, "Kost. avvik", size=7.5, bold=True)
        w.page.right(mx_rb, w.y, "Res. bud.", size=7.5, bold=True)
        w.page.right(mx_rr, w.y, "Res. regn.", size=7.5, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.6, grey=0.45)
        w.y -= 13

    _month_head(doc)
    doc.set_table_header(_month_head)
    for m in comparison.months:
        doc.ensure(12)
        doc.page.text(mx_m, doc.y, _MONTH_NAMES_NB[m.month - 1], size=7.5)
        doc.page.right(mx_ib, doc.y, _kroner(m.inntekter.budsjett), size=7.5)
        doc.page.right(mx_ir, doc.y, _kroner(m.inntekter.regnskap), size=7.5)
        doc.page.right(mx_ia, doc.y, _kroner(m.inntekter.avvik_kr), size=7.5)
        doc.page.right(mx_kb, doc.y, _kroner(m.kostnader.budsjett), size=7.5)
        doc.page.right(mx_kr, doc.y, _kroner(m.kostnader.regnskap), size=7.5)
        doc.page.right(mx_ka, doc.y, _kroner(m.kostnader.avvik_kr), size=7.5)
        doc.page.right(mx_rb, doc.y, _kroner(m.resultat.budsjett), size=7.5)
        doc.page.right(mx_rr, doc.y, _kroner(m.resultat.regnskap), size=7.5)
        doc.y -= 11.5

    doc.set_table_header(None)
    doc.y -= 4
    if comparison.budget_kind is BudgetKind.BALANSE:
        footnote = (
            "Regnskapstall viser akkumulert bokført saldo per månedsslutt (inkl. IB) "
            "på balansekontoer 1000-2999. Avvik = Regnskap minus Budsjett."
        )
    elif comparison.budget_kind is BudgetKind.LIKVIDITET:
        footnote = (
            "Regnskapstall viser månedlige bevegelser på konto 1000-8299 "
            "(ekskl. IB, AVS og konto 83-89). Avvik = Regnskap minus Budsjett."
        )
    else:
        footnote = (
            "Regnskapstall er hentet fra bokførte bilag (ekskl. mva, IB, AVS og konto 83-89). "
            "Avvik = Regnskap minus Budsjett."
        )
    doc.note(footnote, size=7.5)
    return doc.finalize()
