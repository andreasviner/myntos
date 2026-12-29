"""Pure-Python PDF & Norwegian Excel CSV exports for group consolidation and Mellombalanse."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date

from myntos.core.formatting import format_decimal as _fmt_dec
from myntos.domain.faktura.pdf import _kroner, truncate
from myntos.domain.konsern.service import (
    ConsolidatedLine,
    ConsolidatedReport,
    MellombalanseReport,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.report import Line, LineKind
from myntos.domain.ledger.report_csv import _encode_csv, _fmt_amount, _fmt_date, _safe_text
from myntos.domain.ledger.report_pdf import _ReportWriter

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_pdf_text(value: str) -> str:
    return " ".join(_CONTROL_CHARS_RE.sub(" ", value).split())


def render_consolidated_pdf(
    company: Company,
    report: ConsolidatedReport,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render consolidated Resultatregnskap & Balanse (Konsernregnskap) as A4 landscape PDF."""
    safe_title = truncate(f"Konsernregnskap - {_clean_pdf_text(report.group_name)}", 14, 540)
    doc = _ReportWriter(
        company=company,
        title=safe_title,
        period_label=f"Regnskapsår {report.financial_year}",
        landscape=True,
        generated_on=generated_on,
    )

    # Section 1: Member companies overview
    doc.section("Selskaper i konsernet", space_before=4)
    mx_name = doc.left_x
    mx_org = doc.left_x + 190
    mx_role = doc.left_x + 265
    mx_own = doc.left_x + 335
    mx_rev = doc.left_x + 445
    mx_res = doc.left_x + 555
    mx_eq = doc.left_x + 665
    mx_ass = doc.right_x

    def _mem_head(w: _ReportWriter) -> None:
        w.page.text(mx_name, w.y, "Selskap", size=8, bold=True)
        w.page.text(mx_org, w.y, "Org.nr.", size=8, bold=True)
        w.page.text(mx_role, w.y, "Rolle", size=8, bold=True)
        w.page.right(mx_own, w.y, "Eierandel", size=8, bold=True)
        w.page.right(mx_rev, w.y, "Driftsinnt.", size=8, bold=True)
        w.page.right(mx_res, w.y, "Årsresultat", size=8, bold=True)
        w.page.right(mx_eq, w.y, "Egenkapital", size=8, bold=True)
        w.page.right(mx_ass, w.y, "Sum eiendeler", size=8, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.5)
        w.y -= 13

    _mem_head(doc)
    doc.set_table_header(_mem_head)
    for m in report.members:
        doc.ensure(13)
        doc.page.text(mx_name, doc.y, truncate(_clean_pdf_text(m.company_name), 8, 182), size=8)
        doc.page.text(mx_org, doc.y, _clean_pdf_text(m.orgnr) if m.orgnr else "-", size=8)
        doc.page.text(mx_role, doc.y, "Morselskap" if m.role == "mor" else "Datterselskap", size=8)
        doc.page.right(mx_own, doc.y, f"{_fmt_dec(m.ownership_percent)} %", size=8)
        doc.page.right(mx_rev, doc.y, _kroner(m.driftsinntekter), size=8)
        doc.page.right(mx_res, doc.y, _kroner(m.arsresultat), size=8)
        doc.page.right(mx_eq, doc.y, _kroner(m.sum_egenkapital), size=8)
        doc.page.right(mx_ass, doc.y, _kroner(m.sum_eiendeler), size=8)
        doc.y -= 12

    # Consolidated statements helper
    cx_label = doc.left_x
    cx_comp = doc.left_x + 485
    cx_elim = doc.left_x + 625
    cx_cons = doc.right_x

    def _draw_statement(heading: str, lines: Sequence[ConsolidatedLine]) -> None:
        doc.section(heading, space_before=10)

        def _head(w: _ReportWriter) -> None:
            w.page.text(cx_label, w.y, "Post / regnskapslinje (NOK)", size=8, bold=True)
            w.page.right(cx_comp, w.y, "Sum selskaper", size=8, bold=True)
            w.page.right(cx_elim, w.y, "Elimineringer", size=8, bold=True)
            w.page.right(cx_cons, w.y, "Konsern", size=8, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.5)
            w.y -= 13

        _head(doc)
        doc.set_table_header(_head)
        for ln in lines:
            is_sum = ln.kind is LineKind.SUM
            doc.ensure(15)
            if is_sum:
                doc.page.line(doc.left_x, doc.y + 9, doc.right_x, width=0.35, grey=0.75)
            doc.page.text(
                cx_label,
                doc.y,
                truncate(ln.label, 8.5, cx_comp - cx_label - 85),
                size=8.5,
                bold=is_sum,
            )
            doc.page.right(cx_comp, doc.y, _kroner(ln.sum_companies), size=8.5, bold=is_sum)
            doc.page.right(cx_elim, doc.y, _kroner(ln.eliminations), size=8.5, bold=is_sum)
            doc.page.right(cx_cons, doc.y, _kroner(ln.consolidated), size=8.5, bold=is_sum)
            doc.y -= 13.5 if is_sum else 12
        doc.set_table_header(None)

    _draw_statement(f"Konsernets resultatregnskap ({report.financial_year})", report.result_lines)
    _draw_statement(f"Konsernets balanse per 31.12.{report.financial_year}", report.balance_lines)

    doc.section("Fordeling majoritet / minoritetsinteresser", space_before=10)
    doc.note(
        f"Konsernresultat: {_kroner(report.consolidated_result)} kr   |   "
        f"Majoritetens andel: {_kroner(report.majority_share_result)} kr   |   "
        f"Minoritetsinteresser: {_kroner(report.minority_share_result)} kr",
        size=8.5,
    )
    doc.note(
        f"Konsernets egenkapital: {_kroner(report.consolidated_equity)} kr   |   "
        f"Majoritetens andel: {_kroner(report.majority_share_equity)} kr   |   "
        f"Minoritetsinteresser: {_kroner(report.minority_share_equity)} kr",
        size=8.5,
    )
    elim_status = (
        "Balansert"
        if report.eliminations_balanced
        else "UBALANSERT - kontroller elimineringslinjene"
    )
    doc.note(
        f"Elimineringer ({len(report.eliminations)} linjer): "
        f"Debet {_kroner(report.elimination_debit_total)} kr / "
        f"Kredit {_kroner(report.elimination_credit_total)} kr ({elim_status}).",
        size=8,
    )
    return doc.finalize()


def render_consolidated_csv(company: Company, report: ConsolidatedReport) -> bytes:
    """Export consolidated Resultatregnskap & Balanse as Norwegian Excel CSV."""
    parent_row = (
        ["Morselskap", _safe_text(company.name), "Org.nr.", _safe_text(company.orgnr)]
        if company.orgnr
        else ["Morselskap", _safe_text(company.name)]
    )
    rows: list[list[str]] = [
        [_safe_text(f"Konsernregnskap - {report.group_name}")],
        parent_row,
        ["Regnskapsår", str(report.financial_year)],
        [],
        ["Selskaper i konsernet"],
        [
            "Selskap",
            "Org.nr.",
            "Rolle",
            "Eierandel (%)",
            "Driftsinntekter",
            "Driftsresultat",
            "Årsresultat",
            "Sum eiendeler",
            "Sum egenkapital",
            "Sum gjeld",
        ],
    ]
    for m in report.members:
        rows.append(
            [
                _safe_text(m.company_name),
                _safe_text(m.orgnr),
                "Morselskap" if m.role == "mor" else "Datterselskap",
                _fmt_amount(m.ownership_percent),
                _fmt_amount(m.driftsinntekter),
                _fmt_amount(m.driftsresultat),
                _fmt_amount(m.arsresultat),
                _fmt_amount(m.sum_eiendeler),
                _fmt_amount(m.sum_egenkapital),
                _fmt_amount(m.sum_gjeld),
            ]
        )

    def _append_section(title: str, lines: Sequence[ConsolidatedLine]) -> None:
        rows.append([])
        rows.append([title])
        rows.append(["Type", "Post / regnskapslinje", "Sum selskaper", "Elimineringer", "Konsern"])
        for ln in lines:
            rows.append(
                [
                    "Sum" if ln.kind is LineKind.SUM else "Gruppe",
                    _safe_text(ln.label),
                    _fmt_amount(ln.sum_companies),
                    _fmt_amount(ln.eliminations),
                    _fmt_amount(ln.consolidated),
                ]
            )

    _append_section(f"Konsernets resultatregnskap ({report.financial_year})", report.result_lines)
    _append_section(f"Konsernets balanse per 31.12.{report.financial_year}", report.balance_lines)

    rows.append([])
    rows.append(["Majoritet og minoritetsinteresser"])
    rows.append(["Post", "Majoritet", "Minoritet", "Konsern totalt"])
    rows.append(
        [
            "Årsresultat",
            _fmt_amount(report.majority_share_result),
            _fmt_amount(report.minority_share_result),
            _fmt_amount(report.consolidated_result),
        ]
    )
    rows.append(
        [
            "Egenkapital",
            _fmt_amount(report.majority_share_equity),
            _fmt_amount(report.minority_share_equity),
            _fmt_amount(report.consolidated_equity),
        ]
    )
    return _encode_csv(rows)


def render_mellombalanse_pdf(
    company: Company,
    report: MellombalanseReport,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render formal Mellombalanse A4 PDF (aksjeloven § 8-2a) with dividend headroom & sign-off."""
    doc = _ReportWriter(
        company=company,
        title="Mellombalanse (aksjeloven § 8-2a)",
        period_label=f"Per {_fmt_date(report.as_of_date)}",
        landscape=False,
        generated_on=generated_on,
    )

    doc.note(
        "Utarbeidet etter reglene for årsregnskap som grunnlag for beslutning om "
        "tilleggsutbytte m.m. (aksjeloven § 8-2a). Merk at mellombalansen må være revidert "
        "(dersom selskapet har revisjonsplikt) og registrert i Regnskapsregisteret før utdeling.",
        size=8,
    )

    def _draw_statement(heading: str, lines: Sequence[Line]) -> None:
        doc.section(heading, space_before=6)

        def _head(w: _ReportWriter) -> None:
            w.page.text(w.left_x, w.y, "Post / konto", size=8, bold=True)
            w.page.right(w.right_x, w.y, "Beløp NOK", size=8, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.55)
            w.y -= 14

        _head(doc)
        doc.set_table_header(_head)
        label_limit = doc.right_x - doc.left_x - 105
        for ln in lines:
            is_sum = ln.kind is LineKind.SUM
            doc.ensure(15)
            if is_sum:
                doc.page.line(doc.left_x, doc.y + 9, doc.right_x, width=0.35, grey=0.78)
            doc.page.text(
                doc.left_x,
                doc.y,
                truncate(ln.label, 8.5, label_limit),
                size=8.5,
                bold=is_sum,
            )
            doc.page.right(doc.right_x, doc.y, _kroner(ln.amount), size=8.5, bold=is_sum)
            doc.y -= 13.5 if is_sum else 12
            for acc in ln.accounts:
                doc.ensure(11.5)
                acc_label = truncate(
                    _clean_pdf_text(f"{acc.account_number} {acc.description}"),
                    7.5,
                    label_limit - 12,
                )
                doc.page.text(doc.left_x + 12, doc.y, acc_label, size=7.5)
                doc.page.right(doc.right_x, doc.y, _kroner(acc.amount), size=7.5)
                doc.y -= 10.5
        doc.set_table_header(None)

    _draw_statement(
        f"Resultatregnskap hittil i år ({_fmt_date(report.start_date)} - "
        f"{_fmt_date(report.as_of_date)})",
        report.period.result_lines,
    )
    _draw_statement(
        f"Balanse per {_fmt_date(report.as_of_date)}",
        report.period.balance_lines,
    )

    doc.section("Beregnet utbyttegrunnlag (veiledende, aksjeloven § 8-1)", space_before=10)
    doc.note(f"Sum egenkapital per balansedagen: {_kroner(report.sum_egenkapital)} kr", size=8.5)
    doc.note(
        f"Bundet egenkapital (aksjekapital, overkurs m.m.): "
        f"{_kroner(report.bundet_egenkapital)} kr",
        size=8.5,
    )
    doc.note(
        f"Estimert fri egenkapital (før forsvarlighetsvurdering § 3-4): "
        f"{_kroner(report.fri_egenkapital_estimat)} kr",
        size=8.5,
    )

    doc.section("Styrets godkjennelse og signatur", space_before=12)
    doc.ensure(58)
    doc.y -= 20
    mid = doc.left_x + (doc.right_x - doc.left_x) / 2
    doc.page.line(doc.left_x, doc.y, mid - 24, width=0.5, grey=0.45)
    doc.page.line(mid + 12, doc.y, doc.right_x, width=0.5, grey=0.45)
    doc.y -= 12
    doc.page.text(doc.left_x, doc.y, "Styreleder (dato og signatur)", size=8)
    doc.page.text(mid + 12, doc.y, "Daglig leder / styremedlem (dato og signatur)", size=8)
    doc.y -= 16
    return doc.finalize()
