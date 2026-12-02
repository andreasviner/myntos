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
from dataclasses import dataclass
from email.message import Message
from email.utils import getaddresses, parseaddr

from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError, UnsupportedDocumentError
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak.errors import InvalidInboundEmailError

# Cloudflare Email Routing caps raw messages at 25 MiB; give 1 MiB framing room.
MAX_RAW_EMAIL_BYTES = 26 * 1024 * 1024
MAX_ATTACHMENTS_PER_EMAIL = 10
MAX_MIME_PARTS = 100
MAX_TOTAL_ATTACHMENT_BYTES = 30 * 1024 * 1024
MAX_BODY_EXCERPT_CHARS = 1000
_INLINE_TRACKING_PIXEL_MAX_BYTES = 4096

_WHITESPACE_RUN = re.compile(r"[ \t\r\n]+")
_RESINFO_RE = re.compile(
    r"^\s*(spf|dkim|dmarc)(?:/\d+)?\s*=\s*"
    r"(pass|fail|softfail|neutral|none|permerror|temperror|policy|bestguesspass)"
    r"(?:\b(.*))?$",
    re.IGNORECASE | re.DOTALL,
)
_DKIM_HEADER_D_RE = re.compile(
    r'(?:^|\s)header\.d\s*=\s*"?([A-Za-z0-9._@-]+)"?',
    re.IGNORECASE,
)
_FAIL_RESULTS = frozenset({"fail", "softfail"})
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9æøåÆØÅ._ -]+")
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
    dkim_aligned: bool = False
    has_header_from: bool = True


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
    """Extract a single ``From`` address, rejecting multiple headers or addresses."""
    raw_headers = msg.get_all("From", ())
    if not raw_headers:
        return None, "", False
    if len(raw_headers) > 1:
        raise InvalidInboundEmailError("e-posten har flere From-headere")
    parsed_addrs = getaddresses([str(h) for h in raw_headers])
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
        if result == "bestguesspass":
            result = "pass"

        # Fail-closed when multiple entries appear for the same mechanism.
        existing = found.get(mechanism)
        if existing is None or (result in _FAIL_RESULTS and existing not in _FAIL_RESULTS):
            found[mechanism] = result

        if mechanism == "dkim" and result == "pass" and target_domain:
            d_match = _DKIM_HEADER_D_RE.search(propspec)
            if d_match is not None:
                signing_domain = d_match.group(1).strip().lstrip("@").rstrip(".").lower()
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


def _extract_body_excerpt(parts: list[Message]) -> str | None:
    """Return up to 1000 chars of the first plain-text body part, never HTML."""
    for part in parts:
        if part.is_multipart():
            continue
        if part.get_content_type().lower() != "text/plain":
            continue
        disposition = (part.get_content_disposition() or "").lower()
        if disposition == "attachment":
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            decoded = payload.decode(charset, errors="replace")
        except LookupError:
            decoded = payload.decode("utf-8", errors="replace")
        lines = [line.strip() for line in decoded.splitlines()]
        compact = "\n".join(line for line in lines if line).strip()
        if compact:
            return compact[:MAX_BODY_EXCERPT_CHARS]
    return None


def _safe_filename(raw_name: str | None, *, index: int, content_type: str) -> str:
    ext = _EXT_BY_TYPE.get(content_type, "bin")
    if raw_name:
        # Strip any path components before sanitising characters.
        leaf = raw_name.replace("\\", "/").rsplit("/", 1)[-1]
        cleaned = _SAFE_FILENAME.sub("-", leaf).strip(" .-")
        if cleaned:
            return cleaned[:255]
    return f"vedlegg-{index + 1}.{ext}"


@dataclass(frozen=True)
class _CandidatePart:
    raw_filename: str | None
    payload: bytes
    is_inline_cid: bool


def _collect_candidate_parts(parts: list[Message]) -> list[_CandidatePart]:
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
    # decorations whenever explicit attachments exist; if the email only has
    # inline images (e.g. a phone photo of a receipt), keep images above 4 KiB.
    has_explicit = any(not part.is_inline_cid for part in candidates)
    if has_explicit:
        return [part for part in candidates if not part.is_inline_cid]
    return [
        part
        for part in candidates
        if not (part.is_inline_cid and len(part.payload) < _INLINE_TRACKING_PIXEL_MAX_BYTES)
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

        raw_msg_id = _clean_single_line(msg.get("Message-ID"), limit=255)
        if raw_msg_id:
            message_id = raw_msg_id
        else:
            digest = hashlib.sha256(raw_mime).hexdigest()
            message_id = f"<sha256:{digest}@myntos.local>"

        subject = _clean_single_line(msg.get("Subject"), limit=500)
        parts = _bounded_parts(msg)
        body_excerpt = _extract_body_excerpt(parts)
        from_domain = address_rules.email_domain(sender_email)
        spf, dkim, dmarc, dkim_aligned = _parse_auth_results(msg, from_domain=from_domain)
        candidates = _collect_candidate_parts(parts)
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
    for candidate in candidates:
        if len(attachments) >= MAX_ATTACHMENTS_PER_EMAIL:
            skipped += 1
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
        dkim_aligned=dkim_aligned,
        has_header_from=has_header_from,
    )
