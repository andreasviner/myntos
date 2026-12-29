"""Lock-free pre-upload and locked DB-linking helpers for Mottatt inbox documents.

Split out of :mod:`myntos.domain.mottak.service` to keep both modules cohesive
and within the Rule 11 modularity limit. All helpers remain re-exported from
:mod:`myntos.domain.mottak.service`.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.mottak import voucher_state
from myntos.domain.mottak.errors import (
    MailDocumentAlreadyBookedError,
    MailDocumentDismissedError,
    MailDocumentInSpamError,
    MailDocumentInvalidError,
    MailDocumentNotFoundError,
)
from myntos.domain.mottak.ingest import MAX_DIRECT_UPLOAD_FILES
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)


async def verify_bookable_mail_doc(
    db: AsyncSession,
    *,
    company: Company,
    doc: IncomingMailDocument,
    is_extra: bool,
    clear_reversed: bool = True,
) -> None:
    """Validate that an inbox document is eligible for booking or attaching."""
    if doc.status is MailDocumentStatus.BOKFORT:
        if not await voucher_state.is_voucher_reversed(
            db, company_id=company.id, voucher_id=doc.voucher_id
        ):
            msg = (
                f"dokumentet «{doc.filename}» i Innboks er allerede bokført"
                if is_extra
                else "e-postfakturaen er allerede bokført"
            )
            raise MailDocumentAlreadyBookedError(msg)
        if clear_reversed:
            doc.voucher_id = None
            doc.booked_at = None
    if doc.status is MailDocumentStatus.SPAM:
        msg = (
            f"dokumentet «{doc.filename}» ligger i søppelpost. "
            "Flytt det til Innboks før du kobler det til et bilag"
            if is_extra
            else "e-posten ligger i søppelpost. Flytt den til Mottatt før du bokfører den"
        )
        raise MailDocumentInSpamError(msg)
    if doc.status is MailDocumentStatus.AVVIST:
        msg = (
            f"dokumentet «{doc.filename}» er avvist. Åpne det på nytt før du kobler det"
            if is_extra
            else "e-postfakturaen er avvist. Åpne den på nytt før du bokfører den"
        )
        raise MailDocumentDismissedError(msg)


async def preflight_extra_mail_documents(
    db: AsyncSession,
    *,
    company: Company,
    mail_ids: Sequence[int],
    exclude_id: int | None = None,
    allow_limit_plus_one: bool = False,
) -> list[tuple[int, str, str]]:
    """Read-only preflight returning ``[(id, storage_key, filename)]`` before lock-free R2 I/O."""
    unique_ids = list(
        dict.fromkeys(raw_id for raw_id in mail_ids if exclude_id is None or raw_id != exclude_id)
    )
    if not unique_ids:
        return []
    max_allowed = MAX_DIRECT_UPLOAD_FILES + (1 if allow_limit_plus_one else 0)
    if len(unique_ids) > max_allowed:
        raise MailDocumentInvalidError(
            f"du kan koble høyst {MAX_DIRECT_UPLOAD_FILES} dokumenter fra Innboks samtidig"
        )
    rows = list(
        await db.scalars(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.id.in_(sorted(unique_ids)),
            )
            .order_by(IncomingMailDocument.id)
        )
    )
    by_id = {row.id: row for row in rows}
    meta: list[tuple[int, str, str]] = []
    for idx, target_id in enumerate(unique_ids):
        doc = by_id.get(target_id)
        if doc is None:
            raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
        await verify_bookable_mail_doc(
            db,
            company=company,
            doc=doc,
            is_extra=(not allow_limit_plus_one or idx > 0),
            clear_reversed=False,
        )
        meta.append((doc.id, doc.storage_key, doc.filename))
    return meta


async def prepare_extra_mail_blobs(
    storage: DocumentStorage,
    *,
    meta: Sequence[tuple[int, str, str]],
) -> dict[int, bilag_service.PreparedAttachment]:
    """Load and pre-upload inbox attachment blobs outside DB locks, cleaning up on error."""
    prepared: dict[int, bilag_service.PreparedAttachment] = {}
    try:
        for doc_id, storage_key, filename in meta:
            raw_bytes = await storage.load(storage_key)
            prepared[doc_id] = await bilag_service.prepare_attachment(
                storage, content=raw_bytes, filename=filename
            )
    except BaseException:
        for item in prepared.values():
            try:
                await storage.delete(item.storage_key)
            except Exception:
                logger.warning(
                    "Could not clean up orphaned Mottatt attachment blob %s",
                    item.storage_key,
                    exc_info=True,
                )
        raise
    return prepared


async def lock_extra_mail_documents(
    db: AsyncSession,
    *,
    company: Company,
    mail_ids: Sequence[int],
    exclude_id: int | None = None,
) -> list[IncomingMailDocument]:
    """Lock extra inbox docs in ascending ID order and re-verify bookable status under lock."""
    unique_ids = list(
        dict.fromkeys(raw_id for raw_id in mail_ids if exclude_id is None or raw_id != exclude_id)
    )
    if not unique_ids:
        return []
    if len(unique_ids) > MAX_DIRECT_UPLOAD_FILES:
        raise MailDocumentInvalidError(
            f"du kan koble høyst {MAX_DIRECT_UPLOAD_FILES} dokumenter fra Innboks samtidig"
        )
    rows = list(
        await db.scalars(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.id.in_(sorted(unique_ids)),
            )
            .order_by(IncomingMailDocument.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    by_id = {row.id: row for row in rows}
    locked: list[IncomingMailDocument] = []
    for target_id in unique_ids:
        extra = by_id.get(target_id)
        if extra is None:
            raise MailDocumentNotFoundError("finner ikke e-postfakturaen")
        await verify_bookable_mail_doc(db, company=company, doc=extra, is_extra=True)
        locked.append(extra)
    return locked


async def link_prepared_mail_documents(
    db: AsyncSession,
    *,
    company: Company,
    voucher: Transaction,
    locked_docs: Sequence[IncomingMailDocument],
    prepared_by_id: dict[int, bilag_service.PreparedAttachment],
    uploaded_by_user_id: int | None,
    booked_at: datetime | None = None,
) -> list[IncomingMailDocument]:
    """Link pre-uploaded inbox blobs onto ``voucher`` and mark each ``bokfort`` (zero R2 I/O)."""
    stamp = booked_at or utc_now()
    attached: list[IncomingMailDocument] = []
    for extra in locked_docs:
        await bilag_service.link_prepared_attachment(
            db,
            company=company,
            transaction=voucher,
            prepared=prepared_by_id[extra.id],
            uploaded_by_user_id=uploaded_by_user_id,
        )
        extra.status = MailDocumentStatus.BOKFORT
        extra.voucher_id = voucher.id
        extra.booked_at = stamp
        attached.append(extra)
    return attached
