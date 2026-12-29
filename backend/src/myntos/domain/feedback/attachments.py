"""Optional feedback screenshot validation, EXIF-stripping, storage, and deletion.

Screenshots are strictly optional, anonymous (zero identity columns or foreign
keys), stored encrypted in the deployment's EEA document store, never transmitted
over outbound mail, and automatically deleted whenever the feedback item is
withdrawn by its sender, deleted in triage, or purged after closing retention.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.media_subprocess import (
    SubprocessOutputLimitError,
    communicate_bounded,
    safe_media_subprocess_env,
)
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain._concurrency import make_loop_semaphore
from myntos.domain.feedback.errors import FeedbackNotFoundError, InvalidFeedbackError
from myntos.domain.feedback.models import Feedback, FeedbackStatus
from myntos.storage.base import DocumentStorage, ObjectNotFoundError, StorageError

logger = logging.getLogger(__name__)

MAX_SCREENSHOT_BYTES: Final = 5 * 1024 * 1024  # 5 MiB raw upload cap
_CHILD_TIMEOUT_SECONDS: Final = 20.0
_CHILD_CONCURRENCY: Final = 2
_CHILD_SEMAPHORES, _child_semaphore = make_loop_semaphore(_CHILD_CONCURRENCY)


_PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC: Final = b"\xff\xd8\xff"
_RIFF_MAGIC: Final = b"RIFF"
_WEBP_BRAND: Final = b"WEBP"
_VALID_OUTPUT_TYPES: Final = frozenset({"image/png", "image/jpeg"})


def _has_supported_image_magic(raw: bytes) -> bool:
    if raw.startswith((_PNG_MAGIC, _JPEG_MAGIC)):
        return True
    return len(raw) >= 12 and raw[:4] == _RIFF_MAGIC and raw[8:12] == _WEBP_BRAND


async def normalize_screenshot(raw: bytes) -> tuple[bytes, str]:
    """Validate and re-encode a screenshot in an isolated subprocess, stripping all metadata."""
    if not raw:
        raise InvalidFeedbackError("Skjermbildet er tomt. Velg eller lim inn et bilde først.")
    if len(raw) > MAX_SCREENSHOT_BYTES:
        raise InvalidFeedbackError("Skjermbildet kan være høyst 5 MB.")
    if not _has_supported_image_magic(raw):
        raise InvalidFeedbackError("Skjermbildet må være i PNG-, JPEG- eller WebP-format.")

    async with _child_semaphore():
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "myntos.domain.feedback._screenshot_worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=safe_media_subprocess_env(),
        )
        try:
            stdout, stderr = await communicate_bounded(
                proc,
                raw,
                timeout_seconds=_CHILD_TIMEOUT_SECONDS,
                max_stdout_bytes=MAX_SCREENSHOT_BYTES + 1024 * 1024,
                max_stderr_bytes=32 * 1024,
            )
        except TimeoutError as error:
            logger.warning("Feedback screenshot worker timed out")
            raise InvalidFeedbackError(
                "Skjermbildet kunne ikke behandles i tide. Prøv et mindre bilde."
            ) from error
        except SubprocessOutputLimitError as error:
            logger.warning("Feedback screenshot worker exceeded output ceiling")
            raise InvalidFeedbackError(
                "Skjermbildet kunne ikke behandles. Prøv et annet bilde."
            ) from error

    if proc.returncode != 0:
        err_lines = [
            line.strip()
            for line in stderr.decode("ascii", errors="ignore").splitlines()
            if line.strip()
        ]
        err_kind = (err_lines[-1] if err_lines else "unknown")[:64]
        if (proc.returncode is not None and proc.returncode < 0) or err_kind in {
            "ValueError",
            "UnidentifiedImageError",
            "DecompressionBombError",
            "OSError",
            "SyntaxError",
            "MemoryError",
        }:
            raise InvalidFeedbackError(
                "Kunne ikke lese bildet. Bruk en gyldig PNG-, JPEG- eller WebP-fil."
            )
        logger.error("Feedback screenshot worker failed unexpectedly (%s)", err_kind)
        raise InvalidFeedbackError("Skjermbildet kunne ikke behandles. Prøv et annet bilde.")

    header, sep, image_bytes = stdout.partition(b"\n")
    content_type = header.decode("ascii", errors="ignore").strip()
    if not sep or content_type not in _VALID_OUTPUT_TYPES or not image_bytes:
        logger.error("Feedback screenshot worker produced malformed output")
        raise InvalidFeedbackError("Skjermbildet kunne ikke behandles. Prøv et annet bilde.")
    return image_bytes, content_type


async def attach_screenshot(
    db: AsyncSession,
    storage: DocumentStorage,
    item: Feedback,
    raw: bytes,
) -> Feedback:
    """Validate, EXIF-strip, encrypt-store, and attach one screenshot to ``item``."""
    if item.status is not FeedbackStatus.NEW:
        raise InvalidFeedbackError(
            "Skjermbilde kan bare legges til mens tilbakemeldingen fortsatt er ny."
        )
    # Capture primary key before releasing the transaction so expire_on_commit
    # sessions cannot trigger a lazy load after I/O.
    item_id = item.id
    # Return any checked-out DB connection to the pool before image normalization
    # (semaphore-serialized child process) and object storage I/O.
    await release_db_before_io(db)
    clean_bytes, content_type = await normalize_screenshot(raw)
    ext = "png" if content_type == "image/png" else "jpg"
    new_key = await storage.save(
        content=clean_bytes,
        filename=f"tilbakemelding-skjermbilde.{ext}",
        content_type=content_type,
    )
    committed = False
    try:
        # Lock the feedback row before swapping the key so concurrent screenshot
        # uploads can never race and orphan a blob past withdrawal/purge.
        locked = await db.scalar(
            select(Feedback)
            .where(Feedback.id == item_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None:
            raise FeedbackNotFoundError(
                "Finner ingen tilbakemelding med den referansen. Den kan være trukket tilbake, "
                "eller slettet etter at den var ferdig behandlet."
            )
        if locked.status is not FeedbackStatus.NEW:
            raise InvalidFeedbackError(
                "Skjermbilde kan bare legges til mens tilbakemeldingen fortsatt er ny."
            )
        previous_key = locked.screenshot_storage_key
        locked.screenshot_storage_key = new_key
        locked.screenshot_content_type = content_type
        locked.screenshot_byte_size = len(clean_bytes)

        async def _commit_and_mark() -> None:
            nonlocal committed
            await db.commit()
            committed = True

        await run_uninterruptible(_commit_and_mark())
    except BaseException:
        if not committed:

            async def _abort_upload() -> None:
                if not db.in_nested_transaction():
                    try:
                        await db.rollback()
                    except Exception:
                        logger.warning(
                            "Could not roll back DB session before deleting feedback screenshot",
                            exc_info=True,
                        )
                await delete_screenshot_object(storage, new_key)

            await run_uninterruptible(_abort_upload())
        raise
    if previous_key and previous_key != new_key:
        await run_uninterruptible(delete_screenshot_object(storage, previous_key))
    return locked


async def load_screenshot(
    storage: DocumentStorage,
    item: Feedback,
) -> tuple[bytes, str]:
    """Load the sanitised screenshot bytes and content type for ``item``, or raise 404."""
    if (
        not item.screenshot_storage_key
        or not item.screenshot_content_type
        or item.screenshot_content_type not in _VALID_OUTPUT_TYPES
    ):
        raise FeedbackNotFoundError("Tilbakemeldingen har ikke noe vedlagt skjermbilde.")
    try:
        data = await storage.load(item.screenshot_storage_key)
    except ObjectNotFoundError as error:
        logger.error("Feedback screenshot object missing from storage")
        raise FeedbackNotFoundError("Finner ikke vedlagt skjermbilde.") from error
    return data, item.screenshot_content_type


async def delete_screenshot_object(storage: DocumentStorage, key: str) -> None:
    """Best-effort delete of a feedback screenshot object without leaking keys."""
    try:
        await storage.delete(key)
    except (StorageError, OSError):
        logger.warning("Could not delete feedback screenshot object during cleanup")
