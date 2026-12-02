"""Company logo upload, normalisation, loading, and cleanup for invoice PDFs.

Logos are optional presentation assets stored in :class:`DocumentStorage` as
normalised baseline RGB JPEGs so :mod:`myntos.domain.faktura.pdf` can embed
them directly as pure-Python ``/DCTDecode`` Image XObjects without loading
native image libraries in the PDF renderer.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import weakref
from dataclasses import dataclass
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.errors import InvalidLogoError, LogoNotFoundError
from myntos.domain.ledger.models import Company
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

MAX_LOGO_BYTES: Final = 512 * 1024  # 512 KB
LOGO_CONTENT_TYPE: Final = "image/jpeg"
_CHILD_TIMEOUT_SECONDS: Final = 20.0

_PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC: Final = b"\xff\xd8\xff"

# JPEG Start-Of-Frame markers that carry (height, width) at payload offset +1..+5.
_SOF_MARKERS: Final = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)


@dataclass(frozen=True)
class LogoImage:
    """Normalised baseline RGB JPEG bytes with pixel dimensions for PDF embedding."""

    jpeg_bytes: bytes
    width_px: int
    height_px: int


def sniff_logo_content_type(content: bytes) -> str:
    """Validate magic bytes and return the MIME type, or raise :class:`InvalidLogoError`."""
    if not content:
        raise InvalidLogoError("logofilen er tom")
    if len(content) > MAX_LOGO_BYTES:
        raise InvalidLogoError("firmalogoen kan være maks 512 KB")
    if content.startswith(_PNG_MAGIC):
        return "image/png"
    if content.startswith(_JPEG_MAGIC):
        return "image/jpeg"
    raise InvalidLogoError("firmalogoen må være en gyldig PNG- eller JPEG-fil")


def jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Read ``(width, height)`` from a baseline/standard JPEG byte stream in pure Python."""
    if len(data) < 4 or not data.startswith(b"\xff\xd8"):
        raise InvalidLogoError("ugyldig JPEG-bilde")
    pos = 2
    length = len(data)
    while pos < length:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < length and data[pos] == 0xFF:
            pos += 1
        if pos >= length:
            break
        marker = data[pos]
        pos += 1
        # Standalone markers without a length payload.
        if marker in {0xD8, 0xD9, 0x01} or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > length:
            break
        seg_len = int.from_bytes(data[pos : pos + 2], "big")
        if seg_len < 2 or pos + seg_len > length:
            break
        if marker in _SOF_MARKERS:
            if seg_len < 7:
                break
            height = int.from_bytes(data[pos + 3 : pos + 5], "big")
            width = int.from_bytes(data[pos + 5 : pos + 7], "big")
            if width <= 0 or height <= 0:
                raise InvalidLogoError("ugyldig størrelse på logo")
            return width, height
        pos += seg_len
    raise InvalidLogoError("kunne ikke lese bildestørrelse fra logo")


_CHILD_CONCURRENCY = 2
_CHILD_SEMAPHORES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _child_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _CHILD_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_CHILD_CONCURRENCY)
        _CHILD_SEMAPHORES[loop] = sem
    return sem


async def _normalize_in_child(content: bytes) -> bytes:
    """Decode and normalise uploaded logo bytes in a bounded child interpreter (SEC-28)."""
    async with _child_semaphore():
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "myntos.domain.faktura._logo_worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(content), timeout=_CHILD_TIMEOUT_SECONDS
            )
        except TimeoutError as error:
            process.kill()
            await process.wait()
            logger.error("Invoice logo normalisation timed out", exc_info=error)
            raise InvalidLogoError("kunne ikke behandle logobildet i tide") from error
        except BaseException:
            # Ensure cancelled requests / shutdowns never leave zombie logo workers behind.
            process.kill()
            await process.wait()
            raise
    if process.returncode != 0 or not stdout:
        logger.warning(
            "Invoice logo normalisation failed (exit %s, %s)",
            process.returncode,
            stderr.decode(errors="replace").strip()[:80],
        )
        raise InvalidLogoError("kunne ikke lese bildefilen som PNG eller JPEG")
    return stdout


async def upload_logo(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    content: bytes,
) -> LogoImage:
    """Validate, normalise, store, and attach an invoice logo to ``company``."""
    sniff_logo_content_type(content)
    jpeg_bytes = await _normalize_in_child(content)
    width_px, height_px = jpeg_dimensions(jpeg_bytes)

    key = await storage.save(
        content=jpeg_bytes,
        filename="logo.jpg",
        content_type=LOGO_CONTENT_TYPE,
    )
    old_key = company.logo_storage_key
    company.logo_storage_key = key
    company.logo_content_type = LOGO_CONTENT_TYPE
    await db.flush()

    if old_key and old_key != key:
        try:
            await storage.delete(old_key)
        except Exception:  # pragma: no cover - best-effort cleanup of superseded logo
            logger.exception("Could not delete superseded logo %s", old_key)

    return LogoImage(jpeg_bytes=jpeg_bytes, width_px=width_px, height_px=height_px)


async def load_logo(storage: DocumentStorage, *, company: Company) -> LogoImage | None:
    """Load the company's logo from storage, or ``None`` if unset or unavailable."""
    if not company.logo_storage_key:
        return None
    try:
        raw = await storage.load(company.logo_storage_key)
    except ObjectNotFoundError:
        logger.exception("Missing stored logo blob for company %s", company.id)
        return None
    try:
        width_px, height_px = jpeg_dimensions(raw)
    except InvalidLogoError:
        logger.exception("Stored logo blob for company %s is unreadable", company.id)
        return None
    return LogoImage(jpeg_bytes=raw, width_px=width_px, height_px=height_px)


async def get_logo_bytes(storage: DocumentStorage, *, company: Company) -> tuple[bytes, str]:
    """Return ``(bytes, content_type)`` for ``company``'s logo or raise LogoNotFoundError."""
    if not company.logo_storage_key:
        raise LogoNotFoundError("selskapet har ingen firmalogo")
    try:
        raw = await storage.load(company.logo_storage_key)
    except ObjectNotFoundError as error:
        logger.exception("Missing stored logo blob for company %s", company.id)
        raise LogoNotFoundError("firmalogoen ble ikke funnet i lagringen") from error
    return raw, company.logo_content_type or LOGO_CONTENT_TYPE


async def delete_logo(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
) -> None:
    """Remove ``company``'s uploaded invoice logo from both DB and storage."""
    old_key = company.logo_storage_key
    if not old_key:
        raise LogoNotFoundError("selskapet har ingen firmalogo")
    company.logo_storage_key = None
    company.logo_content_type = None
    await db.flush()
    try:
        await storage.delete(old_key)
    except Exception:  # pragma: no cover - best-effort storage cleanup
        logger.exception("Could not delete removed logo %s", old_key)
