"""Draft generation, crash-safe automated issuing/delivery, and background sweep."""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.formatting import format_document_date
from myntos.db.session import (
    has_active_tx_locks,
    has_uncommitted_writes,
    release_db_before_io,
    run_uninterruptible,
)
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import (
    FakturaError,
    InvalidRecurringInvoiceError,
    RecurringInvoiceNotFoundError,
)
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    SUPPORTED_CURRENCIES,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInvoice,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import DocumentEmailKind
from myntos.domain.faktura.service._assets import LOGO_UNSET
from myntos.domain.faktura.service.validation import prefetch_norgesbank_rate
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company, Party
from myntos.domain.peppol import service as peppol_service
from myntos.integrations import ademico, norgesbank, peppol_smp
from myntos.storage.base import DocumentStorage

from ._drafts import (
    _advance_template_schedule as _advance_template_schedule,
)
from ._drafts import (
    _create_draft_from_template as _create_draft_from_template,
)
from ._drafts import (
    _TemplateNoLongerDueError as _TemplateNoLongerDueError,
)
from ._drafts import (
    generate_draft as generate_draft,
)
from ._drafts import (
    generate_due_drafts as generate_due_drafts,
)
from .delivery import dispatch_recurring_ehf as _dispatch_recurring_ehf
from .delivery import effective_recipient_email as _effective_recipient_email
from .delivery import plan_delivery_channels as _plan_delivery_channels
from .placeholders import format_skipped_periods_note, render_placeholders
from .sweeper import (
    RecurringSweepSummary as RecurringSweepSummary,
)
from .sweeper import (
    sweep_due_automated as sweep_due_automated,
)
from .sweeper import (
    sweep_regularly as sweep_regularly,
)
from .templates import _require_valid_recurring_id

logger = logging.getLogger(__name__)

_OSLO = ZoneInfo("Europe/Oslo")


@dataclass(frozen=True)
class ExecuteRecurringResult:
    """Outcome of running one recurring invoice template (draft or issued + sent)."""

    document: SalesDocument
    template: RecurringInvoice
    run: RecurringInvoiceRun
    skipped_periods: tuple[date, ...] = ()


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
    on_delivery_planned: Callable[[RecurringInvoice, bool, bool], None] | None = None,
) -> ExecuteRecurringResult:
    """Run one recurring template according to its ``automation_mode``.

    - ``manuell`` / ``auto_utkast``: creates an editable draft and advances schedule.
    - ``auto_send``: validates delivery channels, creates & issues the § 5-1
      invoice, commits the ledger voucher + advanced schedule (crash-safe so a
      downstream network error can never duplicate an invoice), then dispatches
      via EHF and/or EEA document email and records the exact outcome on
      :class:`RecurringInvoiceRun`.

    When ``on_delivery_planned`` is provided for an ``auto_send`` run, it runs
    synchronously right after ``RecurringInvoice FOR UPDATE`` and delivery
    channel resolution with ``(template, send_ehf, send_email)`` so API callers
    can enforce post-lock policy/rate-limit checks without charging email slots
    when ``channel=auto`` resolves to EHF-only.
    """
    _require_valid_recurring_id(recurring_id)
    had_prior_locks = has_active_tx_locks(db)
    # Pre-fetch Norges Bank FX & Peppol SMP lookup OUTSIDE RecurringInvoice FOR UPDATE
    # for auto_send templates so neither issue() nor _plan_delivery_channels() ever runs
    # external HTTP or release_db_before_io while holding the template row lock.
    pre_row = (
        await db.execute(
            select(
                RecurringInvoice.automation_mode,
                RecurringInvoice.currency_code,
                RecurringInvoice.next_issue_date,
                RecurringInvoice.delivery_channel,
                Party.orgnr,
            )
            .outerjoin(Party, Party.id == RecurringInvoice.party_id)
            .where(
                RecurringInvoice.id == recurring_id,
                RecurringInvoice.company_id == company.id,
            )
        )
    ).first()
    prefetched_fx_key: tuple[str, date] | None = None
    prefetched_fx: norgesbank.Rate | None = None
    prefetched_smp_orgnr: str | None = None
    prefetched_can_receive_ehf: bool | None = None
    prefetched_smp_error: peppol_smp.SmpLookupError | None = None
    prefetched_logo: logo_service.LogoImage | object | None = LOGO_UNSET
    if pre_row is not None and pre_row.automation_mode == RecurringAutomationMode.AUTO_SEND.value:
        need_smp = False
        is_test = bool(getattr(company, "is_test", False))
        if (
            not is_test
            and pre_row.delivery_channel != RecurringDeliveryChannel.INGEN.value
            and ademico.is_configured()
            and company.has_orgnr
            and pre_row.orgnr
        ):
            pre_reg = await peppol_service.get_registration(db, company=company)
            need_smp = bool(pre_reg is not None and pre_reg.is_verified)
        pre_currency = (pre_row.currency_code or "NOK").upper()
        if pre_currency != "NOK" and pre_currency in SUPPORTED_CURRENCIES:
            prefetched_fx_key = (pre_currency, pre_row.next_issue_date)
            prefetched_fx = await prefetch_norgesbank_rate(
                db, currency_code=pre_currency, on=pre_row.next_issue_date
            )
        await release_db_before_io(db)
        prefetched_logo = await logo_service.load_logo(storage, company=company)
        if need_smp and pre_row.orgnr:
            prefetched_smp_orgnr = pre_row.orgnr
            try:
                prefetched_can_receive_ehf = await peppol_smp.can_receive(
                    pre_row.orgnr, credit_note=False
                )
            except peppol_smp.SmpLookupError as smp_err:
                prefetched_smp_error = smp_err

    stamp = now or utc_now()
    today_oslo = stamp.astimezone(_OSLO).date()
    template: RecurringInvoice | None = None
    for attempt in range(2):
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
            or template.automation_mode != RecurringAutomationMode.AUTO_SEND.value
        ):
            raise _TemplateNoLongerDueError
        if due_on_or_before is not None and (
            template.next_issue_date > due_on_or_before
            or (
                template.last_attempt_on is not None
                and template.last_attempt_on >= due_on_or_before
            )
        ):
            raise _TemplateNoLongerDueError
        if template.end_date is not None and template.next_issue_date > template.end_date:
            raise InvalidRecurringInvoiceError("sluttdatoen for den faste fakturaen er passert")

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
                raise RecurringInvoiceNotFoundError(
                    "finner ikke kjøreloggen for den faste fakturaen"
                )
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

        # Phase 1: If concurrent edits changed party.orgnr, currency/date, or
        # automation_mode between pre_row and FOR UPDATE, release the read-only
        # lock once to prefetch SMP/FX/logo lock-free, then re-lock and re-check
        # all guards above (including automation_mode and future next_issue_date).
        if (
            attempt == 0
            and not had_prior_locks
            and not db.in_nested_transaction()
            and not has_uncommitted_writes(db)
        ):
            is_test_co = bool(getattr(company, "is_test", False))
            need_smp_retry = False
            if (
                not is_test_co
                and template.delivery_channel != RecurringDeliveryChannel.INGEN.value
                and ademico.is_configured()
                and company.has_orgnr
                and template.party.orgnr
                and prefetched_smp_orgnr != template.party.orgnr
            ):
                reg_check = await peppol_service.get_registration(db, company=company)
                need_smp_retry = bool(reg_check is not None and reg_check.is_verified)
            tpl_currency = template.currency_code or "NOK"
            tpl_issue_date = template.next_issue_date
            need_fx_retry = (
                tpl_currency != "NOK"
                and tpl_currency in SUPPORTED_CURRENCIES
                and prefetched_fx_key != (tpl_currency, tpl_issue_date)
            )
            need_logo_retry = prefetched_logo is LOGO_UNSET and bool(company.logo_storage_key)
            if need_smp_retry or need_fx_retry or need_logo_retry:
                target_orgnr = template.party.orgnr if need_smp_retry else None
                await db.rollback()
                # Refresh both scalar fields and eagerly loaded bank_accounts so
                # downstream create_draft() never hits MissingGreenlet.
                await db.refresh(company)
                await db.refresh(company, attribute_names=["bank_accounts"])
                if need_fx_retry:
                    prefetched_fx_key = (tpl_currency, tpl_issue_date)
                    prefetched_fx = await prefetch_norgesbank_rate(
                        db, currency_code=tpl_currency, on=tpl_issue_date
                    )
                await release_db_before_io(db)
                if prefetched_logo is LOGO_UNSET:
                    prefetched_logo = await logo_service.load_logo(storage, company=company)
                if target_orgnr:
                    prefetched_smp_orgnr = target_orgnr
                    prefetched_can_receive_ehf = None
                    prefetched_smp_error = None
                    try:
                        prefetched_can_receive_ehf = await peppol_smp.can_receive(
                            target_orgnr, credit_note=False
                        )
                    except peppol_smp.SmpLookupError as smp_err:
                        prefetched_smp_error = smp_err
                continue
        break

    assert template is not None  # noqa: S101 - loop always binds or returns/raises

    smp_match = prefetched_smp_orgnr is not None and template.party.orgnr == prefetched_smp_orgnr
    send_ehf, send_email, peppol_setup_required = await _plan_delivery_channels(
        db,
        company=company,
        template=template,
        prefetched_can_receive_ehf=prefetched_can_receive_ehf if smp_match else None,
        prefetched_smp_error=prefetched_smp_error if smp_match else None,
    )
    if on_delivery_planned is not None:
        on_delivery_planned(template, send_ehf, send_email)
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

    uploaded_pdf_keys: list[str] = []
    phase1_committed = False
    try:
        tpl_currency = (template.currency_code or "NOK").upper()
        matched_fx = prefetched_fx if prefetched_fx_key == (tpl_currency, issue_for) else None
        if tpl_currency != "NOK" and matched_fx is None:
            # Fail fast BEFORE creating a draft or calling issue() so
            # lock_draft_with_prefetched_rate never runs a redundant Norges Bank
            # HTTP request while holding RecurringInvoice FOR UPDATE.
            raise InvalidRecurringInvoiceError(
                f"kunne ikke hente valutakurs fra Norges Bank for {tpl_currency} per "
                f"{issue_for.isoformat()}; utsetter kjøringen for nytt forsøk"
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
            prefetched_fx=matched_fx,
            preloaded_logo=prefetched_logo,
            uploaded_keys=uploaded_pdf_keys,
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
        base_summary = (
            "Utstedt uten ekstern utsending" if not (send_ehf or send_email) else "Utstedt"
        )
        run = RecurringInvoiceRun(
            company_id=company.id,
            recurring_invoice_id=template.id,
            sales_document_id=issued.id,
            scheduled_for=issue_for,
            trigger=trigger.value,
            status=RecurringRunStatus.UTSTEDT.value,
            delivery_summary=(
                f"{base_summary} ({skipped_note})"[:255]
                if skipped_note is not None
                else base_summary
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

            async def _commit_phase1() -> None:
                nonlocal phase1_committed
                await db.commit()
                phase1_committed = True

            await run_uninterruptible(_commit_phase1())
    except BaseException:
        if uploaded_pdf_keys and not phase1_committed:
            await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_pdf_keys)
        raise

    if commit_before_delivery:
        template = await db.scalar(
            select(RecurringInvoice)
            .options(selectinload(RecurringInvoice.party), selectinload(RecurringInvoice.project))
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
    delivery_warnings: list[str] = []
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
            # Commit EHF dispatch status & usage writes uninterruptibly before
            # reloading or running email delivery so PeppolTransmission FOR UPDATE
            # is never held across SMTP/HTTP I/O.
            await run_uninterruptible(db.commit())
            reloaded_ehf_tpl = await db.scalar(
                select(RecurringInvoice)
                .options(
                    selectinload(RecurringInvoice.party), selectinload(RecurringInvoice.project)
                )
                .where(
                    RecurringInvoice.id == recurring_id,
                    RecurringInvoice.company_id == company.id,
                )
            )
            reloaded_ehf_run = await db.scalar(
                select(RecurringInvoiceRun).where(
                    RecurringInvoiceRun.id == run_id,
                    RecurringInvoiceRun.company_id == company.id,
                )
            )
            if reloaded_ehf_tpl is not None:
                template = reloaded_ehf_tpl
            if reloaded_ehf_run is not None:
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
            if commit_before_delivery:
                # Commit DocumentEmailLog and any live DocumentShareLink
                # immediately and uninterruptibly so a concurrent template
                # deletion or finalization error can never roll back the
                # customer's portal link or SENDT audit row.
                await run_uninterruptible(db.commit())
            if email_log.status.value == "sendt":
                bcc_warning = (email_log.error_message or "").strip()
                if bcc_warning:
                    delivered_parts.append(f"E-post ({recipient_email})")
                    delivery_warnings.append(bcc_warning)
                elif bcc_email and bcc_email.lower() != recipient_email.lower():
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
            if commit_before_delivery:
                # Recover cleanly if the unexpected error left the DB transaction aborted
                # (e.g. PendingRollbackError) so final run status still persists.
                with contextlib.suppress(Exception):
                    await db.rollback()
                    await db.refresh(company)
                    await db.refresh(company, attribute_names=["bank_accounts"])
                reloaded_tpl = await db.scalar(
                    select(RecurringInvoice)
                    .options(
                        selectinload(RecurringInvoice.party),
                        selectinload(RecurringInvoice.project),
                    )
                    .where(
                        RecurringInvoice.id == recurring_id,
                        RecurringInvoice.company_id == company.id,
                    )
                )
                reloaded_err_run = await db.scalar(
                    select(RecurringInvoiceRun).where(
                        RecurringInvoiceRun.id == run_id,
                        RecurringInvoiceRun.company_id == company.id,
                    )
                )
                if reloaded_tpl is not None:
                    template = reloaded_tpl
                if reloaded_err_run is not None:
                    run = reloaded_err_run
                issued = await faktura_service.get_document(
                    db, company=company, document_pk=issued_id
                )

    finished_at = utc_now()
    last_sent_at: datetime | None = None
    if delivered_parts and not errors:
        final_status = RecurringRunStatus.SENDT
        last_sent_at = finished_at
    elif delivered_parts and errors:
        final_status = RecurringRunStatus.DELVIS_SENDT
        last_sent_at = finished_at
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
    all_notes = [*errors, *delivery_warnings]
    if skipped_note is not None:
        all_notes.append(skipped_note)
    error_text = "; ".join(all_notes)[:500] if all_notes else None
    final_summary = summary_text[:255]

    template_values: dict[str, object] = {
        "last_run_status": final_status.value,
        "last_run_error": error_text,
        "updated_at": finished_at,
    }
    if last_sent_at is not None:
        template_values["last_sent_at"] = last_sent_at

    async def _finalize_delivery() -> None:
        # Core UPDATEs match 0 rows cleanly if the template (and cascade run)
        # was deleted during external EHF/email I/O instead of raising
        # StaleDataError or clobbering concurrent schedule edits.
        await db.execute(
            update(RecurringInvoiceRun)
            .where(
                RecurringInvoiceRun.id == run_id,
                RecurringInvoiceRun.company_id == company.id,
            )
            .values(
                status=final_status.value,
                delivery_summary=final_summary,
                error_message=error_text,
            )
            .execution_options(synchronize_session=False)
        )
        await db.execute(
            update(RecurringInvoice)
            .where(
                RecurringInvoice.id == recurring_id,
                RecurringInvoice.company_id == company.id,
            )
            .values(**template_values)
            .execution_options(synchronize_session=False)
        )
        await db.flush()
        if commit_before_delivery:
            await db.commit()

    await run_uninterruptible(_finalize_delivery())
    # Keep returned ORM objects in sync without dirtying the session.
    set_committed_value(run, "status", final_status.value)
    set_committed_value(run, "delivery_summary", final_summary)
    set_committed_value(run, "error_message", error_text)
    set_committed_value(template, "last_run_status", final_status.value)
    set_committed_value(template, "last_run_error", error_text)
    set_committed_value(template, "updated_at", finished_at)
    if last_sent_at is not None:
        set_committed_value(template, "last_sent_at", last_sent_at)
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
