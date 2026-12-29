"""Tripletex CSV dump parser (``Årsregnskap (YYYY) - Åpent.zip`` and standalone CSVs).

Tripletex offers a second full export beside SAF-T Financial: under
*Regnskap → Årsregnskap* / *Regnskapsrapporter*, downloading the year produces a
Windows-1252 semicolon-separated ZIP archive (e.g.
``Årsregnskap (2026) - Åpent.zip``) containing up to 72 monthly CSV files:

- ``Kontospesifikasjon (hovedbok) - (<Måned> <År>).csv`` (33 columns: every
  voucher line including prior-year vouchers paid in this year, ``Mva-beløp``,
  customer/supplier organisasjonsnummer, avdeling, prosjekt, produkt, currency,
  and monthly ``Inngående saldo`` rows);
- ``Bilagsoversikt (journal) - (<Måned> <År>).csv`` (26 columns: carries
  ``Mva-kode`` and ``Mva Navn``, which Tripletex leaves blank in
  ``Kontospesifikasjon``);
- ``Saldobalanse - (<Måned> <År>).csv`` (5 columns: ``Inngående saldo``,
  ``Endring``, ``Utgående saldo`` per account);
- ``Kundespesifikasjon (reskontro)``, ``Leverandørspesifikasjon (reskontro)``,
  ``Ansattspesifikasjon (reskontro)``.

Cross-joining ``Kontospesifikasjon`` + ``Bilagsoversikt`` + ``Saldobalanse``
reconstructs a complete :class:`~myntos.saft.reader.SaftEntries` per financial
year so the dump runs through Myntos's exact same atomic preview/post pipeline
(:mod:`myntos.saft.move`). Standalone ``Kontospesifikasjon`` or
``Bilagsoversikt`` CSV files are supported the same way.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
import zlib
from collections import defaultdict
from datetime import date
from decimal import Decimal

from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import (
    ORE,
    ZERO,
    clean_orgnr,
    decode_text_bytes,
    detect_delimiter,
    infer_vat_code_from_rate,
    normalize_account_id,
    normalize_header,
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

_NO_MONTHS: dict[str, int] = {
    "januar": 1,
    "februar": 2,
    "mars": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "desember": 12,
}
_FILENAME_MONTH_RE = re.compile(
    r"\(\s*(januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember)"
    r"\s+(20\d{2})\s*\)",
    re.IGNORECASE,
)

_TRIPLETEX_LEDGER_REQUIRED = frozenset({"bilagsnummer", "dato", "kontonummer", "belop"})
_TRIPLETEX_SIGNATURE_EXTRA = frozenset({"bilagsar", "bilagsbeskrivelse", "kontonavn"})
_SALDO_REQUIRED = frozenset({"kontonummer", "inngaende_saldo", "utgaende_saldo"})

# Accounts that hold VAT postings themselves never carry TaxInformation,
# except border-VAT codes 14 and 15 where the entire amount is the tax.
_VAT_ACCOUNT_PREFIXES = ("270", "271", "272", "273", "274")
_BORDER_VAT_CODES = frozenset({"14", "15"})

MAX_ZIP_MEMBERS = 200
MAX_CSV_ROWS = 200_000


def _parse_dict_rows(
    raw: bytes, *, max_rows: int = MAX_CSV_ROWS
) -> tuple[set[str], list[dict[str, str]]]:
    if b"\x00" in raw:
        raise InvalidSaftFileError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    text = decode_text_bytes(raw)
    if "\x00" in text:
        raise InvalidSaftFileError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    delimiter = detect_delimiter(text)
    try:
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        if reader.fieldnames is None:
            return set(), []
        headers = {normalize_header(h) for h in reader.fieldnames if h is not None}
        rows: list[dict[str, str]] = []
        for raw_row in reader:
            norm = {
                normalize_header(k): (v or "").strip() for k, v in raw_row.items() if k is not None
            }
            if any(norm.values()):
                if len(rows) >= max_rows:
                    raise InvalidSaftFileError(
                        f"Tripletex CSV-eksporten inneholder mer enn {MAX_CSV_ROWS} rader "
                        "og ble stoppet"
                    )
                rows.append(norm)
    except csv.Error as error:
        raise InvalidSaftFileError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error
    return headers, rows


_TRIPLETEX_SUBLEDGER_PREFIXES = (
    "kundespesifikasjon",
    "leverandørspesifikasjon",
    "leverandorspesifikasjon",
    "ansattspesifikasjon",
)


def is_tripletex_subledger_filename(name: str) -> bool:
    """Whether ``name`` is a Tripletex subledger report that duplicates primary GL rows."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return base.startswith(_TRIPLETEX_SUBLEDGER_PREFIXES)


def is_tripletex_ledger_csv(raw: bytes) -> bool:
    """Whether ``raw`` is a Tripletex ``Kontospesifikasjon`` or ``Bilagsoversikt`` CSV."""
    sample = raw[:8192]
    if b"\x00" in sample:
        return False
    head = decode_text_bytes(sample)
    first_line = next((line for line in head.splitlines() if line.strip()), "")
    if not first_line or ";" not in first_line:
        return False
    cols = {normalize_header(col) for col in first_line.split(";")}
    return cols >= _TRIPLETEX_LEDGER_REQUIRED and bool(_TRIPLETEX_SIGNATURE_EXTRA & cols)


def is_tripletex_dump_zip(archive: zipfile.ZipFile) -> bool:
    """Whether ``archive`` is a Tripletex ``Årsregnskap`` / report CSV dump ZIP."""
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_MEMBERS:
        return False
    csv_names = [
        info.filename
        for info in infos
        if not info.is_dir()
        and info.filename.lower().endswith(".csv")
        and "__MACOSX/" not in info.filename
    ]
    if not csv_names:
        return False
    lower_names = [name.replace("\\", "/").rsplit("/", 1)[-1].lower() for name in csv_names]
    has_named = any(n.startswith(("kontospesifikasjon", "bilagsoversikt")) for n in lower_names)
    if has_named:
        return True
    # Fall back to sniffing non-subledger CSV members in case the user renamed files.
    for info in infos:
        if info.is_dir() or not info.filename.lower().endswith(".csv"):
            continue
        if "__MACOSX/" in info.filename or info.flag_bits & 0x1:
            continue
        if is_tripletex_subledger_filename(info.filename):
            continue
        try:
            with archive.open(info) as member:
                if is_tripletex_ledger_csv(member.read(8192)):
                    return True
        except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError):
            continue
    return False


def _month_from_name(name: str) -> tuple[int, int] | None:
    match = _FILENAME_MONTH_RE.search(name)
    if match is None:
        return None
    month = _NO_MONTHS.get(match.group(1).lower())
    if month is None:
        return None
    return int(match.group(2)), month


def _is_vat_account(account_id: str) -> bool:
    return account_id[:3] in _VAT_ACCOUNT_PREFIXES


def parse_tripletex_dump(
    files: list[tuple[str, bytes]],
    *,
    company_orgnr: str,
    company_name: str,
) -> list[SaftEntries]:
    """Convert one or more Tripletex dump CSVs (or an unpacked ZIP) into ``SaftEntries`` per year.

    ``files`` is a list of ``(filename, raw_bytes)`` pairs. When a ZIP is
    passed directly, call :func:`parse_tripletex_zip` instead.
    """
    konto_rows: list[tuple[str, dict[str, str]]] = []
    bilag_rows: list[tuple[str, dict[str, str]]] = []
    saldo_files: list[tuple[tuple[int, int] | None, str, list[dict[str, str]]]] = []
    total_rows = 0

    for name, raw in files:
        if not raw.strip():
            continue
        remaining_rows = MAX_CSV_ROWS - total_rows
        if remaining_rows <= 0:
            raise InvalidSaftFileError(
                f"Tripletex CSV-eksporten inneholder mer enn {MAX_CSV_ROWS} rader og ble stoppet"
            )
        headers, rows = _parse_dict_rows(raw, max_rows=remaining_rows)
        total_rows += len(rows)
        if not headers:
            continue
        base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if headers >= _SALDO_REQUIRED and "bilagsnummer" not in headers:
            saldo_files.append((_month_from_name(name), name, rows))
        elif headers >= _TRIPLETEX_LEDGER_REQUIRED:
            if is_tripletex_subledger_filename(base):
                # Subledger reports carry mva_belop/kunde_organisasjonsnummer too and
                # duplicate lines already in Kontospesifikasjon/Bilagsoversikt; check
                # the filename first so 1500/2400/2930 lines are never counted twice.
                continue
            if (
                base.startswith("kontospesifikasjon")
                or "mva_belop" in headers
                or "kunde_organisasjonsnummer" in headers
            ):
                konto_rows.extend((name, r) for r in rows)
            else:
                bilag_rows.extend((name, r) for r in rows)

    primary_rows = konto_rows or bilag_rows
    if not primary_rows:
        raise InvalidSaftFileError(
            "fant ingen bilagslinjer i Tripletex-eksporten "
            "(Kontospesifikasjon eller Bilagsoversikt)"
        )

    # Index Bilagsoversikt MVA codes by (bilagsår, bilagsnr, dato, clean_account, amount)
    # because Tripletex leaves Mva-kode blank in Kontospesifikasjon while carrying Mva-beløp there.
    bilag_mva_lookup: dict[tuple[str, str, str, str, Decimal], list[tuple[str, str]]] = defaultdict(
        list
    )
    if konto_rows and bilag_rows:
        for _, row in bilag_rows:
            bnr = row.get("bilagsnummer", "")
            dt = row.get("dato", "")
            parsed_dt = parse_date(dt)
            byr = row.get("bilagsar", "") or (str(parsed_dt.year) if parsed_dt else "")
            acct = normalize_account_id(row.get("kontonummer", ""))
            amt = parse_amount(row.get("belop", ""))
            mva_code = resolve_tabular_vat_code(
                row.get("mva_kode", ""), account_number=acct, amount=amt or ZERO
            )
            mva_name = row.get("mva_navn", "")
            norm_dt = parsed_dt.isoformat() if parsed_dt is not None else dt
            if bnr and acct and amt is not None and mva_code and mva_code != "0":
                bilag_mva_lookup[(byr, bnr, norm_dt, acct, amt.quantize(ORE))].append(
                    (mva_code, mva_name)
                )

    # Collect per-year structures.
    by_year_vouchers: dict[int, dict[tuple[str, str], list[dict[str, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    by_year_accounts: dict[int, dict[str, str]] = defaultdict(dict)
    by_year_ib_from_konto: dict[int, dict[str, tuple[int, Decimal]]] = defaultdict(dict)
    by_year_parties: dict[int, dict[tuple[PartyKind, str], PartyRecord]] = defaultdict(dict)
    by_year_analysis: dict[int, dict[tuple[str, str], AnalysisRecord]] = defaultdict(dict)
    by_year_dates: dict[int, list[date]] = defaultdict(list)

    for source_name, row in primary_rows:
        bnr = row.get("bilagsnummer", "")
        raw_date = row.get("dato", "")
        parsed_date = parse_date(raw_date)
        acct_raw = row.get("kontonummer", "")
        acct = normalize_account_id(acct_raw)
        acct_name = row.get("kontonavn", "")
        amt_raw = parse_amount(row.get("belop", ""))

        if not acct:
            continue
        if amt_raw is None:
            continue
        amt = amt_raw.quantize(ORE)

        # Monthly "Inngående saldo" rows in Kontospesifikasjon have empty Bilagsnummer.
        if not bnr:
            if parsed_date is not None:
                yr = parsed_date.year
                if acct_name:
                    by_year_accounts[yr].setdefault(acct, acct_name)
                month_info = _month_from_name(source_name)
                month_num = month_info[1] if month_info is not None else parsed_date.month
                prev = by_year_ib_from_konto[yr].get(acct)
                if prev is None or month_num < prev[0]:
                    by_year_ib_from_konto[yr][acct] = (month_num, amt)
            continue

        if parsed_date is None:
            continue
        entry_year = parsed_date.year
        by_year_dates[entry_year].append(parsed_date)
        if acct_name:
            by_year_accounts[entry_year].setdefault(acct, acct_name)

        byr = row.get("bilagsar", "") or str(entry_year)
        # Preserve enriched row copy with normalized fields.
        enriched = dict(row)
        enriched["_acct"] = acct
        enriched["_date"] = parsed_date.isoformat()
        enriched["_amt"] = str(amt)
        by_year_vouchers[entry_year][(byr, bnr)].append(enriched)

        # Register customers & suppliers
        cust_no = row.get("kundenummer", "")
        cust_name = row.get("kundenavn", "")
        cust_org = clean_orgnr(row.get("kunde_organisasjonsnummer"))
        if cust_no or cust_name:
            pid = cust_no or cust_name[:32]
            existing = by_year_parties[entry_year].get(("kunde", pid))
            if existing is None or (existing.orgnr is None and cust_org is not None):
                by_year_parties[entry_year][("kunde", pid)] = PartyRecord(
                    kind="kunde",
                    party_id=pid,
                    name=cust_name or pid,
                    orgnr=cust_org or (existing.orgnr if existing else None),
                    address_line=None,
                    postal_code=None,
                    city=None,
                )

        supp_no = row.get("leverandornummer", "")
        supp_name = row.get("leverandornavn", "")
        supp_org = clean_orgnr(row.get("leverandor_organisasjonsnummer"))
        if supp_no or supp_name:
            pid = supp_no or supp_name[:32]
            existing = by_year_parties[entry_year].get(("leverandor", pid))
            if existing is None or (existing.orgnr is None and supp_org is not None):
                by_year_parties[entry_year][("leverandor", pid)] = PartyRecord(
                    kind="leverandor",
                    party_id=pid,
                    name=supp_name or pid,
                    orgnr=supp_org or (existing.orgnr if existing else None),
                    address_line=None,
                    postal_code=None,
                    city=None,
                )

        # Register dimensions (Avdeling, Prosjekt, Produkt)
        for dim_code, dim_desc, num_col, name_col in (
            ("A", "Avdeling", "avdelingsnummer", "avdelingsnavn"),
            ("P", "Prosjekt", "prosjektnummer", "prosjektnavn"),
            ("PR", "Produkt", "produktnummer", "produktnavn"),
        ):
            val = row.get(num_col, "")
            val_name = row.get(name_col, "")
            if val:
                by_year_analysis[entry_year].setdefault(
                    (dim_code, val),
                    AnalysisRecord(
                        analysis_type=dim_code,
                        type_description=dim_desc,
                        analysis_id=val,
                        description=val_name or val,
                    ),
                )

    # Index Saldobalanse files per year (earliest month -> IB, latest month -> UB).
    saldo_by_year: dict[int, list[tuple[int, list[dict[str, str]]]]] = defaultdict(list)
    default_year = min(by_year_vouchers) if by_year_vouchers else None
    for ym, _, rows in saldo_files:
        if ym is not None:
            yr, mo = ym
        elif default_year is not None:
            yr, mo = default_year, 1
        else:
            continue
        saldo_by_year[yr].append((mo, rows))

    years = sorted(set(by_year_vouchers) | set(saldo_by_year))
    if not years:
        raise InvalidSaftFileError("fant ingen regnskapsår i Tripletex-eksporten")

    results: list[SaftEntries] = []
    for yr in years:
        opening_map: dict[str, Decimal] = {}
        closing_map: dict[str, Decimal] = {}
        acct_names = dict(by_year_accounts.get(yr, {}))

        # Prefer Saldobalanse for exact opening & closing balances.
        year_saldos = sorted(saldo_by_year.get(yr, []), key=lambda item: item[0])
        has_december_saldo = any(mo == 12 for mo, _ in year_saldos)
        if year_saldos:
            _, first_rows = year_saldos[0]
            for r in first_rows:
                acct = normalize_account_id(r.get("kontonummer", ""))
                if not acct:
                    continue
                if r.get("kontonavn"):
                    acct_names.setdefault(acct, r["kontonavn"])
                ib = parse_amount(r.get("inngaende_saldo", ""))
                if ib is not None:
                    opening_map[acct] = opening_map.get(acct, ZERO) + ib.quantize(ORE)
            _, last_rows = year_saldos[-1]
            for r in last_rows:
                acct = normalize_account_id(r.get("kontonummer", ""))
                if not acct:
                    continue
                if r.get("kontonavn"):
                    acct_names.setdefault(acct, r["kontonavn"])
                ub = parse_amount(r.get("utgaende_saldo", ""))
                if ub is not None:
                    closing_map[acct] = closing_map.get(acct, ZERO) + ub.quantize(ORE)
        else:
            for acct, (_, ib) in by_year_ib_from_konto.get(yr, {}).items():
                opening_map[acct] = ib

        # Build SourceTransactions and accumulate movements for closing balance fallback.
        movements: dict[str, Decimal] = defaultdict(lambda: ZERO)
        transactions: list[SourceTransaction] = []
        vouchers_dict = by_year_vouchers.get(yr, {})

        for (byr, bnr), v_rows in sorted(
            vouchers_dict.items(),
            key=lambda kv: (
                min(r["_date"] for r in kv[1]),
                kv[0][0],
                kv[0][1].zfill(12),
            ),
        ):
            tx_dates = [date.fromisoformat(r["_date"]) for r in v_rows]
            tx_date = min(tx_dates)
            tx_desc = next(
                (
                    r.get("bilagsbeskrivelse") or r.get("beskrivelse") or ""
                    for r in v_rows
                    if (r.get("bilagsbeskrivelse") or r.get("beskrivelse"))
                ),
                f"Bilag {bnr}",
            )
            source_lines: list[SourceLine] = []
            # Copy queue per key inside this voucher so identical lines consume codes 1:1.
            for idx, r in enumerate(v_rows, start=1):
                acct = r["_acct"]
                amt = Decimal(r["_amt"])
                line_date = date.fromisoformat(r["_date"])
                movements[acct] += amt

                # Determine party on line (only on 1500/2400 or if specified)
                party_kind: PartyKind | None = None
                party_id: str | None = None
                if r.get("kundenummer") or r.get("kundenavn"):
                    party_kind = "kunde"
                    party_id = r.get("kundenummer") or r.get("kundenavn", "")[:32]
                elif r.get("leverandornummer") or r.get("leverandornavn"):
                    party_kind = "leverandor"
                    party_id = r.get("leverandornummer") or r.get("leverandornavn", "")[:32]

                # Determine VAT information on non-VAT basis lines, plus border VAT
                # codes 14/15 which legally sit directly on 271x VAT accounts.
                taxes: tuple[SourceTax, ...] = ()
                mva_code = resolve_tabular_vat_code(
                    r.get("mva_kode", ""), account_number=acct, amount=amt
                )
                if (not mva_code or mva_code == "0") and bilag_mva_lookup:
                    key = (byr, bnr, r["_date"], acct, amt)
                    matched_codes = bilag_mva_lookup.get(key)
                    if matched_codes:
                        mva_code = matched_codes.pop(0)[0]
                is_border_vat = mva_code in _BORDER_VAT_CODES
                if not _is_vat_account(acct) or is_border_vat:
                    vat_amt_raw = parse_amount(r.get("mva_belop", ""))
                    vat_amt = vat_amt_raw.quantize(ORE) if vat_amt_raw is not None else ZERO

                    if (not mva_code or mva_code == "0") and vat_amt != ZERO:
                        inferred = infer_vat_code_from_rate(
                            account_number=acct, amount=amt, vat_amount=vat_amt
                        )
                        if inferred is not None:
                            mva_code = inferred[0]
                            is_border_vat = mva_code in _BORDER_VAT_CODES

                    if mva_code and mva_code != "0":
                        pct = vat_rate_for_code(mva_code)
                        if is_border_vat:
                            # Border VAT (14/15): the line itself IS the tax, not a net base.
                            vat_abs = abs(vat_amt) if vat_amt != ZERO else abs(amt)
                            tax_base = (
                                (vat_abs * Decimal("100") / pct).quantize(ORE)
                                if pct > ZERO
                                else abs(amt)
                            )
                        else:
                            vat_abs = abs(vat_amt)
                            if vat_abs == ZERO and pct > ZERO:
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

                # Foreign currency
                curr = (r.get("valuta") or "").strip().upper()
                foreign = bool(curr and curr != "NOK" and len(curr) == 3)
                curr_amt_raw = parse_amount(r.get("belop_valuta", "")) if foreign else None
                curr_amt = abs(curr_amt_raw.quantize(ORE)) if curr_amt_raw is not None else None
                exch_rate: Decimal | None = None
                if foreign and curr_amt is not None and ZERO not in (curr_amt, amt):
                    raw_exch = abs(amt) / curr_amt
                    if ZERO < raw_exch < Decimal("10000000000"):
                        exch_rate = raw_exch.quantize(Decimal("0.000001"))

                # Dimensions
                dims: list[SourceAnalysis] = []
                for dim_code, num_col in (
                    ("A", "avdelingsnummer"),
                    ("P", "prosjektnummer"),
                    ("PR", "produktnummer"),
                ):
                    val = r.get(num_col, "")
                    if val:
                        dims.append(
                            SourceAnalysis(
                                analysis_type=dim_code,
                                analysis_id=val,
                                amount=abs(amt),
                            )
                        )

                line_desc = (
                    r.get("beskrivelse")
                    or r.get("bilagsbeskrivelse")
                    or r.get("kontonavn")
                    or tx_desc
                )
                source_lines.append(
                    SourceLine(
                        record_id=f"{bnr}-{idx}"[:18],
                        account_id=acct,
                        description=line_desc[:255],
                        amount=amt,
                        on=line_date,
                        party_kind=party_kind,
                        party_id=party_id,
                        taxes=taxes,
                        currency_code=curr if foreign else None,
                        currency_amount=curr_amt if foreign else None,
                        exchange_rate=exch_rate if foreign else None,
                        analysis=tuple(dims),
                    )
                )

            candidate_yr = int(byr) if byr.isascii() and byr.isdigit() and len(byr) == 4 else yr
            period_yr = candidate_yr if 1900 <= candidate_yr <= 2100 else yr
            transactions.append(
                SourceTransaction(
                    transaction_id=bnr,
                    period_year=period_yr,
                    on=tx_date,
                    posted_on=tx_date,
                    description=tx_desc[:255],
                    voucher_type=None,
                    lines=tuple(source_lines),
                )
            )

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

        # Match Tripletex SAF-T's date-range convention: 1 Jan to 31 Dec when all 12 months
        # exist in the dump, else through the latest voucher date.
        end_date = (
            date(yr, 12, 31)
            if has_december_saldo or not by_year_dates.get(yr)
            else max(by_year_dates[yr])
        )

        balances = SaftBalances(
            audit_file_version="Tripletex-CSV",
            software="Tripletex",
            software_id="Tripletex CSV-eksport",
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


def parse_tripletex_zip(
    raw_zip: bytes,
    *,
    company_orgnr: str,
    company_name: str,
) -> list[SaftEntries]:
    """Read a Tripletex ``Årsregnskap (YYYY) - Åpent.zip`` archive into ``SaftEntries``."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw_zip))
    except zipfile.BadZipFile as error:
        raise InvalidSaftFileError("Tripletex ZIP-filen er skadet og kan ikke åpnes") from error

    files: list[tuple[str, bytes]] = []
    total_read = 0
    max_total = 200 * 1024 * 1024
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_MEMBERS:
            raise InvalidSaftFileError(
                f"Tripletex-arkivet inneholder mer enn {MAX_ZIP_MEMBERS} filer og ble stoppet"
            )
        for info in sorted(infos, key=lambda i: i.filename):
            if info.is_dir() or "__MACOSX/" in info.filename:
                continue
            if not info.filename.lower().endswith(".csv"):
                continue
            if info.flag_bits & 0x1:
                raise InvalidSaftFileError(
                    f"«{info.filename}» i Tripletex-arkivet er passordbeskyttet"
                )
            pieces: list[bytes] = []
            try:
                with archive.open(info) as stream:
                    while chunk := stream.read(65536):
                        total_read += len(chunk)
                        if total_read > max_total:
                            raise InvalidSaftFileError(
                                "Tripletex-eksporten pakker ut mer enn 200 MB CSV og ble stoppet"
                            )
                        pieces.append(chunk)
            except (
                zipfile.BadZipFile,
                EOFError,
                RuntimeError,
                zlib.error,
                NotImplementedError,
            ) as error:
                raise InvalidSaftFileError(
                    f"«{info.filename}» i Tripletex-arkivet kunne ikke pakkes ut"
                ) from error
            files.append((info.filename, b"".join(pieces)))
    return parse_tripletex_dump(files, company_orgnr=company_orgnr, company_name=company_name)


__all__ = [
    "is_tripletex_dump_zip",
    "is_tripletex_ledger_csv",
    "is_tripletex_subledger_filename",
    "parse_tripletex_dump",
    "parse_tripletex_zip",
]
