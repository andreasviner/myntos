"""Pure stdlib brokerage trade-history CSV/TSV parser (Nordnet & generic Norwegian CSV).

Zero database or framework dependencies: converts raw uploaded bytes into
chronologically sorted :class:`BrokerCsvRow` records using exact ``Decimal``
arithmetic, pairing separate ``UTBYTTE`` + ``UTENLANDSK KILDESKATT`` rows on
the same date and security and flagging cash transfers (``INNSKUDD``/``UTTAK``)
as skipped so they are never double-booked against ``1920 <-> 1960`` transfers.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.verdipapirer.errors import InvalidOwnedSecurityError
from myntos.domain.verdipapirer.service._common import (
    _CENT,
    _QTY_QUANT,
    _ZERO_QTY,
    MAX_MONEY,
    MAX_QTY,
    ZERO,
)

MAX_CSV_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_CSV_ROWS = 10_000
MAX_CSV_PHYSICAL_ROWS = MAX_CSV_ROWS * 5
MAX_CSV_COLUMNS = 200
_MAX_HEADER_LINE_CHARS = 65_536
_CTRL_TEXT_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")

BrokerDialect = Literal["nordnet", "generisk_csv"]
CsvEventKind = Literal["kjop", "salg", "utbytte", "cash_transfer", "unsupported"]
CsvImportableKind = Literal["kjop", "salg", "utbytte"]
CsvRowStatus = Literal["ready", "duplicate", "skipped", "needs_review"]

_EXCEL_ERR = (
    "filen er en Excel- eller ZIP-fil, ikke en CSV-fil. "
    "Eksporter transaksjonshistorikk som CSV fra megleren"
)
_BINARY_PREFIXES = (
    (b"%PDF-", "filen er en PDF, ikke en CSV-fil. Eksporter transaksjonshistorikk som CSV"),
    (b"PK\x03\x04", _EXCEL_ERR),
    (b"\xd0\xcf\x11\xe0", _EXCEL_ERR),
    (b"\x89PNG\r\n\x1a\n", "filen er et bilde, ikke en CSV-fil"),
    (b"\xff\xd8\xff", "filen er et bilde, ikke en CSV-fil"),
)

_FOLD = str.maketrans({"æ": "ae", "ø": "o", "å": "a", "Æ": "ae", "Ø": "o", "Å": "a"})
_SPACE_RE = re.compile(r"[\s\u00a0\u2009\u202f]+")
_MAX_AMOUNT_TEXT_LEN = 64
_CCY_PREFIX_RE = re.compile(r"^(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF)\s*", re.I)
_CCY_SUFFIX_RE = re.compile(r"(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF)$", re.I)
_ISO_DATE_RE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s].*)?$")
_NO_DATE_RE = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?:[T\s].*)?$")
_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")
_CCY_RE = re.compile(r"^[A-Z]{3}$")
_LEGAL_RE = re.compile(
    r"\b(?:asa|as|ab|oyj|a/s|inc\.?|corp\.?|plc|ltd\.?|limited|nv|se|ag|sa)\b\.?$", re.I
)
_EXT_ID_CLEAN_RE = re.compile(r"[^A-Za-z0-9._:/-]+")

# Matched after _norm_tok (lowercase + Norwegian æ/ø/å ASCII fold).
_HEADERS: dict[str, tuple[str, ...]] = {
    "ext_id": ("id", "transaksjonsid", "transaksjons-id", "referanse", "transaction id"),
    "trade_date": ("handelsdag", "handelsdato", "trade date", "transaction date"),
    "book_date": (
        "bokforingsdag",
        "bokforingsdato",
        "accounting date",
        "booking date",
        "dato",
        "date",
    ),
    "tx_type": ("transaksjonstype", "transaction type", "type", "hendelse", "bevegelsestype"),
    "name": ("verdipapir", "security", "instrument", "navn", "aksje", "fond", "name"),
    "isin": ("isin", "isin-kode", "isinkode", "isin code"),
    "qty": ("antall", "quantity", "stk", "andeler", "shares", "units"),
    "price": ("kurs", "pris", "price", "enhetspris"),
    "fee": ("kurtasje", "avgifter", "gebyr", "commission", "charges", "fee", "fees"),
    "amount": ("belop", "sum", "nettobelop", "amount", "verdi", "value"),
    "amount_nok": ("belop nok", "belop i nok", "amount nok", "verdi nok", "belop i kontovaluta"),
    "wht": ("kildeskatt", "utenlandsk kildeskatt", "withholding tax", "skatt"),
    "ccy": ("valuta", "currency", "ccy"),
    "fx": ("vekslingskurs", "valutakurs", "exchange rate", "fx rate"),
    "note": ("transaksjonstekst", "transaction text", "tekst", "beskrivelse", "kommentar", "notat"),
    "cancelled": ("makuleringsdato", "cancellation date", "kansellert"),
}
_NN = {"bokforingsdag", "handelsdag", "portefolje", "sluttseddelnummer", "accounting date"}
_BUY = {"kjopt", "kjop", "buy", "bought", "purchase", "fondskjop", "manedssparing kjop", "tegning"}
_SELL = {"solgt", "salg", "sell", "sold", "fondssalg", "innlosning", "redemption"}
_DIV = {"utbytte", "dividend", "kontantutbytte", "aksjeutbytte", "fondsutbytte", "utdeling"}
_WHT = {"utenlandsk kildeskatt", "kildeskatt", "withholding tax", "foreign tax", "skatt pa utbytte"}
_FEE = {"kurtasje", "commission", "brokerage fee"}
_XFER = {"innskudd", "uttak", "deposit", "withdrawal", "overforing", "bankinnskudd", "bankuttak"}
_ACCT = {"debetrente", "kreditrente", "rente", "interest", "plattformavgift", "gebyr"}
_KIND_ORDER = {"kjop": 0, "utbytte": 1, "salg": 2}

_SKIP_XFER = (
    "Bankoverføring (innskudd/uttak) hoppes over for å unngå dobbeltføring. "
    "Bokfør overføringer mellom bank (1920) og meglerkonto (1960) som egen "
    "kontooverføring (1920 <-> 1960) eller via bankavstemming."
)
_SKIP_CANCELLED = "Makulert transaksjon i meglerfilen (hoppes over)."
_SKIP_WHT = "Utenlandsk kildeskatt uten tilhørende utbytte på samme dato. Før manuelt."
_SKIP_FEE = "Frittstående kurtasjelinje uten entydig handel på samme dato."
_SKIP_ACCT = "Rente/gebyr på meglerkonto hoppes over. Før mot meglerkonto (1960) via kontantstrøm."
_FILE_XFER_WARN = (
    "Innskudd og uttak i filen ble hoppet over automatisk. Bokfør overføringer mellom "
    "bank (1920) og meglerkonto (1960) som egen kontooverføring for å unngå dobbeltføring."
)


@dataclass(frozen=True)
class BrokerCsvRow:
    """Normalized trade/dividend/skipped row (used by both parser and DB-enriched preview)."""

    row_index: int
    source_row_numbers: tuple[int, ...]
    external_id: str | None
    raw_type: str
    event_kind: CsvEventKind
    event_date: date | None
    security_name: str
    isin: str | None
    quantity: Decimal = _ZERO_QTY
    price_per_unit: Decimal | None = None
    gross_amount: Decimal = ZERO
    fee_amount: Decimal = ZERO
    withholding_tax: Decimal = ZERO
    net_amount: Decimal = ZERO
    currency: str = "NOK"
    exchange_rate: Decimal | None = None
    combined_withholding_tax: bool = False
    note: str | None = None
    skip_reason: str | None = None
    warnings: tuple[str, ...] = ()
    needs_review: bool = False
    status: CsvRowStatus = "ready"
    matched_security_id: int | None = None
    matched_security_name: str | None = None
    will_create_security: bool = False
    suggested_security_type: str | None = None
    suggested_account_code: str | None = None
    suggested_country_code: str | None = None
    suggested_fritaksmetoden_eligible: bool | None = None
    already_imported: bool = False


@dataclass(frozen=True)
class BrokerCsvParseResult:
    detected_broker: BrokerDialect
    broker_label: str
    encoding: str
    delimiter: str
    total_raw_rows: int
    rows: tuple[BrokerCsvRow, ...]
    warnings: tuple[str, ...]


@dataclass
class _Entry:
    line_no: int
    ext_id: str | None
    raw_type: str
    norm_type: str
    ev_date: date | None
    name: str
    isin: str | None
    qty: Decimal
    price: Decimal | None
    tot_nok: Decimal | None
    fee_nok: Decimal
    wht_nok: Decimal
    ccy: str
    fx: Decimal | None
    note: str | None
    cancelled: bool
    missing_fx: bool
    warns: list[str]


def norm_tok(text: str) -> str:
    return _SPACE_RE.sub(" ", text.lstrip("\ufeff").strip()).translate(_FOLD).lower()


_MAX_CSV_MONEY = MAX_MONEY
_MAX_CSV_QTY = MAX_QTY


def q2(val: Decimal) -> Decimal:
    if not val.is_finite() or abs(val) > _MAX_CSV_MONEY:
        raise InvalidOwnedSecurityError("ugyldig beløp i CSV-filen")
    try:
        return val.quantize(_CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as error:
        raise InvalidOwnedSecurityError("ugyldig beløp i CSV-filen") from error


def q6(val: Decimal) -> Decimal:
    if not val.is_finite() or abs(val) > _MAX_CSV_QTY:
        raise InvalidOwnedSecurityError("ugyldig antall eller kurs i CSV-filen")
    try:
        return val.quantize(_QTY_QUANT, rounding=ROUND_HALF_UP)
    except InvalidOperation as error:
        raise InvalidOwnedSecurityError("ugyldig antall eller kurs i CSV-filen") from error


def norm_name(name: str) -> str:
    return _SPACE_RE.sub(" ", name.strip()).lower()


def norm_core(name: str) -> str:
    base = norm_name(name)
    return _LEGAL_RE.sub("", base).strip(" ,.-") or base


def clean_isin(raw: str | None) -> str | None:
    s = re.sub(r"\s+", "", (raw or "").upper())
    return s if s and _ISIN_RE.match(s) else None


def clean_ext_id(raw: str | None) -> str | None:
    return _EXT_ID_CLEAN_RE.sub("", (raw or "").strip())[:80] or None


def _decode_bytes(content: bytes) -> tuple[str, str]:
    if not content or not content.strip(b"\x00\xef\xbb\xbf\xff\xfe \t\r\n"):
        raise InvalidOwnedSecurityError("CSV-filen er tom")
    if len(content) > MAX_CSV_UPLOAD_BYTES:
        mb = MAX_CSV_UPLOAD_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {mb} MB")
    for magic, msg in _BINARY_PREFIXES:
        if content.startswith(magic):
            raise InvalidOwnedSecurityError(msg)
    for bom, enc, label in (
        (b"\xff\xfe", "utf-16", "utf-16-le"),
        (b"\xfe\xff", "utf-16", "utf-16-be"),
        (b"\xef\xbb\xbf", "utf-8-sig", "utf-8-sig"),
    ):
        if content.startswith(bom):
            try:
                return content.decode(enc), label
            except UnicodeDecodeError as error:
                raise InvalidOwnedSecurityError("kunne ikke lese tegnsettet i CSV-filen") from error
    encs = (
        ("utf-16-le", "utf-16-be") if b"\x00" in content[:200] else ("utf-8", "cp1252", "latin-1")
    )
    for enc in encs:
        try:
            return content.decode(enc).lstrip("\ufeff"), enc
        except UnicodeDecodeError:
            continue
    raise InvalidOwnedSecurityError("kunne ikke lese tegnsettet i CSV-filen")


def _clean_csv_text(raw: str) -> str:
    return _CTRL_TEXT_RE.sub("", raw).strip()


def _detect_dialect(text: str) -> tuple[str, int, dict[str, int], BrokerDialect]:
    if "\x00" in text:
        raise InvalidOwnedSecurityError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    # Stream only the first 15 lines (never text.splitlines() over 10 MB) so a
    # newline- or semicolon-bomb upload cannot exhaust RAM or block the event loop.
    sample_lines: list[str] = []
    stream = io.StringIO(text)
    for _ in range(15):
        raw_line = stream.readline(_MAX_HEADER_LINE_CHARS + 1)
        if not raw_line:
            break
        if len(raw_line) > _MAX_HEADER_LINE_CHARS and not raw_line.endswith(("\n", "\r")):
            raise InvalidOwnedSecurityError(
                "CSV-filen har for mange kolonner eller en ugyldig lang overskriftslinje"
            )
        sample_lines.append(raw_line.rstrip("\r\n"))

    best: tuple[int, int, str, int, list[str], dict[str, int]] | None = None
    for delim in ("\t", ";", ","):
        for idx, line in enumerate(sample_lines):
            if not line.strip():
                continue
            try:
                parsed = next(csv.reader([line], delimiter=delim), [])
            except csv.Error as error:
                raise InvalidOwnedSecurityError(
                    "CSV-filen er skadet eller har ugyldige anførselstegn"
                ) from error
            if len(parsed) < 3 or len(parsed) > MAX_CSV_COLUMNS:
                continue
            norm = [norm_tok(h) for h in parsed]
            first_idx: dict[str, int] = {}
            for col_i, tok in enumerate(norm):
                first_idx.setdefault(tok, col_i)
            cmap = {
                k: first_idx[a]
                for k, aliases in _HEADERS.items()
                if (a := next((x for x in aliases if x in first_idx), None)) is not None
            }
            if ("trade_date" in cmap or "book_date" in cmap) and "tx_type" in cmap:
                cand = (len(cmap) * 10 + (2 if delim != "," else 0), -idx, delim, idx, norm, cmap)
                if best is None or cand[:2] > best[:2]:
                    best = cand
                break
    if best is None:
        raise InvalidOwnedSecurityError(
            "fant ingen gjenkjennelig kolonneoverskrift i CSV-filen "
            "(trenger minst dato og transaksjonstype)"
        )
    _, _, delim, h_idx, norm, cmap = best
    is_nordnet = bool(set(norm) & _NN) or (delim == "\t" and "ext_id" in cmap and "name" in cmap)
    return delim, h_idx, cmap, ("nordnet" if is_nordnet else "generisk_csv")


def _parse_date(raw: str | None) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    if m := _ISO_DATE_RE.match(text):
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    if m := _NO_DATE_RE.match(text):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = (y + (2000 if y < 70 else 1900)) if y < 100 else y
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def _parse_dec(raw: str | None) -> Decimal | None:
    text = (raw or "").strip()
    if (
        not text
        or len(text) > _MAX_AMOUNT_TEXT_LEN
        or text in {"-", "\u2013", "\u2014", "N/A", "n/a"}
    ):
        return None
    normalized = text.replace("\u2212", "-").replace("\u2013", "-")
    normalized = _CCY_PREFIX_RE.sub("", normalized).strip()
    normalized = _CCY_SUFFIX_RE.sub("", normalized).strip()
    s = _SPACE_RE.sub("", normalized)
    if not s:
        return None
    if "," in s and "." in s:
        s = (
            s.replace(".", "").replace(",", ".")
            if s.rfind(",") > s.rfind(".")
            else s.replace(",", "")
        )
    elif "," in s:
        s = s.replace(",", "") if s.count(",") > 1 else s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        val = Decimal(s)
    except InvalidOperation:
        return None
    return val if val.is_finite() and abs(val.adjusted()) <= 15 else None


def _to_nok(
    ccy: str,
    amt: Decimal | None,
    amt_nok: Decimal | None,
    fee: Decimal,
    wht: Decimal,
    fx: Decimal | None,
) -> tuple[Decimal | None, Decimal, Decimal, list[str], bool]:
    if ccy == "NOK":
        tot = amt_nok if amt_nok is not None else amt
        return (q2(tot) if tot is not None else None), q2(fee), q2(wht), [], False
    if amt_nok is not None:
        tn = q2(amt_nok)
        rate = (
            fx
            if (fx and fx > ZERO)
            else (abs(tn) / abs(amt) if amt and abs(amt) > ZERO else Decimal("1"))
        )
        return tn, q2(fee * rate), q2(wht * rate), [], False
    if fx and fx > ZERO:
        return (q2(amt * fx) if amt is not None else None), q2(fee * fx), q2(wht * fx), [], False
    msg = (
        f"Valutaen er {ccy}, men filen mangler både «Beløp NOK» og «Vekslingskurs». "
        "Oppgi beløpet i NOK før bokføring."
    )
    return None, ZERO, ZERO, [msg], True


def _trade_amounts(
    kind: Literal["kjop", "salg"],
    broker: BrokerDialect,
    qty: Decimal,
    price: Decimal | None,
    fx: Decimal | None,
    tot_nok: Decimal | None,
    fee: Decimal,
) -> tuple[Decimal, Decimal]:
    comp = (
        q2(qty * abs(price) * fx)
        if price and price > ZERO and qty > _ZERO_QTY and fx and fx > ZERO
        else None
    )
    if tot_nok is None:
        g = q2(comp or ZERO)
        net = q2(g + fee) if kind == "kjop" else q2(g - fee)
        return g, net
    tol = Decimal("0.05")
    if kind == "salg":
        # Preserve tot_nok's sign for sales so negative-net sales (fee > gross)
        # do not flip sign and overstate proceeds by 2 * abs(tot_nok).
        net_val = q2(tot_nok)
        if comp is not None and abs(net_val - q2(comp - fee)) <= tol:
            g = max(ZERO, q2(net_val + fee))
        elif comp is not None and abs(net_val - comp) <= tol:
            g = max(ZERO, net_val)
        elif net_val < ZERO or broker == "nordnet":
            g = max(ZERO, q2(net_val + fee))
        else:
            g = net_val
        return g, q2(g - fee)
    t = q2(abs(tot_nok))
    if comp is not None and abs(t - q2(comp + fee)) <= tol:
        g = max(ZERO, q2(t - fee))
    elif comp is not None and abs(t - comp) <= tol:
        g = t
    elif broker == "nordnet" and t > fee:
        g = max(ZERO, q2(t - fee))
    else:
        g = t
    return g, q2(g + fee)


def _to_row(
    e: _Entry, broker: BrokerDialect, whts: Sequence[_Entry], fees: Sequence[_Entry]
) -> BrokerCsvRow:
    skip: tuple[CsvEventKind, str] | None = None
    if e.cancelled:
        skip = ("unsupported", _SKIP_CANCELLED)
    elif e.norm_type in _XFER:
        skip = ("cash_transfer", _SKIP_XFER)
    elif e.norm_type in _WHT:
        skip = ("unsupported", _SKIP_WHT)
    elif e.norm_type in _FEE:
        skip = ("unsupported", _SKIP_FEE)
    elif e.norm_type in _ACCT:
        skip = ("unsupported", _SKIP_ACCT)
    elif e.norm_type not in (_BUY | _SELL | _DIV):
        skip = (
            "unsupported",
            f"Transaksjonstypen «{e.raw_type or 'ukjent'}» støttes ikke i automatisk "
            "verdipapirimport og hoppes over.",
        )
    if skip is not None:
        return BrokerCsvRow(
            0,
            (e.line_no,),
            e.ext_id,
            e.raw_type,
            skip[0],
            e.ev_date,
            e.name,
            e.isin,
            net_amount=abs(e.tot_nok or ZERO),
            currency=e.ccy,
            exchange_rate=e.fx,
            note=e.note,
            skip_reason=skip[1],
            status="skipped",
        )

    kind: CsvImportableKind = (
        "kjop" if e.norm_type in _BUY else ("salg" if e.norm_type in _SELL else "utbytte")
    )
    warns, miss_fx, fee, wht = list(e.warns), e.missing_fx, e.fee_nok, e.wht_nok
    for fe in fees:
        warns.extend(fe.warns)
        miss_fx = miss_fx or fe.missing_fx
        fee = q2(fee + abs(fe.tot_nok)) if fe.tot_nok is not None else fee
    combined_wht = False
    for we in whts:
        warns.extend(we.warns)
        miss_fx = miss_fx or we.missing_fx
        if we.tot_nok is not None:
            wht, combined_wht = q2(wht + abs(we.tot_nok)), True

    review = miss_fx
    if e.ev_date is None:
        warns.append("Mangler gyldig handels- eller bokføringsdato.")
        review = True
    if not e.name and not e.isin:
        warns.append("Mangler både verdipapirnavn og ISIN.")
        review = True

    gross = net = ZERO
    qty = e.qty if kind != "utbytte" else _ZERO_QTY
    if kind != "utbytte":
        if qty <= _ZERO_QTY:
            warns.append("Mangler gyldig antall andeler for kjøp/salg.")
            review = True
        if not miss_fx:
            fx = e.fx if e.ccy != "NOK" else Decimal("1")
            gross, net = _trade_amounts(kind, broker, qty, e.price, fx, e.tot_nok, fee)
            if kind == "kjop" and gross <= ZERO:
                warns.append("Mangler gyldig kjøpesum i NOK.")
                review = True
            elif kind == "salg" and e.tot_nok is None and e.price is None:
                warns.append("Mangler gyldig salgssum i NOK.")
                review = True
    elif not miss_fx:
        gross = q2(abs(e.tot_nok or ZERO))
        if gross <= ZERO:
            warns.append("Mangler gyldig brutto utbytte i NOK.")
            review = True
        if wht >= gross > ZERO:
            warns.append("Kildeskatt er større enn eller lik brutto utbytte.")
            review = True
        net = max(ZERO, q2(gross - wht))

    ppu = q6(gross / qty) if kind != "utbytte" and qty > _ZERO_QTY and gross > ZERO else None
    lines = tuple([e.line_no] + [x.line_no for x in whts] + [x.line_no for x in fees])
    return BrokerCsvRow(
        0,
        lines,
        e.ext_id,
        e.raw_type,
        kind,
        e.ev_date,
        e.name or (e.isin or ""),
        e.isin,
        qty,
        ppu,
        gross,
        fee if kind != "utbytte" else ZERO,
        wht if kind == "utbytte" else ZERO,
        net,
        e.ccy,
        e.fx,
        combined_wht,
        e.note,
        None,
        tuple(warns),
        review,
        status="needs_review" if review else "ready",
    )


def parse_broker_csv(content: bytes, *, filename: str | None = None) -> BrokerCsvParseResult:
    """Parse raw Nordnet or generic Norwegian brokerage CSV/TSV bytes into normalized rows."""
    _ = filename
    text, encoding = _decode_bytes(content)
    delim, h_idx, cmap, broker = _detect_dialect(text)
    stream = io.StringIO(text)
    for _ in range(h_idx + 1):
        if not stream.readline():
            break
    reader = csv.reader(stream, delimiter=delim)

    def cell(r: Sequence[str], k: str) -> str:
        idx = cmap.get(k)
        return _clean_csv_text(r[idx]) if idx is not None and idx < len(r) else ""

    entries: list[_Entry] = []
    physical_rows = 0
    try:
        for line_no, raw_row in enumerate(reader, start=h_idx + 2):
            physical_rows += 1
            if physical_rows > MAX_CSV_PHYSICAL_ROWS:
                raise InvalidOwnedSecurityError(
                    f"CSV-filen har mer enn {MAX_CSV_ROWS} rader. "
                    "Del eksporten opp i mindre perioder"
                )
            if len(raw_row) > MAX_CSV_COLUMNS:
                raise InvalidOwnedSecurityError(
                    "CSV-filen har for mange kolonner eller en ugyldig lang overskriftslinje"
                )
            if not any(c.strip() for c in raw_row):
                continue
            if len(entries) >= MAX_CSV_ROWS:
                raise InvalidOwnedSecurityError(
                    f"CSV-filen har mer enn {MAX_CSV_ROWS} rader. "
                    "Del eksporten opp i mindre perioder"
                )
            rt, raw_ccy = cell(raw_row, "tx_type"), cell(raw_row, "ccy").upper()
            ccy = raw_ccy if _CCY_RE.match(raw_ccy) else "NOK"
            fx = _parse_dec(cell(raw_row, "fx"))
            tot, fee, wht, warns, miss_fx = _to_nok(
                ccy,
                _parse_dec(cell(raw_row, "amount")),
                _parse_dec(cell(raw_row, "amount_nok")),
                abs(_parse_dec(cell(raw_row, "fee")) or ZERO),
                abs(_parse_dec(cell(raw_row, "wht")) or ZERO),
                fx,
            )
            qty = q6(abs(_parse_dec(cell(raw_row, "qty")) or _ZERO_QTY))
            ev_date = _parse_date(cell(raw_row, "trade_date")) or _parse_date(
                cell(raw_row, "book_date")
            )
            entries.append(
                _Entry(
                    line_no,
                    clean_ext_id(cell(raw_row, "ext_id")),
                    rt,
                    norm_tok(rt),
                    ev_date,
                    cell(raw_row, "name"),
                    clean_isin(cell(raw_row, "isin")),
                    qty,
                    _parse_dec(cell(raw_row, "price")),
                    tot,
                    fee,
                    wht,
                    ccy,
                    fx,
                    cell(raw_row, "note") or None,
                    bool(cell(raw_row, "cancelled")),
                    miss_fx,
                    warns,
                )
            )
    except csv.Error as error:
        raise InvalidOwnedSecurityError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error

    divs: dict[tuple[date, str], list[int]] = {}
    trades: dict[tuple[date, str], list[int]] = {}
    for i, e in enumerate(entries):
        ident = e.isin or norm_core(e.name)
        if e.cancelled or e.ev_date is None or not ident:
            continue
        if e.norm_type in _DIV:
            divs.setdefault((e.ev_date, ident), []).append(i)
        elif e.norm_type in _BUY or e.norm_type in _SELL:
            trades.setdefault((e.ev_date, ident), []).append(i)

    extra_wht: dict[int, list[_Entry]] = {}
    extra_fee: dict[int, list[_Entry]] = {}
    consumed: set[int] = set()
    for i, e in enumerate(entries):
        if e.cancelled or e.ev_date is None:
            continue
        key = (e.ev_date, e.isin or norm_core(e.name))
        if e.norm_type in _WHT and len(divs.get(key, ())) == 1:
            extra_wht.setdefault(divs[key][0], []).append(e)
            consumed.add(i)
        elif (
            e.norm_type in _FEE
            and len(trades.get(key, ())) == 1
            and entries[trades[key][0]].fee_nok == ZERO
        ):
            extra_fee.setdefault(trades[key][0], []).append(e)
            consumed.add(i)

    rows = [
        _to_row(e, broker, extra_wht.get(i, ()), extra_fee.get(i, ()))
        for i, e in enumerate(entries)
        if i not in consumed
    ]
    rows.sort(
        key=lambda r: (
            r.event_date or date.max,
            _KIND_ORDER.get(r.event_kind, 9),
            r.source_row_numbers[0],
        )
    )
    numbered = tuple(replace(r, row_index=i) for i, r in enumerate(rows, start=1))
    file_warns = (
        (_FILE_XFER_WARN,) if any(r.event_kind == "cash_transfer" for r in numbered) else ()
    )
    return BrokerCsvParseResult(
        broker,
        "Nordnet" if broker == "nordnet" else "Generisk megler-CSV",
        encoding,
        delim,
        len(entries),
        numbered,
        file_warns,
    )
