"""Parse raw RFC 5322 inbound emails and extract validated bilag attachments.

Security properties:
- Never executes or stores HTML; only plain-text excerpts (<= 1000 chars) are kept.
- Reads ``Authentication-Results`` from the **outermost** (top-most) header first
  so an attacker cannot spoof a passing SPF/DKIM/DMARC result inside an earlier
  header.
- Validates every attachment through :func:`myntos.domain.bilag.service.validate_document`
  (magic-byte inspection, <= 25 MB, PDF/PNG/JPEG/WebP/GIF/HEIC only). Unsupported
  attachments (.exe, .zip, .html, .svg, etc.) are skipped and counted.
- Skips inline HTML signature logos (``Content-Disposition: inline`` carrying a
  ``Content-ID``) when the email also carries explicit invoice attachments.
"""

from __future__ import annotations

import codecs
import email
import email.errors
import email.policy
import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import Message
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError, UnsupportedDocumentError
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak import email_pdf, email_pdf_images
from myntos.domain.mottak.errors import InvalidInboundEmailError

# Cloudflare Email Routing caps raw messages at 25 MiB; give 1 MiB framing room.
MAX_RAW_EMAIL_BYTES = 26 * 1024 * 1024
MAX_ATTACHMENTS_PER_EMAIL = 10
MAX_MIME_PARTS = 100
MAX_TOTAL_ATTACHMENT_BYTES = 30 * 1024 * 1024
MAX_BODY_EXCERPT_CHARS = 1000
MAX_BODY_TEXT_CHARS = 100_000
MAX_BODY_HTML_CHARS = 512_000
_INLINE_TRACKING_PIXEL_MAX_BYTES = 4096
# When an HTML receipt has substantial readable body text and no explicit file
# attachments, small Content-ID images (< 50 KiB) are brand header logos or
# social icons rather than standalone photographed paper receipts.
_INLINE_HTML_LOGO_MAX_BYTES = 50 * 1024
_RICH_HTML_TEXT_MIN_CHARS = 120

_WHITESPACE_RUN = re.compile(r"[ \t\r\n]+")
_CONTROL_AND_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    r"\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+"
)
_INVISIBLE_EXCERPT_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    r"\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u206f\u2800\u3164\ufeff\uffa0]+"
)
_CLOUDFLARE_AUTHSERV_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+cloudflare\.net$"
)
_FWD_HEADER_LINE_RE = re.compile(
    r"^(?:-+\s*forwarded message\s*-+|"
    r"(?:from|fra|date|dato|sent|sendt|subject|emne|to|til|cc|kopi)\s*:.*)$",
    re.IGNORECASE,
)
_RESINFO_RE = re.compile(
    r"^\s*(spf|dkim|dmarc)(?:/\d+)?\s*=\s*"
    r"(pass|fail|softfail|neutral|none|permerror|temperror|policy)"
    r"(?:\b(.*))?$",
    re.IGNORECASE | re.DOTALL,
)
_FAIL_RESULTS = frozenset({"fail", "softfail"})
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9æøåÆØÅ._ -]+")
_DROPPED_ATTACHMENTS_MARKER = "[Myntos-varsel]"
_MAX_RECORDED_DROPPED_NAMES = 50
_EXT_BY_TYPE: dict[str, str] = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/heic": "heic",
}


@dataclass(frozen=True)
class ParsedAttachment:
    index: int
    filename: str
    content_type: str
    content: bytes
    sha256: str


@dataclass(frozen=True)
class ParsedEmail:
    message_id: str
    sender_email: str
    sender_name: str | None
    envelope_from: str
    reply_to: str | None
    subject: str
    body_excerpt: str | None
    spf_result: str | None
    dkim_result: str | None
    dmarc_result: str | None
    attachments: tuple[ParsedAttachment, ...]
    skipped_attachments: int
    dropped_attachment_count: int = 0
    dropped_attachment_names: tuple[str, ...] = ()
    dkim_aligned: bool = False
    has_header_from: bool = True
    body_text: str | None = None
    body_html: str | None = None
    sent_at: datetime | None = None
    raw_sha256: str = ""
    is_automated_bounce: bool = False
    # Normalised Content-ID (lowercase, without angle brackets) -> raw image bytes
    # for safe inline rendering of QR codes/receipt images in body-rendered PDFs.
    inline_images: tuple[tuple[str, bytes], ...] = ()
    readable_body: str = ""


def _unsurrogate(value: str) -> str:
    """Recover valid UTF-8 from ``surrogateescape`` characters emitted by ``email.headerregistry``.

    Python's ``email.policy.default`` leaves raw non-ASCII header bytes as lone
    surrogates (``0xDC80..0xDCFF``) inside ``header.addresses`` fields, which
    otherwise bypass bidi/control checks and crash PostgreSQL/JSON UTF-8 encoding.
    """
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        return value
    return value.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")


def _clean_single_line(value: str | None, *, limit: int) -> str:
    if not value:
        return ""
    stripped = _CONTROL_AND_BIDI_RE.sub("", _unsurrogate(str(value)))
    return _WHITESPACE_RUN.sub(" ", stripped).strip()[:limit]


def _has_control_or_space(value: str) -> bool:
    return bool(_CONTROL_AND_BIDI_RE.search(value)) or any(
        ch == "\ufffd" or ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value
    )


def _extract_address(header_value: str | None) -> tuple[str | None, str]:
    if not header_value:
        return None, ""
    raw_name, raw_addr = parseaddr(str(header_value))
    name = _clean_single_line(raw_name, limit=255) or None
    addr = _CONTROL_AND_BIDI_RE.sub("", _unsurrogate(raw_addr)).strip().lower()[:320]
    return name, addr


def _extract_reply_to(msg: Message, *, from_domain: str | None) -> str | None:
    """Extract Reply-To across all headers/addresses, prioritizing any cross-domain address.

    Inspecting every Reply-To header and address prevents an attacker from hiding
    a spoofed reply address behind a benign or domainless first token (e.g.
    ``Reply-To: faktura@leverandor.no, fraud@evil.example`` or
    ``Reply-To: garbage-no-at, fraud@evil.example``).
    """
    raw_headers = msg.get_all("Reply-To", ())
    if not raw_headers:
        return None
    addresses: list[str] = []
    for _, raw_addr in getaddresses([str(h) for h in raw_headers]):
        addr = _CONTROL_AND_BIDI_RE.sub("", _unsurrogate(raw_addr)).strip().lower()[:320]
        if addr and address_rules.email_domain(addr):
            addresses.append(addr)
    if not addresses:
        return None
    if from_domain:
        for addr in addresses:
            reply_dom = address_rules.email_domain(addr)
            if (reply_dom and reply_dom != from_domain) or addr.count("@") != 1:
                return addr
    return addresses[0]


def _extract_single_from_header(msg: Message) -> tuple[str | None, str, bool]:
    """Extract a single ``From`` address, rejecting multiple, malformed, or defective headers."""
    raw_headers = msg.get_all("From", ())
    if not raw_headers:
        return None, "", False
    if len(raw_headers) > 1:
        raise InvalidInboundEmailError("e-posten har flere From-headere")
    header = raw_headers[0]
    defects = getattr(header, "defects", ()) or ()
    if any(isinstance(defect, email.errors.InvalidHeaderDefect) for defect in defects):
        raise InvalidInboundEmailError("ugyldig avsenderadresse i From-headeren")
    structured_addrs = getattr(header, "addresses", None)
    if structured_addrs is not None:
        # RFC 5322 § 3.6.2 defines From as a mailbox-list (never group syntax);
        # reject group headers such as "Undisclosed: victim@company.no;" or
        # "empty:;, victim@company.no" to prevent DMARC/client differentials.
        groups = getattr(header, "groups", None)
        if groups is not None and (
            len(groups) != 1
            or any(getattr(group, "display_name", None) is not None for group in groups)
        ):
            raise InvalidInboundEmailError("ugyldig avsenderadresse i From-headeren")
        if len(structured_addrs) != 1:
            raise InvalidInboundEmailError(
                "e-posten må ha nøyaktig én avsenderadresse i From-headeren"
            )
        addr_obj = structured_addrs[0]
        username = _unsurrogate(getattr(addr_obj, "username", "") or "")
        domain = _unsurrogate(getattr(addr_obj, "domain", "") or "")
        if (
            not username
            or not domain
            or "@" in username
            or "@" in domain
            or "." not in domain
            or _has_control_or_space(username)
            or _has_control_or_space(domain)
        ):
            raise InvalidInboundEmailError("ugyldig avsenderadresse i From-headeren")
        addr = f"{username}@{domain}".lower()[:320]
        raw_name = _unsurrogate(str(getattr(addr_obj, "display_name", "") or ""))
        name = _clean_single_line(raw_name, limit=255) or None
        return name, addr, True
    parsed_addrs = getaddresses([str(header)])
    if len(parsed_addrs) != 1:
        raise InvalidInboundEmailError("e-posten må ha nøyaktig én avsenderadresse i From-headeren")
    raw_name, raw_addr = parsed_addrs[0]
    addr = _unsurrogate(raw_addr).strip().lower()[:320]
    local, sep, domain = addr.partition("@")
    if (
        not local
        or not sep
        or not domain
        or "@" in domain
        or "." not in domain
        or _has_control_or_space(addr)
    ):
        raise InvalidInboundEmailError("ugyldig avsenderadresse i From-headeren")
    name = _clean_single_line(raw_name, limit=255) or None
    return name, addr, True


def _strip_rfc5322_comments(text: str) -> str:
    """Remove RFC 5322 ``(...)`` comments (supporting nesting) outside quoted strings."""
    out: list[str] = []
    depth = 0
    in_quotes = False
    escaped = False
    for ch in text:
        if escaped:
            if depth == 0:
                out.append(ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            if depth == 0:
                out.append(ch)
            continue
        if in_quotes:
            if ch == '"':
                in_quotes = False
            if depth == 0:
                out.append(ch)
            continue
        if ch == '"' and depth == 0:
            in_quotes = True
            out.append(ch)
            continue
        if ch == "(":
            depth += 1
            if depth == 1:
                out.append(" ")
            continue
        if ch == ")" and depth > 0:
            depth -= 1
            continue
        if depth == 0:
            out.append(ch)
    return "".join(out)


def _split_unquoted_semicolons(text: str) -> list[str]:
    """Split ``text`` on ``;`` outside double-quoted strings."""
    segments: list[str] = []
    buf: list[str] = []
    in_quotes = False
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == ";" and not in_quotes:
            segments.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    segments.append("".join(buf))
    return segments


_RFC8601_PROP_VAL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~@-]+$")
_RFC8601_NEXT_PROP_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*\.[A-Za-z][A-Za-z0-9_-]*\s*=")


def _extract_unquoted_props(propspec: str, key: str) -> list[str]:
    """Extract all ``key=value`` entries from an RFC 8601 propspec, ignoring quoted strings.

    Supports RFC 8601 ``[CFWS] "=" [CFWS]`` (whitespace or stripped comments
    around ``=``) and RFC 5322 addr-spec characters (such as VERP ``+`` and SRS
    ``=`` in ``smtp.mailfrom``). Preserves backslash-escaped characters inside
    quoted values and appends an empty string ``""`` whenever ``key`` appears
    with an empty, malformed, or unclosed-quote value so callers always fail
    closed rather than treating a malformed property as absent.
    """
    n = len(propspec)
    pos = 0
    key_low = key.lower()
    values: list[str] = []

    while pos < n:
        while pos < n and propspec[pos].isspace():
            pos += 1
        if pos >= n:
            break

        # Skip stray quoted text that is not attached to a property assignment.
        if propspec[pos] == '"':
            pos += 1
            while pos < n:
                ch = propspec[pos]
                if ch == "\\":
                    pos += 2
                    continue
                pos += 1
                if ch == '"':
                    break
            continue

        key_start = pos
        while pos < n and not propspec[pos].isspace() and propspec[pos] not in ("=", '"'):
            pos += 1
        prop_name = propspec[key_start:pos].lower()

        while pos < n and propspec[pos].isspace():
            pos += 1
        if not prop_name or pos >= n or propspec[pos] != "=":
            if pos == key_start:
                pos += 1
            continue

        pos += 1
        ws_after_eq = pos
        while pos < n and propspec[pos].isspace():
            pos += 1
        had_ws_after_eq = pos > ws_after_eq

        if pos >= n or (had_ws_after_eq and _RFC8601_NEXT_PROP_RE.match(propspec, pos)):
            val = ""
        elif propspec[pos] == '"':
            pos += 1
            qbuf: list[str] = []
            closed = False
            while pos < n:
                ch = propspec[pos]
                if ch == "\\":
                    if pos + 1 < n:
                        qbuf.append(propspec[pos + 1])
                        pos += 2
                        continue
                    pos += 1
                    break
                if ch == '"':
                    pos += 1
                    closed = True
                    break
                qbuf.append(ch)
                pos += 1
            val = "".join(qbuf).strip() if closed else ""
        else:
            val_start = pos
            while pos < n and not propspec[pos].isspace():
                if propspec[pos] == '"':
                    while pos < n and not propspec[pos].isspace():
                        pos += 1
                    val = ""
                    break
                pos += 1
            else:
                val = propspec[val_start:pos].strip()

        if prop_name == key_low:
            if val and _RFC8601_PROP_VAL_RE.fullmatch(val):
                values.append(val)
            else:
                values.append("")

    return values


def _extract_domain_from_auth_prop(value: str) -> str | None:
    """Return the lowercased domain from an RFC 8601 ``smtp.mailfrom`` value, or ``None``."""
    cleaned = value.strip()
    if not cleaned:
        return None
    if "@" in cleaned:
        dom = address_rules.email_domain(cleaned)
        return dom.rstrip(".") if dom else None
    dom = cleaned.rstrip(".").lower()
    return dom if "." in dom else None


def _domain_matches_or_parent(target_domain: str, candidate_domain: str) -> bool:
    """True when ``candidate_domain`` equals ``target_domain`` or is a parent org domain."""
    cand = candidate_domain.strip().lstrip("@").rstrip(".").lower()
    if not cand or "." not in cand or not target_domain:
        return False
    return cand == target_domain or target_domain.endswith(f".{cand}")


def _parse_auth_results(
    msg: Message, *, from_domain: str | None = None, env_domain: str | None = None
) -> tuple[str | None, str | None, str | None, bool]:
    """Parse SPF/DKIM/DMARC strictly from the single outermost ``Authentication-Results`` header.

    Never reads inner ``Authentication-Results`` headers or ``Received-SPF``
    (which an attacker can prepend before the message reaches Cloudflare),
    strips RFC 5322 comments, skips the ``authserv-id`` token, and matches only
    structured ``; method=result`` entries per RFC 8601.
    """
    headers = msg.get_all("Authentication-Results", ())
    if not headers:
        return None, None, None, False

    outermost = _strip_rfc5322_comments(str(headers[0]))
    segments = _split_unquoted_semicolons(outermost)
    if len(segments) < 2:
        return None, None, None, False

    # Validate authserv-id against trusted inbound MX (Cloudflare Email Routing)
    # so a forged Authentication-Results header from an upstream relay is ignored (SEC-41).
    authserv_tokens = segments[0].strip().lower().split()
    authserv_id = authserv_tokens[0].rstrip(".") if authserv_tokens else ""
    if not _CLOUDFLARE_AUTHSERV_RE.match(authserv_id):
        return None, None, None, False

    found: dict[str, str] = {}
    dkim_aligned = False
    target_domain = (from_domain or "").strip().lower().rstrip(".")
    target_env_domain = (env_domain or "").strip().lower().rstrip(".")

    # Index 0 is authserv-id; resinfo entries begin at index 1.
    for segment in segments[1:]:
        match = _RESINFO_RE.match(segment)
        if match is None:
            continue
        mechanism = match.group(1).lower()
        result = match.group(2).lower()
        propspec = match.group(3) or ""

        if mechanism == "dmarc" and result == "pass" and target_domain:
            header_from_vals = _extract_unquoted_props(propspec, "header.from")
            if any(
                not val or not _domain_matches_or_parent(target_domain, val)
                for val in header_from_vals
            ):
                # Misaligned or malformed DMARC header.from= must not pass.
                continue

        if mechanism == "spf" and result == "pass":
            smtp_mailfroms = _extract_unquoted_props(propspec, "smtp.mailfrom")
            smtp_helos = _extract_unquoted_props(propspec, "smtp.helo")
            if not target_env_domain:
                # Null MAIL FROM (<>) can only ever produce a HELO SPF pass, never MAIL FROM auth.
                continue
            if not smtp_mailfroms and smtp_helos:
                # RFC 7208 HELO-only SPF pass (null MAIL FROM:<>) must never authenticate From.
                continue
            if any(
                _extract_domain_from_auth_prop(val) != target_env_domain for val in smtp_mailfroms
            ):
                continue

        # Fail-closed when multiple entries appear for the same mechanism.
        existing = found.get(mechanism)
        if existing is None or (result in _FAIL_RESULTS and existing not in _FAIL_RESULTS):
            found[mechanism] = result

        if mechanism == "dkim" and result == "pass" and target_domain:
            signing_vals = _extract_unquoted_props(propspec, "header.d")
            if signing_vals and all(
                bool(val)
                and "@" not in val
                and val.strip().lstrip("@").rstrip(".").lower() == target_domain
                for val in signing_vals
            ):
                dkim_aligned = True

    if found.get("dkim") in _FAIL_RESULTS:
        dkim_aligned = False

    return found.get("spf"), found.get("dkim"), found.get("dmarc"), dkim_aligned


def _bounded_parts(msg: Message) -> list[Message]:
    """Walk MIME parts up to ``MAX_MIME_PARTS``, rejecting malformed/deep trees."""
    parts: list[Message] = []
    try:
        for part in msg.walk():
            parts.append(part)
            if len(parts) > MAX_MIME_PARTS:
                raise InvalidInboundEmailError("e-posten inneholder for mange MIME-deler")
    except RecursionError as error:
        raise InvalidInboundEmailError("e-posten har for dyp MIME-struktur") from error
    return parts


# Non-MIME, quadratic-CPU (punycode), or UnicodeError-raising codecs that
# must never be used to decode untrusted inbound email text/HTML parts.
_DISALLOWED_EMAIL_CODECS = frozenset(
    {"idna", "punycode", "undefined", "unicode-escape", "raw-unicode-escape", "utf-7"}
)


def _resolve_safe_email_charset(raw_charset: str | None) -> str:
    candidate = (raw_charset or "utf-8").strip()
    if not candidate:
        return "utf-8"
    try:
        info = codecs.lookup(candidate)
    except (LookupError, ValueError):
        return "utf-8"
    if not getattr(info, "_is_text_encoding", True) or info.name in _DISALLOWED_EMAIL_CODECS:
        return "utf-8"
    return info.name


def _decode_text_part(part: Message, *, limit: int) -> str | None:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes) or not payload:
        return None
    # Bound decoded bytes before decoding so a 25 MiB HTML/text part does not
    # burn CPU decoding megabytes that are immediately sliced away.
    bounded = payload[: limit * 4]
    charset = _resolve_safe_email_charset(part.get_content_charset())
    try:
        decoded = bounded.decode(charset, errors="replace")
    except (LookupError, UnicodeError, ValueError):
        decoded = bounded.decode("utf-8", errors="replace")
    return decoded[:limit] if decoded else None


def _extract_body_parts(parts: list[Message]) -> tuple[str | None, str | None, str | None]:
    """Return ``(body_excerpt, full_plain_text, full_html)`` from non-attachment body parts."""
    plain_text: str | None = None
    html_body: str | None = None
    for part in parts:
        if part.is_multipart():
            continue
        ctype = part.get_content_type().lower()
        disposition = (part.get_content_disposition() or "").lower()
        if disposition == "attachment":
            continue
        if ctype == "text/plain" and plain_text is None:
            decoded = _decode_text_part(part, limit=MAX_BODY_TEXT_CHARS)
            if decoded and decoded.strip():
                plain_text = decoded
        elif ctype == "text/html" and html_body is None:
            decoded = _decode_text_part(part, limit=MAX_BODY_HTML_CHARS)
            if decoded and decoded.strip():
                html_body = decoded
        if plain_text is not None and html_body is not None:
            break

    excerpt: str | None = None
    plain_only_fwd_headers = False
    if plain_text:
        cleaned_lines: list[str] = []
        for raw_line in plain_text.splitlines():
            line = _INVISIBLE_EXCERPT_RE.sub("", raw_line).replace("\u00a0", " ").strip()
            if line:
                cleaned_lines.append(line)
        compact = "\n".join(cleaned_lines).strip()
        if compact:
            excerpt = compact[:MAX_BODY_EXCERPT_CHARS]
            plain_only_fwd_headers = all(_FWD_HEADER_LINE_RE.match(ln) for ln in cleaned_lines)
    if (excerpt is None or plain_only_fwd_headers) and html_body:
        readable = email_pdf.extract_readable_body_text(
            body_html=html_body,
            body_text=None,
            max_chars=MAX_BODY_EXCERPT_CHARS,
        )
        if readable:
            excerpt = readable[:MAX_BODY_EXCERPT_CHARS]
    if excerpt is not None and _DROPPED_ATTACHMENTS_MARKER in excerpt:
        # Strip our internal warning tag repeatedly from untrusted email prose
        # so nested smuggling (e.g. "[Myntos-[Myntos-varsel]varsel]") cannot
        # reconstruct a fake authoritative intake warning after one pass.
        while _DROPPED_ATTACHMENTS_MARKER in excerpt:
            excerpt = excerpt.replace(_DROPPED_ATTACHMENTS_MARKER, "")
        excerpt = excerpt.strip() or None
    return excerpt, plain_text, html_body


def _parse_sent_at(msg: Message) -> datetime | None:
    raw_date = msg.get("Date")
    if not raw_date:
        return None
    try:
        parsed = parsedate_to_datetime(str(raw_date))
        utc_dt = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if not (1970 <= utc_dt.year <= 2100):
        return None
    return utc_dt


def _is_automated_bounce(msg: Message, *, envelope_from: str) -> bool:
    """Detect delivery-status bounces and vacation auto-replies (never real receipts).

    Note: ``Auto-Submitted: auto-generated`` is intentionally NOT skipped because
    legitimate payment receipt systems (Stripe, PayPal, Apple, Shopify, etc.)
    often stamp automated transactional receipts with ``auto-generated``.
    """
    ctype = msg.get_content_type().lower()
    if ctype == "multipart/report":
        raw_report = msg.get_param("report-type")
        report_type = raw_report.strip().lower() if isinstance(raw_report, str) else ""
        if report_type in ("delivery-status", "disposition-notification", ""):
            return True
    auto_submitted = (msg.get("Auto-Submitted") or "").strip().lower()
    if auto_submitted.startswith("auto-replied"):
        return True
    env_clean = envelope_from.strip().lower()
    from_hdr = (msg.get("From") or "").strip().lower()
    return bool(not env_clean and ("mailer-daemon@" in from_hdr or "postmaster@" in from_hdr))


def _safe_filename(raw_name: str | None, *, index: int, content_type: str) -> str:
    ext = _EXT_BY_TYPE.get(content_type, "bin")
    if raw_name:
        # Strip any path components before sanitising characters.
        leaf = raw_name.replace("\\", "/").rsplit("/", 1)[-1]
        cleaned = _SAFE_FILENAME.sub("-", leaf).strip(" .-")
        if cleaned:
            return cleaned[:255]
    return f"vedlegg-{index + 1}.{ext}"


def _safe_dropped_filename(raw_name: str | None, *, position: int) -> str:
    if raw_name:
        leaf = raw_name.replace("\\", "/").rsplit("/", 1)[-1]
        cleaned = _SAFE_FILENAME.sub("-", leaf).strip(" .-")
        if cleaned:
            return cleaned[:120]
    return f"vedlegg-{position}"


def format_dropped_attachments_notice(
    dropped_names: Sequence[str],
    *,
    dropped_count: int,
    max_attachments: int = MAX_ATTACHMENTS_PER_EMAIL,
) -> str | None:
    """Format a Norwegian Bokmål notice describing attachments skipped past the per-email cap."""
    if dropped_count <= 0:
        return None
    shown_names = [name for name in dropped_names[:10] if name]
    remaining = max(0, dropped_count - len(shown_names))
    if shown_names:
        names_text = ", ".join(shown_names)
        if remaining > 0:
            names_text = f"{names_text} (+ {remaining} til)"
        detail = f": {names_text}"
    else:
        detail = ""
    return (
        f"Obs: E-posten hadde for mange vedlegg (maks {max_attachments} per e-post). "
        f"{dropped_count} vedlegg ble utelatt og ikke tatt med{detail}. "
        "Send de resterende vedleggene i en ny e-post eller last dem opp direkte i Innboks."
    )


def append_dropped_attachments_notice(body_excerpt: str | None, notice: str | None) -> str | None:
    """Persist an authoritative dropped-attachments notice inside ``body_excerpt``."""
    if not notice:
        return body_excerpt
    tagged = f"{_DROPPED_ATTACHMENTS_MARKER} {notice}"
    if not body_excerpt:
        return tagged
    return f"{body_excerpt}\n\n{tagged}"


def extract_dropped_attachments_notice(body_excerpt: str | None) -> str | None:
    """Extract the Myntos dropped-attachments notice from ``body_excerpt``, if present."""
    if not body_excerpt:
        return None
    for line in body_excerpt.splitlines():
        stripped = line.strip()
        if stripped.startswith(_DROPPED_ATTACHMENTS_MARKER):
            message = stripped.removeprefix(_DROPPED_ATTACHMENTS_MARKER).strip()
            return message or None
    return None


def readable_body_excerpt(body_excerpt: str | None) -> str | None:
    """Return ``body_excerpt`` with the internal marker prefix stripped for human display."""
    if not body_excerpt or _DROPPED_ATTACHMENTS_MARKER not in body_excerpt:
        return body_excerpt
    return body_excerpt.replace(f"{_DROPPED_ATTACHMENTS_MARKER} ", "")


@dataclass(frozen=True)
class _CandidatePart:
    raw_filename: str | None
    payload: bytes
    is_inline_cid: bool


def _collect_inline_cid_images(parts: list[Message]) -> tuple[tuple[str, bytes], ...]:
    """Collect bounded inline ``Content-ID`` images for HTML receipt PDF rendering."""
    collected: list[tuple[str, bytes]] = []
    seen_cids: set[str] = set()
    for part in parts:
        if len(collected) >= email_pdf_images.MAX_INLINE_PDF_IMAGES:
            break
        if part.is_multipart():
            continue
        disposition = (part.get_content_disposition() or "").lower()
        if disposition == "attachment":
            continue
        raw_cid = part.get("Content-ID")
        if not raw_cid:
            continue
        cid = str(raw_cid).strip().strip("<>").strip().lower()
        if not cid or cid in seen_cids:
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not email_pdf_images.is_supported_inline_image_bytes(
            payload
        ):
            continue
        seen_cids.add(cid)
        collected.append((cid, payload))
    return tuple(collected)


def _collect_candidate_parts(
    parts: list[Message], *, has_rich_html_body: bool = False
) -> list[_CandidatePart]:
    candidates: list[_CandidatePart] = []
    total_decoded_bytes = 0
    for part in parts:
        if part.is_multipart():
            continue
        ctype = part.get_content_type().lower()
        disposition = (part.get_content_disposition() or "").lower()
        filename = part.get_filename()
        # Skip plain body parts unless explicitly attached.
        if ctype in ("text/plain", "text/html") and disposition != "attachment":
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        total_decoded_bytes += len(payload)
        if total_decoded_bytes > MAX_TOTAL_ATTACHMENT_BYTES:
            raise InvalidInboundEmailError(
                "vedleggene i e-posten overskrider maks samlet størrelse"
            )
        is_inline_cid = disposition != "attachment" and bool(part.get("Content-ID"))
        candidates.append(
            _CandidatePart(
                raw_filename=filename,
                payload=payload,
                is_inline_cid=is_inline_cid,
            )
        )

    # Real-world invoice emails frequently include HTML signature logos with
    # Content-ID alongside the real PDF attachment. Ignore Content-ID inline
    # decorations whenever explicit attachments exist; if the email carries a
    # rich HTML body without explicit attachments (e.g. a payment receipt email
    # with an inline brand logo), ignore inline logos below 50 KiB so the HTML
    # body is rendered to PDF instead of saving the company logo as the receipt.
    has_explicit = any(not part.is_inline_cid for part in candidates)
    if has_explicit:
        return [part for part in candidates if not part.is_inline_cid]
    inline_floor = (
        _INLINE_HTML_LOGO_MAX_BYTES if has_rich_html_body else _INLINE_TRACKING_PIXEL_MAX_BYTES
    )
    return [
        part for part in candidates if not (part.is_inline_cid and len(part.payload) < inline_floor)
    ]


def parse_inbound_email(raw_mime: bytes, *, envelope_from: str) -> ParsedEmail:
    """Parse ``raw_mime`` bytes into metadata, auth headers and validated attachments."""
    if not raw_mime:
        raise InvalidInboundEmailError("e-postinnholdet er tomt")
    if len(raw_mime) > MAX_RAW_EMAIL_BYTES:
        raise InvalidInboundEmailError("e-posten overskrider maksgrensen på 26 MB")

    try:
        msg = email.message_from_bytes(raw_mime, policy=email.policy.default)
        _, env_addr = _extract_address(envelope_from)
        sender_name, header_from, has_header_from = _extract_single_from_header(msg)
        sender_email = header_from or env_addr
        if not sender_email:
            raise InvalidInboundEmailError("e-posten mangler avsenderadresse")

        from_domain = address_rules.email_domain(sender_email)
        env_domain = address_rules.email_domain(env_addr)
        reply_to = _extract_reply_to(msg, from_domain=from_domain)

        raw_sha256 = hashlib.sha256(raw_mime).hexdigest()
        raw_msg_id = _clean_single_line(msg.get("Message-ID"), limit=255)
        message_id = raw_msg_id or f"<sha256:{raw_sha256}@myntos.local>"

        subject = _clean_single_line(msg.get("Subject"), limit=500)
        sent_at = _parse_sent_at(msg)
        automated_bounce = _is_automated_bounce(msg, envelope_from=env_addr)
        parts = _bounded_parts(msg)
        body_excerpt, body_text, body_html = _extract_body_parts(parts)
        html_readable = (
            email_pdf.extract_readable_body_text(body_html=body_html, body_text=None)
            if body_html
            else ""
        )
        has_rich_html = len(html_readable) >= _RICH_HTML_TEXT_MIN_CHARS
        if len(html_readable) >= 20:
            readable_body = html_readable
        elif body_text:
            readable_body = (
                email_pdf.extract_readable_body_text(body_html=None, body_text=body_text)
                or html_readable
            )
        else:
            readable_body = html_readable
        spf, dkim, dmarc, dkim_aligned = _parse_auth_results(
            msg,
            from_domain=from_domain if has_header_from else None,
            env_domain=env_domain,
        )
        if not has_header_from:
            # Never persist positive SPF/DKIM/DMARC passes when the RFC 5322
            # From: header was absent and sender_email fell back to MAIL FROM:
            # downstream trust, autopost, and spam-rescue checks read the DB
            # columns without knowing From: was missing. Retain fail results so
            # spoof warnings and spoof rate-limiting remain active.
            if spf == "pass":
                spf = None
            if dkim == "pass":
                dkim = None
            if dmarc == "pass":
                dmarc = None
            dkim_aligned = False
        candidates = _collect_candidate_parts(parts, has_rich_html_body=has_rich_html)
        inline_images = _collect_inline_cid_images(parts) if body_html else ()
    except InvalidInboundEmailError:
        raise
    except RecursionError as error:
        raise InvalidInboundEmailError("e-posten har for dyp MIME-struktur") from error
    except (
        email.errors.MessageError,
        ValueError,
        KeyError,
        TypeError,
        LookupError,
        UnicodeError,
    ) as error:
        raise InvalidInboundEmailError(
            "e-posten har ugyldige MIME-headere eller struktur"
        ) from error

    attachments: list[ParsedAttachment] = []
    skipped = 0
    dropped_over_limit_count = 0
    dropped_over_limit_names: list[str] = []
    for candidate in candidates:
        try:
            detected_type = bilag_service.validate_document(candidate.payload)
        except (UnsupportedDocumentError, DocumentTooLargeError):
            skipped += 1
            continue
        if len(attachments) >= MAX_ATTACHMENTS_PER_EMAIL:
            skipped += 1
            dropped_over_limit_count += 1
            if len(dropped_over_limit_names) < _MAX_RECORDED_DROPPED_NAMES:
                dropped_over_limit_names.append(
                    _safe_dropped_filename(
                        candidate.raw_filename,
                        position=MAX_ATTACHMENTS_PER_EMAIL + dropped_over_limit_count,
                    )
                )
            continue
        idx = len(attachments)
        attachments.append(
            ParsedAttachment(
                index=idx,
                filename=_safe_filename(
                    candidate.raw_filename, index=idx, content_type=detected_type
                ),
                content_type=detected_type,
                content=candidate.payload,
                sha256=hashlib.sha256(candidate.payload).hexdigest(),
            )
        )

    # Preserve an empty SMTP MAIL FROM (<>) as "" instead of copying sender_email:
    # fabricating envelope_from == sender_email lets a null-envelope HELO SPF pass
    # satisfy domain alignment and bypass KUN_GODKJENTE / Søppelpost / trust checks.
    return ParsedEmail(
        message_id=message_id,
        sender_email=sender_email,
        sender_name=sender_name,
        envelope_from=env_addr,
        reply_to=reply_to,
        subject=subject,
        body_excerpt=body_excerpt,
        spf_result=spf,
        dkim_result=dkim,
        dmarc_result=dmarc,
        attachments=tuple(attachments),
        skipped_attachments=skipped,
        dropped_attachment_count=dropped_over_limit_count,
        dropped_attachment_names=tuple(dropped_over_limit_names),
        dkim_aligned=dkim_aligned,
        has_header_from=has_header_from,
        body_text=body_text,
        body_html=body_html,
        sent_at=sent_at,
        raw_sha256=raw_sha256,
        is_automated_bounce=automated_bounce,
        inline_images=inline_images,
        readable_body=readable_body,
    )
