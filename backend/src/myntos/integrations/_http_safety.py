"""Shared outbound HTTP path-segment validation and error-body PII scrubbing."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

# 11-digit Norwegian national identity numbers (fødselsnummer / D-nummer).
_FNR_RE = re.compile(r"(?<!\d)\d{11}(?!\d)")
_ORGNR_RE = re.compile(r"^\d{9}$")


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
    return _FNR_RE.sub("[fnr]", text[:limit])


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
