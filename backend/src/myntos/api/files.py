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


def safe_download_filename(filename: str | None, *, fallback: str = "dokument") -> str:
    """Return a clean ASCII filename safe inside a quoted Content-Disposition value.

    Strips path separators, control characters, quotes, semicolons, and non-ASCII
    characters so untrusted filenames cannot inject response headers or break
    out of quoted header parameters.
    """
    raw = (filename or "").strip()
    raw = raw.replace("\\", "/").rsplit("/", 1)[-1]
    transliterated = raw.translate(_NORWEGIAN_MAP)
    ascii_name = (
        unicodedata.normalize("NFKD", transliterated).encode("ascii", "ignore").decode("ascii")
    )
    cleaned = _SAFE_CHAR_RE.sub("_", ascii_name)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" ._")
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > _MAX_FILENAME_LEN:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and 0 < len(ext) <= 12 and stem:
            cleaned = f"{stem[: _MAX_FILENAME_LEN - len(ext) - 1]}.{ext}"
        else:
            cleaned = cleaned[:_MAX_FILENAME_LEN]
    return cleaned


def content_disposition(
    disposition: Literal["attachment", "inline"],
    filename: str | None,
    *,
    fallback: str = "dokument",
) -> str:
    """Build a quoted ASCII Content-Disposition header value."""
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
    headers = dict(FILE_SECURITY_HEADERS)
    headers["Content-Disposition"] = content_disposition(disposition, filename, fallback=fallback)
    if extra_headers:
        headers.update(extra_headers)
    return Response(content=content, media_type=media_type, headers=headers)
