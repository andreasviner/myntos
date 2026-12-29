"""Attaching documents to vouchers.

Validation happens on the **bytes**, not on what the upload claims about them.
A ``Content-Type`` header and a file extension are both chosen by whoever is
uploading, so neither is evidence; the PDF magic number is. The filename is
kept only to display and to download under, and is stripped of everything that
could make it mean something to a filesystem or to a response header.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.db.session import run_uninterruptible
from myntos.domain.bilag import derived
from myntos.domain.bilag.errors import (
    AttachmentAlreadyRemovedError,
    AttachmentNotFoundError,
    DocumentTooLargeError,
    NoThumbnailError,
    UnsupportedDocumentError,
)
from myntos.domain.bilag.models import (
    ACCEPTED_EXTENSIONS,
    MAX_ATTACHMENT_BYTES,
    Attachment,
    sniff_content_type,
)
from myntos.domain.identity.models import User
from myntos.domain.ledger.errors import CompanyNotFoundError, VoucherNotFoundError
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.storage.base import DocumentStorage, ObjectNotFoundError, StorageError
from myntos.storage.keys import thumbnail_key

logger = logging.getLogger(__name__)

# Anything outside this is replaced. Keeps Norwegian letters, drops quotes,
# newlines, slashes and control characters: the three things that would let a
# filename escape into a path or into a Content-Disposition header.
_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9æøåÆØÅ._ -]+")
_FILENAME_MAX_LENGTH = 200
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_MAX_CORRECTION_HOPS = 20
_MAX_PG_INT32 = 2_147_483_647


#: Fallback name per format, for an upload that arrived with no usable one at
#: all. Naming a PNG "bilag.pdf" would put a wrong extension on a row that an
#: auditor downloads by it years later.
_FALLBACK_NAME = {
    "application/pdf": "bilag.pdf",
    "application/xml": "dokument.xml",
    "image/png": "bilag.png",
    "image/jpeg": "bilag.jpg",
    "image/webp": "bilag.webp",
    "image/gif": "bilag.gif",
    "image/heic": "bilag.heic",
}


def sanitise_filename(filename: str, *, content_type: str | None = None) -> str:
    """A display name that is safe to store and to echo back in a header."""
    stem = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    cleaned = _UNSAFE_FILENAME.sub("_", stem).strip(" .")[:_FILENAME_MAX_LENGTH]
    return cleaned or _FALLBACK_NAME.get(content_type or "", "bilag.pdf")


def validate_document(content: bytes) -> str:
    """Check one upload and return the content type its **bytes** say it is.

    Returning the type rather than nothing is what makes this the single place
    the format is decided. It used to be called ``validate_pdf`` and the answer
    was always ``application/pdf``; now that a bilag may be a photograph, the
    caller needs to know which, and letting it re-sniff or, worse, read the
    upload's own ``Content-Type`` would put the decision back in the hands of
    whoever is uploading.
    """
    if not content:
        raise UnsupportedDocumentError("filen er tom")
    if len(content) > MAX_ATTACHMENT_BYTES:
        megabytes = MAX_ATTACHMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {megabytes} MB")
    content_type = sniff_content_type(content)
    if content_type is None:
        raise UnsupportedDocumentError("vi tar imot " + ", ".join(ACCEPTED_EXTENSIONS))
    return content_type


@dataclass(frozen=True)
class PreparedAttachment:
    """Validated bilag blob already persisted in object storage outside DB row locks."""

    filename: str
    content_type: str
    byte_size: int
    sha256: str
    storage_key: str


async def prepare_attachment(
    storage: DocumentStorage,
    *,
    content: bytes,
    filename: str,
    content_type: str | None = None,
) -> PreparedAttachment:
    """Validate and upload one bilag blob BEFORE acquiring DB ``FOR UPDATE`` locks."""
    sniffed = validate_document(content)
    if content_type is not None and content_type != sniffed:
        raise UnsupportedDocumentError("filtypen stemmer ikke med innholdet")
    display_name = sanitise_filename(filename, content_type=sniffed)
    key = await storage.save(content=content, filename=display_name, content_type=sniffed)
    return PreparedAttachment(
        filename=display_name,
        content_type=sniffed,
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_key=key,
    )


async def link_prepared_attachment(
    db: AsyncSession,
    *,
    company: Company,
    transaction: Transaction,
    prepared: PreparedAttachment,
    uploaded_by_user_id: int | None,
) -> Attachment:
    """Persist an :class:`Attachment` row for a blob uploaded via :func:`prepare_attachment`.

    Re-verifies (lock-free, avoiding ``Journal -> Company`` lock inversions with
    upstream voucher posters) that ``company`` is still open and that
    ``transaction`` belongs to ``company``'s own journal before writing the
    append-only archive row.
    """
    open_company_id = await db.scalar(
        select(Company.id).where(Company.id == company.id, Company.closed_at.is_(None))
    )
    if open_company_id is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    tx_company_id = await db.scalar(
        select(Journal.company_id).where(Journal.id == transaction.journal_id)
    )
    if tx_company_id != company.id:
        raise VoucherNotFoundError("finner ikke bilaget")
    attachment = Attachment(
        company_id=company.id,
        transaction_pk=transaction.id,
        filename=prepared.filename,
        content_type=prepared.content_type,
        byte_size=prepared.byte_size,
        sha256=prepared.sha256,
        storage_key=prepared.storage_key,
        uploaded_by_user_id=uploaded_by_user_id,
    )
    db.add(attachment)
    await db.flush()
    return attachment


async def cleanup_orphan_blobs(
    db: AsyncSession,
    storage: DocumentStorage,
    keys: Sequence[str],
) -> None:
    """Roll back ``db`` (when not inside a savepoint) strictly before deleting orphan blobs.

    Runs inside :func:`run_uninterruptible` when invoked from cancellation paths
    so zero DB connections or ``FOR UPDATE`` locks remain held across R2 DELETE
    calls and orphaned objects are still removed cleanly.
    """
    if not keys:
        return

    async def _run() -> None:
        if db.in_transaction() and not db.in_nested_transaction():
            await db.rollback()
        for key in keys:
            try:
                await storage.delete(key)
            except Exception:
                logger.warning("Could not clean up orphaned storage blob %s", key, exc_info=True)

    await run_uninterruptible(_run())


async def attach_document(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    transaction: Transaction,
    content: bytes,
    filename: str,
    uploaded_by_user_id: int | None,
    content_type: str | None = None,
) -> Attachment:
    """Store a document and link it to ``transaction``.

    The file is written before the row is added, so a failed write never leaves
    a database row pointing at nothing. The reverse (an orphaned file after a
    failed transaction) is the harmless direction: it wastes bytes, where the
    other loses a legally required document.
    """
    # Fail fast before uploading to object storage if the company is already
    # closed or the target voucher does not belong to this company.
    if company.closed_at is not None:
        raise CompanyNotFoundError("finner ikke selskapet")
    tx_company_id = await db.scalar(
        select(Journal.company_id).where(Journal.id == transaction.journal_id)
    )
    if tx_company_id != company.id:
        raise VoucherNotFoundError("finner ikke bilaget")
    # Validated here even when the caller already did it. Attaching is the step
    # that makes a document part of an append-only legal archive, and a check the
    # caller might have skipped is not a check.
    prepared = await prepare_attachment(
        storage, content=content, filename=filename, content_type=content_type
    )
    try:
        return await link_prepared_attachment(
            db,
            company=company,
            transaction=transaction,
            prepared=prepared,
            uploaded_by_user_id=uploaded_by_user_id,
        )
    except BaseException:
        await cleanup_orphan_blobs(db, storage, [prepared.storage_key])
        raise


async def list_attachments(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pks: list[int],
    include_removed: bool = False,
) -> dict[int, list[Attachment]]:
    """Documents per voucher, for the given vouchers.

    By default returns only active attachments (``removed_at IS NULL``). Pass
    ``include_removed=True`` when building audit views that also surface
    soft-unlinked attachments.
    """
    if not voucher_pks:
        return {}
    stmt = (
        select(Attachment)
        .where(Attachment.company_id == company.id, Attachment.transaction_pk.in_(voucher_pks))
        .order_by(Attachment.id)
    )
    if not include_removed:
        stmt = stmt.where(Attachment.removed_at.is_(None))
    rows = await db.scalars(stmt)
    grouped: dict[int, list[Attachment]] = {}
    for attachment in rows:
        grouped.setdefault(attachment.transaction_pk, []).append(attachment)
    return grouped


def split_active_and_removed(
    attachments: Sequence[Attachment] | None,
) -> tuple[list[Attachment], list[Attachment]]:
    """Partition voucher attachments into active and audit-trailed removed lists."""
    active: list[Attachment] = []
    removed: list[Attachment] = []
    for attachment in attachments or ():
        if attachment.removed_at is None:
            active.append(attachment)
        else:
            removed.append(attachment)
    return active, removed


async def actor_names(db: AsyncSession, user_ids: Sequence[int | None]) -> dict[int, str]:
    """Resolve ``{user_id: full_name}`` for user ids already taken off this company's rows.

    Safe without a company filter for the same reason as
    :func:`myntos.domain.ledger.service._author_names`: the ids come strictly
    from this company's own ``bilag_attachment`` rows, never from caller input,
    and include tombstoned users who recorded the audit event.
    """
    ids = {uid for uid in user_ids if uid is not None}
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
    return {int(uid): str(name) for uid, name in rows}


async def get_attachment(
    db: AsyncSession, *, company: Company, attachment_id: int, for_update: bool = False
) -> Attachment:
    """One document belonging to ``company``, or :class:`AttachmentNotFoundError`.

    Includes soft-removed documents so auditors and users inspecting the audit
    history can still download the preserved original bytes.
    """
    if attachment_id < 1 or attachment_id > _MAX_PG_INT32:
        raise AttachmentNotFoundError("finner ikke dokumentet")
    stmt = select(Attachment).where(
        Attachment.id == attachment_id, Attachment.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    attachment = await db.scalar(stmt)
    if attachment is None:
        raise AttachmentNotFoundError("finner ikke dokumentet")
    return attachment


async def remove_attachment(
    db: AsyncSession,
    *,
    company: Company,
    attachment_id: int,
    removed_by_user_id: int | None,
    reason: str | None = None,
) -> Attachment:
    """Mark a mistakenly attached document as removed without deleting its bytes.

    The row in ``bilag_attachment`` and the object in storage stay untouched for
    five-year retention under bokføringsloven § 13, while ``removed_at`` hides
    the file from active voucher views, duplicate checks and AI reading.
    """
    # Lock Company FOR SHARE before Attachment FOR UPDATE (canonical
    # Company -> child order) so concurrent company deletion cannot race with
    # mutating the § 13 removal audit trail, and concurrent removals serialize
    # into 409 AttachmentAlreadyRemovedError instead of overwriting the record.
    open_company_id = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(read=True)
    )
    if open_company_id is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    attachment = await get_attachment(
        db, company=company, attachment_id=attachment_id, for_update=True
    )
    if attachment.removed_at is not None:
        raise AttachmentAlreadyRemovedError("dokumentet er allerede fjernet fra bilaget")
    cleaned_reason = (reason or "").replace("\x00", "").strip()[:255] or None
    attachment.removed_at = utc_now()
    attachment.removed_by_user_id = removed_by_user_id
    attachment.removed_reason = cleaned_reason
    await db.flush()
    return attachment


async def thumbnail_of(storage: DocumentStorage, attachment: Attachment) -> bytes:
    """A small JPEG of ``attachment``, made the first time it is asked for.

    The caller has already found ``attachment`` through its company
    (:func:`get_attachment`), which is the whole access check: the thumbnail's
    key is computed from the original's, so there is no second id a request
    could name.

    Made on demand and then kept, rather than made at upload. Upload is where a
    user is waiting on the one thing that matters, the bilag being filed, and a
    thumbnail that failed to decode must never be able to fail that. Being
    regenerable is also what makes this safe to lose: a derived object that has
    gone missing is simply made again here.
    """
    if attachment.content_type not in derived.THUMBNAIL_SOURCES:
        raise NoThumbnailError("dette dokumentet har ingen miniatyr")
    key = thumbnail_key(attachment.storage_key)
    try:
        return await storage.load(key)
    except ObjectNotFoundError:
        pass
    original = await storage.load(attachment.storage_key)
    try:
        picture = await derived.thumbnail(original, attachment.content_type)
    except derived.DerivationError as error:
        raise NoThumbnailError("dette dokumentet har ingen miniatyr") from error
    try:
        await storage.save_derived(
            key, content=picture, content_type=derived.THUMBNAIL_CONTENT_TYPE
        )
    except StorageError:
        # Not kept, still shown. Logged at ERROR so storage outages reach /drift/.
        logger.exception("A thumbnail was made but could not be stored")
    return picture


@dataclass(frozen=True)
class DuplicateAttachmentMatch:
    """An active voucher that already carries an identical file (by SHA-256).

    Resolved to the live voucher in a correction chain: when a posted payment is
    edited, its original voucher is reversed and keeps the append-only document,
    while the replacement stands in the register. Naming the live replacement
    means the warning points at the voucher the user actually sees.
    """

    sha256: str
    attachment_id: int
    filename: str
    uploaded_at: datetime
    voucher_id: int
    voucher_no: str
    financial_year: int
    occurred_on: date
    description: str
    journal_id: str


def normalise_sha256(digest: str) -> str | None:
    """Lowercase 64-character hex digest, or ``None`` if malformed."""
    cleaned = digest.strip().lower()
    return cleaned if _SHA256_HEX.match(cleaned) else None


async def find_duplicate_attachments(
    db: AsyncSession,
    *,
    company: Company,
    digests: Sequence[str],
) -> list[DuplicateAttachmentMatch]:
    """Find active vouchers in ``company`` that already hold any file in ``digests``.

    **Company-scoped twice:** filters on both ``Attachment.company_id`` and
    ``Journal.company_id`` so an identical PDF uploaded by another company
    never leaks across books.

    **Reversals vs. corrections:** a voucher that was purely reversed
    («Reverser») no longer stands in the books, so re-uploading its receipt to
    record the payment properly is not flagged. A voucher that was corrected
    («Rediger») is still active under its newest non-reversed replacement, so
    the match follows ``corrects_transaction_pk`` to that live voucher.
    """
    normalised = list(
        dict.fromkeys(cleaned for digest in digests if (cleaned := normalise_sha256(digest)))
    )
    if not normalised:
        return []

    rows = (
        await db.execute(
            select(Attachment, Transaction, Journal.journal_id)
            .join(Transaction, Transaction.id == Attachment.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Attachment.company_id == company.id,
                Journal.company_id == company.id,
                Attachment.removed_at.is_(None),
                Attachment.sha256.in_(normalised),
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
            )
            .order_by(Attachment.uploaded_at.desc(), Attachment.id.desc())
        )
    ).all()
    if not rows:
        return []

    tx_ids = {tx.id for _, tx, _ in rows}
    reversed_pks: set[int] = {
        pk
        for pk in await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.in_(tx_ids),
            )
        )
        if pk is not None
    }

    # Walk correction chains forward from any reversed voucher that holds a
    # matched attachment, bounded so a corrupt cycle cannot spin forever.
    replacements: dict[int, tuple[Transaction, str]] = {}
    frontier = set(reversed_pks)
    visited = set(tx_ids)
    for _ in range(_MAX_CORRECTION_HOPS):
        if not frontier:
            break
        rep_rows = (
            await db.execute(
                select(Transaction, Journal.journal_id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Transaction.corrects_transaction_pk.in_(frontier),
                )
                .order_by(Transaction.id.desc())
            )
        ).all()
        next_frontier: set[int] = set()
        for rep_tx, rep_journal in rep_rows:
            orig_pk = rep_tx.corrects_transaction_pk
            if orig_pk is None:
                continue
            if orig_pk not in replacements:
                replacements[orig_pk] = (rep_tx, rep_journal)
            if rep_tx.id not in visited:
                visited.add(rep_tx.id)
                next_frontier.add(rep_tx.id)
        frontier = next_frontier

    rep_ids = {rep_tx.id for rep_tx, _ in replacements.values()}
    if rep_ids:
        reversed_pks |= {
            pk
            for pk in await db.scalars(
                select(Transaction.reverses_transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Transaction.reverses_transaction_pk.in_(rep_ids),
                )
            )
            if pk is not None
        }

    matches: list[DuplicateAttachmentMatch] = []
    seen_pairs: set[tuple[str, int]] = set()
    for attachment, tx, journal_code in rows:
        cur_tx, cur_journal = tx, journal_code
        seen_chain = {cur_tx.id}
        while cur_tx.id in reversed_pks and cur_tx.id in replacements:
            next_tx, next_journal = replacements[cur_tx.id]
            if next_tx.id in seen_chain:
                break
            seen_chain.add(next_tx.id)
            cur_tx, cur_journal = next_tx, next_journal
        if cur_tx.id in reversed_pks:
            continue

        pair = (attachment.sha256, cur_tx.id)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        matches.append(
            DuplicateAttachmentMatch(
                sha256=attachment.sha256,
                attachment_id=attachment.id,
                filename=attachment.filename,
                uploaded_at=attachment.uploaded_at,
                voucher_id=cur_tx.id,
                voucher_no=cur_tx.transaction_id,
                financial_year=cur_tx.financial_year,
                occurred_on=cur_tx.transaction_date,
                description=cur_tx.description,
                journal_id=cur_journal,
            )
        )
    return matches


def format_duplicate_warning(
    filename: str,
    match: DuplicateAttachmentMatch,
    *,
    language: str = "nb",
) -> str:
    """Human-readable advisory warning when an uploaded file matches an existing voucher."""
    label = sanitise_filename(filename) if filename else match.filename
    desc = match.description.strip()
    ref = f"{match.journal_id} {match.voucher_no}" if match.journal_id else match.voucher_no
    if language == "en":
        when = match.occurred_on.isoformat()
        detail = f"voucher {ref}, {when}" + (f": {desc}" if desc else "")
        return f'"{label}" may already have been uploaded ({detail}).'
    when = match.occurred_on.strftime("%d.%m.%Y")
    detail = f"bilag {ref}, {when}" + (f": {desc}" if desc else "")
    return f"«{label}» er kanskje allerede lastet opp ({detail})."
