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
_INVISIBLE_EXCERPT_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u206f\u2800\u3164\ufeff\uffa0]+"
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


def _clean_single_line(value: str | None, *, limit: int) -> str:
    if not value:
        return ""
    return _WHITESPACE_RUN.sub(" ", str(value)).strip()[:limit]


def _extract_address(header_value: str | None) -> tuple[str | None, str]:
    if not header_value:
        return None, ""
    raw_name, raw_addr = parseaddr(str(header_value))
    name = _clean_single_line(raw_name, limit=255) or None
    addr = raw_addr.strip().lower()[:320]
    return name, addr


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
        if len(structured_addrs) != 1:
            raise InvalidInboundEmailError(
                "e-posten må ha nøyaktig én avsenderadresse i From-headeren"
            )
        addr_obj = structured_addrs[0]
        username = (getattr(addr_obj, "username", "") or "").strip()
        domain = (getattr(addr_obj, "domain", "") or "").strip()
        if not username or not domain or any(ch.isspace() for ch in f"{username}@{domain}"):
            raise InvalidInboundEmailError("ugyldig avsenderadresse i From-headeren")
        addr = f"{username}@{domain}".lower()[:320]
        raw_name = str(getattr(addr_obj, "display_name", "") or "")
        name = _clean_single_line(raw_name, limit=255) or None
        return name, addr, True
    parsed_addrs = getaddresses([str(header)])
    if len(parsed_addrs) != 1:
        raise InvalidInboundEmailError("e-posten må ha nøyaktig én avsenderadresse i From-headeren")
    raw_name, raw_addr = parsed_addrs[0]
    addr = raw_addr.strip().lower()[:320]
    if not addr or "@" not in addr:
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


def _extract_unquoted_prop(propspec: str, key: str) -> str | None:
    """Extract ``key=value`` from an RFC 8601 propspec, ignoring matches inside quoted strings."""
    tokens: list[str] = []
    buf: list[str] = []
    in_quotes = False
    escaped = False
    for ch in propspec:
        if escaped:
            if not in_quotes:
                buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            if not in_quotes:
                buf.append(ch)
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch.isspace() and not in_quotes:
            if buf:
                tokens.append("".join(buf))
                buf = []
            continue
        buf.append(ch)
    if buf:
        tokens.append("".join(buf))

    key_low = key.lower()
    for token in tokens:
        if "=" not in token:
            continue
        lhs, rhs = token.split("=", 1)
        if lhs.strip().lower() == key_low:
            cleaned = rhs.strip().strip('"').strip()
            if cleaned and re.fullmatch(r"[A-Za-z0-9._@-]+", cleaned):
                return cleaned
    return None


def _domain_matches_or_parent(target_domain: str, candidate_domain: str) -> bool:
    """True when ``candidate_domain`` equals ``target_domain`` or is a parent org domain."""
    cand = candidate_domain.strip().lstrip("@").rstrip(".").lower()
    if not cand or not target_domain:
        return False
    return cand == target_domain or target_domain.endswith(f".{cand}")


def _parse_auth_results(
    msg: Message, *, from_domain: str | None = None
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
    if not (authserv_id == "mx.cloudflare.net" or authserv_id.endswith(".cloudflare.net")):
        return None, None, None, False

    found: dict[str, str] = {}
    dkim_aligned = False
    target_domain = (from_domain or "").strip().lower().rstrip(".")

    # Index 0 is authserv-id; resinfo entries begin at index 1.
    for segment in segments[1:]:
        match = _RESINFO_RE.match(segment)
        if match is None:
            continue
        mechanism = match.group(1).lower()
        result = match.group(2).lower()
        propspec = match.group(3) or ""

        if mechanism == "dmarc" and result == "pass" and target_domain:
            header_from = _extract_unquoted_prop(propspec, "header.from")
            if header_from is not None and not _domain_matches_or_parent(
                target_domain, header_from
            ):
                # Misaligned DMARC header.from= (parser differential) must not pass.
                continue

        # Fail-closed when multiple entries appear for the same mechanism.
        existing = found.get(mechanism)
        if existing is None or (result in _FAIL_RESULTS and existing not in _FAIL_RESULTS):
            found[mechanism] = result

        if mechanism == "dkim" and result == "pass" and target_domain:
            signing_raw = _extract_unquoted_prop(propspec, "header.d")
            if signing_raw is not None:
                signing_domain = signing_raw.strip().lstrip("@").rstrip(".").lower()
                if signing_domain == target_domain:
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


def _decode_text_part(part: Message, *, limit: int) -> str | None:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes) or not payload:
        return None
    charset = part.get_content_charset() or "utf-8"
    try:
        decoded = payload.decode(charset, errors="replace")
    except LookupError:
        decoded = payload.decode("utf-8", errors="replace")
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
        # Strip our internal warning tag from untrusted email prose so a sender
        # cannot spoof Myntos-generated intake warnings.
        excerpt = excerpt.replace(_DROPPED_ATTACHMENTS_MARKER, "").strip() or None
    return excerpt, plain_text, html_body


def _parse_sent_at(msg: Message) -> datetime | None:
    raw_date = msg.get("Date")
    if not raw_date:
        return None
    try:
        parsed = parsedate_to_datetime(str(raw_date))
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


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

        _, reply_to_addr = _extract_address(msg.get("Reply-To"))
        reply_to = reply_to_addr or None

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
        from_domain = address_rules.email_domain(sender_email)
        spf, dkim, dmarc, dkim_aligned = _parse_auth_results(msg, from_domain=from_domain)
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
        try:
            detected_type = bilag_service.validate_document(candidate.payload)
        except (UnsupportedDocumentError, DocumentTooLargeError):
            skipped += 1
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

    return ParsedEmail(
        message_id=message_id,
        sender_email=sender_email,
        sender_name=sender_name,
        envelope_from=env_addr or sender_email,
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
