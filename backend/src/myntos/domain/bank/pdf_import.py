"""Deterministic and optional KI-assisted PDF bank statement parser for Norwegian banks.

Reads digital PDFs (DNB, SpareBank 1, Nordea, Sbanken, Folio, generic) into
:class:`camt.ParsedEntry` using isolated text extraction, exact ``Decimal``
arithmetic, honest ``has_verified_balance``, and opt-in KI fallback.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from myntos.core.clock import oslo_today
from myntos.core.i18n import current_language
from myntos.domain.bank import camt, csv_import
from myntos.domain.bank.errors import InvalidBankStatementError, UnsupportedStatementCurrencyError
from myntos.domain.bilag import text as bilag_text
from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, PDF_CONTENT_TYPE, PDF_MAGIC
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.domain.ledger.posting import ZERO

PDF_CAMT_VERSION = "pdf-v1"
MAX_PDF_PAGES = 50
MAX_PDF_ENTRIES = 10_000
AI_TEXT_MAX_CHARS = 32_000
_ORE = Decimal("0.01")
_TAIL_SCAN_WINDOW = 64

ExtractionMethod = Literal["deterministic", "ai_assisted"]
AiExtractFn = Callable[[str], Awaitable[str | None]]

_D = r"\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{2,4}"
_SIGN = r"(?:[+\-\u2212\u2013][ \u00a0]?)?"
_ACCT_LBL = re.compile(r"\b(?:kontonummer|kontonr\.?|konto|account|iban)\b", re.I)
_IBAN_RE = re.compile(r"\bNO\d{2}(?:[ .]?\d){11}\b", re.I)
_PERIOD_RE = re.compile(rf"({_D})\s*(?:[-\u2013]|til|to)\s*({_D})", re.I)
_FULL_DATE = re.compile(rf"\b({_D})\b")
_YEAR_RE = re.compile(r"\b(20\d{2}|19\d{2})\b")
_CCY_RE = re.compile(r"\b(?:valuta|currency|beløp i|belop i)\s*:?\s*([A-Z]{3})\b", re.I)
_OPEN_RE = re.compile(
    r"\b(?:inngående (?:saldo|balanse)|inngaende saldo|saldo fra forrige(?:\s+\w+){0,2}|"
    r"startsaldo|åpningssaldo|opening balance)\b",
    re.I,
)
_CLOSE_RE = re.compile(
    r"\b(?:utgående (?:saldo|balanse)|utgaende saldo|ny saldo|sluttsaldo|"
    r"closing balance|saldo ved periodens slutt)\b",
    re.I,
)
_SKIP_RE = re.compile(
    r"^(?:side\s+\d+\s+av\s+\d+|page\s+\d+\s+of\s+\d+|sum\b|totalt?\b|antall transaksjoner\b|"
    r"overført (?:til|fra)\b|kontoutskrift\b|utskriftsdato\b|periode\b|valuta\b|"
    r"kontonummer\b|kontonr\b|org\.?\s*nr\b|iban\b|bic\b|swift\b)",
    re.I,
)
_UNBOOKED_HDR = re.compile(
    r"\b(?:reserverte\s+\w+|ikke\s+bokførte|ubokførte|pending\s+transactions)\b", re.I
)
_UNBOOKED_ROW = re.compile(r"\b(?:reservert|ikke\s+bokført|ubokført|pending)\b", re.I)
_LEAD_DATE = re.compile(rf"^\s*({_D}|\d{{1,2}}\.\d{{1,2}}\.?)(?=\s+)")
_TRAIL_DATE = re.compile(rf"(?:^|(?<=\s))({_D}|\d{{1,2}}\.\d{{1,2}}\.?)$")
_COMMA_TAIL = re.compile(
    rf"(?:^|(?<=\s))({_SIGN}(?:\d{{1,3}}(?:[ \u00a0\u202f.]\d{{3}})+|\d+),\d{{2}}-?)\s*$"
)
_DOT_TAIL = re.compile(rf"(?:^|(?<=\s))({_SIGN}(?:\d{{1,3}}(?:,\d{{3}})+|\d+)\.\d{{2}}-?)\s*$")
_DASH_TAIL = re.compile(r"(?:^|(?<=\s))([-\u2013])\s*$")
_TRAIL_CCY = re.compile(r"(?:^|(?<=\s))(?:NOK|EUR|USD|GBP|SEK|DKK|CHF|KR\.?)$", re.I)
_REF_RE = re.compile(
    r"\b(?:arkivreferanse|arkivref\.?|bankreferanse|referanse|ref\.?)\s*[:#-]?\s*([A-Za-z0-9._/-]{3,64})",
    re.I,
)
_CP_LBL = re.compile(r"^(?:fra|til|motpart|mottaker|betaler)\s*:\s*(\S.*)$", re.I)
_ARCH_CODE = re.compile(r"^([A-Z]{2,6}[-/]\d{3,16}|\d{7,16})\s+(\S.*)$")
_PREFIX_CP = re.compile(
    r"^(?:varekj[øo]p|kortkj[øo]p|avtalegiro|betaling(?:\s+til)?|leverand[øo]rbetaling|"
    r"innbetaling(?:\s+fra)?|overf[øo]ring\s+(?:til|fra))\s+(\S.*)$",
    re.I,
)
_IN_HINT = re.compile(
    r"innbetaling|overf[øo]ring fra|fra kunde|vipps oppgj[øo]r|stripe utbetaling|"
    r"kreditrente|renteinntekt|refusjon|tilbakebetaling|kreditnota|giro inn|l[øo]nn",
    re.I,
)
_OUT_HINT = re.compile(
    r"varekj[øo]p|kortkj[øo]p|avtalegiro|betaling|leverand[øo]rbetaling|utbetaling til|"
    r"overf[øo]ring til|vipps til|gebyr|kontohold|kortavgift|debetrente|rentekostnad|"
    r"skattetrekk|str[øo]mregning|husleie|giro ut|trekk",
    re.I,
)


@dataclass(frozen=True)
class ParsedPdfStatement:
    """Result of parsing a Norwegian bank statement PDF before DB deduplication."""

    detected_bank: str
    detected_account_number: str | None
    from_date: date
    to_date: date
    currency: str
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    has_verified_balance: bool
    extraction_method: ExtractionMethod
    page_count: int
    entries: tuple[camt.ParsedEntry, ...]
    skipped_unbooked: int
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class _TableHeader:
    has_split: bool = False
    has_balance: bool = False
    has_archive_ref: bool = False
    ut_col: int | None = None
    inn_col: int | None = None


def display_pdf_name(filename: str | None) -> str:
    """Sanitise an uploaded PDF bank statement filename while preserving ``.pdf``."""
    raw = (filename or "").strip()
    cleaned = sanitise_filename(raw, content_type=PDF_CONTENT_TYPE) if raw else ""
    return "kontoutskrift.pdf" if not cleaned else (cleaned if "." in cleaned else f"{cleaned}.pdf")


def validate_pdf_bytes(content: bytes) -> None:
    """Verify non-empty bytes, attachment ceiling, and ``%PDF-`` magic header."""
    if not content or not content.strip():
        raise InvalidBankStatementError("filen er tom")
    if len(content) > MAX_ATTACHMENT_BYTES:
        mb = MAX_ATTACHMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {mb} MB")
    if not content.startswith(PDF_MAGIC):
        raise InvalidBankStatementError(
            "filen er ikke en gyldig PDF-fil (mangler %PDF-signatur). Last opp en PDF-kontoutskrift"
        )


def verify_balances(
    opening: Decimal | None, closing: Decimal | None, entries: Sequence[camt.ParsedEntry]
) -> bool:
    """True only when both balances exist and ``opening + sum(signed) == closing`` exactly."""
    if opening is None or closing is None:
        return False
    if (
        not opening.is_finite()
        or not closing.is_finite()
        or abs(opening.adjusted()) > 15
        or abs(closing.adjusted()) > 15
    ):
        return False
    try:
        net = sum(
            (e.amount if e.direction == CashFlowDirection.INN else -e.amount for e in entries),
            start=ZERO,
        ).quantize(_ORE)
        return (opening + net).quantize(_ORE) == closing.quantize(_ORE)
    except InvalidOperation:
        return False


def _find_account(text: str) -> str | None:
    for m in _IBAN_RE.finditer(text):
        with contextlib.suppress(InvalidBankAccountError):
            return validate_bank_account(m.group(0))
    return csv_import._extract_account_from_text(text)


def _has_sign(raw: str) -> bool:
    return raw.strip().startswith(("+", "-", "\u2212", "\u2013", "(")) or raw.strip().endswith("-")


def _row_date(raw: str, year: int, p_start: date | None, p_end: date | None) -> date | None:
    s = raw.strip().rstrip(".")
    if (full := csv_import._parse_date(s)) is not None:
        return full
    if not (m := re.match(r"^(\d{1,2})\.(\d{1,2})$", s)):
        return None
    day, month = int(m.group(1)), int(m.group(2))
    yr = (
        (p_start.year if month >= p_start.month else p_end.year)
        if (p_start and p_end and p_start.year < p_end.year)
        else year
    )
    with contextlib.suppress(ValueError):
        return date(yr, month, day)
    return None


_BANK_PATTERNS = (
    ("Sbanken", r"sbanken"),
    ("SpareBank 1", r"sparebank\s*1|sr-bank"),
    ("Nordea", r"nordea"),
    ("Folio", r"folio\.no|folio as|\bfolio\b"),
    ("DNB", r"dnb bank|dnb\.no|\bdnb\b"),
)


def _detect_bank(text: str) -> str:
    low = text[:4000].casefold()
    return next((name for name, pat in _BANK_PATTERNS if re.search(pat, low)), "Generisk PDF")


def _extract_meta(
    lines: Sequence[str], text: str
) -> tuple[str | None, date | None, date | None, int, bool, Decimal | None, Decimal | None]:
    acct = next((f for ln in lines[:60] if _ACCT_LBL.search(ln) and (f := _find_account(ln))), None)
    acct = acct or _find_account("\n".join(lines[:40]))
    p_start = p_end = None
    def_year, assumed = oslo_today().year, True
    if m := _PERIOD_RE.search(text):
        d1, d2 = csv_import._parse_date(m.group(1)), csv_import._parse_date(m.group(2))
        if d1 and d2 and d2 >= d1:
            p_start, p_end, def_year, assumed = d1, d2, d2.year, False
    if assumed:
        for fm in _FULL_DATE.finditer(text[:3000]):
            if fd := csv_import._parse_date(fm.group(1)):
                def_year, assumed = fd.year, False
                break
        if assumed and (ym := _YEAR_RE.search(text[:2000])):
            def_year, assumed = int(ym.group(1)), False
    opening = closing = None
    for line in lines:
        is_open = opening is None and _OPEN_RE.search(line) is not None
        if not is_open and _CLOSE_RE.search(line) is None:
            continue
        no_dt = _IBAN_RE.sub(
            " ", csv_import._ACCOUNT_CANDIDATE_RE.sub(" ", _FULL_DATE.sub(" ", line))
        )
        cleaned = _TRAIL_CCY.sub("", no_dt.rstrip()).strip()
        for pat in (_COMMA_TAIL, _DOT_TAIL):
            if hit := _match_tail_amount(cleaned, pat):
                if (val := csv_import._parse_decimal(hit[0])) is not None:
                    opening, closing = (val, closing) if is_open else (opening, val)
                break
    return acct, p_start, p_end, def_year, assumed, opening, closing


def _detect_header(line: str) -> _TableHeader | None:
    low = line.casefold()
    if not any(t in low for t in ("dato", "bokført", "bokfort", "date")):
        return None
    ut_m = re.search(r"\but(?:\s+(?:fra|av)\s+konto)?\b", low)
    inn_m = re.search(r"\binn(?:\s+(?:på|pa)\s+konto)?\b", low)
    if not (any(t in low for t in ("beløp", "belop", "amount")) or (ut_m and inn_m)):
        return None
    spaced = bool(ut_m and inn_m and (inn_m.start() - ut_m.end()) >= 2)
    u_pos = ut_m.start() if (ut_m and spaced) else None
    i_pos = inn_m.start() if (inn_m and spaced) else None
    bal = bool(re.search(r"\b(?:saldo|balance)\b", low))
    ref = bool(re.search(r"\b(?:arkivref|arkivreferanse)\b", low))
    return _TableHeader(bool(ut_m and inn_m), bal, ref, u_pos, i_pos)


def _match_tail_amount(text: str, pat: re.Pattern[str]) -> tuple[str, int, int] | None:
    """Match a right-anchored amount pattern over at most the trailing 64 chars."""
    if len(text) <= _TAIL_SCAN_WINDOW:
        m = pat.search(text)
        return (m.group(1), m.start(1), m.start()) if m else None
    offset = len(text) - _TAIL_SCAN_WINDOW
    window = text[offset:]
    if not text[offset - 1].isspace():
        ws = re.search(r"\s", window)
        if ws is None:
            return None
        offset += ws.start()
        window = text[offset:]
    m = pat.search(window)
    if m is None:
        return None
    return m.group(1), offset + m.start(1), offset + m.start()


def _pop_right_tokens(
    seg: str, base: int, prefer_comma: bool
) -> tuple[str, list[tuple[str, int, int]]]:
    work = _TRAIL_CCY.sub("", seg.rstrip()).rstrip()
    tokens: list[tuple[str, int, int]] = []
    pats = (_COMMA_TAIL,) if prefer_comma else (_DOT_TAIL, _COMMA_TAIL)
    for _ in range(3):
        hit = next((found for p in pats if (found := _match_tail_amount(work, p))), None)
        if (
            hit is None
            and (dm := _DASH_TAIL.search(work[-8:]))
            and (
                tokens
                or any(
                    _match_tail_amount(work[: len(work) - len(work[-8:]) + dm.start()].rstrip(), p)
                    for p in pats
                )
            )
        ):
            dash_off = len(work) - len(work[-8:])
            hit = (dm.group(1), dash_off + dm.start(1), dash_off + dm.start())
        if hit is None:
            break
        tok_str, s_pos, cut_at = hit
        before = work[:cut_at]
        work = before.rstrip()
        tokens.append((tok_str, base + s_pos, len(before) - len(work)))
    tokens.reverse()
    return work, tokens


def _dir_hint(desc: str) -> CashFlowDirection:
    if _IN_HINT.search(desc):
        return CashFlowDirection.INN
    return CashFlowDirection.UT if _OUT_HINT.search(desc) else CashFlowDirection.INN


def _signed_dir(val: Decimal) -> CashFlowDirection:
    return CashFlowDirection.INN if val > ZERO else CashFlowDirection.UT


def _resolve_amount(
    tokens: list[tuple[str, int, int]], hdr: _TableHeader, prev_bal: Decimal | None, desc: str
) -> tuple[Decimal, CashFlowDirection, Decimal | None] | None:
    p = [
        (None if t in {"-", "\u2013"} else csv_import._parse_decimal(t), t, c, g)
        for t, c, g in tokens
    ]
    if len(p) == 3:
        u, i, b = p[0][0], p[1][0], p[2][0]
        if u and not i:
            return abs(u), CashFlowDirection.UT, b
        return (abs(i), CashFlowDirection.INN, b) if (i and not u) else None
    if len(p) == 2:
        (v1, r1, _, _), (v2, _, _, _) = p
        if (v1 is None or v2 is None) or (
            hdr.has_split and not hdr.has_balance and (v1 == ZERO or v2 == ZERO)
        ):
            if v1 and not v2:
                return abs(v1), CashFlowDirection.UT, None
            return (abs(v2), CashFlowDirection.INN, None) if (v2 and not v1) else None
        if not v1 or v2 is None:
            return None
        if _has_sign(r1):
            return abs(v1), _signed_dir(v1), v2
        if prev_bal is not None and (prev_bal + abs(v1)).quantize(_ORE) == v2:
            return abs(v1), CashFlowDirection.INN, v2
        if prev_bal is not None and (prev_bal - abs(v1)).quantize(_ORE) == v2:
            return abs(v1), CashFlowDirection.UT, v2
        return abs(v1), _dir_hint(desc), v2

    val, raw, col, gap = p[0]
    if not val:
        return None
    if _has_sign(raw):
        return abs(val), _signed_dir(val), None
    if hdr.has_split and hdr.ut_col is not None and hdr.inn_col is not None and gap >= 6:
        du, di = abs(col - hdr.ut_col), abs(col - hdr.inn_col)
        if abs(du - di) >= 4:
            return abs(val), (CashFlowDirection.UT if du < di else CashFlowDirection.INN), None
    return abs(val), _dir_hint(desc), None


def _parse_deterministic(
    text: str, *, page_count: int, default_currency: str = camt.NOK
) -> ParsedPdfStatement:
    lines = [ln.rstrip() for ln in text.splitlines()]
    bank = _detect_bank(text)
    acct, p_start, p_end, def_year, assumed, open_bal, close_bal = _extract_meta(lines, text)
    ccy = (default_currency or camt.NOK).upper()
    if cm := _CCY_RE.search(text[:3000]):
        ccy = cm.group(1).upper()
    if ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
        raise UnsupportedStatementCurrencyError(
            f"kontoutskriften er i {ccy}, som ikke er en støttet kontoutskriftsvaluta"
        )
    prefer_comma = bool(re.search(r"\d,\d{2}(?!\d)", text))
    hdr, in_unbooked, skipped, prev_bal = _TableHeader(), False, 0, open_bal
    entries: list[camt.ParsedEntry] = []

    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if _UNBOOKED_HDR.search(s):
            in_unbooked = True
            continue
        if (found_hdr := _detect_header(raw)) is not None:
            hdr, in_unbooked = found_hdr, False
            continue
        if _OPEN_RE.search(s) or _CLOSE_RE.search(s) or _SKIP_RE.match(s):
            continue
        if (dm := _LEAD_DATE.match(raw)) is None:
            if not in_unbooked and entries:
                prev, rm, cpm = entries[-1], _REF_RE.search(s), _CP_LBL.match(s)
                extra = " ".join(s.split())
                rem = (f"{prev.remittance} | {extra}" if prev.remittance else extra)[:1000]
                ref_c = prev.bank_reference or (rm.group(1)[:128] if rm else None)
                cp_c = prev.counterparty_name or (cpm.group(1).strip()[:255] if cpm else None)
                entries[-1] = replace(
                    prev,
                    kid=prev.kid or csv_import._extract_kid(None, s),
                    bank_reference=ref_c,
                    counterparty_name=cp_c,
                    remittance=rem,
                )
            continue
        if in_unbooked or _UNBOOKED_ROW.search(s):
            skipped += 1
            continue
        if (bdate := _row_date(dm.group(1), def_year, p_start, p_end)) is None:
            continue
        mid_raw, tokens = _pop_right_tokens(raw[dm.end() :], dm.end(), prefer_comma)
        if not tokens:
            continue
        mid, vdate = mid_raw.strip(), None
        for lead, rx in ((True, _LEAD_DATE), (False, _TRAIL_DATE)):
            vm = (rx.match(mid) if lead else rx.search(mid)) if vdate is None else None
            if vm and (pvd := _row_date(vm.group(1), def_year, p_start, p_end)):
                vdate, mid = pvd, (mid[vm.end() :] if lead else mid[: vm.start()]).strip()
        if _OPEN_RE.search(mid) or _CLOSE_RE.search(mid):
            continue
        if (res := _resolve_amount(tokens, hdr, prev_bal, mid or raw)) is None:
            continue
        amt, direction, run_bal = res
        if run_bal is not None:
            prev_bal = run_bal
        elif prev_bal is not None:
            delta = amt if direction == CashFlowDirection.INN else -amt
            prev_bal = (prev_bal + delta).quantize(_ORE)
        ref = None
        if hdr.has_archive_ref and (am := _ARCH_CODE.match(mid)):
            ref, mid = am.group(1)[:128], am.group(2).strip()
        elif rm := _REF_RE.search(mid):
            ref = rm.group(1)[:128]
        desc = csv_import._clean_text(mid, limit=1000)
        cp = m.group(1).strip()[:255] if (desc and (m := _PREFIX_CP.match(desc))) else None
        kid = csv_import._extract_kid(None, desc)
        entries.append(
            camt.ParsedEntry(
                bdate, vdate, amt.quantize(_ORE), direction, ccy, cp, desc, kid, None, ref, None
            )
        )
        if len(entries) > MAX_PDF_ENTRIES:
            raise InvalidBankStatementError(
                f"PDF-filen har flere enn {MAX_PDF_ENTRIES} transaksjoner. "
                "Importer en kortere periode"
            )

    has_ver = verify_balances(open_bal, close_bal, entries)
    warns: list[str] = []
    if assumed and entries:
        warns.append(
            f"Fant ikke årstall i PDF-kontoutskriften og brukte {def_year}. "
            "Kontroller datoene før du importerer."
        )
    if open_bal is None or close_bal is None:
        warns.append(
            "PDF-kontoutskriften mangler tydelig inngående eller utgående saldo. Bevegelsene "
            "importeres som vanlig, men saldoen lagres ikke som bekreftet sluttbeholdning."
        )
    elif not has_ver:
        warns.append(
            "Saldoen i PDF-kontoutskriften stemmer ikke med summen av transaksjonene. "
            "Kontroller linjene nøye før import; saldoen lagres ikke som bekreftet sluttbeholdning."
        )
    if skipped > 0:
        warns.append(
            f"{skipped} reserverte eller ubokførte linjer ble utelatt og importeres "
            "når banken har bokført dem."
        )
    dates = [e.booking_date for e in entries]
    from_d = min([d for d in (p_start, min(dates) if dates else None) if d], default=oslo_today())
    to_d = max([d for d in (p_end, max(dates) if dates else None) if d], default=from_d)
    meta = (bank, acct, from_d, to_d, ccy, open_bal, close_bal, has_ver)
    return ParsedPdfStatement(
        *meta, "deterministic", page_count, tuple(entries), skipped, tuple(warns)
    )


_AI_SCHEMA = (
    '{"bank":"str","account_number":"11 digits|null","currency":"NOK",'
    '"opening_balance":"decimal str|null","closing_balance":"decimal str|null",'
    '"transactions":[{"booking_date":"YYYY-MM-DD","value_date":"YYYY-MM-DD|null",'
    '"direction":"inn|ut","amount":"positive decimal str","counterparty_name":"str|null",'
    '"remittance":"str|null","kid":"digits|null","bank_reference":"str|null"}]}'
)


def build_ai_extraction_prompts(statement_text: str) -> tuple[str, str]:
    """Build ``(system, prompt)`` in the active request language (English or Norwegian Bokmål)."""
    clipped = statement_text[:AI_TEXT_MAX_CHARS]
    if current_language() == "en":
        return (
            "Extract structured transactions from a Norwegian bank statement PDF text. Reply "
            "with ONLY one valid JSON object. Never invent rows or balances; use decimal strings.",
            f"Extract the bank statement into JSON:\n{_AI_SCHEMA}\n\nStatement text:\n{clipped}",
        )
    return (
        "Hent ut strukturerte transaksjoner fra tekst i en norsk bankkontoutskrift (PDF). Svar "
        "med KUN ett gyldig JSON-objekt. Ikke finn på rader eller saldoer; bruk desimalstrenger.",
        f"Hent ut kontoutskriften i JSON:\n{_AI_SCHEMA}\n\nTekst fra kontoutskrift:\n{clipped}",
    )


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"unsupported JSON constant: {token}")


def _dec_value(val: object) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        if not val.is_finite() or abs(val.adjusted()) > 15:
            return None
        try:
            return val.quantize(_ORE, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return None
    return csv_import._parse_decimal(val) if isinstance(val, str) else None


def _parse_ai_json(
    raw_json: str, *, bank: str, acct: str | None, ccy_fb: str, page_count: int
) -> ParsedPdfStatement | None:
    cleaned = raw_json.replace("\x00", "").strip()
    if fence := re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL):
        cleaned = fence.group(1)
    try:
        payload = json.loads(
            cleaned,
            parse_float=Decimal,
            parse_int=Decimal,
            parse_constant=_reject_json_constant,
        )
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("transactions"), list):
        return None
    ccy = str(payload.get("currency") or ccy_fb).strip().upper()
    if ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
        return None
    if isinstance(payload.get("account_number"), str) and payload["account_number"].strip():
        with contextlib.suppress(InvalidBankAccountError):
            acct = validate_bank_account(payload["account_number"])
    open_bal = _dec_value(payload.get("opening_balance"))
    close_bal = _dec_value(payload.get("closing_balance"))
    entries: list[camt.ParsedEntry] = []
    for item in payload["transactions"][:MAX_PDF_ENTRIES]:
        if not isinstance(item, dict):
            continue
        bdate = csv_import._parse_date(str(item.get("booking_date") or ""))
        amt = _dec_value(item.get("amount"))
        if bdate is None or not amt:
            continue
        vdate = csv_import._parse_date(str(item["value_date"])) if item.get("value_date") else None
        dr = str(item.get("direction") or "").strip().lower()
        direction = (
            CashFlowDirection.INN
            if dr in {"inn", "in", "credit", "kredit"}
            else (
                CashFlowDirection.UT if dr in {"ut", "out", "debit", "debet"} else _signed_dir(amt)
            )
        )
        cp = csv_import._clean_text(str(item.get("counterparty_name") or ""), limit=255)
        rem = csv_import._clean_text(str(item.get("remittance") or ""), limit=1000)
        kid = csv_import._extract_kid(str(item.get("kid") or ""))
        ref = csv_import._clean_text(str(item.get("bank_reference") or ""), limit=128)
        entries.append(
            camt.ParsedEntry(
                bdate, vdate, abs(amt).quantize(_ORE), direction, ccy, cp, rem, kid, None, ref, None
            )
        )
    if not entries:
        return None
    has_ver = verify_balances(open_bal, close_bal, entries)
    warns = [
        "Transaksjonene ble tolket med KI-hjelp fordi PDF-formatet ikke kunne leses fullstendig "
        "deterministisk. Kontroller datoer, beløp og fortegn nøye før du importerer."
    ]
    if not has_ver:
        warns.append(
            "Saldoen i PDF-kontoutskriften kunne ikke bekreftes eksakt mot de KI-tolkede linjene "
            "og lagres derfor ikke som bekreftet sluttbeholdning."
        )
    dates = [e.booking_date for e in entries]
    raw_bank = payload.get("bank")
    name = (
        csv_import._clean_text(raw_bank, limit=80) if isinstance(raw_bank, str) else None
    ) or bank[:80]
    meta = (name, acct, min(dates), max(dates), ccy, open_bal, close_bal, has_ver)
    return ParsedPdfStatement(*meta, "ai_assisted", page_count, tuple(entries), 0, tuple(warns))


async def parse_pdf_statement(
    content: bytes, *, default_currency: str = camt.NOK, ai_extract_fn: AiExtractFn | None = None
) -> ParsedPdfStatement:
    """Validate and parse a bank statement PDF deterministically, with optional KI fallback."""
    validate_pdf_bytes(content)
    ext = await bilag_text.extract_text_isolated(content, max_pages=MAX_PDF_PAGES)
    if ext.encrypted:
        raise InvalidBankStatementError(
            "PDF-filen er passordbeskyttet og kan ikke leses. "
            "Fjern passordbeskyttelsen eller last ned camt.053 eller CSV fra nettbanken"
        )
    if ext.unreadable:
        raise InvalidBankStatementError(
            "kunne ikke lese PDF-filen. Kontroller at filen ikke er skadet, "
            "eller last ned camt.053 eller CSV fra nettbanken"
        )
    if ext.is_empty:
        raise InvalidBankStatementError(
            "PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). "
            "Last ned en digital kontoutskrift som PDF, CSV eller camt.053 fra nettbanken"
        )
    clean_text = ext.text.replace("\x00", "")
    det = _parse_deterministic(
        clean_text, page_count=ext.page_count, default_currency=default_currency
    )
    bal_bad = (
        det.opening_balance is not None
        and det.closing_balance is not None
        and not det.has_verified_balance
    )
    ai_attempted = False
    if (not det.entries or bal_bad) and ai_extract_fn is not None:
        raw = await ai_extract_fn(clean_text[:AI_TEXT_MAX_CHARS])
        if raw:
            ai_attempted = True
            ai_res = _parse_ai_json(
                raw,
                bank=det.detected_bank,
                acct=det.detected_account_number,
                ccy_fb=det.currency,
                page_count=ext.page_count,
            )
            if ai_res is not None and (not det.entries or ai_res.has_verified_balance):
                return ai_res
    if not det.entries:
        tail = (
            ", heller ikke med KI-tolkning. Last ned camt.053 eller CSV fra nettbanken i stedet"
            if ai_attempted
            else ". Kontroller at filen er en digital kontoutskrift, eller last ned camt.053 "
            "eller CSV fra nettbanken"
        )
        raise InvalidBankStatementError(f"fant ingen bokførte transaksjoner i PDF-filen{tail}")
    return det
