"""Pure-Python annual Sammenstillingsoppgave PDF (skatteforvaltningsloven § 7-12).

Employers must provide each employee with an annual summary of reported wages,
withheld tax, holiday-pay basis, and employments by **1 February** of the
following year (skatteforvaltningsloven § 7-12 / skatteforvaltningsforskriften § 7-12-1).

**GDPR hard rule:** NEVER print fødselsnummer (or D-nummer) on the PDF and
NEVER password-protect the PDF with fødselsnummer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.core.formatting import format_decimal as _fmt_dec
from myntos.core.formatting import format_kroner as _fmt_kr
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.core.i18n import Language
from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page, truncate
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.payslip_pdf import _fmt_date

RIGHT_X = PAGE_WIDTH - MARGIN


@dataclass(frozen=True)
class SammenstillingMonthRow:
    period: str
    gross_salary: Decimal
    holiday_pay_payout: Decimal
    forskuddstrekk: Decimal
    feriepenger_basis: Decimal


@dataclass(frozen=True)
class SammenstillingEmploymentRow:
    arbeidsforhold_id: str
    start_date: date
    end_date: date | None
    fte_percent: Decimal
    occupation_code: str | None


@dataclass(frozen=True)
class SammenstillingData:
    """Annual payroll summary for one employee. Deliberately carries no fnr."""

    year: int
    generated_on: date
    company_name: str
    company_orgnr: str | None
    company_address: str | None
    employee_name: str
    employee_number: str | None
    total_gross: Decimal
    total_holiday_pay_payout: Decimal
    total_vacation_deduction: Decimal
    total_forskuddstrekk: Decimal
    total_feriepenger_basis: Decimal
    total_feriepenger_accrued: Decimal
    total_otp: Decimal
    employments: tuple[SammenstillingEmploymentRow, ...]
    months: tuple[SammenstillingMonthRow, ...]
    total_taxable_benefits: Decimal = ZERO
    total_travel_taxable: Decimal = ZERO


def _fmt_amt(value: Decimal, *, language: Language = "nb") -> str:
    if language == "en":
        return _fmt_kr(value, thousands_sep=",", decimal_sep=".")
    return _fmt_kr(value)


def render_sammenstilling_pdf(data: SammenstillingData, *, language: Language = "nb") -> bytes:
    """Render one A4 Sammenstillingsoppgave PDF for ``data``."""
    en = language == "en"
    page = _Page()
    pages: list[_Page] = [page]
    y = PAGE_HEIGHT - MARGIN
    min_y = MARGIN + 55

    def fmt_amt(val: Decimal) -> str:
        return _fmt_amt(val, language=language)

    def fmt_money(val: Decimal) -> str:
        return f"NOK {fmt_amt(val)}" if en else f"{fmt_amt(val)} kr"

    def ensure_space(needed: float) -> None:
        nonlocal page, y
        if y - needed >= min_y:
            return
        page = _Page()
        pages.append(page)
        y = PAGE_HEIGHT - MARGIN
        page.text(
            MARGIN,
            y,
            truncate(
                (
                    f"ANNUAL TAX SUMMARY {data.year} - {data.employee_name}"
                    if en
                    else f"SAMMENSTILLINGSOPPGAVE {data.year} - {data.employee_name}"
                ),
                10.5,
                RIGHT_X - MARGIN,
            ),
            size=10.5,
            bold=True,
        )
        y -= 10
        page.line(MARGIN, y, RIGHT_X, width=0.6, grey=0.55)
        y -= 16

    # Header
    page.text(
        MARGIN,
        y,
        "ANNUAL INCOME & TAX SUMMARY" if en else "SAMMENSTILLINGSOPPGAVE",
        size=16,
        bold=True,
    )
    page.right(
        RIGHT_X,
        y + 2,
        f"Income year {data.year}" if en else f"Inntektsår {data.year}",
        size=11,
        bold=True,
    )
    y -= 16
    page.text(
        MARGIN,
        y,
        (
            "Annual summary of reported income and withholding (Tax Administration Act § 7-12)"
            if en
            else (
                "Årlig sammenstilling av innrapporterte opplysninger "
                "(skatteforvaltningsloven § 7-12)"
            )
        ),
        size=8.5,
    )
    issued_lbl = "Issued" if en else "Utstedt"
    page.right(
        RIGHT_X, y, f"{issued_lbl}: {_fmt_date(data.generated_on, language=language)}", size=8.5
    )
    y -= 10
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 18

    # Employer and Employee (NO fnr!)
    page.text(MARGIN, y, "EMPLOYER" if en else "ARBEIDSGIVER", size=8, bold=True)
    page.text(MARGIN + 260, y, "EMPLOYEE" if en else "INNTEKTSMOTTAKER", size=8, bold=True)
    y -= 13
    page.text(MARGIN, y, truncate(data.company_name, 10, 240), size=10, bold=True)
    page.text(MARGIN + 260, y, truncate(data.employee_name, 10, 240), size=10, bold=True)
    y -= 13
    if data.company_orgnr:
        org_lbl = "Org. No." if en else "Org.nr."
        page.text(MARGIN, y, f"{org_lbl} {_fmt_orgnr(data.company_orgnr)}", size=8.5)
    if data.employee_number:
        emp_lbl = "Employee No." if en else "Ansattnr."
        page.text(MARGIN + 260, y, f"{emp_lbl}: {data.employee_number}", size=8.5)
    if data.company_orgnr or data.employee_number:
        y -= 12
    if data.company_address:
        page.text(MARGIN, y, truncate(data.company_address, 8.5, 240), size=8.5)
        y -= 12

    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 18

    # Annual summary totals
    page.text(
        MARGIN,
        y,
        f"SUMMARY FOR {data.year}" if en else f"OPPSUMMERING FOR {data.year}",
        size=9.5,
        bold=True,
    )
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 16

    summary_rows: list[tuple[str, Decimal]] = [
        (
            "Total taxable gross salary" if en else "Samlet skattepliktig bruttolønn",
            data.total_gross,
        ),
    ]
    if data.total_taxable_benefits != ZERO:
        summary_rows.append(
            (
                "Taxable non-cash benefits (naturalytelser)"
                if en
                else "Skattepliktige naturalytelser",
                data.total_taxable_benefits,
            )
        )
    if data.total_travel_taxable != ZERO:
        summary_rows.append(
            (
                "Taxable travel and subsistence allowances"
                if en
                else "Trekkpliktig reise- og diettgodtgjørelse",
                data.total_travel_taxable,
            )
        )
    summary_rows.extend(
        [
            (
                "Holiday pay paid out" if en else "Utbetalte feriepenger",
                data.total_holiday_pay_payout,
            ),
            (
                "Of which vacation salary deduction" if en else "Herav trekk i lønn for ferie",
                -data.total_vacation_deduction,
            ),
            ("Total withholding tax" if en else "Samlet forskuddstrekk", data.total_forskuddstrekk),
            (
                "Holiday pay basis for the income year"
                if en
                else "Feriepengegrunnlag for inntektsåret",
                data.total_feriepenger_basis,
            ),
            (
                "Accrued holiday pay for payout next year"
                if en
                else "Opptjente feriepenger til utbetaling neste år",
                data.total_feriepenger_accrued,
            ),
        ]
    )
    if data.total_otp > ZERO:
        summary_rows.append(
            (
                "Employer pension contribution (OTP, informational)"
                if en
                else "Arbeidsgivers pensjonsinnskudd (OTP, informativt)",
                data.total_otp,
            )
        )

    for label, amount in summary_rows:
        ensure_space(16)
        page.text(MARGIN, y, label, size=9.5)
        page.right(RIGHT_X, y, fmt_money(amount), size=9.5, bold=True)
        y -= 15

    # Employments
    ensure_space(45)
    y -= 10
    page.text(MARGIN, y, "EMPLOYMENTS" if en else "ARBEIDSFORHOLD", size=9, bold=True)
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 15
    if not data.employments:
        page.text(
            MARGIN,
            y,
            "No registered employments." if en else "Ingen registrerte arbeidsforhold.",
            size=8.5,
        )
        y -= 14
    else:
        for af in data.employments:
            ensure_space(15)
            end_str = (
                _fmt_date(af.end_date, language=language)
                if af.end_date
                else ("Ongoing" if en else "Løpende")
            )
            start_str = _fmt_date(af.start_date, language=language)
            if en:
                fte_str = _fmt_dec(af.fte_percent, decimal_sep=".", max_decimals=1)
                occ_part = f"  |  Occupation: {af.occupation_code}" if af.occupation_code else ""
                desc = (
                    f"ID {af.arbeidsforhold_id}  |  Start: {start_str}"
                    f"  |  End: {end_str}  |  FTE: {fte_str}%{occ_part}"
                )
            else:
                fte_str = _fmt_dec(af.fte_percent, max_decimals=1)
                occ_part = f"  |  Yrke: {af.occupation_code}" if af.occupation_code else ""
                desc = (
                    f"ID {af.arbeidsforhold_id}  |  Start: {start_str}"
                    f"  |  Slutt: {end_str}  |  Stilling: {fte_str} %{occ_part}"
                )
            page.text(MARGIN, y, truncate(desc, 8.5, RIGHT_X - MARGIN), size=8.5)
            y -= 14

    # Monthly breakdown
    ensure_space(60)
    y -= 10
    page.text(MARGIN, y, "MONTHLY BREAKDOWN" if en else "MÅNEDLIG OVERSIKT", size=9, bold=True)
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 15

    c_per = MARGIN
    c_gross = MARGIN + 190
    c_hol = MARGIN + 295
    c_tax = MARGIN + 395
    c_fp = RIGHT_X

    def draw_monthly_header() -> None:
        nonlocal y
        page.text(c_per, y, "Period" if en else "Periode", size=8, bold=True)
        page.right(c_gross, y, "Gross salary" if en else "Bruttolønn", size=8, bold=True)
        page.right(c_hol, y, "Holiday pay" if en else "Feriepenger utb.", size=8, bold=True)
        page.right(c_tax, y, "Withholding" if en else "Forskuddstrekk", size=8, bold=True)
        page.right(c_fp, y, "Holiday basis" if en else "Feriep.grunnlag", size=8, bold=True)
        y -= 5
        page.line(MARGIN, y, RIGHT_X, width=0.4, grey=0.8)
        y -= 13

    draw_monthly_header()

    for row in data.months:
        if y - 14 < min_y:
            ensure_space(40)
            draw_monthly_header()
        page.text(c_per, y, row.period, size=8.5)
        page.right(c_gross, y, fmt_amt(row.gross_salary), size=8.5)
        page.right(c_hol, y, fmt_amt(row.holiday_pay_payout), size=8.5)
        page.right(c_tax, y, fmt_amt(row.forskuddstrekk), size=8.5)
        page.right(c_fp, y, fmt_amt(row.feriepenger_basis), size=8.5)
        y -= 13

    # Footer on every page
    footer_y = MARGIN + 18
    footer_text = (
        "Annual tax summary pursuant to Norwegian Tax Administration Act § 7-12 "
        "(deadline 1 February). Generated by Myntos."
        if en
        else (
            "Sammenstillingsoppgave etter skatteforvaltningsloven § 7-12 (frist 1. februar). "
            "Produsert av Myntos."
        )
    )
    total_pages = len(pages)
    for page_idx, p in enumerate(pages, start=1):
        p.line(MARGIN, footer_y + 12, RIGHT_X, width=0.4, grey=0.8)
        p.text(MARGIN, footer_y, footer_text, size=7.5)
        p.right(
            RIGHT_X,
            footer_y,
            f"Page {page_idx} of {total_pages}" if en else f"Side {page_idx} av {total_pages}",
            size=7.5,
        )

    return _build_pdf(pages)
