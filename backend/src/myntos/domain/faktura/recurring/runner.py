"""Draft generation, crash-safe automated issuing/delivery, and background sweep."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.mail_guard import non_deliverable_reason
from myntos.core.schedule import seconds_until_aligned_tick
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
    RecurringDeliveryChannel,
    RecurringInvoice,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import DocumentEmailKind
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import PeppolError
from myntos.domain.peppol.models import TransmissionStatus
from myntos.integrations import ademico, peppol_smp
from myntos.storage.base import DocumentStorage

from .placeholders import advance_date, render_placeholders
from .preview import expand_template_lines
from .templates import parse_lines

logger = logging.getLogger(__name__)

_OSLO = ZoneInfo("Europe/Oslo")
_FIRST_SWEEP_DELAY_SECONDS = 90
_EARLIEST_OSLO_HOUR = 7


@dataclass(frozen=True)
class ExecuteRecurringResult:
    """Outcome of running one recurring invoice template (draft or issued + sent)."""

    document: SalesDocument
    template: RecurringInvoice
    run: RecurringInvoiceRun


@dataclass(frozen=True)
class RecurringSweepSummary:
    """Counts from one background sweep across companies (zero PII)."""

    drafts_created: int = 0
    invoices_sent: int = 0
    invoices_issued: int = 0
    failed: int = 0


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
) -> None:
    """Advance ``next_issue_date`` and clear any previous failure markers."""
    next_date = advance_date(issue_for, template.interval)
    template.next_issue_date = next_date
    template.last_generated_at = stamp
    template.last_document_id = document_id
    template.last_run_status = run_status.value
    template.last_run_error = None
    template.last_attempt_on = None
    template.failure_count = 0
    template.updated_at = stamp
    if template.end_date is not None and next_date > template.end_date:
        template.active = False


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
    _advance_template_schedule(
        template,
        issue_for=issue_for,
        stamp=stamp,
        document_id=draft.id,
        run_status=RecurringRunStatus.UTKAST,
    )
    run = RecurringInvoiceRun(
        company_id=company.id,
        recurring_invoice_id=template.id,
        sales_document_id=draft.id,
        scheduled_for=issue_for,
        trigger=trigger.value,
        status=RecurringRunStatus.UTKAST.value,
        delivery_summary="Opprettet fakturautkast",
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


async def _plan_delivery_channels(
    db: AsyncSession,
    *,
    company: Company,
    template: RecurringInvoice,
) -> tuple[bool, bool, bool]:
    """Validate delivery preconditions BEFORE issuing so failed preconditions never spend a number.

    Returns ``(send_ehf, send_email, peppol_setup_required)``.
    """
    channel = template.delivery_channel
    is_test = bool(getattr(company, "is_test", False))
    peppol_configured = ademico.is_configured() and not is_test
    registration = (
        await peppol_service.get_registration(db, company=company)
        if company.has_orgnr and not is_test
        else None
    )
    company_peppol_verified = bool(registration is not None and registration.is_verified)
    peppol_setup_required = bool(
        not is_test and company.has_orgnr and peppol_configured and not company_peppol_verified
    )

    if is_test or channel == RecurringDeliveryChannel.INGEN.value:
        return False, False, peppol_setup_required

    buyer_orgnr = template.party.orgnr
    buyer_can_receive_ehf = False
    if peppol_configured and company_peppol_verified and buyer_orgnr:
        try:
            buyer_can_receive_ehf = await peppol_smp.can_receive(buyer_orgnr, credit_note=False)
        except peppol_smp.SmpLookupError as error:
            if channel in {
                RecurringDeliveryChannel.EHF.value,
                RecurringDeliveryChannel.EHF_OG_EPOST.value,
            }:
                raise InvalidRecurringInvoiceError(
                    "kunne ikke slå opp kundens EHF-mottak i Peppol akkurat nå"
                ) from error
            buyer_can_receive_ehf = False

    eea_mail_ready = doc_mail.is_eea_doc_mail_configured() and bool(template.recipient_email)

    if channel == RecurringDeliveryChannel.EHF.value:
        if not peppol_configured:
            raise InvalidRecurringInvoiceError("Peppol-tilgangspunkt er ikke konfigurert")
        if not company_peppol_verified:
            raise InvalidRecurringInvoiceError(
                "selskapet må aktivere e-faktura (EHF) før automatisk EHF-sending"
            )
        if not buyer_orgnr or not buyer_can_receive_ehf:
            raise InvalidRecurringInvoiceError("kunden kan ikke motta EHF over Peppol")
        return True, False, peppol_setup_required

    def _validate_planned_email_addresses() -> None:
        if not template.recipient_email:
            return
        check_deliverability = get_settings().environment == "production"
        try:
            clean_to = doc_mail._validate_email_address(template.recipient_email)
        except Exception as err:
            raise InvalidRecurringInvoiceError(str(err)) from err
        if check_deliverability:
            to_problem = non_deliverable_reason(clean_to)
            if to_problem is not None:
                raise InvalidRecurringInvoiceError(
                    f"mottakerens e-postadresse kan ikke sendes til ({to_problem})"
                )
        effective_bcc = (
            (template.bcc_email or "").strip()
            or (getattr(company, "invoice_bcc_email", None) or "").strip()
            or None
        )
        if effective_bcc:
            try:
                clean_bcc = doc_mail._validate_email_address(
                    effective_bcc, field_label="blindkopi-adressen"
                )
            except Exception as err:
                raise InvalidRecurringInvoiceError(str(err)) from err
            if check_deliverability:
                bcc_problem = non_deliverable_reason(clean_bcc)
                if bcc_problem is not None:
                    raise InvalidRecurringInvoiceError(
                        f"blindkopi-adressen kan ikke sendes til ({bcc_problem})"
                    )
        raw_reply_to = (getattr(company, "email", None) or "").strip()
        if raw_reply_to:
            try:
                doc_mail._validate_email_address(raw_reply_to, field_label="svaradressen")
            except Exception as err:
                raise InvalidRecurringInvoiceError(str(err)) from err

    if channel == RecurringDeliveryChannel.EPOST.value:
        if not template.recipient_email:
            raise InvalidRecurringInvoiceError("mottakerens e-postadresse mangler på malen")
        if not doc_mail.is_eea_doc_mail_configured():
            raise InvalidRecurringInvoiceError(
                "EØS-dokument-e-post er ikke konfigurert på denne installasjonen"
            )
        _validate_planned_email_addresses()
        return False, True, peppol_setup_required

    if channel == RecurringDeliveryChannel.EHF_OG_EPOST.value:
        if not peppol_configured or not company_peppol_verified:
            raise InvalidRecurringInvoiceError(
                "selskapet må aktivere e-faktura (EHF) før automatisk EHF-sending"
            )
        if not buyer_orgnr or not buyer_can_receive_ehf:
            raise InvalidRecurringInvoiceError("kunden kan ikke motta EHF over Peppol")
        if not template.recipient_email:
            raise InvalidRecurringInvoiceError("mottakerens e-postadresse mangler på malen")
        if not doc_mail.is_eea_doc_mail_configured():
            raise InvalidRecurringInvoiceError(
                "EØS-dokument-e-post er ikke konfigurert på denne installasjonen"
            )
        _validate_planned_email_addresses()
        return True, True, peppol_setup_required

    # Default: AUTO — prefer EHF over Peppol, fall back to EEA email PDF.
    if buyer_can_receive_ehf:
        return True, False, peppol_setup_required
    if eea_mail_ready:
        _validate_planned_email_addresses()
        return False, True, peppol_setup_required
    if buyer_orgnr and peppol_configured and not company_peppol_verified:
        raise InvalidRecurringInvoiceError(
            "selskapet må aktivere e-faktura (EHF) før automatisk utsending"
        )
    if not template.recipient_email:
        raise InvalidRecurringInvoiceError(
            "kunden kan ikke motta EHF og malen mangler e-postadresse for automatisk utsending"
        )
    raise InvalidRecurringInvoiceError(
        "EØS-dokument-e-post er ikke konfigurert og kunden kan ikke motta EHF"
    )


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
    if template.automation_mode != RecurringAutomationMode.AUTO_SEND.value:
        draft, updated = await generate_draft(
            db,
            company=company,
            recurring_id=recurring_id,
            now=stamp,
            trigger=trigger,
        )
        run = await db.scalar(
            select(RecurringInvoiceRun)
            .where(
                RecurringInvoiceRun.company_id == company.id,
                RecurringInvoiceRun.recurring_invoice_id == updated.id,
                RecurringInvoiceRun.sales_document_id == draft.id,
            )
            .order_by(RecurringInvoiceRun.id.desc())
        )
        if run is None:  # pragma: no cover - row was just flushed above
            raise RecurringInvoiceNotFoundError("finner ikke kjøreloggen for den faste fakturaen")
        return ExecuteRecurringResult(document=draft, template=updated, run=run)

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

    _advance_template_schedule(
        template,
        issue_for=issue_for,
        stamp=stamp,
        document_id=issued.id,
        run_status=RecurringRunStatus.UTSTEDT,
    )
    run = RecurringInvoiceRun(
        company_id=company.id,
        recurring_invoice_id=template.id,
        sales_document_id=issued.id,
        scheduled_for=issue_for,
        trigger=trigger.value,
        status=RecurringRunStatus.UTSTEDT.value,
        delivery_summary=(
            "Utstedt uten ekstern utsending" if not (send_ehf or send_email) else "Utstedt"
        ),
        executed_at=stamp,
    )
    db.add(run)
    await db.flush()
    run_id = run.id
    issued_id = issued.id
    recipient_email = template.recipient_email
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
        run = await db.scalar(
            select(RecurringInvoiceRun).where(
                RecurringInvoiceRun.id == run_id,
                RecurringInvoiceRun.company_id == company.id,
            )
        )
        if run is None:  # pragma: no cover - row was just committed above
            raise RecurringInvoiceNotFoundError("finner ikke kjøreloggen for den faste fakturaen")
        issued = await faktura_service.get_document(db, company=company, document_pk=issued_id)

    if not send_ehf and not send_email:
        return ExecuteRecurringResult(document=issued, template=template, run=run)

    # Phase 2: External delivery (Peppol EHF and/or EEA document email).
    # Both channels catch unexpected exceptions too so Phase 1's committed
    # invoice and run row always record an accurate final delivery status and
    # never leak a second duplicate failed run row.
    delivery_started = time.monotonic()
    delivered_parts: list[str] = []
    errors: list[str] = []

    if send_ehf:
        try:
            sendable = await peppol_service.prepare_send(db, company=company, document_pk=issued.id)
            peppol_service.require_verified(sendable.registration)
            filename = f"faktura-{issued.document_number or issued.id}.xml"
            sent = await ademico.send(xml=sendable.xml, filename=filename)
            await peppol_service.record_transmission(
                db,
                company=company,
                document=sendable.document,
                remote_document_id=sent.id,
                recipient=ademico.peppol_address(sendable.buyer_orgnr),
                status=TransmissionStatus(sent.delivery.status),
                failure_category=sent.delivery.failure_category,
                failure_message=sent.delivery.failure_message,
            )
            delivered_parts.append("EHF over Peppol")
        except (PeppolError, ademico.AdemicoError) as error:
            errors.append(f"EHF feilet: {error}")
            logger.error(
                "Recurring invoice EHF send failed: company_id=%s template_id=%s doc_id=%s "
                "run_id=%s trigger=%s (%s)",
                company.id,
                template.id,
                issued.id,
                run.id,
                trigger.value,
                type(error).__name__,
            )
        except Exception:
            errors.append("EHF feilet av en uventet årsak")
            logger.exception(
                "Unexpected error sending recurring invoice EHF: company_id=%s template_id=%s "
                "doc_id=%s run_id=%s trigger=%s",
                company.id,
                template.id,
                issued.id,
                run.id,
                trigger.value,
            )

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
    else:
        final_status = RecurringRunStatus.FEILET

    summary_text = (
        " + ".join(delivered_parts) if delivered_parts else "Utstedt, men utsending feilet"
    )
    error_text = "; ".join(errors)[:500] if errors else None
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
    return ExecuteRecurringResult(document=issued, template=template, run=run)


async def sweep_due_automated(
    sessions: async_sessionmaker[AsyncSession],
    storage_factory: Callable[[], DocumentStorage],
    *,
    today: date | None = None,
    now: datetime | None = None,
) -> RecurringSweepSummary:
    """Process all active automated recurring templates due on or before ``today``.

    Each template runs in its own isolated database session so a failure in one
    company (such as a locked period or missing bank account) never aborts
    other companies. Failed pre-issue templates record ``last_attempt_on = today``
    so the background loop retries at most once per Norwegian calendar day.
    """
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
    failed = 0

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
                    await generate_draft(
                        db,
                        company=company,
                        recurring_id=template_id,
                        now=stamp,
                        trigger=RecurringRunTrigger.AUTOMATISK,
                        due_on_or_before=as_of,
                        require_automated=True,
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
                    )
                    if result.run.status in {
                        RecurringRunStatus.SENDT.value,
                        RecurringRunStatus.DELVIS_SENDT.value,
                    }:
                        invoices_sent += 1
                    elif result.run.status == RecurringRunStatus.UTSTEDT.value:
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
        failed=failed,
    )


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
                select(RecurringInvoice).where(
                    RecurringInvoice.id == template_id,
                    RecurringInvoice.company_id == company_id,
                )
            )
            if template is None:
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
        int(initial_interval),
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
                if summary.failed:
                    logger.warning(
                        "Recurring invoice sweep finished with failures: "
                        "drafts=%d sent=%d issued=%d failed=%d duration_ms=%d",
                        summary.drafts_created,
                        summary.invoices_sent,
                        summary.invoices_issued,
                        summary.failed,
                        sweep_ms,
                    )
                elif summary.drafts_created or summary.invoices_sent or summary.invoices_issued:
                    logger.info(
                        "Recurring invoice sweep finished: "
                        "drafts=%d sent=%d issued=%d failed=%d duration_ms=%d",
                        summary.drafts_created,
                        summary.invoices_sent,
                        summary.invoices_issued,
                        summary.failed,
                        sweep_ms,
                    )
        except Exception:
            logger.exception("Recurring invoice background sweep failed")
        await asyncio.sleep(seconds_until_aligned_tick(max(60, int(interval))))
