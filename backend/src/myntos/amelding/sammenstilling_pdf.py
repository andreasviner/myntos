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

from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page, truncate
from myntos.domain.ledger.posting import ZERO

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
    occupation_code: str


@dataclass(frozen=True)
class SammenstillingData:
    """Annual payroll summary for one employee. Deliberately carries no fnr."""

    year: int
    generated_on: date
    company_name: str
    company_orgnr: str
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


def _fmt_kr(value: Decimal) -> str:
    sign = "-" if value < ZERO else ""
    abs_val = abs(value).quantize(Decimal("0.01"))
    whole, frac = f"{abs_val:.2f}".split(".")
    groups: list[str] = []
    while whole:
        groups.append(whole[-3:])
        whole = whole[:-3]
    return f"{sign}{' '.join(reversed(groups))},{frac}"


def _fmt_orgnr(orgnr: str) -> str:
    digits = "".join(ch for ch in orgnr if ch.isdigit())
    if len(digits) == 9:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return orgnr


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def render_sammenstilling_pdf(data: SammenstillingData) -> bytes:
    """Render one A4 Sammenstillingsoppgave PDF for ``data``."""
    page = _Page()
    y = PAGE_HEIGHT - MARGIN

    # Header
    page.text(MARGIN, y, "SAMMENSTILLINGSOPPGAVE", size=16, bold=True)
    page.right(RIGHT_X, y + 2, f"Inntektsår {data.year}", size=11, bold=True)
    y -= 16
    page.text(
        MARGIN,
        y,
        "Årlig sammenstilling av innrapporterte opplysninger (skatteforvaltningsloven § 7-12)",
        size=8.5,
    )
    page.right(RIGHT_X, y, f"Utstedt: {_fmt_date(data.generated_on)}", size=8.5)
    y -= 10
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 18

    # Employer and Employee (NO fnr!)
    page.text(MARGIN, y, "ARBEIDSGIVER", size=8, bold=True)
    page.text(MARGIN + 260, y, "INNTEKTSMOTTAKER", size=8, bold=True)
    y -= 13
    page.text(MARGIN, y, truncate(data.company_name, 10, 240), size=10, bold=True)
    page.text(MARGIN + 260, y, truncate(data.employee_name, 10, 240), size=10, bold=True)
    y -= 13
    page.text(MARGIN, y, f"Org.nr. {_fmt_orgnr(data.company_orgnr)}", size=8.5)
    if data.employee_number:
        page.text(MARGIN + 260, y, f"Ansattnr.: {data.employee_number}", size=8.5)
    y -= 12
    if data.company_address:
        page.text(MARGIN, y, truncate(data.company_address, 8.5, 240), size=8.5)
        y -= 12

    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 18

    # Annual summary totals
    page.text(MARGIN, y, f"OPPSUMMERING FOR {data.year}", size=9.5, bold=True)
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 16

    summary_rows: list[tuple[str, Decimal]] = [
        ("Samlet skattepliktig bruttolønn", data.total_gross),
        ("Utbetalte feriepenger", data.total_holiday_pay_payout),
        ("Herav trekk i lønn for ferie", -data.total_vacation_deduction),
        ("Samlet forskuddstrekk", data.total_forskuddstrekk),
        ("Feriepengegrunnlag for inntektsåret", data.total_feriepenger_basis),
        ("Opptjente feriepenger til utbetaling neste år", data.total_feriepenger_accrued),
    ]
    if data.total_otp > ZERO:
        summary_rows.append(("Arbeidsgivers pensjonsinnskudd (OTP, informativt)", data.total_otp))

    for label, amount in summary_rows:
        page.text(MARGIN, y, label, size=9.5)
        page.right(RIGHT_X, y, f"{_fmt_kr(amount)} kr", size=9.5, bold=True)
        y -= 15

    # Employments
    y -= 10
    page.text(MARGIN, y, "ARBEIDSFORHOLD", size=9, bold=True)
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 15
    if not data.employments:
        page.text(MARGIN, y, "Ingen registrerte arbeidsforhold.", size=8.5)
        y -= 14
    else:
        for af in data.employments[:4]:
            end_str = _fmt_date(af.end_date) if af.end_date else "Løpende"
            desc = (
                f"ID {af.arbeidsforhold_id}  |  Start: {_fmt_date(af.start_date)}  |  "
                f"Slutt: {end_str}  |  Stilling: {af.fte_percent:.1f} %  |  "
                f"Yrke: {af.occupation_code}"
            )
            page.text(MARGIN, y, truncate(desc, 8.5, RIGHT_X - MARGIN), size=8.5)
            y -= 14

    # Monthly breakdown
    y -= 10
    page.text(MARGIN, y, "MÅNEDLIG OVERSIKT", size=9, bold=True)
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 15

    c_per = MARGIN
    c_gross = MARGIN + 190
    c_hol = MARGIN + 295
    c_tax = MARGIN + 395
    c_fp = RIGHT_X

    page.text(c_per, y, "Periode", size=8, bold=True)
    page.right(c_gross, y, "Bruttolønn", size=8, bold=True)
    page.right(c_hol, y, "Feriepenger utb.", size=8, bold=True)
    page.right(c_tax, y, "Forskuddstrekk", size=8, bold=True)
    page.right(c_fp, y, "Feriep.grunnlag", size=8, bold=True)
    y -= 5
    page.line(MARGIN, y, RIGHT_X, width=0.4, grey=0.8)
    y -= 13

    for row in data.months[:12]:
        page.text(c_per, y, row.period, size=8.5)
        page.right(c_gross, y, _fmt_kr(row.gross_salary), size=8.5)
        page.right(c_hol, y, _fmt_kr(row.holiday_pay_payout), size=8.5)
        page.right(c_tax, y, _fmt_kr(row.forskuddstrekk), size=8.5)
        page.right(c_fp, y, _fmt_kr(row.feriepenger_basis), size=8.5)
        y -= 13

    # Footer
    footer_y = MARGIN + 18
    page.line(MARGIN, footer_y + 12, RIGHT_X, width=0.4, grey=0.8)
    page.text(
        MARGIN,
        footer_y,
        "Sammenstillingsoppgave etter skatteforvaltningsloven § 7-12 (frist 1. februar). "
        "Produsert av Myntos.",
        size=7.5,
    )
    page.right(RIGHT_X, footer_y, "Side 1 av 1", size=7.5)

    return _build_pdf([page])
