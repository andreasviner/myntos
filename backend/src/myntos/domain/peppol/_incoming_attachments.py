"""Pre-upload and DB-linking helpers for incoming Peppol EHF voucher attachments.

Splits object-storage uploads (:func:`prepare_incoming_ehf_attachments`) from
database row inserts (:func:`link_prepared_ehf_attachments`) so ``FOR UPDATE``
locks on ``PeppolIncomingDocument``, ``Party``, and ``Journal`` never span
external R2 round trips.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import AttachmentError
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.peppol import incoming_pdf, ubl_reader
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.storage.base import DocumentStorage, StorageError

logger = logging.getLogger(__name__)

_ARCHIVABLE_SUPPORTING_MIMES: frozenset[str] = frozenset(
    {"application/pdf", "image/png", "image/jpeg"}
)
_MAX_ARCHIVED_SUPPORTING_ATTACHMENTS = 10


async def prepare_incoming_ehf_attachments(
    storage: DocumentStorage,
    *,
    document: PeppolIncomingDocument,
) -> list[bilag_service.PreparedAttachment]:
    """Render and upload the primary EHF PDF plus up to 10 supporting files outside DB locks.

    Supporting PDF/PNG/JPEG attachments are deduplicated by SHA-256 against the
    primary PDF and uploaded best-effort so an oversized or unreadable
    supporting file never aborts voucher booking. Cleans up any blobs saved in
    this call if a fatal error interrupts before returning.
    """
    prepared: list[bilag_service.PreparedAttachment] = []
    try:
        pdf_bytes, pdf_name = incoming_pdf.pdf_for(document)
        primary = await bilag_service.prepare_attachment(
            storage,
            content=pdf_bytes,
            filename=pdf_name,
        )
        prepared.append(primary)
        seen_hashes = {primary.sha256}
        supporting_count = 0
        for att in ubl_reader.extract_embedded_attachments(document.ehf_xml):
            if supporting_count >= _MAX_ARCHIVED_SUPPORTING_ATTACHMENTS:
                break
            if att.is_invoice_pdf or att.mime_type not in _ARCHIVABLE_SUPPORTING_MIMES:
                continue
            digest = hashlib.sha256(att.content).hexdigest()
            if digest in seen_hashes:
                continue
            try:
                sup = await bilag_service.prepare_attachment(
                    storage,
                    content=att.content,
                    filename=att.filename,
                )
            except (AttachmentError, StorageError, OSError):
                logger.warning(
                    "Skipped supporting EHF attachment %s on incoming document %s during booking",
                    att.index,
                    document.id,
                )
                continue
            prepared.append(sup)
            seen_hashes.add(digest)
            supporting_count += 1
    except BaseException:
        if prepared:

            async def _cleanup_prepared() -> None:
                for item in prepared:
                    try:
                        await storage.delete(item.storage_key)
                    except Exception:
                        logger.warning(
                            "Could not clean up orphaned EHF attachment blob %s",
                            item.storage_key,
                            exc_info=True,
                        )

            await run_uninterruptible(_cleanup_prepared())
        raise
    return prepared


async def link_prepared_ehf_attachments(
    db: AsyncSession,
    *,
    company: Company,
    voucher: Transaction,
    prepared: Sequence[bilag_service.PreparedAttachment],
    uploaded_by_user_id: int | None,
) -> int:
    """Link pre-uploaded EHF attachments onto ``voucher`` with zero storage I/O."""
    if not prepared:
        return 0
    await bilag_service.link_prepared_attachment(
        db,
        company=company,
        transaction=voucher,
        prepared=prepared[0],
        uploaded_by_user_id=uploaded_by_user_id,
    )
    supporting_count = 0
    for item in prepared[1:]:
        await bilag_service.link_prepared_attachment(
            db,
            company=company,
            transaction=voucher,
            prepared=item,
            uploaded_by_user_id=uploaded_by_user_id,
        )
        supporting_count += 1
    return supporting_count
