"""Background scheduling for automatic KI analysis of Mottatt documents.

Never runs on quarantined Søppelpost (``status == "spam"``) and never imports
proprietary KI modules directly; dispatches through :func:`myntos.ext.analyze_mottak_document`.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Literal, cast

from fastapi import BackgroundTasks, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.domain.ledger.models import Company
from myntos.domain.mottak.errors import MailDocumentInvalidError
from myntos.domain.mottak.models import CompanyInboxAddress
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

AutoAnalyzeLevel = Literal["free", "medium", "thinking", "ultra"]
VALID_AUTO_ANALYZE_LEVELS: frozenset[str] = frozenset({"free", "medium", "thinking", "ultra"})

# Cap concurrent background Mottatt analyses across overlapping upload/webhook
# bursts so rapid sequential POST .../mottak/last-opp calls (or forwarded email
# storms) queue gently in-process instead of saturating local GPU inference or
# holding idle DB connections.
_AUTO_ANALYSIS_CONCURRENCY = 2


class _LoopAutoAnalysisLimiter:
    """Per-event-loop global semaphore and per-company serialization locks."""

    def __init__(self, concurrency: int) -> None:
        self.global_slots = asyncio.Semaphore(max(1, concurrency))
        self.company_locks: weakref.WeakValueDictionary[int, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

    def lock_for(self, company_id: int) -> asyncio.Lock:
        lock = self.company_locks.get(company_id)
        if lock is None:
            lock = asyncio.Lock()
            self.company_locks[company_id] = lock
        return lock


_loop_limiters: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopAutoAnalysisLimiter] = (
    weakref.WeakKeyDictionary()
)


def _limiter() -> _LoopAutoAnalysisLimiter:
    loop = asyncio.get_running_loop()
    found = _loop_limiters.get(loop)
    if found is None:
        found = _LoopAutoAnalysisLimiter(_AUTO_ANALYSIS_CONCURRENCY)
        _loop_limiters[loop] = found
    return found


@asynccontextmanager
async def _auto_analysis_slot(company_id: int) -> AsyncIterator[None]:
    """Serialize background auto-analysis per company and bound global fan-out.

    Acquires ``company_lock`` before ``global_slots`` in a strict total order so
    a single company's rapid upload burst cannot occupy every global slot or
    deadlock, and callers wait before opening a database session.
    """
    limiter = _limiter()
    company_lock = limiter.lock_for(company_id)
    async with company_lock, limiter.global_slots:
        yield


def normalise_auto_analyze_level(raw: str | None) -> AutoAnalyzeLevel:
    """Validate and normalise ``auto_analyze_level`` for inbox settings."""
    cleaned = (raw or "free").strip().lower()
    if cleaned not in VALID_AUTO_ANALYZE_LEVELS:
        raise MailDocumentInvalidError(
            "ugyldig KI-nivå for automatisk analyse. "
            "Gyldige valg er free, medium, thinking eller ultra"
        )
    return cast(AutoAnalyzeLevel, cleaned)


async def _run_auto_analysis_batch(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage,
    *,
    company_id: int,
    mail_ids: tuple[int, ...],
) -> None:
    """Analyse freshly received Mottatt ``ny`` documents sequentially in background sessions."""
    for mail_id in mail_ids:
        try:
            async with _auto_analysis_slot(company_id), sessions() as db:
                changed = await ext.analyze_mottak_document(
                    db,
                    storage,
                    company_id=company_id,
                    mail_id=mail_id,
                )
                if changed:
                    await db.commit()
        except Exception:
            logger.warning(
                "Automatic Mottatt KI analysis failed for company %s mail %s",
                company_id,
                mail_id,
                exc_info=True,
            )


async def schedule_mottak_auto_analysis(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    company_id: int,
    mail_ids: Sequence[int],
) -> None:
    """Commit and queue background KI analysis when enabled for ``company_id``."""
    ids = tuple(int(mid) for mid in mail_ids if mid)
    if not ids or not ext.has_ki_plugin():
        return

    company = await db.scalar(
        select(Company).where(Company.id == company_id, Company.closed_at.is_(None))
    )
    if company is None or not company.ki_enabled or getattr(company, "is_test", False):
        return
    inbox = await db.scalar(
        select(CompanyInboxAddress).where(CompanyInboxAddress.company_id == company_id)
    )
    if inbox is not None and not inbox.auto_analyze_enabled:
        return

    # Commit first so FastAPI BackgroundTasks sees the newly persisted rows immediately.
    await db.commit()

    from myntos.api.deps import get_document_storage
    from myntos.api.v1.saft_innlesing import get_import_sessions

    sessions_provider = request.app.dependency_overrides.get(
        get_import_sessions, get_import_sessions
    )
    storage_provider = request.app.dependency_overrides.get(
        get_document_storage, get_document_storage
    )
    background.add_task(
        _run_auto_analysis_batch,
        sessions_provider(),
        storage_provider(),
        company_id=company_id,
        mail_ids=ids,
    )
