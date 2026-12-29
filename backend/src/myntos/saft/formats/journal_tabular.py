"""Multi-vendor General Ledger / Bilagsjournal CSV and Excel (.xlsx) parser.

Handles tabular general ledger and voucher journal exports from:
- Norwegian programs: PowerOffice Go, Fiken (Excel workbook), Conta, Visma
  eAccounting, Visma Business, Uni Economy / DNB Regnskap / SpareBank 1,
  24SevenOffice / Finago, Duett, Xledger, Luca Regnskap, Systima, Tripletex;
- International programs: Xero (*Account Transactions* / *General Ledger*),
  QuickBooks Online / Desktop (*General Ledger* / *Journal*);
- Generic accounting spreadsheets.

Features:
- Automatically skips 1-15 title/banner rows (standard in Xero, QuickBooks,
  PowerOffice Go, Fiken, and Luca Excel exports);
- In multi-sheet ``.xlsx`` workbooks, picks the journal/hovedbok sheet AND
  reads any companion ``Saldobalanse`` / ``Trial Balance`` sheet for opening
  balances;
- Supports both ``Debet``/``Kredit`` pairs and single signed ``Beløp``/``Amount``;
- Supports Norwegian, ISO, slash, and text-month dates, exact ``Decimal``
  amounts, VAT codes, customer/supplier columns, dimensions, and currency;
- Splits multi-year files cleanly into one :class:`~myntos.saft.reader.SaftEntries`
  per financial year.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.core.clock import oslo_today
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import (
    ORE,
    STANDARD_SAFT_VAT_CODES,
    ZERO,
    clean_orgnr,
    infer_vat_code_from_rate,
    normalize_account_id,
    normalize_header,
    parse_amount,
    parse_csv_matrix,
    parse_date,
    resolve_tabular_vat_code,
    vat_rate_for_code,
)
from myntos.saft.reader import (
    AnalysisRecord,
    PartyKind,
    PartyRecord,
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceAnalysis,
    SourceLine,
    SourceTax,
    SourceTransaction,
)
from myntos.saft.xlsx_reader import XlsxSheet, is_xlsx, read_xlsx

_ACCOUNT_COLS = frozenset(
    {
        "konto",
        "kontonr",
        "kontonummer",
        "account",
        "account_code",
        "account_no",
        "account_number",
        "hovedbokskonto",
        "gl_account",
    }
)
_ACCOUNT_NAME_COLS = frozenset(
    {"kontonavn", "account_name", "account_description", "kontobeskrivelse"}
)
_DATE_COLS = frozenset(
    {
        "dato",
        "bilagsdato",
        "posteringsdato",
        "bokforingsdato",
        "transaksjonsdato",
        "date",
        "posting_date",
        "transaction_date",
    }
)
_VOUCHER_COLS = frozenset(
    {
        "bilag",
        "bilagsnr",
        "bilagsnummer",
        "bilagsid",
        "bilags_nr",
        "voucher",
        "voucher_no",
        "voucher_number",
        "journal_no",
        "journal_number",
        "transaction_id",
        "transaksjonsid",
        "vernr",
        "verifikasjonsnr",
        "no",
        "num",
        "ref",
        "reference",
        "referanse",
        "entry_no",
        "postering",
        "posteringsnr",
    }
)
_DEBIT_COLS = frozenset({"debet", "debit", "debet_nok", "debit_nok"})
_CREDIT_COLS = frozenset({"kredit", "credit", "kredit_nok", "credit_nok"})
_AMOUNT_COLS = frozenset(
    {"belop", "belop_nok", "amount", "amount_nok", "netto", "net", "sum", "belop_i_nok"}
)
_DESC_COLS = frozenset(
    {
        "beskrivelse",
        "tekst",
        "bilagstekst",
        "bilagsbeskrivelse",
        "forklaring",
        "description",
        "memo",
        "memo_description",
        "narrative",
        "linjetekst",
    }
)
_VAT_CODE_COLS = frozenset({"mva_kode", "mvakode", "mva", "tax_code", "vat_code", "avgiftskode"})
_VAT_AMOUNT_COLS = frozenset({"mva_belop", "mvabelop", "tax", "vat", "tax_amount", "vat_amount"})
_CUST_NO_COLS = frozenset({"kundenr", "kundenummer", "customer_id", "customer_no"})
_CUST_NAME_COLS = frozenset({"kundenavn", "kunde", "customer", "customer_name"})
_SUPP_NO_COLS = frozenset({"leverandornr", "leverandornummer", "supplier_id", "vendor_id"})
_SUPP_NAME_COLS = frozenset({"leverandornavn", "leverandor", "supplier", "vendor", "vendor_name"})
_CONTACT_COLS = frozenset({"kontakt", "part", "motpart", "contact", "name"})
_CUST_ORG_COLS = frozenset({"kunde_organisasjonsnummer", "kunde_orgnr"})
_SUPP_ORG_COLS = frozenset({"leverandor_organisasjonsnummer", "leverandor_orgnr"})
_DEPT_COLS = frozenset({"avdeling", "avdelingsnr", "avdelingsnummer", "department", "avd"})
_PROJ_COLS = frozenset({"prosjekt", "prosjektnr", "prosjektnummer", "project"})
_CURR_COLS = frozenset({"valuta", "currency", "currency_code"})
_CURR_AMT_COLS = frozenset({"belop_valuta", "valutabelop", "currency_amount", "foreign_amount"})
_VOUCHER_TYPE_COLS = frozenset(
    {"bilagstype", "bilagsart", "type", "source_type", "transaction_type"}
)
_YEAR_COLS = frozenset({"bilagsar", "regnskapsar", "ar", "year"})

_SALDO_SHEET_KEYWORDS = ("saldobalanse", "trial balance", "balanse", "saldo")
_JOURNAL_SHEET_KEYWORDS = (
    "hovedbok",
    "postering",
    "bilag",
    "journal",
    "general ledger",
    "account transaction",
    "transaksjon",
)
_VAT_ACCOUNT_PREFIXES = ("270", "271", "272", "273", "274")
_BORDER_VAT_CODES = frozenset({"14", "15"})
_REVERSE_CHARGE_VAT_CODES = frozenset({"81", "82", "83", "84", "86", "87", "88", "89", "91", "92"})
_ACCOUNT_NUMBER_RE = re.compile(r"^[1-8]\d{3}")
_SKIP_DESC_PREFIXES = ("sum ", "total", "totalt", "utgående saldo", "utgaende saldo")


@dataclass(frozen=True)
class _PendingLine:
    on: date
    acct: str
    amt: Decimal
    desc: str
    vat_code: str
    vat_amt: Decimal | None
    party_kind: PartyKind | None
    party_id: str | None
    currency: str
    currency_amount: Decimal | None
    voucher_type: str | None
    dims: tuple[SourceAnalysis, ...]


@dataclass(frozen=True)
class JournalColumnMap:
    header_row_index: int
    account: int
    date: int
    voucher: int | None
    account_name: int | None
    debit: int | None
    credit: int | None
    amount: int | None
    description: int | None
    vat_code: int | None
    vat_amount: int | None
    cust_no: int | None
    cust_name: int | None
    supp_no: int | None
    supp_name: int | None
    contact: int | None
    cust_org: int | None
    supp_org: int | None
    dept: int | None
    proj: int | None
    currency: int | None
    currency_amount: int | None
    voucher_type: int | None
    year_col: int | None
    vendor_hint: str | None


def _find_col(
    names: list[str], candidates: frozenset[str], *, exclude: set[int] | None = None
) -> int | None:
    skip = exclude or set()
    for i, name in enumerate(names):
        if i not in skip and name in candidates:
            return i
    return None


def _looks_like_amount_column(
    data_rows: list[list[str]] | tuple[tuple[str, ...], ...],
    col_idx: int,
) -> bool:
    """Whether an ambiguous ``MVA`` column holds monetary amounts rather than VAT codes."""
    saw_numeric = False
    saw_amount_marker = False
    checked = 0
    for row in data_rows:
        if checked >= 200:
            break
        raw = _cell(row, col_idx)
        if not raw or raw in {"-", "\u2013", "\u2014"}:
            continue
        checked += 1
        if "%" in raw:
            return False
        parsed = parse_amount(raw)
        if parsed is None:
            return False
        saw_numeric = True
        if (
            parsed < ZERO
            or parsed != int(parsed)
            or str(int(parsed)) not in STANDARD_SAFT_VAT_CODES
        ):
            saw_amount_marker = True
    return saw_numeric and saw_amount_marker


def detect_journal_columns(
    rows: list[list[str]] | tuple[tuple[str, ...], ...],
) -> JournalColumnMap | None:
    """Scan the first 15 rows for a General Ledger / Bilagsjournal header row."""
    banner_text = " ".join(" ".join(r) for r in rows[:6]).lower()
    vendor_hint: str | None = None
    if "xero" in banner_text or "account transactions" in banner_text:
        vendor_hint = "Xero"
    elif "quickbooks" in banner_text or "transaction detail by account" in banner_text:
        vendor_hint = "QuickBooks"
    elif "poweroffice" in banner_text:
        vendor_hint = "PowerOffice Go"
    elif "fiken" in banner_text:
        vendor_hint = "Fiken"
    elif "conta" in banner_text:
        vendor_hint = "Conta"
    elif "visma" in banner_text:
        vendor_hint = "Visma"
    elif "luca" in banner_text:
        vendor_hint = "Luca Regnskap"

    for row_idx, row in enumerate(rows[:15]):
        names = [normalize_header(c) for c in row]
        acct = _find_col(names, _ACCOUNT_COLS)
        dt = _find_col(names, _DATE_COLS)
        if acct is None or dt is None:
            continue
        debit = _find_col(names, _DEBIT_COLS, exclude={acct, dt})
        credit = _find_col(names, _CREDIT_COLS, exclude={acct, dt})
        amount = (
            None
            if (debit is not None and credit is not None)
            else _find_col(names, _AMOUNT_COLS, exclude={acct, dt})
        )
        if amount is None and not (debit is not None and credit is not None):
            continue
        voucher = _find_col(names, _VOUCHER_COLS, exclude={acct, dt})
        # Detect Xero/QuickBooks signature columns too.
        if vendor_hint is None:
            name_set = set(names)
            if {"source_type", "account_code"} <= name_set or {
                "account_code",
                "reference",
                "debit",
                "credit",
            } <= name_set:
                vendor_hint = "Xero"
            elif {"transaction_type", "memo_description"} <= name_set or {
                "transaction_type",
                "split",
            } <= name_set:
                vendor_hint = "QuickBooks"

        vat_code_col = _find_col(names, _VAT_CODE_COLS)
        vat_amount_col = _find_col(names, _VAT_AMOUNT_COLS)
        if (
            vat_code_col is not None
            and vat_amount_col is None
            and names[vat_code_col] == "mva"
            and _looks_like_amount_column(rows[row_idx + 1 :], vat_code_col)
        ):
            vat_amount_col = vat_code_col
            vat_code_col = None

        return JournalColumnMap(
            header_row_index=row_idx,
            account=acct,
            date=dt,
            voucher=voucher,
            account_name=_find_col(names, _ACCOUNT_NAME_COLS, exclude={acct}),
            debit=debit,
            credit=credit,
            amount=amount,
            description=_find_col(names, _DESC_COLS),
            vat_code=vat_code_col,
            vat_amount=vat_amount_col,
            cust_no=_find_col(names, _CUST_NO_COLS),
            cust_name=_find_col(names, _CUST_NAME_COLS),
            supp_no=_find_col(names, _SUPP_NO_COLS),
            supp_name=_find_col(names, _SUPP_NAME_COLS),
            contact=_find_col(names, _CONTACT_COLS),
            cust_org=_find_col(names, _CUST_ORG_COLS),
            supp_org=_find_col(names, _SUPP_ORG_COLS),
            dept=_find_col(names, _DEPT_COLS),
            proj=_find_col(names, _PROJ_COLS),
            currency=_find_col(names, _CURR_COLS),
            currency_amount=_find_col(names, _CURR_AMT_COLS),
            voucher_type=_find_col(names, _VOUCHER_TYPE_COLS),
            year_col=_find_col(names, _YEAR_COLS),
            vendor_hint=vendor_hint,
        )
    return None


def _cell(row: list[str] | tuple[str, ...], col: int | None) -> str:
    return row[col].strip() if col is not None and col < len(row) else ""


def _parse_optional_saldobalanse_sheet(sheet: XlsxSheet) -> dict[str, tuple[str, Decimal, Decimal]]:
    """Extract ``{account: (name, opening, closing)}`` from a companion trial-balance sheet."""

    def _is_debit_col(name: str) -> bool:
        return "debet" in name or "debit" in name

    def _is_credit_col(name: str) -> bool:
        return "kredit" in name or "credit" in name

    for idx, row in enumerate(sheet.rows[:15]):
        names = [normalize_header(c) for c in row]
        acct_col = _find_col(names, _ACCOUNT_COLS)
        if acct_col is None:
            continue
        name_col = _find_col(
            names, _ACCOUNT_NAME_COLS | frozenset({"navn", "beskrivelse"}), exclude={acct_col}
        )
        ib_candidates = [
            i
            for i, n in enumerate(names)
            if i != acct_col
            and ("inngaende" in n or n == "ib" or n.startswith("ib_") or "opening" in n)
        ]
        ub_candidates = [
            i
            for i, n in enumerate(names)
            if i != acct_col
            and (
                "utgaende" in n
                or n == "ub"
                or n.startswith("ub_")
                or "closing" in n
                or "ending" in n
            )
        ]
        ib_debit_col = next((i for i in ib_candidates if _is_debit_col(names[i])), None)
        ib_credit_col = next((i for i in ib_candidates if _is_credit_col(names[i])), None)
        ib_col = next(
            (
                i
                for i in ib_candidates
                if not _is_debit_col(names[i]) and not _is_credit_col(names[i])
            ),
            ib_candidates[0]
            if (ib_candidates and (ib_debit_col is None or ib_credit_col is None))
            else None,
        )
        ub_debit_col = next((i for i in ub_candidates if _is_debit_col(names[i])), None)
        ub_credit_col = next((i for i in ub_candidates if _is_credit_col(names[i])), None)
        ub_col = next(
            (
                i
                for i in ub_candidates
                if not _is_debit_col(names[i]) and not _is_credit_col(names[i])
            ),
            ub_candidates[0]
            if (ub_candidates and (ub_debit_col is None or ub_credit_col is None))
            else None,
        )
        has_ib = (ib_debit_col is not None and ib_credit_col is not None) or ib_col is not None
        has_ub = (ub_debit_col is not None and ub_credit_col is not None) or ub_col is not None
        if not has_ib and not has_ub:
            continue
        found: dict[str, tuple[str, Decimal, Decimal]] = {}
        for data_row in sheet.rows[idx + 1 :]:
            raw_acct = _cell(data_row, acct_col)
            acct = normalize_account_id(raw_acct)
            if not acct or not _ACCOUNT_NUMBER_RE.match(acct):
                continue
            if ib_debit_col is not None and ib_credit_col is not None:
                ib_d = parse_amount(_cell(data_row, ib_debit_col)) or ZERO
                ib_c = parse_amount(_cell(data_row, ib_credit_col)) or ZERO
                ib: Decimal | None = ib_d - ib_c
            else:
                ib = parse_amount(_cell(data_row, ib_col)) if ib_col is not None else None
            if ub_debit_col is not None and ub_credit_col is not None:
                ub_d = parse_amount(_cell(data_row, ub_debit_col)) or ZERO
                ub_c = parse_amount(_cell(data_row, ub_credit_col)) or ZERO
                ub: Decimal | None = ub_d - ub_c
            else:
                ub = parse_amount(_cell(data_row, ub_col)) if ub_col is not None else None
            acct_name = _cell(data_row, name_col) or raw_acct.partition(" ")[2].strip()
            found[acct] = (
                acct_name or f"Konto {acct}",
                ib.quantize(ORE) if ib is not None else ZERO,
                ub.quantize(ORE) if ub is not None else ZERO,
            )
        if found:
            return found
    return {}


def _row_amount(row: list[str] | tuple[str, ...], col_map: JournalColumnMap) -> Decimal | None:
    if col_map.debit is not None and col_map.credit is not None:
        raw_d = _cell(row, col_map.debit)
        raw_c = _cell(row, col_map.credit)
        if not raw_d and not raw_c:
            return None
        d_parsed = parse_amount(raw_d) if raw_d else None
        c_parsed = parse_amount(raw_c) if raw_c else None
        if d_parsed is None and c_parsed is None:
            return None
        if raw_d and d_parsed is None and raw_d not in {"-", "\u2013", "\u2014"}:
            return None
        if raw_c and c_parsed is None and raw_c not in {"-", "\u2013", "\u2014"}:
            return None
        return ((d_parsed or ZERO) - (c_parsed or ZERO)).quantize(ORE)
    parsed_amt = parse_amount(_cell(row, col_map.amount))
    return parsed_amt.quantize(ORE) if parsed_amt is not None else None


def has_parseable_journal_rows(
    rows: list[list[str]] | tuple[tuple[str, ...], ...],
    col_map: JournalColumnMap,
    *,
    max_scan: int = 500,
) -> bool:
    """Return True when ``rows`` contains at least one valid GL voucher line for ``col_map``.

    Prevents non-GL spreadsheets or empty template tabs (for example bank exports
    or summary sheets that happen to carry ``Dato``, ``Konto``, and ``Beløp``
    headers without four-digit NS 4102 accounts) from being accepted as ledger
    imports only to fail during background parsing.
    """
    prefer_day_first = col_map.vendor_hint != "QuickBooks"
    section_acct: str | None = None
    start = col_map.header_row_index + 1
    for row in rows[start : start + max_scan]:
        desc = _cell(row, col_map.description)
        if desc.lower().startswith(_SKIP_DESC_PREFIXES):
            section_acct = None
            continue
        raw_acct = _cell(row, col_map.account)
        if raw_acct:
            acct = normalize_account_id(raw_acct)
            if not acct or not _ACCOUNT_NUMBER_RE.match(acct):
                section_acct = None
                continue
        else:
            acct = section_acct or ""
            if not acct:
                continue
        parsed_date = parse_date(_cell(row, col_map.date), prefer_day_first=prefer_day_first)
        amt = _row_amount(row, col_map)
        if raw_acct and parsed_date is None and (amt is None or amt == ZERO):
            section_acct = acct
            continue
        if raw_acct:
            section_acct = None
        voucher_no = _cell(row, col_map.voucher)
        if not voucher_no and desc.lower().startswith(
            ("inngående saldo", "inngaende saldo", "opening balance")
        ):
            continue
        if parsed_date is not None and amt is not None and amt != ZERO:
            return True
    return False


def pick_journal_sheet(sheets: list[XlsxSheet]) -> tuple[XlsxSheet, JournalColumnMap] | None:
    """Select the primary General Ledger / Bilagsjournal sheet from an Excel workbook."""
    # Prefer sheets whose name hints at journal/hovedbok first, and require at
    # least one valid GL voucher row so empty or summary tabs are skipped.
    ordered = sorted(
        sheets,
        key=lambda s: 0 if any(k in s.name.lower() for k in _JOURNAL_SHEET_KEYWORDS) else 1,
    )
    for sheet in ordered:
        col_map = detect_journal_columns(sheet.rows)
        if col_map is not None and has_parseable_journal_rows(sheet.rows, col_map):
            return sheet, col_map
    return None


def parse_tabular_journal(
    raw: bytes,
    *,
    company_orgnr: str,
    company_name: str,
    software: str | None = None,
) -> list[SaftEntries]:
    """Parse a CSV or ``.xlsx`` General Ledger / Bilagsjournal into ``SaftEntries`` per year."""
    companion_saldo: dict[str, tuple[str, Decimal, Decimal]] = {}
    if is_xlsx(raw):
        sheets = read_xlsx(raw)
        picked = pick_journal_sheet(sheets)
        if picked is None:
            raise InvalidSaftFileError(
                "fant ingen hovedbok eller bilagsjournal i Excel-filen (mangler kolonnene dato, "
                "konto og debet/kredit eller beløp)"
            )
        journal_sheet, col_map = picked
        rows: list[list[str]] | tuple[tuple[str, ...], ...] = journal_sheet.rows
        for sheet in sheets:
            if sheet is journal_sheet:
                continue
            if any(k in sheet.name.lower() for k in _SALDO_SHEET_KEYWORDS):
                companion_saldo = _parse_optional_saldobalanse_sheet(sheet)
                if companion_saldo:
                    break
        version_label = "Excel-Journal"
    else:
        rows = parse_csv_matrix(raw)
        detected_map = detect_journal_columns(rows)
        if detected_map is None:
            raise InvalidSaftFileError(
                "fant ikke kolonnene for hovedbok/bilagsjournal i filen (trenger dato, konto og "
                "debet/kredit eller beløp)"
            )
        col_map = detected_map
        version_label = "CSV-Journal"

    prefer_day_first = col_map.vendor_hint != "QuickBooks"
    resolved_software = software or col_map.vendor_hint or "Regneark"

    by_year_vouchers: dict[int, dict[str, list[_PendingLine]]] = defaultdict(
        lambda: defaultdict(list)
    )
    by_year_accounts: dict[int, dict[str, str]] = defaultdict(dict)
    by_year_ib: dict[int, dict[str, tuple[date, Decimal]]] = defaultdict(dict)
    by_year_parties: dict[int, dict[tuple[PartyKind, str], PartyRecord]] = defaultdict(dict)
    by_year_analysis: dict[int, dict[tuple[str, str], AnalysisRecord]] = defaultdict(dict)
    by_year_dates: dict[int, list[date]] = defaultdict(list)

    section_acct: str | None = None
    section_acct_name = ""
    for row in rows[col_map.header_row_index + 1 :]:
        desc = _cell(row, col_map.description)
        if desc.lower().startswith(_SKIP_DESC_PREFIXES):
            section_acct = None
            section_acct_name = ""
            continue
        raw_acct = _cell(row, col_map.account)
        if raw_acct:
            acct = normalize_account_id(raw_acct)
            if not acct or not _ACCOUNT_NUMBER_RE.match(acct):
                section_acct = None
                section_acct_name = ""
                continue
            acct_name = _cell(row, col_map.account_name) or " ".join(raw_acct.split()[1:]).strip()
        else:
            if not section_acct:
                continue
            acct = section_acct
            acct_name = _cell(row, col_map.account_name) or section_acct_name
        raw_date = _cell(row, col_map.date)
        parsed_date = parse_date(raw_date, prefer_day_first=prefer_day_first)

        amt_opt = _row_amount(row, col_map)
        if raw_acct and parsed_date is None and (amt_opt is None or amt_opt == ZERO):
            # Section-grouped Hovedbok header row (e.g. "1920 Bankinnskudd" on its own row
            # above transaction rows whose Account cell is left blank).
            section_acct = acct
            section_acct_name = acct_name
            continue
        if raw_acct:
            section_acct = None
            section_acct_name = ""
        if amt_opt is None:
            continue
        amt = amt_opt

        voucher_no = _cell(row, col_map.voucher)

        # Capture explicit opening balance rows ("Inngående saldo" / "Opening Balance").
        # Monthly hovedbok exports repeat a running "Inngående saldo" on the 1st of
        # every month; keep only the earliest date per (year, account) so monthly
        # rows are never summed up to 12x.
        if not voucher_no and desc.lower().startswith(
            ("inngående saldo", "inngaende saldo", "opening balance")
        ):
            if parsed_date is not None:
                prev_ib = by_year_ib[parsed_date.year].get(acct)
                if prev_ib is None or parsed_date < prev_ib[0]:
                    by_year_ib[parsed_date.year][acct] = (parsed_date, amt)
                elif parsed_date == prev_ib[0]:
                    by_year_ib[parsed_date.year][acct] = (parsed_date, prev_ib[1] + amt)
                if acct_name:
                    by_year_accounts[parsed_date.year].setdefault(acct, acct_name)
            continue

        if parsed_date is None or amt == ZERO:
            continue

        raw_yr = _cell(row, col_map.year_col)
        candidate_yr = (
            int(raw_yr)
            if raw_yr.isascii() and raw_yr.isdigit() and len(raw_yr) == 4
            else parsed_date.year
        )
        entry_year = candidate_yr if 1900 <= candidate_yr <= 2100 else parsed_date.year
        by_year_dates[entry_year].append(parsed_date)
        if acct_name:
            by_year_accounts[entry_year].setdefault(acct, acct_name)
        else:
            by_year_accounts[entry_year].setdefault(acct, f"Konto {acct}")

        # Group key: explicit voucher number, else (date + description) when voucher col absent.
        v_key = voucher_no or f"{parsed_date.isoformat()}-{desc[:40]}"

        # Party resolution
        party_kind: PartyKind | None = None
        party_id: str | None = None
        c_no = _cell(row, col_map.cust_no)
        c_name = _cell(row, col_map.cust_name)
        s_no = _cell(row, col_map.supp_no)
        s_name = _cell(row, col_map.supp_name)
        contact = _cell(row, col_map.contact)
        if c_no or c_name:
            party_kind = "kunde"
            party_id = c_no or c_name[:32]
            by_year_parties[entry_year].setdefault(
                ("kunde", party_id),
                PartyRecord(
                    kind="kunde",
                    party_id=party_id,
                    name=c_name or party_id,
                    orgnr=clean_orgnr(_cell(row, col_map.cust_org)),
                    address_line=None,
                    postal_code=None,
                    city=None,
                ),
            )
        elif s_no or s_name:
            party_kind = "leverandor"
            party_id = s_no or s_name[:32]
            by_year_parties[entry_year].setdefault(
                ("leverandor", party_id),
                PartyRecord(
                    kind="leverandor",
                    party_id=party_id,
                    name=s_name or party_id,
                    orgnr=clean_orgnr(_cell(row, col_map.supp_org)),
                    address_line=None,
                    postal_code=None,
                    city=None,
                ),
            )
        elif contact and acct[:4] in {"1500", "2400"}:
            party_kind = "kunde" if acct[:4] == "1500" else "leverandor"
            party_id = contact[:32]
            by_year_parties[entry_year].setdefault(
                (party_kind, party_id),
                PartyRecord(
                    kind=party_kind,
                    party_id=party_id,
                    name=contact,
                    orgnr=None,
                    address_line=None,
                    postal_code=None,
                    city=None,
                ),
            )

        # Dimensions
        dims: list[SourceAnalysis] = []
        dept = _cell(row, col_map.dept)
        proj = _cell(row, col_map.proj)
        if dept:
            by_year_analysis[entry_year].setdefault(
                ("A", dept), AnalysisRecord("A", "Avdeling", dept, dept)
            )
            dims.append(SourceAnalysis("A", dept, abs(amt)))
        if proj:
            by_year_analysis[entry_year].setdefault(
                ("P", proj), AnalysisRecord("P", "Prosjekt", proj, proj)
            )
            dims.append(SourceAnalysis("P", proj, abs(amt)))

        by_year_vouchers[entry_year][v_key].append(
            _PendingLine(
                on=parsed_date,
                acct=acct,
                amt=amt,
                desc=desc or acct_name or f"Bilag {v_key}",
                vat_code=resolve_tabular_vat_code(
                    _cell(row, col_map.vat_code), account_number=acct, amount=amt
                ),
                vat_amt=parse_amount(_cell(row, col_map.vat_amount)),
                party_kind=party_kind,
                party_id=party_id,
                currency=_cell(row, col_map.currency).upper(),
                currency_amount=parse_amount(_cell(row, col_map.currency_amount)),
                voucher_type=_cell(row, col_map.voucher_type) or None,
                dims=tuple(dims),
            )
        )

    if not by_year_vouchers:
        raise InvalidSaftFileError("fant ingen gyldige bilagslinjer i filen")

    results: list[SaftEntries] = []
    sorted_years = sorted(by_year_vouchers)
    for yr in sorted_years:
        movements: dict[str, Decimal] = defaultdict(lambda: ZERO)
        transactions: list[SourceTransaction] = []
        vouchers_dict = by_year_vouchers[yr]

        for seq, (v_key, v_lines) in enumerate(
            sorted(
                vouchers_dict.items(),
                key=lambda kv: (min(item.on for item in kv[1]), kv[0].zfill(12)),
            ),
            start=1,
        ):
            tx_date = min(item.on for item in v_lines)
            has_vat_line = any(item.acct[:3] in _VAT_ACCOUNT_PREFIXES for item in v_lines)
            tx_desc = v_lines[0].desc
            v_type = v_lines[0].voucher_type
            source_lines: list[SourceLine] = []

            for idx, item in enumerate(v_lines, start=1):
                line_acct = item.acct
                line_amt = item.amt
                line_date = item.on
                movements[line_acct] += line_amt

                taxes: tuple[SourceTax, ...] = ()
                mva_code = item.vat_code
                is_border_vat = mva_code in _BORDER_VAT_CODES
                if line_acct[:3] not in _VAT_ACCOUNT_PREFIXES or is_border_vat:
                    vat_amt = item.vat_amt.quantize(ORE) if item.vat_amt is not None else ZERO
                    if (not mva_code or mva_code == "0") and vat_amt != ZERO:
                        inferred = infer_vat_code_from_rate(
                            account_number=line_acct, amount=line_amt, vat_amount=vat_amt
                        )
                        if inferred is not None:
                            mva_code = inferred[0]
                            is_border_vat = mva_code in _BORDER_VAT_CODES
                    if mva_code and mva_code != "0":
                        pct = vat_rate_for_code(mva_code)
                        if (
                            vat_amt != ZERO
                            or has_vat_line
                            or pct == ZERO
                            or is_border_vat
                            or mva_code in _REVERSE_CHARGE_VAT_CODES
                        ):
                            if is_border_vat:
                                # Border VAT (14/15): the line itself IS the tax, not a net base.
                                vat_abs = abs(vat_amt) if vat_amt != ZERO else abs(line_amt)
                                tax_base = (
                                    (vat_abs * Decimal("100") / pct).quantize(ORE)
                                    if pct > ZERO
                                    else abs(line_amt)
                                )
                            else:
                                vat_abs = (
                                    abs(vat_amt)
                                    if vat_amt != ZERO
                                    else (abs(line_amt) * pct / Decimal("100")).quantize(ORE)
                                )
                                tax_base = abs(line_amt)
                            on_debit = line_amt > ZERO
                            taxes = (
                                SourceTax(
                                    code=mva_code,
                                    percentage=pct,
                                    base=tax_base,
                                    debit_tax=vat_abs if on_debit else ZERO,
                                    credit_tax=ZERO if on_debit else vat_abs,
                                ),
                            )

                curr = item.currency
                foreign = bool(curr and curr != "NOK" and len(curr) == 3)
                curr_amt = (
                    abs(item.currency_amount.quantize(ORE))
                    if foreign and item.currency_amount is not None
                    else None
                )
                raw_exch = (
                    abs(line_amt) / curr_amt
                    if foreign and curr_amt is not None and ZERO not in (curr_amt, line_amt)
                    else None
                )
                exch = (
                    raw_exch.quantize(Decimal("0.000001"))
                    if raw_exch is not None and ZERO < raw_exch < Decimal("10000000000")
                    else None
                )

                source_lines.append(
                    SourceLine(
                        record_id=f"{seq}-{idx}"[:18],
                        account_id=line_acct,
                        description=item.desc[:255],
                        amount=line_amt,
                        on=line_date,
                        party_kind=item.party_kind,
                        party_id=item.party_id,
                        taxes=taxes,
                        currency_code=curr if foreign else None,
                        currency_amount=curr_amt,
                        exchange_rate=exch,
                        analysis=item.dims,
                    )
                )

            # Use short clean transaction_id (voucher number when explicit, else sequential).
            clean_vid = v_key if col_map.voucher is not None else str(seq)
            transactions.append(
                SourceTransaction(
                    transaction_id=clean_vid[:35],
                    period_year=yr,
                    on=tx_date,
                    posted_on=tx_date,
                    description=tx_desc[:255],
                    voucher_type=str(v_type) if v_type else None,
                    lines=tuple(source_lines),
                )
            )

        acct_names = dict(by_year_accounts.get(yr, {}))
        opening_map = {acct: amt for acct, (_, amt) in by_year_ib.get(yr, {}).items()}
        closing_map: dict[str, Decimal] = {}
        if companion_saldo and len(sorted_years) == 1:
            for acct, (name, ib, ub) in companion_saldo.items():
                acct_names.setdefault(acct, name)
                opening_map.setdefault(acct, ib)
                closing_map[acct] = ub

        all_accts = sorted(set(acct_names) | set(opening_map) | set(closing_map) | set(movements))
        source_accounts = tuple(
            SourceAccount(
                account_id=acct,
                description=acct_names.get(acct, f"Konto {acct}"),
                grouping_category=None,
                grouping_code=None,
                opening=opening_map.get(acct, ZERO),
                closing=closing_map.get(
                    acct, opening_map.get(acct, ZERO) + movements.get(acct, ZERO)
                ),
            )
            for acct in all_accts
        )

        end_date = (
            date(yr, 12, 31)
            if yr < oslo_today().year or not by_year_dates.get(yr)
            else max(by_year_dates[yr])
        )
        balances = SaftBalances(
            audit_file_version=version_label,
            software=resolved_software,
            software_id=resolved_software,
            orgnr=company_orgnr,
            company_name=company_name,
            start=date(yr, 1, 1),
            end=end_date,
            bank_accounts=(),
            accounts=source_accounts,
            parties=(),
            register=tuple(by_year_parties.get(yr, {}).values()),
            tax_codes={},
            analysis=tuple(by_year_analysis.get(yr, {}).values()),
        )
        results.append(SaftEntries(balances=balances, transactions=tuple(transactions)))
    return results


__all__ = [
    "JournalColumnMap",
    "detect_journal_columns",
    "has_parseable_journal_rows",
    "parse_tabular_journal",
    "pick_journal_sheet",
]
