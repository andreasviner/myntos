"""Draft generation and schedule advancement for recurring invoice templates.

Split out of :mod:`myntos.domain.faktura.recurring.runner` to keep the runner
under the modularity limit. All symbols remain re-exported from
:mod:`myntos.domain.faktura.recurring.runner`.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import (
    InvalidRecurringInvoiceError,
    RecurringInvoiceNotFoundError,
)
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    MAX_INVOICE_NOTE_LENGTH,
    RecurringAutomationMode,
    RecurringInvoice,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
    SalesDocument,
)
from myntos.domain.ledger.models import Company

from .placeholders import advance_date, format_skipped_periods_note, render_placeholders
from .preview import expand_template_lines
from .templates import _require_valid_recurring_id, parse_lines

# Keep the original logger name so existing structured log rules and tests match.
logger = logging.getLogger("myntos.domain.faktura.recurring.runner")


async def _create_draft_from_template(
    db: AsyncSession,
    template: RecurringInvoice,
    company: Company,
    *,
    issue_for: date,
) -> SalesDocument:
    """Create a draft invoice from ``template`` with expanded date placeholders."""
    due_for = issue_for + timedelta(days=template.payment_terms_days)
    lang = template.language or DEFAULT_LANGUAGE
    parsed_lines = expand_template_lines(
        parse_lines(template.lines_json),
        issue_date=issue_for,
        due_date=due_for,
        interval=template.interval,
        language=lang,
    )
    buyer_ref = render_placeholders(
        template.buyer_reference,
        issue_date=issue_for,
        due_date=due_for,
        interval=template.interval,
        language=lang,
    )
    order_ref = render_placeholders(
        template.order_reference,
        issue_date=issue_for,
        due_date=due_for,
        interval=template.interval,
        language=lang,
    )
    note = render_placeholders(
        template.note,
        issue_date=issue_for,
        due_date=due_for,
        interval=template.interval,
        language=lang,
    )
    return await faktura_service.create_draft(
        db,
        company=company,
        party_pk=template.party_id,
        buyer_is_business=template.buyer_is_business,
        issue_date=issue_for,
        delivery_date=issue_for,
        delivery_place=template.delivery_place or company.city,
        due_date=due_for,
        currency_code=template.currency_code or "NOK",
        bank_account_pk=template.bank_account_id,
        payment_reference_auto=template.payment_reference_auto,
        buyer_reference=buyer_ref[:128] if buyer_ref else None,
        order_reference=order_ref[:128] if order_ref else None,
        project_reference=template.project_reference,
        project_id=template.project_id,
        dimension_value_ids=template.get_dimension_value_ids(),
        require_active_project=False,
        note=note[:MAX_INVOICE_NOTE_LENGTH] if note else None,
        reverse_charge=template.reverse_charge,
        document_discount_rate=template.document_discount_rate,
        document_discount_amount=template.document_discount_amount,
        language=lang,
        pdf_style=template.pdf_style,
        lines=parsed_lines,
        today=issue_for,
    )


def _advance_template_schedule(
    template: RecurringInvoice,
    *,
    issue_for: date,
    stamp: datetime,
    document_id: int,
    run_status: RecurringRunStatus,
    skip_past_before: date | None = None,
    attempt_on: date | None = None,
) -> list[date]:
    """Advance ``next_issue_date`` using ``anchor_day`` and return any skipped overdue dates.

    When ``skip_past_before`` is provided (automated background sweeps with
    ``catch_up_missed=False``), ensures ``next_issue_date`` advances strictly
    past ``skip_past_before`` and stamps ``last_attempt_on = attempt_on`` so a
    stale/paused template never blasts back-dated invoices across repeated
    sweeps. Every skipped overdue date is returned so the caller records it on
    :class:`RecurringInvoiceRun` and logs a warning instead of silently dropping
    periods.
    """
    effective_anchor = template.anchor_day or issue_for.day
    if template.anchor_day is None:
        template.anchor_day = effective_anchor
    next_date = advance_date(issue_for, template.interval, anchor_day=effective_anchor)
    skipped: list[date] = []
    if skip_past_before is not None:
        while next_date <= skip_past_before:
            if template.end_date is not None and next_date > template.end_date:
                break
            skipped.append(next_date)
            stepped = advance_date(next_date, template.interval, anchor_day=effective_anchor)
            if stepped <= next_date:
                break
            next_date = stepped
    template.next_issue_date = next_date
    template.last_generated_at = stamp
    template.last_document_id = document_id
    template.last_run_status = run_status.value
    template.last_run_error = None
    template.last_attempt_on = attempt_on
    template.failure_count = 0
    template.updated_at = stamp
    if template.end_date is not None and next_date > template.end_date:
        template.active = False
    return skipped


class _TemplateNoLongerDueError(Exception):
    """Internal signal when a template was already advanced or changed before the row lock."""


async def generate_draft(
    db: AsyncSession,
    *,
    company: Company,
    recurring_id: int,
    now: datetime | None = None,
    trigger: RecurringRunTrigger = RecurringRunTrigger.MANUELL,
    due_on_or_before: date | None = None,
    require_automated: bool = False,
    catch_up_missed: bool = False,
) -> tuple[SalesDocument, RecurringInvoice]:
    """Create a normal draft invoice from ``recurring_id`` and advance its schedule.

    Never issues or sends over Peppol: the generated document is always an
    editable ``utkast`` for human review before issue.
    """
    _require_valid_recurring_id(recurring_id)
    template = await db.scalar(
        select(RecurringInvoice)
        .options(selectinload(RecurringInvoice.party), selectinload(RecurringInvoice.project))
        .where(RecurringInvoice.id == recurring_id, RecurringInvoice.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if template is None:
        raise RecurringInvoiceNotFoundError("finner ikke den faste fakturaen")
    if not template.active:
        if require_automated:
            raise _TemplateNoLongerDueError
        raise InvalidRecurringInvoiceError("den faste fakturaen er deaktivert")
    if require_automated and (
        getattr(company, "is_test", False)
        or template.automation_mode != RecurringAutomationMode.AUTO_UTKAST.value
    ):
        raise _TemplateNoLongerDueError
    if due_on_or_before is not None and (
        template.next_issue_date > due_on_or_before
        or (template.last_attempt_on is not None and template.last_attempt_on >= due_on_or_before)
    ):
        raise _TemplateNoLongerDueError
    if template.end_date is not None and template.next_issue_date > template.end_date:
        raise InvalidRecurringInvoiceError("sluttdatoen for den faste fakturaen er passert")

    issue_for = template.next_issue_date
    draft = await _create_draft_from_template(db, template, company, issue_for=issue_for)

    stamp = now or utc_now()
    skip_before = (
        due_on_or_before
        if (trigger is RecurringRunTrigger.AUTOMATISK and not catch_up_missed)
        else None
    )
    skipped = _advance_template_schedule(
        template,
        issue_for=issue_for,
        stamp=stamp,
        document_id=draft.id,
        run_status=RecurringRunStatus.UTKAST,
        skip_past_before=skip_before,
        attempt_on=due_on_or_before if trigger is RecurringRunTrigger.AUTOMATISK else None,
    )
    skipped_note = format_skipped_periods_note(skipped) if skipped else None
    if skipped_note is not None:
        template.last_run_error = skipped_note[:500]
        logger.warning(
            "Recurring invoice draft skipped %d overdue period(s): company_id=%s "
            "template_id=%s skipped=%s",
            len(skipped),
            company.id,
            template.id,
            ",".join(d.isoformat() for d in skipped),
        )
    summary_text = (
        f"Opprettet fakturautkast ({skipped_note})"[:255]
        if skipped_note is not None
        else "Opprettet fakturautkast"
    )
    run = RecurringInvoiceRun(
        company_id=company.id,
        recurring_invoice_id=template.id,
        sales_document_id=draft.id,
        scheduled_for=issue_for,
        trigger=trigger.value,
        status=RecurringRunStatus.UTKAST.value,
        delivery_summary=summary_text,
        error_message=skipped_note[:500] if skipped_note is not None else None,
        executed_at=stamp,
    )
    db.add(run)
    await db.flush()
    return draft, template


async def generate_due_drafts(
    db: AsyncSession,
    *,
    company: Company,
    today: date | None = None,
    now: datetime | None = None,
    exclude_auto_send: bool = False,
    excluded_template_ids: frozenset[int] = frozenset(),
) -> list[tuple[SalesDocument, RecurringInvoice]]:
    """Create one draft per active template in ``company`` due on or before ``today``."""
    as_of = today or faktura_payments.today_in_norway()
    # Lock due templates in ascending ID order so concurrent update_party
    # (which locks RecurringInvoice.id.asc()) cannot deadlock AB-BA.
    due_ids = list(
        await db.scalars(
            select(RecurringInvoice.id)
            .where(
                RecurringInvoice.company_id == company.id,
                RecurringInvoice.active.is_(True),
                RecurringInvoice.next_issue_date <= as_of,
            )
            .order_by(RecurringInvoice.id.asc())
        )
    )
    results: list[tuple[SalesDocument, RecurringInvoice]] = []
    for template_id in due_ids:
        if template_id in excluded_template_ids:
            continue
        template = await db.scalar(
            select(RecurringInvoice)
            .where(RecurringInvoice.id == template_id, RecurringInvoice.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if template is None or not template.active or template.next_issue_date > as_of:
            continue
        if (
            exclude_auto_send
            and template.automation_mode == RecurringAutomationMode.AUTO_SEND.value
        ):
            continue
        if template.end_date is not None and template.next_issue_date > template.end_date:
            template.active = False
            await db.flush()
            continue
        results.append(await generate_draft(db, company=company, recurring_id=template_id, now=now))
    return results
