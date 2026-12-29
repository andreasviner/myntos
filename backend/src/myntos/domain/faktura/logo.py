"""Company logo upload, normalisation, loading, and cleanup for invoice PDFs and UI.

Logos are optional company branding assets stored in :class:`DocumentStorage` as
normalised baseline RGB JPEGs so :mod:`myntos.domain.faktura.pdf` (and quote,
packing slip, and payment reminder PDFs) can embed them directly as pure-Python
``/DCTDecode`` Image XObjects without loading native image libraries in the PDF
renderer, while the web frontend reuses the same asset in the company selector.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import release_db_before_io
from myntos.domain._concurrency import make_loop_semaphore
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura.errors import InvalidLogoError, LogoNotFoundError
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

# Generous enough for crisp exported PNG/WebP logos from design tools while
# still bounded before decoding in the isolated child process.
MAX_LOGO_BYTES: Final = 2 * 1024 * 1024  # 2 MB
LOGO_CONTENT_TYPE: Final = "image/jpeg"
_CHILD_TIMEOUT_SECONDS: Final = 20.0
_BATCH_LOAD_CONCURRENCY: Final = 6

_PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC: Final = b"\xff\xd8\xff"
_RIFF_MAGIC: Final = b"RIFF"
_WEBP_BRAND: Final = b"WEBP"

# JPEG Start-Of-Frame markers that carry (height, width) at payload offset +1..+5.
_SOF_MARKERS: Final = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)


class LogoLayout(StrEnum):
    """How a company's uploaded logo is arranged with its name on outgoing PDFs.

    Every option keeps the seller's full legal name on the document as required
    by bokføringsforskriften § 5-1-1 nr. 2:

    - ``side_by_side``: logo, thin vertical rule, and smaller bold name beside it.
    - ``stacked``: classic layout with logo on top and full-size name underneath.
    - ``compact_name``: only the larger logo stands at the top of the page,
      with the legal seller name placed quietly in the page footer (best for
      wordmarks that already include the company name).
    - ``none``: no logo on PDFs (clean text-only letterhead with the seller's
      name only); the uploaded logo still appears in the web company selector.
    """

    SIDE_BY_SIDE = "side_by_side"
    STACKED = "stacked"
    COMPACT_NAME = "compact_name"
    NONE = "none"


class EmailLogoLayout(StrEnum):
    """How a company's uploaded logo is arranged in outgoing document email headers.

    Includes the four PDF header placements plus ``top_right``, which keeps the
    exact text-only header of ``none`` while placing the logo in the top-right
    corner of the email header (where PDFs reserve space for the document title).
    """

    SIDE_BY_SIDE = "side_by_side"
    STACKED = "stacked"
    COMPACT_NAME = "compact_name"
    TOP_RIGHT = "top_right"
    NONE = "none"


@dataclass(frozen=True)
class LogoImage:
    """Normalised baseline RGB JPEG bytes with pixel dimensions and layout for PDF embedding."""

    jpeg_bytes: bytes
    width_px: int
    height_px: int
    layout: LogoLayout = LogoLayout.SIDE_BY_SIDE


@dataclass(frozen=True)
class EmailLogoImage:
    """Normalised baseline RGB JPEG bytes with pixel dimensions and layout for email embedding."""

    jpeg_bytes: bytes
    width_px: int
    height_px: int
    layout: EmailLogoLayout = EmailLogoLayout.SIDE_BY_SIDE


@dataclass(frozen=True)
class CompanyLogoData:
    """One company's logo packaged for multi-company UI display (company selector)."""

    company_id: int
    logo_version: str
    content_type: str
    data_url: str


def logo_version(company: Company) -> str | None:
    """Return an opaque cache-busting tag for ``company``'s current logo, or ``None``.

    Derived deterministically from ``logo_storage_key`` (without exposing the raw
    storage key), so replacing a logo immediately invalidates browser caches with
    no extra database column.
    """
    if not company.logo_storage_key:
        return None
    return hashlib.sha256(company.logo_storage_key.encode("utf-8")).hexdigest()[:12]


def logo_layout_of(company: Company) -> LogoLayout:
    """Return ``company``'s configured PDF logo layout, defaulting to ``side_by_side``."""
    raw = getattr(company, "logo_layout", None)
    if isinstance(raw, LogoLayout):
        return raw
    if isinstance(raw, str):
        if raw == "switcher_only":
            return LogoLayout.NONE
        try:
            return LogoLayout(raw)
        except ValueError:
            return LogoLayout.SIDE_BY_SIDE
    return LogoLayout.SIDE_BY_SIDE


def email_logo_layout_of(company: Company) -> EmailLogoLayout:
    """Return ``company``'s configured email logo layout, falling back to PDF ``logo_layout``."""
    raw = getattr(company, "email_logo_layout", None)
    if isinstance(raw, EmailLogoLayout):
        return raw
    if isinstance(raw, LogoLayout):
        return EmailLogoLayout(raw.value)
    if isinstance(raw, str) and raw.strip():
        if raw == "switcher_only":
            return EmailLogoLayout.NONE
        try:
            return EmailLogoLayout(raw.strip().lower())
        except ValueError:
            return EmailLogoLayout(logo_layout_of(company).value)
    return EmailLogoLayout(logo_layout_of(company).value)


async def update_logo_layout(
    db: AsyncSession,
    *,
    company: Company,
    layout: LogoLayout,
) -> LogoLayout:
    """Persist ``company``'s preferred PDF header arrangement for its logo."""
    company.logo_layout = layout.value
    await db.flush()
    return layout


async def update_email_logo_layout(
    db: AsyncSession,
    *,
    company: Company,
    layout: EmailLogoLayout,
) -> EmailLogoLayout:
    """Persist ``company``'s preferred outbound email header arrangement for its logo."""
    company.email_logo_layout = layout.value
    await db.flush()
    return layout


def sniff_logo_content_type(content: bytes) -> str:
    """Validate magic bytes and return the MIME type, or raise :class:`InvalidLogoError`."""
    if not content:
        raise InvalidLogoError("logofilen er tom")
    if len(content) > MAX_LOGO_BYTES:
        raise InvalidLogoError("firmalogoen kan være maks 2 MB")
    if content.startswith(_PNG_MAGIC):
        return "image/png"
    if content.startswith(_JPEG_MAGIC):
        return "image/jpeg"
    if len(content) >= 12 and content[:4] == _RIFF_MAGIC and content[8:12] == _WEBP_BRAND:
        return "image/webp"
    raise InvalidLogoError("firmalogoen må være en gyldig PNG-, JPEG- eller WebP-fil")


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
        # Stop at Start-Of-Scan (SOS): valid SOF markers always precede scan data.
        if marker == 0xDA:
            break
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
_CHILD_SEMAPHORES, _child_semaphore = make_loop_semaphore(_CHILD_CONCURRENCY)


async def _normalize_in_child(content: bytes) -> bytes:
    """Decode and normalise uploaded logo bytes in a bounded child interpreter (SEC-28)."""
    from myntos.core.media_subprocess import (
        SubprocessOutputLimitError,
        communicate_bounded,
        safe_media_subprocess_env,
    )

    async with _child_semaphore():
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "myntos.domain.faktura._logo_worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=safe_media_subprocess_env(),
        )
        try:
            stdout, stderr = await communicate_bounded(
                process,
                content,
                timeout_seconds=_CHILD_TIMEOUT_SECONDS,
                max_stdout_bytes=MAX_LOGO_BYTES,
            )
        except TimeoutError as error:
            logger.error("Invoice logo normalisation timed out", exc_info=error)
            raise InvalidLogoError("kunne ikke behandle logobildet i tide") from error
        except SubprocessOutputLimitError as error:
            logger.warning("Invoice logo normalisation exceeded output ceiling", exc_info=error)
            raise InvalidLogoError("kunne ikke lese bildefilen som PNG, JPEG eller WebP") from error
    if process.returncode != 0 or not stdout:
        logger.warning(
            "Invoice logo normalisation failed (exit %s, %s)",
            process.returncode,
            stderr.decode(errors="replace").strip()[:80],
        )
        raise InvalidLogoError("kunne ikke lese bildefilen som PNG, JPEG eller WebP")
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
    company_id = company.id
    await release_db_before_io(db)
    jpeg_bytes = await _normalize_in_child(content)
    width_px, height_px = jpeg_dimensions(jpeg_bytes)

    key = await storage.save(
        content=jpeg_bytes,
        filename="logo.jpg",
        content_type=LOGO_CONTENT_TYPE,
    )
    try:
        # FOR NO KEY UPDATE (key_share=True) serialises concurrent company logo
        # mutations without conflicting with PostgreSQL FOR KEY SHARE locks from
        # concurrent INSERTs into child tables referencing company.id.
        fresh_company = await db.scalar(
            select(Company)
            .where(Company.id == company_id, Company.closed_at.is_(None))
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if fresh_company is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        old_key = fresh_company.logo_storage_key
        fresh_company.logo_storage_key = key
        fresh_company.logo_content_type = LOGO_CONTENT_TYPE
        await db.flush()
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, [key])
        raise

    if old_key and old_key != key:
        from myntos.domain.identity import pitr_ledger

        bound_storage = storage
        key_to_delete = old_key

        async def _delete_superseded_logo() -> None:
            try:
                await bound_storage.delete(key_to_delete)
            except Exception:  # pragma: no cover - best-effort cleanup of superseded logo
                logger.exception("Could not delete superseded logo %s", key_to_delete)

        pitr_ledger.schedule_post_commit(db, _delete_superseded_logo)

    return LogoImage(
        jpeg_bytes=jpeg_bytes,
        width_px=width_px,
        height_px=height_px,
        layout=logo_layout_of(fresh_company),
    )


async def _load_logo_bytes_and_size(
    storage: DocumentStorage,
    *,
    company: Company,
) -> tuple[bytes, int, int] | None:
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
    return raw, width_px, height_px


async def load_logo(
    storage: DocumentStorage,
    *,
    company: Company,
    layout_override: LogoLayout | None = None,
) -> LogoImage | None:
    """Load the company's logo for PDF rendering, or ``None`` if unset, hidden, or unavailable."""
    layout = layout_override if layout_override is not None else logo_layout_of(company)
    if layout is LogoLayout.NONE:
        return None
    loaded = await _load_logo_bytes_and_size(storage, company=company)
    if loaded is None:
        return None
    raw, width_px, height_px = loaded
    return LogoImage(jpeg_bytes=raw, width_px=width_px, height_px=height_px, layout=layout)


async def load_email_logo(
    storage: DocumentStorage,
    *,
    company: Company,
    layout_override: EmailLogoLayout | None = None,
) -> EmailLogoImage | None:
    """Load the company's logo for outbound email rendering, or ``None`` if unset or hidden."""
    layout = layout_override if layout_override is not None else email_logo_layout_of(company)
    if layout is EmailLogoLayout.NONE:
        return None
    loaded = await _load_logo_bytes_and_size(storage, company=company)
    if loaded is None:
        return None
    raw, width_px, height_px = loaded
    return EmailLogoImage(jpeg_bytes=raw, width_px=width_px, height_px=height_px, layout=layout)


async def get_logo_bytes(storage: DocumentStorage, *, company: Company) -> tuple[bytes, str]:
    """Return ``(bytes, content_type)`` for ``company``'s logo or raise LogoNotFoundError."""
    if not company.logo_storage_key:
        raise LogoNotFoundError("selskapet har ingen firmalogo")
    try:
        raw = await storage.load(company.logo_storage_key)
    except ObjectNotFoundError as error:
        logger.exception("Missing stored logo blob for company %s", company.id)
        raise LogoNotFoundError("firmalogoen ble ikke funnet i lagringen") from error
    content_type = company.logo_content_type or LOGO_CONTENT_TYPE
    if content_type not in {"image/jpeg", "image/png"}:
        content_type = LOGO_CONTENT_TYPE
    return raw, content_type


async def load_company_logos_batch(
    storage: DocumentStorage, *, companies: Sequence[Company]
) -> list[CompanyLogoData]:
    """Load logos for multiple companies in bounded parallel for the company selector.

    Missing or unreadable storage blobs are logged and skipped rather than failing
    the whole company selector for an account with multiple companies.
    """
    candidates = [company for company in companies if company.logo_storage_key]
    if not candidates:
        return []

    semaphore = asyncio.Semaphore(_BATCH_LOAD_CONCURRENCY)

    async def _fetch_one(company: Company) -> CompanyLogoData | None:
        key = company.logo_storage_key
        version = logo_version(company)
        if not key or not version:
            return None
        async with semaphore:
            try:
                raw = await storage.load(key)
            except ObjectNotFoundError:
                logger.warning("Missing stored logo blob for company %s", company.id)
                return None
            except Exception:
                logger.exception("Could not load stored logo blob for company %s", company.id)
                return None
        content_type = company.logo_content_type or LOGO_CONTENT_TYPE
        if content_type not in {"image/jpeg", "image/png"}:
            content_type = LOGO_CONTENT_TYPE
        encoded = base64.b64encode(raw).decode("ascii")
        return CompanyLogoData(
            company_id=company.id,
            logo_version=version,
            content_type=content_type,
            data_url=f"data:{content_type};base64,{encoded}",
        )

    results = await asyncio.gather(*(_fetch_one(company) for company in candidates))
    return [item for item in results if item is not None]


async def delete_logo(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
) -> None:
    """Remove ``company``'s uploaded invoice logo from both DB and storage."""
    fresh_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if fresh_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    old_key = fresh_company.logo_storage_key
    if not old_key:
        raise LogoNotFoundError("selskapet har ingen firmalogo")
    fresh_company.logo_storage_key = None
    fresh_company.logo_content_type = None
    await db.flush()
    from myntos.domain.identity import pitr_ledger

    bound_storage = storage
    key_to_delete = old_key

    async def _delete_removed_logo() -> None:
        try:
            await bound_storage.delete(key_to_delete)
        except Exception:  # pragma: no cover - best-effort storage cleanup
            logger.exception("Could not delete removed logo %s", key_to_delete)

    pitr_ledger.schedule_post_commit(db, _delete_removed_logo)
