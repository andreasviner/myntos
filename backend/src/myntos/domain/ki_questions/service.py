"""Recording, listing, summarizing, and purging anonymous AI questions.

:func:`record` is best-effort and never raises: logging an AI question must
never break or delay an answer to the user, and any unexpected failure is
logged at WARNING (never ERROR, so it cannot recurse into ``server_error``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ki_questions.models import KiQuestionLog, KiQuestionSurface
from myntos.domain.ki_questions.redact import redact_question, sanitize_route_href

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QuestionSummary:
    """Aggregate counts across logged AI questions for ``/drift/``."""

    total_7d: int
    total_30d: int
    by_surface: dict[str, int]
    by_outcome: dict[str, int]
    items: list[KiQuestionLog]


async def record(
    db: AsyncSession,
    *,
    surface: KiQuestionSurface,
    text: str,
    outcome: str | None = None,
    route_href: str | None = None,
    ki_level: str | None = None,
    ki_used: bool = True,
    language: str = "nb",
    company_name: str | None = None,
    user_name: str | None = None,
    party_names: Iterable[str] = (),
) -> KiQuestionLog | None:
    """Scrub and persist one anonymous AI question using a nested savepoint.

    Uses ``begin_nested()`` so a transient storage error rolls back only the
    log insert without affecting the enclosing request transaction.
    """
    scrubbed = redact_question(
        text,
        company_name=company_name,
        user_name=user_name,
        party_names=party_names,
    )
    if not scrubbed.text:
        return None
    row = KiQuestionLog(
        surface=surface.value,
        question=scrubbed.text,
        outcome=(outcome or "").strip()[:32] or None,
        route_href=sanitize_route_href(route_href),
        ki_level=(ki_level or "").strip()[:16] or None,
        ki_used=bool(ki_used),
        language=(language or "nb").strip()[:8] or "nb",
        redacted=scrubbed.redacted,
        created_at=utc_now(),
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
        return row
    except Exception:
        logger.warning("Could not persist anonymous KI question log entry", exc_info=True)
        return None


async def listing(
    db: AsyncSession,
    *,
    surface: KiQuestionSurface | None = None,
    outcome: str | None = None,
    q: str | None = None,
    limit: int = 200,
    now: datetime | None = None,
) -> QuestionSummary:
    """Return newest logged questions plus 7-day / 30-day counts for ``/drift/``."""
    anchor = now or utc_now()
    since_7d = anchor - timedelta(days=7)
    since_30d = anchor - timedelta(days=30)

    total_7d = int(
        await db.scalar(
            select(func.count())
            .select_from(KiQuestionLog)
            .where(KiQuestionLog.created_at >= since_7d)
        )
        or 0
    )
    total_30d = int(
        await db.scalar(
            select(func.count())
            .select_from(KiQuestionLog)
            .where(KiQuestionLog.created_at >= since_30d)
        )
        or 0
    )

    by_surface_rows = (
        await db.execute(
            select(KiQuestionLog.surface, func.count())
            .where(KiQuestionLog.created_at >= since_30d)
            .group_by(KiQuestionLog.surface)
        )
    ).all()
    by_surface = {str(surf): int(cnt) for surf, cnt in by_surface_rows}

    by_outcome_rows = (
        await db.execute(
            select(KiQuestionLog.outcome, func.count())
            .where(
                KiQuestionLog.created_at >= since_30d,
                KiQuestionLog.outcome.is_not(None),
            )
            .group_by(KiQuestionLog.outcome)
        )
    ).all()
    by_outcome = {str(out): int(cnt) for out, cnt in by_outcome_rows if out is not None}

    query = select(KiQuestionLog).order_by(KiQuestionLog.created_at.desc(), KiQuestionLog.id.desc())
    if surface is not None:
        query = query.where(KiQuestionLog.surface == surface.value)
    if outcome is not None and outcome.strip():
        query = query.where(KiQuestionLog.outcome == outcome.strip())
    if q is not None and q.strip():
        needle = q.strip().lower()
        query = query.where(func.lower(KiQuestionLog.question).contains(needle))

    items = list(await db.scalars(query.limit(limit)))
    return QuestionSummary(
        total_7d=total_7d,
        total_30d=total_30d,
        by_surface=by_surface,
        by_outcome=by_outcome,
        items=items,
    )


async def purge(db: AsyncSession, *, retention_days: int, now: datetime | None = None) -> int:
    """Delete anonymous AI questions older than ``retention_days``."""
    cutoff = (now or utc_now()) - timedelta(days=retention_days)
    result = await db.execute(delete(KiQuestionLog).where(KiQuestionLog.created_at < cutoff))
    return int(getattr(result, "rowcount", 0) or 0)
