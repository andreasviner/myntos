"""Background sweeper for due automated recurring invoices.

Split out of :mod:`myntos.domain.faktura.recurring.runner` to keep the runner
focused on single-template execution while re-exporting public entry points
from both :mod:`runner` and :mod:`myntos.domain.faktura.recurring`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.schedule import seconds_until_aligned_tick
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.errors import FakturaError
from myntos.domain.faktura.models import (
    RecurringAutomationMode,
    RecurringInvoice,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
)
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.domain.peppol.errors import PeppolError
from myntos.integrations import ademico
from myntos.storage.base import DocumentStorage

# Preserve the runner logger namespace so existing log filters and tests keep matching.
logger = logging.getLogger("myntos.domain.faktura.recurring.runner")

_OSLO = ZoneInfo("Europe/Oslo")
_FIRST_SWEEP_DELAY_SECONDS = 90
_EARLIEST_OSLO_HOUR = 7
# Minimum 5-minute floor to preserve Neon scale-to-zero even if env is misconfigured.
_MIN_SWEEP_INTERVAL_SECONDS = 300


@dataclass(frozen=True)
class RecurringSweepSummary:
    """Counts from one background sweep across companies (zero PII)."""

    drafts_created: int = 0
    invoices_sent: int = 0
    invoices_issued: int = 0
    uncertain: int = 0
    failed: int = 0
    skipped_periods: int = 0


async def _record_failed_attempt(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: int,
    template_id: int,
    scheduled_for: date,
    as_of: date,
    stamp: datetime,
    error_message: str,
) -> None:
    """Persist a failed run audit row and daily backoff marker in a clean session."""
    try:
        async with sessions() as db:
            template = await db.scalar(
                select(RecurringInvoice)
                .where(
                    RecurringInvoice.id == template_id,
                    RecurringInvoice.company_id == company_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if template is None or template.next_issue_date != scheduled_for:
                # Template was deleted or already advanced concurrently; do not
                # overwrite a newer successful run status with a stale failure.
                return
            template.last_run_status = RecurringRunStatus.FEILET.value
            template.last_run_error = error_message[:500]
            template.last_attempt_on = as_of
            template.failure_count = (template.failure_count or 0) + 1
            template.updated_at = stamp
            db.add(
                RecurringInvoiceRun(
                    company_id=company_id,
                    recurring_invoice_id=template.id,
                    sales_document_id=None,
                    scheduled_for=scheduled_for,
                    trigger=RecurringRunTrigger.AUTOMATISK.value,
                    status=RecurringRunStatus.FEILET.value,
                    error_message=error_message[:500],
                    executed_at=stamp,
                )
            )
            await db.commit()
    except Exception:
        logger.exception(
            "Could not record failed recurring attempt: company_id=%s template_id=%s",
            company_id,
            template_id,
        )


async def sweep_due_automated(
    sessions: async_sessionmaker[AsyncSession],
    storage_factory: Callable[[], DocumentStorage],
    *,
    today: date | None = None,
    now: datetime | None = None,
    catch_up_missed: bool = False,
) -> RecurringSweepSummary:
    """Process all active automated recurring templates due on or before ``today``.

    Each template runs in its own isolated database session so a failure in one
    company (such as a locked period or missing bank account) never aborts
    other companies. Failed pre-issue templates record ``last_attempt_on = today``
    so the background loop retries at most once per Norwegian calendar day.
    """
    from .runner import _TemplateNoLongerDueError, execute_template, generate_draft

    as_of = today or faktura_payments.today_in_norway()
    stamp = now or utc_now()

    async with sessions() as db:
        rows = (
            await db.execute(
                select(
                    RecurringInvoice.id,
                    RecurringInvoice.company_id,
                    RecurringInvoice.automation_mode,
                    RecurringInvoice.next_issue_date,
                )
                .join(Company, Company.id == RecurringInvoice.company_id)
                .where(
                    Company.closed_at.is_(None),
                    Company.is_test.is_(False),
                    RecurringInvoice.active.is_(True),
                    RecurringInvoice.automation_mode.in_(
                        (
                            RecurringAutomationMode.AUTO_UTKAST.value,
                            RecurringAutomationMode.AUTO_SEND.value,
                        )
                    ),
                    RecurringInvoice.next_issue_date <= as_of,
                    or_(
                        RecurringInvoice.last_attempt_on.is_(None),
                        RecurringInvoice.last_attempt_on < as_of,
                    ),
                )
                .order_by(RecurringInvoice.next_issue_date, RecurringInvoice.id)
            )
        ).all()

    if not rows:
        return RecurringSweepSummary()

    # Only construct storage when an auto_send template actually needs to archive PDFs.
    storage: DocumentStorage | None = None
    if any(mode == RecurringAutomationMode.AUTO_SEND.value for _, _, mode, _ in rows):
        storage = storage_factory()

    drafts_created = 0
    invoices_sent = 0
    invoices_issued = 0
    uncertain = 0
    failed = 0
    skipped_periods_total = 0

    for template_id, company_id, mode, scheduled_for in rows:
        try:
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == company_id, Company.closed_at.is_(None))
                )
                if company is None:
                    continue
                if mode == RecurringAutomationMode.AUTO_UTKAST.value:
                    draft, _ = await generate_draft(
                        db,
                        company=company,
                        recurring_id=template_id,
                        now=stamp,
                        trigger=RecurringRunTrigger.AUTOMATISK,
                        due_on_or_before=as_of,
                        require_automated=True,
                        catch_up_missed=catch_up_missed,
                    )
                    run_row = await db.scalar(
                        select(RecurringInvoiceRun)
                        .where(
                            RecurringInvoiceRun.company_id == company.id,
                            RecurringInvoiceRun.recurring_invoice_id == template_id,
                            RecurringInvoiceRun.sales_document_id == draft.id,
                        )
                        .order_by(RecurringInvoiceRun.id.desc())
                    )
                    if run_row is not None:
                        from .placeholders import parse_skipped_periods_from_text

                        skipped_periods_total += len(
                            parse_skipped_periods_from_text(
                                run_row.error_message, run_row.delivery_summary
                            )
                        )
                    await db.commit()
                    drafts_created += 1
                else:
                    if storage is None:  # pragma: no cover - created above for auto_send
                        storage = storage_factory()
                    result = await execute_template(
                        db,
                        storage,
                        company=company,
                        recurring_id=template_id,
                        trigger=RecurringRunTrigger.AUTOMATISK,
                        now=stamp,
                        commit_before_delivery=True,
                        due_on_or_before=as_of,
                        require_automated=True,
                        catch_up_missed=catch_up_missed,
                    )
                    skipped_periods_total += len(result.skipped_periods)
                    if result.run.status in {
                        RecurringRunStatus.SENDT.value,
                        RecurringRunStatus.DELVIS_SENDT.value,
                    }:
                        invoices_sent += 1
                    elif result.run.status == RecurringRunStatus.UTSTEDT.value:
                        summary_lower = (result.run.delivery_summary or "").lower()
                        if "tidsavbrudd" in summary_lower or "usikker" in summary_lower:
                            uncertain += 1
                        else:
                            invoices_issued += 1
                    else:
                        failed += 1
        except _TemplateNoLongerDueError:
            # Concurrently advanced, paused, or switched away from automated mode.
            continue
        except (
            FakturaError,
            LedgerError,
            PeppolError,
            ademico.AdemicoError,
            doc_mail.DocumentMailNotConfiguredError,
        ) as error:
            failed += 1
            reason = str(error)[:500] or type(error).__name__
            logger.warning(
                "Automated recurring invoice failed: company_id=%s template_id=%s (%s)",
                company_id,
                template_id,
                type(error).__name__,
            )
            await _record_failed_attempt(
                sessions,
                company_id=company_id,
                template_id=template_id,
                scheduled_for=scheduled_for,
                as_of=as_of,
                stamp=stamp,
                error_message=reason,
            )
        except Exception:
            failed += 1
            logger.exception(
                "Unexpected error during automated recurring invoice: company_id=%s template_id=%s",
                company_id,
                template_id,
            )
            await _record_failed_attempt(
                sessions,
                company_id=company_id,
                template_id=template_id,
                scheduled_for=scheduled_for,
                as_of=as_of,
                stamp=stamp,
                error_message=(
                    "Uventet feil ved automatisk kjøring. Prøv igjen eller kontroller malen."
                ),
            )

    return RecurringSweepSummary(
        drafts_created=drafts_created,
        invoices_sent=invoices_sent,
        invoices_issued=invoices_issued,
        uncertain=uncertain,
        failed=failed,
        skipped_periods=skipped_periods_total,
    )


async def sweep_regularly(
    sessions: Callable[[], async_sessionmaker[AsyncSession]],
    storage_factory: Callable[[], DocumentStorage],
) -> None:
    """Background loop executing due automated recurring invoices during daytime Oslo hours."""
    initial_interval = get_settings().recurring_invoice_sweep_interval_seconds
    if initial_interval <= 0:
        return
    logger.info(
        "Recurring invoice background sweeper enabled: interval_s=%d earliest_oslo_hour=%d",
        max(_MIN_SWEEP_INTERVAL_SECONDS, int(initial_interval)),
        _EARLIEST_OSLO_HOUR,
    )
    await asyncio.sleep(_FIRST_SWEEP_DELAY_SECONDS)
    while True:
        interval = get_settings().recurring_invoice_sweep_interval_seconds
        if interval <= 0:
            return
        try:
            now_oslo = utc_now().astimezone(_OSLO)
            if now_oslo.hour >= _EARLIEST_OSLO_HOUR:
                sweep_started = time.monotonic()
                summary = await sweep_due_automated(
                    sessions(),
                    storage_factory,
                    today=now_oslo.date(),
                )
                sweep_ms = round((time.monotonic() - sweep_started) * 1000)
                if summary.failed or summary.uncertain:
                    logger.warning(
                        "Recurring invoice sweep finished with issues: "
                        "drafts=%d sent=%d issued=%d uncertain=%d failed=%d duration_ms=%d",
                        summary.drafts_created,
                        summary.invoices_sent,
                        summary.invoices_issued,
                        summary.uncertain,
                        summary.failed,
                        sweep_ms,
                    )
                elif summary.drafts_created or summary.invoices_sent or summary.invoices_issued:
                    logger.info(
                        "Recurring invoice sweep finished: "
                        "drafts=%d sent=%d issued=%d uncertain=%d failed=%d duration_ms=%d",
                        summary.drafts_created,
                        summary.invoices_sent,
                        summary.invoices_issued,
                        summary.uncertain,
                        summary.failed,
                        sweep_ms,
                    )
        except Exception:
            logger.exception("Recurring invoice background sweep failed")
        await asyncio.sleep(
            seconds_until_aligned_tick(max(_MIN_SWEEP_INTERVAL_SECONDS, int(interval)))
        )
