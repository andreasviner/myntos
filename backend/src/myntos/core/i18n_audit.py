"""Zero-PII runtime detection for untranslated Norwegian in English API responses.

Two complementary guards work together so missing translations or unlocalized
serializers surface immediately on ``/drift/`` and in the operator alert email:

1. :func:`report_untranslated_text` is called from :mod:`myntos.core.error_messages_en`
   when ``language == "en"`` misses both exact and pattern translations and the
   original string still looks like Norwegian prose.
2. :class:`EnglishResponseAuditMiddleware` inspects only allowlisted system-message
   fields (``detail``, ``error``, ``step``, ``findings[].message``,
   ``warnings[].message``, ``blocking[].message``, ``violations[].message``, etc.)
   on English ``/api/v1/`` JSON responses to catch serializers that forgot to call
   ``localize_text()`` at all.

Privacy and performance invariants:
- Zero buffering and near-zero overhead on Norwegian (``"nb"``) requests and
  non-JSON / streaming responses.
- Never inspects user-entered free-text fields (company names, descriptions,
  voucher text, notes).
- Never logs message text, customer data, amounts, or IDs; logs only static
  compile-time templates, allowlisted schema field paths, and snake_case finding
  codes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from contextvars import ContextVar
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from myntos.core.i18n import current_language

logger = logging.getLogger("myntos.core.i18n")

# Maximum JSON response body size inspected by the audit middleware.
_MAX_AUDIT_BYTES = 512 * 1024

# Routes excluded from English response auditing (operator UI, feedback, AI chat).
_EXCLUDED_PREFIXES = (
    "/api/v1/drift/",
    "/api/v1/tilbakemeldinger",
    "/api/v1/klientfeil",
    "/api/v1/ki/",
)

# Valid static machine-readable finding/error code shape (safe to emit in journal).
_SAFE_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# Unambiguous Norwegian grammatical clauses that never appear in idiomatic English.
# Matching on full clauses catches both fully untranslated Norwegian and mixed
# half-translated text (e.g. "Share class 01 har ingen aksjonærer i 2026").
# Compiled into a lowercase prefix-trie regex (no re.IGNORECASE) so scanning
# large payloads stays linear and ~25x faster than a flat 94-branch alternation.
_NORWEGIAN_CLAUSES: tuple[str, ...] = (
    "har ingen",
    "finner ikke",
    "finnes ikke",
    "kan ikke",
    "er ikke",
    "skal ikke",
    "må ikke",
    "bør ikke",
    "blir ikke",
    "ble ikke",
    "var ikke",
    "går ikke",
    "tar ikke",
    "gir ikke",
    "stemmer ikke",
    "tilhører ikke",
    "hører ikke",
    "passer ikke",
    "støtter ikke",
    "tillater ikke",
    "bruker ikke",
    "godtar ikke",
    "overføres ikke",
    "regner ikke",
    "trenger ikke",
    "vet ikke",
    "må være",
    "må oppgis",
    "må velges",
    "må legges",
    "må sendes",
    "må føres",
    "må rettes",
    "må bekrefte",
    "må inneholde",
    "må ha",
    "kan bare",
    "skal være",
    "skal føres",
    "skal sendes",
    "er allerede",
    "er avsluttet",
    "er lukket",
    "er låst",
    "er deaktivert",
    "er ugyldig",
    "er utløpt",
    "er oppløst",
    "er slettet",
    "er for lang",
    "er for stor",
    "er for stort",
    "er for høy",
    "er for høyt",
    "er lengre enn",
    "er tidligere enn",
    "er større enn",
    "er mindre enn",
    "må ligge mellom",
    "utenfor gyldig område",
    "er ikke i",
    "avviker fra",
    "krever minst",
    "mangler kontonummer",
    "i kontoplanen",
    "før innsending",
    "ved innsending",
    "under årsavslutning",
    "under kontoplan",
    "under periodelås",
    "under anlegg",
    "fra enhetsregisteret",
    "av regnskapsåret",
    "for regnskapsåret",
    "et avsluttet år",
    "et åpent år",
    "i regnskapet",
    "i filen",
    "i registeret",
    "av linjene",
    "i stedet for",
    "hvis du",
    "når du",
    "før du",
    "som ikke er",
    "som ikke finnes",
    "går ikke i null",
    "hører ikke hjemme",
    "kan ikke brukes",
    "kan ikke bokføres",
    "kan ikke reverseres",
    "kan ikke endres",
    "er ikke åpnet",
    "er ikke ført",
    "er ikke satt opp",
    "er ikke registrert",
    "er ikke publisert",
    "er ikke kontrollert",
    "er ikke gjort opp",
    "er ikke med i",
    "har saldo",
    "men ingen",
    "i næringsspesifikasjonen",
)


def _compile_clause_trie(phrases: tuple[str, ...]) -> re.Pattern[str]:
    """Compile lowercase phrases into a prefix-factored ``\\b...\\b`` trie regex."""
    tree: dict[str, Any] = {}
    for phrase in phrases:
        node = tree
        for ch in phrase:
            node = node.setdefault(ch, {})
        node[""] = None

    def _emit(node: dict[str, Any]) -> str:
        if len(node) == 1 and "" in node:
            return ""
        has_end = "" in node
        parts: list[str] = []
        for ch, sub in sorted(node.items()):
            if ch == "":
                continue
            parts.append(re.escape(ch) + _emit(sub))
        body = parts[0] if len(parts) == 1 else "(?:" + "|".join(parts) + ")"
        if has_end:
            return f"(?:{body})?" if len(parts) == 1 and len(body) > 1 else f"{body}?"
        return body

    return re.compile(r"\b" + _emit(tree) + r"\b")


_NORWEGIAN_CLAUSE_RE = _compile_clause_trie(_NORWEGIAN_CLAUSES)

# Strip quoted substrings before clause and word-bag checks so a quoted
# Norwegian company, project, rule, or file name inside an otherwise English
# sentence never triggers a false alarm. Single quotes require non-word
# boundaries so English possessives/contractions ("company's ... user's") never
# swallow text between two apostrophes.
_QUOTED_SPAN_RE = re.compile(
    r"«[^»]{1,120}»|“[^”]{1,120}”|(?<!\w)'[^']{1,120}'(?!\w)|\"[^\"]{1,120}\""
)
_WORD_RE = re.compile(r"[a-zæøå]+(?:-[a-zæøå]+)*")

# Strictly Norwegian-only function and accounting words (never valid English words).
_NORWEGIAN_WORDS = frozenset(
    {
        "ikke",
        "eller",
        "etter",
        "før",
        "og",
        "som",
        "med",
        "fra",
        "på",
        "må",
        "skal",
        "blir",
        "ble",
        "være",
        "vært",
        "finnes",
        "finner",
        "mangler",
        "ugyldig",
        "utløpt",
        "avsluttet",
        "lukket",
        "låst",
        "deaktivert",
        "føres",
        "bokføres",
        "sendes",
        "opprettes",
        "rettes",
        "slettes",
        "velg",
        "oppgi",
        "gjenåpne",
        "regnskapsåret",
        "regnskapet",
        "kontoplanen",
        "bilaget",
        "bilagene",
        "selskapet",
        "aksjonærer",
        "aksjonær",
        "aksjeklasse",
        "årsregnskapet",
        "skattemeldingen",
        "næringsspesifikasjonen",
        "avskrivninger",
        "avskrivning",
        "egenkapitalen",
        "balansen",
        "linjen",
        "linjene",
        "filen",
        "filene",
        "perioden",
        "terminen",
        "datoen",
        "beløpet",
        "saldoen",
        "kontoen",
        "kontoene",
        "kunden",
        "leverandøren",
        "mva-meldingen",
        "mva-kode",
        "mva-koder",
        "driftsmidler",
        "driftsmidlet",
        "anleggsregisteret",
        "takseringsreglene",
        "underskjema",
        "hovedskjema",
        "reskontroen",
        "inngående",
        "utgående",
        "differanse",
        "oppløsningsdatoen",
        "fastsettelsesdato",
        "revisjonsberetning",
    }
)

# Common English function words used to prevent Norwegian proper nouns inside long
# English sentences from tripping the word-bag fallback.
_ENGLISH_WORDS = frozenset(
    {
        "the",
        "is",
        "are",
        "was",
        "were",
        "not",
        "cannot",
        "must",
        "before",
        "after",
        "with",
        "without",
        "from",
        "account",
        "voucher",
        "company",
        "year",
        "period",
        "invoice",
        "return",
        "balance",
        "posted",
        "closed",
        "locked",
        "invalid",
        "missing",
        "required",
        "submit",
        "submission",
    }
)

# Per-request deduplication of already-reported leaked digests so a missing
# translation caught inside ``localize_text()`` is not logged a second time by
# ``EnglishResponseAuditMiddleware``.
_REPORTED_DIGESTS: ContextVar[set[str] | None] = ContextVar(
    "myntos_i18n_audit_reported_digests", default=None
)

# Static compile-time log templates keyed by allowlisted source/field so
# ``server_error.template`` stays constant and cleanly fingerprinted.
_SOURCE_TEMPLATES: dict[str, str] = {
    "localize_text": (
        "Untranslated Norwegian text in English API response (localize_text) [code=%s]"
    ),
    "error_detail": (
        "Untranslated Norwegian text in English API response (error_detail) [code=%s]"
    ),
    "http_detail": ("Untranslated Norwegian text in English API response (http_detail) [code=%s]"),
}

_FIELD_TEMPLATES: dict[str, str] = {
    "detail": "Unlocalized Norwegian system message in English API response (detail) [code=%s]",
    "error": "Unlocalized Norwegian system message in English API response (error) [code=%s]",
    "step": "Unlocalized Norwegian system message in English API response (step) [code=%s]",
    "findings": (
        "Unlocalized Norwegian system message in English API response (findings) [code=%s]"
    ),
    "warnings": (
        "Unlocalized Norwegian system message in English API response (warnings) [code=%s]"
    ),
    "blocking": (
        "Unlocalized Norwegian system message in English API response (blocking) [code=%s]"
    ),
    "violations": (
        "Unlocalized Norwegian system message in English API response (violations) [code=%s]"
    ),
    "validation_issues": (
        "Unlocalized Norwegian system message in English API response (validation_issues) [code=%s]"
    ),
    "review.findings": (
        "Unlocalized Norwegian system message in English API response (review.findings) [code=%s]"
    ),
    "result.findings": (
        "Unlocalized Norwegian system message in English API response (result.findings) [code=%s]"
    ),
}


def looks_like_untranslated_norwegian(text: str) -> bool:
    """Return True when ``text`` contains clear Norwegian prose or mixed NB/EN text.

    Designed for high precision (zero false positives on idiomatic English prose
    containing Norwegian proper nouns, ``øre``, or ``Brønnøysund``).
    """
    stripped = text.strip()
    if len(stripped) < 8:
        return False
    lowered = _QUOTED_SPAN_RE.sub(" ", stripped).lower()
    if _NORWEGIAN_CLAUSE_RE.search(lowered):
        return True
    words = set(_WORD_RE.findall(lowered))
    if not words:
        return False
    nb_hits = len(words & _NORWEGIAN_WORDS)
    if nb_hits >= 3:
        en_hits = len(words & _ENGLISH_WORDS)
        if nb_hits > en_hits:
            return True
    return False


def _digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def _mark_reported(text: str) -> bool:
    """Return True if ``text`` has not yet been reported in the current request."""
    bucket = _REPORTED_DIGESTS.get()
    if bucket is None:
        return True
    key = _digest(text)
    if key in bucket:
        return False
    bucket.add(key)
    return True


def _safe_code(raw: object) -> str:
    if isinstance(raw, str) and _SAFE_CODE_RE.match(raw):
        return raw
    return "none"


def report_untranslated_text(text: str, *, source: str, code: str | None = None) -> bool:
    """Log a zero-PII ERROR if ``text`` looks like untranslated Norwegian in English mode.

    Returns True when an ERROR record was emitted.
    """
    if not looks_like_untranslated_norwegian(text):
        return False
    if not _mark_reported(text):
        return False
    template = _SOURCE_TEMPLATES.get(source, _SOURCE_TEMPLATES["localize_text"])
    logger.error(template, _safe_code(code))
    return True


def _iter_system_messages(payload: object) -> list[tuple[str, str | None, str]]:
    """Extract ``(field_bucket, optional_code, text)`` from allowlisted system keys only."""
    if not isinstance(payload, dict):
        return []
    found: list[tuple[str, str | None, str]] = []

    def _collect_list(bucket: str, items: object) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if isinstance(item, str):
                found.append((bucket, None, item))
            elif isinstance(item, dict):
                code = item.get("code") if isinstance(item.get("code"), str) else None
                for key in ("message", "title"):
                    val = item.get(key)
                    if isinstance(val, str):
                        found.append((bucket, code, val))

    for top_key in ("detail", "error", "step"):
        val = payload.get(top_key)
        top_code = payload.get("code") if isinstance(payload.get("code"), str) else None
        if isinstance(val, str):
            found.append((top_key, top_code, val))
        elif top_key == "detail" and isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    found.append(("detail", top_code, item))
                elif isinstance(item, dict):
                    item_code = item.get("type") if isinstance(item.get("type"), str) else top_code
                    for key in ("msg", "message", "detail"):
                        msg_val = item.get(key)
                        if isinstance(msg_val, str):
                            found.append(("detail", item_code, msg_val))

    for list_key in ("findings", "warnings", "blocking", "violations", "validation_issues"):
        _collect_list(list_key, payload.get(list_key))

    # Nested statutory structures with known finding arrays.
    classes = payload.get("classes")
    if isinstance(classes, list):
        for cls in classes:
            if isinstance(cls, dict):
                _collect_list("findings", cls.get("findings"))

    filings = payload.get("filings")
    if isinstance(filings, list):
        for filing in filings:
            if isinstance(filing, dict):
                _collect_list("findings", filing.get("findings"))
                _collect_list("validation_issues", filing.get("validation_issues"))
                err = filing.get("error")
                if isinstance(err, str):
                    found.append(("error", None, err))

    for nested_key, bucket in (("review", "review.findings"), ("result", "result.findings")):
        nested = payload.get(nested_key)
        if isinstance(nested, dict):
            _collect_list(bucket, nested.get("findings"))
            _collect_list(bucket, nested.get("warnings"))

    return found


def audit_english_json_payload(payload: object) -> int:
    """Inspect an English API JSON payload and emit zero-PII ERROR logs on leaks.

    Returns the number of distinct leaks logged.
    """
    logged = 0
    for field_bucket, code, text in _iter_system_messages(payload):
        if not looks_like_untranslated_norwegian(text):
            continue
        if not _mark_reported(text):
            continue
        template = _FIELD_TEMPLATES.get(field_bucket, _FIELD_TEMPLATES["findings"])
        logger.error(template, _safe_code(code))
        logged += 1
    return logged


def _is_auditable_json_response(headers: list[tuple[bytes, bytes]]) -> bool:
    """Return True for uncompressed JSON responses (``application/json`` or ``*+json``)."""
    is_json = False
    for raw_name, raw_value in headers:
        name = raw_name.lower()
        if name == b"content-type":
            media_type = raw_value.split(b";", 1)[0].strip().lower()
            is_json = media_type == b"application/json" or media_type.endswith(b"+json")
        elif name == b"content-encoding":
            encoding = raw_value.strip().lower()
            if encoding and encoding != b"identity":
                return False
    return is_json


class EnglishResponseAuditMiddleware:
    """Pure ASGI middleware auditing allowlisted system fields on English JSON responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not isinstance(path, str) or not path.startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        if path.startswith(_EXCLUDED_PREFIXES):
            await self.app(scope, receive, send)
            return

        token = _REPORTED_DIGESTS.set(set())
        inspecting = False
        overflowed = False
        chunks: list[bytes] = []
        total_bytes = 0

        async def send_wrapper(message: Message) -> None:
            nonlocal inspecting, overflowed, total_bytes
            msg_type = message["type"]
            if msg_type == "http.response.start":
                if current_language() == "en" and _is_auditable_json_response(
                    list(message.get("headers") or [])
                ):
                    inspecting = True
            elif msg_type == "http.response.body" and inspecting and not overflowed:
                body = message.get("body", b"")
                if body:
                    total_bytes += len(body)
                    if total_bytes > _MAX_AUDIT_BYTES:
                        overflowed = True
                        chunks.clear()
                    else:
                        chunks.append(body)
                if not message.get("more_body", False) and not overflowed and chunks:
                    try:
                        parsed: Any = json.loads(b"".join(chunks))
                        audit_english_json_payload(parsed)
                    except Exception:
                        logger.debug("i18n audit skipped malformed JSON response", exc_info=True)
                    chunks.clear()
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            _REPORTED_DIGESTS.reset(token)
