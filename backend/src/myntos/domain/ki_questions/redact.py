"""Deterministic PII & accounting-figure redaction for logged AI questions.

Runs strictly *before* a question touches ``ki_question_log`` so names of the
company, user, and counterparties, along with emails, organization numbers,
fødselsnummer, bank account numbers, IBANs, phone numbers, external URLs, and
monetary amounts, are replaced with readable placeholders while keeping the
user's actual intent («Er det noen frister som kommer?», «Send faktura til
[motpart] på [beløp] for rådgivning») clear and actionable.

Preserves 4-digit NS 4102 account numbers (``konto 6800``, ``2740``), calendar
years (``2026``), calendar dates (``10. desember``, ``14.03.2026``), and
internal Myntos paths (``/frister/``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from myntos.domain.ki_questions.models import MAX_QUESTION_CHARS, ROUTE_HREF_LENGTH

_LEGAL_SUFFIX_RE = re.compile(
    r"\s+(?:AS|ASA|ENK|DA|ANS|NUF|BA|SA|KF|IKS|STI|KS|SE|LTD|AB|APS|GMBH)\.?$",
    re.IGNORECASE,
)

# Emails
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# External URLs (keeps internal site-relative paths like `/frister/` intact)
_URL_RE = re.compile(r"(?i)\b(?:https?://[^\s<>\"']+|www\.[^\s<>\"']+)")

# IBAN (e.g. NO93 8601 1117 947, BE72 0000 0000 1234)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[\s-]?\d{4}){2,7}(?:[\s-]?\d{1,4})?\b")

# Norwegian VAT orgnr: NO 912 345 678 MVA / NO912345678MVA
_VAT_ORGNR_RE = re.compile(r"(?i)\bNO\s*\d{3}[\s.]?\d{3}[\s.]?\d{3}\s*MVA\b")

# 11-digit Norwegian bank account (1234.56.78901 or 1234 56 78901)
_BANK_ACCOUNT_RE = re.compile(r"(?<!\d)\d{4}[\s.]\d{2}[\s.]\d{5}(?!\d)")

# 11-digit national ID (fødselsnummer / D-nummer: 010290 12345 or 01029012345)
_FNR_RE = re.compile(r"(?<!\d)(?:[0-7]\d[01]\d\d{2}[\s-]?\d{5})(?!\d)")

# Long digit strings (12-19 digits, e.g. payment cards, KID, account/reference IDs)
_LONG_DIGITS_RE = re.compile(r"(?<!\d)\d(?:[\s-]?\d){11,18}(?!\d)")

# 9-digit Norwegian organization numbers:
# - explicitly labeled: orgnr 123456789 / org.nr: 912 345 678
# - grouped 3-3-3: 912 345 678 / 912.345.678
# - bare 9-digit starting with 8 or 9 (standard Brreg range)
_LABELED_ORGNR_RE = re.compile(
    r"(?i)(\borg(?:\.?\s*nr\.?|anisasjonsnummer)?\s*[:#]?\s*)\d{3}[\s.]?\d{3}[\s.]?\d{3}\b"
)
_GROUPED_ORGNR_RE = re.compile(r"(?<!\d)\d{3}[\s.]\d{3}[\s.]\d{3}(?!\d)")
_BARE_ORGNR_RE = re.compile(r"(?<!\d)[89]\d{8}(?!\d)")

# Phone numbers (+47 / 0047 prefix, or explicitly labeled tlf/mob/phone)
_INTL_PHONE_RE = re.compile(r"(?:\+\d{1,3}|00\d{1,3})[\s-]?(?:\d[\s-]?){7,12}\d\b")
_LABELED_PHONE_RE = re.compile(
    r"(?i)(\b(?:tlf|telefon|mob|mobil|phone|tel)\.?\s*[:#]?\s*)(?:\+?\d[\d\s-]{6,13}\d)\b"
)

# Monetary amounts with currency markers (preserves bare 4-digit accounts, years, dates)
_AMOUNT_AFTER_CUR_RE = re.compile(
    r"(?<!\w)(?:kr\.?|nok|eur|usd|gbp|sek|dkk|€|\$)\s*-?\d[\d\s.,]*(?:\d|,-)(?!\w)",
    re.IGNORECASE,
)
_AMOUNT_BEFORE_CUR_RE = re.compile(
    r"(?<!\d)-?\d{1,3}(?:[\s.]\d{3})*(?:[,.]\d{1,2})?\s*(?:kr\.?|kroner|nok|eur|usd|gbp|sek|dkk|,-)(?!\w)"
    r"|(?<!\d)-?\d+(?:[,.]\d{1,2})?\s*(?:kr\.?|kroner|nok|eur|usd|gbp|sek|dkk|,-)(?!\w)",
    re.IGNORECASE,
)

# Unknown company names carrying an explicit legal form (e.g. «Solheim Bygg AS»)
# while preserving general Norwegian/English phrases like «skattemelding for AS»
# or «nytt AS».
_COMPANY_NAME_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "av",
        "det",
        "din",
        "ditt",
        "egen",
        "eget",
        "en",
        "et",
        "ett",
        "for",
        "fra",
        "har",
        "hos",
        "hva",
        "i",
        "kan",
        "med",
        "min",
        "mitt",
        "mot",
        "my",
        "new",
        "ny",
        "nytt",
        "of",
        "om",
        "our",
        "på",
        "som",
        "the",
        "til",
        "to",
        "ved",
        "vår",
        "vårt",
        "with",
    }
)
_UNKNOWN_COMPANY_RE = re.compile(
    r"\b([A-ZÆØÅ][A-Za-zÆØÅæøå0-9&.'-]{1,}(?:\s+[A-ZÆØÅ][A-Za-zÆØÅæøå0-9&.'-]{1,}){0,3})"
    r"\s+(AS|ASA|NUF|ANS|DA)\b"
)

_SAFE_STATIC_ROUTE_RE = re.compile(
    r"^/(?:[a-z0-9-]+/)*(?:\?[a-z0-9_=-]{1,40})?(?:#[a-z0-9-]{1,40})?$"
)


@dataclass(frozen=True)
class RedactedQuestion:
    """Result of scrubbing one user question before logging."""

    text: str
    redacted: bool


def _entity_variants(raw_name: str, *, strip_legal: bool) -> list[str]:
    cleaned = " ".join(raw_name.split()).strip()
    if len(cleaned) < 3:
        return []
    variants = [cleaned]
    if strip_legal:
        stripped = _LEGAL_SUFFIX_RE.sub("", cleaned).strip(" ,.-")
        if len(stripped) >= 4 and stripped.casefold() != cleaned.casefold():
            variants.append(stripped)
    return variants


def _replace_entities(
    text: str, names: Iterable[str], placeholder: str, *, strip_legal: bool
) -> tuple[str, bool]:
    candidates: list[str] = []
    seen: set[str] = set()
    for raw in names:
        if not raw or not raw.strip():
            continue
        for variant in _entity_variants(raw, strip_legal=strip_legal):
            key = variant.casefold()
            if key not in seen and key not in _COMPANY_NAME_STOP_WORDS:
                seen.add(key)
                candidates.append(variant)
    if not candidates:
        return text, False
    # Longest first so «Nordlys Drift AS» matches before «Nordlys Drift».
    candidates.sort(key=len, reverse=True)
    changed = False
    out = text
    for name in candidates:
        pattern = re.compile(rf"(?i)(?<!\w){re.escape(name)}(?!\w)")
        replaced, count = pattern.subn(placeholder, out)
        if count > 0:
            out = replaced
            changed = True
    return out, changed


def _redact_unknown_company(match: re.Match[str]) -> str:
    prefix = match.group(1)
    words = prefix.split()
    if not words:
        return match.group(0)
    # Strip leading sentence-opener stop words (e.g. «Avvikling av AS», «For Nordlys AS»).
    first_low = words[0].casefold()
    if len(words) == 1 and first_low in _COMPANY_NAME_STOP_WORDS:
        return match.group(0)
    if first_low in _COMPANY_NAME_STOP_WORDS:
        kept_prefix = words[0]
        rest = words[1:]
        if not rest or all(w.casefold() in _COMPANY_NAME_STOP_WORDS for w in rest):
            return match.group(0)
        return f"{kept_prefix} [selskap]"
    # Avoid redacting single common Norwegian domain nouns before «AS» (e.g. «Skattemelding AS»).
    if len(words) == 1 and first_low in {
        "aksjeselskap",
        "avvikling",
        "opprett",
        "opprette",
        "skattemelding",
        "årsregnskap",
        "utbytte",
        "lån",
        "mva",
        "lønn",
        "regnskap",
    }:
        return match.group(0)
    return "[selskap]"


def redact_question(
    raw_text: str,
    *,
    company_name: str | None = None,
    user_name: str | None = None,
    party_names: Iterable[str] = (),
    max_chars: int = MAX_QUESTION_CHARS,
) -> RedactedQuestion:
    """Scrub PII and monetary figures from ``raw_text`` and cap length cleanly."""
    normalized = " ".join(raw_text.split()).strip()
    if not normalized:
        return RedactedQuestion(text="", redacted=False)

    out = normalized
    changed = False

    # 1. Context-aware entity scrubbing (company, user, counterparties).
    if company_name:
        out, hit = _replace_entities(out, [company_name], "[selskap]", strip_legal=True)
        changed = changed or hit
    if user_name:
        out, hit = _replace_entities(out, [user_name], "[navn]", strip_legal=False)
        changed = changed or hit
    if party_names:
        out, hit = _replace_entities(out, party_names, "[motpart]", strip_legal=True)
        changed = changed or hit

    # 2. Structured PII patterns, longest/most specific first.
    replacements: tuple[tuple[re.Pattern[str], str], ...] = (
        (_EMAIL_RE, "[epost]"),
        (_URL_RE, "[lenke]"),
        (_IBAN_RE, "[iban]"),
        (_VAT_ORGNR_RE, "[orgnr]"),
        (_BANK_ACCOUNT_RE, "[kontonr]"),
        (_FNR_RE, "[nummer]"),
        (_LONG_DIGITS_RE, "[nummer]"),
        (_LABELED_ORGNR_RE, r"\1[orgnr]"),
        (_GROUPED_ORGNR_RE, "[orgnr]"),
        (_BARE_ORGNR_RE, "[orgnr]"),
        (_INTL_PHONE_RE, "[telefon]"),
        (_LABELED_PHONE_RE, r"\1[telefon]"),
        (_AMOUNT_AFTER_CUR_RE, "[beløp]"),
        (_AMOUNT_BEFORE_CUR_RE, "[beløp]"),
    )
    for pattern, repl in replacements:
        updated, count = pattern.subn(repl, out)
        if count > 0:
            out = updated
            changed = True

    # 3. Unknown explicit-legal-form company names (e.g. «Solheim Bygg AS»).
    after_co = _UNKNOWN_COMPANY_RE.sub(_redact_unknown_company, out)
    if after_co != out:
        out = after_co
        changed = True

    out = " ".join(out.split()).strip()
    if len(out) > max_chars:
        out = out[: max_chars - 1].rstrip() + "…"
    return RedactedQuestion(text=out, redacted=changed)


def sanitize_route_href(raw_href: str | None) -> str | None:
    """Keep only a static Myntos site-relative route path (never IDs or external URLs)."""
    if not raw_href:
        return None
    candidate = raw_href.strip()
    if not candidate or len(candidate) > ROUTE_HREF_LENGTH:
        return None
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return None
    path_only = candidate.split("#", 1)[0].split("?", 1)[0]
    if any(seg.isdigit() for seg in path_only.split("/") if seg):
        return None
    if _SAFE_STATIC_ROUTE_RE.match(candidate) is None:
        return None
    return candidate
