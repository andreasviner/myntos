"""Spam quarantine retention, daily purging, and sender-approval rescue for Mottatt.

Unconfirmed HTML/plain-text emails without PDF/image attachments are rendered to
PDF and placed in ``Søppelpost`` (``status = 'spam'``) with a 30-day retention
window (``spam_expires_at``). They are never counted as accounting vouchers,
never exported in SAF-T dumps, and are purged (both DB row and stored PDF blob)
once their retention expires; unless the user rescues them to ``Mottatt``
(``status = 'ny'``, ``spam_expires_at = NULL``), at which point permanent
append-only retention under bokføringsloven § 13 applies.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from myntos.core.clock import as_utc, utc_now
from myntos.domain.mottak import address as address_rules
from myntos.domain.mottak.models import (
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
)
from myntos.domain.mottak.trust import has_positive_sender_auth
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

DEFAULT_SPAM_RETENTION_DAYS = 30
DEFAULT_SPAM_MAX_ITEMS = 300
DEFAULT_SPAM_MAX_PER_HOUR = 60
DEFAULT_SPOOF_MAX_PER_HOUR = 10
DEFAULT_UNKNOWN_BYTES_PER_HOUR = 100 * 1024 * 1024  # 100 MB / hour for unknown binaries
DEFAULT_BULK_IMPORT_HOURS = 24
MAX_BULK_IMPORT_HOURS = 72
SPAM_CLUSTER_MIN_COUNT = 3


@dataclass(frozen=True)
class SpamSenderCluster:
    """An unapproved sender with multiple emails currently waiting in Søppelpost."""

    sender_email: str
    count: int
    latest_received_at: datetime


def _expired_spam_filter(*, now: datetime, retention_days: int) -> ColumnElement[bool]:
    cutoff = now - timedelta(days=max(1, retention_days))
    return and_(
        IncomingMailDocument.status == MailDocumentStatus.SPAM,
        IncomingMailDocument.voucher_id.is_(None),
        or_(
            IncomingMailDocument.spam_expires_at <= now,
            and_(
                IncomingMailDocument.spam_expires_at.is_(None),
                IncomingMailDocument.received_at <= cutoff,
            ),
        ),
    )


async def count_spam_documents(db: AsyncSession, *, company_id: int) -> int:
    """Count quarantined HTML-only spam emails waiting in Søppelpost for ``company_id``."""
    return int(
        (
            await db.scalar(
                select(func.count()).where(
                    IncomingMailDocument.company_id == company_id,
                    IncomingMailDocument.status == MailDocumentStatus.SPAM,
                )
            )
        )
        or 0
    )


async def due_for_spam_purge(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    retention_days: int = DEFAULT_SPAM_RETENTION_DAYS,
) -> bool:
    """Fast check so daily maintenance only opens object storage when expired spam exists."""
    moment = now or utc_now()
    found = await db.scalar(
        select(IncomingMailDocument.id)
        .where(_expired_spam_filter(now=moment, retention_days=retention_days))
        .limit(1)
    )
    return found is not None


_PURGE_BATCH_SIZE = 500


async def purge_expired_spam(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    now: datetime | None = None,
    retention_days: int = DEFAULT_SPAM_RETENTION_DAYS,
) -> int:
    """Delete quarantined spam rows (and their rendered PDFs) past their 30-day retention."""
    moment = now or utc_now()
    total_purged = 0
    all_keys: list[str] = []
    while True:
        rows = list(
            (
                await db.execute(
                    select(
                        IncomingMailDocument.id,
                        IncomingMailDocument.storage_key,
                        IncomingMailDocument.raw_eml_storage_key,
                    )
                    .where(_expired_spam_filter(now=moment, retention_days=retention_days))
                    .order_by(IncomingMailDocument.id.asc())
                    .limit(_PURGE_BATCH_SIZE)
                    .with_for_update(skip_locked=True)
                )
            ).all()
        )
        if not rows:
            break

        purged_ids = [int(doc_id) for doc_id, _, _ in rows]
        all_keys.extend(
            key for _, storage_key, raw_eml_key in rows for key in (storage_key, raw_eml_key) if key
        )
        await db.execute(
            delete(IncomingMailDocument).where(
                IncomingMailDocument.id.in_(purged_ids),
                IncomingMailDocument.status == MailDocumentStatus.SPAM,
                IncomingMailDocument.voucher_id.is_(None),
            )
        )
        total_purged += len(purged_ids)
        if len(rows) < _PURGE_BATCH_SIZE:
            break

    if total_purged == 0:
        return 0
    await db.flush()

    keys_to_delete = tuple(all_keys)
    if keys_to_delete:
        from myntos.domain.identity import pitr_ledger

        async def _delete_expired_blobs() -> None:
            for key in keys_to_delete:
                try:
                    await storage.delete(key)
                except ObjectNotFoundError:
                    pass
                except Exception:
                    logger.warning(
                        "Could not delete expired Mottatt spam blob after commit",
                        exc_info=True,
                    )

        pitr_ledger.schedule_post_commit(db, _delete_expired_blobs)
    return total_purged


def _has_verified_sender_auth(doc: IncomingMailDocument) -> bool:
    """True only when a quarantined email carries positive, aligned sender auth.

    Enforces the same fail-closed check as ingest (``has_positive_sender_auth``)
    so unauthenticated or domain-unaligned spoofed mail in Søppelpost can never
    be auto-rescued into Mottatt/Auto-KI or surface the one-click cluster banner.
    """
    return has_positive_sender_auth(
        sender_email=doc.sender_email,
        envelope_from=doc.envelope_from,
        spf_result=doc.spf_result,
        dkim_result=doc.dkim_result,
        dmarc_result=doc.dmarc_result,
    )


async def rescue_spam_documents_matching_rule(
    db: AsyncSession,
    *,
    company_id: int,
    rule: str,
) -> list[IncomingMailDocument]:
    """Move waiting authenticated spam emails matching an approved rule into Mottatt (``ny``)."""
    candidates = list(
        await db.scalars(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.status == MailDocumentStatus.SPAM,
            )
            .order_by(IncomingMailDocument.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    rescued: list[IncomingMailDocument] = []
    for doc in candidates:
        if not _has_verified_sender_auth(doc):
            continue
        if address_rules.sender_matches_allowlist(doc.sender_email, [rule]):
            doc.status = MailDocumentStatus.NY
            doc.spam_expires_at = None
            doc.dismissed_at = None
            rescued.append(doc)
    if rescued:
        await db.flush()
    return rescued


async def list_spam_sender_clusters(
    db: AsyncSession,
    *,
    company_id: int,
    min_count: int = SPAM_CLUSTER_MIN_COUNT,
    limit: int = 5,
) -> list[SpamSenderCluster]:
    """Return authenticated unapproved senders with ``>= min_count`` emails in Søppelpost.

    Surfaced on the Mottatt page so legitimate bulk forwards from an unapproved
    address (e.g. an accountant or AI assistant before book deadlines) get a
    prominent one-click «Godkjenn avsender og flytt alle til Mottatt» prompt.
    Spoofed, unaligned, or unauthenticated messages are excluded so an attacker
    cannot forge a familiar vendor address to induce allowlist approval.
    """
    rows = (
        await db.execute(
            select(
                IncomingMailDocument.sender_email,
                IncomingMailDocument.envelope_from,
                IncomingMailDocument.spf_result,
                IncomingMailDocument.dkim_result,
                IncomingMailDocument.dmarc_result,
                IncomingMailDocument.received_at,
            ).where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.status == MailDocumentStatus.SPAM,
            )
        )
    ).all()
    counts: dict[str, int] = {}
    latest_by_sender: dict[str, datetime] = {}
    for sender_email, envelope_from, spf_res, dkim_res, dmarc_res, received_at in rows:
        if not sender_email or received_at is None:
            continue
        if not has_positive_sender_auth(
            sender_email=sender_email,
            envelope_from=envelope_from or "",
            spf_result=spf_res,
            dkim_result=dkim_res,
            dmarc_result=dmarc_res,
        ):
            continue
        key = sender_email.strip().lower()
        counts[key] = counts.get(key, 0) + 1
        rec_utc = as_utc(received_at)
        prev = latest_by_sender.get(key)
        if prev is None or rec_utc > prev:
            latest_by_sender[key] = rec_utc

    threshold = max(1, min_count)
    clusters = [
        SpamSenderCluster(
            sender_email=sender,
            count=cnt,
            latest_received_at=latest_by_sender[sender],
        )
        for sender, cnt in counts.items()
        if cnt >= threshold
    ]
    clusters.sort(key=lambda c: (c.count, c.latest_received_at), reverse=True)
    return clusters[: max(1, limit)]


async def enforce_spam_ring_buffer(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company_id: int,
    max_items: int = DEFAULT_SPAM_MAX_ITEMS,
) -> int:
    """Keep active Søppelpost bounded to ``max_items`` by evicting oldest rows FIFO."""
    if max_items <= 0:
        return 0
    total = await count_spam_documents(db, company_id=company_id)
    overflow = total - max_items
    if overflow <= 0:
        return 0

    rows = list(
        (
            await db.execute(
                select(
                    IncomingMailDocument.id,
                    IncomingMailDocument.storage_key,
                    IncomingMailDocument.raw_eml_storage_key,
                )
                .where(
                    IncomingMailDocument.company_id == company_id,
                    IncomingMailDocument.status == MailDocumentStatus.SPAM,
                    IncomingMailDocument.voucher_id.is_(None),
                )
                .order_by(IncomingMailDocument.received_at.asc(), IncomingMailDocument.id.asc())
                .limit(overflow)
                .with_for_update(skip_locked=True)
            )
        ).all()
    )
    if not rows:
        return 0

    evicted_ids = [int(doc_id) for doc_id, _, _ in rows]
    keys_to_delete = tuple(
        key for _, storage_key, raw_eml_key in rows for key in (storage_key, raw_eml_key) if key
    )
    await db.execute(
        delete(IncomingMailDocument).where(
            IncomingMailDocument.id.in_(evicted_ids),
            IncomingMailDocument.company_id == company_id,
            IncomingMailDocument.status == MailDocumentStatus.SPAM,
            IncomingMailDocument.voucher_id.is_(None),
        )
    )
    await db.flush()

    if keys_to_delete:
        from myntos.domain.identity import pitr_ledger

        async def _delete_evicted_blobs() -> None:
            for key in keys_to_delete:
                try:
                    await storage.delete(key)
                except ObjectNotFoundError:
                    pass
                except Exception:
                    logger.warning(
                        "Could not delete evicted Mottatt spam blob after commit",
                        exc_info=True,
                    )

        pitr_ledger.schedule_post_commit(db, _delete_evicted_blobs)
    return len(evicted_ids)


async def count_recent_spam(
    db: AsyncSession,
    *,
    company_id: int,
    since: datetime,
) -> int:
    """Count distinct quarantined spam emails received for ``company_id`` since ``since``."""
    return int(
        (
            await db.scalar(
                select(func.count(func.distinct(IncomingMailDocument.message_id))).where(
                    IncomingMailDocument.company_id == company_id,
                    IncomingMailDocument.source_kind == MailDocumentSource.EPOST.value,
                    IncomingMailDocument.status == MailDocumentStatus.SPAM,
                    IncomingMailDocument.received_at >= since,
                )
            )
        )
        or 0
    )


async def count_recent_spoof_from_sender(
    db: AsyncSession,
    *,
    company_id: int,
    sender_email: str,
    since: datetime,
) -> int:
    """Count distinct emails from ``sender_email`` with failed SPF/DKIM/DMARC in the last hour."""
    return int(
        (
            await db.scalar(
                select(func.count(func.distinct(IncomingMailDocument.message_id))).where(
                    IncomingMailDocument.company_id == company_id,
                    IncomingMailDocument.source_kind == MailDocumentSource.EPOST.value,
                    func.lower(IncomingMailDocument.sender_email) == sender_email.strip().lower(),
                    IncomingMailDocument.received_at >= since,
                    or_(
                        IncomingMailDocument.dmarc_result == "fail",
                        IncomingMailDocument.spf_result == "fail",
                        IncomingMailDocument.dkim_result == "fail",
                    ),
                )
            )
        )
        or 0
    )


async def count_recent_spoof_for_company(
    db: AsyncSession,
    *,
    company_id: int,
    since: datetime,
) -> int:
    """Count distinct hard-spoofed emails across all senders for ``company_id`` since ``since``."""
    return int(
        (
            await db.scalar(
                select(func.count(func.distinct(IncomingMailDocument.message_id))).where(
                    IncomingMailDocument.company_id == company_id,
                    IncomingMailDocument.source_kind == MailDocumentSource.EPOST.value,
                    IncomingMailDocument.received_at >= since,
                    or_(
                        IncomingMailDocument.dmarc_result == "fail",
                        IncomingMailDocument.spf_result == "fail",
                        IncomingMailDocument.dkim_result == "fail",
                    ),
                )
            )
        )
        or 0
    )


async def count_recent_unknown_attachment_emails(
    db: AsyncSession,
    *,
    company_id: int,
    known_members: frozenset[str],
    allowed_rules: Sequence[str],
    since: datetime,
) -> int:
    """Count distinct non-spam emails with attachments from unconfirmed senders in the last hour."""
    rows = (
        await db.execute(
            select(
                IncomingMailDocument.message_id,
                IncomingMailDocument.sender_email,
                IncomingMailDocument.envelope_from,
                IncomingMailDocument.spf_result,
                IncomingMailDocument.dkim_result,
                IncomingMailDocument.dmarc_result,
            ).where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.source_kind == MailDocumentSource.EPOST.value,
                IncomingMailDocument.rendered_from_body.is_(False),
                IncomingMailDocument.status != MailDocumentStatus.SPAM,
                IncomingMailDocument.received_at >= since,
            )
        )
    ).all()
    seen: set[str] = set()
    for message_id, sender_email, envelope_from, spf_res, dkim_res, dmarc_res in rows:
        low = (sender_email or "").strip().lower()
        if (
            low in known_members or address_rules.sender_matches_allowlist(low, allowed_rules)
        ) and has_positive_sender_auth(
            sender_email=low,
            envelope_from=envelope_from or "",
            spf_result=spf_res,
            dkim_result=dkim_res,
            dmarc_result=dmarc_res,
        ):
            continue
        if message_id:
            seen.add(str(message_id))
    return len(seen)


async def sum_recent_unknown_attachment_bytes(
    db: AsyncSession,
    *,
    company_id: int,
    known_members: frozenset[str],
    allowed_rules: Sequence[str],
    since: datetime,
) -> int:
    """Total bytes of non-spam attachments from unconfirmed senders in the last hour."""
    rows = (
        await db.execute(
            select(
                IncomingMailDocument.sender_email,
                IncomingMailDocument.envelope_from,
                IncomingMailDocument.spf_result,
                IncomingMailDocument.dkim_result,
                IncomingMailDocument.dmarc_result,
                IncomingMailDocument.byte_size,
            ).where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.source_kind == MailDocumentSource.EPOST.value,
                IncomingMailDocument.rendered_from_body.is_(False),
                IncomingMailDocument.status != MailDocumentStatus.SPAM,
                IncomingMailDocument.received_at >= since,
            )
        )
    ).all()
    total = 0
    for sender_email, envelope_from, spf_res, dkim_res, dmarc_res, byte_size in rows:
        low = (sender_email or "").strip().lower()
        if (
            low in known_members or address_rules.sender_matches_allowlist(low, allowed_rules)
        ) and has_positive_sender_auth(
            sender_email=low,
            envelope_from=envelope_from or "",
            spf_result=spf_res,
            dkim_result=dkim_res,
            dmarc_result=dmarc_res,
        ):
            continue
        total += int(byte_size or 0)
    return total
