"""Deterministic local metadata extraction for Mottatt receipts and PDF invoices.

Zero AI and zero network calls: extracts best-effort NOK gross amount, document
date, vendor name, invoice number, KID, and credit-note indicator purely from
the PDF's embedded text layer (when present, read inside the bounded subprocess
in :mod:`myntos.domain.bilag.text`), email subject/body excerpt, sender name,
and filename.

**Why local hints exist:** when a user forwards a PDF bill or uploads a folder
of receipts into ``Mottatt``, ``Bankavstemming`` can immediately rank which
unhandled receipt belongs to each bank transaction without waiting for an LLM
or sending a single byte outside Myntos. Scanned phone photos without a PDF text
layer simply leave uncertain fields ``None`` and still match via filename,
subject, sender name, and date proximity.

When an optional in-process plugin provides :func:`myntos.ext.interpret_mail_pdf`
(also purely local deterministic Python heuristics), its structured reading is
used first and filled in with the standalone regex rules below so standalone
Myntos has full matching capability on its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from myntos import ext
from myntos.core.clock import utc_now
from myntos.domain.bilag import text as bilag_text
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.ledger.posting import ZERO

_ORE = Decimal("0.01")
_MAX_PLAUSIBLE_AMOUNT = Decimal("100000000.00")
_MIN_DATE = date(2000, 1, 1)

# Foreign currency tokens that disqualify an unlabeled amount from being treated
# as NOK unless NOK / kr is explicitly attached to the matched total line.
_FOREIGN_CURRENCY_RE = re.compile(r"(?i)(?:\b(?:EUR|USD|GBP|SEK|DKK|CHF|PLN|CAD|AUD|JPY)\b|[€$£])")
_DECLARED_FOREIGN_CURRENCY_RE = re.compile(
    r"(?i)\b(?:valuta|currency)\s*[:=]?\s*(?:EUR|USD|GBP|SEK|DKK|CHF|PLN|CAD|AUD|JPY)\b"
)
_NOK_MARKER_RE = re.compile(r"(?i)(?:\bNOK\b|\bkr\.?(?=\s|\d|$))")

# Amount patterns (Norwegian "1 250,00" / "1.250,00" / "250,-" and standard "1,250.00").
_AMOUNT_PATTERN = (
    r"(?:(?:NOK|kr\.?)\s*)?"
    r"(\d{1,3}(?:[\s\u00a0.]\d{3})+,\d{2}"
    r"|\d{1,3}(?:,\d{3})+\.\d{2}"
    r"|\d+,\d{2}"
    r"|\d+\.\d{2}"
    r"|\d{1,3}(?:[\s\u00a0]\d{3})+(?:,-|,\s*-)"
    r"|\d+(?:,-|,\s*-))"
    r"(?:\s*(?:NOK|kr\.?))?"
)

# Priority-ordered total labels: specific payable labels outrank generic "Sum".
_TOTAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"(?im)^\s*(?:totalt\s+å\s+betale|beløp\s+å\s+betale|sum\s+å\s+betale|å\s+betale"
        rf"|total\s+amount\s+due|amount\s+due|balance\s+due)\b[^\n\r\d]{{0,30}}{_AMOUNT_PATTERN}"
    ),
    re.compile(
        rf"(?im)\b(?:totalt\s+å\s+betale|beløp\s+å\s+betale|sum\s+å\s+betale|å\s+betale"
        rf"|totalbeløp|totalt\s+inkl\.?\s*mva|sum\s+inkl\.?\s*mva|total\s+inkl\.?\s*mva"
        rf"|grand\s+total|total\s+amount\s+due|amount\s+due)\b[^\n\r\d]{{0,30}}{_AMOUNT_PATTERN}"
    ),
    re.compile(
        rf"(?im)^\s*(?:totalt|total|sum\s+nok|sum\s+kr|sum)\b[^\n\r\d]{{0,25}}{_AMOUNT_PATTERN}"
    ),
    re.compile(rf"(?im)\b(?:totalt|total|beløp)\b[^\n\r\d]{{0,20}}{_AMOUNT_PATTERN}"),
)

_LABELED_DATE_RE = re.compile(
    r"(?i)\b(?:fakturadato|utstedelsesdato|kjøpsdato|kvitteringsdato|betalingsdato"
    r"|bilagsdato|dato|invoice\s*date|issue\s*date|date)\b[^\n\r\d]{0,16}"
    r"(?:(\d{4})-(\d{2})-(\d{2})|(\d{1,2})[./](\d{1,2})[./](\d{2,4}))"
)
_FILENAME_DATE_RE = re.compile(
    r"(?<!\d)(?:(20\d{2})[-_.](\d{2})[-_.](\d{2})|(\d{2})[.](\d{2})[.](20\d{2}))(?!\d)"
)
_KID_RE = re.compile(
    r"(?i)\b(?:kid(?:-?nummer|-?nr\.?)?|betalingsreferanse)\b[^\n\r\d]{0,16}(\d[\d\s]{1,28}\d)"
)
_INVOICE_NO_RE = re.compile(
    r"(?i)\b(?:faktura\s*nr\.?|fakturanummer|kreditnota\s*nr\.?|kreditnotanummer"
    r"|invoice\s*(?:no\.?|number|#))\b[^\n\rA-Za-z0-9]{0,12}([A-Za-z0-9][A-Za-z0-9/_-]{1,39})"
)
_CREDIT_NOTE_RE = re.compile(r"(?i)\b(?:kreditnota|credit\s*note)\b")

_INVALID_INVOICE_WORDS = frozenset(
    {
        "dato",
        "date",
        "side",
        "page",
        "nok",
        "eur",
        "usd",
        "mva",
        "vat",
        "sum",
        "total",
        "totalt",
        "forfall",
        "kid",
        "konto",
    }
)
_GENERIC_NAMES = frozenset(
    {
        "faktura",
        "invoice",
        "kvittering",
        "receipt",
        "bilag",
        "vedlegg",
        "attachment",
        "document",
        "dokument",
        "scan",
        "skann",
        "img",
        "image",
        "photo",
        "bilde",
        "pdf",
        "untitled",
        "uten navn",
        "noreply",
        "no-reply",
        "billing",
        "post",
        "regnskap",
        "order",
        "ordre",
        "bekreftelse",
        "confirmation",
        "forwarded message",
        "videresendt melding",
        "original message",
        "opprinnelig melding",
        "epostkvittering",
        "e-postkvittering",
    }
)


@dataclass(frozen=True)
class ExtractedReceiptHints:
    """Deterministic hints extracted from a Mottatt document without AI or network."""

    gross_amount: Decimal | None = None
    doc_date: date | None = None
    vendor: str | None = None
    invoice_number: str | None = None
    kid: str | None = None
    is_credit_note: bool = False


def _parse_amount_str(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace("\u00a0", "").replace(" ", "")
    if cleaned.endswith(",-"):
        cleaned = cleaned[:-2] + ".00"
    elif "," in cleaned and "." in cleaned:
        # Decide decimal separator by whichever occurs last: "1.250,00" vs "1,250.00".
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= ZERO or value > _MAX_PLAUSIBLE_AMOUNT:
        return None
    return value.quantize(_ORE)


def _extract_nok_amount(text: str, *, declared_foreign: bool = False) -> Decimal | None:
    if not text.strip():
        return None
    has_declared_foreign = declared_foreign or bool(_DECLARED_FOREIGN_CURRENCY_RE.search(text))
    for pattern in _TOTAL_PATTERNS:
        matches = list(pattern.finditer(text))
        # Walk matches in reverse: invoice totals usually sit near the bottom of the page.
        for match in reversed(matches):
            span_start = max(0, match.start() - 12)
            span_end = min(len(text), match.end() + 12)
            context_slice = text[span_start:span_end]
            if (
                has_declared_foreign or _FOREIGN_CURRENCY_RE.search(context_slice)
            ) and not _NOK_MARKER_RE.search(context_slice):
                continue
            parsed = _parse_amount_str(match.group(1))
            if parsed is not None:
                return parsed
    return None


def _build_plausible_date(year: int, month: int, day: int, *, today: date) -> date | None:
    if year < 100:
        year += 2000
    try:
        candidate = date(year, month, day)
    except ValueError:
        return None
    if candidate < _MIN_DATE or candidate > today + timedelta(days=366):
        return None
    return candidate


def _extract_date(text: str, filename: str, *, today: date) -> date | None:
    if text:
        for match in _LABELED_DATE_RE.finditer(text):
            if match.group(1) is not None:
                candidate = _build_plausible_date(
                    int(match.group(1)), int(match.group(2)), int(match.group(3)), today=today
                )
            else:
                candidate = _build_plausible_date(
                    int(match.group(6)), int(match.group(5)), int(match.group(4)), today=today
                )
            if candidate is not None:
                return candidate
    if filename:
        fn_match = _FILENAME_DATE_RE.search(filename)
        if fn_match is not None:
            if fn_match.group(1) is not None:
                return _build_plausible_date(
                    int(fn_match.group(1)),
                    int(fn_match.group(2)),
                    int(fn_match.group(3)),
                    today=today,
                )
            return _build_plausible_date(
                int(fn_match.group(6)),
                int(fn_match.group(5)),
                int(fn_match.group(4)),
                today=today,
            )
    return None


def _extract_kid(text: str) -> str | None:
    if not text:
        return None
    for match in _KID_RE.finditer(text):
        digits = "".join(ch for ch in match.group(1) if ch.isdigit())
        if 2 <= len(digits) <= 25 and set(digits) != {"0"}:
            return digits
    return None


def _extract_invoice_number(text: str) -> str | None:
    if not text:
        return None
    for match in _INVOICE_NO_RE.finditer(text):
        token = match.group(1).strip(" .,:;")
        if len(token) < 2 or token.casefold() in _INVALID_INVOICE_WORDS:
            continue
        if not any(ch.isdigit() for ch in token):
            continue
        return token[:128]
    return None


_CONTROL_AND_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    r"\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+"
)


def _clean_vendor_candidate(raw: str | None) -> str | None:
    if not raw:
        return None
    stripped = _CONTROL_AND_BIDI_RE.sub("", raw)
    cleaned = " ".join(stripped.split()).strip(" -_|·:")
    if len(cleaned) < 2:
        return None
    if cleaned.casefold() in _GENERIC_NAMES:
        return None
    return cleaned[:255]


_LABELED_VENDOR_RE = re.compile(
    r"(?im)^\s*(?:selger|leverandør|utsteder|fra|from|vendor|supplier)\s*[:=]\s*([^\n\r]{2,80})$"
)
_COMPANY_LINE_RE = re.compile(
    r"(?i)^[A-Za-zÆØÅæøå0-9&.,'\-\s]{2,70}\b(?:AS|ASA|ENK|ANS|DA|SA|NUF|BA|AB|ApS|GmbH|Ltd|Inc)\.?$"
)


def _vendor_from_text(text: str) -> str | None:
    if not text:
        return None
    # Skip Myntos's own email-to-PDF wrapper header ("Fra: <forwarding user>")
    # when searching for a labeled seller/from line inside forwarded receipts.
    search_text = text[:2500]
    forwarded_marker = re.search(
        r"(?im)^-+\s*(?:forwarded\s+message|videresendt\s+melding)\s*-+\s*$",
        search_text,
    )
    if forwarded_marker is not None:
        search_text = search_text[forwarded_marker.end() :]
    elif search_text.lstrip().startswith("E-postkvittering"):
        lines = search_text.splitlines()
        search_text = "\n".join(
            ln
            for ln in lines
            if not re.match(r"(?i)^\s*(?:fra|til|emne|kontroll|sendt|mottatt)\s*:", ln)
        )
    labeled = _LABELED_VENDOR_RE.search(search_text)
    if labeled is not None:
        raw_val = re.sub(r"\s*<[^>\n]+>\s*", " ", labeled.group(1)).strip()
        candidate = _clean_vendor_candidate(raw_val)
        if candidate is not None:
            return candidate
    for raw_line in search_text.splitlines()[:12]:
        line = " ".join(raw_line.split()).strip(" -_|·:")
        if not line or ":" in line or len(line) > 80:
            continue
        if _COMPANY_LINE_RE.match(line):
            candidate = _clean_vendor_candidate(line)
            if candidate is not None:
                return candidate
    return None


def _vendor_from_filename(filename: str) -> str | None:
    if not filename:
        return None
    stem = filename.rsplit(".", maxsplit=1)[0]
    # Remove ISO/Norwegian dates and long numeric IDs before checking if a name remains.
    stripped = _FILENAME_DATE_RE.sub(" ", stem)
    stripped = re.sub(r"[_\-]+", " ", stripped)
    tokens = [
        tok
        for tok in stripped.split()
        if len(tok) >= 2 and not tok.isdigit() and tok.casefold() not in _GENERIC_NAMES
    ]
    if not tokens:
        return None
    return _clean_vendor_candidate(" ".join(tokens[:5]))


def extract_hints_from_text(
    *,
    text: str = "",
    pdf_title: str | None = None,
    subject: str = "",
    body_excerpt: str | None = None,
    sender_name: str | None = None,
    filename: str = "",
    own_orgnr: str | None = None,
    today: date | None = None,
) -> ExtractedReceiptHints:
    """Extract deterministic metadata hints from already-extracted document text and metadata."""
    ref_today = today or utc_now().date()

    gross_amount: Decimal | None = None
    doc_date: date | None = None
    vendor: str | None = None
    invoice_number: str | None = None
    is_credit_note = False
    foreign_currency_detected = False

    # Use the optional plugin's local deterministic PDF parser first when installed.
    # It runs purely in Python (no LLM, no network).
    if text.strip():
        reading = ext.interpret_mail_pdf(
            text,
            today=ref_today,
            title=pdf_title or "",
            own_orgnr=own_orgnr,
        )
        if reading is not None:
            currency = (reading.currency_code or "NOK").strip().upper() or "NOK"
            if currency != "NOK":
                # Refuse to fall through to regex NOK amount matching when the
                # document's declared currency is foreign (e.g. "Currency: EUR"
                # separated from "Total: 100.00").
                foreign_currency_detected = True
            elif (
                reading.gross_amount is not None
                and reading.gross_amount.is_finite()
                and ZERO < abs(reading.gross_amount) <= _MAX_PLAUSIBLE_AMOUNT
            ):
                gross_amount = abs(reading.gross_amount).quantize(_ORE)
            if reading.invoice_date is not None and _MIN_DATE <= reading.invoice_date <= (
                ref_today + timedelta(days=366)
            ):
                doc_date = reading.invoice_date
            vendor = _clean_vendor_candidate(reading.seller_name)
            if reading.invoice_number:
                cleaned_inv_no = _CONTROL_AND_BIDI_RE.sub("", reading.invoice_number).strip()
                invoice_number = cleaned_inv_no[:128] or None
            is_credit_note = bool(reading.is_credit_note)

    combined_text = "\n".join(part for part in (text, subject, body_excerpt or "") if part)

    if gross_amount is None and not foreign_currency_detected:
        has_declared_foreign = bool(_DECLARED_FOREIGN_CURRENCY_RE.search(combined_text))
        gross_amount = _extract_nok_amount(
            text, declared_foreign=has_declared_foreign
        ) or _extract_nok_amount(
            "\n".join(part for part in (subject, body_excerpt or "") if part),
            declared_foreign=has_declared_foreign,
        )
    if doc_date is None:
        doc_date = _extract_date(combined_text, filename, today=ref_today)
    kid = _extract_kid(combined_text)
    if invoice_number is None:
        invoice_number = _extract_invoice_number(combined_text)
    if not is_credit_note:
        is_credit_note = bool(_CREDIT_NOTE_RE.search(f"{subject}\n{filename}\n{text[:1500]}"))
    if vendor is None:
        vendor = (
            _vendor_from_text(text)
            or _clean_vendor_candidate(pdf_title)
            or _clean_vendor_candidate(sender_name)
            or _vendor_from_filename(filename)
        )

    return ExtractedReceiptHints(
        gross_amount=gross_amount,
        doc_date=doc_date,
        vendor=vendor,
        invoice_number=invoice_number,
        kid=kid,
        is_credit_note=is_credit_note,
    )


async def extract_hints_for_document(
    *,
    content: bytes,
    content_type: str,
    filename: str,
    subject: str = "",
    body_excerpt: str | None = None,
    sender_name: str | None = None,
    own_orgnr: str | None = None,
    today: date | None = None,
) -> ExtractedReceiptHints:
    """Extract local deterministic metadata hints from raw document bytes and email/upload metadata.

    PDFs are parsed inside the memory- and time-bounded child interpreter
    (:func:`myntos.domain.bilag.text.extract_text_isolated`, at most 3 pages);
    images never run OCR or call any external model here.
    """
    pdf_text = ""
    pdf_title: str | None = None
    if content_type == PDF_CONTENT_TYPE and content:
        extracted = await bilag_text.extract_text_isolated(content, max_pages=3)
        if not extracted.encrypted and not extracted.unreadable:
            pdf_text = extracted.text
            pdf_title = extracted.title
    return extract_hints_from_text(
        text=pdf_text,
        pdf_title=pdf_title,
        subject=subject,
        body_excerpt=body_excerpt,
        sender_name=sender_name,
        filename=filename,
        own_orgnr=own_orgnr,
        today=today,
    )
