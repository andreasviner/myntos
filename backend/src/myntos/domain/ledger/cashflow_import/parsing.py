"""Spreadsheet/CSV parsing and category/VAT resolution for cash-flow bulk import."""

from __future__ import annotations

import csv
import io
import itertools
import re
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal

from myntos.core.brand import brand_name
from myntos.domain.ledger import cashflow, kontoplan, posting, vatstatus
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES, CashFlowDirection, CashFlowType
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    NO_VAT_CODE,
    PRIVATE_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import InvalidCashFlowImportError
from myntos.domain.ledger.models import AccountType, Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.mva.codes import CodeKind, kind_of
from myntos.domain.skatt_ekstra._common import decode_csv_bytes, detect_csv_delimiter
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import normalize_header, parse_amount, parse_date
from myntos.saft.xlsx_reader import is_xlsx, read_xlsx

from .constants import (
    _BANK_METHOD_TOKENS,
    _BARE_PERCENT_RE,
    _CASH_METHOD_TOKENS,
    _CATEGORY_ALIASES,
    _CREDIT_CARD_METHOD_TOKENS,
    _EXPECTED_HEADERS,
    _FOUR_DIGIT_ACCOUNT_RE,
    _INN_TOKENS,
    _LEADING_CODE_RE,
    _MAX_AMOUNT,
    _PREFERRED_SHEET_KEYWORDS,
    _REFERENCE_SHEET_NAMES,
    _TRAILING_ACCOUNT_PARENS_RE,
    _UT_TOKENS,
    MAX_IMPORT_COLS,
    MAX_IMPORT_ROWS,
    MAX_IMPORT_SCANNED_ROWS,
    _fold,
    category_label_for_language,
)
from .types import CashFlowImportRowInput, _RowCandidate


def _extract_from_row_iter(
    row_iter: Iterable[Sequence[str]],
) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Stream header discovery and bounded row extraction without materializing huge sheets."""
    numbered = enumerate(row_iter, start=1)
    # Skip any leading blank rows (bounded by MAX_IMPORT_SCANNED_ROWS so blank-line
    # floods cannot spin CPU), then inspect a 15-row window starting from the first
    # non-blank row so instruction banners (rows 1-2 of the downloadable template)
    # after any number of leading blanks are skipped while preserving exact 1-based
    # spreadsheet row numbers.
    head_rows: list[tuple[int, list[str]]] = []
    found_first_non_blank = False
    for row_no, row in numbered:
        if row_no > MAX_IMPORT_SCANNED_ROWS:
            raise InvalidCashFlowImportError(
                f"Filen har flere enn {MAX_IMPORT_SCANNED_ROWS} rader, som er over grensen på "
                f"{MAX_IMPORT_ROWS} rader per opplasting. Del filen opp og last inn i flere "
                "omganger."
            )
        trimmed = list(row[:MAX_IMPORT_COLS])
        if not found_first_non_blank:
            if any(cell.strip() for cell in trimmed):
                found_first_non_blank = True
                head_rows.append((row_no, trimmed))
        else:
            head_rows.append((row_no, trimmed))
            if len(head_rows) >= 15:
                break
    if not head_rows:
        raise InvalidCashFlowImportError("Filen er tom")

    header_idx: int | None = None
    best_hits = 0
    for idx, (_row_no, row) in enumerate(head_rows):
        norm = {normalize_header(cell) for cell in row if cell.strip()}
        hits = len(norm & _EXPECTED_HEADERS)
        if hits > best_hits:
            best_hits = hits
            header_idx = idx
    if header_idx is None or best_hits < 2:
        raise InvalidCashFlowImportError(
            "Fant ikke kolonneoverskriftene (Dato, Retning, Kategori, Beløp inkl. mva). "
            "Bruk importmalen uten å endre kolonneoverskriftene i rad 3."
        )

    headers = [normalize_header(cell) for cell in head_rows[header_idx][1]]
    parsed_rows: list[tuple[int, dict[str, str]]] = []
    remaining = itertools.chain(
        head_rows[header_idx + 1 :],
        ((row_no, list(r[:MAX_IMPORT_COLS])) for row_no, r in numbered),
    )
    for row_no, raw_row in remaining:
        if row_no > MAX_IMPORT_SCANNED_ROWS:
            raise InvalidCashFlowImportError(
                f"Filen har flere enn {MAX_IMPORT_SCANNED_ROWS} rader, som er over grensen på "
                f"{MAX_IMPORT_ROWS} rader per opplasting. Del filen opp og last inn i flere "
                "omganger."
            )
        if not any(cell.strip() for cell in raw_row):
            continue
        row_dict: dict[str, str] = {}
        for col_idx, key in enumerate(headers):
            if not key:
                continue
            val = raw_row[col_idx].strip() if col_idx < len(raw_row) else ""
            if key not in row_dict or not row_dict[key]:
                row_dict[key] = val
        if any(row_dict.values()):
            if len(parsed_rows) >= MAX_IMPORT_ROWS:
                raise InvalidCashFlowImportError(
                    f"Filen har flere enn {MAX_IMPORT_ROWS} rader, som er over grensen på "
                    f"{MAX_IMPORT_ROWS} rader per opplasting. Del filen opp og last inn i flere "
                    "omganger."
                )
            parsed_rows.append((row_no, row_dict))

    return [h for h in headers if h], parsed_rows


def _detect_cashflow_csv_delimiter(text: str) -> str:
    """Detect ``;``, ``\\t``, or ``,`` by matching expected cash-flow headers first.

    ``detect_csv_delimiter`` probes the first non-empty line that contains any
    delimiter character, so a 1-column prose banner with a comma (including our
    own template banner pasted without trailing semicolons) misidentifies ``,``
    on a semicolon-delimited CSV and fails header discovery. Probing the same
    15-row window after leading blanks against ``_EXPECTED_HEADERS`` resolves
    banner-prefixed Norwegian/English CSVs unambiguously.
    """
    sample_lines: list[str] = []
    found_non_blank = False
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line_no > MAX_IMPORT_SCANNED_ROWS:
            break
        if not found_non_blank:
            if line.strip():
                found_non_blank = True
                sample_lines.append(line)
        else:
            sample_lines.append(line)
            if len(sample_lines) >= 15:
                break

    if sample_lines:
        sample_text = "\n".join(sample_lines)
        best_delim: str | None = None
        best_hits = 0
        for candidate in (";", "\t", ","):
            try:
                rows = list(csv.reader(io.StringIO(sample_text), delimiter=candidate))
            except csv.Error:
                continue
            for row in rows:
                norm = {normalize_header(cell) for cell in row[:MAX_IMPORT_COLS] if cell.strip()}
                hits = len(norm & _EXPECTED_HEADERS)
                if hits > best_hits:
                    best_hits = hits
                    best_delim = candidate
        if best_delim is not None and best_hits >= 2:
            return best_delim

    return detect_csv_delimiter(text)


def _extract_rows_with_numbers(raw: bytes) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Parse ``.xlsx`` or ``.csv`` into headers and ``(excel_row_no, row_dict)`` pairs."""
    if is_xlsx(raw):
        try:
            sheets = read_xlsx(raw)
        except InvalidSaftFileError as err:
            raise InvalidCashFlowImportError(str(err)) from err
        if not sheets:
            raise InvalidCashFlowImportError("Excel-filen inneholder ingen ark")

        def _sheet_rank(name: str) -> tuple[int, int]:
            low = name.strip().lower()
            if any(kw in low for kw in _PREFERRED_SHEET_KEYWORDS):
                return (0, 0)
            if low in _REFERENCE_SHEET_NAMES:
                return (2, 0)
            return (1, 0)

        chosen = min(sheets, key=lambda s: _sheet_rank(s.name))
        return _extract_from_row_iter(chosen.rows)

    if b"\x00" in raw:
        raise InvalidCashFlowImportError(
            "Filen inneholder ugyldige binærtegn (NUL) og kan ikke leses som CSV"
        )
    text = decode_csv_bytes(raw)
    if "\x00" in text:
        raise InvalidCashFlowImportError(
            "Filen inneholder ugyldige binærtegn (NUL) og kan ikke leses som CSV"
        )
    delimiter = _detect_cashflow_csv_delimiter(text)
    try:
        return _extract_from_row_iter(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as err:
        raise InvalidCashFlowImportError(f"Ugyldig CSV-fil: {err}") from err


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val is not None and val.strip():
            return val.strip()
    return ""


def _parse_direction(raw: str) -> tuple[CashFlowDirection | None, str | None]:
    cleaned = raw.strip()
    if not cleaned:
        return None, None
    key = _fold(cleaned)
    if key in _INN_TOKENS:
        return CashFlowDirection.INN, None
    if key in _UT_TOKENS:
        return CashFlowDirection.UT, None
    return None, f"ugyldig retning {cleaned!r} (bruk Inn eller Ut)"


def _parse_payment_method(raw: str) -> tuple[PaymentMethod, str | None]:
    cleaned = raw.strip()
    if not cleaned:
        return PaymentMethod.BANK, None
    key = _fold(cleaned)
    if key in _CASH_METHOD_TOKENS:
        return PaymentMethod.KONTANT, None
    if key in _CREDIT_CARD_METHOD_TOKENS:
        return PaymentMethod.KREDITTKORT, None
    if key in _BANK_METHOD_TOKENS:
        return PaymentMethod.BANK, None
    return (
        PaymentMethod.BANK,
        f"ugyldig betalingsmåte {cleaned!r} (bruk Bankkonto, Kredittkort eller Kontant)",
    )


def _validate_ore_decimal(
    value: Decimal,
    *,
    allow_zero: bool,
    allow_negative: bool,
) -> Decimal | None:
    """Validate a finite Decimal in whole øre without calling ``normalize()``.

    Checking ``is_finite()`` and ``adjusted()`` before ``quantize_money``
    prevents ``decimal.Overflow`` / ``InvalidOperation`` on huge-exponent
    inputs (``1e1000000``, ``0e1000000``), and comparing ``value == quantized``
    rejects >28-digit sub-øre values that ``Decimal.normalize()`` would
    silently round in Python's default 28-digit context.
    """
    if not value.is_finite():
        return None
    if abs(value.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
        return None
    if abs(value) > _MAX_AMOUNT:
        return None
    if not allow_negative and value < ZERO:
        return None
    if not allow_zero and value == ZERO:
        return None
    quantized = quantize_money(value)
    if value != quantized:
        return None
    return ZERO if quantized == ZERO else quantized


_NOK_ONLY_CHARS_RE = re.compile(r"^[0-9\s\u00a0\u2009\u202f.,+\-\u2212()]+$")


def _parse_money(raw: str) -> Decimal | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    cleaned = re.sub(r"(?<![A-Za-z])(?:NOK|kr\.?)(?![A-Za-z])", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip()
    # Cash-flow bulk import posts strictly in NOK. Reject any remaining currency
    # codes or symbols (e.g. USD, EUR, GBP, SEK, DKK, $, €, £) before calling
    # parse_amount, which otherwise strips foreign currencies for multi-program
    # accounting exports and would silently book foreign face amounts 1:1 as NOK.
    if not cleaned or _NOK_ONLY_CHARS_RE.fullmatch(cleaned) is None:
        return None
    parsed = parse_amount(cleaned)
    if parsed is None:
        return None
    return _validate_ore_decimal(parsed, allow_zero=True, allow_negative=True)


def _resolve_category(
    raw_category: str,
    raw_account: str,
    *,
    direction: CashFlowDirection | None,
    registered: bool,
    active_types: Sequence[CashFlowType],
    all_segment_types: Sequence[CashFlowType],
    active_account_types: dict[str, AccountType],
    segments: frozenset[str],
    organisation_form: str | None = None,
    raw_vat: str = "",
    company: Company | None = None,
    occurred_on: date | None = None,
) -> tuple[CashFlowType | None, str | None, str | None]:
    """Resolve ``(entry_type, account_override, error_message)`` for one row."""
    by_code = {t.code: t for t in active_types}
    all_by_code = {t.code: t for t in all_segment_types}

    def _check_entry(entry: CashFlowType) -> tuple[CashFlowType | None, str | None]:
        if entry.segment is not None and entry.segment not in segments:
            return None, f"kategorien «{entry.label}» krever tillegget «{entry.segment}»"
        if (
            entry.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
            and not cashflow.allows_private_withdrawal(organisation_form)
        ):
            return None, cashflow.private_withdrawal_refusal_message(organisation_form)
        if not registered and entry.code in vatstatus.REGISTERED_ONLY_TYPES:
            if entry.books_as is CashFlowDirection.INN:
                return (
                    None,
                    f"selskapet er ikke mva-registrert på denne datoen, så «{entry.label}» kan "
                    "ikke brukes. Velg «Salg uten mva» i stedet.",
                )
            return (
                None,
                f"selskapet er ikke mva-registrert på denne datoen, så «{entry.label}» kan ikke "
                "brukes. Før hele beløpet inkludert mva som varekjøp eller vanlig kostnad med "
                "mva-kode 0.",
            )
        if entry.code not in by_code:
            return (
                None,
                f"kontoen for kategorien «{entry.label}» ({entry.account_number}) er deaktivert",
            )
        if direction is not None and entry.direction is not direction:
            expected = "Inn" if entry.direction is CashFlowDirection.INN else "Ut"
            got = "Inn" if direction is CashFlowDirection.INN else "Ut"
            return (
                None,
                f"kategorien «{entry.label}» gjelder «{expected}», "
                f"men retningen på raden er «{got}»",
            )
        return entry, None

    def _match_text(text: str) -> tuple[CashFlowType | None, str | None, str | None]:
        cleaned = text.strip()
        if not cleaned:
            return None, None, None
        folded = _fold(cleaned)
        without_parens = _fold(_TRAILING_ACCOUNT_PARENS_RE.sub("", cleaned))

        # 1. Exact category code
        if folded in CASH_FLOW_TYPES:
            entry, err = _check_entry(CASH_FLOW_TYPES[folded])
            return entry, None, err

        # 2. Exact Norwegian or English label (with or without trailing "(6810)").
        # Check the full catalogue (active segments first, then add-ons) so a
        # non-farm company typing "Melkeoppgjør" gets the specific add-on hint
        # from _check_entry instead of a generic unknown-category error.
        seen_label_codes: set[str] = set()
        label_search_pool: list[CashFlowType] = []
        for entry in (*all_segment_types, *CASH_FLOW_TYPES.values()):
            if entry.code not in seen_label_codes:
                seen_label_codes.add(entry.code)
                label_search_pool.append(entry)
        for candidate in (folded, without_parens):
            for entry in label_search_pool:
                if (
                    _fold(entry.label) == candidate
                    or _fold(category_label_for_language(entry, "en")) == candidate
                ):
                    checked, err = _check_entry(entry)
                    return checked, None, err

        # 3. Plain-language shorthand aliases (respecting VAT registration for "salg")
        alias_code = _CATEGORY_ALIASES.get(without_parens) or _CATEGORY_ALIASES.get(folded)
        if alias_code is not None:
            if alias_code == "salg_hoy_sats" and not registered:
                alias_code = "salg_utenfor_loven"
            alias_entry = all_by_code.get(alias_code) or CASH_FLOW_TYPES.get(alias_code)
            if alias_entry is not None:
                checked, err = _check_entry(alias_entry)
                return checked, None, err

        # 4. 4-digit NS 4102 account number (disambiguated by direction when shared)
        acct_match = _FOUR_DIGIT_ACCOUNT_RE.match(cleaned)
        if acct_match is not None:
            acct_no = acct_match.group(1)
            if acct_no == PRIVATE_ACCOUNT and not cashflow.allows_private_withdrawal(
                organisation_form
            ):
                return None, None, cashflow.private_withdrawal_refusal_message(organisation_form)
            matching_types = [
                t for t in active_types if t.account_number == acct_no and not t.is_refund
            ]
            if direction is not None:
                dir_matches = [t for t in matching_types if t.direction is direction]
                if dir_matches:
                    return dir_matches[0], None, None
            if len(matching_types) == 1:
                checked, err = _check_entry(matching_types[0])
                return checked, None, err
            if len(matching_types) > 1:
                return (
                    None,
                    None,
                    f"konto {acct_no} kan gjelde både Inn og Ut; oppgi retning på raden",
                )
            # Custom or secondary active account of a compatible AccountType
            acct_type = active_account_types.get(acct_no)
            if acct_type is not None and acct_no not in kontoplan.LOCKED_ACCOUNTS:
                fallback_code: str | None = None
                if acct_type is AccountType.KOSTNAD and direction in (None, CashFlowDirection.UT):
                    fallback_code = "annen_kostnad"
                elif acct_type is AccountType.INNTEKT and direction in (
                    None,
                    CashFlowDirection.INN,
                ):
                    fallback_code = "annen_inntekt"
                if fallback_code is not None and fallback_code in by_code:
                    return by_code[fallback_code], acct_no, None
            return None, None, f"konto {acct_no} kan ikke brukes direkte i Inn og ut"

        return None, None, f"ukjent kategori {cleaned!r} (velg en kategori fra arket «Kategorier»)"

    entry_type: CashFlowType | None = None
    acct_override: str | None = None
    if raw_category:
        entry_type, acct_override, err = _match_text(raw_category)
        if err is not None:
            return None, None, err
    elif raw_account:
        entry_type, acct_override, err = _match_text(raw_account)
        if err is not None:
            return None, None, err
    else:
        return None, None, "kategori mangler"

    assert entry_type is not None  # noqa: S101 - checked above

    # Optional explicit Account column override when Category was also given.
    if raw_category and raw_account:
        acct_match = _FOUR_DIGIT_ACCOUNT_RE.match(raw_account)
        if acct_match is None:
            return None, None, f"ugyldig kontonummer {raw_account!r}"
        chosen_acct = acct_match.group(1)
        if chosen_acct == entry_type.account_number:
            acct_override = None
        else:
            if (
                cashflow.is_subledger_settlement(entry_type)
                or entry_type.account_number == INPUT_VAT_ACCOUNT
            ):
                return (
                    None,
                    None,
                    f"«{entry_type.label}» føres alltid på konto {entry_type.account_number}",
                )
            if (
                chosen_acct == INPUT_VAT_ACCOUNT
                and raw_vat
                and company is not None
                and occurred_on is not None
            ):
                # Reviewed-row round-trip: preview reports 2710 for vat-only
                # codes (14/15) even on a purchase category such as varekjop,
                # because record_cash_flow books the whole amount to 2710.
                # Accept 2710 here only when raw_vat resolves to a valid
                # vat-only code; keep refusing 2710 for every other code.
                vat_code, vat_err = _resolve_tax_code(
                    raw_vat,
                    company=company,
                    occurred_on=occurred_on,
                    entry_type=entry_type,
                )
                seed_vat = TAX_CODES_BY_CODE.get(vat_code) if vat_code is not None else None
                if vat_err is None and seed_vat is not None and seed_vat.vat_only:
                    return entry_type, None, None
            if chosen_acct in kontoplan.LOCKED_ACCOUNTS:
                return None, None, f"konto {chosen_acct} er reservert av {brand_name()}"
            chosen_type = active_account_types.get(chosen_acct)
            base_type = active_account_types.get(entry_type.account_number)
            if chosen_type is None:
                return None, None, f"konto {chosen_acct} finnes ikke eller er deaktivert"
            if base_type is not None and chosen_type is not base_type:
                return (
                    None,
                    None,
                    f"konto {chosen_acct} har en annen kontotype enn "
                    f"kategorien «{entry_type.label}»",
                )
            acct_override = chosen_acct

    return entry_type, acct_override, None


def _resolve_tax_code(
    raw_vat: str,
    *,
    company: Company,
    occurred_on: date,
    entry_type: CashFlowType,
) -> tuple[str | None, str | None]:
    """Resolve and validate a row's SAF-T VAT code against company status and trade side."""
    registered = vatstatus.registered_on(company, occurred_on)
    allowed = vatstatus.allowed_tax_codes_on(company, occurred_on)

    cleaned = raw_vat.strip()
    if not cleaned:
        default_code = vatstatus.default_tax_code(entry_type.default_tax_code, registered)
        return default_code, None

    folded = _fold(cleaned)
    code: str | None = None
    is_vat_only_type = entry_type.account_number == INPUT_VAT_ACCOUNT

    is_bare_percent = _BARE_PERCENT_RE.match(cleaned) is not None
    if folded in {"0", "0%", "0,0%", "0.0%", "ingen", "uten", "none", "no vat", "fri", "unntatt"}:
        code = NO_VAT_CODE
    elif is_bare_percent or folded == "25":
        # Map explicit bare percentage rates (and "25", which is not a SAF-T code)
        # onto the right side of the trade (books_as), or to border-VAT codes 14/15
        # for mva_innforsel / refusjon_mva_innforsel. Invalid bare percentages such
        # as "5 %" or "1 %" must never fall through to SAF-T code lookup, while
        # plain "15" and "12" resolve via TAX_CODES_BY_CODE below.
        pct = folded.rstrip("%").replace(",", ".").strip()
        if is_vat_only_type:
            if pct in {"25", "25.0", "25.00"}:
                code = "14"
            elif pct in {"15", "15.0", "15.00"}:
                code = "15"
        elif pct in {"25", "25.0", "25.00"}:
            code = "3" if entry_type.books_as is CashFlowDirection.INN else "1"
        elif pct in {"15", "15.0", "15.00"}:
            code = "31" if entry_type.books_as is CashFlowDirection.INN else "11"
        elif pct in {"12", "12.0", "12.00"}:
            code = "33" if entry_type.books_as is CashFlowDirection.INN else "13"
        elif pct in {"0", "0.0", "0.00"}:
            code = NO_VAT_CODE

    if code is None and not is_bare_percent:
        lead = _LEADING_CODE_RE.match(cleaned)
        if lead is not None and lead.group(1) in TAX_CODES_BY_CODE:
            code = lead.group(1)

    if code is None or code not in TAX_CODES_BY_CODE:
        return None, f"ugyldig mva-kode {cleaned!r} (se arket «MVA-koder»)"

    if is_vat_only_type and not TAX_CODES_BY_CODE[code].vat_only:
        return (
            None,
            "mva betalt ved innførsel (tollpass) føres alltid med mva-kode 14 (25 %) "
            "eller 15 (15 %)",
        )

    if cashflow.is_subledger_settlement(entry_type) and code != NO_VAT_CODE:
        return (
            None,
            "oppgjør mot kundefordringer (1500) eller leverandørgjeld (2400) føres alltid "
            "uten mva (kode 0), fordi mva allerede er ført på fakturaen",
        )

    if allowed is not None and code not in allowed:
        return (
            None,
            f"mva-kode {code} kan ikke brukes når selskapet ikke er mva-registrert på denne datoen "
            "(bruk kode 0)",
        )

    code_kind = kind_of(code)
    if code_kind is not None:
        if entry_type.books_as is CashFlowDirection.INN and code_kind is not CodeKind.UTGAAENDE:
            return (
                None,
                f"mva-kode {code} gjelder kjøp, ikke salg (bruk f.eks. 3, 31, 33, 6 eller 0)",
            )
        if entry_type.books_as is CashFlowDirection.UT and code_kind is CodeKind.UTGAAENDE:
            return (
                None,
                f"mva-kode {code} gjelder salg, ikke kjøp (bruk f.eks. 1, 11, 13 eller 0)",
            )

    return code, None


def _candidate_from_spreadsheet_row(row_no: int, row: dict[str, str]) -> _RowCandidate:
    raw_date = _pick(
        row,
        "dato",
        "date",
        "betalingsdato",
        "bilagsdato",
        "transaksjonsdato",
        "payment_date",
        "occurred_on",
    )
    raw_direction = _pick(row, "retning", "direction", "inn_ut", "inn_eller_ut", "in_out")
    raw_category = _pick(
        row,
        "kategori",
        "category",
        "hva_gjaldt_det",
        "typekode",
        "type_code",
        "utgiftstype",
        "inntektstype",
        "type",
    )
    raw_account = _pick(
        row, "konto", "kontonr", "kontonummer", "account", "account_number", "account_no"
    )
    raw_desc = _pick(row, "beskrivelse", "description", "tekst", "forklaring", "notat", "memo")
    raw_gross = _pick(
        row,
        "belop_inkl_mva",
        "amount_incl_vat",
        "belop",
        "amount",
        "sum",
        "total",
        "brutto",
        "gross",
        "gross_amount",
    )
    raw_net = _pick(row, "belop_eks_mva", "netto", "net", "net_amount")
    raw_vat = _pick(row, "mva_kode", "vat_code", "mva", "vat", "mva_sats", "tax_code")
    raw_vat_amount = _pick(
        row,
        "mva_belop",
        "mva_belop_valgfritt",
        "vat_amount",
        "vat_amount_optional",
        "mva_kr",
        "vat_kr",
        "mva_sum",
        "vat_sum",
        "merverdiavgift",
    )
    raw_party = _pick(
        row,
        "motpart",
        "counterparty",
        "kunde_leverandor",
        "kunde",
        "leverandor",
        "customer",
        "supplier",
        "vendor",
        "party",
    )
    raw_orgnr = _pick(row, "orgnr", "org_nr", "organisasjonsnummer")
    raw_method = _pick(row, "betalt_via", "payment_method", "betalingsmate", "konto_kasse")

    occurred_on = parse_date(raw_date)
    date_error: str | None = None
    if occurred_on is None:
        date_error = (
            "dato mangler"
            if not raw_date
            else f"ugyldig dato {raw_date!r} (bruk ÅÅÅÅ-MM-DD eller DD.MM.ÅÅÅÅ)"
        )

    direction, dir_err = _parse_direction(raw_direction)
    payment_method, method_err = _parse_payment_method(raw_method)

    gross_input: Decimal | None = None
    net_input: Decimal | None = None
    amount_error: str | None = None
    if raw_gross:
        parsed_gross = _parse_money(raw_gross)
        if parsed_gross is None or parsed_gross == ZERO:
            amount_error = (
                f"ugyldig beløp {raw_gross!r} (må være et tall over 0 med høyst to desimaler)"
            )
        elif parsed_gross < ZERO:
            if direction is CashFlowDirection.INN:
                amount_error = (
                    "negativt beløp kan ikke kombineres med retning «Inn» "
                    "(skriv positivt beløp og velg riktig kategori)"
                )
            else:
                direction = CashFlowDirection.UT
                gross_input = abs(parsed_gross)
        else:
            gross_input = parsed_gross
    elif raw_net:
        parsed_net = _parse_money(raw_net)
        if parsed_net is None or parsed_net == ZERO:
            amount_error = f"ugyldig nettobeløp {raw_net!r}"
        elif parsed_net < ZERO:
            if direction is CashFlowDirection.INN:
                amount_error = "negativt beløp kan ikke kombineres med retning «Inn»"
            else:
                direction = CashFlowDirection.UT
                net_input = abs(parsed_net)
        else:
            net_input = parsed_net
    else:
        amount_error = "beløp mangler"

    explicit_vat_input: Decimal | None = None
    explicit_vat_error: str | None = None
    if raw_vat_amount:
        parsed_vat_amt = _parse_money(raw_vat_amount)
        if parsed_vat_amt is None or parsed_vat_amt < ZERO:
            explicit_vat_error = (
                f"ugyldig mva-beløp {raw_vat_amount!r} "
                "(må være et tall på 0 eller mer med høyst to desimaler)"
            )
        else:
            explicit_vat_input = parsed_vat_amt

    return _RowCandidate(
        row_number=row_no,
        occurred_on=occurred_on,
        date_error=date_error,
        direction=direction,
        direction_error=dir_err,
        payment_method=payment_method,
        method_error=method_err,
        raw_category=raw_category,
        raw_account=raw_account,
        raw_desc=raw_desc,
        gross_input=gross_input,
        net_input=net_input,
        amount_error=amount_error,
        raw_vat=raw_vat,
        explicit_vat_input=explicit_vat_input,
        explicit_vat_error=explicit_vat_error,
        raw_party=raw_party,
        raw_orgnr=raw_orgnr,
    )


def _candidate_from_input(item: CashFlowImportRowInput) -> _RowCandidate:
    date_error = "dato mangler" if item.occurred_on is None else None
    gross_input: Decimal | None = None
    amount_error: str | None = None
    if item.gross_amount is None:
        amount_error = "beløp mangler"
    else:
        validated_gross = _validate_ore_decimal(
            item.gross_amount, allow_zero=False, allow_negative=False
        )
        if validated_gross is None:
            amount_error = (
                f"ugyldig beløp {item.gross_amount!r} "
                "(må være et tall over 0 med høyst to desimaler)"
            )
        else:
            gross_input = validated_gross

    explicit_vat_input: Decimal | None = None
    explicit_vat_error: str | None = None
    if item.explicit_vat_amount is not None:
        validated_vat = _validate_ore_decimal(
            item.explicit_vat_amount, allow_zero=True, allow_negative=False
        )
        if validated_vat is None:
            explicit_vat_error = (
                f"ugyldig mva-beløp {item.explicit_vat_amount!r} "
                "(må være et tall på 0 eller mer med høyst to desimaler)"
            )
        else:
            explicit_vat_input = validated_vat

    return _RowCandidate(
        row_number=item.row_number,
        occurred_on=item.occurred_on,
        date_error=date_error,
        direction=item.direction,
        direction_error=None,
        payment_method=item.payment_method,
        method_error=None,
        raw_category=(item.type_code or "").strip(),
        raw_account=(item.account_number or "").strip(),
        raw_desc=(item.description or "").strip(),
        gross_input=gross_input,
        net_input=None,
        amount_error=amount_error,
        raw_vat=(item.tax_code or "").strip(),
        explicit_vat_input=explicit_vat_input,
        explicit_vat_error=explicit_vat_error,
        raw_party=(item.party_name or "").strip(),
        raw_orgnr=(item.orgnr or "").strip(),
    )
