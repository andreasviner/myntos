"""Draft generation, crash-safe automated issuing/delivery, and background sweep."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.formatting import format_document_date
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import (
    FakturaError,
    InvalidRecurringInvoiceError,
    RecurringInvoiceNotFoundError,
)
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    RecurringAutomationMode,
    RecurringInvoice,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import DocumentEmailKind
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.storage.base import DocumentStorage

from .delivery import dispatch_recurring_ehf as _dispatch_recurring_ehf
from .delivery import effective_recipient_email as _effective_recipient_email
from .delivery import plan_delivery_channels as _plan_delivery_channels
from .placeholders import advance_date, format_skipped_periods_note, render_placeholders
from .preview import expand_template_lines
from .sweeper import (
    RecurringSweepSummary as RecurringSweepSummary,
)
from .sweeper import (
    sweep_due_automated as sweep_due_automated,
)
from .sweeper import (
    sweep_regularly as sweep_regularly,
)
from .templates import parse_lines

logger = logging.getLogger(__name__)

_OSLO = ZoneInfo("Europe/Oslo")


@dataclass(frozen=True)
class ExecuteRecurringResult:
    """Outcome of running one recurring invoice template (draft or issued + sent)."""

    document: SalesDocument
    template: RecurringInvoice
    run: RecurringInvoiceRun
    skipped_periods: tuple[date, ...] = ()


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
        note=note,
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
    template = await db.scalar(
        select(RecurringInvoice)
        .options(selectinload(RecurringInvoice.party))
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
    due_ids = list(
        await db.scalars(
            select(RecurringInvoice.id)
            .where(
                RecurringInvoice.company_id == company.id,
                RecurringInvoice.active.is_(True),
                RecurringInvoice.next_issue_date <= as_of,
            )
            .order_by(RecurringInvoice.next_issue_date, RecurringInvoice.id)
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


async def execute_template(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    recurring_id: int,
    user_id: int | None = None,
    trigger: RecurringRunTrigger = RecurringRunTrigger.MANUELL,
    now: datetime | None = None,
    commit_before_delivery: bool = True,
    due_on_or_before: date | None = None,
    require_automated: bool = False,
    catch_up_missed: bool = False,
) -> ExecuteRecurringResult:
    """Run one recurring template according to its ``automation_mode``.

    - ``manuell`` / ``auto_utkast``: creates an editable draft and advances schedule.
    - ``auto_send``: validates delivery channels, creates & issues the § 5-1
      invoice, commits the ledger voucher + advanced schedule (crash-safe so a
      downstream network error can never duplicate an invoice), then dispatches
      via EHF and/or EEA document email and records the exact outcome on
      :class:`RecurringInvoiceRun`.
    """
    template = await db.scalar(
        select(RecurringInvoice)
        .options(selectinload(RecurringInvoice.party))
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
        or template.automation_mode != RecurringAutomationMode.AUTO_SEND.value
    ):
        raise _TemplateNoLongerDueError
    if due_on_or_before is not None and (
        template.next_issue_date > due_on_or_before
        or (template.last_attempt_on is not None and template.last_attempt_on >= due_on_or_before)
    ):
        raise _TemplateNoLongerDueError
    if template.end_date is not None and template.next_issue_date > template.end_date:
        raise InvalidRecurringInvoiceError("sluttdatoen for den faste fakturaen er passert")

    stamp = now or utc_now()
    today_oslo = stamp.astimezone(_OSLO).date()
    if (
        template.automation_mode == RecurringAutomationMode.AUTO_SEND.value
        and trigger is RecurringRunTrigger.MANUELL
        and due_on_or_before is None
        and template.next_issue_date > today_oslo
    ):
        # Never auto-issue/post a future-dated invoice on manual "Run now":
        # create an editable draft dated today for review and leave the future
        # scheduled ``next_issue_date`` intact so the upcoming period is not lost.
        draft = await _create_draft_from_template(db, template, company, issue_for=today_oslo)
        scheduled_str = format_document_date(template.next_issue_date, "nb")
        summary_text = (
            f"Opprettet fakturautkast i stedet for automatisk utsending fordi neste "
            f"fakturadato ({scheduled_str}) ligger frem i tid"
        )[:255]
        template.last_generated_at = stamp
        template.last_document_id = draft.id
        template.last_run_status = RecurringRunStatus.UTKAST.value
        template.last_run_error = None
        template.updated_at = stamp
        run = RecurringInvoiceRun(
            company_id=company.id,
            recurring_invoice_id=template.id,
            sales_document_id=draft.id,
            scheduled_for=template.next_issue_date,
            trigger=trigger.value,
            status=RecurringRunStatus.UTKAST.value,
            delivery_summary=summary_text,
            error_message=None,
            executed_at=stamp,
        )
        db.add(run)
        await db.flush()
        return ExecuteRecurringResult(
            document=draft,
            template=template,
            run=run,
            skipped_periods=(),
        )

    if template.automation_mode != RecurringAutomationMode.AUTO_SEND.value:
        draft, updated = await generate_draft(
            db,
            company=company,
            recurring_id=recurring_id,
            now=stamp,
            trigger=trigger,
            due_on_or_before=due_on_or_before,
            catch_up_missed=catch_up_missed,
        )
        fetched_run = await db.scalar(
            select(RecurringInvoiceRun)
            .where(
                RecurringInvoiceRun.company_id == company.id,
                RecurringInvoiceRun.recurring_invoice_id == updated.id,
                RecurringInvoiceRun.sales_document_id == draft.id,
            )
            .order_by(RecurringInvoiceRun.id.desc())
        )
        if fetched_run is None:  # pragma: no cover - row was just flushed above
            raise RecurringInvoiceNotFoundError("finner ikke kjøreloggen for den faste fakturaen")
        from .placeholders import parse_skipped_periods_from_text

        return ExecuteRecurringResult(
            document=draft,
            template=updated,
            run=fetched_run,
            skipped_periods=tuple(
                parse_skipped_periods_from_text(
                    fetched_run.error_message, fetched_run.delivery_summary
                )
            ),
        )

    # Phase 1: Pre-check delivery, create draft, issue § 5-1 invoice, advance schedule.
    send_ehf, send_email, peppol_setup_required = await _plan_delivery_channels(
        db, company=company, template=template
    )
    issue_for = template.next_issue_date
    due_for = issue_for + timedelta(days=template.payment_terms_days)
    lang = template.language or DEFAULT_LANGUAGE
    resolved_subject = render_placeholders(
        template.email_subject,
        issue_date=issue_for,
        due_date=due_for,
        interval=template.interval,
        language=lang,
    )
    resolved_message = render_placeholders(
        template.email_message,
        issue_date=issue_for,
        due_date=due_for,
        interval=template.interval,
        language=lang,
    )

    draft = await _create_draft_from_template(db, template, company, issue_for=issue_for)
    issued = await faktura_service.issue(
        db,
        storage,
        company=company,
        document_pk=draft.id,
        user_id=user_id if user_id is not None else template.created_by_user_id,
        today=issue_for,
        now=stamp,
        peppol_setup_required=peppol_setup_required,
    )

    skip_before = (
        due_on_or_before
        if (trigger is RecurringRunTrigger.AUTOMATISK and not catch_up_missed)
        else None
    )
    skipped = _advance_template_schedule(
        template,
        issue_for=issue_for,
        stamp=stamp,
        document_id=issued.id,
        run_status=RecurringRunStatus.UTSTEDT,
        skip_past_before=skip_before,
        attempt_on=due_on_or_before if trigger is RecurringRunTrigger.AUTOMATISK else None,
    )
    skipped_note = format_skipped_periods_note(skipped) if skipped else None
    if skipped_note is not None:
        template.last_run_error = skipped_note[:500]
        logger.warning(
            "Recurring invoice auto_send skipped %d overdue period(s): company_id=%s "
            "template_id=%s skipped=%s",
            len(skipped),
            company.id,
            template.id,
            ",".join(d.isoformat() for d in skipped),
        )
    base_summary = "Utstedt uten ekstern utsending" if not (send_ehf or send_email) else "Utstedt"
    run = RecurringInvoiceRun(
        company_id=company.id,
        recurring_invoice_id=template.id,
        sales_document_id=issued.id,
        scheduled_for=issue_for,
        trigger=trigger.value,
        status=RecurringRunStatus.UTSTEDT.value,
        delivery_summary=(
            f"{base_summary} ({skipped_note})"[:255] if skipped_note is not None else base_summary
        ),
        error_message=skipped_note[:500] if skipped_note is not None else None,
        executed_at=stamp,
    )
    db.add(run)
    await db.flush()
    run_id = run.id
    issued_id = issued.id
    recipient_email = _effective_recipient_email(template)
    bcc_email = (
        (template.bcc_email or "").strip()
        or (getattr(company, "invoice_bcc_email", None) or "").strip()
        or None
    )
    include_share_link = template.include_share_link

    if commit_before_delivery:
        await db.commit()
        template = await db.scalar(
            select(RecurringInvoice)
            .options(selectinload(RecurringInvoice.party))
            .where(RecurringInvoice.id == recurring_id, RecurringInvoice.company_id == company.id)
        )
        if template is None:  # pragma: no cover - row was just committed above
            raise RecurringInvoiceNotFoundError("finner ikke den faste fakturaen")
        reloaded_run = await db.scalar(
            select(RecurringInvoiceRun).where(
                RecurringInvoiceRun.id == run_id,
                RecurringInvoiceRun.company_id == company.id,
            )
        )
        if reloaded_run is None:  # pragma: no cover - row was just committed above
            raise RecurringInvoiceNotFoundError("finner ikke kjøreloggen for den faste fakturaen")
        run = reloaded_run
        issued = await faktura_service.get_document(db, company=company, document_pk=issued_id)

    if not send_ehf and not send_email:
        return ExecuteRecurringResult(
            document=issued,
            template=template,
            run=run,
            skipped_periods=tuple(skipped),
        )

    # Phase 2: External delivery (Peppol EHF and/or EEA document email).
    # Both channels catch unexpected exceptions too so Phase 1's committed
    # invoice and run row always record an accurate final delivery status and
    # never leak a second duplicate failed run row.
    delivery_started = time.monotonic()
    delivered_parts: list[str] = []
    errors: list[str] = []
    ehf_uncertain = False

    if send_ehf:
        ehf_ok, ehf_uncertain, ehf_error = await _dispatch_recurring_ehf(
            db,
            company=company,
            template_id=template.id,
            document_id=issued.id,
            run_id=run.id,
            trigger_value=trigger.value,
            commit_before_delivery=commit_before_delivery,
        )
        if ehf_ok:
            delivered_parts.append("EHF over Peppol")
        if ehf_error is not None:
            errors.append(ehf_error)
        if commit_before_delivery:
            template = await db.scalar(
                select(RecurringInvoice)
                .options(selectinload(RecurringInvoice.party))
                .where(
                    RecurringInvoice.id == recurring_id,
                    RecurringInvoice.company_id == company.id,
                )
            )
            if template is None:  # pragma: no cover
                raise RecurringInvoiceNotFoundError("finner ikke den faste fakturaen")
            reloaded_ehf_run = await db.scalar(
                select(RecurringInvoiceRun).where(
                    RecurringInvoiceRun.id == run_id,
                    RecurringInvoiceRun.company_id == company.id,
                )
            )
            if reloaded_ehf_run is None:  # pragma: no cover
                raise RecurringInvoiceNotFoundError(
                    "finner ikke kjøreloggen for den faste fakturaen"
                )
            run = reloaded_ehf_run
            issued = await faktura_service.get_document(db, company=company, document_pk=issued_id)

    if send_email and recipient_email:
        try:
            email_log, _ = await portal_service.send_company_document_email(
                db,
                storage,
                company=company,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=issued.id,
                recipient_email=recipient_email,
                bcc_email=bcc_email,
                subject=resolved_subject,
                message=resolved_message,
                include_share_link=include_share_link,
                include_pdf=True,
                include_extra_attachments=True,
                sent_by_user_id=user_id if user_id is not None else template.created_by_user_id,
            )
            if email_log.status.value == "sendt":
                if bcc_email and bcc_email.lower() != recipient_email.lower():
                    delivered_parts.append(f"E-post ({recipient_email}, blindkopi til {bcc_email})")
                else:
                    delivered_parts.append(f"E-post ({recipient_email})")
            else:
                detail = (email_log.error_message or "").strip()
                errors.append(
                    f"E-postlevering feilet hos EØS-postleverandør ({detail})"
                    if detail
                    else "E-postlevering feilet hos EØS-postleverandør"
                )
                logger.warning(
                    "Recurring invoice email returned failed status: company_id=%s "
                    "template_id=%s doc_id=%s run_id=%s email_log_id=%s trigger=%s",
                    company.id,
                    template.id,
                    issued.id,
                    run.id,
                    email_log.id,
                    trigger.value,
                )
        except (FakturaError, LedgerError, doc_mail.DocumentMailNotConfiguredError) as error:
            errors.append(f"E-post feilet: {error}")
            logger.error(
                "Recurring invoice email send failed: company_id=%s template_id=%s doc_id=%s "
                "run_id=%s trigger=%s (%s)",
                company.id,
                template.id,
                issued.id,
                run.id,
                trigger.value,
                type(error).__name__,
            )
        except Exception:
            errors.append("E-post feilet av en uventet årsak")
            logger.exception(
                "Unexpected error sending recurring invoice email: company_id=%s template_id=%s "
                "doc_id=%s run_id=%s trigger=%s",
                company.id,
                template.id,
                issued.id,
                run.id,
                trigger.value,
            )

    if delivered_parts and not errors:
        final_status = RecurringRunStatus.SENDT
        template.last_sent_at = utc_now()
    elif delivered_parts and errors:
        final_status = RecurringRunStatus.DELVIS_SENDT
        template.last_sent_at = utc_now()
    elif ehf_uncertain:
        # Distinct from ordinary FEILET: invoice was issued and EHF delivery timed out
        # with unknown outcome; never encourage blind resend.
        final_status = RecurringRunStatus.UTSTEDT
    else:
        final_status = RecurringRunStatus.FEILET

    summary_parts = list(delivered_parts)
    if ehf_uncertain:
        summary_parts.insert(0, "Usikker EHF-levering (tidsavbrudd)")
    summary_text = " + ".join(summary_parts) if summary_parts else "Utstedt, men utsending feilet"
    if skipped_note is not None:
        summary_text = f"{summary_text} ({skipped_note})"
    all_notes = list(errors)
    if skipped_note is not None:
        all_notes.append(skipped_note)
    error_text = "; ".join(all_notes)[:500] if all_notes else None
    run.status = final_status.value
    run.delivery_summary = summary_text[:255]
    run.error_message = error_text
    template.last_run_status = final_status.value
    template.last_run_error = error_text
    template.updated_at = utc_now()
    await db.flush()
    if commit_before_delivery:
        await db.commit()
    delivery_ms = round((time.monotonic() - delivery_started) * 1000)
    logger.info(
        "Recurring invoice delivery finished: company_id=%s template_id=%s doc_id=%s "
        "run_id=%s trigger=%s status=%s send_ehf=%s send_email=%s duration_ms=%d",
        company.id,
        template.id,
        issued.id,
        run.id,
        trigger.value,
        final_status.value,
        send_ehf,
        send_email,
        delivery_ms,
    )
    return ExecuteRecurringResult(
        document=issued,
        template=template,
        run=run,
        skipped_periods=tuple(skipped),
    )
