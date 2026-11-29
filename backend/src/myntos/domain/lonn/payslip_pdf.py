"""Pure-Python Norwegian payslip PDF (lønnsslipp, arbeidsmiljøloven § 14-15 (5)).

Uses Myntos's hand-built WinAnsi Helvetica PDF builder from
:mod:`myntos.domain.faktura.pdf` so every payslip is deterministic, tiny, and
readable for five years without external PDF library dependencies.

**GDPR hard rule (personopplysningsloven § 12 / Datatilsynet):**
- NEVER print the employee's fødselsnummer (or D-nummer) on the payslip PDF.
- NEVER password-protect the PDF with fødselsnummer (or any password).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page, truncate
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.posting import ZERO

RIGHT_X = PAGE_WIDTH - MARGIN


@dataclass(frozen=True)
class PayslipVariableLine:
    """One itemized hourly, overtime, bonus, commission, supplement, or deduction row."""

    kind: str
    description: str
    hours: Decimal | None
    rate: Decimal | None
    amount: Decimal
    is_net_deduction: bool = False


@dataclass(frozen=True)
class PayslipData:
    """All fields printed on one employee's payslip. Deliberately holds no fnr."""

    company_name: str
    company_orgnr: str
    company_address: str | None
    employee_name: str
    employee_number: str | None
    employee_bank_account: str | None
    fte_percent: Decimal | None
    period: str
    payday: date
    voucher_number: str | None
    is_june_settlement: bool
    halv_skatt: bool
    skattekort_type: str
    skattekort_tabell: str | None
    skattekort_prosent: Decimal | None
    base_salary: Decimal
    bonus: Decimal
    other_taxable: Decimal
    vacation_deduction: Decimal
    holiday_pay_payout: Decimal
    gross_salary: Decimal
    forskuddstrekk: Decimal
    net_pay: Decimal
    feriepenger_basis: Decimal
    feriepenger_rate: Decimal
    feriepenger_accrued: Decimal
    otp_amount: Decimal
    ytd_gross: Decimal
    ytd_forskuddstrekk: Decimal
    ytd_feriepenger_basis: Decimal
    ytd_feriepenger_accrued: Decimal
    variable_lines: tuple[PayslipVariableLine, ...] = ()
    travel_tax_free: Decimal = ZERO
    travel_taxable: Decimal = ZERO
    net_deduction: Decimal = ZERO


def _fmt_kr(value: Decimal) -> str:
    sign = "-" if value < ZERO else ""
    abs_val = abs(value).quantize(Decimal("0.01"))
    whole, frac = f"{abs_val:.2f}".split(".")
    groups: list[str] = []
    while whole:
        groups.append(whole[-3:])
        whole = whole[:-3]
    formatted = " ".join(reversed(groups))
    return f"{sign}{formatted},{frac}"


def _fmt_orgnr(orgnr: str) -> str:
    digits = "".join(ch for ch in orgnr if ch.isdigit())
    if len(digits) == 9:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return orgnr


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _skattekort_label(data: PayslipData) -> str:
    if data.skattekort_type == "tabellkort":
        tab = data.skattekort_tabell or "8000"
        pct = f" ({data.skattekort_prosent:.0f} % biinntekt)" if data.skattekort_prosent else ""
        return f"Tabelltrekk tabell {tab}{pct}"
    if data.skattekort_type == "prosentkort":
        pct = f"{data.skattekort_prosent:.1f} %" if data.skattekort_prosent is not None else "50 %"
        return f"Prosenttrekk {pct}"
    if data.skattekort_type == "frikort":
        return "Frikort"
    if data.skattekort_type == "kildeskatt":
        pct = f"{data.skattekort_prosent:.1f} %" if data.skattekort_prosent is not None else "25 %"
        return f"Kildeskatt ({pct})"
    return "Mangler skattekort (50 % trekk)"


def render_payslip_pdf(data: PayslipData) -> bytes:
    """Render one A4 payslip PDF complying with arbeidsmiljøloven § 14-15 (5)."""
    page = _Page()
    y = PAGE_HEIGHT - MARGIN

    # Header
    page.text(MARGIN, y, "LØNNSSLIPP", size=18, bold=True)
    page.right(RIGHT_X, y + 2, f"Periode {data.period}", size=11, bold=True)
    y -= 18
    page.text(MARGIN, y, truncate(data.company_name, 10, 320), size=10, bold=True)
    page.right(RIGHT_X, y, f"Utbetalingsdato: {_fmt_date(data.payday)}", size=9)
    y -= 13
    page.text(MARGIN, y, f"Org.nr. {_fmt_orgnr(data.company_orgnr)}", size=8.5)
    if data.voucher_number:
        page.right(RIGHT_X, y, f"Bilag: {data.voucher_number}", size=8.5)
    y -= 12
    if data.company_address:
        page.text(MARGIN, y, truncate(data.company_address, 8.5, 320), size=8.5)
        y -= 12

    y -= 6
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 18

    # Employee block (NEVER prints fnr)
    page.text(MARGIN, y, "ANSATT", size=8, bold=True)
    page.text(MARGIN + 260, y, "SKATTEKORT OG UTBETALING", size=8, bold=True)
    y -= 13
    page.text(MARGIN, y, truncate(data.employee_name, 10, 240), size=10, bold=True)
    page.text(MARGIN + 260, y, _skattekort_label(data), size=9)
    y -= 13
    emp_meta: list[str] = []
    if data.employee_number:
        emp_meta.append(f"Ansattnr.: {data.employee_number}")
    if data.fte_percent is not None:
        emp_meta.append(f"Stillingsprosent: {data.fte_percent:.1f} %")
    if emp_meta:
        page.text(MARGIN, y, "   ".join(emp_meta), size=8.5)
    if data.employee_bank_account:
        acct = format_bank_account(data.employee_bank_account)
        page.text(MARGIN + 260, y, f"Utbetales til konto: {acct}", size=8.5)
    else:
        page.text(MARGIN + 260, y, "Kontonummer ikke registrert", size=8.5)
    y -= 14

    notes: list[str] = []
    if data.is_june_settlement:
        notes.append("Feriepengeoppgjør")
    if data.halv_skatt:
        notes.append("Halvt skattetrekk")
    if notes:
        page.text(MARGIN, y, "Merknad: " + ", ".join(notes), size=8.5)
        y -= 14

    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 16

    # Earnings & deductions table
    col_desc = MARGIN
    col_base = RIGHT_X - 105
    col_amount = RIGHT_X

    page.text(col_desc, y, "Lønnsart / beskrivelse", size=8.5, bold=True)
    page.right(col_base, y, "Grunnlag", size=8.5, bold=True)
    page.right(col_amount, y, "Beløp NOK", size=8.5, bold=True)
    y -= 6
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.7)
    y -= 15

    rows: list[tuple[str, str, Decimal]] = []
    if data.base_salary != ZERO:
        rows.append(("Fastlønn", "", data.base_salary))
    if data.bonus != ZERO:
        rows.append(("Bonus / tillegg", "", data.bonus))
    if data.other_taxable != ZERO:
        rows.append(("Annen skattepliktig lønn", "", data.other_taxable))

    _var_labels = {
        "timelonn": "Timelønn",
        "overtid": "Overtid",
        "bonus": "Bonus",
        "provisjon": "Provisjon",
        "tillegg": "Tillegg",
        "trekk": "Trekk",
    }
    gross_var_lines = [vl for vl in data.variable_lines if not vl.is_net_deduction]
    net_var_lines = [vl for vl in data.variable_lines if vl.is_net_deduction]

    for vl in gross_var_lines:
        prefix = _var_labels.get(vl.kind, vl.kind)
        label = f"{prefix}: {vl.description}" if vl.description else prefix
        basis_txt = ""
        if vl.hours is not None and vl.rate is not None:
            basis_txt = f"{_fmt_kr(vl.hours)} t x {_fmt_kr(vl.rate)}"
        signed_amt = -vl.amount if vl.kind == "trekk" else vl.amount
        rows.append((label, basis_txt, signed_amt))

    if data.vacation_deduction != ZERO:
        rows.append(("Trekk i lønn for ferie", "", -data.vacation_deduction))
    if data.holiday_pay_payout != ZERO:
        rows.append(("Feriepenger (opptjent foregående år)", "", data.holiday_pay_payout))
    if data.travel_tax_free != ZERO:
        rows.append(("Reiseregning / utlegg (trekkfri refusjon)", "", data.travel_tax_free))
    if data.travel_taxable != ZERO:
        rows.append(("Reiseregning (trekkpliktig overskudd)", "", data.travel_taxable))
    if data.forskuddstrekk != ZERO:
        tax_basis = data.gross_salary + data.travel_taxable
        rows.append(("Forskuddstrekk", _fmt_kr(tax_basis), -data.forskuddstrekk))
    for vl in net_var_lines:
        label = f"Nettotrekk: {vl.description}" if vl.description else "Trekk i nettolønn"
        rows.append((label, "", -vl.amount))
    if not net_var_lines and data.net_deduction != ZERO:
        rows.append(("Trekk i nettolønn", "", -data.net_deduction))

    for desc, basis_str, amount in rows:
        page.text(col_desc, y, truncate(desc, 9.5, 290), size=9.5)
        if basis_str:
            page.right(col_base, y, basis_str, size=8.5)
        page.right(col_amount, y, _fmt_kr(amount), size=9.5)
        y -= 15

    y -= 4
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.45)
    y -= 18
    page.text(col_desc, y, "Utbetalt nettolønn", size=11, bold=True)
    page.right(col_amount, y, f"{_fmt_kr(data.net_pay)} kr", size=11, bold=True)
    y -= 10
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.45)
    y -= 26

    # Feriepenger and YTD summary
    page.text(MARGIN, y, "FERIEPENGER OG SAMMENDRAG HITTIL I ÅR", size=9, bold=True)
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 16

    rate_pct = (data.feriepenger_rate * Decimal("100")).quantize(Decimal("0.1"))
    summary_rows: list[tuple[str, str, str]] = [
        (
            "Bruttolønn",
            f"Denne perioden: {_fmt_kr(data.gross_salary)} kr",
            f"Hittil i år: {_fmt_kr(data.ytd_gross)} kr",
        ),
        (
            "Forskuddstrekk",
            f"Denne perioden: {_fmt_kr(data.forskuddstrekk)} kr",
            f"Hittil i år: {_fmt_kr(data.ytd_forskuddstrekk)} kr",
        ),
        (
            "Feriepengegrunnlag",
            f"Denne perioden: {_fmt_kr(data.feriepenger_basis)} kr",
            f"Hittil i år: {_fmt_kr(data.ytd_feriepenger_basis)} kr",
        ),
        (
            f"Opptjente feriepenger ({rate_pct} %)",
            f"Denne perioden: {_fmt_kr(data.feriepenger_accrued)} kr",
            f"Hittil i år: {_fmt_kr(data.ytd_feriepenger_accrued)} kr",
        ),
    ]
    if data.otp_amount > ZERO:
        summary_rows.append(
            (
                "Arbeidsgivers tjenestepensjon (OTP)",
                f"Denne perioden: {_fmt_kr(data.otp_amount)} kr",
                "Informativt (ikke trekk)",
            )
        )

    for label, current_str, ytd_str in summary_rows:
        page.text(MARGIN, y, label, size=9, bold=True)
        page.text(MARGIN + 190, y, current_str, size=8.5)
        page.right(RIGHT_X, y, ytd_str, size=8.5)
        y -= 15

    # Footer
    footer_y = MARGIN + 18
    page.line(MARGIN, footer_y + 12, RIGHT_X, width=0.4, grey=0.8)
    page.text(
        MARGIN,
        footer_y,
        "Lønnsslipp utstedt etter arbeidsmiljøloven § 14-15 (5). Produsert av Myntos.",
        size=7.5,
    )
    page.right(RIGHT_X, footer_y, "Side 1 av 1", size=7.5)

    return _build_pdf([page])
