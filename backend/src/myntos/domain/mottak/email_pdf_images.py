"""Safe inline CID and data-URI image normalisation for email-body PDFs.

Decodes untrusted email images in a bounded child process (SEC-28) so native
Pillow decoders never execute inside the FastAPI worker. External URLs
(``http://`` / ``https://``) are never fetched.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import subprocess
import sys
import threading
from dataclasses import dataclass
from typing import Final

logger = logging.getLogger(__name__)

MAX_INLINE_PDF_IMAGES: Final = 6
MAX_INLINE_IMAGE_BYTES: Final = 2 * 1024 * 1024
MIN_INLINE_IMAGE_BYTES: Final = 64
MAX_DATA_URI_CHARS: Final = 900_000
_WORKER_TIMEOUT_SECONDS: Final = 15.0
_WORKER_SEMAPHORE: Final = threading.BoundedSemaphore(2)

_PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC: Final = b"\xff\xd8\xff"
_GIF_MAGIC: Final = (b"GIF87a", b"GIF89a")
_RIFF_MAGIC: Final = b"RIFF"
_WEBP_BRAND: Final = b"WEBP"


@dataclass(frozen=True)
class EmbeddedPdfImage:
    """One normalised baseline RGB JPEG ready to embed as a PDF XObject."""

    xobject_name: str
    jpeg_bytes: bytes
    width_px: int
    height_px: int


def is_supported_inline_image_bytes(data: bytes) -> bool:
    """Fast magic-byte gate for inline PNG, JPEG, WebP, or GIF payloads."""
    if not (MIN_INLINE_IMAGE_BYTES <= len(data) <= MAX_INLINE_IMAGE_BYTES):
        return False
    if data.startswith((_PNG_MAGIC, _JPEG_MAGIC)):
        return True
    if data.startswith(_GIF_MAGIC):
        return True
    return len(data) >= 12 and data[:4] == _RIFF_MAGIC and data[8:12] == _WEBP_BRAND


def decode_data_image_uri(uri: str) -> bytes | None:
    """Decode a ``data:image/(png|jpeg|jpg|webp|gif);base64,...`` URI, or ``None``."""
    cleaned = uri.strip()
    if len(cleaned) > MAX_DATA_URI_CHARS:
        return None
    head, sep, b64_part = cleaned.partition(",")
    if not sep:
        return None
    head_low = head.lower().replace(" ", "")
    if not head_low.endswith(";base64"):
        return None
    mime = head_low.removeprefix("data:").removesuffix(";base64").split(";", 1)[0]
    if mime not in ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"):
        return None
    try:
        raw = base64.b64decode("".join(b64_part.split()), validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw if is_supported_inline_image_bytes(raw) else None


def normalize_inline_images(raw_by_ref: dict[str, bytes]) -> dict[str, EmbeddedPdfImage]:
    """Normalise up to :data:`MAX_INLINE_PDF_IMAGES` inline images in an isolated child."""
    candidates: dict[str, str] = {}
    for ref, raw in raw_by_ref.items():
        if len(candidates) >= MAX_INLINE_PDF_IMAGES:
            break
        if not is_supported_inline_image_bytes(raw):
            continue
        candidates[ref] = base64.b64encode(raw).decode("ascii")
    if not candidates:
        return {}

    stdin_bytes = json.dumps(candidates).encode("utf-8")
    try:
        from myntos.core.media_subprocess import safe_media_subprocess_env

        with _WORKER_SEMAPHORE:
            completed = subprocess.run(
                [sys.executable, "-I", "-m", "myntos.domain.mottak._inline_image_worker"],
                input=stdin_bytes,
                capture_output=True,
                timeout=_WORKER_TIMEOUT_SECONDS,
                check=False,
                env=safe_media_subprocess_env(),
            )
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("Inline email image normalisation child timed out or failed", exc_info=True)
        return {}
    if completed.returncode != 0 or not completed.stdout:
        return {}

    try:
        decoded = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    if not isinstance(decoded, dict):
        return {}

    embedded: dict[str, EmbeddedPdfImage] = {}
    for index, (ref, entry) in enumerate(decoded.items(), start=1):
        if not isinstance(entry, dict):
            continue
        b64_jpeg = entry.get("b64")
        width = entry.get("w")
        height = entry.get("h")
        if (
            not isinstance(b64_jpeg, str)
            or not isinstance(width, int)
            or not isinstance(height, int)
            or width <= 0
            or height <= 0
        ):
            continue
        try:
            jpeg_bytes = base64.b64decode(b64_jpeg, validate=True)
        except (binascii.Error, ValueError):
            continue
        embedded[ref] = EmbeddedPdfImage(
            xobject_name=f"Im{index}",
            jpeg_bytes=jpeg_bytes,
            width_px=width,
            height_px=height,
        )
    return embedded
