"""Dismissing («Dette er riktig») and undoing findings from «KI-revisor» (WP7).

Every row in ``ki_finding_dismissal`` is scoped to ``company_id`` and keyed on
``(company_id, code, subject)`` (docs/analyse.md «The tables»). Dismissed pairs
are excluded from subsequent KI-revisor prompts so the same finding is never
paid for twice, and can be undone at any time.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.analyse.models import KiFindingDismissal
from myntos.domain.ledger.models import Journal, Transaction

MAX_CODE_LENGTH = 48
MAX_SUBJECT_LENGTH = 128
MAX_NOTE_LENGTH = 500


def _clean_note(note: str | None) -> str | None:
    if note is None:
        return None
    cleaned = " ".join(note.split()).strip()
    if not cleaned:
        return None
    return cleaned[:MAX_NOTE_LENGTH]


async def _resolve_transaction_pk(db: AsyncSession, company_id: int, subject: str) -> int | None:
    """Resolve ``bilag:<journal>:<transaction_id>[:...]`` to this company's voucher pk, or None."""
    if not subject.startswith("bilag:"):
        return None
    parts = subject.split(":")
    if len(parts) < 3:
        return None
    journal_id, transaction_id = parts[1], parts[2]
    if not journal_id or not transaction_id:
        return None
    tx_pk: int | None = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company_id,
            Journal.journal_id == journal_id,
            Transaction.transaction_id == transaction_id,
        )
    )
    return tx_pk


async def list_dismissals(db: AsyncSession, company_id: int) -> list[KiFindingDismissal]:
    """Every active finding dismissal for ``company_id``, newest first."""
    rows = await db.scalars(
        select(KiFindingDismissal)
        .where(KiFindingDismissal.company_id == company_id)
        .order_by(KiFindingDismissal.dismissed_at.desc(), KiFindingDismissal.id.desc())
    )
    return list(rows.all())


async def dismiss(
    db: AsyncSession,
    *,
    company_id: int,
    code: str,
    subject: str,
    note: str | None = None,
    user_id: int | None = None,
) -> KiFindingDismissal:
    """Mark ``(code, subject)`` as dismissed («Dette er riktig») for ``company_id``.

    Idempotent: dismissing an already dismissed pair updates its note and
    timestamp rather than failing on the unique constraint.
    """
    clean_code = code.strip()[:MAX_CODE_LENGTH]
    clean_subject = subject.strip()[:MAX_SUBJECT_LENGTH]
    clean_note = _clean_note(note)
    now = utc_now()

    existing: KiFindingDismissal | None = await db.scalar(
        select(KiFindingDismissal).where(
            KiFindingDismissal.company_id == company_id,
            KiFindingDismissal.code == clean_code,
            KiFindingDismissal.subject == clean_subject,
        )
    )
    if existing is not None:
        existing.note = clean_note
        existing.dismissed_by_user_id = user_id
        existing.dismissed_at = now
        await db.flush()
        return existing

    tx_pk = await _resolve_transaction_pk(db, company_id, clean_subject)
    row = KiFindingDismissal(
        company_id=company_id,
        code=clean_code,
        subject=clean_subject,
        transaction_pk=tx_pk,
        note=clean_note,
        dismissed_by_user_id=user_id,
        dismissed_at=now,
    )
    db.add(row)
    await db.flush()
    return row


async def undo_dismissal(db: AsyncSession, *, company_id: int, code: str, subject: str) -> bool:
    """Remove a dismissal for ``(code, subject)`` in ``company_id``. Returns whether one existed."""
    clean_code = code.strip()[:MAX_CODE_LENGTH]
    clean_subject = subject.strip()[:MAX_SUBJECT_LENGTH]
    existing = await db.scalar(
        select(KiFindingDismissal).where(
            KiFindingDismissal.company_id == company_id,
            KiFindingDismissal.code == clean_code,
            KiFindingDismissal.subject == clean_subject,
        )
    )
    if existing is None:
        return False
    await db.delete(existing)
    await db.flush()
    return True


async def voucher_ids_by_pk(
    db: AsyncSession, company_id: int, transaction_pks: list[int]
) -> dict[int, str]:
    """Map ``transaction_pk -> transaction_id`` strictly within ``company_id``."""
    unique = sorted(set(transaction_pks))
    if not unique:
        return {}
    rows = (
        await db.execute(
            select(Transaction.id, Transaction.transaction_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company_id, Transaction.id.in_(unique))
        )
    ).all()
    return {int(pk): str(tx_id) for pk, tx_id in rows}
