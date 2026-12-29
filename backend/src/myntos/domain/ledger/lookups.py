"""Shared company-scoped ledger lookups and voucher explanation helpers."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company, Journal, Transaction

MAX_EXPLANATION = 4000


async def write_voucher_explanation(
    db: AsyncSession, company: Company, transaction: Transaction, text: str
) -> None:
    """File the reason beside ``transaction`` (append-only; never edited after posting)."""
    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=transaction.id,
            text=text.replace("\x00", "")[:MAX_EXPLANATION],
        )
    )
    await db.flush()


async def voucher_numbers_by_id(
    db: AsyncSession, company: Company, pks: Iterable[int | None]
) -> dict[int, str]:
    """Resolve ``{transaction_pk: voucher_number}`` scoped to ``company``."""
    ids = sorted({pk for pk in pks if pk is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(Transaction.id, Transaction.transaction_id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company.id, Transaction.id.in_(ids))
    )
    return {int(row[0]): str(row[1]) for row in rows}


async def user_names_by_id(db: AsyncSession, user_ids: Iterable[int | None]) -> dict[int, str]:
    """Resolve ``{user_id: full_name}`` (including GDPR tombstones) for IDs on a company's rows."""
    ids = sorted({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
    return {int(row[0]): str(row[1]) for row in rows}
