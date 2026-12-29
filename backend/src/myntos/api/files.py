"""Safe download responses: strict headers and RFC-safe Content-Disposition."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from fastapi import UploadFile
from fastapi.responses import Response

FILE_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}

_PROTECTED_FILE_HEADERS = frozenset(
    {
        *(name.lower() for name in FILE_SECURITY_HEADERS),
        "content-disposition",
        "content-type",
    }
)
_ACTIVE_INLINE_MEDIA_TYPES = frozenset(
    {
        "text/html",
        "text/xsl",
        "application/xhtml+xml",
        "image/svg+xml",
        "text/javascript",
        "application/javascript",
        "application/x-javascript",
        "text/ecmascript",
        "application/ecmascript",
        "text/xml",
        "application/xml",
    }
)

_SAFE_CHAR_RE = re.compile(r"[^A-Za-z0-9._ -]")
_WHITESPACE_RE = re.compile(r"\s+")
_MAX_FILENAME_LEN = 120
_UPLOAD_CHUNK_BYTES = 64 * 1024
_NORWEGIAN_MAP = str.maketrans({"æ": "ae", "ø": "o", "å": "a", "Æ": "Ae", "Ø": "O", "Å": "A"})


async def read_upload_capped(upload: UploadFile, *, max_bytes: int) -> bytes:
    """Read at most ``max_bytes + 1`` bytes from ``upload`` in fixed chunks.

    Stopping one byte past ``max_bytes`` lets downstream domain validators emit
    their exact localized 413/422 refusal while preventing an oversized upload
    from buffering unbounded RAM.
    """
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative")
    limit = max_bytes + 1
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        chunk = await upload.read(min(_UPLOAD_CHUNK_BYTES, limit - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def _clean_filename_component(raw_name: str | None) -> str:
    raw = (raw_name or "").strip()
    raw = raw.replace("\\", "/").rsplit("/", 1)[-1]
    transliterated = raw.translate(_NORWEGIAN_MAP)
    ascii_name = (
        unicodedata.normalize("NFKD", transliterated).encode("ascii", "ignore").decode("ascii")
    )
    cleaned = _SAFE_CHAR_RE.sub("_", ascii_name)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" ._")
    if len(cleaned) > _MAX_FILENAME_LEN:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and 0 < len(ext) <= 12 and stem:
            cleaned = f"{stem[: _MAX_FILENAME_LEN - len(ext) - 1]}.{ext}"
        else:
            cleaned = cleaned[:_MAX_FILENAME_LEN]
    return cleaned


def safe_download_filename(filename: str | None, *, fallback: str = "dokument") -> str:
    """Return a clean ASCII filename safe inside a quoted Content-Disposition value.

    Strips path separators, control characters, quotes, semicolons, and non-ASCII
    characters so untrusted filenames (or fallbacks) cannot inject response headers
    or break out of quoted header parameters.
    """
    cleaned = _clean_filename_component(filename)
    if not cleaned:
        cleaned = _clean_filename_component(fallback) or "dokument"
    return cleaned


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _sanitize_media_type(media_type: str) -> str:
    cleaned = media_type.strip()
    if not cleaned or not cleaned.isascii() or _has_control_chars(cleaned):
        return "application/octet-stream"
    return cleaned


def _is_active_inline_media_type(base_media_type: str) -> bool:
    return base_media_type in _ACTIVE_INLINE_MEDIA_TYPES or base_media_type.endswith("+xml")


def content_disposition(
    disposition: Literal["attachment", "inline"],
    filename: str | None,
    *,
    fallback: str = "dokument",
) -> str:
    """Build a quoted ASCII Content-Disposition header value."""
    if disposition not in ("attachment", "inline"):
        raise ValueError(f"unsupported Content-Disposition value: {disposition!r}")
    safe_name = safe_download_filename(filename, fallback=fallback)
    return f'{disposition}; filename="{safe_name}"'


def file_response(
    content: bytes | str,
    *,
    media_type: str,
    filename: str | None,
    disposition: Literal["attachment", "inline"] = "attachment",
    fallback: str = "dokument",
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Return a file download Response with strict security headers."""
    safe_media_type = _sanitize_media_type(media_type)
    base_media_type = safe_media_type.split(";", 1)[0].strip().lower()
    effective_disposition: Literal["attachment", "inline"] = (
        "attachment"
        if disposition == "inline" and _is_active_inline_media_type(base_media_type)
        else disposition
    )
    headers: dict[str, str] = {}
    if extra_headers:
        for key, value in extra_headers.items():
            cleaned_key = key.strip()
            if (
                cleaned_key
                and cleaned_key.isascii()
                and value.isascii()
                and cleaned_key.lower() not in _PROTECTED_FILE_HEADERS
                and not _has_control_chars(cleaned_key)
                and not _has_control_chars(value)
            ):
                headers[cleaned_key] = value
    headers.update(FILE_SECURITY_HEADERS)
    headers["Content-Disposition"] = content_disposition(
        effective_disposition, filename, fallback=fallback
    )
    return Response(content=content, media_type=safe_media_type, headers=headers)
