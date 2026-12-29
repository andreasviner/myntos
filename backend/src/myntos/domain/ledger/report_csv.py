"""Norwegian Excel-compatible CSV exports for statutory accounting reports.

Every export uses:

- UTF-8 with BOM (``utf-8-sig``) so Microsoft Excel on Windows and macOS opens
  æ, ø and å without garbling them.
- Semicolon (``;``) delimiter and comma decimal separator (``1234,56`` without
  thousands spaces) so Norwegian Excel parses every monetary column as a real
  number ready for formulas and pivot tables.
- RFC 4180 CRLF line endings.
- Spreadsheet formula-injection defence on untrusted free-text cells (party
  names, voucher descriptions, account descriptions): values starting with
  ``=``, ``+``, ``-``, ``@``, tab or carriage return are prefixed with ``'``. Numeric
  cells are never altered so negative amounts like ``-1234,56`` stay numeric.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from myntos.domain.ledger.kontoplan import AccountView
from myntos.domain.ledger.models import AccountType, Company, PartyType
from myntos.domain.ledger.report import Line, LineKind, PeriodFigures, YearFigures
from myntos.domain.ledger.statutory import (
    GeneralLedger,
    SubledgerReport,
    TrialBalance,
    VatReport,
)

_ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_LINE_BREAK_RE = re.compile(r"\r\n|[\n\r\x0b\x0c\u0085\u2028\u2029]")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f]")

_ACCOUNT_TYPE_LABELS: dict[AccountType, str] = {
    AccountType.EIENDEL: "Eiendel",
    AccountType.GJELD: "Gjeld",
    AccountType.EGENKAPITAL: "Egenkapital",
    AccountType.INNTEKT: "Inntekt",
    AccountType.KOSTNAD: "Kostnad",
}

_VAT_SIDE_LABELS: dict[str, str] = {
    "utgaaende": "Utgående mva",
    "inngaaende": "Inngående mva (fradrag)",
    "ikke_rapporterbar": "Ikke rapporterbar i mva-melding",
}


def _fmt_amount(value: Decimal | None) -> str:
    if value is None:
        return ""
    quantized = value.quantize(_ORE, rounding=ROUND_HALF_UP)
    if quantized == _ZERO:
        quantized = _ZERO
    return format(quantized, "f").replace(".", ",")


def format_vat_rate(rate: Decimal) -> str:
    quantized = (rate * 100).quantize(_ORE, rounding=ROUND_HALF_UP)
    if quantized == _ZERO:
        return "0 %"
    percent = quantized.normalize()
    return format(percent, "f").replace(".", ",") + " %"


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _safe_text(value: str | None) -> str:
    if not value:
        return ""
    cleaned = _CTRL_CHAR_RE.sub("", _LINE_BREAK_RE.sub(" ", value))
    if not cleaned:
        return ""
    if cleaned[0] in _FORMULA_PREFIXES:
        return "'" + cleaned
    for ch in cleaned:
        if ch.isspace() or unicodedata.category(ch) == "Cf":
            continue
        if ch in _FORMULA_PREFIXES:
            return "'" + cleaned
        break
    return cleaned


def _encode_csv(rows: Sequence[Sequence[str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def _company_header(company: Company, title: str, period_label: str) -> list[list[str]]:
    company_row = (
        ["Selskap", _safe_text(company.name), "Org.nr.", _safe_text(company.orgnr)]
        if company.orgnr
        else ["Navn", _safe_text(company.name)]
    )
    return [
        [_safe_text(title)],
        company_row,
        ["Periode", _safe_text(period_label)],
        [],
    ]


# --- 1. Resultatregnskap og balanse -----------------------------------------------


def render_accounts_csv(
    company: Company,
    *,
    years: Sequence[YearFigures] | None = None,
    period: PeriodFigures | None = None,
) -> bytes:
    """Export Resultatregnskap og balanse as CSV (either one custom period or year by year)."""
    if period is not None:
        period_label = f"{_fmt_date(period.start_date)} - {_fmt_date(period.end_date)}"
        rows = _company_header(company, "Resultatregnskap og balanse", period_label)

        def _append_period_statement(title: str, lines: Sequence[Line]) -> None:
            rows.append([_safe_text(title)])
            rows.append(["Type", "Konto", "Post / kontonavn", "Beløp NOK"])
            for line in lines:
                kind_label = "Sum" if line.kind is LineKind.SUM else "Gruppe"
                rows.append([kind_label, "", _safe_text(line.label), _fmt_amount(line.amount)])
                for acc in line.accounts:
                    rows.append(
                        [
                            "Konto",
                            _safe_text(acc.account_number),
                            _safe_text(acc.description),
                            _fmt_amount(acc.amount),
                        ]
                    )
            rows.append([])

        _append_period_statement(
            f"Resultatregnskap ({_fmt_date(period.start_date)} - {_fmt_date(period.end_date)})",
            period.result_lines,
        )
        _append_period_statement(
            f"Balanse per {_fmt_date(period.end_date)}",
            period.balance_lines,
        )
        return _encode_csv(rows)

    year_list = list(years or ())
    if year_list:
        period_label = f"{year_list[-1].year} - {year_list[0].year}"
    else:
        period_label = "Ingen regnskapsår"
    rows = _company_header(company, "Resultatregnskap og balanse (år for år)", period_label)
    year_headers = [str(y.year) for y in year_list]

    def _append_yearly_statement(title: str, attr: str) -> None:
        rows.append([_safe_text(title)])
        rows.append(["Type", "Konto", "Post / kontonavn", *year_headers])
        if not year_list:
            rows.append([])
            return
        # Years share identical line order and keys (report.every_year guarantee).
        first_lines: list[Line] = getattr(year_list[0], attr)
        by_year_lines = [{ln.key: ln for ln in getattr(y, attr)} for y in year_list]
        for base_line in first_lines:
            kind_label = "Sum" if base_line.kind is LineKind.SUM else "Gruppe"
            amounts = [
                _fmt_amount(line_map[base_line.key].amount) if base_line.key in line_map else ""
                for line_map in by_year_lines
            ]
            rows.append([kind_label, "", _safe_text(base_line.label), *amounts])

            # Union of accounts across all years under this group, sorted by number.
            account_names: dict[str, str] = {}
            account_amounts: dict[str, dict[int, Decimal]] = {}
            for idx, line_map in enumerate(by_year_lines):
                ln = line_map.get(base_line.key)
                if ln is None:
                    continue
                for acc in ln.accounts:
                    account_names.setdefault(acc.account_number, acc.description)
                    account_amounts.setdefault(acc.account_number, {})[idx] = acc.amount
            for acc_no in sorted(account_names):
                per_year = account_amounts[acc_no]
                rows.append(
                    [
                        "Konto",
                        _safe_text(acc_no),
                        _safe_text(account_names[acc_no]),
                        *[
                            _fmt_amount(per_year.get(idx, Decimal("0.00")))
                            for idx in range(len(year_list))
                        ],
                    ]
                )
        rows.append([])

    _append_yearly_statement("Resultatregnskap", "result_lines")
    _append_yearly_statement("Balanse", "balance_lines")
    return _encode_csv(rows)


# --- 2. Saldobalanse (Trial Balance) ----------------------------------------------


def render_trial_balance_csv(company: Company, tb: TrialBalance) -> bytes:
    period_label = f"{_fmt_date(tb.start_date)} - {_fmt_date(tb.end_date)}"
    rows = _company_header(company, "Saldobalanse", period_label)
    rows.append(
        [
            "Konto",
            "Kontonavn",
            "Type",
            "IB (inngående saldo)",
            "Periode debet",
            "Periode kredit",
            "Periode endring",
            "UB (utgående saldo)",
        ]
    )
    for row in tb.rows:
        rows.append(
            [
                _safe_text(row.account_number),
                _safe_text(row.description),
                _ACCOUNT_TYPE_LABELS.get(row.account_type, row.account_type.value),
                _fmt_amount(row.opening_balance),
                _fmt_amount(row.period_debit),
                _fmt_amount(row.period_credit),
                _fmt_amount(row.period_net),
                _fmt_amount(row.closing_balance),
            ]
        )
    rows.append([])
    rows.append(
        [
            "SUM",
            "Sum debet / kredit (IB, periode, UB)",
            "",
            _fmt_amount(tb.totals.opening_debit - tb.totals.opening_credit),
            _fmt_amount(tb.totals.period_debit),
            _fmt_amount(tb.totals.period_credit),
            _fmt_amount(tb.totals.period_net),
            _fmt_amount(tb.totals.closing_debit - tb.totals.closing_credit),
        ]
    )
    rows.append(
        [
            "KONTROLL",
            "Sum IB debet / IB kredit",
            "",
            _fmt_amount(tb.totals.opening_debit),
            _fmt_amount(tb.totals.opening_credit),
            "",
            "",
            "",
        ]
    )
    rows.append(
        [
            "KONTROLL",
            "Sum UB debet / UB kredit",
            "",
            "",
            "",
            "",
            _fmt_amount(tb.totals.closing_debit),
            _fmt_amount(tb.totals.closing_credit),
        ]
    )
    return _encode_csv(rows)


# --- 3. Hovedbok (General Ledger) -------------------------------------------------


def render_general_ledger_csv(company: Company, gl: GeneralLedger) -> bytes:
    period_label = f"{_fmt_date(gl.start_date)} - {_fmt_date(gl.end_date)}"
    title = f"Hovedbok (konto {gl.account_filter})" if gl.account_filter else "Hovedbok"
    rows = _company_header(company, title, period_label)
    rows.append(
        [
            "Konto",
            "Kontonavn",
            "Dato",
            "Bilagsnummer",
            "Journal",
            "Beskrivelse",
            "Motpart",
            "Mva-kode",
            "Debet",
            "Kredit",
            "Saldo",
        ]
    )
    for account in gl.accounts:
        rows.append(
            [
                _safe_text(account.account_number),
                _safe_text(account.description),
                _fmt_date(gl.start_date),
                "",
                "IB",
                "Inngående saldo",
                "",
                "",
                "",
                "",
                _fmt_amount(account.opening_balance),
            ]
        )
        for line in account.lines:
            rows.append(
                [
                    _safe_text(account.account_number),
                    _safe_text(account.description),
                    _fmt_date(line.transaction_date),
                    _safe_text(line.voucher_no),
                    _safe_text(line.journal),
                    _safe_text(line.description),
                    _safe_text(line.party_name),
                    _safe_text(line.tax_code),
                    _fmt_amount(line.debit),
                    _fmt_amount(line.credit),
                    _fmt_amount(line.running_balance),
                ]
            )
        rows.append(
            [
                _safe_text(account.account_number),
                _safe_text(account.description),
                _fmt_date(gl.end_date),
                "",
                "UB",
                "Utgående saldo",
                "",
                "",
                _fmt_amount(account.period_debit),
                _fmt_amount(account.period_credit),
                _fmt_amount(account.closing_balance),
            ]
        )
    rows.append([])
    rows.append(
        [
            "SUM",
            "Totalt alle bevegelser",
            "",
            "",
            "",
            "",
            "",
            "",
            _fmt_amount(gl.total_debit),
            _fmt_amount(gl.total_credit),
            "",
        ]
    )
    return _encode_csv(rows)


# --- 4. Kunde- og leverandørspesifikasjon (Reskontro) -----------------------------


def render_subledger_csv(company: Company, report: SubledgerReport) -> bytes:
    is_customer = report.party_type is PartyType.KUNDE
    title = (
        "Kundespesifikasjon (kundereskontro)"
        if is_customer
        else "Leverandørspesifikasjon (leverandørreskontro)"
    )
    period_label = (
        f"Per {_fmt_date(report.as_of)} (bevegelser fra {_fmt_date(report.period_start)})"
    )
    rows = _company_header(company, title, period_label)
    rows.append(
        [
            "Partsnr.",
            "Navn",
            "Org.nr.",
            "Samlekonto",
            "IB",
            "Periode debet",
            "Periode kredit",
            "Saldo (UB)",
            "Ikke forfalt",
            "1-30 dager",
            "31-60 dager",
            "61-90 dager",
            "Over 90 dager",
        ]
    )
    for party in report.parties:
        rows.append(
            [
                _safe_text(party.party_number),
                _safe_text(party.name),
                _safe_text(party.orgnr),
                _safe_text(party.balance_account),
                _fmt_amount(party.opening_balance),
                _fmt_amount(party.period_debit),
                _fmt_amount(party.period_credit),
                _fmt_amount(party.closing_balance),
                _fmt_amount(party.aging.ikke_forfalt),
                _fmt_amount(party.aging.dager_1_30),
                _fmt_amount(party.aging.dager_31_60),
                _fmt_amount(party.aging.dager_61_90),
                _fmt_amount(party.aging.over_90),
            ]
        )
    rows.append([])
    rows.append(
        [
            "SUM",
            "Sum reskontro",
            "",
            _safe_text(", ".join(report.control_accounts)),
            _fmt_amount(report.totals.opening_balance),
            _fmt_amount(report.totals.period_debit),
            _fmt_amount(report.totals.period_credit),
            _fmt_amount(report.totals.closing_balance),
            _fmt_amount(report.totals.aging.ikke_forfalt),
            _fmt_amount(report.totals.aging.dager_1_30),
            _fmt_amount(report.totals.aging.dager_31_60),
            _fmt_amount(report.totals.aging.dager_61_90),
            _fmt_amount(report.totals.aging.over_90),
        ]
    )
    rows.append(
        [
            "AVSTEMMING",
            _safe_text(f"Hovedbok saldo samlekonto ({', '.join(report.control_accounts)})"),
            "",
            "",
            "",
            "",
            "",
            _fmt_amount(report.control_account_balance),
            "",
            "",
            "",
            "",
            "",
        ]
    )
    rows.append(
        [
            "AVSTEMMING",
            "Ufordelt på samlekonto (uten part)",
            "",
            "",
            "",
            "",
            "",
            _fmt_amount(report.unallocated_balance),
            "",
            "",
            "",
            "",
            "",
        ]
    )

    # Open items detail table below the summary for full auditability.
    has_open = any(p.open_items for p in report.parties)
    if has_open:
        rows.append([])
        rows.append(["Åpne poster per part"])
        rows.append(
            [
                "Partsnr.",
                "Navn",
                "Referanse",
                "Dato",
                "Forfallsdato",
                "Dager over forfall",
                "Beskrivelse",
                "Åpent beløp",
            ]
        )
        for party in report.parties:
            for item in party.open_items:
                rows.append(
                    [
                        _safe_text(party.party_number),
                        _safe_text(party.name),
                        _safe_text(item.reference),
                        _fmt_date(item.document_date),
                        _fmt_date(item.due_date),
                        str(item.days_overdue),
                        _safe_text(item.description),
                        _fmt_amount(item.amount),
                    ]
                )
    return _encode_csv(rows)


# --- 5. MVA-spesifikasjon (VAT Report) --------------------------------------------


def render_vat_report_csv(company: Company, report: VatReport) -> bytes:
    period_label = f"{_fmt_date(report.start_date)} - {_fmt_date(report.end_date)}"
    rows = _company_header(company, "MVA-spesifikasjon", period_label)
    rows.append(["Sammendrag per SAF-T mva-kode"])
    rows.append(
        [
            "SAF-T mva-kode",
            "Intern kode",
            "Beskrivelse",
            "Retning",
            "Spesifikasjon",
            "Sats",
            "Grunnlag",
            "Mva-beløp",
            "Antall linjer",
        ]
    )
    for item in report.summary:
        rows.append(
            [
                _safe_text(item.standard_tax_code),
                _safe_text(item.tax_code),
                _safe_text(item.description),
                _safe_text(_VAT_SIDE_LABELS.get(item.side, item.side)),
                _safe_text(item.vat_specification),
                format_vat_rate(item.rate),
                _fmt_amount(item.basis),
                _fmt_amount(item.vat_amount),
                str(item.line_count),
            ]
        )
    rows.append([])
    rows.append(
        ["SUM", "", "Sum utgående mva", "", "", "", "", _fmt_amount(report.total_output_vat), ""]
    )
    rows.append(
        [
            "SUM",
            "",
            "Sum inngående mva (fradrag)",
            "",
            "",
            "",
            "",
            _fmt_amount(-report.total_input_vat),
            "",
        ]
    )
    rows.append(
        [
            "SUM",
            "",
            "Netto mva (positiv = å betale, negativ = til gode)",
            "",
            "",
            "",
            "",
            _fmt_amount(report.net_vat),
            "",
        ]
    )

    rows.append([])
    rows.append(["Underliggende bilagslinjer"])
    rows.append(
        [
            "Posteringsdato",
            "Bilagsdato",
            "Bilagsnummer",
            "Journal",
            "Konto",
            "Kontonavn",
            "Beskrivelse",
            "Motpart",
            "SAF-T mva-kode",
            "Spesifikasjon",
            "Sats",
            "Grunnlag",
            "Utgående mva",
            "Inngående mva",
            "Netto mva",
        ]
    )
    for ln in report.lines:
        rows.append(
            [
                _fmt_date(ln.gl_posting_date),
                _fmt_date(ln.transaction_date),
                _safe_text(ln.voucher_no),
                _safe_text(ln.journal),
                _safe_text(ln.account_number),
                _safe_text(ln.account_description),
                _safe_text(ln.description),
                _safe_text(ln.party_name),
                _safe_text(ln.standard_tax_code),
                _safe_text(ln.vat_specification),
                format_vat_rate(ln.rate),
                _fmt_amount(ln.basis),
                _fmt_amount(ln.output_vat),
                _fmt_amount(ln.input_vat),
                _fmt_amount(ln.net_vat),
            ]
        )
    return _encode_csv(rows)


# --- 6. Kontoplan (chart of accounts) --------------------------------------------


def render_kontoplan_csv(
    company: Company,
    *,
    year: int,
    accounts: Sequence[AccountView],
    grouping_descriptions: Mapping[tuple[str, str], str],
) -> bytes:
    """Export only the company's chart of accounts (kontoplan) as Norwegian Excel CSV."""
    rows = _company_header(company, "Kontoplan", str(year))
    rows.append(
        [
            "Kontonummer",
            "Navn",
            "Kontotype",
            "Grupperingskategori",
            "Grupperingskode",
            "Næringsspesifikasjon",
            "Status",
            "Bankkonto",
        ]
    )
    for acc in accounts:
        cat = acc.grouping_category or ""
        code = acc.grouping_code or ""
        if cat == "NA" and code == "NA":
            post_label = "Ingen post (NA)"
        elif cat and code:
            post_label = grouping_descriptions.get((cat, code), "")
        else:
            post_label = ""
        rows.append(
            [
                _safe_text(acc.number),
                _safe_text(acc.description),
                _ACCOUNT_TYPE_LABELS.get(acc.account_type, acc.account_type.value),
                _safe_text(cat),
                _safe_text(code),
                _safe_text(post_label),
                "Aktiv" if acc.is_active else "Deaktivert",
                "Ja" if acc.is_bank_account else "Nei",
            ]
        )
    return _encode_csv(rows)
