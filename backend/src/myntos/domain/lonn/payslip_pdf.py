"""Pure-Python Norwegian payslip PDF (lønnsslipp, arbeidsmiljøloven § 14-15 (5)).

Uses Myntos's hand-built WinAnsi Helvetica PDF builder from
:mod:`myntos.domain.faktura.pdf` so every payslip is deterministic, tiny, and
readable for five years without external PDF library dependencies.

**GDPR hard rule (personopplysningsloven § 12 / Datatilsynet):**
- NEVER print the employee's fødselsnummer (or D-nummer) on the payslip PDF.
- NEVER password-protect the PDF with fødselsnummer (or any password).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.core.formatting import format_decimal, format_kroner
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.core.i18n import Language
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _Page,
    text_width,
)
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.posting import ZERO

RIGHT_X = PAGE_WIDTH - MARGIN

_CTRL_WS_RE = re.compile(r"[\r\n\t]+")
_CTRL_STRIP_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean_text(text: str) -> str:
    """Normalize whitespace controls and strip C0/DEL bytes before measuring or emitting."""
    return _CTRL_STRIP_RE.sub("", _CTRL_WS_RE.sub(" ", text)).strip()


def _fit_text(text: str, size: float, limit: float, *, bold: bool = False) -> str:
    """Sanitize and ellipsis-truncate ``text`` using exact regular or bold glyph metrics."""
    cleaned = _clean_text(text)
    if text_width(cleaned, size, bold=bold) <= limit:
        return cleaned
    ellipsis = "…"
    while cleaned and text_width(cleaned + ellipsis, size, bold=bold) > limit:
        cleaned = cleaned[:-1]
    return cleaned.rstrip() + ellipsis


@dataclass(frozen=True)
class PayslipVariableLine:
    """One itemized hourly, overtime, bonus, commission, honorarium, or deduction row."""

    kind: str
    description: str
    hours: Decimal | None
    rate: Decimal | None
    amount: Decimal
    is_net_deduction: bool = False
    taxable: bool = True
    feriepenger_eligible: bool = True
    aga_liable: bool = True


@dataclass(frozen=True)
class PayslipBenefitLine:
    """One itemized non-cash taxable benefit (naturalytelse) shown for tax-basis transparency."""

    benefit_kind: str
    description: str
    taxable_value: Decimal


@dataclass(frozen=True)
class PayslipDeductionLine:
    """One itemized post-tax garnishment or union deduction."""

    deduction_kind: str
    creditor_name: str
    amount: Decimal


@dataclass(frozen=True)
class PayslipData:
    """All fields printed on one employee's payslip. Deliberately holds no fnr."""

    company_name: str
    company_orgnr: str | None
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
    taxable_benefits: Decimal = ZERO
    garnishment_deduction: Decimal = ZERO
    benefit_lines: tuple[PayslipBenefitLine, ...] = ()
    deduction_lines: tuple[PayslipDeductionLine, ...] = ()
    extra_forskuddstrekk: Decimal = ZERO
    taxable_holiday_pay: Decimal = ZERO


def _fmt_kr(value: Decimal, *, language: Language = "nb") -> str:
    if language == "en":
        return format_kroner(value, thousands_sep=",", decimal_sep=".")
    return format_kroner(value)


def _fmt_date(value: date, *, language: Language = "nb") -> str:
    if language == "en":
        return value.isoformat()
    return value.strftime("%d.%m.%Y")


def _skattekort_label(data: PayslipData, *, language: Language = "nb") -> str:
    en = language == "en"
    if data.skattekort_type == "tabellkort":
        tab = data.skattekort_tabell or "8000"
        if en:
            pct = f" ({data.skattekort_prosent:.0f}% secondary)" if data.skattekort_prosent else ""
            return f"Tax table {tab}{pct}"
        pct = f" ({data.skattekort_prosent:.0f} % biinntekt)" if data.skattekort_prosent else ""
        return f"Tabelltrekk tabell {tab}{pct}"
    if data.skattekort_type == "prosentkort":
        pct = f"{data.skattekort_prosent:.1f} %" if data.skattekort_prosent is not None else "50 %"
        return f"Percentage tax {pct}" if en else f"Prosenttrekk {pct}"
    if data.skattekort_type == "frikort":
        return "Tax exemption card (frikort)" if en else "Frikort"
    if data.skattekort_type == "kildeskatt":
        pct = f"{data.skattekort_prosent:.1f} %" if data.skattekort_prosent is not None else "25 %"
        return f"PAYE withholding ({pct})" if en else f"Kildeskatt ({pct})"
    return "No tax card (50% withholding)" if en else "Mangler skattekort (50 % trekk)"


def render_payslip_pdf(data: PayslipData, *, language: Language = "nb") -> bytes:
    """Render one A4 payslip PDF complying with arbeidsmiljøloven § 14-15 (5)."""
    en = language == "en"
    page = _Page()
    y = PAGE_HEIGHT - MARGIN

    def fmt_amt(val: Decimal) -> str:
        return _fmt_kr(val, language=language)

    def fmt_money(val: Decimal) -> str:
        return f"NOK {fmt_amt(val)}" if en else f"{fmt_amt(val)} kr"

    # Header
    page.text(MARGIN, y, "PAYSLIP" if en else "LØNNSSLIPP", size=18, bold=True)
    page.right(
        RIGHT_X,
        y + 2,
        _fit_text(f"Period {data.period}" if en else f"Periode {data.period}", 11, 180, bold=True),
        size=11,
        bold=True,
    )
    y -= 18
    page.text(MARGIN, y, _fit_text(data.company_name, 10, 310, bold=True), size=10, bold=True)
    payday_lbl = "Payday" if en else "Utbetalingsdato"
    page.right(RIGHT_X, y, f"{payday_lbl}: {_fmt_date(data.payday, language=language)}", size=9)
    y -= 13
    if data.company_orgnr:
        org_lbl = "Org. No." if en else "Org.nr."
        page.text(MARGIN, y, f"{org_lbl} {_fmt_orgnr(data.company_orgnr)}", size=8.5)
    if data.voucher_number:
        v_lbl = "Voucher" if en else "Bilag"
        page.right(RIGHT_X, y, _fit_text(f"{v_lbl}: {data.voucher_number}", 8.5, 170), size=8.5)
    if data.company_orgnr or data.voucher_number:
        y -= 12
    if data.company_address:
        page.text(MARGIN, y, _fit_text(data.company_address, 8.5, 310), size=8.5)
        y -= 12

    y -= 6
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 18

    # Employee block (NEVER prints fnr)
    page.text(MARGIN, y, "EMPLOYEE" if en else "ANSATT", size=8, bold=True)
    page.text(
        MARGIN + 260,
        y,
        "TAX CARD & PAYMENT" if en else "SKATTEKORT OG UTBETALING",
        size=8,
        bold=True,
    )
    y -= 13
    page.text(MARGIN, y, _fit_text(data.employee_name, 10, 245, bold=True), size=10, bold=True)
    page.text(
        MARGIN + 260,
        y,
        _fit_text(_skattekort_label(data, language=language), 9, 235),
        size=9,
    )
    y -= 13
    emp_meta: list[str] = []
    if data.employee_number:
        emp_meta.append(
            f"Employee No.: {data.employee_number}" if en else f"Ansattnr.: {data.employee_number}"
        )
    if data.fte_percent is not None:
        fte_str = format_decimal(data.fte_percent, decimal_sep="." if en else ",", max_decimals=1)
        emp_meta.append(f"FTE: {fte_str}%" if en else f"Stillingsprosent: {fte_str} %")
    if emp_meta:
        page.text(MARGIN, y, _fit_text("   ".join(emp_meta), 8.5, 245), size=8.5)
    if data.employee_bank_account:
        acct = format_bank_account(data.employee_bank_account)
        page.text(
            MARGIN + 260,
            y,
            _fit_text(
                f"Paid to account: {acct}" if en else f"Utbetales til konto: {acct}",
                8.5,
                235,
            ),
            size=8.5,
        )
    else:
        page.text(
            MARGIN + 260,
            y,
            "Bank account not registered" if en else "Kontonummer ikke registrert",
            size=8.5,
        )
    y -= 14

    notes: list[str] = []
    if data.is_june_settlement:
        notes.append("Holiday pay settlement" if en else "Feriepengeoppgjør")
    if data.halv_skatt:
        notes.append("Half tax withholding" if en else "Halvt skattetrekk")
    if notes:
        note_lbl = "Note: " if en else "Merknad: "
        page.text(MARGIN, y, note_lbl + ", ".join(notes), size=8.5)
        y -= 14

    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.55)
    y -= 16

    # Earnings & deductions table
    col_desc = MARGIN
    col_base = RIGHT_X - 105
    col_amount = RIGHT_X

    page.text(
        col_desc,
        y,
        "Pay item / description" if en else "Lønnsart / beskrivelse",
        size=8.5,
        bold=True,
    )
    page.right(col_base, y, "Basis" if en else "Grunnlag", size=8.5, bold=True)
    page.right(col_amount, y, "Amount NOK" if en else "Beløp NOK", size=8.5, bold=True)
    y -= 6
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.7)
    y -= 15

    rows: list[tuple[str, str, Decimal, str | None]] = []
    if data.base_salary != ZERO:
        rows.append(("Fixed salary" if en else "Fastlønn", "", data.base_salary, None))
    if data.bonus != ZERO:
        rows.append(("Bonus / allowance" if en else "Bonus / tillegg", "", data.bonus, None))
    if data.other_taxable != ZERO:
        rows.append(
            (
                "Other taxable pay" if en else "Annen skattepliktig lønn",
                "",
                data.other_taxable,
                None,
            )
        )

    _var_labels = (
        {
            "timelonn": "Hourly wage",
            "overtid": "Overtime",
            "bonus": "Bonus",
            "provisjon": "Commission",
            "tillegg": "Allowance",
            "trekk": "Deduction",
            "styrehonorar": "Board fee",
            "frilanser": "Freelance fee",
            "kaar": "Farm pension (kår)",
        }
        if en
        else {
            "timelonn": "Timelønn",
            "overtid": "Overtid",
            "bonus": "Bonus",
            "provisjon": "Provisjon",
            "tillegg": "Tillegg",
            "trekk": "Trekk",
            "styrehonorar": "Styrehonorar",
            "frilanser": "Frilanshonorar",
            "kaar": "Kår / føderåd",
        }
    )
    _benefit_labels = (
        {
            "ekom": "Electronic comms (EKOM)",
            "firmabil": "Company car",
            "forsikring": "Insurance",
            "fri_bolig": "Free housing",
            "annet": "Taxable benefit",
        }
        if en
        else {
            "ekom": "EKOM",
            "firmabil": "Firmabil",
            "forsikring": "Forsikring",
            "fri_bolig": "Fri bolig",
            "annet": "Naturalytelse",
        }
    )
    _deduction_labels = (
        {
            "utleggstrekk": "Wage garnishment",
            "bidragstrekk": "Maintenance deduction",
            "fagforening": "Union dues",
            "annet_trekk": "Deduction",
        }
        if en
        else {
            "utleggstrekk": "Utleggstrekk",
            "bidragstrekk": "Bidragstrekk",
            "fagforening": "Fagforeningstrekk",
            "annet_trekk": "Trekk",
        }
    )
    gross_var_lines = [vl for vl in data.variable_lines if not vl.is_net_deduction]
    net_var_lines = [vl for vl in data.variable_lines if vl.is_net_deduction]

    hour_unit = "h" if en else "t"
    for vl in gross_var_lines:
        prefix = _var_labels.get(vl.kind, vl.kind)
        label = f"{prefix}: {vl.description}" if vl.description else prefix
        basis_txt = ""
        if vl.hours is not None and vl.rate is not None:
            basis_txt = f"{fmt_amt(vl.hours)} {hour_unit} x {fmt_amt(vl.rate)}"
        signed_amt = -vl.amount if vl.kind == "trekk" else vl.amount
        rows.append((label, basis_txt, signed_amt, None))

    if data.vacation_deduction != ZERO:
        rows.append(
            (
                "Vacation salary deduction" if en else "Trekk i lønn for ferie",
                "",
                -data.vacation_deduction,
                None,
            )
        )
    if data.holiday_pay_payout != ZERO:
        same_year_hp = min(data.holiday_pay_payout, max(ZERO, data.taxable_holiday_pay))
        prior_year_hp = max(ZERO, data.holiday_pay_payout - same_year_hp)
        if prior_year_hp > ZERO:
            rows.append(
                (
                    "Holiday pay (earned previous year)"
                    if en
                    else "Feriepenger (opptjent foregående år)",
                    "",
                    prior_year_hp,
                    None,
                )
            )
        if same_year_hp > ZERO:
            rows.append(
                (
                    "Holiday pay (earned this year, taxable)"
                    if en
                    else "Feriepenger (opptjent inneværende år, trekkpliktig)",
                    "",
                    same_year_hp,
                    None,
                )
            )
    if data.travel_tax_free != ZERO:
        rows.append(
            (
                "Travel / expenses (tax-free reimbursement)"
                if en
                else "Reiseregning / utlegg (trekkfri refusjon)",
                "",
                data.travel_tax_free,
                None,
            )
        )
    if data.travel_taxable != ZERO:
        rows.append(
            (
                "Travel allowance (taxable surplus)"
                if en
                else "Reiseregning (trekkpliktig overskudd)",
                "",
                data.travel_taxable,
                None,
            )
        )
    taxable_prefix = "Taxable" if en else "Skattepl."
    for bl in data.benefit_lines:
        bprefix = _benefit_labels.get(bl.benefit_kind, "Taxable benefit" if en else "Naturalytelse")
        blabel = (
            f"{'Benefit' if en else 'Naturalytelse'} ({bprefix}): {bl.description}"
            if bl.description
            else bprefix
        )
        rows.append((blabel, f"{taxable_prefix} {fmt_amt(bl.taxable_value)}", ZERO, None))
    if not data.benefit_lines and data.taxable_benefits != ZERO:
        rows.append(
            (
                "Non-cash taxable benefits" if en else "Naturalytelser (ikke kontant utbetaling)",
                f"{taxable_prefix} {fmt_amt(data.taxable_benefits)}",
                ZERO,
                None,
            )
        )
    if data.forskuddstrekk != ZERO:
        # Reuse the exact single-source-of-truth withholding basis helpers from
        # _monthly_tax.py so non-taxable gross ``trekk`` deductions and June
        # negative regular gross + bonus display the same tax basis used by
        # skattetrekk.compute_withholding.
        from myntos.domain.lonn.service._monthly_tax import (
            compute_regular_and_extra_taxable,
            summarize_variable_lines,
        )

        var_totals = summarize_variable_lines(data.variable_lines)
        regular_gross, extra_taxable = compute_regular_and_extra_taxable(
            base_salary=data.base_salary,
            bonus=data.bonus,
            other_taxable=data.other_taxable,
            vacation_deduction=data.vacation_deduction,
            taxable_benefits=data.taxable_benefits,
            travel_taxable=data.travel_taxable,
            var_totals=var_totals,
        )
        holiday_taxable = (
            max(ZERO, data.holiday_pay_payout)
            if data.skattekort_type == "kildeskatt"
            else min(max(ZERO, data.holiday_pay_payout), max(ZERO, data.taxable_holiday_pay))
        )
        tax_basis = max(ZERO, regular_gross + max(ZERO, extra_taxable) + holiday_taxable)
        extra_note: str | None = None
        if data.extra_forskuddstrekk > ZERO:
            extra_note = (
                f"incl. voluntary extra withholding {fmt_money(data.extra_forskuddstrekk)}"
                if en
                else f"inkl. frivillig ekstra trekk {fmt_money(data.extra_forskuddstrekk)}"
            )
        rows.append(
            (
                "Withholding tax" if en else "Forskuddstrekk",
                fmt_amt(tax_basis),
                -data.forskuddstrekk,
                extra_note,
            )
        )
    for vl in net_var_lines:
        if en:
            label = f"Net deduction: {vl.description}" if vl.description else "Net pay deduction"
        else:
            label = f"Nettotrekk: {vl.description}" if vl.description else "Trekk i nettolønn"
        rows.append((label, "", -vl.amount, None))
    if not net_var_lines and data.net_deduction != ZERO:
        rows.append(
            ("Net pay deduction" if en else "Trekk i nettolønn", "", -data.net_deduction, None)
        )
    for dl in data.deduction_lines:
        dprefix = _deduction_labels.get(dl.deduction_kind, "Deduction" if en else "Trekk")
        dlabel = f"{dprefix}: {dl.creditor_name}" if dl.creditor_name else dprefix
        rows.append((dlabel, "", -dl.amount, None))
    if not data.deduction_lines and data.garnishment_deduction != ZERO:
        rows.append(
            (
                "Garnishment / other deductions" if en else "Utleggstrekk / øvrige trekk",
                "",
                -data.garnishment_deduction,
                None,
            )
        )

    pages: list[_Page] = [page]
    min_y = MARGIN + 55

    def start_continuation_page(*, with_table_header: bool) -> None:
        nonlocal page, y
        page = _Page()
        pages.append(page)
        y = PAGE_HEIGHT - MARGIN
        page.text(
            MARGIN,
            y,
            _fit_text(
                f"PAYSLIP - {data.employee_name}" if en else f"LØNNSSLIPP - {data.employee_name}",
                11,
                370,
                bold=True,
            ),
            size=11,
            bold=True,
        )
        page.right(
            RIGHT_X,
            y,
            _fit_text(
                f"Period {data.period}" if en else f"Periode {data.period}", 9.5, 115, bold=True
            ),
            size=9.5,
            bold=True,
        )
        y -= 10
        page.line(MARGIN, y, RIGHT_X, width=0.6, grey=0.55)
        y -= 16
        if with_table_header:
            page.text(col_desc, y, "Description" if en else "Beskrivelse", size=8.5, bold=True)
            page.right(col_base, y, "Basis" if en else "Grunnlag", size=8.5, bold=True)
            page.right(col_amount, y, "Amount (NOK)" if en else "Beløp (kr)", size=8.5, bold=True)
            y -= 6
            page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
            y -= 14

    for desc, basis_str, amount, sub_note in rows:
        needed = 24 if sub_note else 15
        if y - needed < min_y:
            start_continuation_page(with_table_header=True)
        page.text(col_desc, y, _fit_text(desc, 9.5, 285), size=9.5)
        if basis_str:
            page.right(col_base, y, _fit_text(basis_str, 8.5, 105), size=8.5)
        page.right(col_amount, y, fmt_amt(amount), size=9.5)
        if sub_note:
            y -= 11
            page.text(col_desc + 8, y, _fit_text(sub_note, 8, 320), size=8)
            y -= 13
        else:
            y -= 15

    if y - 36 < min_y:
        start_continuation_page(with_table_header=False)
    y -= 4
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.45)
    y -= 18
    page.text(col_desc, y, "Net pay" if en else "Utbetalt nettolønn", size=11, bold=True)
    page.right(col_amount, y, fmt_money(data.net_pay), size=11, bold=True)
    y -= 10
    page.line(MARGIN, y, RIGHT_X, width=0.8, grey=0.45)
    y -= 26

    # Feriepenger and YTD summary
    summary_height = 24 + (5 if data.otp_amount > ZERO else 4) * 15
    if y - summary_height < min_y:
        start_continuation_page(with_table_header=False)
    page.text(
        MARGIN,
        y,
        "HOLIDAY PAY & YEAR-TO-DATE SUMMARY" if en else "FERIEPENGER OG SAMMENDRAG HITTIL I ÅR",
        size=9,
        bold=True,
    )
    y -= 8
    page.line(MARGIN, y, RIGHT_X, width=0.5, grey=0.75)
    y -= 16

    rate_pct = format_decimal(
        data.feriepenger_rate * Decimal("100"),
        decimal_sep="." if en else ",",
        max_decimals=1,
    )
    cur_lbl = "This period" if en else "Denne perioden"
    ytd_lbl = "Year to date" if en else "Hittil i år"
    summary_rows: list[tuple[str, str, str]] = [
        (
            "Gross salary" if en else "Bruttolønn",
            f"{cur_lbl}: {fmt_money(data.gross_salary)}",
            f"{ytd_lbl}: {fmt_money(data.ytd_gross)}",
        ),
        (
            "Withholding tax" if en else "Forskuddstrekk",
            f"{cur_lbl}: {fmt_money(data.forskuddstrekk)}",
            f"{ytd_lbl}: {fmt_money(data.ytd_forskuddstrekk)}",
        ),
        (
            "Holiday pay basis" if en else "Feriepengegrunnlag",
            f"{cur_lbl}: {fmt_money(data.feriepenger_basis)}",
            f"{ytd_lbl}: {fmt_money(data.ytd_feriepenger_basis)}",
        ),
        (
            f"Accrued holiday pay ({rate_pct}%)" if en else f"Opptjente feriepenger ({rate_pct} %)",
            f"{cur_lbl}: {fmt_money(data.feriepenger_accrued)}",
            f"{ytd_lbl}: {fmt_money(data.ytd_feriepenger_accrued)}",
        ),
    ]
    if data.otp_amount > ZERO:
        summary_rows.append(
            (
                "Employer pension (OTP)" if en else "Arbeidsgivers tjenestepensjon (OTP)",
                f"{cur_lbl}: {fmt_money(data.otp_amount)}",
                "Informational (not deducted)" if en else "Informativt (ikke trekk)",
            )
        )

    for label, current_str, ytd_str in summary_rows:
        page.text(MARGIN, y, _fit_text(label, 9, 184, bold=True), size=9, bold=True)
        page.text(MARGIN + 190, y, _fit_text(current_str, 8.5, 155), size=8.5)
        page.right(RIGHT_X, y, _fit_text(ytd_str, 8.5, 150), size=8.5)
        y -= 15

    # Footer on every page
    footer_y = MARGIN + 18
    footer_text = (
        "Payslip issued pursuant to Norwegian Working Environment Act § 14-15 (5). "
        "Generated by Myntos."
        if en
        else "Lønnsslipp utstedt etter arbeidsmiljøloven § 14-15 (5). Produsert av Myntos."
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
