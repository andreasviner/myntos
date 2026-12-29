"""Pre-upload object-storage archiving helpers for Årsregnskap filings.

All object-storage (R2) uploads happen strictly outside database transactions
and locks, followed by one locked DB commit and post-commit/post-rollback
orphan blob cleanup.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.models import AarsregnskapFilingStatus
from myntos.api.deps import DbSession, Storage
from myntos.api.v1._altinn_inflight import (
    delete_orphan_blobs,
    rollback_and_delete_orphan_blobs,
    run_uninterruptible,
)
from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.ledger.models import Company

from .helpers import lock_company_and_aarsregnskap_filing, logger


@dataclass(frozen=True)
class AarsregnskapArchiveSpec:
    """One document or Altinn receipt artifact to archive on an Årsregnskap filing."""

    document_type: str
    filename: str
    content_type: str
    content: bytes
    external_document_id: str | None = None


@dataclass(frozen=True)
class _UploadedArchiveSpec:
    spec: AarsregnskapArchiveSpec
    storage_key: str


def prepared_archive_specs(
    *,
    year: int,
    hoved_xml: str,
    under_xml: str,
    hovedskjema_data_id: str | None,
    underskjema_data_id: str | None,
    pdf_bytes: bytes | None,
) -> list[AarsregnskapArchiveSpec]:
    """Build archive specs for prepared RR-0002 XMLs and optional PDF attachment."""
    specs = [
        AarsregnskapArchiveSpec(
            document_type="hovedskjema",
            filename=f"aarsregnskap-{year}-hovedskjema.xml",
            content_type="application/xml",
            content=hoved_xml.encode("utf-8"),
            external_document_id=hovedskjema_data_id,
        ),
        AarsregnskapArchiveSpec(
            document_type="underskjema",
            filename=f"aarsregnskap-{year}-selskapsregnskap.xml",
            content_type="application/xml",
            content=under_xml.encode("utf-8"),
            external_document_id=underskjema_data_id,
        ),
    ]
    if pdf_bytes is not None:
        specs.append(
            AarsregnskapArchiveSpec(
                document_type="vedlegg_pdf",
                filename=f"aarsregnskap-{year}.pdf",
                content_type="application/pdf",
                content=pdf_bytes,
            )
        )
    return specs


async def archive_aarsregnskap_documents(
    db: DbSession,
    storage: Storage,
    *,
    company: Company,
    filing_id: int,
    specs: Sequence[AarsregnskapArchiveSpec],
    mark_receipt_status: bool = False,
    log_label: str = "Årsregnskap archive",
) -> None:
    """Pre-upload new archive documents outside any DB tx, then commit rows atomically.

    Best-effort on normal ``Exception`` failures (logs and cleans up any
    uncommitted R2 blobs so an already-committed Altinn filing is never rolled
    back); re-raises ``BaseException`` (such as ``CancelledError``) after
    rolling back and deleting orphan blobs.
    """
    if not specs:
        return

    filing = await aarsregnskap_service.get_filing(db, company, filing_id)
    existing_pairs = {(doc.document_type, doc.sha256) for doc in filing.documents}
    has_receipt = mark_receipt_status and any(
        spec.document_type == "kvittering_pdf" for spec in specs
    )
    needs_receipt_promotion = has_receipt and (
        filing.status != AarsregnskapFilingStatus.MOTTATT.value
        or filing.receipt_received_at is None
    )

    to_upload: list[AarsregnskapArchiveSpec] = []
    planned_pairs = set(existing_pairs)
    for spec in specs:
        digest = hashlib.sha256(spec.content).hexdigest()
        pair = (spec.document_type, digest)
        if pair in planned_pairs:
            continue
        planned_pairs.add(pair)
        to_upload.append(spec)

    if not to_upload and not needs_receipt_promotion:
        return

    await release_db_before_io(db)

    uploaded: list[_UploadedArchiveSpec] = []
    try:
        for spec in to_upload:
            key = await storage.save(
                content=spec.content,
                filename=spec.filename,
                content_type=spec.content_type,
            )
            uploaded.append(_UploadedArchiveSpec(spec=spec, storage_key=key))
    except BaseException as err:
        await delete_orphan_blobs(
            storage,
            [item.storage_key for item in uploaded],
            context=f"{log_label} upload abort (filing {filing_id})",
        )
        if isinstance(err, Exception):
            logger.exception("%s upload failed for filing %s", log_label, filing_id)
            return
        raise

    duplicate_orphan_keys: list[str] = []
    committed = False
    now = utc_now()

    async def _commit_archive() -> None:
        nonlocal committed
        locked = await lock_company_and_aarsregnskap_filing(db, company, filing_id)
        for item in uploaded:
            doc = await aarsregnskap_service.archive_document(
                db,
                company=company,
                filing=locked,
                document_type=item.spec.document_type,
                filename=item.spec.filename,
                content_type=item.spec.content_type,
                content=item.spec.content,
                external_document_id=item.spec.external_document_id,
                storage_key=item.storage_key,
            )
            if doc.storage_key != item.storage_key:
                duplicate_orphan_keys.append(item.storage_key)
        if has_receipt:
            locked.status = AarsregnskapFilingStatus.MOTTATT.value
            locked.receipt_received_at = locked.receipt_received_at or now
        await db.commit()
        committed = True

    try:
        await run_uninterruptible(_commit_archive())
    except BaseException as err:
        if not committed:
            await rollback_and_delete_orphan_blobs(
                db,
                storage,
                [item.storage_key for item in uploaded],
                context=f"{log_label} db abort (filing {filing_id})",
            )
        if isinstance(err, Exception):
            logger.exception("%s failed for filing %s", log_label, filing_id)
            if not committed:
                await db.refresh(company)
            return
        raise
    finally:
        if committed and duplicate_orphan_keys:
            await delete_orphan_blobs(
                storage,
                duplicate_orphan_keys,
                context=f"{log_label} duplicate race (filing {filing_id})",
            )
