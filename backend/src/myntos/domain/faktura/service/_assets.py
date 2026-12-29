"""Lock-free asset preloading and PDF archiving helpers for invoice issuing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import has_active_tx_locks, has_uncommitted_writes, release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import ehf, pdf
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.ledger.models import Company, Transaction
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

from ._common import _MAX_PG_INT32, logger

LOGO_UNSET: object = object()


async def preload_logo_lock_free(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    preloaded_logo: logo_service.LogoImage | object | None = LOGO_UNSET,
) -> logo_service.LogoImage | None:
    """Return a preloaded logo, loading from storage outside DB locks when possible."""
    if preloaded_logo is not LOGO_UNSET:
        return preloaded_logo if isinstance(preloaded_logo, logo_service.LogoImage) else None
    if not company.logo_storage_key:
        return None
    if (
        not db.in_nested_transaction()
        and not has_uncommitted_writes(db)
        and not has_active_tx_locks(db)
    ):
        await release_db_before_io(db)
    return await logo_service.load_logo(storage, company=company)


async def preload_draft_ehf_attachments_lock_free(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    preloaded_attachment_bytes: Mapping[str, bytes] | None = None,
) -> dict[str, bytes]:
    """Load EHF-embeddable draft attachment blobs from storage outside DB locks."""
    loaded: dict[str, bytes] = (
        dict(preloaded_attachment_bytes) if preloaded_attachment_bytes is not None else {}
    )
    if document_pk < 1 or document_pk > _MAX_PG_INT32:
        return loaded
    if db.in_nested_transaction() or has_uncommitted_writes(db) or has_active_tx_locks(db):
        return loaded
    rows = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == document_pk,
            )
            .order_by(InvoiceExtraAttachment.id)
        )
    )
    missing = [
        att
        for att in rows
        if att.content_type in ehf.EHF_ALLOWED_MIME_TYPES and att.storage_key not in loaded
    ]
    if not missing:
        return loaded
    await release_db_before_io(db)
    for att in missing:
        try:
            loaded[att.storage_key] = await storage.load(att.storage_key)
        except ObjectNotFoundError as exc:
            logger.exception("Missing draft invoice attachment blob %s at issue", att.id)
            raise InvalidInvoiceAttachmentError(
                f"vedlegget «{att.filename}» ble ikke funnet i lagringen; fjern det eller last "
                f"det opp på nytt før utstedelse"
            ) from exc
    return loaded


async def archive_document_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document: SalesDocument,
    transaction: Transaction,
    user_id: int | None,
    attachment_names: Sequence[str] = (),
    preloaded_logo: logo_service.LogoImage | object | None = LOGO_UNSET,
    uploaded_keys: list[str] | None = None,
) -> str:
    """File the rendered PDF in the append-only bilag archive and return its storage key."""
    logo: logo_service.LogoImage | None = (
        await logo_service.load_logo(storage, company=company)
        if preloaded_logo is LOGO_UNSET
        else (preloaded_logo if isinstance(preloaded_logo, logo_service.LogoImage) else None)
    )
    local_uploaded_keys: list[str] = []
    try:
        prepared = await bilag_service.prepare_attachment(
            storage,
            content=pdf.render(
                document,
                logo=logo,
                attachment_names=attachment_names,
                is_test=bool(getattr(company, "is_test", False)),
            ),
            filename=pdf.filename_for(document),
        )
        local_uploaded_keys.append(prepared.storage_key)
        if uploaded_keys is not None:
            uploaded_keys.append(prepared.storage_key)
        await bilag_service.link_prepared_attachment(
            db,
            company=company,
            transaction=transaction,
            prepared=prepared,
            uploaded_by_user_id=user_id,
        )
        await db.flush()
    except BaseException:
        if uploaded_keys is None and local_uploaded_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, local_uploaded_keys)
        raise
    return prepared.storage_key
