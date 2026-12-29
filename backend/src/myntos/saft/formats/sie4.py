"""Nordic SIE4 (Standard Import Export, types 1-4) accounting file parser.

SIE4 (``.se`` / ``.si``) is exported by Visma eAccounting (Spiris), 24SevenOffice,
Fortnox, Bokio, Björn Lundén, and Hogia. A SIE4 file carries the chart of
accounts (``#KONTO``), opening and closing balances (``#IB`` / ``#UB``),
dimensions (``#DIM`` / ``#OBJEKT``), and every journal entry (``#VER`` with
``#TRANS`` / ``#RTRANS`` lines, ignoring struck ``#BTRANS`` lines).

The official SIE4 specification mandates IBM PC8 (CP437) encoding when
``#FORMAT PC8`` is set, though modern cloud exporters also produce UTF-8 and
Windows-1252. This parser honours ``#FORMAT`` and BOMs, validates ``#ORGNR``
against the company's organisasjonsnummer when it carries a 9-digit Norwegian
orgnr (refusing another company's books), and converts the file into
:class:`~myntos.saft.reader.SaftEntries` so it runs through Myntos's standard
review and atomic posting pipeline (:mod:`myntos.saft.move`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from myntos.core.clock import oslo_today
from myntos.saft.errors import InvalidSaftFileError, SaftWrongCompanyError
from myntos.saft.formats.common import (
    ORE,
    ZERO,
    clean_orgnr,
    decode_text_bytes,
    normalize_account_id,
    parse_amount,
    parse_date,
)
from myntos.saft.reader import (
    AnalysisRecord,
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceAnalysis,
    SourceLine,
    SourceTransaction,
)


def is_sie4(raw: bytes) -> bool:
    """Whether ``raw`` begins with standard SIE header records (``#FLAGGA``, ``#SIETYP``, ...)."""
    head = raw[:4096]
    if b"\x00" in head or head.startswith((b"%PDF", b"PK\x03\x04", b"<")):
        return False
    text = head.decode("latin-1", errors="ignore").lstrip("\ufeff \t\r\n")
    return text.startswith("#FLAGGA") or (
        "#FLAGGA" in text[:1024] and ("#SIETYP" in text[:2048] or "#KONTO" in text[:2048])
    )


def _decode_sie(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    # Inspect #FORMAT in ASCII head before full decode.
    head = raw[:1024].decode("ascii", errors="ignore").upper()
    if "#FORMAT PC8" in head:
        # PC8 in SIE4 is IBM CP437 (with Swedish/Norwegian characters æ/ø/å/ä/ö).
        try:
            # If the file is actually valid UTF-8 with non-ASCII chars, prefer UTF-8!
            if any(b >= 0x80 for b in raw):
                try:
                    return raw.decode("utf-8")
                except UnicodeDecodeError:
                    return raw.decode("cp437", errors="replace")
            return raw.decode("cp437", errors="replace")
        except LookupError:
            pass
    return decode_text_bytes(raw)


def _tokenize_sie_line(line: str) -> list[str]:
    """Tokenize one SIE line, keeping quoted strings and ``{...}`` object lists intact."""
    tokens: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        ch = line[i]
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                if line[i] == "\\" and i + 1 < n and line[i + 1] in ('"', "\\"):
                    buf.append(line[i + 1])
                    i += 2
                elif line[i] == '"':
                    i += 1
                    break
                else:
                    buf.append(line[i])
                    i += 1
            tokens.append("".join(buf))
        elif ch == "{":
            depth = 1
            start = i
            i += 1
            in_quote = False
            while i < n and depth > 0:
                if line[i] == '"' and (i == 0 or line[i - 1] != "\\"):
                    in_quote = not in_quote
                elif not in_quote:
                    if line[i] == "{":
                        depth += 1
                    elif line[i] == "}":
                        depth -= 1
                i += 1
            tokens.append(line[start:i])
        else:
            start = i
            while i < n and line[i] not in " \t\r\n":
                i += 1
            tokens.append(line[start:i])
    return tokens


def _parse_object_list(raw: str) -> list[tuple[str, str]]:
    """Parse ``{1 "100" 6 "P1"}`` into ``[("1", "100"), ("6", "P1")]``."""
    inner = raw.strip()
    if inner.startswith("{") and inner.endswith("}"):
        inner = inner[1:-1].strip()
    if not inner:
        return []
    parts = _tokenize_sie_line(inner)
    return [(parts[idx], parts[idx + 1]) for idx in range(0, len(parts) - 1, 2)]


def _dim_name(dim_id: str, custom_names: dict[str, str]) -> str:
    """Map standard SIE dimension IDs to Norwegian dimension labels Myntos recognises."""
    raw = custom_names.get(dim_id, "").strip()
    low = raw.lower()
    if dim_id == "1" or any(
        k in low for k in ("kostnad", "avdeling", "department", "resultatenhet")
    ):
        return "Avdeling"
    if dim_id == "6" or any(k in low for k in ("prosjekt", "projekt", "project")):
        return "Prosjekt"
    return raw or f"Dimensjon {dim_id}"


def parse_sie4(
    raw: bytes,
    *,
    company_orgnr: str,
    company_name: str,
) -> list[SaftEntries]:
    """Parse a SIE1-4 file into :class:`~myntos.saft.reader.SaftEntries`."""
    if b"\x00" in raw:
        raise InvalidSaftFileError(
            "SIE4-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    if not is_sie4(raw):
        raise InvalidSaftFileError("filen er ikke en gyldig SIE4-fil (mangler #FLAGGA)")
    text = _decode_sie(raw)
    if "\x00" in text:
        raise InvalidSaftFileError(
            "SIE4-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )

    program: str | None = None
    fnamn: str | None = None
    file_orgnr: str | None = None
    sietyp = "4"
    rar: dict[int, tuple[date, date]] = {}
    accounts: dict[str, str] = {}
    opening: dict[str, Decimal] = {}
    closing: dict[str, Decimal] = {}
    dim_names: dict[str, str] = {}
    analysis_map: dict[tuple[str, str], AnalysisRecord] = {}
    transactions: list[SourceTransaction] = []

    lines = text.splitlines()
    if len(lines) > 600_000:
        raise InvalidSaftFileError(
            "SIE4-filen har mer enn 600 000 linjer og kan ikke leses på en gang"
        )
    idx = 0
    total_lines = len(lines)
    ver_counter = 0

    while idx < total_lines:
        raw_line = lines[idx].strip()
        idx += 1
        if not raw_line or not raw_line.startswith("#"):
            continue
        tokens = _tokenize_sie_line(raw_line)
        if not tokens:
            continue
        tag = tokens[0].upper()

        if tag == "#PROGRAM" and len(tokens) >= 2:
            program = " ".join(tokens[1:]).strip()[:255]
        elif tag == "#SIETYP" and len(tokens) >= 2:
            sietyp = tokens[1]
        elif tag == "#FNAMN" and len(tokens) >= 2:
            fnamn = tokens[1][:255]
        elif tag == "#ORGNR" and len(tokens) >= 2:
            # Only treat as Norwegian orgnr when it has exactly 9 ASCII digits; Swedish have 10.
            file_orgnr = clean_orgnr(tokens[1]) or file_orgnr
        elif tag == "#RAR" and len(tokens) >= 4:
            try:
                yr_idx = int(tokens[1])
            except ValueError:
                continue
            start_d = parse_date(tokens[2])
            end_d = parse_date(tokens[3])
            if start_d is not None and end_d is not None:
                rar[yr_idx] = (start_d, end_d)
        elif tag == "#KONTO" and len(tokens) >= 2:
            acct = normalize_account_id(tokens[1])
            if acct:
                accounts[acct] = tokens[2] if len(tokens) >= 3 else f"Konto {acct}"
        elif tag == "#IB" and len(tokens) >= 4:
            if tokens[1] == "0":
                acct = normalize_account_id(tokens[2])
                amt = parse_amount(tokens[3])
                if acct and amt is not None:
                    opening[acct] = opening.get(acct, ZERO) + amt.quantize(ORE)
        elif tag == "#UB" and len(tokens) >= 4:
            if tokens[1] == "0":
                acct = normalize_account_id(tokens[2])
                amt = parse_amount(tokens[3])
                if acct and amt is not None:
                    closing[acct] = closing.get(acct, ZERO) + amt.quantize(ORE)
        elif tag == "#DIM" and len(tokens) >= 3:
            dim_names[tokens[1]] = tokens[2]
        elif tag == "#OBJEKT" and len(tokens) >= 4:
            dim_id, obj_id, obj_name = tokens[1], tokens[2], tokens[3]
            analysis_map[(dim_id, obj_id)] = AnalysisRecord(
                analysis_type=dim_id,
                type_description=_dim_name(dim_id, dim_names),
                analysis_id=obj_id,
                description=obj_name or obj_id,
            )
        elif tag == "#VER" and len(tokens) >= 4:
            series = tokens[1]
            vernr = tokens[2]
            ver_date = parse_date(tokens[3])
            ver_text = tokens[4] if len(tokens) >= 5 else ""
            ver_counter += 1
            if ver_date is None:
                raise InvalidSaftFileError(
                    f"ugyldig dato {tokens[3]!r} på bilag {series}{vernr} i SIE4-filen"
                )
            # Advance to opening '{'
            while idx < total_lines and not lines[idx].strip():
                idx += 1
            if idx >= total_lines or lines[idx].strip() != "{":
                raise InvalidSaftFileError(
                    f"bilag {series}{vernr} i SIE4-filen mangler transaksjonsblokk ({{ ... }})"
                )
            idx += 1
            tx_lines: list[SourceLine] = []
            rec_i = 0
            while idx < total_lines:
                inner_line = lines[idx].strip()
                idx += 1
                if inner_line == "}":
                    break
                if not inner_line or not inner_line.startswith("#"):
                    continue
                inner = _tokenize_sie_line(inner_line)
                if not inner:
                    continue
                sub_tag = inner[0].upper()
                # #BTRANS marks struck/removed lines in SIE4; skip them.
                if sub_tag == "#BTRANS":
                    continue
                if sub_tag not in {"#TRANS", "#RTRANS"} or len(inner) < 4:
                    continue
                acct = normalize_account_id(inner[1])
                obj_pairs = _parse_object_list(inner[2])
                amt_raw = parse_amount(inner[3])
                if not acct or amt_raw is None:
                    continue
                amt = amt_raw.quantize(ORE)
                # Optional: transdat (idx 4), transtext (idx 5)
                line_date = ver_date
                line_text = ver_text
                if len(inner) >= 5 and inner[4]:
                    maybe_date = parse_date(inner[4])
                    if maybe_date is not None:
                        line_date = maybe_date
                if len(inner) >= 6 and inner[5]:
                    line_text = inner[5]
                accounts.setdefault(acct, f"Konto {acct}")
                dims: list[SourceAnalysis] = []
                for dim_id, obj_id in obj_pairs:
                    analysis_map.setdefault(
                        (dim_id, obj_id),
                        AnalysisRecord(
                            analysis_type=dim_id,
                            type_description=_dim_name(dim_id, dim_names),
                            analysis_id=obj_id,
                            description=obj_id,
                        ),
                    )
                    dims.append(
                        SourceAnalysis(
                            analysis_type=dim_id,
                            analysis_id=obj_id,
                            amount=abs(amt),
                        )
                    )
                rec_i += 1
                tx_lines.append(
                    SourceLine(
                        record_id=f"{ver_counter}-{rec_i}"[:18],
                        account_id=acct,
                        description=(line_text or f"Bilag {vernr}")[:255],
                        amount=amt,
                        on=line_date,
                        party_kind=None,
                        party_id=None,
                        taxes=(),
                        analysis=tuple(dims),
                    )
                )
            if tx_lines:
                tx_id = vernr or str(ver_counter)
                transactions.append(
                    SourceTransaction(
                        transaction_id=tx_id,
                        period_year=ver_date.year,
                        on=ver_date,
                        posted_on=ver_date,
                        description=(ver_text or f"Bilag {tx_id}")[:255],
                        voucher_type=series or None,
                        lines=tuple(tx_lines),
                        journal_id=series or None,
                    )
                )

    if file_orgnr is not None and file_orgnr != (company_orgnr or ""):
        target_label = (
            f"dette selskapet ({company_orgnr})"
            if company_orgnr
            else f"{company_name} (privatperson uten org.nr.)"
        )
        raise SaftWrongCompanyError(
            f"SIE4-filen tilhører org.nr. {file_orgnr} ({fnamn or 'ukjent'}), ikke "
            f"{target_label}. Velg riktig selskap, eller eksporter riktig firma"
        )

    # Determine financial year span from #RAR 0, else transaction dates.
    if 0 in rar:
        start_d, end_d = rar[0]
    elif transactions:
        min_d = min(tx.on for tx in transactions)
        max_d = max(tx.on for tx in transactions)
        start_d = date(min_d.year, 1, 1)
        end_d = date(max_d.year, 12, 31) if max_d.year < oslo_today().year else max_d
    else:
        raise InvalidSaftFileError("SIE4-filen mangler både regnskapsår (#RAR) og bilag (#VER)")

    # Compute closing balances from opening + movements where #UB was omitted.
    movements: dict[str, Decimal] = {}
    for tx in transactions:
        for line in tx.lines:
            movements[line.account_id] = movements.get(line.account_id, ZERO) + line.amount

    all_accts = sorted(set(accounts) | set(opening) | set(closing) | set(movements))
    source_accounts = tuple(
        SourceAccount(
            account_id=acct,
            description=accounts.get(acct, f"Konto {acct}"),
            grouping_category=None,
            grouping_code=None,
            opening=opening.get(acct, ZERO),
            closing=closing.get(acct, opening.get(acct, ZERO) + movements.get(acct, ZERO)),
        )
        for acct in all_accts
    )

    balances = SaftBalances(
        audit_file_version=f"SIE{sietyp}",
        software=program or "SIE4",
        software_id=program,
        orgnr=clean_orgnr(file_orgnr) or company_orgnr,
        company_name=fnamn or company_name,
        start=start_d,
        end=end_d,
        bank_accounts=(),
        accounts=source_accounts,
        parties=(),
        register=(),
        tax_codes={},
        analysis=tuple(analysis_map.values()),
    )
    return [SaftEntries(balances=balances, transactions=tuple(transactions))]


def sniff_sie4_metadata(raw: bytes) -> dict[str, str | int | None]:
    """Quick header metadata scan for auto-detection (program, orgnr, year, sietyp)."""
    sample = raw[:16384]
    if b"\x00" in sample:
        return {"program": None, "orgnr": None, "year": None, "sietyp": None}
    text = _decode_sie(sample)
    if "\x00" in text:
        return {"program": None, "orgnr": None, "year": None, "sietyp": None}
    program: str | None = None
    orgnr: str | None = None
    year: int | None = None
    sietyp: str | None = None
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("#"):
            continue
        tokens = _tokenize_sie_line(s)
        if not tokens:
            continue
        tag = tokens[0].upper()
        if tag == "#PROGRAM" and len(tokens) >= 2:
            program = " ".join(tokens[1:]).strip()
        elif tag == "#SIETYP" and len(tokens) >= 2:
            sietyp = tokens[1]
        elif tag == "#ORGNR" and len(tokens) >= 2:
            orgnr = clean_orgnr(tokens[1]) or orgnr
        elif tag == "#RAR" and len(tokens) >= 4 and tokens[1] == "0":
            d = parse_date(tokens[2])
            if d is not None:
                year = d.year
        elif tag == "#VER":
            if year is None and len(tokens) >= 4:
                d = parse_date(tokens[3])
                if d is not None:
                    year = d.year
            break
    return {"program": program, "orgnr": orgnr, "year": year, "sietyp": sietyp}


__all__ = ["is_sie4", "parse_sie4", "sniff_sie4_metadata"]
