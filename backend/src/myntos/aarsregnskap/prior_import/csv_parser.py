"""Saldobalanse CSV/TSV parser for prior-year annual accounts import."""

from __future__ import annotations

import csv
import io
from decimal import Decimal

from myntos.aarsregnskap.compute import LedgerAccountBalance, _account_int
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.domain.ledger.models import AccountType

from .types import (
    ZERO,
    ImportedAarsregnskapPrior,
    _balances_to_overrides,
    _parse_amount,
)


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
        reader = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as err:
        raise InvalidAarsregnskapDataError(
            "CSV-filen er skadet eller har ugyldige anførselstegn."
        ) from err
    if not reader:
        raise InvalidAarsregnskapDataError("Tom CSV-fil.")

    # Locate header row (first row containing something like "konto").
    header_idx: int | None = None
    acc_col: int | None = None
    name_col: int | None = None
    bal_col: int | None = None
    debit_col: int | None = None
    credit_col: int | None = None

    for idx, row in enumerate(reader[:15]):
        norm = [c.strip().lower().lstrip("\ufeff") for c in row]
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
                acc_col = ci
                header_idx = idx
                break
        if header_idx is not None:
            for ci, col in enumerate(norm):
                if ci == acc_col:
                    continue
                if name_col is None and any(
                    k in col for k in ("kontonavn", "navn", "beskrivelse", "description", "name")
                ):
                    name_col = ci
                if (
                    any(
                        k in col
                        for k in (
                            "ub",
                            "utgående",
                            "utgaaende",
                            "sluttsaldo",
                            "closing",
                            "saldo",
                            "beløp",
                            "belop",
                            "netto",
                            "endring",
                        )
                    )
                    and (
                        bal_col is None
                        or any(
                            p in col
                            for p in ("ub", "utgående", "utgaaende", "closing", "sluttsaldo")
                        )
                    )
                    and not col.startswith(("ib", "inngående", "inngaaende", "opening"))
                ):
                    bal_col = ci
                if debit_col is None and col in ("debet", "debit", "ub debet", "debet ub"):
                    debit_col = ci
                if credit_col is None and col in ("kredit", "credit", "ub kredit", "kredit ub"):
                    credit_col = ci
            break

    if header_idx is None or acc_col is None:
        # Fallback: assume no header if first column starts with 4 digits.
        first_row = reader[0]
        if len(first_row) >= 2 and _account_int(first_row[0]) is not None:
            header_idx = -1
            acc_col = 0
            if len(first_row) >= 3 and _parse_amount(first_row[-1]) is not None:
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

    movements: list[LedgerAccountBalance] = []
    balance_rows: list[LedgerAccountBalance] = []
    for row in reader[header_idx + 1 :]:
        if acc_col >= len(row):
            continue
        raw_acc = row[acc_col].strip()
        num = _account_int(raw_acc)
        if num is None or num < 1000 or num > 8999:
            continue
        acc_str = str(num)
        desc = row[name_col].strip() if name_col is not None and name_col < len(row) else acc_str

        net: Decimal | None = None
        if bal_col is not None and bal_col < len(row):
            net = _parse_amount(row[bal_col])
        elif debit_col is not None and credit_col is not None:
            d_val = _parse_amount(row[debit_col]) if debit_col < len(row) else ZERO
            c_val = _parse_amount(row[credit_col]) if credit_col < len(row) else ZERO
            net = (d_val or ZERO) - (c_val or ZERO)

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
