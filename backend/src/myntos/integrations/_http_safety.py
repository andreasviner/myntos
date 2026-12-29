"""Shared outbound HTTP path-segment validation, discovery SSRF, and PII scrubbing."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from myntos.core.urls import safe_https_url

# 11-digit Norwegian national identity numbers (fødselsnummer / D-nummer) and
# 9-digit organisasjonsnummer: strictly ASCII digits so Unicode numerals
# (e.g. Arabic-Indic or fullwidth digits) never match.
_FNR_RE = re.compile(r"(?<!\d)\d{11}(?!\d)", re.ASCII)
_ORGNR_RE = re.compile(r"^\d{9}$", re.ASCII)

_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_NAT64_WELL_KNOWN_NETWORK = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_NETWORK = ipaddress.ip_network("64:ff9b:1::/48")
_BLOCKED_HOST_EXACT = frozenset({"localhost", "localhost.localdomain", "ip6-localhost"})
_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".localdomain",
    ".home.arpa",
)

MAX_ERROR_RESPONSE_BYTES = 1 * 1024 * 1024


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if ``ip`` is loopback, private, link-local, CGNAT, or non-global."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.scope_id is not None:
            return True
        if ip.ipv4_mapped is not None:
            return _is_blocked_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and _is_blocked_ip(ip.sixtofour):
            return True
        if ip.teredo is not None and (_is_blocked_ip(ip.teredo[0]) or _is_blocked_ip(ip.teredo[1])):
            return True
        if ip.is_site_local or ip in _NAT64_WELL_KNOWN_NETWORK or ip in _NAT64_LOCAL_NETWORK:
            return True
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return True
    return isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK


def _parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _is_loopback_host(host: str) -> bool:
    cleaned = host.strip().rstrip(".").lower()
    if not cleaned:
        return False
    if cleaned in _BLOCKED_HOST_EXACT or cleaned.endswith(".localhost"):
        return True
    ip = _parse_ip_literal(cleaned)
    if ip is None:
        return False
    if ip.is_loopback:
        return True
    return (
        isinstance(ip, ipaddress.IPv6Address)
        and ip.ipv4_mapped is not None
        and ip.ipv4_mapped.is_loopback
    )


def _looks_like_obfuscated_ipv4(host: str) -> bool:
    labels = host.split(".")
    if not labels:
        return False
    for label in labels:
        if not label:
            return False
        if label.isascii() and label.isdigit():
            continue
        if label.startswith(("0x", "0X")) and len(label) > 2:
            try:
                int(label, 16)
                continue
            except ValueError:
                return False
        return False
    return True


def _is_blocked_discovery_host(raw_host: str) -> bool:
    host = raw_host.rstrip(".").lower()
    if not host or "%" in host or "\\" in host:
        return True
    literal = _parse_ip_literal(host)
    if literal is not None:
        return _is_blocked_ip(literal)
    try:
        ascii_host = host.encode("idna").decode("ascii").rstrip(".").lower()
    except UnicodeError:
        return True
    if ascii_host in _BLOCKED_HOST_EXACT or ascii_host.endswith(_BLOCKED_HOST_SUFFIXES):
        return True
    idna_ip = _parse_ip_literal(ascii_host)
    if idna_ip is not None:
        return _is_blocked_ip(idna_ip)
    if "." not in ascii_host:
        return True
    return _looks_like_obfuscated_ipv4(ascii_host)


def _has_unsafe_url_chars(value: str) -> bool:
    return any(
        ord(ch) < 0x20
        or 0x7F <= ord(ch) <= 0x9F
        or 0xD800 <= ord(ch) <= 0xDFFF
        or ch in "\u0085\u2028\u2029"
        or ch.isspace()
        for ch in value
    )


def _hosts_agree_with_httpx(
    cleaned: str,
    expected_scheme: str,
    parsed_host: str,
    parsed_port: int | None,
) -> bool:
    try:
        httpx_url = httpx.URL(cleaned)
    except (httpx.InvalidURL, UnicodeError):
        return False
    if httpx_url.scheme.lower() != expected_scheme:
        return False
    if httpx_url.username or httpx_url.password or httpx_url.fragment:
        return False
    if parsed_port == 0 or httpx_url.port == 0:
        return False
    default_port = 443 if expected_scheme == "https" else 80
    eff_parsed_port = parsed_port if parsed_port is not None else default_port
    eff_httpx_port = httpx_url.port if httpx_url.port is not None else default_port
    if eff_parsed_port != eff_httpx_port:
        return False
    raw_httpx_host = (httpx_url.host or "").rstrip(".").lower()
    raw_parsed_host = parsed_host.rstrip(".").lower()
    if not raw_httpx_host or not raw_parsed_host:
        return False
    ip_a = _parse_ip_literal(raw_parsed_host)
    ip_b = _parse_ip_literal(raw_httpx_host)
    if ip_a is not None or ip_b is not None:
        return ip_a is not None and ip_b is not None and ip_a == ip_b
    try:
        return raw_parsed_host.encode("idna").decode("ascii") == raw_httpx_host.encode(
            "idna"
        ).decode("ascii")
    except UnicodeError:
        return False


def normalize_discovery_endpoint_url(candidate: str, *, well_known_url: str) -> str | None:
    """Validate and normalize an OAuth/OIDC discovery endpoint URL against SSRF.

    When ``well_known_url`` is a public ``https://`` URL, requires ``candidate``
    to be a clean fragment-free ``https://`` URL targeting a non-local,
    non-private host that ``urlparse`` and ``httpx.URL`` parse identically
    (blocking private/loopback/link-local/CGNAT IPs, obfuscated IPv4,
    single-label internal hosts, port ``0``, and ``localhost``/``.local``/
    ``.internal`` names).

    Plain ``http://`` endpoints (and loopback discovery endpoints) are accepted
    only when ``well_known_url`` itself targets ``http://`` or a loopback host
    (local test stubs), and are then strictly restricted to the stub's own host
    or loopback regardless of scheme so a stub cannot redirect outbound calls
    to cloud metadata or arbitrary external addresses.
    """
    if not isinstance(candidate, str) or not isinstance(well_known_url, str):
        return None
    try:
        wk_parsed = urlparse(well_known_url.strip())
    except ValueError:
        return None
    wk_scheme = wk_parsed.scheme.lower()
    wk_host = (wk_parsed.hostname or "").rstrip(".").lower()
    if wk_scheme not in {"http", "https"} or not wk_host:
        return None
    local_stub = wk_scheme == "http" or _is_loopback_host(wk_host)

    https_clean = safe_https_url(candidate)
    if https_clean is not None:
        parsed = urlparse(https_clean)
        host = (parsed.hostname or "").rstrip(".").lower()
        if parsed.fragment or "#" in https_clean or "\\" in parsed.netloc or "%" in host:
            return None
        if not _hosts_agree_with_httpx(https_clean, "https", host, parsed.port):
            return None
        if local_stub:
            if host != wk_host and not _is_loopback_host(host):
                return None
        elif _is_blocked_discovery_host(host):
            return None
        return https_clean

    if wk_scheme != "http":
        return None
    cleaned = candidate.strip()
    if not cleaned or _has_unsafe_url_chars(cleaned):
        return None
    before_query = cleaned.split("?", 1)[0].split("#", 1)[0]
    if "\\" in before_query:
        return None
    try:
        parsed = urlparse(cleaned)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() != "http" or parsed.fragment or "#" in cleaned:
        return None
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or "%" in host or parsed.username is not None or parsed.password is not None:
        return None
    if not _hosts_agree_with_httpx(cleaned, "http", host, port):
        return None
    if host != wk_host and not _is_loopback_host(host):
        return None
    return cleaned


class ResponseTooLargeError(Exception):
    """Raised when a streamed HTTP response exceeds its allowed byte budget."""

    def __init__(self, max_bytes: int, *, status_code: int) -> None:
        self.max_bytes = max_bytes
        self.status_code = status_code
        super().__init__(f"HTTP response exceeded {max_bytes} bytes")


def safe_path_segment(
    value: str,
    *,
    label: str = "path segment",
    error_cls: type[Exception] = ValueError,
) -> str:
    """Validate and percent-encode a single outbound URL path segment.

    Rejects empty values, RFC 3986 dot-segments (``.`` / ``..``), path
    separators, query/fragment delimiters, and ASCII control characters before
    calling ``urllib.parse.quote(..., safe="")``.
    """
    cleaned = value.strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or any(ch in "/\\?#" or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)
    ):
        raise error_cls(f"invalid {label}")
    return quote(cleaned, safe="")


def safe_orgnr_segment(
    orgnr: str,
    *,
    error_cls: type[Exception] = ValueError,
) -> str:
    """Validate a 9-digit Norwegian organisasjonsnummer for use in an outbound URL path."""
    cleaned = orgnr.strip()
    if not _ORGNR_RE.fullmatch(cleaned):
        raise error_cls("invalid organisasjonsnummer")
    return cleaned


def scrub_fnr_text(text: str, *, limit: int = 400) -> str:
    """Truncate an upstream error body and redact 11-digit fødselsnummer/D-nummer tokens."""
    if limit <= 0:
        return ""
    # Extend the slice past any trailing ASCII digits at the cut boundary before
    # scrubbing so an 11-digit national ID straddling ``limit`` cannot be sliced
    # into 10 unredacted digits (and a 12+ digit reference is not falsely clipped).
    end = min(len(text), limit)
    max_end = min(len(text), limit + 16)
    while end < max_end and text[end].isascii() and text[end].isdigit():
        end += 1
    return _FNR_RE.sub("[fnr]", text[:end])[:limit]


def strip_content_encoding_headers(
    raw_headers: list[tuple[bytes, bytes]],
) -> list[tuple[bytes, bytes]]:
    """Drop ``Content-Encoding`` / ``Content-Length`` after ``httpx`` streaming decompression.

    ``Response.aiter_bytes()`` yields already-decompressed bytes while keeping
    the original wire headers. Passing those raw headers straight into a new
    ``httpx.Response(..., content=bytes(buf))`` makes ``httpx`` attempt to
    decompress the payload a second time (``httpx.DecodingError``).
    """
    return [
        (key, val)
        for key, val in raw_headers
        if key.lower() not in (b"content-encoding", b"content-length")
    ]


def parse_iso_datetime(value: Any) -> datetime | None:
    """Parse an ISO 8601 timestamp string (supporting trailing ``Z``) or pass through datetime."""
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def make_http_client(timeout: httpx.Timeout) -> Callable[[], httpx.AsyncClient]:
    """Return a zero-arg factory producing hardened ``httpx.AsyncClient`` instances.

    Disables automatic redirect following and ignores proxy environment variables
    (``trust_env=False``) while giving each integration module a single ``_client``
    seam that tests can monkeypatch with a stub transport.
    """

    def _factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False)

    return _factory


async def send_bounded_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_bytes: int,
    max_error_bytes: int = MAX_ERROR_RESPONSE_BYTES,
    params: Any = None,
    headers: dict[str, str] | None = None,
    content: bytes | None = None,
    data: Any = None,
    files: Any = None,
    json: Any = None,
    auth: httpx.Auth | tuple[str, str] | None = None,
    follow_redirects: bool = False,
) -> httpx.Response:
    """Execute an HTTP request and read its body up to ``max_bytes`` via streaming.

    Protects the worker from unbounded upstream responses (including gzip
    expansion bombs) while returning a normal materialized ``httpx.Response``
    with decompressed headers stripped. Disables redirect following by default
    so bearer tokens cannot be forwarded across hosts even if a caller passes a
    client without ``follow_redirects=False``. Non-2xx responses (including 3xx
    redirects when ``follow_redirects=False``) are capped at ``max_error_bytes``.
    """
    stream_kwargs: dict[str, Any] = {"follow_redirects": follow_redirects}
    if params is not None:
        stream_kwargs["params"] = params
    if headers is not None:
        stream_kwargs["headers"] = headers
    if content is not None:
        stream_kwargs["content"] = content
    if data is not None:
        stream_kwargs["data"] = data
    if files is not None:
        stream_kwargs["files"] = files
    if json is not None:
        stream_kwargs["json"] = json
    if auth is not None:
        stream_kwargs["auth"] = auth

    async with client.stream(method, url, **stream_kwargs) as stream_resp:
        limit = max_bytes if 200 <= stream_resp.status_code < 300 else max_error_bytes
        raw_len = stream_resp.headers.get("content-length")
        if raw_len is not None:
            stripped_len = raw_len.strip()
            if stripped_len.isascii():
                try:
                    declared_len = int(stripped_len)
                except ValueError:
                    declared_len = -1
                if declared_len > limit:
                    raise ResponseTooLargeError(limit, status_code=stream_resp.status_code)

        buf = bytearray()
        async for chunk in stream_resp.aiter_bytes():
            if len(buf) + len(chunk) > limit:
                raise ResponseTooLargeError(limit, status_code=stream_resp.status_code)
            buf.extend(chunk)

        return httpx.Response(
            stream_resp.status_code,
            headers=strip_content_encoding_headers(stream_resp.headers.raw),
            content=bytes(buf),
            request=stream_resp.request,
        )
