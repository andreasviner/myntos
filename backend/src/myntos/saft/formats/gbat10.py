"""Norwegian GBAT10 journal export parser (Mamut, Visma, Tripletex, Duett, Systima, Agro).

GBAT10 is the classic Norwegian semicolon-separated voucher batch format
originating in Mamut Business Software and still exported/imported by Visma
Business/Global, Tripletex, Duett, Systima, Agro Økonomi, and Matrix.

Every record line begins with ``GBAT10`` (no header row):
  0: ``GBAT10``
  1: Bilagsnummer (voucher number; groups rows into one voucher)
  2: Bilagsdato (``YYYYMMDD`` or ``YYYY-MM-DD`` or ``DD.MM.YYYY``)
  3: Bilagsart / Bilagstype
  4: Periode (month 1-12)
  5: Regnskapsår (year, e.g. 2026)
  6: Kontonummer (NS 4102 account)
  7: Mva-kode
  8: Beløp (signed: positive = debit, negative = credit)
  9: Kundenummer
  10: Leverandørnummer
  11: Kontakt / Navn
  12-16: Adresse, Postnr, Poststed, ...
  17: Forfallsdato
  18: Fakturanummer
  19: KID / Referanse
  20: Tekst / Beskrivelse
  21+: Optional extended columns (Avdeling, Prosjekt, Valuta, Beløp valuta)

Lines are grouped by ``(year, voucher_no)`` and converted into
:class:`~myntos.saft.reader.SaftEntries` per financial year.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal

from myntos.core.clock import oslo_today
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import (
    MAX_CSV_ROWS,
    ORE,
    ZERO,
    decode_text_bytes,
    normalize_account_id,
    parse_amount,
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

_VAT_ACCOUNT_PREFIXES = ("270", "271", "272", "273", "274")
_BORDER_VAT_CODES = frozenset({"14", "15"})
_REVERSE_CHARGE_VAT_CODES = frozenset({"81", "82", "83", "84", "86", "87", "88", "89", "91", "92"})


def is_gbat10(raw: bytes) -> bool:
    """Whether ``raw`` is a Norwegian GBAT10 voucher batch file."""
    head = raw[:4096]
    if b"\x00" in head or head.startswith((b"%PDF", b"PK\x03\x04", b"<")):
        return False
    text = decode_text_bytes(head)
    first_non_empty = next((line.strip() for line in text.splitlines() if line.strip()), "")
    upper = first_non_empty.upper()
    return upper.startswith(("GBAT10;", "GBAT10\t", '"GBAT10";'))


def _cell(row: list[str], index: int) -> str:
    return row[index].strip() if index < len(row) else ""


def parse_gbat10(
    raw: bytes,
    *,
    company_orgnr: str,
    company_name: str,
    software: str | None = None,
) -> list[SaftEntries]:
    """Parse a GBAT10 file into one :class:`~myntos.saft.reader.SaftEntries` per year."""
    if b"\x00" in raw:
        raise InvalidSaftFileError(
            "GBAT10-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    if not is_gbat10(raw):
        raise InvalidSaftFileError("filen er ikke en gyldig GBAT10-fil (må begynne med GBAT10;)")
    text = decode_text_bytes(raw)
    if "\x00" in text:
        raise InvalidSaftFileError(
            "GBAT10-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = "\t" if first_line.upper().startswith("GBAT10\t") else ";"
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)

    by_year_vouchers: dict[int, dict[str, list[tuple[int, list[str], date, str, Decimal]]]] = (
        defaultdict(lambda: defaultdict(list))
    )
    by_year_parties: dict[int, dict[tuple[PartyKind, str], PartyRecord]] = defaultdict(dict)
    by_year_accounts: dict[int, set[str]] = defaultdict(set)
    by_year_analysis: dict[int, dict[tuple[str, str], AnalysisRecord]] = defaultdict(dict)

    parsed_rows = 0
    try:
        for line_no, row in enumerate(reader, start=1):
            if not row or not any(cell.strip() for cell in row):
                continue
            marker = _cell(row, 0).upper()
            if marker != "GBAT10":
                continue
            parsed_rows += 1
            if parsed_rows > MAX_CSV_ROWS:
                raise InvalidSaftFileError(
                    f"GBAT10-filen har mer enn {MAX_CSV_ROWS} linjer og kan ikke leses her"
                )
            voucher_no = _cell(row, 1)
            raw_date = _cell(row, 2)
            parsed_date = parse_date(raw_date)
            if parsed_date is None:
                raise InvalidSaftFileError(
                    f"linje {line_no} i GBAT10-filen har ugyldig dato: {raw_date!r}"
                )
            raw_year = _cell(row, 5)
            candidate_year = (
                int(raw_year)
                if raw_year.isascii() and raw_year.isdigit() and len(raw_year) == 4
                else parsed_date.year
            )
            year = candidate_year if 1900 <= candidate_year <= 2100 else parsed_date.year
            account = normalize_account_id(_cell(row, 6))
            if not account:
                raise InvalidSaftFileError(f"linje {line_no} i GBAT10-filen mangler kontonummer")
            raw_amt = _cell(row, 8)
            amt = parse_amount(raw_amt)
            if amt is None:
                raise InvalidSaftFileError(
                    f"linje {line_no} i GBAT10-filen har ugyldig beløp: {raw_amt!r}"
                )
            amt = amt.quantize(ORE)
            v_key = voucher_no or f"L{line_no}"
            by_year_accounts[year].add(account)
            by_year_vouchers[year][v_key].append((line_no, row, parsed_date, account, amt))

            cust_no = _cell(row, 9)
            supp_no = _cell(row, 10)
            contact_name = _cell(row, 11)
            address = _cell(row, 12) or None
            postal = _cell(row, 14) or None
            city = _cell(row, 15) or None
            if cust_no:
                by_year_parties[year].setdefault(
                    ("kunde", cust_no),
                    PartyRecord(
                        kind="kunde",
                        party_id=cust_no,
                        name=contact_name or f"Kunde {cust_no}",
                        orgnr=None,
                        address_line=address,
                        postal_code=postal,
                        city=city,
                    ),
                )
            elif supp_no:
                by_year_parties[year].setdefault(
                    ("leverandor", supp_no),
                    PartyRecord(
                        kind="leverandor",
                        party_id=supp_no,
                        name=contact_name or f"Leverandør {supp_no}",
                        orgnr=None,
                        address_line=address,
                        postal_code=postal,
                        city=city,
                    ),
                )

            # Optional department (col 21) and project (col 22) in extended GBAT10 exports.
            dept = _cell(row, 21)
            proj = _cell(row, 22)
            if dept and dept.upper() not in {"T", "F"}:
                by_year_analysis[year].setdefault(
                    ("A", dept),
                    AnalysisRecord(
                        analysis_type="A",
                        type_description="Avdeling",
                        analysis_id=dept,
                        description=f"Avdeling {dept}",
                    ),
                )
            if proj and proj.upper() not in {"T", "F"}:
                by_year_analysis[year].setdefault(
                    ("P", proj),
                    AnalysisRecord(
                        analysis_type="P",
                        type_description="Prosjekt",
                        analysis_id=proj,
                        description=f"Prosjekt {proj}",
                    ),
                )
    except csv.Error as error:
        raise InvalidSaftFileError(
            "GBAT10-filen er skadet eller har ugyldige anførselstegn"
        ) from error

    if not by_year_vouchers:
        raise InvalidSaftFileError("fant ingen GBAT10-posteringer i filen")

    results: list[SaftEntries] = []
    for year in sorted(by_year_vouchers):
        movements: dict[str, Decimal] = defaultdict(lambda: ZERO)
        transactions: list[SourceTransaction] = []
        dates: list[date] = []

        for v_key, entries in sorted(
            by_year_vouchers[year].items(),
            key=lambda kv: (min(item[2] for item in kv[1]), kv[0].zfill(12)),
        ):
            tx_date = min(item[2] for item in entries)
            dates.append(tx_date)
            # Detect whether this voucher already has explicit VAT postings on 270x/271x.
            has_vat_line = any(item[3][:3] in _VAT_ACCOUNT_PREFIXES for item in entries)
            v_desc = next(
                (
                    _cell(item[1], 20) or _cell(item[1], 11)
                    for item in entries
                    if _cell(item[1], 20)
                ),
                f"Bilag {v_key}",
            )
            v_type = _cell(entries[0][1], 3) or None
            source_lines: list[SourceLine] = []

            for idx, (_, row, line_date, account, amt) in enumerate(entries, start=1):
                movements[account] += amt
                cust_no = _cell(row, 9)
                supp_no = _cell(row, 10)
                party_kind: PartyKind | None = (
                    "kunde" if cust_no else "leverandor" if supp_no else None
                )
                party_id = cust_no or supp_no or None

                mva_code = resolve_tabular_vat_code(
                    _cell(row, 7), account_number=account, amount=amt
                )
                taxes: tuple[SourceTax, ...] = ()
                is_border_vat = mva_code in _BORDER_VAT_CODES
                if (
                    mva_code
                    and mva_code != "0"
                    and (account[:3] not in _VAT_ACCOUNT_PREFIXES or is_border_vat)
                ):
                    pct = vat_rate_for_code(mva_code)
                    # Attach computed VAT when VAT lines exist, code is 0%, border VAT
                    # (14/15), or reverse-charge (81-92, both deductible and non-deductible).
                    if (
                        has_vat_line
                        or pct == ZERO
                        or is_border_vat
                        or mva_code in _REVERSE_CHARGE_VAT_CODES
                    ):
                        if is_border_vat:
                            # Border VAT (14/15): the line itself IS the tax, not a net base.
                            vat_abs = abs(amt)
                            tax_base = (
                                (vat_abs * Decimal("100") / pct).quantize(ORE)
                                if pct > ZERO
                                else abs(amt)
                            )
                        else:
                            vat_abs = (abs(amt) * pct / Decimal("100")).quantize(ORE)
                            tax_base = abs(amt)
                        on_debit = amt > ZERO
                        taxes = (
                            SourceTax(
                                code=mva_code,
                                percentage=pct,
                                base=tax_base,
                                debit_tax=vat_abs if on_debit else ZERO,
                                credit_tax=ZERO if on_debit else vat_abs,
                            ),
                        )

                dims: list[SourceAnalysis] = []
                dept = _cell(row, 21)
                proj = _cell(row, 22)
                if dept and dept.upper() not in {"T", "F"}:
                    dims.append(SourceAnalysis("A", dept, abs(amt)))
                if proj and proj.upper() not in {"T", "F"}:
                    dims.append(SourceAnalysis("P", proj, abs(amt)))

                line_desc = _cell(row, 20) or _cell(row, 18) or _cell(row, 11) or v_desc
                source_lines.append(
                    SourceLine(
                        record_id=f"{v_key}-{idx}"[:18],
                        account_id=account,
                        description=line_desc[:255],
                        amount=amt,
                        on=line_date,
                        party_kind=party_kind,
                        party_id=party_id,
                        taxes=taxes,
                        analysis=tuple(dims),
                    )
                )

            transactions.append(
                SourceTransaction(
                    transaction_id=v_key,
                    period_year=year,
                    on=tx_date,
                    posted_on=tx_date,
                    description=v_desc[:255],
                    voucher_type=v_type,
                    lines=tuple(source_lines),
                )
            )

        accounts = tuple(
            SourceAccount(
                account_id=acct,
                description=f"Konto {acct}",
                grouping_category=None,
                grouping_code=None,
                opening=ZERO,
                closing=movements.get(acct, ZERO),
            )
            for acct in sorted(by_year_accounts[year])
        )
        end_date = date(year, 12, 31) if year < oslo_today().year else max(dates)
        balances = SaftBalances(
            audit_file_version="GBAT10",
            software=software or "GBAT10",
            software_id="GBAT10",
            orgnr=company_orgnr,
            company_name=company_name,
            start=date(year, 1, 1),
            end=end_date,
            bank_accounts=(),
            accounts=accounts,
            parties=(),
            register=tuple(by_year_parties.get(year, {}).values()),
            tax_codes={},
            analysis=tuple(by_year_analysis.get(year, {}).values()),
        )
        results.append(SaftEntries(balances=balances, transactions=tuple(transactions)))
    return results


def sniff_gbat10_years(raw: bytes) -> list[int]:
    """Quick scan of distinct years in a GBAT10 file (for auto-detection)."""
    sample = raw[:65536]
    if b"\x00" in sample:
        return []
    text = decode_text_bytes(sample)
    if "\x00" in text:
        return []
    years: set[int] = set()
    delimiter = "\t" if text.lstrip().upper().startswith("GBAT10\t") else ";"
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            if not row or _cell(row, 0).upper() != "GBAT10":
                continue
            raw_year = _cell(row, 5)
            if raw_year.isascii() and raw_year.isdigit() and len(raw_year) == 4:
                yr_val = int(raw_year)
                if 1900 <= yr_val <= 2100:
                    years.add(yr_val)
            else:
                d = parse_date(_cell(row, 2))
                if d is not None:
                    years.add(d.year)
    except csv.Error:
        return []
    return sorted(years)


__all__ = ["is_gbat10", "parse_gbat10", "sniff_gbat10_years"]
