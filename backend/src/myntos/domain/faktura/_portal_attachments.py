"""Supplementary invoice attachments (timesheets, receipts, spreadsheets, EHF embedding).

Split out of :mod:`myntos.domain.faktura.portal` to keep each portal module
focused and under the modularity limit. All public symbols remain re-exported
from :mod:`myntos.domain.faktura.portal`.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import ehf as faktura_ehf
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.portal_errors import (
    InvalidInvoiceAttachmentError,
    InvoiceExtraAttachmentNotFoundError,
    LockedEhfAttachmentError,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.service._common import _MAX_PG_INT32, _require_valid_document_pk
from myntos.domain.ledger.models import Company
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

MAX_EXTRA_ATTACHMENT_BYTES: Final = 10 * 1024 * 1024  # 10 MB per file
MAX_EHF_ATTACHMENTS_TOTAL_BYTES: Final = faktura_ehf.MAX_EHF_ATTACHMENTS_TOTAL_BYTES  # 15 MB total
MAX_EXTRA_ATTACHMENTS_PER_INVOICE: Final = 10
_CONTROL_WS_RE: Final = re.compile(r"[\r\n\t]+")
_CONTROL_STRIP_RE: Final = re.compile(r"[\x00-\x1f\x7f]")
# All six Peppol BIS Billing 3.0 MIME codes (PEPPOL-EN16931-CL001) are supported
# for EHF embedding; WebP remains accepted for portal/email-only attachments.
ALLOWED_EXTRA_ATTACHMENT_TYPES: Final[frozenset[str]] = frozenset(
    faktura_ehf.EHF_ALLOWED_MIME_TYPES | {"image/webp"}
)


def is_ehf_compatible_type(content_type: str) -> bool:
    """Whether ``content_type`` is allowed inside Peppol BIS Billing 3.0 EHF XML."""
    return content_type in faktura_ehf.EHF_ALLOWED_MIME_TYPES


def sniff_invoice_attachment_type(content: bytes, filename: str = "") -> str | None:
    """Sniff invoice attachment MIME type from file bytes without trusting HTTP headers.

    Supports PDF, PNG, JPEG, WebP (header magic), XLSX/ODS (central-directory
    inspection of ZIP containers without inflating arbitrary payloads), and CSV
    (plain text with ``.csv`` extension, refusing binary, HTML/SVG/XML, or NUL
    bytes).
    """
    return faktura_ehf.sniff_ehf_attachment_type(content, filename, allow_webp=True)


async def list_extra_attachments(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
) -> list[InvoiceExtraAttachment]:
    """List supplementary attachments on one sales invoice belonging to ``company``."""
    document = await faktura_service.get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
    rows = await db.scalars(
        select(InvoiceExtraAttachment)
        .where(
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id == document.id,
        )
        .order_by(InvoiceExtraAttachment.id)
    )
    return list(rows)


async def list_extra_attachments_for_documents(
    db: AsyncSession,
    *,
    company: Company,
    document_pks: Sequence[int],
) -> dict[int, list[InvoiceExtraAttachment]]:
    """Batch-load supplementary attachments for a page of invoices in one query."""
    ids = [pk for pk in dict.fromkeys(document_pks) if 1 <= pk <= _MAX_PG_INT32]
    if not ids:
        return {}
    rows = await db.scalars(
        select(InvoiceExtraAttachment)
        .where(
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id.in_(ids),
        )
        .order_by(InvoiceExtraAttachment.sales_document_id, InvoiceExtraAttachment.id)
    )
    grouped: dict[int, list[InvoiceExtraAttachment]] = {}
    for row in rows:
        grouped.setdefault(row.sales_document_id, []).append(row)
    return grouped


@dataclass(frozen=True)
class PreuploadedExtraAttachment:
    """Validated invoice extra attachment already stored outside ``SalesDocument FOR UPDATE``."""

    filename: str
    content_type: str
    size_bytes: int
    storage_key: str
    sha256: str
    description: str | None = None


async def prepare_extra_attachment(
    storage: DocumentStorage,
    *,
    filename: str,
    content: bytes,
    description: str | None = None,
) -> PreuploadedExtraAttachment:
    """Validate and upload one invoice extra attachment blob outside DB row locks."""
    if not content:
        raise InvalidInvoiceAttachmentError("vedleggsfilen er tom")
    if len(content) > MAX_EXTRA_ATTACHMENT_BYTES:
        raise InvalidInvoiceAttachmentError("vedlegget kan være maks 10 MB")

    detected_type = sniff_invoice_attachment_type(content, filename)
    if detected_type not in ALLOWED_EXTRA_ATTACHMENT_TYPES:
        raise InvalidInvoiceAttachmentError(
            "ugyldig filformat for fakturavedlegg: bare PDF, PNG, JPEG, CSV, XLSX, ODS og WebP "
            "er støttet"
        )

    raw_name = (filename or "vedlegg.pdf").replace("\\", "/").rsplit("/", 1)[-1]
    clean_filename = _CONTROL_STRIP_RE.sub("", _CONTROL_WS_RE.sub(" ", raw_name)).strip()
    if not clean_filename or clean_filename in {".", ".."}:
        clean_filename = "vedlegg.pdf"
    clean_filename = clean_filename[:255]
    raw_desc = _CONTROL_STRIP_RE.sub("", _CONTROL_WS_RE.sub(" ", description or "")).strip()
    clean_description = raw_desc[:255] or None

    storage_key = await storage.save(
        content=content,
        filename=clean_filename,
        content_type=detected_type,
    )
    return PreuploadedExtraAttachment(
        filename=clean_filename,
        content_type=detected_type,
        size_bytes=len(content),
        storage_key=storage_key,
        sha256=hashlib.sha256(content).hexdigest(),
        description=clean_description,
    )


async def register_preuploaded_extra_attachment(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    preuploaded: PreuploadedExtraAttachment,
    uploaded_by_user_id: int | None = None,
) -> InvoiceExtraAttachment:
    """Check invoice attachment caps under lock and persist a pre-uploaded attachment row."""
    existing = await list_extra_attachments(db, company=company, document_pk=document.id)
    if len(existing) >= MAX_EXTRA_ATTACHMENTS_PER_INVOICE:
        raise InvalidInvoiceAttachmentError(
            f"en faktura kan ha maks {MAX_EXTRA_ATTACHMENTS_PER_INVOICE} ekstra vedlegg"
        )

    if not document.is_issued and is_ehf_compatible_type(preuploaded.content_type):
        existing_ehf_bytes = sum(
            item.size_bytes for item in existing if is_ehf_compatible_type(item.content_type)
        )
        if existing_ehf_bytes + preuploaded.size_bytes > MAX_EHF_ATTACHMENTS_TOTAL_BYTES:
            max_mb = MAX_EHF_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)
            raise InvalidInvoiceAttachmentError(
                f"samlet størrelse på vedlegg til EHF-faktura kan være maks {max_mb} MB"
            )

    attachment = InvoiceExtraAttachment(
        company_id=company.id,
        sales_document_id=document.id,
        filename=preuploaded.filename,
        content_type=preuploaded.content_type,
        size_bytes=preuploaded.size_bytes,
        storage_key=preuploaded.storage_key,
        sha256=preuploaded.sha256,
        description=preuploaded.description,
        included_in_ehf=False,
        uploaded_by_user_id=uploaded_by_user_id,
        created_at=utc_now(),
    )
    db.add(attachment)
    await db.flush()
    return attachment


async def upload_extra_attachment(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    filename: str,
    content: bytes,
    description: str | None = None,
    uploaded_by_user_id: int | None = None,
) -> InvoiceExtraAttachment:
    """Attach a supplementary file (timesheet, receipt, spreadsheet) to a sales invoice.

    Validates bytes and uploads the blob to storage OUTSIDE ``SalesDocument FOR
    UPDATE``, then locks the parent invoice, re-verifies the 10-file / 15 MB EHF
    caps, and rolls back before deleting the orphan blob on failure.
    """
    if not content:
        raise InvalidInvoiceAttachmentError("vedleggsfilen er tom")
    if len(content) > MAX_EXTRA_ATTACHMENT_BYTES:
        raise InvalidInvoiceAttachmentError("vedlegget kan være maks 10 MB")

    detected_type = sniff_invoice_attachment_type(content, filename)
    if detected_type not in ALLOWED_EXTRA_ATTACHMENT_TYPES:
        raise InvalidInvoiceAttachmentError(
            "ugyldig filformat for fakturavedlegg: bare PDF, PNG, JPEG, CSV, XLSX, ODS og WebP "
            "er støttet"
        )

    # Read-only preflight so clearly invalid/over-cap uploads fail before touching R2.
    pre_doc = await faktura_service.get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
    pre_existing = await list_extra_attachments(db, company=company, document_pk=pre_doc.id)
    if len(pre_existing) >= MAX_EXTRA_ATTACHMENTS_PER_INVOICE:
        raise InvalidInvoiceAttachmentError(
            f"en faktura kan ha maks {MAX_EXTRA_ATTACHMENTS_PER_INVOICE} ekstra vedlegg"
        )
    if not pre_doc.is_issued and is_ehf_compatible_type(detected_type):
        pre_ehf_bytes = sum(
            item.size_bytes for item in pre_existing if is_ehf_compatible_type(item.content_type)
        )
        if pre_ehf_bytes + len(content) > MAX_EHF_ATTACHMENTS_TOTAL_BYTES:
            max_mb = MAX_EHF_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)
            raise InvalidInvoiceAttachmentError(
                f"samlet størrelse på vedlegg til EHF-faktura kan være maks {max_mb} MB"
            )

    await release_db_before_io(db)
    preuploaded = await prepare_extra_attachment(
        storage, filename=filename, content=content, description=description
    )
    try:
        await db.scalar(
            select(SalesDocument)
            .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        document = await faktura_service.get_document(
            db, company=company, document_pk=document_pk, populate_existing=True
        )
        return await register_preuploaded_extra_attachment(
            db,
            company=company,
            document=document,
            preuploaded=preuploaded,
            uploaded_by_user_id=uploaded_by_user_id,
        )
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, [preuploaded.storage_key])
        raise


async def get_extra_attachment_bytes(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    attachment_id: int,
) -> tuple[bytes, InvoiceExtraAttachment]:
    """Read one supplementary attachment strictly scoped to company and invoice."""
    document = await faktura_service.get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
    if attachment_id < 1 or attachment_id > _MAX_PG_INT32:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke fakturavedlegget")
    attachment = await db.scalar(
        select(InvoiceExtraAttachment).where(
            InvoiceExtraAttachment.id == attachment_id,
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id == document.id,
        )
    )
    if attachment is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke fakturavedlegget")
    await release_db_before_io(db)
    try:
        data = await storage.load(attachment.storage_key)
    except ObjectNotFoundError as exc:
        logger.exception("Missing invoice attachment blob %s", attachment.id)
        raise InvoiceExtraAttachmentNotFoundError("vedlegget ble ikke funnet i lagringen") from exc
    return data, attachment


async def delete_extra_attachment(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    attachment_id: int,
) -> None:
    """Delete one supplementary invoice attachment from DB and best-effort storage.

    Locks the parent ``SalesDocument`` then ``InvoiceExtraAttachment`` ``FOR UPDATE``
    (matching ``issue()``) so an attachment frozen into an EHF invoice concurrently
    cannot be deleted mid-issuance.
    """
    _require_valid_document_pk(document_pk)
    await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    document = await faktura_service.get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
    if attachment_id < 1 or attachment_id > _MAX_PG_INT32:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke fakturavedlegget")
    attachment = await db.scalar(
        select(InvoiceExtraAttachment)
        .where(
            InvoiceExtraAttachment.id == attachment_id,
            InvoiceExtraAttachment.company_id == company.id,
            InvoiceExtraAttachment.sales_document_id == document.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if attachment is None:
        raise InvoiceExtraAttachmentNotFoundError("finner ikke fakturavedlegget")
    if attachment.included_in_ehf:
        raise LockedEhfAttachmentError(
            "vedlegget er innebygd i den utstedte EHF-fakturaen og kan ikke slettes"
        )
    key = attachment.storage_key
    await db.delete(attachment)
    await db.flush()
    if key:
        from myntos.domain.identity import pitr_ledger

        bound_storage = storage
        key_to_delete = key

        async def _delete_attachment_blob() -> None:
            try:
                await bound_storage.delete(key_to_delete)
            except Exception:  # pragma: no cover - best-effort storage cleanup
                logger.exception("Could not delete extra invoice attachment blob %s", key_to_delete)

        pitr_ledger.schedule_post_commit(db, _delete_attachment_blob)
