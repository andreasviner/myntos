"""RF-1086 filing persistence, stale in-flight recovery, and archived XML storage."""

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.aksjonaer._bounds import is_valid_db_int32
from myntos.aksjonaer.errors import (
    AksjonaerDocumentNotFoundError,
    AksjonaerFilingNotFoundError,
    ShareClassNotFoundError,
)
from myntos.aksjonaer.models import (
    AksjonaerFiling,
    AksjonaerFilingDocument,
    AksjonaerFilingStatus,
    ShareClass,
)
from myntos.core.clock import as_utc, utc_now
from myntos.domain.ledger.models import Company
from myntos.storage.base import DocumentStorage

#: An unconfirmed ``sendt`` RF-1086 row older than this is treated as an
#: interrupted/crashed attempt and automatically marked ``feilet`` on retry.
STALE_INFLIGHT_TIMEOUT = timedelta(minutes=10)


async def list_filings(
    db: AsyncSession, company: Company, *, year: int | None = None
) -> list[AksjonaerFiling]:
    stmt = (
        select(AksjonaerFiling)
        .where(AksjonaerFiling.company_id == company.id)
        .options(selectinload(AksjonaerFiling.documents))
        .order_by(AksjonaerFiling.submitted_at.desc(), AksjonaerFiling.id.desc())
    )
    if year is not None:
        stmt = stmt.where(AksjonaerFiling.year == year)
    return list(await db.scalars(stmt))


async def latest_filing_contact(
    db: AsyncSession, company: Company
) -> tuple[str | None, str | None]:
    """Return ``(contact_email, contact_name)`` from the company's most recent filing, if any."""
    row = (
        await db.execute(
            select(AksjonaerFiling.contact_email, AksjonaerFiling.contact_name)
            .where(AksjonaerFiling.company_id == company.id)
            .order_by(AksjonaerFiling.submitted_at.desc(), AksjonaerFiling.id.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return None, None
    return row[0], row[1]


async def lock_share_class(db: AsyncSession, company: Company, share_class_id: int) -> None:
    """Acquire a row lock on the share class so concurrent RF-1086 sends serialize."""
    if not is_valid_db_int32(share_class_id):
        raise ShareClassNotFoundError("finner ikke aksjeklassen")
    locked_id = await db.scalar(
        select(ShareClass.id)
        .where(ShareClass.id == share_class_id, ShareClass.company_id == company.id)
        .with_for_update()
    )
    if locked_id is None:
        raise ShareClassNotFoundError("finner ikke aksjeklassen")


async def latest_confirmed_filing(
    db: AsyncSession,
    company: Company,
    *,
    share_class_id: int,
    share_class_code: str,
    year: int,
) -> AksjonaerFiling | None:
    """Newest confirmed RF-1086 filing for this company, share class, and income year."""
    row: AksjonaerFiling | None = await db.scalar(
        select(AksjonaerFiling)
        .where(
            AksjonaerFiling.company_id == company.id,
            AksjonaerFiling.year == year,
            AksjonaerFiling.status == AksjonaerFilingStatus.BEKREFTET.value,
            or_(
                AksjonaerFiling.share_class_id == share_class_id,
                AksjonaerFiling.share_class_code == share_class_code,
            ),
        )
        .order_by(AksjonaerFiling.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return row


async def latest_inflight_filing(
    db: AsyncSession,
    company: Company,
    *,
    share_class_id: int,
    share_class_code: str,
    year: int,
    stale_after: timedelta | None = STALE_INFLIGHT_TIMEOUT,
    allow_recover: bool = False,
    recover: bool = True,
) -> AksjonaerFiling | None:
    """Newest active in-flight (``sendt``) RF-1086 attempt for this share class and year.

    Any unconfirmed ``sendt`` row (``leveranse_referanse IS NULL``) that is
    older than ``stale_after``; or explicitly recovered via
    ``allow_recover=True``; is transitioned to ``feilet`` when ``recover=True``
    so an interrupted submission never leaves that share class and year
    permanently blocked. Pass ``recover=False`` for read-only pre-HTTP checks
    so unlocked callers never mutate or flush rows before ``release_db_before_io``.
    """
    inflight_rows = list(
        await db.scalars(
            select(AksjonaerFiling)
            .where(
                AksjonaerFiling.company_id == company.id,
                AksjonaerFiling.year == year,
                AksjonaerFiling.status == AksjonaerFilingStatus.SENDT.value,
                or_(
                    AksjonaerFiling.share_class_id == share_class_id,
                    AksjonaerFiling.share_class_code == share_class_code,
                ),
            )
            .order_by(AksjonaerFiling.id.desc())
            .execution_options(populate_existing=True)
        )
    )
    if not inflight_rows:
        return None

    now = as_utc(utc_now())
    active: AksjonaerFiling | None = None
    recovered = False
    for row in inflight_rows:
        has_receipt = row.leveranse_referanse is not None
        # Only auto-recover stale rows where Skatteetaten never returned a
        # hovedskjema_id. Once hovedskjema_id exists (e.g. lost confirmation
        # response), require explicit allow_recover=True (prov_paa_nytt=True)
        # so the user verifies status in Altinn before re-submitting.
        is_stale = (
            not has_receipt
            and row.hovedskjema_id is None
            and stale_after is not None
            and (now - as_utc(row.submitted_at)) >= stale_after
        )
        if not has_receipt and (allow_recover or is_stale):
            if recover:
                row.status = AksjonaerFilingStatus.FEILET.value
                row.error = (
                    "Tidligere innsending ble avbrutt før Skatteetaten bekreftet mottak "
                    "og er frigjort for nytt forsøk."
                )
                recovered = True
        elif active is None:
            active = row

    if recovered:
        await db.flush()
    return active


async def get_filing(db: AsyncSession, company: Company, filing_id: int) -> AksjonaerFiling:
    if not is_valid_db_int32(filing_id):
        raise AksjonaerFilingNotFoundError("finner ikke innsendingen av aksjonærregisteroppgaven")
    row = await db.scalar(
        select(AksjonaerFiling)
        .where(AksjonaerFiling.id == filing_id, AksjonaerFiling.company_id == company.id)
        .options(selectinload(AksjonaerFiling.documents))
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise AksjonaerFilingNotFoundError("finner ikke innsendingen av aksjonærregisteroppgaven")
    return row


async def create_filing(
    db: AsyncSession,
    *,
    company: Company,
    share_class_id: int,
    share_class_code: str,
    year: int,
    status: str,
    hovedskjema_xml: str,
    underskjema_count: int,
    content_hash: str,
    idempotency_key: str,
    contact_email: str | None,
    contact_name: str | None,
    findings: list[dict[str, Any]],
    submitted_by_user_id: int | None,
) -> AksjonaerFiling:
    filing = AksjonaerFiling(
        company_id=company.id,
        share_class_id=share_class_id,
        share_class_code=share_class_code,
        year=year,
        status=status,
        hovedskjema_xml=hovedskjema_xml,
        underskjema_count=underskjema_count,
        content_hash=content_hash,
        idempotency_key=idempotency_key,
        contact_email=contact_email,
        contact_name=contact_name,
        findings=findings,
        submitted_by_user_id=submitted_by_user_id,
        submitted_at=utc_now(),
    )
    db.add(filing)
    await db.flush()
    return await get_filing(db, company, filing.id)


async def store_filing_document(
    db: AsyncSession,
    *,
    company: Company,
    filing: AksjonaerFiling,
    storage: DocumentStorage | None = None,
    document_type: str,
    filename: str,
    content_type: str,
    content: bytes,
    external_document_id: str | None = None,
    storage_key: str | None = None,
    byte_size: int | None = None,
    sha256: str | None = None,
) -> AksjonaerFilingDocument:
    """Archive one submitted XML or Skatteetaten document into append-only storage.

    When callers pre-upload blobs outside any database transaction (avoiding R2
    I/O while holding uncommitted DB writes), pass ``storage_key`` (and optional
    precomputed ``byte_size`` / ``sha256``) so this helper only persists the DB row.
    """
    if filing.company_id != company.id:
        raise AksjonaerFilingNotFoundError("finner ikke innsendingen for aksjonærregisteroppgaven")
    if storage_key is None:
        if storage is None:
            raise ValueError("storage is required when storage_key is not pre-uploaded")
        key = await storage.save(content=content, filename=filename, content_type=content_type)
    else:
        key = storage_key
    doc = AksjonaerFilingDocument(
        filing=filing,
        document_type=document_type,
        external_document_id=external_document_id,
        filename=filename,
        content_type=content_type,
        byte_size=len(content) if byte_size is None else byte_size,
        sha256=hashlib.sha256(content).hexdigest() if sha256 is None else sha256,
        storage_key=key,
        fetched_at=utc_now(),
    )
    db.add(doc)
    await db.flush()
    return doc


async def get_filing_document(
    db: AsyncSession,
    *,
    company: Company,
    filing_id: int,
    document_type: str,
) -> AksjonaerFilingDocument:
    if "\x00" in document_type:
        raise AksjonaerDocumentNotFoundError("finner ikke dokumentet på denne innsendingen")
    filing = await get_filing(db, company, filing_id)
    for doc in filing.documents:
        if doc.document_type == document_type:
            return doc
    raise AksjonaerDocumentNotFoundError("finner ikke dokumentet på denne innsendingen")
