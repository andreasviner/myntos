"""Saldobalanse CSV/TSV parser for prior-year annual accounts import."""

from __future__ import annotations

import csv
import io
import re
from decimal import Decimal

from myntos.aarsregnskap.compute import LedgerAccountBalance
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.domain.arsoppgjor.saldobalanse import parse_amount as _parse_saldo_amount
from myntos.domain.ledger.models import AccountType

from .types import (
    ZERO,
    ImportedAarsregnskapPrior,
    _balances_to_overrides,
)

_ACC_PREFIX_RE = re.compile(r"^([0-9]{4})(?:[\s\-\.]|$)")
_ACC_RANGE_RE = re.compile(r"^[0-9]{4}\s*[-\u2013]\s*[0-9]{4}\b")
_SUMMARY_WORD_RE = re.compile(r"\b(?:sum|delsum|subtotal|total|totalt)\b", re.IGNORECASE)
_UB_WORD_RE = re.compile(r"\bub\b", re.IGNORECASE)
_DEBIT_HEADERS = frozenset(
    {
        "debet",
        "debit",
        "ub debet",
        "debet ub",
        "utgående debet",
        "utgaende debet",
        "utgaaende debet",
        "sluttsaldo debet",
        "closing debit",
    }
)
_CREDIT_HEADERS = frozenset(
    {
        "kredit",
        "credit",
        "ub kredit",
        "kredit ub",
        "utgående kredit",
        "utgaende kredit",
        "utgaaende kredit",
        "sluttsaldo kredit",
        "closing credit",
    }
)


def _parse_csv_amount(raw: str) -> Decimal | None:
    """Parse Norwegian/accounting CSV amounts, including ``(1 234,56)`` and ``1 234,56-``."""
    if not raw or not raw.strip():
        return None
    try:
        return _parse_saldo_amount(raw)
    except ValueError:
        return None


def _match_csv_account(raw_acc: str) -> int | None:
    """Match a genuine 4-digit NS 4102 account prefix, rejecting subtotal and range rows."""
    cleaned = raw_acc.strip()
    if not cleaned or _SUMMARY_WORD_RE.search(cleaned) or _ACC_RANGE_RE.match(cleaned):
        return None
    match = _ACC_PREFIX_RE.match(cleaned)
    if match is None:
        return None
    num = int(match.group(1))
    return num if 1000 <= num <= 8999 else None


def _decode_text(raw: bytes) -> str:
    if b"\x00" in raw:
        raise InvalidAarsregnskapDataError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses."
        )
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            raise InvalidAarsregnskapDataError(
                "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses."
            )
        return text
    raise InvalidAarsregnskapDataError("Kunne ikke lese tegnsettet i CSV-filen.")


def _parse_saldobalanse_csv(
    raw: bytes,
    *,
    for_year: int,
    account_mapping: dict[str, str] | None,
) -> ImportedAarsregnskapPrior:
    text = _decode_text(raw)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise InvalidAarsregnskapDataError("CSV-filen inneholder for få rader til en saldobalanse.")

    # Auto-detect delimiter from the header/first rows.
    sample = "\n".join(lines[:10])
    delimiter = ";"
    if sample.count(";") >= sample.count(",") and sample.count(";") >= sample.count("\t"):
        delimiter = ";"
    elif sample.count("\t") > sample.count(","):
        delimiter = "\t"
    else:
        delimiter = ","

    try:
        reader = [
            row
            for row in csv.reader(io.StringIO(text), delimiter=delimiter)
            if any(cell.strip() for cell in row)
        ]
    except csv.Error as err:
        raise InvalidAarsregnskapDataError(
            "CSV-filen er skadet eller har ugyldige anførselstegn."
        ) from err
    if not reader:
        raise InvalidAarsregnskapDataError("Tom CSV-fil.")

    # Locate header row (prefer the first row with both an account column and a
    # balance / debit+credit column so report banner rows like "Nr;Saldobalanse"
    # do not shadow the real table header).
    header_idx: int | None = None
    acc_col: int | None = None
    name_col: int | None = None
    bal_col: int | None = None
    bal_col_is_ub = False
    debit_col: int | None = None
    debit_col_is_ub = False
    credit_col: int | None = None
    credit_col_is_ub = False
    fallback_header: tuple[int, int, int | None] | None = None

    for idx, row in enumerate(reader[:15]):
        norm = [c.strip().lower().lstrip("\ufeff") for c in row]
        row_acc: int | None = None
        for ci, col in enumerate(norm):
            if col in (
                "konto",
                "kontonr",
                "kontonummer",
                "account",
                "account_number",
                "accountno",
                "nr",
            ) or col.startswith("kontonr"):
                row_acc = ci
                break
        if row_acc is None:
            continue
        row_name: int | None = None
        row_bal: int | None = None
        row_bal_is_ub = False
        row_debit: int | None = None
        row_debit_is_ub = False
        row_credit: int | None = None
        row_credit_is_ub = False
        for ci, col in enumerate(norm):
            if ci == row_acc:
                continue
            if row_name is None and any(
                k in col for k in ("kontonavn", "navn", "beskrivelse", "description", "name")
            ):
                row_name = ci
                continue
            # Match debit/credit columns BEFORE bal_col so "UB Debet" / "UB Kredit"
            # are never hijacked as a single balance column.
            if col in _DEBIT_HEADERS:
                is_ub_debit = any(
                    tok in col
                    for tok in (
                        "ub",
                        "utgående",
                        "utgaende",
                        "utgaaende",
                        "sluttsaldo",
                        "closing",
                    )
                )
                if row_debit is None or (is_ub_debit and not row_debit_is_ub):
                    row_debit = ci
                    row_debit_is_ub = is_ub_debit
                continue
            if col in _CREDIT_HEADERS:
                is_ub_credit = any(
                    tok in col
                    for tok in (
                        "ub",
                        "utgående",
                        "utgaende",
                        "utgaaende",
                        "sluttsaldo",
                        "closing",
                    )
                )
                if row_credit is None or (is_ub_credit and not row_credit_is_ub):
                    row_credit = ci
                    row_credit_is_ub = is_ub_credit
                continue
            if any(k in col for k in ("debet", "debit", "kredit", "credit")):
                continue
            if col.startswith(("ib", "inngående", "inngaende", "inngaaende", "opening")):
                continue
            is_ub_balance = bool(_UB_WORD_RE.search(col)) or any(
                p in col for p in ("utgående", "utgaende", "utgaaende", "closing", "sluttsaldo")
            )
            is_generic_balance = "saldobalanse" not in col and any(
                k in col for k in ("saldo", "beløp", "belop", "netto", "endring")
            )
            if (is_ub_balance or is_generic_balance) and (
                row_bal is None or (is_ub_balance and not row_bal_is_ub)
            ):
                row_bal = ci
                row_bal_is_ub = is_ub_balance

        has_amount_cols = row_bal is not None or (row_debit is not None and row_credit is not None)
        if has_amount_cols:
            header_idx = idx
            acc_col = row_acc
            name_col = row_name
            bal_col = row_bal
            bal_col_is_ub = row_bal_is_ub
            debit_col = row_debit
            debit_col_is_ub = row_debit_is_ub
            credit_col = row_credit
            credit_col_is_ub = row_credit_is_ub
            break
        if fallback_header is None:
            fallback_header = (idx, row_acc, row_name)

    if header_idx is None and fallback_header is not None:
        header_idx, acc_col, name_col = fallback_header

    if header_idx is None or acc_col is None:
        # Fallback: assume no header if first column starts with 4 digits.
        first_row = reader[0]
        if len(first_row) >= 2 and _match_csv_account(first_row[0]) is not None:
            header_idx = -1
            acc_col = 0
            if len(first_row) >= 3 and _parse_csv_amount(first_row[-1]) is not None:
                name_col = 1
                bal_col = len(first_row) - 1
            else:
                bal_col = 1
        else:
            raise InvalidAarsregnskapDataError(
                "Fant ikke kolonner for kontonummer og utgående saldo i CSV-filen. "
                "Forventet kolonneoverskrifter som «Konto» og «UB» / «Saldo»."
            )

    if bal_col is None and (debit_col is None or credit_col is None):
        raise InvalidAarsregnskapDataError(
            "Fant ikke saldokolonne (f.eks. «UB», «Utgående saldo», «Saldo», eller «Debet» + "
            "«Kredit») i CSV-filen."
        )

    dc_is_ub = (
        debit_col is not None and credit_col is not None and debit_col_is_ub and credit_col_is_ub
    )
    use_dc = (
        debit_col is not None
        and credit_col is not None
        and (bal_col is None or (dc_is_ub and not bal_col_is_ub))
    )

    movements: list[LedgerAccountBalance] = []
    balance_rows: list[LedgerAccountBalance] = []
    for row in reader[header_idx + 1 :]:
        if acc_col >= len(row):
            continue
        raw_acc = row[acc_col].strip()
        num = _match_csv_account(raw_acc)
        if num is None:
            continue
        acc_str = str(num)
        desc = row[name_col].strip() if name_col is not None and name_col < len(row) else acc_str
        if _SUMMARY_WORD_RE.match(desc):
            continue

        net: Decimal | None = None
        if use_dc:
            assert debit_col is not None and credit_col is not None  # noqa: S101
            d_val = _parse_csv_amount(row[debit_col]) if debit_col < len(row) else ZERO
            c_val = _parse_csv_amount(row[credit_col]) if credit_col < len(row) else ZERO
            net = (d_val or ZERO) - (c_val or ZERO)
        elif bal_col is not None and bal_col < len(row):
            net = _parse_csv_amount(row[bal_col])

        if net is None or net == ZERO:
            continue

        if num >= 3000:
            acc_type = (
                AccountType.INNTEKT
                if (3000 <= num <= 3999 or 8000 <= num <= 8099)
                else AccountType.KOSTNAD
            )
            movements.append(
                LedgerAccountBalance(
                    account_number=acc_str,
                    description=desc,
                    account_type=acc_type,
                    net=net,
                )
            )
        else:
            if 1000 <= num <= 1999:
                acc_type = AccountType.EIENDEL
            elif 2000 <= num <= 2099:
                acc_type = AccountType.EGENKAPITAL
            else:
                acc_type = AccountType.GJELD
            balance_rows.append(
                LedgerAccountBalance(
                    account_number=acc_str,
                    description=desc,
                    account_type=acc_type,
                    net=net,
                )
            )

    if not movements and not balance_rows:
        raise InvalidAarsregnskapDataError(
            "Fant ingen gyldige NS 4102-kontolinjer (1000-8999) med beløp i CSV-filen."
        )

    # Detect whether the trial balance is pre-closing (1000-2999 don't balance alone,
    # whereas 1000-8999 do) vs post-closing (1000-2999 balance on their own).
    bal_sum = sum((r.net for r in balance_rows), ZERO)
    all_sum = bal_sum + sum((r.net for r in movements), ZERO)
    if abs(bal_sum) > Decimal("1") and abs(all_sum) < abs(bal_sum):
        cumulative = [*balance_rows, *movements]
    else:
        cumulative = balance_rows

    overrides = _balances_to_overrides(movements, cumulative, account_mapping=account_mapping)
    notes = [
        f"Importerte {len(movements) + len(balance_rows)} kontolinjer fra saldobalanse (CSV) "
        "og mappet dem til Brønnøysund-linjer (RR-0002-U)."
    ]
    return ImportedAarsregnskapPrior(
        source="saldobalanse_csv",
        source_year=for_year - 1,
        prior_year_overrides=overrides,
        notes=notes,
        lines_imported=len(overrides),
    )
